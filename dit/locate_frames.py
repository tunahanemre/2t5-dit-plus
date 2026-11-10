"""Frames for the object finder (spec 3 and 4.2): the ONLY source of a media path (`source_for`), S0 (a tiny gray thumbnail per sample time and the near-duplicate / blank decision),
and the cutter (one JPEG per analyzed frame into a rolling scratch folder).  Never reads a card: `source_for` takes only the clip identity and answers a path on a verified copy
(or its ready proxy) on a drive connected to THIS Mac.  Nothing here writes to a media volume."""
from __future__ import annotations
import json
import math
import os
import subprocess
import tempfile
import threading

from . import config, db, decoders, guard, power, proxy, scratch

NEAR_THR = 0.05                       # near-duplicate distance (max of normalized mean-abs-diff and 16-bin histogram distance); wave-0 T4: 69 % skip on a locked-off interview, 42 % on drone, 0 % on handheld
BLANK_LUMA = 0.02                     # mean luma under 2 % ...
BLANK_VAR = 0.0005                    # ... with a tiny variance (normalized) = a blank frame
THUMB_W, THUMB_H = 64, 36
CUT_MAX_SIDE = 1280
CUT_TIMEOUT_S = 60
FRAME_PREFIX = "dit-frame-"


class Source:
    def __init__(self, parts=None, family="copy", reason=None, via=None):
        self.parts = parts or []          # [(path, duration_s or None)] in order (chaptered takes: the members)
        self.family = family              # proxy | copy | raw
        self.reason = reason              # why there is no path
        self.via = via

    @property
    def ok(self):
        return bool(self.parts)

    @property
    def path(self):
        return self.parts[0][0] if self.parts else None


def _rel_ok(rel):
    return isinstance(rel, str) and bool(rel) and not os.path.isabs(rel) and "\0" not in rel and ".." not in rel.replace("\\", "/").split("/")


def path_disallowed(p) -> bool:
    """True when `p` is on a cloud mirror, a camera/recorder card, an off-limits volume, or a locked Drive-copy volume."""
    if not p:
        return True
    try:
        real = os.path.realpath(p)
    except OSError:
        return True
    if config.on_google_drive(real):
        return True
    if os.path.exists(os.path.join(real, config.CARD_ID_FILE)):
        return True
    vols_real = os.path.realpath(config.VOLUMES)
    if real == vols_real or real.startswith(vols_real + os.sep):
        rel = real[len(vols_real):].lstrip(os.sep)
        vol_name = rel.split(os.sep, 1)[0] if rel else ""
        if vol_name:
            vol_root = os.path.join(vols_real, vol_name)
            if os.path.exists(os.path.join(vol_root, config.CARD_ID_FILE)):
                return True
            if guard.excluded_name(vol_name, include_ignore=False) or guard._in_list(vol_name, config.OFF_LIMITS_VOLUMES):
                return True
            if guard.is_drive_copy(vol_name) and not guard.drive_copy_enabled():
                return True
            from . import volumes
            if not guard.never_card_reason(vol_root, vol_name) and volumes.is_card_root(vol_root):
                return True
    return False


def _complete_roots(job_id):
    """Real roots of the job's COMPLETE destinations that are connected right now (a card still being copied is never in this list)."""
    out = []
    for d in db.q("SELECT root, rel_dir, role FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL ORDER BY role", (job_id,)):
        if d["role"] == "D" or not os.path.isdir(d["root"]) or path_disallowed(d["root"]):
            continue
        out.append((os.path.realpath(d["root"]), d))
    return out


def _under(p, base):
    try:
        return os.path.commonpath([os.path.realpath(p), base]) == base
    except ValueError:
        return False


def _tech(job_id, rel):
    try:
        return (proxy._metas(job_id).get(rel) or {}).get("technical") or {}
    except Exception:                                                       # noqa: BLE001
        return {}


def duration_of(job_id, rel):
    """Seconds of the clip (the whole take for a chaptered one), from the stored metadata."""
    try:
        members, _tk, metas = proxy.take_of(job_id, rel)
    except KeyError:
        return None
    tot = 0.0
    for m in members:
        d = (metas.get(m, {}).get("technical") or {}).get("duration")
        if not d:
            return None
        tot += float(d)
    return tot or None


def source_for(job_id, rel) -> Source:
    """The only source of a media path in locate code.  A proxy is accepted only when its realpath lies under the realpath of a complete destination root of this job; otherwise the
    verified copy (`avsync.media_path`, which refuses unsafe names and incomplete destinations).  RAW without a proxy waits for the proxy; R1 never decodes RAW itself."""
    if not _rel_ok(rel):
        return Source(reason="not a clip of a finished copy")
    roots = _complete_roots(job_id)
    if not roots:
        return Source(reason="no verified copy yet")
    px = None
    try:
        px = proxy.proxy_file(job_id, rel)
    except Exception:                                                       # noqa: BLE001
        px = None
    if px and any(_under(px, base) for base, _d in roots):
        return Source([(os.path.realpath(px), duration_of(job_id, rel))], "proxy", via="proxy")
    try:
        members, _tk, metas = proxy.take_of(job_id, rel)
    except KeyError:
        members, metas = [rel], {}
    parts = []
    for m in members:
        from . import avsync
        p = avsync.media_path(job_id, m)
        if not p or not any(_under(p, base) for base, _d in roots):
            return Source(reason="no verified copy yet")
        parts.append((p, (metas.get(m, {}).get("technical") or {}).get("duration")))
    fam = decoders.family(parts[0][0], _tech(job_id, rel))
    if fam in ("braw", "r3d", "arri"):
        return Source(family="raw", reason="Waiting for the player proxy (RAW is not read directly)")
    return Source(parts, "copy", via="copy")


# ------------------------------------------------------------------------------------------------ S0: gray thumbnails, blank and near-duplicate decisions
def _ffmpeg():
    return decoders.ffmpeg()


def _run(argv, timeout, tag="locate_ffmpeg", binary=False):
    """A background-priority ffmpeg that is recorded for the orphan reaper (a server crash must not leave it running)."""
    from . import dailies
    p = subprocess.Popen(power.bg(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        dailies.register_pid(p.pid, "ffmpeg", tag=tag)
    except Exception:                                                       # noqa: BLE001
        pass
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        out, err = p.communicate()
        return -9, out, err
    finally:
        try:
            dailies.unregister_pid(p.pid)
        except Exception:                                                   # noqa: BLE001
            pass
    return p.returncode, out, err


def gray_thumbs(path, first_s, period_s, count):
    """ONE ffmpeg pass over the clip: `count` frames at first_s + k x period_s as 64x36 gray rows (a list of bytes of 2304).  A short read is padded with the last frame."""
    ff = _ffmpeg()
    if not ff or count <= 0:
        return []
    vf = "fps=fps=%.9f:start_time=%.6f:round=near,scale=%d:%d:flags=area,format=gray" % (1.0 / max(period_s, 0.001), max(first_s, 0.0), THUMB_W, THUMB_H)
    rc, out, _err = _run([ff, "-v", "error", "-nostdin", "-threads", "2", "-i", path, "-vf", vf, "-frames:v", str(count), "-f", "rawvideo", "-pix_fmt", "gray", "-"], timeout=max(120, count * 6))
    size = THUMB_W * THUMB_H
    th = [out[i:i + size] for i in range(0, len(out) - size + 1, size)]
    while th and len(th) < count:
        th.append(th[-1])
    return th[:count]


def _hist(b):
    h = [0] * 16
    for v in b:
        h[v >> 4] += 1
    n = float(len(b)) or 1.0
    return [x / n for x in h]


def distance(a, b):
    """max(normalized mean absolute difference, 16-bin histogram distance), both 0..1."""
    n = min(len(a), len(b))
    if n == 0:
        return 1.0
    mad = sum(abs(a[i] - b[i]) for i in range(n)) / (255.0 * n)
    ha, hb = _hist(a), _hist(b)
    hd = 0.5 * sum(abs(x - y) for x, y in zip(ha, hb))
    return max(mad, hd)


def is_blank(t):
    n = len(t) or 1
    mean = sum(t) / (255.0 * n)
    var = sum((v / 255.0 - mean) ** 2 for v in t) / n
    return mean < BLANK_LUMA and var < BLANK_VAR


def decide(times_ms, head, thumbs, every_s, dedupe=True, max_gap_s=10.0, thr=NEAR_THR):
    """The S0 decision for every sample time -> [(t_ms, 'analyze' | 'same' | 'blank', ref_t_ms)].  Head times are never skipped and never blank-tested.  A non-head frame is analyzed
    unless it is within `thr` of the LAST ANALYZED frame (never the previous frame, so a slow pan cannot creep) and that frame is younger than `max_gap_s`."""
    hs = set(head)
    out, ref_i = [], None
    for i, t in enumerate(times_ms):
        th = thumbs[i] if i < len(thumbs) else None
        if t in hs:
            out.append((t, "analyze", None))
            ref_i = i
            continue
        if th is not None and is_blank(th):
            out.append((t, "blank", None))
            continue
        if dedupe and th is not None and ref_i is not None and thumbs[ref_i] is not None \
                and (t - times_ms[ref_i]) / 1000.0 < max_gap_s and distance(th, thumbs[ref_i]) < thr:
            out.append((t, "same", times_ms[ref_i]))
            continue
        out.append((t, "analyze", None))
        ref_i = i
    return out


def thumbs_for(src: Source, times_ms):
    """Gray thumbs at the sample times of a clip (chaptered takes: each member's times in its own file).  None entries where nothing could be read."""
    if not src.ok:
        return [None] * len(times_ms)
    res = [None] * len(times_ms)
    start = 0.0
    spans = []
    for path, dur in src.parts:
        spans.append((path, start, start + float(dur or 0) if dur else None))
        start += float(dur or 0)
    for path, a, b in spans:
        idx = [i for i, t in enumerate(times_ms) if t / 1000.0 >= a and (b is None or t / 1000.0 < b or path == spans[-1][0])]
        if not idx:
            continue
        ts = [times_ms[i] / 1000.0 - a for i in idx]
        period = (ts[1] - ts[0]) if len(ts) > 1 else 1.0
        th = gray_thumbs(path, ts[0], period, len(idx))
        for j, i in enumerate(idx):
            if j < len(th):
                res[i] = list(th[j])
    return res


# ------------------------------------------------------------------------------------------------ the cutter
def scratch_root():
    return os.path.join(config.DATA, "locate-scratch")


class FrameScratch:
    """A rolling `dit-frame-*` folder on the internal disk; frames are removed through scratch.py after each commit."""

    def __init__(self, base=None):
        base = base or scratch_root()
        os.makedirs(base, exist_ok=True)
        self.dir = tempfile.mkdtemp(prefix=FRAME_PREFIX, dir=base)
        self._n = 0
        self._lk = threading.Lock()

    def new(self):
        with self._lk:
            self._n += 1
            return os.path.join(self.dir, "f%06d.jpg" % self._n)

    def drop(self, path):
        try:
            scratch.drop(path)
        except (ValueError, OSError):
            pass

    def close(self):
        try:
            for f in os.listdir(self.dir):
                self.drop(os.path.join(self.dir, f))
            scratch.drop_empty_dir(self.dir)
        except (OSError, ValueError):
            pass


def squeeze_of(job_id, rel):
    """The pixel-aspect (anamorphic squeeze) from the clip metadata where present, else 1.0 (as is).  `player.frame` applies none; the cutter does."""
    t = _tech(job_id, rel)
    for k in ("squeeze", "pixel_aspect", "anamorphic"):
        try:
            v = float(t.get(k))
            if 1.0 < v < 3.0:
                return v
        except (TypeError, ValueError):
            pass
    return 1.0


def locate_part(src: Source, t_s):
    """-> (path, seconds inside that file) for a time on the clip's own timeline."""
    acc = 0.0
    for i, (p, d) in enumerate(src.parts):
        if d is None or i == len(src.parts) - 1 or t_s < acc + float(d):
            return p, max(0.0, t_s - acc)
        acc += float(d)
    return src.parts[-1][0], max(0.0, t_s - acc)


def cut(src: Source, t_ms, out_path, squeeze=1.0, max_side=CUT_MAX_SIDE):
    """One JPEG, long side `max_side`, from the proxy or the verified copy (time-based seek).  -> True when the file exists."""
    ff = _ffmpeg()
    if not ff or not src.ok:
        return False
    path, t = locate_part(src, t_ms / 1000.0)
    sq = "scale=iw*%.4f:ih," % squeeze if squeeze and abs(squeeze - 1.0) > 0.001 else ""
    vf = sq + "scale='if(gt(iw,ih),min(%d,iw),-2)':'if(gt(iw,ih),-2,min(%d,ih))'" % (max_side, max_side)
    rc, _o, _e = _run([ff, "-v", "error", "-nostdin", "-y", "-ss", "%.3f" % t, "-i", path, "-frames:v", "1", "-vf", vf, "-q:v", "3", out_path], timeout=CUT_TIMEOUT_S)
    return rc == 0 and os.path.isfile(out_path) and os.path.getsize(out_path) > 0
