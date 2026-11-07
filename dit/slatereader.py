"""Slate reader: after a clip is copied and verified, look for a clapperboard in it, in the background, and read scene / shot / take (plus roll, camera, date ...).

  * Runs on ONE low-priority worker thread, and waits while any offload is running, so it never slows the copy. It reads the VERIFIED COPY, never the card.
  * Frames: the first ~10 s and the last ~10 s of each video clip, 2 per second (ffmpeg, as for the thumbnails; BRAW through tools/dit-braw-frame.cpp because ffmpeg
    cannot decode it). An audio clap spike, when there is one, decides which frames are read first (the slate is on screen just before it).
  * OCR: native macOS Vision (tools/dit-slate-ocr.swift): free, offline, boxes + handwriting. A frame whose text has slate labels is a slate frame; the values
    are taken by POSITION next to each label (dit/slateparse.py). Upside-down boards are read again rotated.
  * Result: scene / shot / take are written into the clip's slate fields ONLY where nothing is set yet (a value a person typed, or cleared, is never touched),
    marked "src": "slate" with a confidence. The rest (roll, camera, date, production, director, DOP, timecode), the raw OCR text, a per-field confidence and a
    small thumbnail of the slate frame go into the clip record under "slate_read". No slate found: nothing is written to the clip.
Setting `read_slates` (default ON). Frames never touch a disk: they travel through pipes, so there is nothing to clean up."""
from __future__ import annotations
import array, hashlib, json, logging, os, queue, struct, subprocess, threading, time
from . import config, db, dual, meta, node, slateparse

log = logging.getLogger("dit.slate")
TOOLS_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
HEAD_S = TAIL_S = 10.0
RATE = 2.0                      # frames per second sampled in the head and tail windows
FRAME_W = 1280
HI_W = 2560                     # the second look at a frame that showed labels but lost a value
THUMB_W = 480
BATCH = 6                       # frames per OCR call (early stop between batches)
BUSY_POLL = 3.0                 # seconds between looks at whether an offload is still running
NICE = ["/usr/bin/nice", "-n", "12"]
BRAW_LIBS = ("/Applications/Blackmagic RAW/Blackmagic RAW SDK/Mac/Libraries", "/Applications/Blackmagic RAW/Blackmagic RAW Player.app/Contents/Frameworks")
BRAW_INC = "/Applications/Blackmagic RAW/Blackmagic RAW SDK/Mac/Include"
NO_FRAMES = {".mp3", ".wav", ".aac", ".m4a", ".bwf"} | meta.STILL_EXT
NO_DECODER = {".r3d", ".arx", ".ari", ".crm"}          # no frame decoder on this Mac for these (the clip is skipped without any message)

_build_lock = threading.Lock()
_failed = {}                    # tool name -> time of the last failed build (retry after 10 minutes)


class Unavailable(Exception):
    """A needed tool is missing or would not build; the clip is left alone."""


# ---------------------------------------------------------------------------------------------------------------- tools
def _src_id(p):
    try:
        return hashlib.sha1(open(p, "rb").read()).hexdigest()[:8]
    except OSError:
        return None


def braw_lib():
    return next((d for d in BRAW_LIBS if os.path.isdir(os.path.join(d, "BlackmagicRawAPI.framework"))), None)


def tool(name):
    """Path of the helper binary ('ocr' or 'braw'), built from tools/ on first use into <state>/tools/ (so it matches this Mac and this source)."""
    env = os.environ.get("DIT_SLATE_OCR" if name == "ocr" else "DIT_BRAW_FRAME")
    if env:
        return env if os.access(env, os.X_OK) else None
    src = os.path.join(TOOLS_SRC, "dit-slate-ocr.swift" if name == "ocr" else "dit-braw-frame.cpp")
    sid = _src_id(src)
    if not sid:
        return None
    out = os.path.join(config.STATE_DIR, "tools", "%s-%s" % (name, sid))
    if os.access(out, os.X_OK):
        return out
    if time.time() - _failed.get(name, 0) < 600:
        return None
    with _build_lock:
        if os.access(out, os.X_OK):
            return out
        try:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            tmp = out + ".new"
            if name == "ocr":
                cmd = ["/usr/bin/swiftc", "-O", src, "-o", tmp]
            else:
                sdk_inc = BRAW_INC
                disp = os.path.join(sdk_inc, "BlackmagicRawAPIDispatch.cpp")
                if not os.path.isfile(disp):
                    raise Unavailable("Blackmagic RAW SDK not installed")
                cmd = ["/usr/bin/clang++", "-std=c++11", "-O2", "-w", "-I", sdk_inc, "-o", tmp, src, disp, "-framework", "CoreFoundation", "-framework", "CoreServices",
                       "-framework", "ImageIO", "-framework", "CoreGraphics"]
            r = subprocess.run(cmd, capture_output=True, timeout=300)
            if r.returncode or not os.path.isfile(tmp):
                raise Unavailable("build failed: %s" % r.stderr.decode(errors="replace")[-300:])
            os.rename(tmp, out)
            return out
        except (Unavailable, OSError, subprocess.SubprocessError) as e:
            _failed[name] = time.time()
            log.warning("slate reader: helper %s not available: %s", name, e)
            return None


def build_tools():
    """For install.sh: build both helpers now, so the first card does not wait. Returns {name: path or None}."""
    return {n: tool(n) for n in ("ocr", "braw")}


# ---------------------------------------------------------------------------------------------------------------- frames
def _split_jpegs(data):
    out, pos = [], 0
    while True:
        e = data.find(b"\xff\xd9", pos)
        if e < 0:
            break
        out.append(data[pos:e + 2])
        pos = e + 2
    return out


def _run(cmd, timeout, inp=None):
    try:
        r = subprocess.run(NICE + cmd, input=inp, capture_output=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else None
    except (subprocess.TimeoutExpired, OSError):
        return None


class FfmpegSource:
    kind = "ffmpeg"

    def __init__(self, path, tech):
        self.path, self.ff = path, meta.tool("ffmpeg")
        self.duration = float(tech.get("duration") or 0) or None
        if not self.ff:
            raise Unavailable("no ffmpeg")

    def frames(self, start, dur, rate=RATE):
        data = _run([self.ff, "-v", "error", "-nostdin", "-ss", "%.3f" % max(0, start), "-t", "%.3f" % dur, "-i", self.path, "-an", "-sn", "-vf",
                     "fps=%s,scale=%d:-2" % (rate, FRAME_W), "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "3", "pipe:1"], 120)
        return [(start + i / rate, j) for i, j in enumerate(_split_jpegs(data or b""))]

    def frame_at(self, t, hi=False):
        data = _run([self.ff, "-v", "error", "-nostdin", "-ss", "%.3f" % max(0, t), "-i", self.path, "-an", "-sn", "-frames:v", "1", "-vf",
                     "scale=%d:-2:flags=lanczos" % (HI_W if hi else FRAME_W), "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "2", "pipe:1"], 120)
        j = _split_jpegs(data or b"")
        return j[0] if j else None

    def clap(self, start, dur):
        """Time (s) of the loudest sudden sound in the window, or None: a clapperboard's clap. Cheap: 8 kHz mono, 10 ms windows."""
        raw = _run([self.ff, "-v", "error", "-nostdin", "-ss", "%.3f" % max(0, start), "-t", "%.3f" % dur, "-i", self.path, "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1"], 60)
        if not raw or len(raw) < 1600:
            return None
        a = array.array("h")
        a.frombytes(raw[: len(raw) // 2 * 2])
        win = 80
        e = [sum(abs(x) for x in a[i:i + win]) / win for i in range(0, len(a) - win, win)]
        best, at = 0.0, None
        for i in range(25, len(e)):
            base = sum(e[i - 25:i - 3]) / 22 + 20
            if e[i] >= 400 and e[i] / base >= 15 and e[i] > best:                # a sharp rise out of near-quiet, not just loud
                best, at = e[i], i
        return None if at is None else start + at * win / 8000.0


class BrawSource:
    kind = "braw"

    def __init__(self, path, tech):
        self.path, self.exe, self.lib = path, tool("braw"), braw_lib()
        if not self.exe or not self.lib:
            raise Unavailable("no BRAW frame tool")
        out = _run([self.exe, self.lib, path, "info"], 60)
        try:
            j = json.loads(out)
        except (TypeError, ValueError):
            raise Unavailable("cannot open BRAW clip")
        self.n, self.fps = int(j["frames"]), float(j["fps"] or 25)
        self.duration = self.n / self.fps if self.fps else None

    def frames(self, start, dur, rate=RATE):
        idx = []
        for k in range(int(dur * rate) + 1):
            t = start + k / rate
            if t > start + dur or t > (self.n - 1) / self.fps:
                break
            i = min(self.n - 1, int(round(t * self.fps)))
            if not idx or idx[-1][1] != i:
                idx.append((t, i))
        out = []
        for lo in range(0, len(idx), 12):                              # a few tool calls, each opens the clip once
            chunk = idx[lo:lo + 12]
            data = _run([self.exe, self.lib, self.path, "frames", ",".join(str(i) for _, i in chunk)], 180) or b""
            pos, k = 0, 0
            while pos + 4 <= len(data) and k < len(chunk):
                n = struct.unpack(">I", data[pos:pos + 4])[0]
                if n:
                    out.append((chunk[k][0], data[pos + 4:pos + 4 + n]))
                pos, k = pos + 4 + n, k + 1
        return out

    def frame_at(self, t, hi=False):
        i = min(self.n - 1, max(0, int(round(t * self.fps))))
        data = _run([self.exe, self.lib, self.path, "frames", str(i)] + (["hi"] if hi else []), 180) or b""
        n = struct.unpack(">I", data[:4])[0] if len(data) >= 4 else 0
        return data[4:4 + n] if n else None

    def clap(self, start, dur):
        return None


def source_for(path, tech):
    ext = os.path.splitext(path)[1].lower()
    if ext in NO_FRAMES or ext in NO_DECODER:
        return None
    return BrawSource(path, tech) if ext == ".braw" else FfmpegSource(path, tech)


# ---------------------------------------------------------------------------------------------------------------- OCR
def ocr(images, orient="up"):
    """[jpeg bytes] -> [list of OCR words] (same order). Raises Unavailable when the helper is missing."""
    exe = tool("ocr")
    if not exe:
        raise Unavailable("OCR helper not available")
    buf = b"".join(struct.pack(">I", len(b)) + b for b in images)
    try:
        r = subprocess.run(NICE + [exe, "--orient", orient], input=buf, capture_output=True, timeout=60 + 8 * len(images))
    except (subprocess.TimeoutExpired, OSError) as e:
        raise Unavailable("OCR failed: %s" % e)
    out = {}
    for ln in r.stdout.decode(errors="replace").splitlines():
        try:
            j = json.loads(ln)
        except ValueError:
            continue
        out[j.get("i")] = j.get("obs") or []
    return [out.get(i, []) for i in range(len(images))]


class _Run:
    """What one clip's reading has seen so far: every frame that showed slate labels (`seen`), and every reading that was a slate (`reads`)."""

    def __init__(self):
        self.seen, self.reads, self.claps = [], [], {}

    def note(self, cand):
        p = cand["parsed"]
        if p["families"] >= 2:
            self.seen.append(cand)
        if p["is_slate"]:
            self.reads.append(cand)

    def agreed(self):
        """Two readings of the same complete scene / shot / take: enough, stop looking."""
        c = {}
        for r in self.reads:
            f = r["parsed"]["fields"]
            if all(k in f for k in slateparse.CORE):
                key = tuple(f[k]["v"] for k in slateparse.CORE)
                c[key] = c.get(key, 0) + 1
        return max(c.values(), default=0) >= 2

    def complete(self):
        return any(all(k in r["parsed"]["fields"] for k in slateparse.CORE) for r in self.reads)


def consensus(reads):
    """Several readings of one slate -> (fields, best reading). Per field the value most readings agree on; the confidence is the mean confidence of those readings
    times their share (a value read once is a little less sure than one read twice); a field the readings disagree on (no value has half the votes) is dropped.
    The best reading is the one that carries most of the agreed values, then the highest score."""
    if not reads:
        return None, None
    out = {}
    for k in {k for r in reads for k in r["parsed"]["fields"]}:
        votes = {}
        for r in reads:
            v = r["parsed"]["fields"].get(k)
            if v:
                votes.setdefault(v["v"], []).append(v)
        val, vs = max(votes.items(), key=lambda kv: (len(kv[1]), sum(x["conf"] for x in kv[1])))
        have = sum(len(x) for x in votes.values())
        share = len(vs) / have
        if len(votes) > 1 and share <= 0.5:
            continue
        out[k] = {"v": val, "conf": round(sum(x["conf"] for x in vs) / len(vs) * share * (1.0 if len(vs) >= 2 else 0.85), 2), "how": vs[0]["how"], "votes": len(vs), "of": have}
    if not any(k in out for k in slateparse.CORE):
        return None, None
    best = max(reads, key=lambda r: (sum(1 for k, v in r["parsed"]["fields"].items() if out.get(k, {}).get("v") == v["v"]), r["parsed"]["score"]))
    return out, best


def _scan(frames, ocr_fn, region, stats, run):
    """Read frames (already in priority order); every frame is noted in `run`. Stops once two readings agree on a complete slate."""
    for lo in range(0, len(frames), BATCH):
        batch = frames[lo:lo + BATCH]
        up = ocr_fn([j for _, j in batch], "up")
        stats["ocr_calls"] += 1
        stats["frames"] += len(batch)
        flips = []
        for (t, j), obs in zip(batch, up):
            p = slateparse.parse_frame(obs)
            run.note({"t": round(t, 2), "region": region, "upside_down": False, "parsed": p, "jpeg": j})
            if p["try_flip"]:
                flips.append((t, j))
        if flips:
            down = ocr_fn([j for _, j in flips], "down")
            stats["ocr_calls"] += 1
            stats["frames"] += len(flips)
            for (t, j), obs in zip(flips, down):
                run.note({"t": round(t, 2), "region": region, "upside_down": True, "parsed": slateparse.parse_frame(obs), "jpeg": j})
        if run.agreed():
            break


def _sharper(src, ocr_fn, stats, run):
    """A lone digit (take 4) is the first thing OCR drops at 1280 px. The frames that showed slate labels are cut again at twice the size and read once more,
    plain and with more contrast (chalk, faded marker). At most two frames, only when no complete slate has been read twice."""
    if run.agreed() or not run.seen:
        return
    order = {}
    for c in sorted(run.seen, key=lambda c: (-c["parsed"]["families"], -c["parsed"]["score"])):
        order.setdefault(round(c["t"] / 2), c)                    # one frame per 2-second stretch
    for c in list(order.values())[:2]:
        hi = src.frame_at(c["t"], hi=True)
        if not hi:
            continue
        orient = "down" if c["upside_down"] else "up"
        for variant in (hi, None):
            img = variant or _enhance(hi)
            if not img:
                break
            stats["ocr_calls"] += 1
            stats["frames"] += 1
            run.note({"t": c["t"], "region": c["region"], "upside_down": c["upside_down"], "parsed": slateparse.parse_frame(ocr_fn([img], orient)[0]), "jpeg": hi})
            if run.agreed():
                return


def _enhance(jpeg):
    ff = meta.tool("ffmpeg")
    return _run([ff, "-v", "error", "-nostdin", "-i", "pipe:0", "-vf", "eq=contrast=1.6:saturation=0,unsharp=5:5:1.2", "-frames:v", "1", "-f", "mjpeg", "-q:v", "2", "pipe:1"], 30, inp=jpeg) if ff else None


def read_clip(path, tech, ocr_fn=None, source=None):
    """Look for a slate in one clip file. -> {"frame": {t, region, upside_down, jpeg}, "parsed": {...}, "stats": {...}} or None (no slate / nothing to read)."""
    t0 = time.time()
    src = source or source_for(path, tech)
    if src is None:
        return None
    ocr_fn = ocr_fn or ocr
    dur = src.duration or float(tech.get("duration") or 0) or None
    stats = {"frames": 0, "ocr_calls": 0, "clap": None}
    regions = [("head", 0.0, min(dur, HEAD_S) if dur else HEAD_S)]
    if dur and dur > HEAD_S + TAIL_S * 0.5:
        regions.append(("tail", max(HEAD_S, dur - TAIL_S), dur))
    run = _Run()
    for name, a, b in regions:
        frames = src.frames(a, b - a)
        if not frames:
            continue
        clap = src.clap(a, b - a)
        if clap is not None:
            stats["clap"] = round(clap, 2)
            run.claps[name] = clap
            frames.sort(key=lambda f: abs(f[0] - (clap - 0.4)))        # the slate is in view just before the clap
        _scan(frames, ocr_fn, name, stats, run)
        if not run.reads and clap is not None:                          # a denser look around the clap (the slate may be on screen for a second only)
            have = {round(t, 1) for t, _ in frames}
            dense = [f for f in src.frames(max(0, clap - 1.5), 1.6, 6.0) if round(f[0], 1) not in have]
            if dense:
                _scan(dense, ocr_fn, name, stats, run)
        if run.agreed():
            break
    _sharper(src, ocr_fn, stats, run)
    stats["ms"] = int((time.time() - t0) * 1000)
    fields, best = consensus(run.reads)
    if not best:
        return None
    parsed = dict(best["parsed"], fields=fields)
    stats["reads"] = len(run.reads)
    return {"frame": {k: best[k] for k in ("t", "region", "upside_down", "jpeg")}, "parsed": parsed, "stats": stats, "clap_s": run.claps.get(best["region"]), "fps": tech.get("fps")}


# ---------------------------------------------------------------------------------------------------------------- the clip record
_wlock = threading.Lock()


def _thumb_file(job_id, rel, jpeg, upside_down):
    ff = meta.tool("ffmpeg")
    vf = "scale=%d:-2" % THUMB_W + (",hflip,vflip" if upside_down else "")
    small = _run([ff, "-v", "error", "-nostdin", "-i", "pipe:0", "-vf", vf, "-frames:v", "1", "-f", "mjpeg", "-q:v", "4", "pipe:1"], 30, inp=jpeg) if ff else None
    small = small or jpeg
    name = "%s-slate.jpg" % hashlib.sha1(("%s/%s" % (job_id, rel)).encode()).hexdigest()[:16]
    d = config.path("thumbs", str(job_id))
    config.makedirs(d)
    p = os.path.join(d, name)
    with open(p + ".partial", "wb") as f:
        f.write(small)
        f.flush()
        os.fsync(f.fileno())
    os.rename(p + ".partial", p)
    return name


def thumb_path(job_id, name):
    p = os.path.join(config.path("thumbs", str(job_id)), os.path.basename(name or ""))
    return p if name and os.path.isfile(p) else None


def apply(job_id, rel, res):
    """Write one result into the clip record. Returns the list of slate fields it filled (may be empty). Never overwrites anything set."""
    p, fr = res["parsed"], res["frame"]
    name = _thumb_file(job_id, rel, fr["jpeg"], fr["upside_down"])
    with _wlock:
        c = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (job_id, rel))
        if not c:
            return []
        m = json.loads(c["meta_json"] or "{}")
        user = dict(m.get("user") or {})
        tech = m.get("technical") or {}
        filled = []
        for f in slateparse.CORE:
            fv = p["fields"].get(f)
            if not fv:
                continue
            if f in user:                                                    # typed (or cleared) by a person, or already read from a slate: hands off
                continue
            if tech.get(f) not in (None, ""):                                # the camera file itself carries it
                continue
            user[f] = {"v": fv["v"], "ts": dual.stamp(), "by": max(node.slot(), 0), "src": "slate", "conf": fv["conf"]}
            filled.append(f)
        m["user"] = user
        m["slate_read"] = {
            "v": 1, "at": db.now(), "region": fr["region"], "t": fr["t"], "upside_down": fr["upside_down"], "labels": p["labels"], "thumb": name,
            "fields": {k: {"v": v["v"], "conf": v["conf"], "how": v["how"], "votes": v.get("votes"), "of": v.get("of")} for k, v in p["fields"].items()}, "filled": filled,
            "conf": max([v["conf"] for v in p["fields"].values()] or [0]), "text": p["text"][:2000], "ms": res["stats"].get("ms"), "frames": res["stats"].get("frames"),
        }
        s = m["slate_read"]
        for f in slateparse.CORE:                                            # flat copies for readers that only want the values (the sound-sync hook reads scene / shot / take / clap_frame)
            if f in p["fields"]:
                s[f] = p["fields"][f]["v"]
        if res.get("clap_s") is not None:
            s["clap_s"] = round(res["clap_s"], 3)
            try:
                s["clap_frame"] = int(round(res["clap_s"] * float(res.get("fps") or 25)))
            except (TypeError, ValueError):
                pass
        db.run("UPDATE clip SET meta_json=? WHERE job_id=? AND rel=?", (json.dumps(m), job_id, rel))
    if filled:
        try:
            from . import audit
            audit.log("slate_read", job=job_id, clip=rel, fields=filled)
        except Exception:
            log.exception("audit")
    return filled


# ---------------------------------------------------------------------------------------------------------------- the worker
def _busy():
    return bool(db.one("SELECT 1 x FROM job WHERE state='running' LIMIT 1"))


class Worker:
    def __init__(self):
        self.q, self.t, self.stop_ev, self.lock = queue.Queue(), None, threading.Event(), threading.Lock()
        self.ocr_fn = None                              # tests inject a fake here

    def submit(self, job_id, root_dir, force=False):
        with self.lock:
            self.stop_ev.clear()
            if self.t is None or not self.t.is_alive():
                self.t = threading.Thread(target=self._loop, daemon=True, name="dit-slate")
                self.t.start()
        self.q.put((job_id, root_dir, force))

    def stop(self):
        self.stop_ev.set()

    def idle(self, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            if self.q.unfinished_tasks == 0:
                return True
            time.sleep(0.2)
        return False

    def _loop(self):
        while not self.stop_ev.is_set():
            try:
                job_id, root_dir, force = self.q.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self.do_job(job_id, root_dir, force)
            except Exception:
                log.exception("slate reader, job %s", job_id)
            finally:
                self.q.task_done()

    def do_job(self, job_id, root_dir, force=False):
        for c in db.q("SELECT rel, meta_json FROM clip WHERE job_id=? ORDER BY rel", (job_id,)):
            if self.stop_ev.is_set():
                return
            rel = c["rel"]
            ext = os.path.splitext(rel)[1].lower()
            m = json.loads(c["meta_json"] or "{}")
            if ext in NO_FRAMES or ext in NO_DECODER or not (ext == ".braw" or (m.get("technical") or {}).get("width")):
                continue
            if not force and db.one("SELECT 1 x FROM slate_scan WHERE job_id=? AND rel=?", (job_id, rel)):
                continue
            while _busy() and not self.stop_ev.is_set():                  # an offload is running: wait, the copy comes first
                time.sleep(BUSY_POLL)
            if self.stop_ev.is_set():
                return
            path = os.path.join(root_dir, rel)
            if not os.path.isfile(path):
                continue
            try:
                res = read_clip(path, m.get("technical") or {}, self.ocr_fn)
            except Unavailable as e:
                log.info("slate reader: %s: %s", rel, e)
                return
            filled = apply(job_id, rel, res) if res else []
            db.run("INSERT INTO slate_scan(job_id,rel,at,found,ms,filled) VALUES(?,?,?,?,?,?) ON CONFLICT(job_id,rel) DO UPDATE SET at=excluded.at, found=excluded.found, ms=excluded.ms, filled=excluded.filled",
                   (job_id, rel, db.now(), 1 if res else 0, (res or {}).get("stats", {}).get("ms"), ",".join(filled)))


WORKER = Worker()


def schedule(job_id, root_dir):
    """Called by the copy chain once a job's metadata is built. Does nothing when the setting is off."""
    if db.get_setting("read_slates", True):
        WORKER.submit(job_id, root_dir)


def rescan(job_id, force=True):
    """Read the slates of a finished job again (the setting is not consulted: it was asked for). Returns the number of clips queued."""
    d = db.one("SELECT root, rel_dir FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL ORDER BY role LIMIT 1", (job_id,))
    if not d:
        raise ValueError("no connected verified copy to read from")
    WORKER.submit(job_id, os.path.join(d["root"], d["rel_dir"]), force)
    return db.one("SELECT COUNT(*) n FROM clip WHERE job_id=?", (job_id,))["n"]


def stop():
    WORKER.stop()
