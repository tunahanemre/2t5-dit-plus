"""Filmstrip frames for the player's scrub bar

  * ONE set of small JPEG frames per take (CACHE_N frames, evenly spread over the whole take), cut once and cached under `<DATA>/filmstrip/<key>/`; a request for `n` slots is
    answered from that set (slot i takes the cached frame that covers its middle), so a page that asks for 24 slots today and 80 tomorrow never re-cuts anything.
  * the frames come from player.frame(): the ready PLAYER PROXY when there is one, else the verified copy on a connected drive (RAW through its vendor decoder, chaptered takes
    through their chapters). A source CARD is never read: player/proxy/avsync only look at the finished copies of a job.
  * built in the BACKGROUND by one low-priority worker thread, one take at a time; never while Power saver is on (state "off"), and a build stops by itself when Power saver comes on.
  * the cache is derived data and is never deleted by this code (the package has no delete code); a half-built set lives in a `build-*` folder that is renamed into place when complete.
GET /api/clip/<id>/filmstrip?n=<slots> -> {state: ready|building|off, why, frames: [{i, t, url}]}. `off` = draw a plain bar (Power saver, media not on this Mac, no decoder)."""
from __future__ import annotations
import hashlib, json, logging, os, queue, threading, time, urllib.parse
from . import config, db, power, proxy

log = logging.getLogger("dit.filmstrip")
CACHE_N = 60
FRAME_W = 200
N_MAX = 120
FAIL_TTL = 300.0

_q = queue.Queue()
_inflight = set()
_failed = {}
_lock = threading.Lock()
_worker = {"t": None}
_stop = threading.Event()


def _key(job_id, first):
    return hashlib.sha1(("%d|%s" % (job_id, first)).encode()).hexdigest()[:20]


def cache_dir(job_id, first):
    return config.path("filmstrip", _key(job_id, first))


def _read_meta(job_id, first):
    try:
        with open(os.path.join(cache_dir(job_id, first), "meta.json")) as f:
            m = json.load(f)
        return m if m.get("done") else None
    except (OSError, ValueError):
        return None


def _take(cid):
    jid, rel = proxy.parse_id(cid)
    members, _tk, metas = proxy.take_of(jid, rel)
    first = members[0]
    frames = sum(proxy.frames_of(proxy.member_tech(jid, x, metas)) or 0 for x in members)
    st = proxy.get_state(jid, first)
    fps = float(st.get("fps") or (metas[first].get("technical") or {}).get("fps") or 0)
    return jid, first, members, frames, fps


def frames_for(meta, n):
    """The n slots answered from the cached set."""
    dur = float(meta["duration"])
    out = []
    for i in range(n):
        idx = min(meta["n"] - 1, int((i + 0.5) / n * meta["n"]))
        out.append({"i": i, "t": round((i + 0.5) / n * dur, 3), "idx": idx})
    return out


def status(cid, n=24):
    """-> the contract answer. May start the one-time background build."""
    try:
        n = max(1, min(int(n), N_MAX))
    except (TypeError, ValueError):
        raise ValueError("n is a whole number of slots (1 to %d)" % N_MAX)
    jid, first, members, total, fps = _take(cid)
    base = "/api/clip/%s/filmstrip" % proxy.clip_id(jid, first)
    if offline(jid, first):                           # a clip that cannot be found shows the Media Offline picture in every slot (the frame routes answer it), never the last cached frame
        from . import relink
        i = relink.info(jid, first)
        dur = (total / fps) if total and fps else float(n)
        return {"state": "ready", "offline": True, "why": "offline", "reason": i.get("reason"),
                "frames": [{"i": k, "t": round((k + 0.5) / n * dur, 3), "url": "%s/0.jpg?off=1" % base} for k in range(n)]}
    on, why = power.effective()
    if on:
        return {"state": "off", "why": "power_saver", "reason": "Power saver is on (%s)" % why, "frames": []}
    meta = _read_meta(jid, first)
    if meta:
        return {"state": "ready", "why": None, "frames": [{"i": f["i"], "t": f["t"], "url": "%s/%d.jpg" % (base, f["idx"])} for f in frames_for(meta, n)]}
    if not total or not fps:
        return {"state": "off", "why": "no_duration", "reason": "This clip's length is not known yet", "frames": []}
    if not any(proxy.source_path(jid, m) for m in members) and not proxy.proxy_file(jid, first):
        return {"state": "off", "why": "no_media", "reason": "The media is not on a drive connected to this Mac", "frames": []}
    k = (jid, first)
    with _lock:
        bad = _failed.get(k)
        if bad and time.time() - bad[0] < FAIL_TTL:
            return {"state": "off", "why": "failed", "reason": bad[1], "frames": []}
        if k not in _inflight:
            _inflight.add(k)
            _q.put((cid, jid, first, total, fps))
            _ensure_worker()
    return {"state": "building", "why": None, "frames": []}


def offline(jid, first):
    """True when the first file of the take cannot be found (moved, renamed, deleted or its drive is unplugged): the Media Offline picture is shown instead."""
    from . import relink
    return relink.is_offline(jid, first)


def frame_file(cid, idx):
    """Path of cached frame `idx` of the take, or None."""
    jid, first, *_ = _take(cid)
    if not _read_meta(jid, first):
        return None
    idx = int(idx)
    if not 0 <= idx < CACHE_N:
        return None
    p = os.path.join(cache_dir(jid, first), "%03d.jpg" % idx)
    return p if os.path.isfile(p) else None


# ---------------------------------------------------------------------------------------------------------------- the background worker
def _ensure_worker():
    t = _worker["t"]
    if t is None or not t.is_alive():
        t = threading.Thread(target=_loop, name="filmstrip", daemon=True)
        _worker["t"] = t
        t.start()


def _loop():
    while not _stop.is_set():
        try:
            item = _q.get(timeout=30)
        except queue.Empty:
            return                                   # idle: the thread ends, the next request starts a new one
        cid, jid, first, total, fps = item
        try:
            _build(cid, jid, first, total, fps)
        except Exception as e:                       # one bad clip never stops the queue
            log.exception("filmstrip %s", cid)
            _fail(jid, first, "could not cut the frames (%s)" % type(e).__name__)
        finally:
            with _lock:
                _inflight.discard((jid, first))


def _fail(jid, first, why):
    with _lock:
        _failed[(jid, first)] = (time.time(), why)


def _build(cid, jid, first, total, fps):
    from . import player
    if _read_meta(jid, first):
        return True
    final = cache_dir(jid, first)
    tmp = "%s.build-%d-%d" % (final, os.getpid(), int(time.time()))
    config.makedirs(tmp)
    dur = total / fps
    got = []
    for idx in range(CACHE_N):
        if _stop.is_set():
            return False
        if power.effective()[0]:                     # Power saver came on: stop here, nothing half-finished is ever served
            return False
        ok, _why = power.gate(light=True)
        while not ok and not _stop.is_set():          # battery below the floor: wait, in short steps
            if _stop.wait(15.0):
                return False
            if power.effective()[0]:
                return False
            ok, _why = power.gate(light=True)
        f = min(total - 1, int((idx + 0.5) / CACHE_N * total))
        data, err = player.frame(cid, f, FRAME_W)
        if not data:
            _fail(jid, first, err[1] if err else "no picture")
            return False
        with open(os.path.join(tmp, "%03d.jpg" % idx), "wb") as fh:
            fh.write(data)
        got.append({"idx": idx, "frame": f, "t": round(f / fps, 3)})
    with open(os.path.join(tmp, "meta.json"), "w") as fh:
        json.dump({"done": True, "n": CACHE_N, "w": FRAME_W, "duration": dur, "fps": fps, "total_frames": total, "frames": got, "made": db.now(), "clip": cid}, fh)
    if os.path.isdir(final):                         # an older set (or a half one) sits there: keep it aside under its own name, never delete
        os.rename(final, "%s.old-%d" % (final, int(time.time())))
    os.rename(tmp, final)
    return True


def wait_idle(timeout=30.0):
    """Tests: block until the queue is empty and nothing is being built."""
    end = time.time() + timeout
    while time.time() < end:
        with _lock:
            if not _inflight and _q.empty():
                return True
        time.sleep(0.05)
    return False
