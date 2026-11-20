"""Realtime progress: counters kept by the copy engine, read by the page over SSE at 4+ Hz.

Rules:
  * NO extra I/O: every figure comes from counters the engine already increments while it copies and verifies. The only
    additions are `time.monotonic()` stamps around reads and writes that happen anyway, and one `statvfs` per destination
    every few seconds (a syscall, not a disk read).
  * NO per-tick writes: nothing here touches SQLite while a job runs. One append-only `disk_speed` row per disk per job is
    written when the job ends (record_speeds).
  * A snapshot is a plain dict built under short locks; the SSE route sends it 4 times a second and skips nothing.
"""
from __future__ import annotations
import json, os, threading, time

from . import db, guard

WINDOW = 60                                   # seconds of per-disk history kept for the graph
PHASES = ("copy", "verify", "mhl", "metadata", "thumbs", "reports")
POST_PHASES = ("mhl", "metadata", "thumbs", "reports")
HUB = None                                    # set by server.py: lets dual.status() add a compact live block without importing chain


class Meter:
    """Bytes moved by one disk in one direction. 1-second buckets (last 60 s), a lifetime total, and the seconds the disk
    was actually busy (time spent inside the read/write call), so the device's own speed can be told from the pipeline's."""

    def __init__(self, durable=False):
        self.lock = threading.Lock()
        self.total = 0
        self.io_s = 0.0
        self.first = None
        self.last = None
        self.peak = 0.0
        self.sec = {}                         # int second -> [bytes, io seconds]
        # durable=True (a WRITE meter, 2026-11-11): write() only fills the page cache, so the seconds spent inside it say nothing about the disk (first real offload:
        # "3641 MB/s" onto a USB hard drive). A durable meter counts a byte only once fsync has returned for it (add_span) and spreads it over the wall time since the
        # previous sync: the rate is bytes that reached the device per second, which no disk can exceed. total still counts bytes handed to the file (progress).
        self.durable = durable
        self.dur_total = 0
        self.own_s = 0.0
        self.dur_first = None
        self.dur_last = None

    def _bump_peak(self, k):
        b = self.sec.get(k)
        if b and b[1] > 0.05 and b[0]:
            self.peak = max(self.peak, b[0] / b[1] / 1e6)

    def add_span(self, n, t0, t1):
        """n bytes are durable now (fsync returned at monotonic t1); they were on their way since t0. Spread over the seconds t0..t1 in proportion to the overlap."""
        if n <= 0 or t1 <= t0:
            return
        with self.lock:
            if self.dur_first is None:
                self.dur_first = t0
            self.dur_last = t1
            self.last = t1
            span = t1 - t0
            for s in range(int(t0), int(t1) + 1):
                ov = min(t1, s + 1.0) - max(t0, float(s))
                if ov <= 0:
                    continue
                b = self.sec.get(s)
                if b is None:
                    for old in [k for k in self.sec if k < int(t1) - WINDOW - 2]:
                        del self.sec[old]
                    b = self.sec[s] = [0, 0.0]
                b[0] += n * ov / span
                b[1] += ov
                self._bump_peak(s)
            self.dur_total += n

    def add(self, n, secs=0.0, now=None):
        now = time.monotonic() if now is None else now
        s = int(now)
        if self.durable:                       # bytes handed to the file: progress only. Rates come from add_span.
            with self.lock:
                if self.first is None:
                    self.first = now
                self.total += n
                self.own_s += secs                 # time this destination kept the copy loop busy (write calls, its limit's wait, fsync): who is the slower of two, never a rate shown
            return
        with self.lock:
            if self.first is None:
                self.first = now
            self.last = now
            b = self.sec.get(s)
            if b is None:
                for old in [k for k in self.sec if k < s - WINDOW - 2]:
                    del self.sec[old]
                b = self.sec[s] = [0, 0.0]
            b[0] += n
            b[1] += secs
            self.total += n
            self.io_s += secs
            self._bump_peak(s)                # a running maximum: the 60-second bucket window forgets, the peak must not

    def series(self, now=None):
        """The disk's own MB/s (bytes per second spent inside its calls) for each of the last WINDOW seconds, oldest first; 0 = idle.
        The running second is the last value and still partial."""
        s = int(time.monotonic() if now is None else now)
        with self.lock:
            out = []
            for k in range(s - WINDOW + 1, s + 1):
                b, t = self.sec.get(k, (0, 0.0))
                out.append(round(b / t / 1e6, 1) if b and t > 0.002 else 0.0)
            return out

    def now_mbs(self, now=None):
        """Throughput over the last 3 whole seconds."""
        s = int(time.monotonic() if now is None else now)
        with self.lock:
            return sum(self.sec.get(k, (0, 0))[0] for k in (s - 3, s - 2, s - 1)) / 3.0 / 1e6

    def dev_mbs(self, now=None):
        """The disk's own speed: bytes per second of time spent inside its read/write calls over the last 8 s (falls back to the
        lifetime figure). This is what a bottleneck is judged on, not what the pipeline manages as a whole."""
        s = int(time.monotonic() if now is None else now)
        with self.lock:
            b = sum(self.sec.get(k, (0, 0))[0] for k in range(s - 8, s + 1))
            t = sum(self.sec.get(k, (0, 0))[1] for k in range(s - 8, s + 1))
            if t < 0.002:
                b, t = self.total, self.io_s
        return b / t / 1e6 if t > 0.002 else 0.0

    def avg_mbs(self):
        """Average of the disk's own speed over the job (bytes per busy second). Falls back to wall-clock only when no call time was taken."""
        with self.lock:
            if self.durable:
                span = (self.dur_last or 0) - (self.dur_first or 0)
                return self.dur_total / span / 1e6 if span > 0.05 else 0.0
            if self.first is None or self.total == 0:
                return 0.0
            if self.io_s > 0.002:
                return self.total / self.io_s / 1e6
            span = max((self.last or self.first) - self.first, 1.0)
            return self.total / span / 1e6

    def peak_mbs(self):
        with self.lock:
            return round(max([v[0] / v[1] / 1e6 for v in self.sec.values() if v[1] > 0.05 and v[0]] + [self.peak]), 1)

    def lifetime_dev_mbs(self):
        with self.lock:
            return self.total / self.io_s / 1e6 if self.io_s > 0.002 else 0.0


def _eta(rem, rate):
    return int(rem / rate) if rate and rate > 1e5 and rem > 0 else (0 if rem <= 0 else None)


class Telemetry:
    """Everything one running job knows about itself. Created with the job's Progress and read by snapshot()."""

    def __init__(self, job_id=None):
        self.job_id = job_id
        self.lock = threading.Lock()
        self.started = time.time()
        self.t0 = time.monotonic()
        self.meters = {}                      # "src" / "w:A" / "v:A" / "vs" -> Meter
        self.phase_state = {p: {"state": "pending", "t0": None, "t1": None, "items": 0, "of": 0} for p in PHASES}
        self.key = None
        self.file = {"name": None, "idx": 0, "of": 0, "size": 0, "done": 0}
        self.vfile = {}                       # role -> file being read back
        self.vcount = {}                      # role -> files verified so far
        self.fstate = {}                      # rel -> {role: state}
        self.recent = []                      # last finished files: (rel, size, {role: state})
        self.disks = {}                       # "src" / role -> {name, bus, fs, mount, capacity, free_start, key}
        self.hist = {}                        # disk key -> (avg MB/s, runs) from earlier jobs
        self.need = {}                        # role -> bytes still to write when the job started
        self.free_cache = {}                  # role -> (t, free bytes)
        self.clip = {"n": 0, "bitrate_mbps": None, "max_bitrate_mbps": None}
        self.paused = False
        self.final = None
        self.card = None

    def meter(self, k):
        m = self.meters.get(k)
        if m is None:
            with self.lock:
                m = self.meters.setdefault(k, Meter(durable=str(k).startswith("w:")))
        return m

    # ---- phases ----
    def phase(self, name, of=0):
        now = time.time()
        with self.lock:
            for p in PHASES:
                s = self.phase_state[p]
                if s["state"] == "active" and p != name:
                    s["state"], s["t1"] = "done", now
            s = self.phase_state[name]
            if s["state"] != "active":
                s.update(state="active", t0=s["t0"] or now, t1=None)
            if of:
                s["of"] = of
            self.key = name

    def finish_phase(self, name, skipped=False):
        with self.lock:
            s = self.phase_state[name]
            s.update(state="skipped" if skipped else "done", t0=s["t0"] or time.time(), t1=time.time())

    def close(self):
        """The job is over: a phase still active is done, one never reached was skipped (e.g. metadata already existed)."""
        now = time.time()
        with self.lock:
            for p in PHASES:
                s = self.phase_state[p]
                if s["state"] == "active":
                    s["state"], s["t1"] = "done", now
                elif s["state"] == "pending":
                    s["state"] = "skipped"

    def item(self, name, n=1):
        with self.lock:
            self.phase_state[name]["items"] += n

    # ---- files ----
    def begin_file(self, rel, size, idx, of):
        self.file = {"name": rel, "idx": idx, "of": of, "size": size, "done": 0}

    def file_bytes(self, n):
        self.file["done"] += n

    def mark(self, rel, role, state):
        with self.lock:
            d = self.fstate.setdefault(rel, {})
            d[role] = state
            if state == "verified":
                self.vcount[role] = self.vcount.get(role, 0) + 1

    def files_listing(self, limit=500):
        with self.lock:
            items = list(self.fstate.items())[-limit:]
        return [{"rel": r, "copies": s} for r, s in items]

    # ---- reading ----
    def _free(self, role):
        d = self.disks.get(role) or {}
        mount = d.get("mount")
        if not mount:
            return None
        t, v = self.free_cache.get(role, (0, None))
        if time.monotonic() - t > 4:
            try:
                v = guard.free_bytes(mount)
            except Exception:
                v = None
            self.free_cache[role] = (time.monotonic(), v)
        return v

    def snapshot(self, prog):
        """prog = the engine.Progress that owns this Telemetry (for the byte counters it already keeps)."""
        now = time.monotonic()
        el = now - self.t0
        total = max(prog.total, 0)
        roles = sorted(r for r in self.disks if r != "src")
        n = max(len(roles), 1)
        src, vs = self.meter("src"), self.meter("vs")
        wm = {r: self.meter("w:" + r) for r in roles}
        vm = {r: self.meter("v:" + r) for r in roles}
        with self.lock:
            ph = {k: dict(v) for k, v in self.phase_state.items()}
            key = self.key
        # per-phase bars -------------------------------------------------------------------------------------------
        copy_done = prog.copy_done
        ver_done = sum(prog.verify_done.values()) + prog.src_done
        ver_total = total * n + (total if prog.parts and prog.parts > n + 1 else 0)
        copy_rate = src.now_mbs(now) * 1e6
        ver_rate = sum(m.now_mbs(now) for m in vm.values()) * 1e6 + vs.now_mbs(now) * 1e6
        phases = []
        for p in PHASES:
            s = ph[p]
            if p == "copy":
                of, done, frac, rate = total, copy_done, (copy_done / total if total else 0.0), copy_rate
            elif p == "verify":
                of, done, frac, rate = ver_total, ver_done, (min(ver_done / ver_total, 1.0) if ver_total else 0.0), ver_rate
            else:
                of, done = s["of"], s["items"]
                frac = 1.0 if s["state"] in ("done", "skipped") else (min(done / of, 1.0) if of else 0.0)
                rate = 0
            if s["state"] in ("done", "skipped"):
                frac = 1.0
            t_el = ((s["t1"] or time.time()) - s["t0"]) if s["t0"] else 0
            phases.append({"key": p, "state": s["state"], "frac": round(frac, 4), "bytes_done": done if p in ("copy", "verify") else None, "bytes_total": of if p in ("copy", "verify") else None,
                           "items": s["items"] if p not in ("copy", "verify") else None, "elapsed": round(t_el, 1), "mbs": round(rate / 1e6, 1) if p in ("copy", "verify") else None,
                           "eta": _eta(max(of - done, 0), rate) if p in ("copy", "verify") and s["state"] == "active" else None})
        # overall ------------------------------------------------------------------------------------------------
        w = {"copy": 0.45, "verify": 0.45, "mhl": 0.03, "metadata": 0.03, "thumbs": 0.02, "reports": 0.02}
        overall = sum(w[x["key"]] * x["frac"] for x in phases)
        eta_total = None
        cop, ver = phases[0], phases[1]
        if key == "copy" or key is None:
            devw = [m.lifetime_dev_mbs() for m in wm.values() if m.lifetime_dev_mbs() > 0]
            est_v = (min(devw) * 1e6) if devw else copy_rate        # reading back is at least as fast as writing: a stated estimate
            if cop["eta"] is not None and est_v:
                eta_total = cop["eta"] + int((ver_total - ver_done) / max(est_v * n, 1))
        elif key == "verify" and ver["eta"] is not None:
            eta_total = ver["eta"]
        elif key in POST_PHASES:
            eta_total = 10
        # destinations ------------------------------------------------------------------------------------------
        dests = []
        for r in roles:
            d = self.disks[r]
            m, v = wm[r], vm[r]
            free = self._free(r)
            written = m.total
            remaining = max(self.need.get(r, total) - written, 0)
            ver_r = prog.verify_done.get(r, 0)
            dests.append({"role": r, "name": d.get("name"), "bus": d.get("bus"), "fs": d.get("fs"), "mount": d.get("mount"),
                          "written": written, "of": self.need.get(r, total), "write_mbs": round(m.now_mbs(now), 1), "write_dev_mbs": round(m.dev_mbs(now), 1),
                          "verified_bytes": ver_r, "verify_mbs": round(v.now_mbs(now), 1), "verify_files": self.vcount.get(r, 0),
                          "frac": round(min((written + ver_r) / max(self.need.get(r, total) * 2, 1), 1.0), 4), "free": free, "free_after": (free - remaining) if free is not None else None})
        # disks (graph data) ------------------------------------------------------------------------------------
        disks = []
        def disk(label, role, d, direction, meter):
            avg = meter.avg_mbs()
            hist = self.hist.get(self._hkey(d, direction))
            now_m = meter.now_mbs(now)                      # ONE measure for every figure of the panel and the bottleneck line: bytes moved in the last 3 whole seconds
            slow = bool(hist and hist[0] > 0 and meter.total > 64e6 and el > 5 and now_m < 0.7 * hist[0] and now_m > 0)
            pk = round(max(meter.peak_mbs(), now_m, avg), 1)          # the peak is never below the average or the value shown now
            disks.append({"id": "%s:%s" % (role, direction), "role": role, "label": label, "dir": direction, "bus": d.get("bus"), "fs": d.get("fs"), "name": d.get("name"),
                          "now": round(now_m, 1), "avg": round(avg, 1), "peak": pk, "series": meter.series(now), "history_avg": round(hist[0], 1) if hist else None,
                          "history_runs": hist[1] if hist else 0, "slow": slow, "bytes": meter.total})
        if "src" in self.disks:
            disk("Card " + (self.disks["src"].get("name") or ""), "src", self.disks["src"], "read", src)
        for r in roles:
            disk("Copy %s %s" % (r, self.disks[r].get("name") or ""), r, self.disks[r], "write", wm[r])
            if vm[r].total:
                disk("Copy %s read-back" % r, r, self.disks[r], "read", vm[r])
        # bottleneck --------------------------------------------------------------------------------------------
        bott = self._bottleneck(src, wm, vm, key, now)
        # data ---------------------------------------------------------------------------------------------------
        moved = copy_done
        active = max(copy_rate, 1.0)
        gb_min = (moved / max((src.last or now) - (src.first or now), 1.0)) * 60 / 1e9 if src.first else 0.0
        data = {"volume": total, "volume_written": sum(m.total for m in wm.values()), "gb_per_min": round(gb_min, 2), "gb_per_min_now": round(copy_rate * 60 / 1e9, 2),
                "clip_bitrate_mbps": self.clip["bitrate_mbps"], "clip_bitrate_max_mbps": self.clip["max_bitrate_mbps"], "clips": self.clip["n"]}
        avg_all = (copy_done / max((src.last or now) - (src.first or now), 1.0)) if src.first else 0.0
        out = {"job_id": self.job_id, "phase": key, "phases": phases, "overall": round(overall, 4), "elapsed": round(el, 1), "eta": eta_total,
               "mbs_now": round(copy_rate / 1e6 if key in (None, "copy") else ver_rate / 1e6, 1), "mbs_avg": round(avg_all / 1e6, 1),
               "bytes": {"done": copy_done, "total": total}, "files": {"done": prog.files_done, "total": prog.files_total},
               "file": dict(self.file), "vfile": dict(self.vfile), "dests": dests, "disks": disks, "bottleneck": bott, "data": data,
               "paused": self.paused, "recent": self.recent[-12:], "now": time.time()}
        return out

    def _hkey(self, d, direction):
        return "%s|%s" % (d.get("key") or d.get("name"), direction)

    def _bottleneck(self, src, wm, vm, key, now):
        if key == "verify":
            c = [(("Copy %s read-back" % r), m.now_mbs(now)) for r, m in vm.items() if m.total and m.now_mbs(now) > 0.05]
            if not c:
                return None
            lim = min(c, key=lambda x: x[1])
            return {"text": "read-back limited by %s %d MB/s" % (lim[0].replace(" read-back", ""), lim[1]), "limiter": lim[0], "mbs": round(lim[1], 1), "reader_mbs": None}
        if not src.total:
            return None
        rd = src.now_mbs(now); rd_cap = src.dev_mbs(now)      # shown: bytes moved (same as the card panel); judged: what the reader gives while it is reading
        # the numbers are the real ones: the reader's busy rate and what each copy drive has made durable (fsync) per second. The copy loop is serial, so every drive's delivered
        # rate is the whole pipeline's: the card reader limits when the drives deliver about what the reader gives; otherwise the drive that kept the loop busiest limits.
        dl = [(r, m.now_mbs(now), (m.dur_total / m.own_s / 1e6) if m.own_s > 0.01 else 0.0) for r, m in wm.items() if m.total]
        best = max([x[1] for x in dl] + [0.0])
        if rd <= 0.05 and best <= 0.05:
            return None                           # nothing is moving (a finished or idle job): no "limited by ... 0.0 MB/s"
        if not dl or rd <= 0 or rd_cap <= 0 or best >= 0.85 * rd_cap:
            return {"text": "reader %d MB/s, limited by the card reader" % rd, "limiter": "the card reader", "mbs": round(rd, 1), "reader_mbs": round(rd, 1)}
        r, dm, _ = min(dl, key=lambda x: x[2] if x[2] > 0 else 1e12)
        return {"text": "reader %d MB/s, limited by Copy %s %d MB/s" % (rd, r, dm), "limiter": "Copy %s" % r, "mbs": round(dm, 1), "reader_mbs": round(rd, 1)}


# ----------------------------------------------------------------------------------------------------------------------
# hub-level: all running jobs, the queue, finished-job summaries, the peer
# ----------------------------------------------------------------------------------------------------------------------
_queue_cache = [0.0, []]
_peer = {"live": None, "seen": None}          # filled by dual.NodeSync from the peer's status block


def queue():
    if time.monotonic() - _queue_cache[0] > 2.0:
        rows = db.q("SELECT id,state,reason,source_name,card_label,total_bytes,total_files FROM job WHERE state IN ('queued','waiting','paused','blocked') ORDER BY id LIMIT 20")
        _queue_cache[:] = [time.monotonic(), rows]
    return _off_the_list(_queue_cache[1], "id")


def _off_the_list(rows, key):
    """A job taken off the list from the phone ("Remove from list", dit/phoneops.py) is not shown here. A display filter only: the job row, its files and its reports stay."""
    try:
        from . import phoneops
        gone = phoneops.dismissed_ids()
    except Exception:
        return rows
    return [r for r in rows if r.get(key) not in gone] if gone else rows


_needs_cache = [0.0, []]


def needs():
    """Jobs whose copies are verified but whose ASC MHL failed: they stay on the page with a Retry button until the MHL is redone (also after a restart)."""
    if time.monotonic() - _needs_cache[0] > 2.0:
        rows = db.q("SELECT id,state,reason,source_name,card_label FROM job WHERE state='mhl_error' ORDER BY id DESC LIMIT 10")
        _needs_cache[:] = [time.monotonic(), rows]
    return _off_the_list(_needs_cache[1], "id")


def verdict(job):
    """Final line for a finished job: safe to eject, or attention."""
    s = job["state"]
    if s == "done":
        return {"kind": "safe", "text": "Safe to eject: 2 verified copies"}
    if s in ("one_copy", "attention", "mhl_error", "failed", "blocked"):
        return {"kind": "attention", "text": (job.get("reason") or s)}
    return None


def snapshot(hub):
    jobs = []
    running = dict(getattr(hub, "running", {}) or {})
    for jid, r in running.items():
        prog = r.get("progress")
        if prog is None or not getattr(prog, "tele", None):
            continue
        s = prog.tele.snapshot(prog)
        s.update(state="running", card=prog.tele.card, verdict=None)
        jobs.append(s)
    finals = dict(getattr(hub, "finals", {}) or {})
    done = []
    for jid, f in sorted(finals.items(), reverse=True)[:6]:
        if jid in running:
            continue
        done.append(f)
    done = _off_the_list(done, "job_id")
    return {"t": time.time(), "jobs": jobs, "finished": done, "queue": queue(), "needs": needs(), "peer": peer_view()}


_shared = {"t": 0.0, "snap": None, "lock": threading.Lock()}


def shared_snapshot(hub, max_age=0.15):
    """One snapshot serves every open page for max_age seconds, so ten browsers cost the same as one."""
    with _shared["lock"]:
        if _shared["snap"] is None or time.monotonic() - _shared["t"] > max_age:
            _shared["snap"], _shared["t"] = snapshot(hub), time.monotonic()
        return _shared["snap"]


def compact(hub):
    """What the other Mac gets in /api/node/status: one small line per running job, no series."""
    out = []
    for jid, r in dict(getattr(hub, "running", {}) or {}).items():
        prog = r.get("progress")
        if prog is None or not getattr(prog, "tele", None):
            continue
        s = prog.tele.snapshot(prog)
        out.append({"job_id": jid, "card": prog.tele.card, "phase": s["phase"], "overall": s["overall"], "mbs_now": s["mbs_now"], "eta": s["eta"],
                    "bytes": s["bytes"], "files": s["files"], "bottleneck": (s["bottleneck"] or {}).get("text"), "elapsed": s["elapsed"],
                    "phases": [{"key": p["key"], "state": p["state"], "frac": p["frac"]} for p in s["phases"]]})
    return out


def peer_view():
    if _peer["seen"] is None:
        return None
    return {"live": _peer["live"] or [], "seen": _peer["seen"], "age_s": round(time.time() - _peer["seen"], 1)}


def note_peer(live):
    _peer["live"], _peer["seen"] = live, time.time()


def keep_final(hub, job_id, prog):
    """Freeze the last snapshot of a finished job so the page can still show its verdict and graph after the engine is gone."""
    try:
        prog.tele.close()
        f = prog.tele.snapshot(prog)
        f["phase"] = "done"
        j = db.one("SELECT state,reason FROM job WHERE id=?", (job_id,)) or {}
        f.update(state=j.get("state"), card=prog.tele.card, verdict=verdict(j))
        d = getattr(hub, "finals", None)
        if d is None:
            d = hub.finals = {}
        d[job_id] = f
        for k in sorted(d)[:-10]:
            del d[k]
    except Exception:
        pass


# ----------------------------------------------------------------------------------------------------------------------
# disk speed history: ONE append-only row per disk per direction per job, written when the job ends
# ----------------------------------------------------------------------------------------------------------------------
def history_for(keys):
    out = {}
    frm = db.get_setting("write_hist_from", None)
    if not frm:                                                    # first use of this build on this Mac: write speeds stored by the older build (measured in the page cache) are never offered
        frm = db.now(); db.set_setting("write_hist_from", frm)
    for k in keys:
        rows = db.q("SELECT avg_mbs FROM disk_speed WHERE disk_key=? AND direction=? AND (direction!='write' OR ts>=?) ORDER BY id DESC LIMIT 20", tuple(k.split("|")) + (frm,))      # write rows before the durable meter counted page-cache bytes ('usual 2323 MB/s' on a USB hard drive): ignored
        if rows:
            out[k] = (sum(r["avg_mbs"] for r in rows) / len(rows), len(rows))
    return out


def record_speeds(job_id, prog):
    t = getattr(prog, "tele", None)
    if not t:
        return 0
    n = 0
    for k, m in list(t.meters.items()):
        if m.total < 1_000_000:
            continue
        if k == "src":
            disk, direction = t.disks.get("src"), "read"
        elif k == "vs":
            continue
        elif k.startswith("w:"):
            disk, direction = t.disks.get(k[2:]), "write"
        elif k.startswith("v:"):
            disk, direction = t.disks.get(k[2:]), "read"
        else:
            continue
        if not disk:
            continue
        db.run("INSERT INTO disk_speed(ts,job_id,disk_key,disk_name,role,direction,bytes,io_secs,avg_mbs,peak_mbs,bus,fs) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (db.now(), job_id, disk.get("key") or disk.get("name"), disk.get("name"), "src" if k == "src" else k[2:], direction, m.total, round(m.io_s, 3),
                round(m.avg_mbs(), 1), m.peak_mbs(), disk.get("bus"), disk.get("fs")))
        n += 1
    return n


def disk_meta(v):
    """The bits of a volume the page shows. `v` is the dict volumes.py keeps per mount: no new probing."""
    if not v:
        return {}
    return {"name": v.get("name"), "bus": v.get("bus"), "fs": v.get("fs"), "mount": v.get("mount"), "capacity": v.get("capacity"),
            "key": v.get("hw_serial") or v.get("volume_uuid") or v.get("name")}
