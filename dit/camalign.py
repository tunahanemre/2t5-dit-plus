"""Camera against camera by SOUND ONLY, with the very same search as camera against recorder (dit/avsync.py `wave_align`): the shorter clip's whole audio against the other clip's whole
audio at every shift where they overlap, the evenly spaced stretches of the clip each aligned on its own and counted (a song that repeats, a PA heard through two different microphones),
the tie-break and the 'ambiguous: check' state. No date, no timecode, no shoot day decides whether two clips are compared.

Each camera clip's audio is read ONCE (picture streams skipped, 16 kHz mono) into a small in-memory store (16-bit, 32 KB per second, least recently used out beyond CAP_BYTES, read
again when needed), so N clips cost N audio reads and N*(N-1)/2 comparisons of envelopes held in memory, not N*(N-1) reads of the drive."""
from __future__ import annotations
import collections, os, threading
from . import avsync

np = avsync.np
RATE = 16000                       # enough for the fine stage (its band is 100 Hz to 7.2 kHz) and a quarter of the reading of 48 kHz; offsets come out in 1/16000 s (3 samples at 48 kHz)
HZ = 250                           # envelope rate of the whole-clip search (the recorder search uses 1000: two clips of hours each would not fit a fast search)
G = 48000                          # the group timeline's rate (dit/multicam.py G_RATE)
PRE_NCC = float(os.environ.get("CAM_PRE_NCC", 0.04))     # the stretches are tried when the whole-clip search found this much correlation (a recorder: 0.15; camera against camera has many more pairs to rule out, and the stretch rule decides)
FLOOR = float(os.environ.get("CAM_FLOOR", 0.03))                        # the smallest whole-clip correlation of a shift worth checking stretch by stretch
CAP_BYTES =1500 * 1000 * 1000     # the audio of about 13 hours of clips stays in memory; beyond that the least recently used clip is read again when it is needed
_lock = threading.RLock()
_store: "collections.OrderedDict" = collections.OrderedDict()
_bytes = [0]
_inflight: dict = {}


class CamAudio:
    """One camera clip's audio: its envelopes, its evenly spaced stretches, the 16-bit samples (the `reader` of the other side of a pair)."""

    def __init__(self, env, peak, dur, spans, gwins, pcm):
        self.env, self.peak, self.dur, self.spans, self.gwins, self.pcm = env, peak, dur, spans, gwins, pcm
        self.feat = [None, None]
        self.info = {"ok": True, "frames": len(pcm), "format": {"rate": RATE, "channels": 1}, "problems": [], "reader": self.read}

    def read(self, start, count):
        a = self.pcm[max(0, start):max(0, start) + count]
        return (a.astype(np.float32) / 32768.0).reshape(-1, 1)

    def cut(self, spans):
        out = []
        for s, w in spans:
            i = int(round(s * RATE))
            a = self.pcm[i:i + int(round(w * RATE))]
            out.append((a.astype(np.float32) / 32768.0) if len(a) else None)
        return out

    def feats(self):
        for i in (0, 1):
            if self.feat[i] is None:
                self.feat[i] = avsync._feat(self.env[i])
        return self.feat

    @property
    def nbytes(self):
        return int(self.pcm.nbytes)


def _key(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (path, st.st_size, st.st_mtime_ns, RATE)


def audio_of(v, path):
    """The clip's CamAudio (read once, then from memory). None when it has no readable audio."""
    if not avsync.HAVE_NP or not path:
        return None
    k = _key(path)
    if k is None:
        return None
    with _lock:
        if k in _store:
            _store.move_to_end(k)
            return _store[k]
        ev = _inflight.get(k)
        if ev is None:
            ev = _inflight[k] = threading.Event()
            mine = True
        else:
            mine = False
    if not mine:
        ev.wait()
        with _lock:
            return _store.get(k)
    got = None
    try:
        got = _decode(v, path)
    finally:
        with _lock:
            if got is not None:
                _store[k] = got
                _bytes[0] += got.nbytes
                while _bytes[0] > CAP_BYTES and len(_store) > 1:
                    _k, old = _store.popitem(last=False)
                    _bytes[0] -= old.nbytes
            _inflight.pop(k, None)
        ev.set()
    return got


def _decode(v, path):
    d = max(1, int(round(RATE / HZ)))
    acc = avsync._EnvAcc(d)
    spans = avsync._grid(float((v["m"].get("technical") or {}).get("duration") or 0))
    want = [(int(round(s * RATE)), int(round(w * RATE))) for s, w in spans]
    pieces, pos, blocks = [[] for _ in want], 0, []
    for blk in avsync.camera_stream(v, path, RATE):
        acc.feed(blk)
        blocks.append((np.clip(blk, -1.0, 1.0) * 32767.0).astype(np.int16))
        for i, (s, n) in enumerate(want):
            lo, hi = max(s, pos), min(s + n, pos + len(blk))
            if hi > lo:
                pieces[i].append(blk[lo - pos:hi - pos])
        pos += len(blk)
    if not acc.n:
        return None
    pcm = np.concatenate(blocks)
    return CamAudio(acc.env(), acc.peak, acc.n / float(RATE), spans, [np.concatenate(p) if p else None for p in pieces], pcm)


def prefetch(items, workers=3):
    """Read the audio of many clips at once ([(v, path)]), a few at a time (the drive, not the processor, is what they wait for)."""
    import concurrent.futures as cf
    from . import soundqc
    items = sorted((it for it in items if it[1]), key=lambda it: (soundqc.drive_of(it[1])["key"], it[1]))     # one drive's files in folder order (a spinning drive reads them one after the other, see soundqc.drive_slot)
    with cf.ThreadPoolExecutor(workers) as ex:
        list(ex.map(lambda it: audio_of(*it), items))


def align(va, ca, vb, cb):
    """Clip A against clip B by their audio. -> {b_at_a0 (B's sample at 48 kHz at A's first frame: positive = B started earlier), conf, z, rate, ambiguous?, ...} or None.
    The shorter clip is the 'camera' of the search (its stretches must fit inside the other one), the longer one plays the sound file."""
    swap = ca.dur > cb.dur
    X, Y, vx = (cb, ca, vb) if swap else (ca, cb, va)
    fx, fy = X.feats(), Y.feats()
    x = {"cam": (X.env, X.peak, X.dur, X.spans, X.gwins), "info": Y.info, "we": (Y.env, Y.peak), "wins": X.cut, "hz": HZ, "feat_x": fx, "feat_y": fy, "pre_ncc": PRE_NCC, "floor": FLOOR}
    r = avsync.wave_align(vx, None, None, None, True, x)
    if not r:
        return None
    out = dict(r)
    if "a_at_v0" in r:
        s = int(r["a_at_v0"]) * (G // RATE)                      # Y's sample (at 48 kHz) at X's first frame
        out["b_at_a0"] = -s if swap else s                       # B's sample at A's first frame: when A is the 'sound file' (swap) the sign turns
    out["rate"] = G
    return out


def forget():
    with _lock:
        _store.clear()
        _bytes[0] = 0
