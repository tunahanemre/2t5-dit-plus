"""PEAKS for the Sync lanes (fix/sync-zoom-window-token, 2026-11-11; the maintainer: waveforms in the sound bars, sharp at every zoom, every channel, clap spikes easy to spot).
A min / max pair per bin per channel for any window of an uncompressed WAV, read straight from the verified copy (numpy, soundqc.read_block): the page asks for the window it shows and the number of bins that
fit the bar, so a deeper zoom gets a finer answer from the same file. The whole-file overview (what the bar shows when the session is fitted) is cached on disk once per file; a zoomed window is cut from the file
(only the frames of that window are read, never the whole file). Nothing is written next to the footage. Read-only, offline."""
from __future__ import annotations
import hashlib, json, os
from . import config, soundqc

try:
    import numpy as np
except ImportError:
    np = None
MAX_BINS = 4000
MAX_CELLS = 1_000_000                                       # channels x bins held at once
OVER_BINS = 2400                                            # the cached whole-file overview


def _bins(path, info, f0, f1, n):
    """-> (lo, hi) float lists per channel for frames f0..f1 in n bins. Blocks of 2^18 frames, never the whole file in memory."""
    fm = info["format"]; ch = fm["channels"]
    if not 1 <= ch <= 256:
        raise ValueError("this sound cannot be drawn here")
    n = max(1, min(int(n), MAX_BINS, max(1, f1 - f0), MAX_CELLS // ch))      # never more than MAX_CELLS min/max cells, whatever the header says
    edges = np.linspace(f0, f1, n + 1).astype(np.int64)
    lo = np.full((ch, n), np.inf, np.float32); hi = np.full((ch, n), -np.inf, np.float32)
    pos = f0
    CH = 1 << 18
    while pos < f1:
        b = soundqc.read_block(path, info, pos, min(CH, f1 - pos))
        if b is None or not len(b):
            break
        idx = np.clip(np.searchsorted(edges, np.arange(pos, pos + len(b)), side="right") - 1, 0, n - 1)
        cuts = np.flatnonzero(np.diff(idx)) + 1
        starts = np.concatenate(([0], cuts))
        mn = np.minimum.reduceat(b, starts, axis=0); mx = np.maximum.reduceat(b, starts, axis=0)
        bi = idx[starts]
        lo[:, bi] = np.minimum(lo[:, bi], mn.T)                         # a bin that spans two blocks is merged
        hi[:, bi] = np.maximum(hi[:, bi], mx.T)
        pos += len(b)
    lo[~np.isfinite(lo)] = 0.0; hi[~np.isfinite(hi)] = 0.0              # a bin with no frame (past the end) is silence
    return lo, hi


def window(path, info, t0, t1, n):
    """The answer for the route: {rate, dur, t0, t1, n, channels:[{min:[...], max:[...]}]}. Values are -1..1, rounded to 3 decimals."""
    if np is None or not info or not info.get("ok") or not info.get("frames"):
        raise ValueError("this sound cannot be drawn here")
    rate = info["format"]["rate"]; frames = info["frames"]; dur = frames / rate
    t0 = max(0.0, min(float(t0), dur)); t1 = max(t0, min(float(t1), dur))
    f0, f1 = int(t0 * rate), max(int(t0 * rate) + 1, int(t1 * rate))
    n = max(1, min(int(n), MAX_BINS))
    whole = f0 == 0 and f1 >= frames
    cache = None
    if whole:
        key = hashlib.sha1(("%s|%d|%d|%d" % (path, info.get("file_size") or 0, frames, n)).encode()).hexdigest()[:20]
        cache = config.path("peaks", key + ".json")
        try:
            return json.load(open(cache))
        except (OSError, ValueError):
            pass
    lo, hi = _bins(path, info, f0, min(f1, frames), n)
    out = {"rate": rate, "dur": round(dur, 3), "t0": round(f0 / rate, 3), "t1": round(min(f1, frames) / rate, 3), "n": int(lo.shape[1]),
           "channels": [{"min": [round(float(x), 3) for x in lo[c]], "max": [round(float(x), 3) for x in hi[c]]} for c in range(lo.shape[0])]}
    if cache:
        try:
            os.makedirs(os.path.dirname(cache), exist_ok=True)
            json.dump(out, open(cache, "w"))
        except OSError:
            pass
    return out
