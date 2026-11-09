"""Clip thumbnails: first / poster / last (default) or 10 / 50 / 90 %, 440 px JPEG, cut from the VERIFIED COPY (never the card), a sha256 per thumb.

Poster frame: with n frames in the clip's in..out range the poster is frame
in + trunc(0.5 * (n - 1)). First and last follow the clip's in/out marks (default: the whole clip). A per-clip poster override (a frame number
counted from the start of the file) beats the middle frame and is kept when the clip is probed again.

Decode check (card safety, 2026-11-08): check() cuts the same frames AND keeps the outcome of the clip's first and last picture. The checksum only proves copy == card; a recording
that was damaged before the copy (a bad cable, a failing reader) decodes badly. See DECODE_V for the result format.
"""
from __future__ import annotations
import hashlib, os, re, subprocess, time
from . import meta, power

SIZE = 440
MODES = {"fpl": ("first", "poster", "last"), "p105090": ("p10", "p50", "p90")}
DEFAULT_MODE = "fpl"
DECODE_V = 1                                   # decoder-result version; part of the reuse key, so a better check re-runs old results
VIDEO_EXT = {".mov", ".mp4", ".mxf", ".avi", ".mts", ".m2ts", ".mkv", ".m4v"}
SEQ_EXT = {".ari", ".dpx", ".exr"}             # one frame per file: a folder of them is ONE clip
SOUND_EXT = (".mp3", ".wav", ".aac", ".m4a", ".bwf")
STILL_RAW_EXT = (".dng", ".cr3", ".arw", ".nef")
WARN_WORDS = ("error while decoding", "corrupt", "invalid", "concealing", "missing reference", "truncated", "damaged", "non-existing")
TIMEOUT = 60


def frame_count(tech):
    try:
        return max(1, int(round(float(tech["duration"]) * float(tech["fps"]))))
    except (KeyError, TypeError, ValueError):
        return None


def plan(tech, mode=DEFAULT_MODE, mark_in=None, mark_out=None, poster_override=None):
    """-> [(kind, frame number)] for a clip. mark_in / mark_out: frame numbers (inclusive). Stills and clips without a frame count: one frame (0)."""
    n = frame_count(tech)
    if n is None:
        return [("poster", 0)]
    a = max(0, int(mark_in or 0))
    b = min(n - 1, int(mark_out if mark_out is not None else n - 1))
    if b < a:
        a, b = 0, n - 1
    span = b - a + 1
    if mode == "p105090":
        return [("p%d" % p, a + int((span - 1) * p / 100)) for p in (10, 50, 90)]
    poster = int(poster_override) if poster_override is not None and 0 <= int(poster_override) < n else a + int(0.5 * (span - 1))
    return [("first", a), ("poster", poster), ("last", b)]


def clean_msg(s, path=None):
    """A decode message that is safe to store and show: no paths, no control characters, one line, 200 characters at most."""
    s = (s or "").strip().splitlines()[0] if (s or "").strip() else ""
    if path:
        s = s.replace(path, "").replace(os.path.dirname(path), "")
    s = re.sub(r"(?:/[^\s:'\"]+){2,}", "", s)                      # any other absolute path
    s = "".join(ch for ch in s if ch >= " " and ch != "\x7f").strip(" :")
    return s[:200]


def _warn_line(err):
    for ln in (err or "").splitlines():
        low = ln.lower()
        if any(w in low for w in WARN_WORDS):
            return ln
    return None


def _decode_ffmpeg(ff, path, tech, frame, dst, still, size=SIZE, timeout=TIMEOUT):
    """One frame through ffmpeg with stderr kept. -> {state: ok|warn|failed|slow, msg, ms}. `dst` is written (the caller keeps or drops it)."""
    fps = float(tech.get("fps") or 25)
    args = [ff, "-v", "error", "-y"] + ([] if still else ["-ss", "%.3f" % (frame / fps)]) + ["-i", path, "-frames:v", "1", "-vf", "scale=%d:-2" % size, "-q:v", "4", "-f", "image2pipe", "-c:v", "mjpeg", "-"]
    t0 = time.time()
    try:
        r = subprocess.run(power.bg(args), capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"state": "slow", "msg": "no answer within %d s" % timeout, "ms": int((time.time() - t0) * 1000)}
    except OSError as e:
        return {"state": "failed", "msg": clean_msg("could not start ffmpeg: %s" % e, path), "ms": 0}
    ms = int((time.time() - t0) * 1000)
    err = r.stderr.decode(errors="ignore")
    have = bool(r.stdout)
    if have and dst:                                       # dst None: the picture is only decoded, not kept
        with open(dst, "wb") as f:
            f.write(r.stdout)
    if r.returncode != 0 or not have:
        return {"state": "failed", "msg": clean_msg(err, path) or "no picture could be decoded", "ms": ms}
    w = _warn_line(err)
    if w:
        return {"state": "warn", "msg": clean_msg(w, path), "ms": ms}
    return {"state": "ok", "msg": None, "ms": ms}


def _decode_raw(path, tech, frame, fam, dst, timeout=90):
    from . import decoders
    t0 = time.time()
    data, err = decoders.frame_jpeg(path, tech, frame, SIZE, fam, timeout=timeout)
    ms = int((time.time() - t0) * 1000)
    if not data:
        if err and "timed out" in err.lower():
            return {"state": "slow", "msg": clean_msg(err, path), "ms": ms}
        return {"state": "failed", "msg": clean_msg(err, path) or "no picture could be decoded", "ms": ms}
    if dst:
        with open(dst, "wb") as f:
            f.write(data)
    return {"state": "ok", "msg": None, "ms": ms}


def _worse(a, b):
    order = {"ok": 0, "warn": 1, "slow": 2, "failed": 3}
    return a if order[a] >= order[b] else b


def check(path, tech, outdir, key, mode=DEFAULT_MODE, mark_in=None, mark_out=None, poster_override=None, save=True, inline_raw=True, timeout=TIMEOUT, verify=True):
    """Cut the thumbnails AND decide whether the clip decodes. -> (thumbs, report). report is the clip's `decode` record (see clipmeta.decode_record):
    {v, state: ok|warn|failed|not_checked|pending, family, first, last, why, at}; None for a file that is not a picture or video (sound is checked elsewhere).
    save=False decodes but keeps no JPEG (above the thumbnail cap). inline_raw=False leaves RAW-family decode to the decode worker (state pending)."""
    from . import decoders
    ext = os.path.splitext(path)[1].lower()
    tech = tech or {}
    if ext in SOUND_EXT:
        return [], None
    fam = decoders.family(path, tech)
    rep = {"v": DECODE_V, "state": "ok", "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "family": fam, "first": None, "last": None, "why": None}
    try:
        size = os.path.getsize(path)
    except OSError:
        size = None
    if size == 0:
        return [], dict(rep, state="failed", first={"frame": 0, "state": "failed", "msg": "the file is empty", "ms": 0})
    if fam == "still_raw" or fam == "canon_raw" or ext in STILL_RAW_EXT:
        return [], dict(rep, state="not_checked", why=decoders.note_for(fam) if fam != "still_raw" else "camera still RAW files are not played", still=True)
    ff = meta.tool("ffmpeg")
    raw = fam in ("braw", "r3d", "arri") or ext in meta.NEEDS_TOOL
    if raw:
        if not decoders.can_decode(fam):
            return [], dict(rep, state="not_checked", why=decoders.note_for(fam))
        if not inline_raw:
            return [], dict(rep, state="pending", why="waiting for the idle decode worker")
    else:
        if not ff:
            return [], dict(rep, state="not_checked", why="the bundled ffmpeg is missing or failed its checksum")
        if ext in VIDEO_EXT and not tech.get("readable"):
            return [], dict(rep, state="failed", first={"frame": 0, "state": "failed", "msg": clean_msg(tech.get("probe_error"), path) or "the file could not be opened (a recording cut short by a power loss looks like this)", "ms": 0})
    os.makedirs(outdir, exist_ok=True)
    still = ext in meta.STILL_EXT
    n = frame_count(tech)
    pl = plan(tech, mode, mark_in, mark_out, poster_override)
    last_f = (n - 1) if n else 0
    stem = hashlib.sha1(key.encode()).hexdigest()[:16]
    done = {}                                             # frame -> result of the decode (first/last are looked up here)
    out = []

    def run(frame, dst):
        return _decode_raw(path, tech, frame, fam, dst, timeout=max(timeout, 90)) if raw else _decode_ffmpeg(ff, path, tech, frame, dst, still, timeout=timeout)

    for k, frame in (pl if save else []):                 # the thumbnails: one decode per planned frame, as before
        dst = os.path.join(outdir, "%s-%s.jpg" % (stem, k))
        r = run(frame, dst)
        done.setdefault(frame, r)
        if r["state"] in ("ok", "warn") and os.path.isfile(dst):
            out.append({"kind": k, "frame": frame, "path": dst, "sha256": hashlib.sha256(open(dst, "rb").read()).hexdigest(), "w": SIZE})
    if not verify:
        return out, None
    for frame in (0, last_f):                             # the check always covers the real first and last picture, kept or not
        if frame not in done:
            done[frame] = run(frame, None)
    first = dict(done[0], frame=0)
    last = dict(done[last_f], frame=last_f)
    if last["state"] == "failed" and n and n > 4 and not raw:                    # the header can promise one frame too many: try n-2 and n-3 before calling the last frame failed
        tried = [last_f]
        for back in (2, 3):
            r = run(last_f - back + 1, None)
            tried.append(last_f - back + 1)
            if r["state"] in ("ok", "warn"):
                last = dict(r, frame=last_f - back + 1, tried=tried)
                break
        else:
            last["tried"] = tried
    elif n is not None and n <= 1 and not raw:
        last = dict(first)
    state = _worse(first["state"], last["state"])
    if state == "slow":
        rep.update(state="pending", why="slow: will retry when idle", first=first, last=last)
    else:
        rep.update(state=state, first=first, last=last)
    return out, rep


def make(path, outdir, key, tech, mode=DEFAULT_MODE, mark_in=None, mark_out=None, poster_override=None):
    """Cut the thumbnails for one clip from `path` (a file on a verified copy). -> [{kind, frame, tc, path, sha256, w}]; frames that fail are left out."""
    from . import decoders
    ext = os.path.splitext(path)[1].lower()
    if not meta.tool("ffmpeg"):
        return []
    if ext in SOUND_EXT or ext in STILL_RAW_EXT:
        return []
    fam = decoders.family(path, tech)
    if (ext in meta.NEEDS_TOOL or fam in ("braw", "r3d", "arri")) and not decoders.can_decode(fam):
        return []
    return check(path, tech, outdir, key, mode, mark_in, mark_out, poster_override, save=True, inline_raw=True)[0]
