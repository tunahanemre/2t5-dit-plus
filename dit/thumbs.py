"""Clip thumbnails: first / poster / last (default) or 10 / 50 / 90 %, 440 px JPEG, cut from the VERIFIED COPY (never the card), a sha256 per thumb.

Poster frame: with n frames in the clip's in..out range the poster is frame
in + trunc(0.5 * (n - 1)). First and last follow the clip's in/out marks (default: the whole clip). A per-clip poster override (a frame number
counted from the start of the file) beats the middle frame and is kept when the clip is probed again.
"""
from __future__ import annotations
import hashlib, os
from . import meta, power

SIZE = 440
MODES = {"fpl": ("first", "poster", "last"), "p105090": ("p10", "p50", "p90")}
DEFAULT_MODE = "fpl"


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


def make(path, outdir, key, tech, mode=DEFAULT_MODE, mark_in=None, mark_out=None, poster_override=None):
    """Cut the thumbnails for one clip from `path` (a file on a verified copy). -> [{kind, frame, tc, path, sha256, w}]; frames that fail are left out."""
    import subprocess
    ff = meta.tool("ffmpeg")
    ext = os.path.splitext(path)[1].lower()
    from . import decoders
    if ff and (ext in meta.NEEDS_TOOL or decoders.family(path, tech) in ("braw", "r3d", "arri")):          # ARRIRAW lives in .mxf: the family says so, the extension does not
        return _raw_thumbs(path, outdir, key, tech, mode, mark_in, mark_out, poster_override)          # RAW: the vendor decoder (Blackmagic RAW SDK now; REDline / art-cmd when installed)
    if not ff or ext in meta.NEEDS_TOOL or ext in (".mp3", ".wav", ".aac", ".m4a", ".bwf", ".dng", ".cr3", ".arw", ".nef"):
        return []
    os.makedirs(outdir, exist_ok=True)
    fps = float(tech.get("fps") or 25)
    out = []
    for kind, frame in plan(tech, mode, mark_in, mark_out, poster_override):
        dst = os.path.join(outdir, "%s-%s.jpg" % (hashlib.sha1(key.encode()).hexdigest()[:16], kind))
        args = [ff, "-v", "error", "-y"] + ([] if ext in meta.STILL_EXT else ["-ss", "%.3f" % (frame / fps)]) + ["-i", path, "-frames:v", "1", "-vf", "scale=%d:-2" % SIZE, "-q:v", "4", dst]
        if meta._run(power.bg(args), 60) is None or not os.path.isfile(dst):
            continue
        sha = hashlib.sha256(open(dst, "rb").read()).hexdigest()
        out.append({"kind": kind, "frame": frame, "path": dst, "sha256": sha, "w": SIZE})
    return out


def _raw_thumbs(path, outdir, key, tech, mode, mark_in, mark_out, poster_override):
    """Thumbnails of a RAW clip through the vendor decoder (Rec.709 by the vendor). Nothing is made when no decoder is installed; never an error."""
    from . import decoders
    fam = decoders.family(path, tech)
    if not decoders.can_decode(fam):
        return []
    os.makedirs(outdir, exist_ok=True)
    out = []
    for kind, frame in plan(tech, mode, mark_in, mark_out, poster_override):
        data, _err = decoders.frame_jpeg(path, tech, frame, SIZE, fam, timeout=90)
        if not data:
            continue
        dst = os.path.join(outdir, "%s-%s.jpg" % (hashlib.sha1(key.encode()).hexdigest()[:16], kind))
        with open(dst, "wb") as f:
            f.write(data)
        out.append({"kind": kind, "frame": frame, "path": dst, "sha256": hashlib.sha256(data).hexdigest(), "w": SIZE})
    return out
