"""The object finder engine (spec 2, 4): one engine thread per Mac that looks at sampled frames of each clip (from the player proxy or the verified copy, never the card) with a local
model worker and stores labels and boxes per clip.  Optional, background, never in the way of a copy, a verify, the player or the user's apps.

`Engine.step()` does ONE unit of work (one prompt on one frame) or says why it waits; the thread (`run_forever`) just calls it.  Everything the engine touches is injectable
(clock, sleep, worker factory, memory sampler, copy-running test, lock client), so the whole run model is tested without a model and without a wall clock.

Order of optional work: proxies, then the filmstrip, then objects.  Copy, verify and offload win: while one runs, no new prompt is sent (at most the one in flight finishes)."""
from __future__ import annotations
import collections
import datetime
import hashlib
import json
import logging
import os
import select
import subprocess
import sys
import threading
import time

from . import activity, atomicfile, config, db, locate_frames as F, locate_lock as LL, locate_store as S, locate_vocab as V, power

log = logging.getLogger("dit.locate")
WORKER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locate_worker.py")
PIN_NAME = "locate_model.lock"
GOVERNOR_S = 15.0
PROMPT_TIMEOUT_S = 240
LOAD_TIMEOUT_S = 420
RETRY_WAITS_S = (60, 600)                 # waits after the 1st and 2nd failed try of a unit
TAG_EVERY_S = 5.0
MAX_BOXES_PER_FRAME = 80
MAX_PER_LABEL = 20
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
OFF_NOTE = "Object finder is off: the model is not on this Mac. It is a separate optional download, about 7.3 GB"


def cfg(key, default=None):
    return db.get_setting(key, default)


def fnum(key, default):
    return db.num_setting(key, default)


# ------------------------------------------------------------------------------------------------ model identity (supply chain, spec 10.4)
def _listing(d):
    import stat as _st
    out = []
    for dp, dn, fn in os.walk(d):
        dn[:] = sorted(x for x in dn if not x.startswith(".") and not os.path.islink(os.path.join(dp, x)))
        for f in sorted(fn):
            if f.startswith(".") or f.startswith("._"):
                continue
            p = os.path.join(dp, f)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if _st.S_ISLNK(st.st_mode) or not _st.S_ISREG(st.st_mode):
                continue
            out.append([os.path.relpath(p, d), st.st_size, st.st_mtime_ns])
    return out


def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""):
            h.update(b)
    return h.hexdigest()


def pin_path():
    return config.path(PIN_NAME)


def pin_model(d):
    """Runs ONCE when the folder is chosen: the file list with sizes and mtimes plus a full sha256 of every file, pinned in locate_model.lock."""
    lst = _listing(d)
    shas = {r[0]: _sha(os.path.join(d, r[0])) for r in lst}
    ident = hashlib.sha256(json.dumps([[r[0], r[1], shas[r[0]]] for r in lst]).encode()).hexdigest()
    atomicfile.write_json(pin_path(), {"dir": os.path.realpath(d), "files": lst, "identity": ident, "pinned": db.now()})
    return ident


def model_status(d=None, pin_if_missing=False):
    """-> (ok, note, identity).  Off (with a plain note) when the folder is missing, empty or no longer matches the pinned list (a mismatch turns the feature off)."""
    d = d if d is not None else (cfg("locate_model_dir", "") or "")
    if not d:
        return False, OFF_NOTE, None
    if not os.path.isdir(d):
        return False, "Object finder is off: the model folder is not there (%s). Choose it again in Settings" % os.path.basename(d.rstrip("/")), None
    try:
        pin = json.load(open(pin_path()))
    except (OSError, ValueError):
        pin = None
    if not pin or pin.get("dir") != os.path.realpath(d):
        if not pin_if_missing:
            return False, "Object finder is off: the model folder has not been checked yet. Choose it in Settings (a one-time check of its files)", None
        pin_model(d)
        pin = json.load(open(pin_path()))
    if pin.get("files") != _listing(d):
        return False, "Object finder is off: the files in the model folder changed since they were checked. If you changed them on purpose, choose the folder again in Settings", None
    return True, None, pin["identity"]


def engine_hash(identity):
    return hashlib.sha1(("%s|%s" % (identity, V.VOCAB_VERSION)).encode()).hexdigest()[:12]


# ------------------------------------------------------------------------------------------------ finding the model and its Python by itself (the one-click start)
def _env_list(name):
    return [x for x in (os.environ.get(name) or "").split(os.pathsep) if x.strip()]


def model_candidates():
    """Where a model folder may already be on this Mac: DIT_LOCATE_MODEL_DIRS (a launch file lists them), the app's own folder, and a worker folder in the home folder.  A folder counts when it holds a config and weights."""
    home = os.path.expanduser("~")
    c = _env_list("DIT_LOCATE_MODEL_DIRS") + [os.path.join(config.DATA, "object-finder", "model"), os.path.join(home, "locate-worker", "weights", "LocateAnything-3B"), os.path.join(home, "locate-worker", "weights")]
    out = []
    for d in c:
        if os.path.isdir(d) and not F.path_disallowed(d) and any(f.endswith((".safetensors", ".bin")) for f in os.listdir(d)) and os.path.isfile(os.path.join(d, "config.json")):
            out.append(d)
    return out


def python_candidates(model_dir=None):
    from . import locate_setup
    home = os.path.expanduser("~")
    c = _env_list("DIT_LOCATE_PYTHONS") + [os.path.join(config.DATA, "object-finder", "venv", "bin", "python"), os.path.join(home, "locate-worker", "venv", "bin", "python")]
    if model_dir:
        for up in (os.path.dirname(model_dir), os.path.dirname(os.path.dirname(model_dir))):
            c.append(os.path.join(up, "venv", "bin", "python"))
    return [p for p in dict.fromkeys(c) if locate_setup.python_ready(p) and not F.path_disallowed(p)]


def auto_setup():
    """Fills in the model folder and the Python when they are empty and one can be found.  -> list of what was found (plain words)."""
    found = []
    d = cfg("locate_model_dir", "") or ""
    if not d or not os.path.isdir(d):
        c = model_candidates()
        if c:
            db.set_setting("locate_model_dir", c[0])
            d = c[0]
            found.append("model folder")
    if not (cfg("locate_worker_python", "") or "") and not cfg("locate_worker_cmd", []):
        c = python_candidates(d)
        if c:
            db.set_setting("locate_worker_python", c[0])
            found.append("Python environment")
    return found


# ------------------------------------------------------------------------------------------------ memory gate (spec 4.4)
def parse_vm_stat(text):
    """Available GB = free + inactive + speculative + purgeable pages (macOS keeps inactive cache, so a free-GB floor would never pass on a small Mac)."""
    import re
    m = re.search(r"page size of (\d+) bytes", text)
    ps = int(m.group(1)) if m else 16384
    tot = 0
    for k in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"):
        mm = re.search(r"%s:\s+(\d+)" % k, text)
        tot += int(mm.group(1)) if mm else 0
    return tot * ps / 1e9


def sample_memory():
    """-> {"level": 1 normal | 2 warn | 4 critical, "avail_gb": float}."""
    try:
        out = subprocess.run(["/usr/bin/vm_stat"], capture_output=True, text=True, timeout=8).stdout
        lv = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"], capture_output=True, text=True, timeout=8).stdout.strip()
        return {"level": int(lv or 1), "avail_gb": parse_vm_stat(out)}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {"level": 1, "avail_gb": 99.0}


class MemGate:
    """Pressure with hysteresis, not a free-GB floor.  Start (load): pressure normal AND available >= locate_min_avail_gb.  Continue (loaded): pressure normal AND available >= locate_keep_avail_gb
    (the model's own memory is already out of "available" once loaded).  After an unload for pressure no retry for 5 minutes, then 10, 20, up to 30; a run that goes through resets it."""
    BACKOFF = (300, 600, 1200, 1800)

    def __init__(self, sampler=sample_memory, clock=time.time):
        self.sampler, self.clock = sampler, clock
        self.strikes, self.until = 0, 0.0

    def can_start(self):
        if self.clock() < self.until:
            return False, "Waiting: memory pressure (trying again in %d min)" % max(1, int((self.until - self.clock()) / 60 + 0.5))
        s = self.sampler()
        if s["level"] != 1:
            return False, "Waiting: memory pressure"
        need = fnum("locate_min_avail_gb", 12)
        if s["avail_gb"] < need:
            return False, "Waiting: memory pressure (%.1f GB free, %.0f GB needed to load the model)" % (s["avail_gb"], need)
        return True, None

    def keep(self):
        """'ok' | 'warn' | 'critical' while the model is loaded (warn: finish the prompt, unload, wait; critical: unload at once)."""
        s = self.sampler()
        if s["level"] >= 4:
            return "critical"
        if s["level"] >= 2 or s["avail_gb"] < fnum("locate_keep_avail_gb", 1.5):
            return "warn"
        return "ok"

    def unloaded_for_pressure(self):
        self.until = self.clock() + self.BACKOFF[min(self.strikes, len(self.BACKOFF) - 1)]
        self.strikes += 1

    def reset(self):
        self.strikes, self.until = 0, 0.0


# ------------------------------------------------------------------------------------------------ schedule (spec 4.8)
def _hm(s):
    h, m = str(s).split(":")
    h, m = int(h), int(m)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError
    return h * 60 + m


def validate_hours(ranges):
    """-> normalized ranges or raises V.OptsError naming the field.  An empty list means never; from == to and more than 8 ranges are refused."""
    if not isinstance(ranges, list):
        raise V.OptsError("locate_hours: a list of ranges")
    if len(ranges) > 8:
        raise V.OptsError("locate_hours: at most 8 ranges; remove one")
    out = []
    for i, r in enumerate(ranges):
        try:
            a, b = _hm(r["from"]), _hm(r["to"])
        except (KeyError, ValueError, TypeError, AttributeError):
            raise V.OptsError("locate_hours row %d: 'from' and 'to' are times like 22:00" % (i + 1))
        if a == b:
            raise V.OptsError("locate_hours row %d: 'from' and 'to' are the same time; pick two different times (22:00 to 07:00 runs past midnight)" % (i + 1))
        days = r.get("days", "all")
        if days != "all":
            days = [str(x).lower()[:3] for x in (days or [])]
            if not days or any(x not in DAYS for x in days):
                raise V.OptsError("locate_hours row %d: days are mon to sun, or all" % (i + 1))
        out.append({"from": "%02d:%02d" % divmod(a, 60), "to": "%02d:%02d" % divmod(b, 60), "days": days})
    return out


def in_hours(ranges, now):
    """True when `now` (a datetime, local time) is inside any range.  22:00-07:00 runs past midnight and its days are the days it STARTS on; overlaps merge by being tested one by one."""
    t = now.hour * 60 + now.minute
    today, yday = DAYS[now.weekday()], DAYS[(now.weekday() - 1) % 7]
    for r in ranges or []:
        a, b = _hm(r["from"]), _hm(r["to"])
        d = r.get("days", "all")
        ok_today = d == "all" or today in d
        ok_yday = d == "all" or yday in d
        if a < b:
            if ok_today and a <= t < b:
                return True
        else:
            if (ok_today and t >= a) or (ok_yday and t < b):
                return True
    return False


# ------------------------------------------------------------------------------------------------ the model worker
class ModelWorker:
    """The model in its own environment, kept alive between prompts.  Exits 3 (or says "model busy") when another program holds the lock: ModelBusy."""

    def __init__(self, model_dir, cmd=None, py=None):
        env = dict(os.environ, HF_HUB_OFFLINE="1", TOKENIZERS_PARALLELISM="false", PYTHONUNBUFFERED="1", LOCATE_EMPTY_CACHE="1")
        if cfg("locate_mps_watermark"):
            env["LOCATE_MPS_WATERMARK"] = str(cfg("locate_mps_watermark"))
        argv = list(cmd) if cmd else [py, "-I", WORKER_PY, "--model", model_dir, "--device", "mps", "--max-new-tokens", str(int(fnum("locate_max_new_tokens", 384)))]
        self.p = subprocess.Popen(power.bg(argv), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        try:
            from . import dailies
            dailies.register_pid(self.p.pid, "locate_worker.py", tag="locate_worker")
        except Exception:                                                   # noqa: BLE001
            pass
        self.fd = self.p.stdout.fileno()
        self.buf = b""
        r = self._read(LOAD_TIMEOUT_S, allow_exit=True)
        if r.get("error") == "model busy" or self.p.poll() == 3:
            self.close()
            raise LL.ModelBusy("model busy")
        if not r.get("ready"):
            self.close()
            raise RuntimeError("worker did not start: %r" % (r,))
        self.device, self.load_s = r.get("device"), r.get("load_s")

    def _read(self, timeout, allow_exit=False):
        end = time.time() + timeout
        while True:
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                if line.startswith(b"@@"):
                    return json.loads(line[2:].decode("utf-8", "replace"))
            left = end - time.time()
            if left <= 0:
                raise TimeoutError("worker silent for %ds" % timeout)
            if self.p.poll() is not None and not select.select([self.fd], [], [], 0)[0]:
                if allow_exit and self.p.returncode == 3:
                    return {"error": "model busy"}
                raise RuntimeError("worker exited (rc %s)" % self.p.returncode)
            if select.select([self.fd], [], [], min(left, 1.0))[0]:
                chunk = os.read(self.fd, 65536)
                if not chunk:
                    if allow_exit and self.p.wait(timeout=5) == 3:
                        return {"error": "model busy"}
                    raise RuntimeError("worker closed its output (rc %s)" % self.p.poll())
                self.buf += chunk

    def locate(self, rid, image, prompt, max_side=F.CUT_MAX_SIDE, timeout=PROMPT_TIMEOUT_S):
        self.p.stdin.write((json.dumps({"id": rid, "image": image, "prompt": prompt, "max_side": max_side, "sample": False}) + "\n").encode())
        self.p.stdin.flush()
        r = self._read(timeout)
        if r.get("id") != rid:
            raise RuntimeError("worker answered %r for %r" % (r.get("id"), rid))
        return r

    def pid(self):
        return self.p.pid

    def close(self):
        try:
            self.p.stdin.close()                                            # EOF ends the worker; the kernel then drops its model lock
        except OSError:
            pass
        try:
            self.p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.p.terminate()                                              # our own child only
            try:
                self.p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.p.kill()
        try:
            from . import dailies
            dailies.unregister_pid(self.p.pid)
        except Exception:                                                   # noqa: BLE001
            pass


def default_factory(model_dir):
    cmd = cfg("locate_worker_cmd", []) or None                              # TEST ONLY (owner-only setting)
    return ModelWorker(model_dir, cmd=cmd, py=cfg("locate_worker_python", ""))


# ------------------------------------------------------------------------------------------------ settings resolution (spec 4.7)
def mac_opts():
    return V.normalize({"labels": cfg("locate_labels", "full"), "groups": cfg("locate_groups", []), "phrases": cfg("locate_phrases", []),
                        "every_s": cfg("locate_every_s", 1.0), "dedupe": cfg("locate_dedupe", True)})


def project_override(project_id):
    r = db.one("SELECT opts FROM locate_project_opt WHERE project_id=?", (project_id,)) if project_id is not None else None
    if r and r["opts"]:
        try:
            return json.loads(r["opts"])
        except ValueError:
            return None
    return None


def effective_opts(project_id=None, run_opts=None):
    """Three levels, nearest wins: this run > this project's override on this Mac > this Mac's default."""
    base = mac_opts()
    po = project_override(project_id)
    if po:
        base = V.normalize(po, base=base)
    if run_opts:
        base = V.normalize(run_opts, base=base)
    return base


def project_of(job_id):
    r = db.one("SELECT project_id FROM job WHERE id=?", (job_id,))
    return r["project_id"] if r else None


def clip_identities(job_id):
    """The clip identities of a job: the first member of every take (chaptered takes are one clip), video only."""
    from . import proxy, takes, decoders
    try:
        metas = proxy._metas(job_id)
    except Exception:                                                       # noqa: BLE001
        return []
    files = [{"rel": r, "size": metas[r].get("size") or 0, "tech": metas[r].get("technical") or {}} for r in sorted(metas)]
    out = []
    for tk in takes.group(files):
        first = tk["members"][0]
        t = metas.get(first, {}).get("technical") or {}
        if t.get("width") or t.get("height") or t.get("raw_family") or t.get("codec") in ("braw", "r3d", "arriraw"):
            out.append(first)
    return out


# ------------------------------------------------------------------------------------------------ the engine
class Engine:
    def __init__(self, factory=None, clock=time.time, sleep=time.sleep, mem=None, copy_busy=None, now_dt=None, lock=None, sampler=None, foreign=None, keep=None):
        self.factory = factory or default_factory
        self.foreign = foreign or (lambda: LL.foreign_workers(own_pids=[self.worker.pid()] if self.worker is not None else []))
        self.clock, self.sleep = clock, sleep
        self.mem = mem or MemGate(sampler or sample_memory, clock)
        self.copy_busy = copy_busy or self._copy_running
        self.now_dt = now_dt or (lambda: datetime.datetime.now())
        self.lock = lock or LL.Client(clock=clock, sleep=sleep)
        self._wlock = threading.RLock()
        self.worker = None
        self.scratch = None
        self.paused = False
        self.manual_go = False
        self.status = {"state": "off", "text": "Object finder is off"}
        self.last_prompt = 0.0
        self.breaker = {"n": 0, "strikes": 0, "until": 0.0}
        self._unit_wait = {}
        self._skip = {}
        self._cut = (None, None, None)
        self._tag_at = {}
        self._model = (0.0, None)
        self._retry_lock_at = 0.0
        self.since_load = 0
        self.stats = {"units": 0, "errors": 0, "clips_done": 0, "paused_reasons": {}}
        self.wake = threading.Event()
        self.stop_ev = threading.Event()
        self.on_run_end = None                    # hook(job_id, rel): used by the report refresh (wave 5)
        self.keep = keep                          # chain.KeepAwake of the Hub: held only in `hours` mode while a range is open and work is pending (mains only: caffeinate -i -s -m)
        self._awake = False
        self._range_open = False
        self.win = self._new_win()
        self.current = None                        # (job_id, rel) of the clip the engine is working on right now
        self.events = collections.deque(maxlen=120)

    # ---- state
    def _set(self, state, text=None, **kw):
        if (text or state) != self.status.get("text"):
            self.events.append({"t": time.strftime("%H:%M:%S"), "state": state, "text": text or state})       # the in-app "Show details": what it is doing and why it waits
        self.status = {"state": state, "text": text or state, **kw}
        if state == "waiting" and text:
            pr = self.stats["paused_reasons"]
            pr[text] = pr.get(text, 0) + 1
            wr = self.win["reasons"]
            wr[text] = wr.get(text, 0) + 1
        return state

    # ---- keep-awake (hours mode only) and the summary (spec 4.8)
    def _new_win(self):
        return {"units": 0, "clips": 0, "boxes": 0, "slate": 0, "chart": 0, "errors": 0, "reasons": {}, "t0": self.clock()}

    def _keep_awake(self, want):
        """In `hours` mode a range that is open with work pending keeps the Mac awake (the Hub's KeepAwake: caffeinate -i -s -m, mains only).  In `any` and `manual` the engine holds nothing awake."""
        if self.keep is None:
            return
        want = bool(want) and cfg("locate_schedule", "any") == "hours"
        if want and not self._awake:
            self.keep.acquire()
            self._awake = True
        elif not want and self._awake:
            self.keep.release()
            self._awake = False

    def _summary(self, why):
        """ONE alert + Telegram line at the end of a range, or when the queue empties in any / manual: clips done, objects found, flags, clips left, time left, why it did less.  Nothing is sent when there was nothing to do."""
        w = self.win
        self.win = self._new_win()
        if not cfg("locate_summary", True) or not (w["units"] or w["clips"]):
            return None
        from . import locate_api, notify
        s, _sl, skip, _kl = locate_api.measured()
        back_s, back_clips = locate_api.backlog_seconds(s, skip)
        parts = ["Object finder: %d clip%s done, %d objects found" % (w["clips"], "" if w["clips"] == 1 else "s", w["boxes"])]
        if w["slate"] or w["chart"]:
            parts.append("flags: %d slate frame%s, %d color chart frame%s (possible)" % (w["slate"], "" if w["slate"] == 1 else "s", w["chart"], "" if w["chart"] == 1 else "s"))
        parts.append("%d clip%s left%s" % (back_clips, "" if back_clips == 1 else "s", (", about %.0f h of work" % (back_s / 3600.0)) if back_clips else ""))
        if w["errors"]:
            parts.append("%d frame%s failed" % (w["errors"], "" if w["errors"] == 1 else "s"))
        why_less = [t.replace("Waiting: ", "").replace("Paused: ", "") for t in sorted(w["reasons"], key=lambda k: -w["reasons"][k])[:3]]
        if why_less:
            parts.append("held back by: " + "; ".join(why_less))
        text = " · ".join(parts) + " (" + why + ")"
        day = datetime.date.today().isoformat()
        try:
            notify.alert("locate", text, level="info", dedupe="locate-%d-%s-%s" % (S.my_slot(), day, why.split()[0]), telegram=True)
        except Exception:                                                   # noqa: BLE001
            log.exception("locate summary")
        return text

    def _copy_running(self):
        r = db.one("SELECT 1 FROM job WHERE state IN ('running','verifying','copying') LIMIT 1")
        return bool(r)

    def model(self):
        t, v = self._model
        if self.clock() - t < 60 and v is not None:
            return v
        v = model_status()
        self._model = (self.clock(), v)
        return v

    # ---- user controls
    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False
        self.manual_go = True
        S.resume_entries()
        self.wake.set()

    def start(self):
        self.manual_go = True
        self.paused = False
        self.wake.set()

    def stop(self):
        """Stop: keeps the units done (resumable); the queue entries are marked stopped, the worker leaves memory."""
        S.stop_entries()
        self.manual_go = False
        self._unload("stopped")

    # ---- gates
    def schedule_ok(self):
        mode = cfg("locate_schedule", "any")
        if mode == "any":
            return True, None
        if mode == "manual":
            return (True, None) if self.manual_go else (False, "Waiting: only when you start it")
        if in_hours(cfg("locate_hours", []) or [], self.now_dt()):
            return True, None
        return False, "Waiting: outside the set hours"

    def block_reason(self, explicit):
        """Why optional work must wait now (None = go).  A per-clip Analyze (explicit) is held ONLY by a running copy, verify or active failure breaker."""
        if self.paused:
            return "Paused"
        if self.copy_busy():
            return "Waiting: card copy running"
        if self.clock() < self.breaker["until"]:
            return "Paused: the model keeps failing"
        if explicit:
            return None
        ok, why = self.schedule_ok()
        if not ok:
            return why
        ok, why = power.locate_gate()
        if not ok:
            return why
        if activity.idle_for() < GOVERNOR_S:
            return "Waiting: the player is in use"
        return None

    # ---- worker lifecycle
    def _unload(self, why=""):
        with self._wlock:
            if self.worker is not None:
                try:
                    self.worker.close()
                except Exception:                                               # noqa: BLE001
                    pass
                self.worker = None
            if self.scratch is not None:
                self.scratch.close()
                self.scratch = None
            self._cut = (None, None, None)
            self.lock.release()                                                 # rewritten "released": another program may take the model

    def _ensure_worker(self, explicit):
        """-> None when ready, else the waiting text.  Order (spec 4.4): want file first (the Shots yield), then the memory start rule."""
        with self._wlock:
            if self.worker is not None:
                lv = self.mem.keep()
                if lv != "ok":
                    self._unload("pressure")
                    self.mem.unloaded_for_pressure()
                    return "Waiting: memory pressure"
                return None
            if self.clock() < self._retry_lock_at:
                return "Waiting: another program has the object model"
            ok, note, ident = self.model()
            if not ok:
                return note
            if not self.lock.acquire(timeout=LL.WAIT_TIMEOUT_S, poll=2.0):
                self._retry_lock_at = self.clock() + 300
                return "Waiting: another program has the object model"
            if self.foreign():                                                  # the lock is FREE yet a model worker runs: it has no lock code (an older program). DIT never kills it.
                self.lock.release()
                self._retry_lock_at = self.clock() + 120
                return "Waiting: another program has the object model (the Shots worker needs the update)"
            okm, why = self.mem.can_start()
            if not okm:
                self.lock.release()
                return why
            try:
                self.worker = self.factory(cfg("locate_model_dir", ""))
            except LL.ModelBusy:
                self.lock.release()
                self._retry_lock_at = self.clock() + 30
                return "Waiting: another program has the object model"
            except Exception as e:                                              # noqa: BLE001
                self.lock.release()
                self._note_error_unit(str(e))
                self._retry_lock_at = self.clock() + 60
                return "Waiting: the model did not start (%s)" % str(e)[:80]
            self.scratch = F.FrameScratch()
            self.since_load = 0
            self.last_prompt = self.clock()
            return None

    def _idle_unload(self):
        with self._wlock:
            if self.worker is not None and self.clock() - self.last_prompt >= fnum("locate_idle_unload_min", 3) * 60:
                self._unload("idle")

    # ---- the breaker (spec 2.5)
    def _note_error_unit(self, err=""):
        b = self.breaker
        b["n"] += 1
        if b["n"] >= int(fnum("locate_breaker_n", 10)):
            wait = (900, 1800, 3600, 7200)[min(b["strikes"], 3)]
            b["strikes"] += 1
            b["n"] = 0
            b["until"] = self.clock() + wait
            self._unload("breaker")

    def _note_ok_unit(self):
        self.breaker["n"] = 0
        self.breaker["strikes"] = 0

    # ---- runs
    def _engine_id(self):
        ok, note, ident = self.model()
        return engine_hash(ident) if ok else None

    def _ensure_run(self, e):
        """The run a queue entry belongs to; starts it when the clip has none yet (settings frozen into it); a new run when the engine identity changed (the old one is `replaced`)."""
        eng = self._engine_id()
        if e["run_id"]:
            run = S.get_run(e["run_id"])
            if run and (run["engine"] == eng or not eng):
                return run
            if not run:
                return None
            # the model or vocabulary changed since this run started: a new run (the old one stays as history)
            return self._start_for(e, explicit=run["explicit"], opts=json.loads(run["opts"] or "{}"), quick=bool(run["quick"]), replace_entries=True)
        if not e.get("explicit"):
            sh = S.shown_run(e["job_id"], e["rel"])
            if sh and sh[1]["complete"]:
                S.finish_clip_entries(e["job_id"], e["rel"], "")
                return sh[0]
        return self._start_for(e)

    def _start_for(self, e, explicit=0, opts=None, quick=False, replace_entries=False):
        job_id, rel = e["job_id"], e["rel"]
        dur = F.duration_of(job_id, rel)
        if not dur:
            return None
        o = V.normalize(json.loads(e["opts"]) if e.get("opts") else effective_opts(project_of(job_id))) if opts is None else V.normalize(opts)
        n, _ts = S.grid(dur, o["every_s"], int(fnum("locate_max_frames_clip", 900)))
        quick = quick or bool(e.get("quick"))
        rid = S.start_run(job_id, rel, o, self._engine_id() or "", dur, n, quick=quick, explicit=explicit or int(e.get("explicit") or 0))
        if replace_entries:
            db.run("UPDATE locate_queue SET run_id=?, state='queued' WHERE job_id=? AND rel=? AND state IN ('queued','running','stopped','done')", (rid, job_id, rel))      # every stage of the clip starts again under the new run
        else:
            S.attach_run(job_id, rel, rid)
        return S.get_run(rid)

    def analyze(self, clips, opts=None, quick=False, reanalyze=False, project_wide=False):
        """The user's Analyze / Re-analyze of one or more clips [(job_id, rel)]: runs at once at the head of the queue, in the order given, ahead of the stages.  -> run ids."""
        out = []
        for i, (job_id, rel) in enumerate(clips):
            had = S.shown_run(job_id, rel) is not None
            dur = F.duration_of(job_id, rel)
            if not dur:
                continue
            o = effective_opts(project_of(job_id), opts)
            n, _t = S.grid(dur, o["every_s"], int(fnum("locate_max_frames_clip", 900)))
            explicit = 2 if project_wide else (1 if (reanalyze or had) and not quick else 0)     # 2 = a project-wide "Re-analyze with new settings": takes over only when its coverage reaches the old one's
            rid = S.start_run(job_id, rel, o, self._engine_id() or "", dur, n, quick=quick, explicit=explicit)
            S.stop_entries(job_id, rel)                                      # the older queue entries of this clip give way to this run
            db.run("UPDATE locate_queue SET state='replaced' WHERE job_id=? AND rel=? AND state='stopped'", (job_id, rel))
            S.enqueue(job_id, rel, stages=("S1", "S2") if quick else S.STAGES, run_id=rid, prio=None if project_wide else 0, ord_=-int(job_id) if project_wide else i, explicit=explicit, opts=o, quick=quick)
            out.append(rid)
        self.wake.set()
        return out

    # ---- the one step
    def step(self):
        """One unit of work, or the reason there was none.  -> 'worked' | 'idle' | 'waiting' | 'off'."""
        if not cfg("locate_on", False):
            self._unload("off")
            self._keep_awake(False)
            return self._set("off", "Object finder is off")
        ok, note, _ident = self.model()
        if not ok:
            self._unload("model")
            self._keep_awake(False)
            return self._set("off", note)
        entries = [x for x in S.next_entries(60) if (x["job_id"], x["rel"]) not in self._skip or self._skip[(x["job_id"], x["rel"])] <= self.clock()]
        mode = cfg("locate_schedule", "any")
        inh = mode == "hours" and in_hours(cfg("locate_hours", []) or [], self.now_dt())
        if mode == "hours":
            if inh:
                self._range_open = True
            elif self._range_open:                                          # the range just ended: the one summary line
                self._range_open = False
                self._summary("range ended")
        self._keep_awake(inh and bool(entries))
        if not entries:
            self._idle_unload()
            if self.worker is None:
                self.lock.release()
            if mode != "hours":
                self._summary("queue empty")
            self.current = None
            return self._set("idle", "Idle")
        e = entries[0]
        explicit = int(e["prio"]) == 0
        why = self.block_reason(explicit)
        if why:
            self._idle_unload()
            return self._set("waiting", why)
        src = F.source_for(e["job_id"], e["rel"])
        if not src.ok:
            self._skip[(e["job_id"], e["rel"])] = self.clock() + 120
            return self._set("waiting", src.reason or "no verified copy yet", clip=(e["job_id"], e["rel"]))
        run = self._ensure_run(e)
        if run is None:
            self._skip[(e["job_id"], e["rel"])] = self.clock() + 600
            S.set_entry(e, "failed")
            return self._set("waiting", "The clip's length is not known yet")
        e = dict(e, run_id=run["run_id"])
        if e["stage"] == "S3" and e["state"] == "queued":
            self._plan_s3(run, e, src)
        units = [u for u in S.pending_units(run, e["stage"]) if self._unit_wait.get((run["run_id"],) + u, 0) <= self.clock()]
        allu = S.pending_units(run, e["stage"])
        if not allu:
            return self._finish_entry(run, e)
        if not units:
            return self._set("waiting", "Waiting: retrying a frame", clip=(e["job_id"], e["rel"]))
        w = self._ensure_worker(explicit)
        if w:
            self._idle_unload()
            return self._set("waiting", w)
        self.current = (e["job_id"], e["rel"])
        self._set("running", "Analyzing %s" % os.path.basename(e["rel"]), clip=(e["job_id"], e["rel"]))      # the page names the clip being worked on
        self._do_unit(run, e, units[0], src)
        return "worked"

    def _plan_s3(self, run, e, src):
        """S0: one pass of gray thumbnails over the clip decides, for every non-head sample time, analyze / same / blank; the skipped ones get ONE '*' row each."""
        o = json.loads(run["opts"] or "{}")
        ts, head = S.times_of(run)
        th = F.thumbs_for(src, ts)
        dec = F.decide(ts, head, th, o["every_s"], dedupe=o["dedupe"], max_gap_s=fnum("locate_max_gap_s", 10))
        have = {r["t_ms"] for r in S.unit_rows(run["run_id"])}              # a time that already has a unit (this Mac's earlier pass, or the other Mac's rows of a run we continue) is never re-decided
        rows = [(t, "same" if act == "same" else "blank", ref) for t, act, ref in dec if act in ("same", "blank") and t not in have]
        if rows:
            S.put_units(run["run_id"], run["job_id"], run["rel"], rows)
        S.set_entry(e, "running")

    def _finish_entry(self, run, e):
        S.set_entry(e, "done")
        st = S.stats(run)
        self._tags(run, force=True)
        try:
            from . import locate_report
            locate_report.maybe_auto_refresh(run["job_id"])
        except Exception:                                                   # noqa: BLE001
            log.exception("locate report refresh")
        if not S.entries_open(run["job_id"], run["rel"]):
            if st["failed"]:
                S.clip_fail_bump(run["job_id"], run["rel"], self.clock())
            else:
                S.clip_fail_clear(run["job_id"], run["rel"])
            self.stats["clips_done"] += 1
            self.win["clips"] += 1
            if self.on_run_end:
                try:
                    self.on_run_end(run["job_id"], run["rel"])
                except Exception:                                           # noqa: BLE001
                    log.exception("on_run_end")
        return self._set("worked", "Idle")

    def _tags(self, run, force=False):
        k = (run["job_id"], run["rel"])
        if force or self.clock() - self._tag_at.get(k, 0) >= TAG_EVERY_S:
            S.rebuild_tags(*k)
            self._tag_at[k] = self.clock()

    def _do_unit(self, run, e, unit, src):
        t_ms, grp = unit
        o = json.loads(run["opts"] or "{}")
        rid = "%s|%d|%s" % (run["run_id"], t_ms, grp)
        path = self._frame_for(run, src, t_ms)
        if path is None:
            self._unit_failed(run, t_ms, grp, "could not cut the frame")
            return
        t0 = time.time()
        try:
            with self._wlock:
                if self.worker is None:
                    return
                r = self.worker.locate(rid, path, V.prompt_for(grp, o), timeout=fnum("locate_prompt_timeout_s", 120))
            if not r.get("ok"):
                raise RuntimeError(r.get("error") or "the model refused the frame")
        except LL.ModelBusy:
            self._unload("busy")
            return
        except Exception as ex:                                             # noqa: BLE001  timeout / died / bad answer: the worker restarts once on the next try
            if isinstance(ex, TimeoutError):
                self.stats["timeouts"] = self.stats.get("timeouts", 0) + 1
                log.warning("locate: prompt %s on clip %s/%s timed out after %.0f s (limit %.0f s)", grp, run["job_id"], run["rel"], time.time() - t0, fnum("locate_prompt_timeout_s", 120))
            self._unload("worker failed")                                 # worker, scratch and want file go; the next try starts a fresh worker
            self._unit_failed(run, t_ms, grp, repr(ex))
            return
        boxes = shape(r.get("detections") or [])
        S.put_unit(run["run_id"], run["job_id"], run["rel"], t_ms, grp, "analyzed", boxes=boxes, seconds=float(r.get("seconds") or 0))
        self.win["units"] += 1
        self.win["boxes"] += len(boxes)
        self.win["slate"] += sum(1 for b in boxes if b[0] == "clapperboard")
        self.win["chart"] += sum(1 for b in boxes if b[0] == "color chart")
        self._note_ok_unit()
        self.mem.reset()
        self.stats["units"] += 1
        self.last_prompt = self.clock()
        secs = float(r.get("seconds") or 0)
        if max(secs, time.time() - t0) > fnum("locate_slow_prompt_s", 20):
            self.stats["slow_prompts"] = self.stats.get("slow_prompts", 0) + 1
            log.warning("locate: slow prompt %s on clip %s/%s: %.1f s (usual 4-6 s)", grp, run["job_id"], run["rel"], max(secs, time.time() - t0))
        self._tags(run)
        self._maybe_recycle()

    def footprint_gb(self):
        """Physical footprint of the model worker in GB (the MPS memory is invisible to RSS); None when unknown.  Replaceable in tests."""
        try:
            out = subprocess.run(["/usr/bin/footprint", "-p", str(self.worker.pid())], capture_output=True, text=True, timeout=20).stdout
            import re
            m = re.search(r"Footprint:\s*([\d.]+)\s*(KB|MB|GB)", out)
            return float(m.group(1)) * {"KB": 1e-6, "MB": 1e-3, "GB": 1.0}[m.group(2)] if m else None
        except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
            return None

    def _maybe_recycle(self):
        """The worker's memory grows with varied frames (wave-0: 10.5 GB to about 18 GB): restart it after N prompts, or above a footprint watermark checked every 10 prompts."""
        self.since_load += 1
        n = int(fnum("locate_recycle_prompts", 120))
        over = False
        if self.since_load % 10 == 0:
            fp = self.footprint_gb()
            over = fp is not None and fp > fnum("locate_recycle_gb", 14)
        if (n and self.since_load >= n) or over:
            self.stats["recycled"] = self.stats.get("recycled", 0) + 1
            self._unload("recycle")                                        # the next step loads a fresh worker (about 15 s); the start rule is the memory gate's


    def _frame_for(self, run, src, t_ms):
        """The JPEG of one sample time, cut once and reused by the prompts of the same time; the previous one is removed when the time moves on."""
        r, t, p = self._cut
        if r == run["run_id"] and t == t_ms and p and os.path.isfile(p):
            return p
        if p and self.scratch:
            self.scratch.drop(p)
        out = self.scratch.new()
        sq = F.squeeze_of(run["job_id"], run["rel"])
        ok = F.cut(src, t_ms, out, squeeze=sq)
        self._cut = (run["run_id"], t_ms, out if ok else None)
        return out if ok else None

    def _unit_failed(self, run, t_ms, grp, err):
        """A failed unit is counted; after locate_retry_max tries it gets an `error` row and the run moves on (a frame that always fails never loops)."""
        n = S.fail_bump(run["run_id"], t_ms, grp, err, None)
        if n >= int(fnum("locate_retry_max", 3)):
            S.put_unit(run["run_id"], run["job_id"], run["rel"], t_ms, grp, "error", tries=n, err=str(err)[:300])
            self.stats["errors"] += 1
            self.win["errors"] += 1
            self._note_error_unit(err)
        else:
            wait = RETRY_WAITS_S[min(n - 1, len(RETRY_WAITS_S) - 1)]
            self._unit_wait[(run["run_id"], t_ms, grp)] = self.clock() + wait
            db.run("UPDATE locate_fail SET next_try_ts=? WHERE run_id=? AND t_ms=? AND grp=?", (self.clock() + wait, run["run_id"], t_ms, grp))

    # ---- what feeds the queue (spec 2.6)
    def queue_scan(self):
        """Puts the stages of every clip that needs a run into the queue (it never starts anything).  A clip is queued when it is a video clip with a verified copy on a drive connected to THIS Mac,
        the feature is on for its project, and this Mac's database has no usable run for it (a failed run counts as none, after its back-off; a stale partial run of the other Mac may be
        continued, see continue_stale)."""
        if not cfg("locate_on", False):
            return 0
        from . import visible
        dead = visible.deleted_project_ids()
        added = 0
        queued = S.queued_clip_keys()
        jobs = db.q("SELECT DISTINCT j.id, j.project_id, p.status pstatus FROM job j JOIN job_dest d ON d.job_id=j.id LEFT JOIN project p ON p.id=j.project_id WHERE d.state='complete' AND d.root IS NOT NULL AND d.role!='D' ORDER BY j.id DESC")
        for j in jobs:
            if j["project_id"] in dead or j["pstatus"] == "deleted":
                continue
            added += self.scan_job(j["id"], queued)
        if added:
            self.wake.set()
        return added

    def scan_job(self, job_id, queued=None):
        if not cfg("locate_on", False):
            return 0
        queued = S.queued_clip_keys() if queued is None else queued
        if not _roots_connected(job_id):
            return 0
        added = 0
        for rel in clip_identities(job_id):
            if (job_id, rel) in queued:
                continue
            if not S.clip_fail_due(job_id, rel, self.clock()):
                continue
            if S.has_usable_run(job_id, rel):
                own = S.resumable_partial(job_id, rel)
                if own is not None and F.source_for(job_id, rel).ok:         # our own unfinished run with no queue entry (a restored database, a lost queue): resumed in place
                    S.enqueue(job_id, rel, run_id=own["run_id"] if own["engine"] == self._engine_id() else "")
                    queued.add((job_id, rel))
                    added += 1
                    continue
                st = S.stale_partial(job_id, rel, fnum("locate_stale_hours", 6) * 3600)
                if not st or not F.source_for(job_id, rel).ok:
                    continue
                # a stale partial run of the other Mac: the same engine continues it in the SAME run (our units carry our slot); another engine starts its own run
                S.enqueue(job_id, rel, run_id=st["run_id"] if st["engine"] == self._engine_id() else "")
                queued.add((job_id, rel))
                added += 1
                continue
            if not F.source_for(job_id, rel).ok:
                continue
            S.enqueue(job_id, rel)
            queued.add((job_id, rel))
            added += 1
        return added

    # ---- the thread
    def run_forever(self):
        last_scan = 0.0
        while not self.stop_ev.is_set():
            try:
                if self.clock() - last_scan >= 900:
                    self.queue_scan()
                    last_scan = self.clock()
                r = self.step()
            except Exception:                                               # noqa: BLE001  the engine never dies from one bad clip
                log.exception("locate step")
                r = "waiting"
                self.stop_ev.wait(5)
            if r != "worked":
                self.wake.wait(15.0 if r == "off" else 3.0)
                self.wake.clear()
        self._unload("shutdown")

    def state(self):
        c = S.counters()
        return {**self.status, "paused": self.paused, "worker": self.worker is not None, **c, "stats": dict(self.stats)}


def _roots_connected(job_id):
    return any(os.path.isdir(d["root"]) and not F.path_disallowed(d["root"]) for d in db.q("SELECT root FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL AND role!='D'", (job_id,)))


def shape(dets):
    """Model detections -> [[label, x1, y1, x2, y2]] on a 0-1000 grid: labels normalized, boxes clamped, tiny boxes dropped, a label capped at 20 and a frame at 80."""
    out, per = [], {}
    for d in dets:
        lab = V.norm_label(d.get("label"))
        b = d.get("box_norm1000") or []
        if not lab or lab in V.OFF_LABELS or len(b) != 4:
            continue
        x1, y1, x2, y2 = [max(0, min(1000, int(v))) for v in b]
        if x2 - x1 < 2 or y2 - y1 < 2 or per.get(lab, 0) >= MAX_PER_LABEL:
            continue
        per[lab] = per.get(lab, 0) + 1
        out.append([lab, x1, y1, x2, y2])
    return out[:MAX_BOXES_PER_FRAME]


# ------------------------------------------------------------------------------------------------ doctor (also `bin/dit-locate doctor`)
def doctor():
    """Facts for the Settings Check button: interpreter, imports, model folder and pin, lock, memory."""
    from . import locate_setup
    d = {"python": None, "imports": None, "model": None, "lock": {}, "memory": sample_memory()}
    py = cfg("locate_worker_python", "") or ""
    py_ok = locate_setup.python_ready(py)
    d["python"] = {"path": py, "ok": py_ok, "fix": None if py_ok else "Press Set it up on this Mac (Settings, Objects): it builds the model's Python (with torch) inside the app"}
    if d["python"]["ok"]:
        try:
            r = subprocess.run([py, "-I", "-c", "import torch, transformers, PIL, peft, einops; print(torch.__version__)"], capture_output=True, text=True, timeout=120)
            d["imports"] = {"ok": r.returncode == 0, "torch": r.stdout.strip() if r.returncode == 0 else None, "error": None if r.returncode == 0 else (r.stderr or "")[-200:]}
        except (OSError, subprocess.SubprocessError) as e:
            d["imports"] = {"ok": False, "error": str(e)[:200]}
    ok, note, ident = model_status()
    d["model"] = {"ok": ok, "note": note, "dir": cfg("locate_model_dir", ""), "identity": (ident or "")[:12]}
    d["lock"] = {"free": LL.lock_free(), "want_fresh": LL.want_fresh(), "holder_pid": LL.lock_holder_pid(), "foreign_workers": LL.foreign_workers()}
    return d


ENGINE = None                           # the Hub's engine (set by server.py in wave 2)


def on_job_complete(job_id):
    """Called when a job's copy is verified complete (where proxies are queued after an offload): the new clips enter the queue, newest first."""
    e = ENGINE
    if e is None:
        return 0
    try:
        n = e.scan_job(job_id)
        if n:
            e.wake.set()
        return n
    except Exception:                                                       # noqa: BLE001
        log.exception("locate on_job_complete")
        return 0
