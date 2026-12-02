"""Sound / video matching, live and scripted (no AI, free, offline: numpy + ffmpeg).

What it does
  * Every video clip is matched against the sound clips of its project whenever the evidence changes (a card offloaded in any order on either Mac, a slate typed or read,
    a timecode fixed, a manual choice). `sweep()` compares a fingerprint of each video clip's evidence with the one stored with its last result and re-evaluates only
    the clips whose fingerprint moved; the Hub's worker calls it every few seconds and `kick()` wakes it at once. Nothing waits for a "sync now" button.
  * Matching is many-to-many at the segment level. A link is (video clip, sound file, offset, covered stretch of the video). One long WAV can serve several clips; one
    clip can have several WAVs, SEQUENTIAL (one recorder split the take: same lane, end to end, the gap measured) or PARALLEL (two recorders: one lane each, each with its own
    offset and confidence). A/B cameras share a WAV simply by both linking to it.
  * Evidence, best first. Pairing: timecode overlap, scene/take (iXML vs the clip's slate), recording time proximity, waveform search. Offset: timecode (frame exact), waveform
    cross-correlation (envelope search, then GCC-PHAT refined to the SAMPLE; the peak-to-background ratio is the confidence), clap transient. A timecode offset is checked
    against the waveform when the camera has audio; when they disagree and the waveform is strong, the waveform wins and the note says by how much the timecode was off.
    Drift: the same alignment near the start and near the end of long takes; flagged beyond 1 frame.
  * Confidence-ranked: the best links plus runner-ups with scores are stored. A better auto result replaces an auto result, never a manual one. Below the threshold the clip is
    `candidates` (a person confirms) or `unmatched`, with its top candidates listed; nothing is guessed.
  * Manual: pair / unpair / re-pair / nudge. A manual row locks the clip against every later auto run until `release`.
Storage: the append-only table `av_sync` (one row per auto result or manual action, authored by the Mac that made it, replicated like the other authored tables); the effective result of
a clip is its newest manual/release row, else its newest auto row. The "slate reader" hook: `video_slate()` reads meta["slate_read"] = {scene, shot, take, clap_frame} when present."""
from __future__ import annotations
import hashlib, json, logging, math, os, re, threading, time
from . import db, dual, node, tc as tcm, bwf, soundqc, slate as slatem, config, meta as metam, audit

log = logging.getLogger("dit.avsync")
try:
    import numpy as np
except ImportError:
    np = None
HAVE_NP = np is not None

NO_EVIDENCE_CONF = 0.2     # a hand-made pair that no waveform / timecode supports
MATCH_MIN = 0.5           # a link at or above this confidence is matched; below it the clip is `candidates`
CAND_MIN = 0.25            # below this a candidate is not even listed
DRIFT_FRAMES = 1.0
COARSE_HZ = 1000
WINDOW_S = 20.0
MIN_WINDOW_S = 3.0         # the shortest clip or sound file the waveform search will use; below it the result says "too short" (never a silent None)
SOUND_EXT = {".wav", ".bwf", ".w64", ".aif", ".aiff", ".flac", ".mp3", ".m4a", ".aac"}
STILL_EXT = metam.STILL_EXT
NO_AUDIO_DECODE = {".r3d", ".arx", ".ari", ".crm"}       # ffmpeg cannot demux these: timecode / slate only. (.braw is NOT in the list: ffmpeg reads its audio stream, the picture is never touched)
SHARED_FIELDS = ("scene", "shot", "take", "episode", "flag", "circled", "label", "rating", "caption", "comment", "wild", "roomtone", "falsestart")
_wake = threading.Event()
SKIPPED = {"n": 0}                                          # worker passes skipped because nothing changed (tests, measurement)
_env_cache: dict = {}
_lock = threading.RLock()


def kick():
    """Something that can change a match happened: wake the worker now."""
    _wake.set()


def card_status(job_id):
    """The sync status of one card, for the cleared-to-format panel (card-safety spec 14): exactly what GET /api/sync/card returns,
    always advisory. Cached rows only, no media I/O. Raises KeyError for a job that does not exist (the panel then says 'not available')."""
    from . import syncstatus
    return {**syncstatus.card(job_id), "advisory": True}


# ---------------------------------------------------------------------------------------------------------------- clips
def kind_of(m):
    """'video' | 'sound' | 'other' from a clip's meta_json."""
    t = (m or {}).get("technical") or {}
    ext = os.path.splitext((m or {}).get("file") or "")[1].lower()
    if (m or {}).get("sound") or (ext in SOUND_EXT and not t.get("width")):
        return "sound"
    if ext not in STILL_EXT and (t.get("width") or t.get("raw_family") or (ext == ".mxf" and t.get("readable") and t.get("audio"))):
        return "video"                                      # ARRIRAW MXF: ffprobe cannot name the codec and reports width 0, so the picture is told by the container (and the audio it carries), not by its size
    return "other"


def _norm_id(v):
    s = str(v or "").strip().upper()
    s = re.sub(r"^0+(?=\d)", "", s)
    return re.sub(r"(?<=\D)0+(?=\d)|\s+", "", s)


def user_val(m, f):
    return slatem.get_own(m, f, "")


def video_slate(m):
    """{scene, shot, take, clap_frame} of a video clip: what a person typed beats what the slate reader found beats the file's own tags. HOOK for the slate reader
    (it stores meta["slate_read"]); nothing else in this module depends on its code."""
    t = (m or {}).get("technical") or {}
    rd = (m or {}).get("slate_read") or {}
    out = {}
    for f in ("scene", "shot", "take"):
        out[f] = user_val(m, f) or rd.get(f) or t.get(f) or ""
    out["clap_frame"] = rd.get("clap_frame")
    return out


def sound_slate(m):
    ix = ((m or {}).get("sound") or {}).get("ixml") or {}
    return {"scene": user_val(m, "scene") or ix.get("scene") or "", "take": user_val(m, "take") or ix.get("take") or "", "shot": user_val(m, "shot") or ""}


def _local_dt(s):
    """creation_time-style ISO string -> naive local datetime (UTC 'Z' stamps are converted to this Mac's local time; naive stamps are taken as local)."""
    import datetime
    if not s:
        return None
    try:
        d = datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is not None:
        d = d.astimezone().replace(tzinfo=None)
    return d


_CLIP_SQL = ("SELECT c.job_id, c.rel, c.meta_json, j.project_id, j.day_id, j.card_label, j.source_name, j.source_path, d.date day_date FROM clip c JOIN job j ON j.id=c.job_id "
             "LEFT JOIN shoot_day d ON d.id=j.day_id")
_SOUND_PREFILTER = "(c.meta_json LIKE '%\"sound\":%' OR " + " OR ".join("LOWER(c.rel) LIKE '%%%s'" % e for e in sorted(SOUND_EXT)) + ")"       # a superset of kind_of()=='sound' decided in SQL without parsing JSON
_PICTURE_PREFILTER = "c.meta_json LIKE '%\"width\":%'"
_ADDED_HIDDEN = "NOT EXISTS (SELECT 1 FROM sp_added a WHERE a.job_id=c.job_id AND a.rel=c.rel AND a.removed_at IS NOT NULL)"      # SYNC+: files whose adding was undone are hidden (soft: the rows stay), never deleted


def _clip_row(r, want=None):
    try:
        m = json.loads(r["meta_json"] or "{}")
    except ValueError:
        return None
    k = kind_of(m)
    if k == "other" or (want and k != want):
        return None
    return {"job_id": r["job_id"], "rel": r["rel"], "name": os.path.basename(r["rel"]), "kind": k, "m": m, "project_id": r["project_id"], "day_id": r["day_id"],
            "day_date": r["day_date"], "card": r["card_label"] or r["source_name"], "root": r["source_path"], "key": (r["job_id"], r["rel"])}


def load_clips(project_id=None, job_id=None, keys=None, sound_only=False):
    """Every clip of the (open) project(s) with its context: [{job_id, rel, name, kind, m, project_id, day_id, day_date, card, key}]. `job_id` narrows it to one offload.
    `keys` = [(job_id, rel)] loads exactly those clips (indexed on the primary key); `sound_only` skips the JSON parse of every picture clip (SQL prefilter, then kind_of decides)."""
    if keys is not None:
        out = []
        keys = list(dict.fromkeys(keys))
        for i in range(0, len(keys), 300):
            part = keys[i:i + 300]
            for r in db.q(_CLIP_SQL + " WHERE (c.job_id, c.rel) IN (VALUES %s)" % ",".join("(?,?)" for _ in part) + (" AND " + _ADDED_HIDDEN if config.SYNC_ONLY else "") + " ORDER BY c.job_id, c.rel", tuple(x for k in part for x in k)):
                c = _clip_row(r)
                if c:
                    out.append(c)
        return out
    conds = [(x, v) for x, v in (("j.project_id=?", project_id), ("c.job_id=?", job_id)) if v]
    if config.SYNC_ONLY:
        conds.append((_ADDED_HIDDEN, None))
    if sound_only:
        conds.append((_SOUND_PREFILTER, None))
    sql = _CLIP_SQL + (" WHERE " + " AND ".join(x for x, _v in conds) if conds else "") + " ORDER BY c.job_id, c.rel"
    out = []
    for r in db.q(sql, tuple(v for _x, v in conds if v is not None)):
        c = _clip_row(r, "sound" if sound_only else None)
        if c:
            out.append(c)
    return out


def any_clip_of_kind(project_id, kind):
    """Is there at least one clip of this kind ('video' / 'sound') in the project? Stops at the first one (a lazy cursor over the SQL prefilter), never parses the whole table."""
    pre = _SOUND_PREFILTER if kind == "sound" else _PICTURE_PREFILTER
    cur = db.conn().execute(_CLIP_SQL + " WHERE j.project_id=? AND " + pre, (project_id,))
    for r in cur:
        if _clip_row(dict(r), kind):
            cur.close()
            return True
    return False


def media_path(job_id, rel):
    """The first connected verified copy of a clip; None when no copy is attached."""
    if not isinstance(rel, str) or not rel or os.path.isabs(rel) or "\0" in rel or ".." in rel.replace("\\", "/").split("/"):
        return None                                                  # a clip path is always relative and stays inside the card's folder
    if not (db.one("SELECT 1 FROM job_file WHERE job_id=? AND rel=?", (job_id, rel)) or db.one("SELECT 1 FROM clip WHERE job_id=? AND rel=?", (job_id, rel))):
        return None                                                  # and it must be a file this job really copied
    from . import relink                                             # ONE resolver: the recorded copy, then a folder link, then a clip link made by Relink
    return relink.locate(job_id, rel)


# ---------------------------------------------------------------------------------------------------------------- evidence
def video_tc(v):
    """(start seconds of day, fps, duration) of a video clip from its timecode, or (None, fps, dur). A person's timecode fix (user field `tc`) wins."""
    t = v["m"].get("technical") or {}
    fps = t.get("fps")
    label = user_val(v["m"], "tc") or t.get("timecode")
    dur = float(t["duration"]) if t.get("duration") else None
    if not fps or not label:
        return None, fps, dur
    return tcm.label_to_seconds(label, fps), float(fps), dur


def sound_tc(a):
    s = a["m"].get("sound") or {}
    over = user_val(a["m"], "tc")
    if over and s.get("rate") and s.get("tc_fps"):
        st = tcm.label_to_seconds(over, s["tc_fps"])
    else:
        st = s.get("start_seconds")
    return st, s.get("duration")


def _barred(v, a):
    """True when a hand decision or the project keeps this sound file away from this clip for good: another project, or sound the person BOUND to one camera. (Not the day: a day only orders.)"""
    if v["project_id"] != a["project_id"]:
        return True
    bound = user_val(a["m"], "bound_angle")
    if bound:                                            # sound bound to one camera by hand: matched only against that camera's clips
        from . import names
        if names.norm_label(names.angle_of(v["m"], v.get("card"))) != names.norm_label(bound):
            return True
    return False


def _eligible(v, a):
    if _barred(v, a):
        return False
    dv = _local_dt(((v["m"].get("technical") or {}).get("date")))
    sb = (a["m"].get("sound") or {}).get("bext") or {}
    da = _local_dt("%sT%s" % (sb["date"], sb.get("time") or "00:00:00")) if sb.get("date") else None
    if dv and da:
        if dv.date() == da.date():
            return True
        # another calendar date: only a take that really crosses midnight (the two clocks within 3 hours). Time-of-day timecode repeats every day, so the same clock time
        # yesterday must never pair with today's clip.
        return abs((dv - da).total_seconds()) <= 3 * 3600
    return v["day_id"] == a["day_id"]


def evidence(v, a):
    """Cheap evidence of video v against sound a: {tc, slate, time (each 0..1 or None), tc_offset (samples), note}. DB-free, no audio read."""
    ev = {"tc": None, "slate": None, "time": None, "tc_offset": None, "notes": []}
    vs, fps, vd = video_tc(v)
    as_, ad = sound_tc(a)
    rate = (a["m"].get("sound") or {}).get("rate")
    if vs is not None and as_ is not None and vd and ad and rate:
        diff = vs - as_
        if diff > 43200:
            diff -= 86400
        elif diff < -43200:
            diff += 86400
        lo, hi = max(0.0, -diff), min(vd, ad - diff)              # stretch of the video the sound covers
        ov = hi - lo
        if ov >= 1.0 / (fps or 25):
            ev["tc"] = round(0.55 + 0.4 * min(1.0, ov / vd), 3)
            ev["tc_offset"] = int(round(diff * rate))
    sv, sa = video_slate(v["m"]), sound_slate(a["m"])
    if sv["scene"] and sa["scene"]:
        same_s = _norm_id(sv["scene"]) == _norm_id(sa["scene"])
        if sv["take"] and sa["take"]:
            same_t = _norm_id(sv["take"]) == _norm_id(sa["take"])
            ev["slate"] = 0.8 if (same_s and same_t) else 0.0
            if not (same_s and same_t):
                ev["notes"].append("slate differs (video %s/%s, sound %s/%s)" % (sv["scene"], sv["take"], sa["scene"], sa["take"]))
        elif same_s:
            ev["slate"] = 0.3
        else:
            ev["slate"] = 0.0
    elif sv["take"] and sa["take"] and not sv["scene"] and not sa["scene"] and _norm_id(sv["take"]) == _norm_id(sa["take"]):
        ev["slate"] = 0.25
    dv = _local_dt((v["m"].get("technical") or {}).get("date"))
    sb = (a["m"].get("sound") or {}).get("bext") or {}
    da = _local_dt("%sT%s" % (sb["date"], sb.get("time"))) if sb.get("date") and sb.get("time") else None
    if dv and da:
        dt = abs((dv - da).total_seconds())
        ev["time"] = 0.45 if dt <= 90 else 0.25 if dt <= 600 else 0.0
    return ev


def combined(ev):
    p = 1.0
    seen = False
    for k in ("tc", "slate", "time"):
        if ev.get(k):
            p *= (1 - ev[k]); seen = True
    s = round(1 - p, 3) if seen else 0.0
    if ev.get("slate") == 0.0 and ev.get("tc") is None:
        s = s * 0.3                                           # the slates contradict each other and nothing else supports the pair
    return s


# ---------------------------------------------------------------------------------------------------------------- waveform
def _env(x, rate):
    d = max(1, int(round(rate / COARSE_HZ)))
    n = len(x) // d * d
    return np.abs(x[:n]).reshape(-1, d).mean(axis=1).astype(np.float32)


def sound_env(a, path):
    """Envelope (1 kHz) of a whole WAV, streamed block by block (never the file in memory), cached by checksum."""
    s = a["m"]["sound"]
    ck = ((a["m"].get("checksum") or {}).get("value") or path, s["rate"])
    with _lock:
        if ck in _env_cache:
            return _env_cache[ck]
    info = bwf.read(path)
    if not info.get("ok"):
        return None
    d = max(1, int(round(info["format"]["rate"] / COARSE_HZ)))
    blk = d * 20000
    parts, pos = [], 0
    while pos < info["frames"]:
        b = soundqc.read_block(path, info, pos, blk)
        if b is None or not len(b):
            break
        m = np.abs(b).mean(axis=1)
        n = len(m) // d * d
        if n:
            parts.append(m[:n].reshape(-1, d).mean(axis=1).astype(np.float32))
        # always advances, by the frames the whole bins consumed: a read the size cap made short can end inside a bin, and the next read then starts at that bin, so no bin loses its tail. Only the LAST
        # block may end inside a bin: that tail (under 1 ms) is dropped, like `_env` does for the camera side, so bin i is still exactly frames i*d .. (i+1)*d
        pos += (n if n and pos + len(b) < info["frames"] else len(b))
    env =np.concatenate(parts) if parts else np.zeros(0, np.float32)
    with _lock:
        if len(_env_cache) > 12:
            _env_cache.pop(next(iter(_env_cache)))
        _env_cache[ck] = env
    return env


def _ncc(long_, short):
    """Normalized cross-correlation of `short` against every position of `long_` (FFT). -> array len(long)-len(short)+1."""
    n, m = len(long_), len(short)
    if m < 8 or n < m:
        return None
    s = short.astype(np.float64) - short.mean()
    nrm = math.sqrt(float((s * s).sum())) or 1.0
    size = 1 << int(math.ceil(math.log2(n + m)))
    f = np.fft.rfft(long_.astype(np.float64), size)
    g = np.fft.rfft(s[::-1], size)
    corr = np.fft.irfft(f * g, size)[m - 1:n]
    L = long_.astype(np.float64)
    c1 = np.concatenate([[0.0], np.cumsum(L)])
    c2 = np.concatenate([[0.0], np.cumsum(L * L)])
    win = c1[m:] - c1[:-m]
    wsq = c2[m:] - c2[:-m]
    var = np.maximum(wsq - win * win / m, 1e-12)
    return corr / (nrm * np.sqrt(var))


def _z(vals, idx, guard=50):
    """How far above the background the peak at idx stands, in standard deviations of the background (the peak's surroundings are left out)."""
    mask = np.ones(len(vals), bool)
    mask[max(0, idx - guard):idx + guard + 1] = False
    bg = vals[mask]
    if len(bg) < 8:
        return 0.0
    sd = float(bg.std()) or 1e-9
    return float((vals[idx] - bg.mean()) / sd)


def _conf(z):
    return round(max(0.0, min(1.0, (z - 6.0) / 8.0)), 3)


def _gcc(seg, win, rate):
    """GCC-PHAT of a camera window against a sound segment -> (lag in samples of seg where win starts, z). Band 100 Hz - 8 kHz keeps rumble and hiss out of the phase."""
    n = len(seg) + len(win)
    size = 1 << int(math.ceil(math.log2(n)))
    X = np.fft.rfft(seg.astype(np.float64), size)
    Y = np.fft.rfft(win.astype(np.float64), size)
    R = X * np.conj(Y)
    R /= (np.abs(R) + 1e-9)
    fr = np.fft.rfftfreq(size, 1.0 / rate)
    R[(fr < 100) | (fr > min(8000, rate / 2 * 0.9))] = 0
    r = np.fft.irfft(R, size)[:len(seg) - len(win) + 1]
    if not len(r):
        return None, 0.0
    i = int(np.argmax(r))
    return i, _z(r, i, guard=int(rate * 0.002) + 4)


def _audio_tracks(v):
    """How many separate MONO audio streams a camera file carries when they are meant to be read together (an ARRIRAW MXF has 5): 0 = read the first stream only."""
    t = (v["m"].get("technical") or {})
    n = int(t.get("audio_tracks") or 0)
    return n if n > 1 and int(t.get("audio_channels") or 0) == n else 0


def camera_audio(v, path, rate, start, dur):
    return soundqc.decode_ffmpeg(path, rate, True, start=start, dur=dur, tracks=_audio_tracks(v))


def camera_stream(v, path, rate):
    """The camera's whole audio as float32 mono blocks, one decode pass (tests replace this)."""
    return soundqc.stream_ffmpeg(path, rate, tracks=_audio_tracks(v))


# ---- waveform search, round 2: the whole clip against the whole recorder, every shift (no 60 s head, no day gate)
ENV_VER = 2
MIN_OVERLAP_S = 20.0          # a shift is only scored when at least this much (or 80 % of the shorter file) of the two overlap
SCORE_LO, SCORE_HI = 0.10, 0.30          # coarse score ncc * (1 - 1/ratio): at or below LO confidence 0, at or above HI confidence 1 (calibrated on the GoPro card pairs and the RITMO set, see the round 2 report)
FINE_OK_Z, FINE_CAP = 6.0, 0.45     # the fine stage must find a peak at least this far above its background (wrong pairs measured 3.4-4.6, true pairs 10-780), else the confidence is capped below MATCH_MIN
FINE_PAD_S = 0.15           # the fine (GCC-PHAT) stage may move the coarse answer by at most this much: it can never jump to another beat
WIN_S, WIN_MAX = 15.0, 12      # music and other hard material: the clip is cut into up to WIN_MAX evenly spaced stretches of WIN_S seconds and each one is aligned on its own (raw waveform, GCC-PHAT)
WIN_Z = 5.5                    # a stretch counts when its peak stands this far above its own background. Calibrated on synthetic room-microphone music, the GoPro card and the RITMO set: a true stretch has median z 7 (10th percentile 5.5), a stretch at a wrong shift median 5 (90th percentile 6.8), so ONE stretch proves nothing; it is the AGREEMENT of the offsets that does (false accept 0.2 % per random wrong shift, 0.6 % for the best of three shifts, 0 of 18 recorded wrong pairs)
WIN_CANDS = 5                  # whole-clip peaks the stretches are tried at (a song with exact repeats can hide the true shift below the third peak)
ALT_MARGIN, AMBIG_MARGIN, RATIO_CLEAR = 0.25, 0.25, 1.5    # ties go to the whole-clip winner: another shift needs this much more of the stretches (share) to beat it; two shifts whose shares differ by less are near-equal, and then the answer is "ambiguous: check" unless the whole-clip winner leads its runner-up by this ratio
WIN_LO, WIN_HI = 0.30, 0.55   # confidence 0 when this share of the stretches (or less) agree, 1 when this share or more do; 0.5 (MATCH_MIN) is a share of 0.425
WIN_BAND_S = 0.03              # stretches whose answers lie within this much of each other agree (drift beyond this is handled by the line fit, see _line_inliers). Was 0.06: the stretches of a LOOPED song at a wrong repeat scattered 50 ms and passed, the true ones sat within 4 ms (BREK, DSCF0623)
WIN_PRE_NCC = 0.15             # the stretches are only tried when the whole-clip search found at least this much correlation at its best shift
WIN_PRE_NCC_LONG, WIN_PRE_LONG_S = 0.08, 40.0      # ... or this much over an overlap of at least this many seconds (wrong pairs measured on the BREK set peak at ncc 0.07-0.13 but only where the overlap is the 20 s minimum)
WIN_PAD_S = 0.2
DRIFT_PAD_S = 0.4
DRIFT_MIN_OVERLAP_S = 40.0
WAVE_MAX = 16                # recorders tried per camera (best evidence and best date first)
DETREND_BINS = 2001
_cam_cache: dict = {}
PCM_KEEP_BYTES = 400 * 1000 * 1000        # the camera audio of the clip being aligned (float32 mono: 400 MB = 34 minutes at 48 kHz) stays in memory between the whole-clip pass and the fine stage; longer clips are read again
_pcm_keep: dict = {}                      # {cache key of camera_env: [blocks]}: at most ONE clip, dropped when its evaluation ends (pcm_drop)


def pcm_drop():
    with _lock:
        _pcm_keep.clear()


class _EnvAcc:
    """Streaming envelopes, one pass, a block boundary never moves a bin: per bin of `d` samples (1) the mean absolute FIRST DIFFERENCE (the high-frequency content of the sound, which
    hardly depends on how far the microphone was from it) and (2) the mean absolute value (the plain level, which holds up when the camera's noise floor drowns the quiet high end). Several
    channels are averaged AFTER taking the difference / absolute value, so an inverted channel cannot cancel. env() -> (hp, abs)."""

    def __init__(self, d):
        self.d, self.prev, self.n, self.peak = d, None, 0, 0.0
        self.buf = [np.zeros(0, np.float64), np.zeros(0, np.float64)]
        self.parts = ([], [])

    def feed(self, x):
        x = np.asarray(x, np.float64)
        if x.ndim == 1:
            x = x[:, None]
        if not len(x):
            return
        self.n += len(x)
        self.peak = max(self.peak, float(np.abs(x).max()))
        y = np.diff(x, axis=0, prepend=x[:1] if self.prev is None else self.prev)
        self.prev = x[-1:]
        for i, a in enumerate((np.abs(y).mean(axis=1), np.abs(x).mean(axis=1))):
            a = np.concatenate([self.buf[i], a])
            n = len(a) // self.d * self.d
            if n:
                self.parts[i].append(a[:n].reshape(-1, self.d).mean(axis=1).astype(np.float32))
            self.buf[i] = a[n:]

    def env(self):
        return tuple(np.concatenate(p) if p else np.zeros(0, np.float32) for p in self.parts)


_coded_cache: dict = {}


def _coded_audio(path):
    """The decoded samples of a non-RIFF sound file ((array [frames, ch], rate)), cached (the last two files)."""
    try:
        st = os.stat(path)
        ck = (path, st.st_size, st.st_mtime_ns)
    except OSError:
        return None
    with _lock:
        if ck in _coded_cache:
            return _coded_cache[ck]
    got = soundqc.decode_coded(path)
    if got is None:
        return None
    with _lock:
        if len(_coded_cache) > 1:
            _coded_cache.pop(next(iter(_coded_cache)))
        _coded_cache[ck] = got
    return got


def sound_info(path):
    """bwf.read's dict for a RIFF wave; for any other sound file (mp3, m4a, aac, flac, aiff, caf) a dict of the same shape ({ok, frames, format: {rate, channels}, coded: True}) made from
    the decoded file, with the decoder delay already dropped, so a master in mp3 is matched like the wave of the same master."""
    info = bwf.read(path)
    if info.get("ok") or not soundqc.is_coded_name(path):
        return info
    got = _coded_audio(path)
    if got is None:
        return info
    arr, rate = got
    return {"ok": True, "coded": True, "frames": len(arr), "format": {"rate": rate, "channels": arr.shape[1]}, "problems": []}


def _read_block(path, info, start, count):
    if info.get("reader"):                                      # another camera's audio held in memory (dit/camalign.py): float32 (n, 1)
        return info["reader"](start, count)
    if info.get("coded"):
        got = _coded_audio(path)
        return None if got is None else got[0][start:start + count]
    return soundqc.read_block(path, info, start, count)


def wave_env(a, path):
    """Round 2 envelope of a whole sound file (one pass, cached by checksum): -> (env float32, peak). None when the file cannot be read."""
    s = a["m"]["sound"]
    ck = ("wv%d" % ENV_VER, (a["m"].get("checksum") or {}).get("value") or path, s["rate"])
    with _lock:
        if ck in _env_cache:
            return _env_cache[ck]
    info = sound_info(path)
    if not info.get("ok") or not info.get("frames"):
        return None
    d = max(1, int(round(info["format"]["rate"] / COARSE_HZ)))
    acc, blk, pos = _EnvAcc(d), d * 20000, 0
    while pos < info["frames"]:
        b = _read_block(path, info, pos, blk)
        if b is None or not len(b):
            break
        acc.feed(b)
        pos += len(b)
    out = (acc.env(), acc.peak)
    with _lock:
        if len(_env_cache) > 12:
            _env_cache.pop(next(iter(_env_cache)))
        _env_cache[ck] = out
    return out


def camera_env(v, vpath, rate):
    """Round 2 envelope of the camera's whole audio, decoded once and cached by file (path, size, time): -> (env, peak, seconds) or None."""
    try:
        st = os.stat(vpath)
        ck = (vpath, st.st_size, st.st_mtime_ns, rate, ENV_VER)
    except OSError:
        ck = None
    with _lock:
        if ck and ck in _cam_cache:
            return _cam_cache[ck]
    d = max(1, int(round(rate / COARSE_HZ)))
    acc = _EnvAcc(d)
    spans = _grid(float((v["m"].get("technical") or {}).get("duration") or 0))
    want = [(int(round(s * rate)), int(round(w * rate))) for s, w in spans]
    pieces, pos = [[] for _ in want], 0
    kept, kept_n = [], 0                                           # the blocks of this ONE pass, held (up to PCM_KEEP_BYTES) for the fine-stage stretches, so the file is not read a second time
    for blk in camera_stream(v, vpath, rate):
        if kept is not None:
            kept_n += blk.nbytes
            if kept_n > PCM_KEEP_BYTES:
                kept = None
            else:
                kept.append(blk)
        acc.feed(blk)
        for i, (s, n) in enumerate(want):                          # the evenly spaced stretches the music-confidence check needs come from this same pass
            lo, hi = max(s, pos), min(s + n, pos + len(blk))
            if hi > lo:
                pieces[i].append(blk[lo - pos:hi - pos])
        pos += len(blk)
    if not acc.n:
        return None
    wins = [np.concatenate(p) if p else None for p in pieces]
    out = (acc.env(), acc.peak, acc.n / float(rate), spans, wins)
    with _lock:
        _pcm_keep.clear()
        if ck and kept:
            _pcm_keep[ck] = kept
    if ck:
        with _lock:
            if len(_cam_cache) > 4:
                _cam_cache.pop(next(iter(_cam_cache)))
            _cam_cache[ck] = out
    return out


def _grid_range(lo, hi):
    """Evenly spaced stretches of the camera time span [lo, hi) seconds, [(start s, seconds)]."""
    dur = hi - lo
    n = min(WIN_MAX, max(3, int(dur // (WIN_S * 1.2))))            # at least three stretches (the rule needs three that agree), up to WIN_MAX of WIN_S seconds
    w = min(WIN_S, dur / (n * 1.1))
    if w < 4.0:
        return []                                                  # a span under about 13 s has no room for three stretches that carry enough sound
    return [(float(s), float(w)) for s in np.linspace(lo + 0.3, hi - w - 0.3, n)]


def _grid(dur):
    """Evenly spaced stretches of a clip, [(start s, seconds)]: the same ones for every recorder it is tried against, so the camera is decoded once."""
    return _grid_range(0.0, dur)


def _feat(e):
    """Envelope -> the feature that is correlated: log (so loud and quiet stretches count alike) minus its own 2 s moving mean (so a level that differs between the two microphones does not matter)."""
    x = np.log(e.astype(np.float64) + 1e-4 * (float(np.median(e)) + 1e-9) + 1e-9)
    c = np.concatenate([[0.0], np.cumsum(x)])
    i = np.arange(len(x))
    lo, hi = np.maximum(0, i - DETREND_BINS // 2), np.minimum(len(x), i + DETREND_BINS // 2 + 1)
    return x - (c[hi] - c[lo]) / (hi - lo)


def _xcorr_masked(x, y, minov):
    """Normalized correlation of y (the camera, length M) against x (the recorder, length N) at EVERY shift where they overlap by at least `minov` bins, each over its own overlap.
    Shift L: y[j] with x[j+L], L = -(M-minov) .. N-minov. -> (shifts, ncc with nan where the overlap is too short)."""
    N, M = len(x), len(y)
    size = 1 << int(math.ceil(math.log2(N + M)))
    cc = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(y[::-1], size), size)[:N + M - 1]
    L = np.arange(N + M - 1) - (M - 1)
    j0, j1 = np.maximum(0, -L), np.minimum(M, N - L)
    n = (j1 - j0).astype(np.float64)
    cx, cx2 = np.concatenate([[0.0], np.cumsum(x)]), np.concatenate([[0.0], np.cumsum(x * x)])
    cy, cy2 = np.concatenate([[0.0], np.cumsum(y)]), np.concatenate([[0.0], np.cumsum(y * y)])
    a, b = np.clip(j0 + L, 0, N), np.clip(j1 + L, 0, N)
    sx, sx2 = cx[b] - cx[a], cx2[b] - cx2[a]
    j0c, j1c = np.clip(j0, 0, M), np.clip(j1, 0, M)
    sy, sy2 = cy[j1c] - cy[j0c], cy2[j1c] - cy2[j0c]
    nn = np.maximum(n, 1.0)
    den = np.sqrt(np.maximum(sx2 - sx * sx / nn, 1e-12) * np.maximum(sy2 - sy * sy / nn, 1e-12))
    return L, np.where(n >= minov, (cc - sx * sy / nn) / den, np.nan)


def _peak_stats(L, r, guard):
    """The best shift and how much it stands out: peak ncc, z (peak vs the rest, the rest = everything but +-guard bins around it) and ratio ((peak - mean) / (best other peak - mean))."""
    k = int(np.nanargmax(r))
    keep = ~np.isnan(r)
    keep[max(0, k - guard):k + guard + 1] = False
    bg = r[keep]
    if len(bg) < 8:
        return int(L[k]), float(r[k]), 0.0, 1.0
    mu, sd = float(bg.mean()), float(bg.std()) or 1e-9
    return int(L[k]), float(r[k]), (float(r[k]) - mu) / sd, (float(r[k]) - mu) / max(float(bg.max()) - mu, 1e-9)


def _coarse_conf(ncc, ratio):
    """Confidence of the whole-clip search: the correlation of the two envelopes at the best shift, discounted by how close the runner-up is (score = ncc * (1 - 1/ratio)); 0 at SCORE_LO,
    1 at SCORE_HI, so 0.5 (MATCH_MIN) is a score of 0.20. Calibrated on real footage, not tuned to one file (2026-11-28, 9 cameras x 7 recorders = 63 pairs: the GoPro card, the RITMO
    360 set, the Zoom played backwards, the Zoom cut so it holds only part of a take): the 8 full-overlap true pairs scored 0.41-0.86, the 2 true pairs with only about half the take
    in the recorder 0.14 and 0.20, and the 51 wrong pairs 0.002-0.107 (the highest: a GoPro chapter against another take's WAV, and against the Zoom). Two true pairs were not found
    and score like wrong ones: an Insta360 minute chunk (its own answer key is weak) 0.07, and a GoPro MAX against a recorder that holds only 25 s of it 0.03."""
    s = ncc * (1.0 - 1.0 / max(ratio, 1.0))
    return round(max(0.0, min(1.0, (s - SCORE_LO) / (SCORE_HI - SCORE_LO))), 3), round(s, 3)


def _loudest(env, lo, hi, w):
    """Start bin of the loudest w-bin stretch of env inside [lo, hi)."""
    c = np.concatenate([[0.0], np.cumsum(env[lo:hi].astype(np.float64))])
    if hi - lo <= w:
        return lo
    return lo + int(np.argmax(c[w:] - c[:-w]))


def _cam_windows(v, vpath, rate, spans):
    """Stretches of the camera's audio, [(start_s, seconds)] -> [float32 array or None], cut from ONE decode pass counted in samples, so they sit on the same time base as the envelope. (A
    seek with -ss does not: on some files it lands tens of ms to 150 ms away from where the same sample is in a pass from the start, measured on the RITMO Ricoh export.)"""
    want = [(int(round(s * rate)), int(round(w * rate))) for s, w in spans]
    out = [[] for _ in want]
    end, pos = max((s + n for s, n in want), default=0), 0
    try:
        st = os.stat(vpath)
        ck = (vpath, st.st_size, st.st_mtime_ns, rate, ENV_VER)
    except OSError:
        ck = None
    with _lock:
        held = _pcm_keep.get(ck) if ck else None                  # the blocks camera_env already decoded in its pass: the very same samples, no second read of the file
    for blk in (iter(held) if held else camera_stream(v, vpath, rate)):
        for i, (s, n) in enumerate(want):
            lo, hi = max(s, pos), min(s + n, pos + len(blk))
            if hi > lo:
                out[i].append(blk[lo - pos:hi - pos])
        pos += len(blk)
        if pos >= end:
            break
    return [np.concatenate(o) if o else None for o in out]


def _fine(win, info, apath, rate, off, t_s, pad):
    """GCC-PHAT of a stretch of the camera's audio (`win`, starting at camera time t_s) against the sound file around the predicted position (the shift `off` found so far +- pad). -> (offset at camera t=0, z) or None."""
    if win is None or len(win) < rate * 2 or float(np.abs(win).max()) < 1e-4:
        return None
    exp = int(off + t_s * rate)
    s0 = max(0, exp - pad)
    seg = _read_block(apath, info, s0, len(win) + 2 * pad)
    if seg is None or len(seg) <= len(win):
        return None
    seg = seg.mean(axis=1) if seg.shape[1] > 1 else seg[:, 0]
    lag, z = _gcc(seg, win, rate)
    if lag is None:
        return None
    if (lag <= 2 and s0 > 0) or (lag >= len(seg) - len(win) - 2 and s0 + len(seg) < info["frames"]):       # the best peak sits on the edge of the search range: it is not a peak of this place, it may be another beat
        return int(s0 + lag - t_s * rate), 0.0
    return int(round(s0 + lag - t_s * rate)), z


def _top_peaks(L, r, k, sep):
    """The k best shifts of a correlation curve, each at least `sep` bins from the others: [(shift, ncc)]."""
    r2 = np.where(np.isnan(r), -np.inf, r).astype(np.float64)
    out = []
    for _ in range(k):
        i = int(np.argmax(r2))
        if not np.isfinite(r2[i]):
            break
        out.append((int(L[i]), float(r2[i])))
        r2[max(0, i - sep):i + sep + 1] = -np.inf
    return out


def _agree(info, apath, rate, off, spans, wins):
    """Align each evenly spaced stretch of the camera on its own against the sound file around the shift `off`, and count how many of them agree (music heard through a room
    microphone repeats itself, so the whole-clip curve has several nearly equal peaks; the raw waveforms of single stretches do not repeat). -> {n, good, inb, conf}: n stretches that fit
    inside the file, good = those whose peak is WIN_Z above its background, inb = the largest group of good ones whose answers lie within WIN_BAND_S, conf from the share of n in it."""
    pad, rows = int(WIN_PAD_S * rate), []
    for (s, w), win in zip(spans, wins):
        if win is None:
            continue
        exp = off + int(s * rate)
        if exp - pad < 0 or exp + len(win) + pad > info["frames"]:
            continue
        f = _fine(win, info, apath, rate, off, s, pad)
        if f is not None:
            rows.append((s + w / 2.0, f[0], f[1], s))                  # (middle of the stretch, offset it found, its peak z, its start)
    n = len(rows)
    good = [r for r in rows if r[2] >= WIN_Z]
    srt, inb, j, band = sorted(good, key=lambda r: r[1]), [], 0, WIN_BAND_S * rate
    for i in range(len(srt)):
        while srt[i][1] - srt[j][1] > band:
            j += 1
        if i - j + 1 > len(inb):
            inb = srt[j:i + 1]
    lin, slope = _line_inliers(good, rate)                     # a camera whose clock runs a few hundred ppm off the master drifts 0.1-0.2 s over a song: its stretches agree on a LINE, not on one offset
    if len(lin) >= LINE_NEED and len(lin) > len(inb):
        inb = lin
    else:
        slope = 0.0
    need = 3                                                   # three agreeing stretches at least, and so at least three stretches that fit inside the sound file (one or two prove nothing: a wrong shift with a tiny overlap showed a single lucky peak)
    total = max(n, sum(1 for w in wins if w is not None))      # the share is of ALL the stretches of the clip, not of those that happen to fit at this shift: a wrong shift with a small overlap must not win on a few lucky stretches
    conf = 0.0
    if n >= 3 and len(inb) >= need:
        conf = max(0.0, min(1.0, (len(inb) / float(total) - WIN_LO) / (WIN_HI - WIN_LO)))
    return {"n": n, "total": total, "good": good, "inb": inb, "conf": round(conf, 3), "rows": rows, "slope": slope}


LINE_TOL_S = 0.012          # the stretches of a true shift sit within this of one line (measured on the BREK live set: 1-10 ms); the repeats of a looped song scatter 30-50 ms
LINE_NEED = 5               # a line has two free numbers and a stretch's answer is one, so five that fit it are three more than the line itself uses: as convincing as three at one offset. (Four fitted a wrong repeat of a looped song on the BREK set.)
DRIFT_MAX_PPM = 1500        # a camera clock or a master at another speed by more than this is not a clock difference
LINE_SPREAD_S = 20.0        # the two stretches that define the line are at least this far apart in the clip


def _line_inliers(good, rate):
    """The largest group of stretch answers (mid time s, offset samples, z, start) that lie on one straight line offset = a + k t with |k| under DRIFT_MAX_PPM, within LINE_TOL_S:
    a camera and a master that run at slightly different speeds drift apart steadily. -> (group, k samples per second). The line is refitted on its inliers once."""
    g = sorted(good, key=lambda r: r[0])
    tol, best, bk = LINE_TOL_S * rate, [], 0.0
    kmax = DRIFT_MAX_PPM * 1e-6 * rate
    for i in range(len(g)):
        for j in range(i + 1, len(g)):
            dt = g[j][0] - g[i][0]
            if dt < LINE_SPREAD_S:
                continue
            k = (g[j][1] - g[i][1]) / dt
            if abs(k) > kmax:
                continue
            inl = [r for r in g if abs(r[1] - (g[i][1] + k * (r[0] - g[i][0]))) <= tol]
            if len(inl) > len(best):
                best, bk = inl, k
    if len(best) >= 3:
        t = np.array([r[0] for r in best]); o = np.array([r[1] for r in best], np.float64)
        if np.ptp(t) > 1.0:
            k, c = [float(q) for q in np.polyfit(t, o, 1)]
            if abs(k) <= kmax:
                inl = [r for r in g if abs(r[1] - (c + k * r[0])) <= tol]
                if len(inl) >= len(best):
                    best, bk = inl, float(k)
    return best, bk


def _choose(cs, rate, ratio):
    """Which of the shifts the stretches were tried at is the answer, and is it ambiguous? `cs` = [{off, share, conf}], the first one is the shift that won the whole-clip search.
    Ties go to that winner: another shift beats it only when it holds ALT_MARGIN more of the stretches and passes on its own. When the answer and the best other shift hold nearly the
    same share (under AMBIG_MARGIN) and the other one is a candidate (confidence CAND_MIN or more), a song that repeats has two places that fit: the answer is 'ambiguous: check' and is
    never placed, unless the whole-clip winner leads its own runner-up by RATIO_CLEAR. -> (pick, text or None)."""
    c0 = cs[0]
    alt = max(cs[1:], key=lambda c: (c["conf"], c["share"]), default=None)
    pick = alt if (alt and alt["conf"] >= MATCH_MIN and alt["share"] - c0["share"] >= ALT_MARGIN) else c0
    rival = max([c for c in cs if c is not pick], key=lambda c: c["share"], default=None)
    amb = None
    if rival and rival["conf"] >= CAND_MIN and pick["share"] - rival["share"] < AMBIG_MARGIN and not (pick is c0 and ratio >= RATIO_CLEAR):
        amb = "ambiguous: check. The sound fits at %.3f s and at %.3f s, which repeat in the music, and neither leads clearly" % (pick["off"] / float(rate), rival["off"] / float(rate))
    return pick, amb


def _rescue(res, fps, info, apath, rate, L, r, dec, d, bps, spans, wins, conf_c, ratio, floor=0.10, strict=False, regrid=None, cdur=None):
    """The whole-clip curve says 'a decent peak, but the runner-up is close' (a song heard through a room microphone). Try the five best shifts: each one is checked by aligning the
    evenly spaced stretches of the camera on their own; the share of ALL stretches that agree is its score, and `_choose` keeps the whole-clip winner on a tie. Writes the offset, confidence, drift and the counts into `res` and returns True when the
    stretches raise the confidence above the whole-clip one."""
    cs = []
    peaks = [c for c in _top_peaks(L, r, WIN_CANDS, int(bps * 1.0) // dec + 1) if c[1] >= max(floor, 0.5 * float(np.nanmax(r)))]
    # The stretches belong INSIDE the overlap of the two files at the shift being tried. A grid spread over the whole clip puts most of its stretches where the sound file does not
    # reach when the clip is much longer than the file (a 12 minute proxy against a 4 minute song: 3 of 12 stretches inside, and three that agree were never reachable) and a share
    # of ALL stretches punishes a true shift for the head and tail the recorder never heard. `regrid` cuts them per candidate shift from the one decode of the camera.
    grids = regrid([lag_i * dec * d for lag_i, _n in peaks]) if (regrid and peaks) else None
    for k, (lag_i, ncc_i) in enumerate(peaks):
        sp_k, wn_k = grids[k] if grids and grids[k] else (spans, wins)
        ag = _agree(info, apath, rate, lag_i * dec * d, sp_k, wn_k)
        cs.append({"off": lag_i * dec * d, "ncc": ncc_i, "ag": ag, "share": (len(ag["inb"]) / float(ag["total"])) if ag["n"] >= 3 else 0.0, "conf": ag["conf"]})
    if not cs:
        return False
    if grids:
        # Every shift is scored against the SAME number of stretches: the most any of them could hold. Each shift's own grid sits inside its own overlap, so a shift whose overlap is tiny (the
        # master's last 40 s against a 150 s clip) would otherwise hold 3 of 3 and tie a true shift that holds 8 of 8: a wrong shift with a small overlap must not win on a few lucky stretches.
        D = max(c["ag"]["total"] for c in cs)
        for c in cs:
            a_ = c["ag"]
            c["share"] = (len(a_["inb"]) / float(D)) if a_["n"] >= 3 else 0.0
            c["conf"] = round(max(0.0, min(1.0, (c["share"] - WIN_LO) / (WIN_HI - WIN_LO))), 3) if (a_["n"] >= 3 and len(a_["inb"]) >= 3) else 0.0
    pick, amb = _choose(cs, rate, ratio)
    if strict and not amb:                                         # camera against camera: material that repeats EXACTLY (a sampled loop, a looped backing track) fits at every repeat. Another shift at which at least two stretches
        for c in cs:                                               # fit and nearly all of those that fit agree is not luck: the clips cannot say which repeat they are on, so nothing is placed
            n_c, g_c = c["ag"]["n"], len(c["ag"]["inb"])
            if c is not pick and n_c >= 2 and g_c >= 2 and g_c >= 0.8 * n_c:
                amb = "ambiguous: check. The sound fits at %.3f s and at %.3f s, which repeat in the music, and neither leads clearly" % (pick["off"] / float(rate), c["off"] / float(rate))
                break
    res["alts"] = [{"shift_s": round(c["off"] / float(rate), 3), "ncc": round(c["ncc"], 3), "agree": len(c["ag"]["inb"]), "n": c["ag"]["n"], "total": c["ag"]["total"], "conf": c["conf"]} for c in cs]
    conf_p = min(pick["conf"], 0.45) if amb else pick["conf"]
    if amb:
        res["ambiguous"] = amb
    if conf_p <= conf_c and not amb:
        return False
    off_i, ag = pick["off"], pick["ag"]
    if not ag["inb"]:
        res.update(conf=conf_p)
        return True
    good = ag["good"]
    med = float(np.median([g[1] for g in ag["inb"]]))
    core = sorted([g for g in good if abs(g[1] - med) <= 0.3 * rate], key=lambda g: g[0])
    third = max(1, len(core) // 3)
    head, tail = core[:third], core[-third:]
    a_head = int(np.median([g[1] for g in head]))
    res.update(conf=conf_p, a_at_v0=a_head, z_fine=round(float(max(g[2] for g in ag["inb"])), 1), agree=len(ag["inb"]), n_win=ag["n"], window_start_s=round(float(np.median([g[3] for g in head])), 3),
               method_note="stretches")
    t_h, t_t = float(np.median([g[3] for g in head])), float(np.median([g[3] for g in tail]))
    if len(core) >= 2 and t_t - t_h > 10.0:
        drift = int(np.median([g[1] for g in tail])) - a_head
        res.update(drift_samples=int(drift), drift_t_s=round(t_t, 3), drift_frames=round(drift / rate * fps, 3), drift_flag=abs(drift / rate * fps) > DRIFT_FRAMES,
                   drift_ppm=round(drift / ((t_t - t_h) * rate) * 1e6, 1))
    inl = sorted(ag["inb"], key=lambda g: g[0])
    if len(inl) >= 3 and inl[-1][0] - inl[0][0] >= LINE_SPREAD_S:
        # one offset for the whole take: the straight line through the stretches, read in the MIDDLE of the overlap (a take that drifts is wrong by the drift at one end and right at the other
        # when it is placed by its head; the middle splits it, which is also where a person puts the sync mark).
        k, c = [float(q) for q in np.polyfit([g[0] for g in inl], [g[1] for g in inl], 1)]      # plain floats: these go straight into the result row's JSON
        if abs(k) <= DRIFT_MAX_PPM * 1e-6 * rate:
            lo_t = max(0.0, -off_i / float(rate))
            hi_t = min(cdur, (info["frames"] - off_i) / float(rate)) if cdur else inl[-1][0]
            t_mid = (lo_t + hi_t) / 2.0
            res.update(a_at_v0=int(round(c + k * t_mid)), drift_ppm=round(k / rate * 1e6, 1), anchor_s=round(t_mid, 3))
            if "drift_samples" in res:
                res.update(drift_samples=int(round(k * (t_t - t_h))), drift_frames=round(k * (t_t - t_h) / rate * fps, 3), drift_flag=abs(k * (t_t - t_h) / rate * fps) > DRIFT_FRAMES)
    return True


def wave_align(v, vpath, a, apath, want_drift=True, x=None):
    """Waveform alignment of the camera's own audio against a sound file, nothing else (no timecode, date or name): {a_at_v0 (the sound file's sample at the clip's first frame; negative = the
    file starts after the picture), conf, z, ncc, ratio, z_fine, window_start_s, drift_samples / drift_ppm / drift_frames / drift_flag, audio_tracks}. None when either side has no usable audio.
    Coarse: the camera's WHOLE audio (not a head) against the WHOLE file at every shift where they overlap, so a camera that rolled long before or after the recorder is found. Fine: GCC-PHAT
    on the raw samples within +-FINE_PAD_S of the coarse answer. Drift: the same fine step again near the end of the overlap."""
    if not HAVE_NP:
        return None
    ext = os.path.splitext(v["rel"])[1].lower()
    if x is None and (ext in NO_AUDIO_DECODE or not (v["m"].get("technical") or {}).get("audio")):
        return None
    # `x` (dit/camalign.py): camera against CAMERA. {cam: (env, peak, seconds, spans, stretches) of the first camera, info: the other camera's audio as a sound-file dict with a `reader`,
    # we: its (env, peak), wins: stretches of the first camera cut at given spans, hz: the coarse envelope rate}: everything below is then the very same search, tie-break and confidence rule
    info = x["info"] if x else sound_info(apath)
    if not info.get("ok") or not info.get("frames"):
        return None
    rate = info["format"]["rate"]
    cam = x["cam"] if x else camera_env(v, vpath, rate)
    if cam is None:
        return None
    ecs, peak, cdur, gspans, gwins = cam
    if peak < 1e-4:
        return {"conf": 0.0, "z": 0.0, "note": "the camera audio is silent"}
    we = x["we"] if x else wave_env(a, apath)
    if we is None:
        return None
    ews = we[0]
    d = max(1, int(round(rate / (x["hz"] if x else COARSE_HZ))))
    bps = rate / float(d)                                           # bins per second
    short = min(len(ecs[0]), len(ews[0]))
    if short < MIN_WINDOW_S * bps:
        return {"conf": 0.0, "z": 0.0, "too_short": True, "note": "the sound file (%.1f s) or the clip (%.1f s) is too short to compare: needs at least %.0f s in both" % (info["frames"] / rate, cdur, MIN_WINDOW_S)}
    minov = int(min(MIN_OVERLAP_S * bps, 0.8 * short))
    dec = max(1, int(math.ceil((len(ecs[0]) + len(ews[0])) / 8e6)))      # a very long pair is searched at 1/dec of the resolution first
    best = None
    for fi, fname in enumerate(("hp", "abs")):                      # two views of the same sound; the one in which the two files agree best decides (a synthetic noise floor can hide one, a rumble the other)
        fx, fy = (x["feat_y"][fi], x["feat_x"][fi]) if x and x.get("feat_x") else (_feat(ews[fi]), _feat(ecs[fi]))
        if dec > 1:
            fx, fy = fx[:len(fx) // dec * dec].reshape(-1, dec).mean(axis=1), fy[:len(fy) // dec * dec].reshape(-1, dec).mean(axis=1)
        L, r = _xcorr_masked(fx, fy, max(1, minov // dec))
        if not np.isfinite(r).any():
            continue
        lag_, ncc_, z_, ratio_ = _peak_stats(L, r, int(bps * 0.5) // dec + 1)
        cf, sc = _coarse_conf(ncc_, ratio_)
        if best is None or sc > best[0]:
            best = (sc, cf, lag_, ncc_, z_, ratio_, fx, fy, fname, ecs[fi], L, r)
    if best is None:
        return {"conf": 0.0, "z": 0.0, "too_short": True, "note": "no stretch of the clip overlaps the sound file long enough to compare"}
    score, conf_c, lag, ncc, z, ratio, fx, fy, fname, ec, Lc, rc = best
    off = lag * dec * d                                            # sound-file sample at the clip's first frame (coarse)
    res = {"a_at_v0": int(off), "conf": conf_c, "z": round(z, 1), "ncc": round(ncc, 3), "ratio": round(ratio, 2), "score": score, "feature": fname, "rate": rate, "window_start_s": None,
           "drift_frames": None, "drift_flag": False, "overlap_s": None, "audio_tracks": ("mix of %d mono tracks" % _audio_tracks(v)) if _audio_tracks(v) else None}
    t0, t1 = max(0.0, -off / rate), min(cdur, (info["frames"] - off) / rate)
    res["overlap_s"] = round(max(0.0, t1 - t0), 1)
    regrid = None
    if not x:
        def regrid(offs):
            """Per shift, the stretches inside the overlap of clip and sound file at that shift -> [(spans, wins) or None], all cut from ONE pass over the camera audio."""
            per, flat = [], []
            for o in offs:
                lo_s, hi_s = max(0.0, -o / rate) + WIN_PAD_S, min(cdur, (info["frames"] - o) / rate) - WIN_PAD_S
                sp = _grid_range(lo_s, hi_s) if hi_s - lo_s >= 3.0 * 4.0 else []
                per.append((len(flat), len(sp)))
                flat += sp
            got = _cam_windows(v, vpath, rate, flat) if flat else []
            return [((flat[a:a + n], got[a:a + n]) if n else None) for a, n in per]
    pre_ok = ncc >= (x["pre_ncc"] if x and "pre_ncc" in x else WIN_PRE_NCC)
    if not pre_ok and not x and ncc >= WIN_PRE_NCC_LONG and t1 - t0 >= WIN_PRE_LONG_S:           # a LONG overlap with a weak but real envelope match (a song heard through a noisy room): the stretches decide
        pre_ok = True
    if conf_c < MATCH_MIN and pre_ok and t1 - t0 >= 3.0 and any(w is not None for w in gwins):
        ag = _rescue(res, (v["m"].get("technical") or {}).get("fps") or 25, info, apath, rate, Lc, rc, dec, d, bps, gspans, gwins, conf_c, ratio, (x["floor"] if x and "floor" in x else 0.10), bool(x), regrid, cdur)       # a correlation that is decent but not alone at its height: music, a repeating beat
        if ag:
            return res
    if conf_c <= 0.0 or t1 - t0 < 3.0:
        return res                                                 # nothing to refine or measure: a weak result keeps its coarse offset and its zero
    pad = int(max(FINE_PAD_S, 2.0 * dec * d / rate) * rate)
    guide = ec                                                     # which stretch to refine on: where the two envelopes AGREE most at the coarse shift (not where the camera is loudest: a handling bump is loud and shared by nobody)
    if dec == 1:
        j0, j1 = max(0, -lag), min(len(fy), len(fx) - lag)
        if j1 > j0:
            guide = np.zeros(len(fy))
            guide[j0:j1] = fy[j0:j1] * fx[j0 + lag:j1 + lag]
    two = want_drift and (t1 - t0) >= DRIFT_MIN_OVERLAP_S
    q = (t1 - t0) / 4.0                                            # drift: one window in the first quarter of the overlap, one in the last, so the two are at least half the take apart
    w_a = int(min(WINDOW_S, (q - 0.5) if two else (t1 - t0 - 1.0)) * bps)
    lo_a, hi_a = int((t0 + 0.5) * bps), (int((t0 + q) * bps) if two else int((t1 - 0.5) * bps))
    st_a = _loudest(guide, lo_a, max(lo_a + 1, hi_a), w_a)
    spans = [(st_a / bps, w_a / bps)]
    if two:
        w_b = int(min(10.0, q - 0.5) * bps)
        st_b = _loudest(guide, int((t1 - q) * bps), int((t1 - 0.5) * bps), w_b)
        spans.append((st_b / bps, w_b / bps))
    wins = x["wins"](spans) if x else _cam_windows(v, vpath, rate, spans)
    t_a = st_a / bps
    fa = _fine(wins[0], info, apath, rate, off, t_a, pad)
    fb, t_b, wide = None, (st_b / bps if two else None), int(DRIFT_PAD_S * rate)
    if two:
        fb = _fine(wins[1], info, apath, rate, off, t_b, pad)
        ok = lambda f: f is not None and f[1] >= FINE_OK_Z
        if not ok(fa) and ok(fb):                                  # the coarse shift fits the END of the take (a slip in the middle): look for the head around the end's answer, wider
            fa = _fine(wins[0], info, apath, rate, fb[0], t_a, wide)
        elif not ok(fb) and ok(fa):
            fb = _fine(wins[1], info, apath, rate, fa[0], t_b, wide)
        if not ok(fa) and ok(fb):                                  # only the end is there: that is the placement, and there is no head to measure drift against
            fa, t_a, fb = fb, t_b, None
    if fa is None:
        res["note"] = "the fine stage could not read this stretch; the offset is the coarse one (about 1 ms)"
        return res
    res.update(a_at_v0=int(fa[0]), z_fine=round(fa[1], 1), window_start_s=round(t_a, 3), conf=conf_c if fa[1] >= FINE_OK_Z else min(conf_c, FINE_CAP))   # the coarse search decides; a fine stage that finds no peak at all cannot confirm it, so the pair stays a candidate
    if two and res["conf"] > 0.0:
        if fb is not None and fb[1] >= 8.0 and fa[1] >= 8.0 and t_b - t_a > 10.0:
            fps = (v["m"].get("technical") or {}).get("fps") or 25
            drift = fb[0] - fa[0]
            res.update(drift_samples=int(drift), drift_t_s=round(t_b, 3), drift_frames=round(drift / rate * fps, 3), drift_flag=abs(drift / rate * fps) > DRIFT_FRAMES,
                       drift_ppm=round(drift / ((t_b - t_a) * rate) * 1e6, 1))     # measured between the two windows: the change of the offset per camera second; negative = the camera's clock runs fast against the recorder
            if abs(drift / rate * fps) > 0.2:                          # a drifting take is placed by the MIDDLE of its overlap (placed by its head it is wrong by the whole drift at the far end)
                c_a, c_b = t_a + w_a / bps / 2.0, t_b + w_b / bps / 2.0
                res["a_at_v0"] = int(round(fa[0] + (fb[0] - fa[0]) / (c_b - c_a) * ((t0 + t1) / 2.0 - c_a)))
                res["anchor_s"] = round((t0 + t1) / 2.0, 3)
        else:
            res["drift_note"] = "end of the take could not be matched, drift unknown"
    elif want_drift and res["conf"] > 0.0:
        res["drift_note"] = "overlap under %.0f s: too short to measure drift" % DRIFT_MIN_OVERLAP_S
    return res


def local_align(v, vpath, a, apath, span_s=1.0):
    """Waveform check for a sound file that is expected to line up with the video already (the camera's own WAV, or a file the timecode placed): GCC-PHAT within +-span_s,
    no whole-file search, so it also works when the WAV is no longer than the clip. -> {a_at_v0, conf, z}; None when either side has no audio to compare."""
    if not HAVE_NP or os.path.splitext(v["rel"])[1].lower() in NO_AUDIO_DECODE or not (v["m"].get("technical") or {}).get("audio"):
        return None
    info = bwf.read(apath)
    if not info.get("ok") or not info.get("frames"):
        return None
    rate = info["format"]["rate"]
    head = camera_audio(v, vpath, rate, 0, 8.0)
    if head is None or len(head) < rate or float(np.abs(head).max()) < 1e-4:
        return None
    win = head[:int(min(len(head), 6 * rate))]
    span = int(span_s * rate)
    seg = soundqc.read_block(apath, info, 0, len(win) + span)
    if seg is None or not len(seg):
        return None
    seg = seg.mean(axis=1) if seg.shape[1] > 1 else seg[:, 0]
    seg = np.concatenate([np.zeros(span, np.float32), seg, np.zeros(span, np.float32)])
    lag, z = _gcc(seg, win, rate)
    if lag is None:
        return None
    return {"a_at_v0": int(lag - span), "conf": _conf(z), "z": round(z, 1), "rate": rate}


def clap_align(v, vpath, a, apath):
    """Method (c): the clap transient. WAV: the sharpest onset in its first 20 s. Camera: the same onset in its scratch audio, or the slate reader's clap frame. -> {a_at_v0, conf}."""
    if not HAVE_NP:
        return None
    info = bwf.read(apath)
    if not info.get("ok"):
        return None
    rate = info["format"]["rate"]
    b = soundqc.read_block(apath, info, 0, int(20 * rate))
    if b is None or not len(b):
        return None
    tw = _onset(np.abs(b).max(axis=1), rate)
    if tw is None:
        return None
    sl = video_slate(v["m"])
    fps = (v["m"].get("technical") or {}).get("fps") or 25
    tcam = None
    if sl.get("clap_frame") is not None:
        tcam = float(sl["clap_frame"]) / float(fps)
    elif vpath and os.path.splitext(v["rel"])[1].lower() not in NO_AUDIO_DECODE:
        x = soundqc.decode_ffmpeg(vpath, rate, True, start=0, dur=20.0)
        tcam = _onset(np.abs(x), rate) if x is not None and len(x) else None
    if tcam is None:
        return None
    return {"a_at_v0": int(round(tw * rate - tcam * rate)), "conf": 0.45, "rate": rate}


def _onset(env, rate):
    """Time (s) of the sharpest onset: rise of the 2 ms envelope over the mean of the previous 100 ms, accepted when it is 8x the typical rise."""
    d = max(1, int(rate * 0.002))
    n = len(env) // d * d
    e = env[:n].reshape(-1, d).max(axis=1)
    h = 50
    if len(e) < h * 2:
        return None
    cs = np.concatenate([[0.0], np.cumsum(e)])
    prev = (cs[h:-1] - cs[:-h - 1]) / h
    rise = e[h:] - prev[:len(e) - h]
    i = int(np.argmax(rise))
    med = float(np.median(np.abs(rise))) or 1e-9
    if rise[i] < 8 * med or rise[i] < 0.05:
        return None
    return (i + h) * d / rate


# ---------------------------------------------------------------------------------------------------------------- matching
def pair_id(vkey, akey):
    return "p" + hashlib.sha1(("%s|%s|%s|%s" % (vkey[0], vkey[1], akey[0], akey[1])).encode()).hexdigest()[:8]


def group_id(akey):
    return "g" + hashlib.sha1(("%s|%s" % akey).encode()).hexdigest()[:8]


def recorder_key(a):
    lane = user_val(a["m"], "lane")
    if lane and not user_val(a["m"], "soft"):         # a soft lane (a folder add or drop put the file there) is not a hand placement: the unit still names the recorder
        return "user:%s" % lane                   # a hand-placed sound file: the person's lane, never a known unit (see _unit_known)
    r = (a["m"].get("sound") or {}).get("recorder") or {}
    # Identity is make + model + SERIAL. The BWF originator_reference (`unit_id`) is a unique id of each FILE (EBU R99), not of the device, so it never names a recorder.
    return "|".join(str(x) for x in (r.get("make"), r.get("model"), r.get("serial"))) if (r.get("serial") or r.get("model")) else "job%s" % a["job_id"]


def _unit_known(key):
    """True when the recorder key carries a serial, so two files with the same key really came from one unit."""
    return not (key.endswith("|None") or key.startswith("job") or key.startswith("user:"))


def _fps_of(v):
    return float((v["m"].get("technical") or {}).get("fps") or config.DEFAULTS["fps_standard"])


def _seg(v, a, a_at_v0):
    vd = float((v["m"].get("technical") or {}).get("duration") or 0)
    s = a["m"]["sound"]
    rate, ad = s["rate"], float(s.get("duration") or 0)
    lo = max(0.0, -a_at_v0 / rate)
    hi = min(vd, (ad * rate - a_at_v0) / rate) if vd else (ad * rate - a_at_v0) / rate
    return [round(lo, 3), round(hi, 3)]


def _mklink(v, a, a_at_v0, method, conf, ev, extra=None):
    s = a["m"]["sound"]
    fps = _fps_of(v)
    seg = _seg(v, a, a_at_v0)
    lk = {"ajob": a["job_id"], "arel": a["rel"], "aname": a["name"], "method": method, "confidence": round(conf, 3), "a_at_v0": int(a_at_v0), "rate": s["rate"],
          "offset_frames": round(a_at_v0 / s["rate"] * fps, 3), "fps": fps, "seg": seg, "recorder": recorder_key(a), "evidence": {k: ev.get(k) for k in ("tc", "slate", "time")},
          "notes": list(ev.get("notes") or [])}
    lk.update(extra or {})
    return lk


def _stem_key(c):
    """(job, folder, NAME) a picture and its camera's own WAV share. A GoPro name (GH018953, GOPR1234 ...) is read by dit/gopro.py, the ONE GoPro parser; any other name keeps its plain stem."""
    from . import gopro
    p = gopro.parse(c["rel"])
    stem = p["stem"] if p and p["kind"] in ("video", "audio") else os.path.splitext(os.path.basename(c["rel"]))[0].upper()
    return (c["job_id"], os.path.dirname(c["rel"]), stem)


def _snd(a):
    return a["m"].get("sound") or {}


def backup_copies(pool):
    """{backup key: kept key}: exact duplicates of a recorder file (same checksum, or same iXML FILE_UID at the same start and length). One copy is linked; the others are listed
    as 'backup copy of <name>' with no track and no extra lane (a sound team's second card is not a second recorder). Only within one SESSION (project): the same footage added to a
    second session is not a backup copy of the first session's file, it is that session's own sound (it used to be hidden from every session but the first)."""
    groups = {}
    for a in pool:
        s, ck = _snd(a), (a["m"].get("checksum") or {}).get("value")
        uid = (s.get("ixml") or {}).get("file_uid")
        pj = a.get("project_id")
        if ck:
            groups.setdefault(("ck", pj, ck, s.get("channels"), s.get("frames")), []).append(a)
        if uid:
            groups.setdefault(("uid", pj, uid, s.get("tc_samples"), s.get("frames"), s.get("channels")), []).append(a)
    out = {}
    for lst in groups.values():
        if len(lst) > 1:
            lst = sorted(lst, key=lambda a: (a["job_id"], a["rel"]))
            for a in lst[1:]:
                out.setdefault(a["key"], lst[0]["key"])
    return out


def families(pool, dups=None):
    """{leader key: [sibling sound clips]}: MONO files of one recorder take (a recorder that writes one file per mic). A family is named by the iXML FILE_SET family id when the recorder
    writes one, else it is the same recorder, the same start sample, the same length and the same slate. The leader is matched; the siblings follow it at the same offset, each on
    its own track. Exact duplicates (backup copies) are never siblings."""
    dups = backup_copies(pool) if dups is None else dups
    fam = {}
    for a in pool:
        s = _snd(a)
        if a["key"] in dups or int(s.get("channels") or 0) != 1:
            continue
        fs = (s.get("ixml") or {}).get("file_set") or {}
        rk = recorder_key(a)
        if fs.get("family_uid") or fs.get("family_name"):
            k = ("uid", a.get("project_id"), rk, fs.get("family_uid") or fs.get("family_name"), s.get("tc_samples"), s.get("frames"))
        elif s.get("tc_samples") is not None and s.get("frames") and _unit_known(rk):
            # no FILE_SET: only a recorder we can tell apart (a serial), the same start and length, the SAME scene and take written in iXML, and a track name of its own in each
            # file. Two overlapping files of one unit with no such marks stay what they were: one is the stronger match, the other a candidate (UNVERIFIED against a real mono
            # recorder: the family rule is conservative until a sample file shows what that recorder writes).
            sl = sound_slate(a["m"])
            tn = [t.get("name") for t in ((s.get("ixml") or {}).get("tracks") or []) if t.get("name")]
            if not (sl["scene"] and sl["take"] and tn):
                continue
            k = ("tc", a.get("project_id"), rk, s["tc_samples"], s["frames"], sl["scene"], sl["take"])
        else:
            continue
        fam.setdefault(k, []).append(a)
    out = {}
    for lst in fam.values():
        if len(lst) > 1:
            names_ = [((_snd(a).get("ixml") or {}).get("tracks") or [{}])[0].get("name") for a in lst]
            if len({n for n in names_ if n}) < len(lst) and not any(((_snd(a).get("ixml") or {}).get("file_set") or {}).get("family_uid") for a in lst):
                continue                                          # two files with the same track name are not two mics
            lst = sorted(lst, key=lambda a: (a["job_id"], a["rel"]))
            out[lst[0]["key"]] = lst[1:]
    return out


def camera_wavs(clips):
    """{(job, folder, stem): [sound clip]} of the sound files that sit next to a video of the same name (the camera's own WAV). They belong to that video only."""
    vs = {_stem_key(c) for c in clips if c["kind"] == "video"}
    out = {}
    for c in clips:
        if c["kind"] == "sound" and _stem_key(c) in vs:
            out.setdefault(_stem_key(c), []).append(c)                       # a GoPro RAW-audio WAV (gopro.is_camera_audio) is always this case; a same-name WAV of another camera is the same rule
    return out


def evaluate(v, pool, audio_ok=True, camwav=None, fam=None):
    """Match one video clip against the sound pool -> (state, links, cands, pending). Pure given the files; `audio_ok` False defers the waveform work (a copy is running).
    `pending` is False, "deferred" (a copy is running, the waveform waits) or "skipped(why)" (the waveform could not run HERE because a file is not on this Mac: the result
    rests on timecode / slate alone and must never replace a result the other Mac made with the media)."""
    cands, pending, skipped = [], False, None
    own = _stem_key(v)
    pool = [a for a in pool if _stem_key(a) not in (camwav or {})]            # a camera WAV (same name, same folder as a video) belongs to that video only: it never competes in the general pool
    dups, fams = fam if fam is not None else (None, None)
    if dups is None:
        dups = backup_copies(pool)
        fams = families(pool, dups)
    sib = {s["key"]: s for lst in fams.values() for s in lst}
    pool = [a for a in pool if a["key"] not in dups and a["key"] not in sib]  # backup copies are never matched; mono siblings follow their leader (below)
    vpath = media_path(*v["key"]) if audio_ok else None
    scored = []
    same_day = {}
    for a in pool:
        if _barred(v, a):
            continue
        if _eligible(v, a):
            same_day[a["key"]] = True
            ev = evidence(v, a)
        else:
            ev = {"tc": None, "slate": None, "time": None, "tc_offset": None, "notes": []}       # another day (or a wrong camera clock): no time-of-day, slate or date evidence is trusted, the waveform alone may still place it
        scored.append((combined(ev), a, ev))
    scored.sort(key=lambda t: (-t[0], 0 if same_day.get(t[1]["key"]) else 1, t[1]["job_id"], t[1]["rel"]))      # the day only ORDERS the sound files, it never removes one: a wrong camera clock is exactly when the waveform is needed
    has_cam_audio = bool((v["m"].get("technical") or {}).get("audio")) and os.path.splitext(v["rel"])[1].lower() not in NO_AUDIO_DECODE
    wave_targets = scored[:WAVE_MAX]                        # the waveform search runs over the whole pool (best evidence and same day first, at most WAVE_MAX files)
    results = []
    for sc, a, ev in scored:
        apath = media_path(*a["key"]) if audio_ok else None
        wv = None
        if (sc, a, ev) in wave_targets and has_cam_audio:
            if not audio_ok:
                pending = "deferred"
            elif vpath and apath:
                try:
                    wv = wave_align(v, vpath, a, apath)
                except Exception:
                    log.exception("waveform alignment")
            else:
                skipped = skipped or ("the %s is not on this Mac" % ("picture file" if not vpath else "sound file"))
        results.append((sc, a, ev, wv, apath))
    pcm_drop()                                              # this clip's audio is not needed again: free the memory
    links = []
    for sc, a, ev, wv, apath in results:
        method, conf, off, extra = None, 0.0, None, {}
        tco = ev.get("tc_offset")
        s = a["m"]["sound"]
        if wv and wv.get("conf", 0) >= MATCH_MIN and "a_at_v0" in wv:
            off = wv["a_at_v0"]; extra = {k: wv.get(k) for k in ("z", "z_fine", "ncc", "ratio", "drift_frames", "drift_flag", "drift_note", "drift_samples", "drift_t_s", "drift_ppm", "anchor_s", "window_start_s", "overlap_s", "audio_tracks")}
            if tco is not None:
                extra["tc_error_s"] = round((tco - off) / s["rate"], 4)          # how far the camera / recorder timecodes were from the truth the waveform found (health model, D1)
            if tco is not None and abs(off - tco) <= max(1, s["rate"] / _fps_of(v)):
                method, conf = "timecode+waveform", max(wv["conf"], 0.97)
            else:
                method, conf = "waveform", wv["conf"]
                if tco is not None:
                    extra["notes"] = ["timecode was off by %.2f s; the waveform won" % ((tco - off) / s["rate"])]
                if ev.get("slate"):
                    method, conf = "slate+waveform", min(1.0, conf + 0.05)
        elif tco is not None and ev.get("tc"):
            off, conf = tco, combined(ev)                   # timecode and a matching slate support each other; a slate that contradicts it costs a little
            if ev.get("slate") == 0.0:
                conf = ev["tc"] * 0.85
            method = "timecode"
            if wv is not None and wv.get("conf", 0) < MATCH_MIN:
                extra["notes"] = ["timecode not confirmed by the waveform (weak peak)"]
                conf = min(conf, 0.7)
        elif ev.get("slate") and ev["slate"] >= 0.5 or sc >= CAND_MIN and audio_ok and apath and v["m"]:
            cl = clap_align(v, media_path(*v["key"]), a, apath) if (audio_ok and apath) else None
            if cl and (ev.get("slate") or ev.get("time")):
                off, conf, method = cl["a_at_v0"], cl["conf"] + (0.1 if ev.get("slate") else 0), "clap"
        cd = {"ajob": a["job_id"], "arel": a["rel"], "aname": a["name"], "score": round(max(sc, conf), 3), "method": method, "offset": off, "evidence": {k: ev.get(k) for k in ("tc", "slate", "time")}}
        if wv and wv.get("ambiguous"):                              # the sound fits at two shifts that repeat in the music: listed as a candidate with its reason, never placed
            cd["ambiguous"] = wv["ambiguous"]
            cd["score"] = max(cd["score"], round(float(wv.get("conf") or 0), 3), CAND_MIN)
        cands.append(cd)
        if method and conf >= MATCH_MIN and off is not None:
            lk = _mklink(v, a, off, method, conf, ev, extra)
            if lk["seg"][1] - lk["seg"][0] >= 0.5:
                links.append(lk)
    # a WAV the camera itself recorded next to the video (GoPro RAW Audio: same name, same folder). It is the camera's own audio, recorded with the picture and sample-aligned
    # with it by definition: paired by NAME, offset 0, locked, with NO analysis (no waveform search, no cross-correlation, nothing to wait for). Chapters pair one by one (GH01xxxx.MP4 with GH01xxxx.WAV ...).
    for a in (camwav or {}).get(_stem_key(v), []):
        s = a["m"].get("sound") or {}
        if not s.get("rate"):
            continue
        lk = _mklink(v, a, 0, "camera-wav", 1.0, {}, {"notes": ["camera RAW audio, same file name: recorded with the picture, aligned at offset 0 (not analysed)"], "locked": True})
        links.append(lk)
        cands.append({"ajob": a["job_id"], "arel": a["rel"], "aname": a["name"], "score": 1.0, "method": "camera-wav", "offset": 0, "evidence": {}})
    # choose: per recorder lane keep the non-overlapping best; a second recorder always gets its own lane
    links.sort(key=lambda l: -l["confidence"])
    chosen = []
    for lk in links:
        def _clash(key):
            return [c for c in chosen if c["recorder"] == key and min(c["seg"][1], lk["seg"][1]) - max(c["seg"][0], lk["seg"][0]) > 0.5]
        if _clash(lk["recorder"]):
            if _unit_known(lk["recorder"]):
                continue                                     # one serial cannot record two overlapping files: keep the stronger one
            # no serial: two files of one model that overlap in time are two units (A/B sound, a backup recorder), not one unit overlapping itself
            base, n = lk["recorder"], 2
            while _clash("%s#%d" % (base, n)):
                n += 1
            lk["recorder"] = "%s#%d" % (base, n)
        chosen.append(lk)
    lanes = {}
    for lk in sorted(chosen, key=lambda l: (l["seg"][0], l["recorder"])):
        lk["lane"] = lanes.setdefault(lk["recorder"], len(lanes) + 1)
    for lane in range(1, len(lanes) + 1):
        seq = sorted([l for l in chosen if l["lane"] == lane], key=lambda l: l["seg"][0])
        for i, lk in enumerate(seq):
            lk["seq"] = i + 1
            lk["gap_before_s"] = round(lk["seg"][0] - seq[i - 1]["seg"][1], 3) if i else None
    for lk in list(chosen):                                              # the mono siblings of a matched file: same offset, same lane and place, one track each
        sibs = fams.get((lk["ajob"], lk["arel"]))
        if not sibs:
            continue
        lk["fam"] = "f%s_%s" % (lk["ajob"], hashlib.sha1(lk["arel"].encode()).hexdigest()[:6])
        lk["fam_idx"] = 0
        for i, sa in enumerate(sibs, 1):
            sl = _mklink(v, sa, lk["a_at_v0"], lk["method"], lk["confidence"], {}, {"notes": ["mono file of the same take as %s" % lk["aname"]], "fam": lk["fam"], "fam_idx": i, "family_of": lk["aname"]})
            sl.update(recorder=lk["recorder"], lane=lk["lane"], seq=lk["seq"], gap_before_s=lk.get("gap_before_s"), evidence=lk.get("evidence"), wave=lk.get("wave"))
            chosen.append(sl)
    chosen.sort(key=lambda l: (l["lane"], l["seq"], l.get("fam_idx", 0)))
    used = {(l["ajob"], l["arel"]) for l in chosen}
    rest = sorted([c for c in cands if (c["ajob"], c["arel"]) not in used and c["score"] >= CAND_MIN], key=lambda c: -c["score"])[:3]
    state = "matched" if chosen else ("candidates" if rest else "unmatched")
    if skipped and not pending:
        pending = "skipped(%s)" % skipped
    for lk in chosen:
        lk["wave"] = "skipped" if pending and str(pending).startswith("skipped") else ("deferred" if pending else ("ran" if str(lk.get("method", "")).find("waveform") >= 0 or lk.get("z") is not None else "not needed"))
    return state, chosen, rest, pending


# ---------------------------------------------------------------------------------------------------------------- store
def _now():
    return dual.now_utc()


def wave_note(pending):
    """The text stored in `note` for an auto row: what the waveform did. deferred = a copy is running (retried when it ends); skipped(why) = a file is not on this Mac."""
    return "wave: %s" % pending if pending else "wave: ran"


def put(kind, vkey, state, links, cands, sig="", note="", pending=0):
    """Append a result row. An identical result is not written again: same state, links, candidates and pending flag, and either the same fingerprint or a pending (waiting) row,
    so a clip whose sound card sits on the other Mac does not grow the table (and the other Mac's copy of it) on every sweep."""
    lj, cj = json.dumps(links), json.dumps(cands)
    if kind in ("auto", "mc"):
        last = db.one("SELECT state,links_json,cand_json,sig,pending,note FROM av_sync WHERE vjob=? AND vrel=? AND kind=? ORDER BY created DESC, id DESC LIMIT 1", (vkey[0], vkey[1], kind))
        if last and (last["state"], last["links_json"], last["cand_json"], bool(last["pending"])) == (state, lj, cj, bool(pending)) and (last["sig"] == sig or pending) and (last["note"] or "") == (note or ""):
            return None
    return db.run("INSERT INTO av_sync(kind,vjob,vrel,state,links_json,cand_json,sig,created,pending,note) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (kind, vkey[0], vkey[1], state, lj, cj, sig, _now(), 1 if pending else 0, note))


def latest(vkey):
    """-> (auto row, manual row) newest of each; a `release` row after a manual row makes the manual row void."""
    rows = db.q("SELECT * FROM av_sync WHERE vjob=? AND vrel=? ORDER BY created DESC, id DESC", vkey)
    auto = next((r for r in rows if r["kind"] == "auto"), None)
    man = next((r for r in rows if r["kind"] in ("manual", "release")), None)
    if man and man["kind"] == "release":
        man = None
    return auto, man


def effective_all():
    """{vkey: {state, locked, links, cands, pending, created}} for every video clip that has a result. One query; the library payload uses it."""
    out, seen_man = {}, set()
    rows = db.q("SELECT * FROM av_sync WHERE kind IN ('auto','manual','release') ORDER BY created DESC, id DESC")
    newest_ctl, newest_auto, good = {}, {}, {}
    for r in rows:
        k = (r["vjob"], r["vrel"])
        if r["kind"] in ("manual", "release") and k not in newest_ctl:
            newest_ctl[k] = r
        elif r["kind"] == "auto":
            newest_auto.setdefault(k, r)
            if not r["pending"]:
                good.setdefault(k, r)                    # a row made WITHOUT the media (pending) never replaces one made with it, whichever Mac wrote it
    for k in set(newest_ctl) | set(newest_auto):
        ctl = newest_ctl.get(k)
        if ctl is not None and ctl["kind"] == "manual":
            out[k] = {"state": ctl["state"], "locked": True, "links": json.loads(ctl["links_json"]), "cands": json.loads(ctl["cand_json"] or "[]"), "pending": False, "created": ctl["created"], "by": "manual"}
            continue
        r = good.get(k) or newest_auto.get(k)
        if r is None:
            continue
        n = newest_auto[k]
        out[k] = {"state": r["state"], "locked": False, "links": json.loads(r["links_json"]), "cands": json.loads(r["cand_json"] or "[]"), "pending": bool(r["pending"]), "created": r["created"],
                  "by": "auto", "sig": r["sig"], "note": r["note"], "newest": {"sig": n["sig"], "pending": bool(n["pending"]), "note": n["note"]}}
    return out


_eff_cache: dict = {"token": None, "eff": None, "wavs": None}


def _eff_token():
    r = db.one("SELECT COUNT(*) n, COALESCE(MAX(id),0) m FROM av_sync")
    try:
        ino = os.stat(config.db_path()).st_ino
    except OSError:
        ino = 0
    return (config.db_path(), ino, r["n"], r["m"])


def effective_cached():
    """effective_all() for READ-ONLY callers (state, library, camera profile line, link index). av_sync only ever grows, so (row count, newest id) says whether anything changed;
    while it has not, the whole-table read and JSON parse is skipped (it cost 0.26 s at 3,000 rows and 1.7 s at 23,000, once per recent job per /api/state call).
    Callers must not modify what they get back; anything that edits links uses effective_all()."""
    tok = _eff_token()
    with _lock:
        if _eff_cache["token"] == tok and _eff_cache["eff"] is not None:
            return _eff_cache["eff"]
    eff = effective_all()
    wavs: dict = {}
    for k, e in eff.items():
        n = sum(1 for l in e["links"] if str(l.get("method", "")).startswith("camera-wav"))
        if n:
            wavs[k[0]] = wavs.get(k[0], 0) + n
    with _lock:
        _eff_cache.update(token=tok, eff=eff, wavs=wavs)
    return eff


def camera_wav_count(job_id):
    """How many camera WAVs are linked in this job (from the cached result, no table scan)."""
    effective_cached()
    return (_eff_cache["wavs"] or {}).get(job_id, 0)


def waiting_text(e):
    """A plain sentence for a result that is still waiting, else None."""
    n = (e or {}).get("note") or ""
    if not (e or {}).get("pending"):
        return None
    if n.startswith("wave: skipped"):
        return "waiting for the %s on the other Mac" % ("sound card" if "sound file" in n else "picture card") if "not on this Mac" in n else "waiting for a file that is not on this Mac"
    return "sync still running"


def link_index(eff=None):
    """Both directions of the live links for the library payload: {'video': {vkey: info}, 'sound': {akey: info}}. info = {state, locked, links: [...], cands: [...]}."""
    eff = eff if eff is not None else effective_cached()
    sound, video = {}, {}
    names = {}
    for k, e in eff.items():
        vname = os.path.basename(k[1])
        vl = []
        for lk in e["links"]:
            ak = (lk["ajob"], lk["arel"])
            base = {"pair": pair_id(k, ak), "group": group_id(ak), "method": lk.get("method"), "confidence": lk.get("confidence"), "offset_frames": lk.get("offset_frames"),
                    "offset_samples": lk.get("a_at_v0"), "lane": lk.get("lane", 1), "seq": lk.get("seq", 1), "gap_s": lk.get("gap_before_s"), "seg": lk.get("seg"),
                    "drift_frames": lk.get("drift_frames"), "drift_ppm": lk.get("drift_ppm"), "drift_flag": bool(lk.get("drift_flag")), "locked": e["locked"],
                    "drift_over": (round(float(lk["drift_ppm"]) * 1e-6 * (lk["seg"][1] - lk["seg"][0]) * float(lk.get("fps") or 25), 2) if (lk.get("drift_ppm") is not None and lk.get("seg")) else None), "notes": lk.get("notes") or [], "rate": lk.get("rate"), "fps": lk.get("fps"), "no_evidence": bool(lk.get("no_evidence")),
                    "fam": lk.get("fam"), "fam_idx": lk.get("fam_idx", 0), "recorder": lk.get("recorder")}
            vl.append({**base, "other": {"job_id": ak[0], "rel": ak[1], "name": lk.get("aname") or os.path.basename(ak[1]), "kind": "sound"}})
            sound.setdefault(ak, {"state": "matched", "locked": False, "links": [], "cands": []})
            sound[ak]["links"].append({**base, "other": {"job_id": k[0], "rel": k[1], "name": vname, "kind": "video"}})
            sound[ak]["locked"] = sound[ak]["locked"] or e["locked"]
        video[k] = {"state": e["state"], "locked": e["locked"], "links": vl, "pending": e.get("pending", False), "waiting": waiting_text(e),
                    "cands": [{**c, "pair": pair_id(k, (c["ajob"], c["arel"])), "other": {"job_id": c["ajob"], "rel": c["arel"], "name": c.get("aname"), "kind": "sound"}} for c in e["cands"]]}
        for c in e["cands"]:
            ak = (c["ajob"], c["arel"])
            sound.setdefault(ak, {"state": "candidates", "locked": False, "links": [], "cands": []})
            sound[ak]["cands"].append({"score": c["score"], "method": c.get("method"), "pair": pair_id(k, ak), "other": {"job_id": k[0], "rel": k[1], "name": vname, "kind": "video"},
                                       **({"ambiguous": c["ambiguous"]} if c.get("ambiguous") else {})})
    for ak, i in sound.items():
        i["state"] = "matched" if i["links"] else ("candidates" if i["cands"] else "unmatched")
    return {"video": video, "sound": sound}


# ---------------------------------------------------------------------------------------------------------------- live sweep
def _have(key, cache):
    """Is this clip's media on THIS Mac (a connected verified copy)? Cached for one sweep."""
    if cache is None:
        return None
    if key not in cache:
        cache[key] = bool(media_path(*key))
    return cache[key]


def _sig(v, pool, have=None):
    """Fingerprint of everything a result depends on, including which of the files are present on this Mac: a result made without a file is re-made when the file appears,
    and not before (so a skipped result is not re-evaluated on every wake)."""
    t = v["m"].get("technical") or {}
    vs = video_slate(v["m"])
    base = [v["job_id"], v["rel"], t.get("timecode"), user_val(v["m"], "tc"), t.get("fps"), t.get("duration"), t.get("date"), vs, bool(t.get("audio")), (v["m"].get("checksum") or {}).get("value")]
    # extras are added only when they differ from the ordinary case, so a fingerprint stored before this version stays valid for an ordinary clip (no mass re-evaluation after an upgrade)
    if t.get("audio") and _have(v["key"], have) is False:
        base.append("picture file absent")
    if user_val(v["m"], "mos"):
        base.append("mos")
    for pf in slatem.PLACEMENT_FIELDS:                   # a hand placement re-matches the clip at the next sweep (added only when set: an ordinary clip keeps its stored fingerprint)
        if user_val(v["m"], pf):
            base.append([pf, user_val(v["m"], pf)])
    ps = []
    for a in pool:
        if _barred(v, a):
            continue
        s = a["m"].get("sound") or {}
        row = [a["job_id"], a["rel"], s.get("start_seconds"), s.get("duration"), sound_slate(a["m"]), user_val(a["m"], "tc"), (a["m"].get("checksum") or {}).get("value"),
               ((a["m"].get("sound") or {}).get("recorder") or {}).get("serial")]
        for pf in slatem.PLACEMENT_FIELDS:
            if user_val(a["m"], pf):
                row.append([pf, user_val(a["m"], pf)])
        if t.get("audio") and _have(a["key"], have) is False:
            row.append("sound file absent")
        ps.append(row)
    return hashlib.sha1(json.dumps([base, sorted(ps, key=str)], default=str, sort_keys=True).encode()).hexdigest()[:16]


def sweep(project_id=None, audio_ok=True, limit=50, clips=None):
    """Re-evaluate every video clip whose evidence changed (or whose last result was deferred). Returns the number of clips evaluated. Safe to call at any time, from any thread.
    `clips` is a load_clips() result the caller already holds (the worker shares one parse of the clip table between this sweep and the multicam sweep)."""
    if not db.get_setting("sync_sound", True):
        return 0
    clips = load_clips(project_id) if clips is None else clips
    vids = [c for c in clips if c["kind"] == "video"]
    pool = [c for c in clips if c["kind"] == "sound" and (c["m"].get("sound") or {}).get("rate")]
    eff = effective_all()
    done = 0
    cw = camera_wavs(clips)
    _dups = backup_copies(pool)
    fam = (_dups, families(pool, _dups))
    have: dict = {}
    for v in vids:
        e = eff.get(v["key"])
        if e and e["locked"]:
            continue
        sg = _sig(v, pool, have)
        nw = (e or {}).get("newest") or {}
        # re-evaluate when the evidence moved, or when the last result was only DEFERRED (a copy was running) and the waveform may run now. A result that was SKIPPED
        # (a file is not on this Mac) waits for the fingerprint to change, which includes the file turning up.
        if e and nw.get("sig") == sg and not (nw.get("pending") and audio_ok and str(nw.get("note") or "").startswith("wave: deferred")):
            continue
        if not pool and not e:
            put("auto", v["key"], "unmatched", [], [], sg)
            done += 1
            continue
        try:
            state, links, cands, pending = evaluate(v, pool, audio_ok, cw, fam)
        except Exception as ex:
            # ONE clip that raises must not stop the sweep for every clip after it (the worker retried the same clip every 15 s and the ones behind it never got a result row at all)
            log.exception("sync of %s", v["rel"])
            put("auto", v["key"], "unmatched", [], [], sg, note="wave: error (%s)" % type(ex).__name__)
            done += 1
            continue
        if e and not pending and (e["state"], [(l["ajob"], l["arel"], l["a_at_v0"], l["method"]) for l in e["links"]]) == (state, [(l["ajob"], l["arel"], l["a_at_v0"], l["method"]) for l in links]):
            put("auto", v["key"], state, links, cands, sg, note="unchanged")
        else:
            put("auto", v["key"], state, links, cands, sg, note=wave_note(pending), pending=pending)
        done += 1
        if done >= limit:
            break
    if done:
        try:
            from . import syncstatus
            syncstatus.run_alerts(project_id)
        except Exception:
            log.exception("sync alerts")
    return done


class Worker(threading.Thread):
    """Background thread of the Hub: sweeps when woken or every 15 s. The waveform work waits while a copy is running (it would compete for the drives)."""
    def __init__(self, hub):
        super().__init__(daemon=True, name="dit-avsync")
        self.hub = hub
        self.stop_ev = threading.Event()

    def run(self):
        last = None                                          # (database token after the last pass, the two audio gates, when)
        while not self.stop_ev.is_set():
            woken = _wake.wait(15)
            _wake.clear()
            if self.stop_ev.is_set():
                return
            try:
                if not getattr(self.hub, "live", True):
                    continue
                busy = bool(getattr(self.hub, "running", None))
                # Power saver: below the light floor on battery the waveform work waits (timecode / slate matching still runs, it costs almost nothing); the clips are marked
                # pending and are finished when the battery is back above the floor or the Mac is plugged in.
                from . import power, changetoken
                light_ok, _why = power.gate(light=True)
                heavy_ok = power.gate(light=False)[0]
                gate = (not busy and light_ok, not busy and heavy_ok, bool(db.get_setting("sync_sound", True)), bool(db.get_setting("sync_multicam", True)))
                tok = changetoken.db_epoch()
                # perf-07: nothing was committed since the last pass, the audio gates are the same, nobody woke us and the safety interval is not up: the pass would find nothing, and it
                # costs a full parse of the clip table twice (0.2 s per 2000 clips, every 15 s for good). A wake-up (new clip, edit) always runs.
                if not woken and last and tok is not None and last[0] == tok and last[1] == gate and time.time() - last[2] < changetoken.FORCE_S:
                    SKIPPED["n"] += 1
                    continue
                clips = load_clips()                        # ONE parse of the clip table for both sweeps
                sweep(audio_ok=gate[0], clips=clips)
                from . import multicam                      # camera to camera work is optional heavy work: it never runs at the light floor (paused below 30 % in Power saver)
                multicam.sweep(audio_ok=gate[1], clips=clips)
                last = (tok, gate, time.time())                      # the token read BEFORE the pass: a batch committed during it makes the next pass run
            except Exception:
                log.exception("sound sync sweep")

    def stop(self):
        self.stop_ev.set()
        _wake.set()


# ---------------------------------------------------------------------------------------------------------------- manual
def _clip(job_id, rel):
    r = db.one("SELECT c.job_id, c.rel, c.meta_json, j.project_id, j.day_id, j.card_label, j.source_name, j.source_path FROM clip c JOIN job j ON j.id=c.job_id WHERE c.job_id=? AND c.rel=?", (int(job_id), rel))
    if not r:
        raise KeyError("no such clip: %s" % rel)
    m = json.loads(r["meta_json"] or "{}")
    return {"job_id": r["job_id"], "rel": r["rel"], "name": os.path.basename(r["rel"]), "kind": kind_of(m), "m": m, "project_id": r["project_id"], "day_id": r["day_id"], "key": (r["job_id"], r["rel"]),
            "card": r["card_label"] or r["source_name"], "root": r["source_path"]}


def _current_links(vkey):
    e = effective_all().get(vkey)
    return (e["links"] if e else []), e


def _relane(v_links):
    lanes = {}
    for lk in sorted(v_links, key=lambda l: (l["seg"][0], l["recorder"])):
        lk["lane"] = lanes.setdefault(lk["recorder"], len(lanes) + 1)
    for lane in range(1, len(lanes) + 1):
        seq = sorted([l for l in v_links if l["lane"] == lane], key=lambda l: l["seg"][0])
        for i, lk in enumerate(seq):
            lk["seq"] = i + 1
            lk["gap_before_s"] = round(lk["seg"][0] - seq[i - 1]["seg"][1], 3) if i else None
    return sorted(v_links, key=lambda l: (l["lane"], l["seq"]))


MAX_SHIFT_S = 24 * 3600          # a hand-set offset or nudge beyond a day is a typo, not a sync


def _rel_ok(rel):
    if not isinstance(rel, str) or not rel or len(rel) > 1024 or os.path.isabs(rel) or "\0" in rel or ".." in rel.replace("\\", "/").split("/"):
        raise ValueError("That is not a clip path inside a card")
    return rel


def _int(x, what):
    if isinstance(x, bool) or x is None:
        raise ValueError("%s must be a whole number" % what)
    try:
        if isinstance(x, float) and x != int(x):
            raise ValueError
        return int(x)
    except (TypeError, ValueError):
        raise ValueError("%s must be a whole number" % what)


def _bound_samples(n, rate, what="the offset"):
    if abs(n) > MAX_SHIFT_S * rate:
        raise ValueError("%s is more than 24 hours: check the number" % what)
    return n


def audit_write(action, who, via, **kw):
    """Every write that changes what goes into a deliverable is on the audit chain, with who and through what. The audit file being unwritable never loses the row (the row is the record)."""
    try:
        audit.log(action, who=who, via=via, **kw)
    except Exception:
        log.warning("audit line for %s could not be written", action)


def pair(vjob, vrel, ajob, arel, offset_samples=None, offset_frames=None, replace=False, who="owner", via="page"):
    """A person pairs a video clip with a sound file. The offset is worked out (timecode, waveform, clap) unless given. Locks the clip against auto runs."""
    _rel_ok(vrel); _rel_ok(arel)
    if offset_samples is not None:
        _bound_samples(_int(offset_samples, "The offset"), 48000 * 2)
    if offset_frames is not None and abs(float(offset_frames)) > MAX_SHIFT_S * 120:
        raise ValueError("The offset is more than 24 hours: check the number")
    v, a = _clip(vjob, vrel), _clip(ajob, arel)
    if v["kind"] != "video" or a["kind"] != "sound" or not (a["m"].get("sound") or {}).get("rate"):
        raise ValueError("pair a video clip with a sound file")
    ev = evidence(v, a)
    off, method, conf, extra = None, "manual", 1.0, {}
    if offset_samples is not None:
        off = int(offset_samples)
    elif offset_frames is not None:
        off = int(round(float(offset_frames) / _fps_of(v) * a["m"]["sound"]["rate"]))
    else:
        vp, ap = media_path(v["job_id"], v["rel"]), media_path(a["job_id"], a["rel"])
        wv = wave_align(v, vp, a, ap) if (vp and ap) else None
        pcm_drop()
        if wv and wv.get("conf", 0) >= MATCH_MIN and "a_at_v0" in wv:
            off, extra = wv["a_at_v0"], {k: wv.get(k) for k in ("drift_frames", "drift_flag")}
            method = "manual (waveform)"
        elif ev.get("tc_offset") is not None:
            off, method = ev["tc_offset"], "manual (timecode)"
        else:
            # nothing proves this pair: do not present it as synced. Low confidence, a flag and a plain note travel with the link into the lists and the NLE export.
            off, method, conf = 0, "manual (no offset found, set 0)", NO_EVIDENCE_CONF
            extra = {"no_evidence": True, "notes": ["No offset could be found for this pair. It is set to 0. Check it by ear and nudge it."]}
    lk = _mklink(v, a, off, method, conf, ev, extra)
    cur, _e = _current_links(v["key"])
    keep = [] if replace else [l for l in cur if (l["ajob"], l["arel"]) != (ajob, arel)]
    links = _relane(keep + [lk])
    put("manual", v["key"], "matched", links, [], note="pair")
    audit_write("sync_pair", who, via, vjob=int(vjob), vrel=vrel, ajob=int(ajob), arel=arel, offset=lk.get("a_at_v0"), method=lk.get("method"))
    kick()
    return lk


def unpair(vjob, vrel, ajob=None, arel=None, who="owner", via="page"):
    _rel_ok(vrel)
    if arel is not None:
        _rel_ok(arel)
    cur, _e = _current_links((int(vjob), vrel))
    keep = [l for l in cur if ajob is not None and (l["ajob"], l["arel"]) != (int(ajob), arel)]
    links = _relane(keep) if keep else []
    put("manual", (int(vjob), vrel), "matched" if links else "unmatched", links, [], note="unpair" if links else "unpaired by hand")
    audit_write("sync_unpair", who, via, vjob=int(vjob), vrel=vrel, ajob=ajob, arel=arel)
    kick()
    return links


def nudge(vjob, vrel, ajob, arel, delta_frames=None, delta_samples=None, set_samples=None, who="owner", via="page"):
    _rel_ok(vrel); _rel_ok(arel)
    if set_samples is not None:
        _bound_samples(_int(set_samples, "The offset"), 48000 * 2)
    if delta_samples is not None:
        _bound_samples(_int(delta_samples, "The nudge"), 48000 * 2, "The nudge")
    if delta_frames is not None and abs(float(delta_frames)) > MAX_SHIFT_S * 120:
        raise ValueError("The nudge is more than 24 hours: check the number")
    v = _clip(vjob, vrel)
    cur, _e = _current_links(v["key"])
    out = []
    hit = False
    tgt = next((l for l in cur if (l["ajob"], l["arel"]) == (int(ajob), arel)), None)
    fam = tgt.get("fam") if tgt else None                       # the mono files of one take move together
    for l in cur:
        if (l["ajob"], l["arel"]) == (int(ajob), arel) or (fam and l.get("fam") == fam):
            if set_samples is not None:
                new = int(set_samples)
            else:
                new = l["a_at_v0"] + (int(delta_samples) if delta_samples is not None else int(round(float(delta_frames or 0) / l["fps"] * l["rate"])))
            l = {**l, "a_at_v0": new, "offset_frames": round(new / l["rate"] * l["fps"], 3), "method": "manual (nudged from %s)" % l.get("method"), "confidence": 1.0}
            if l.pop("no_evidence", None):                      # a person has now set the offset by ear: it is no longer "unknown"
                l["notes"] = [n for n in (l.get("notes") or []) if not n.startswith("No offset could be found")]
            a =_clip(l["ajob"], l["arel"])
            l["seg"] = _seg(v, a, new)
            hit = True
        out.append(l)
    if not hit:
        raise KeyError("that sound file is not linked to this clip")
    out = _relane(out)
    put("manual", v["key"], "matched", out, [], note="nudge")
    res = [l for l in out if (l["ajob"], l["arel"]) == (int(ajob), arel)][0]
    audit_write("sync_nudge", who, via, vjob=int(vjob), vrel=vrel, ajob=int(ajob), arel=arel, offset=res.get("a_at_v0"))
    kick()
    return res


def release(vjob, vrel, who="owner", via="page"):
    """Give the clip back to the automatic matching."""
    _rel_ok(vrel)
    _clip(vjob, vrel)
    put("release", (int(vjob), vrel), "unmatched", [], [], note="released")
    audit_write("sync_release", who, via, vjob=int(vjob), vrel=vrel)
    kick()
    return True


def state_of(job_id, rel):
    idx = link_index()
    k = (int(job_id), rel)
    return idx["video"].get(k) or idx["sound"].get(k) or {"state": "unmatched", "locked": False, "links": [], "cands": []}


def unmatched():
    """Clips without a link, each with its top candidates: {'video': [...], 'sound': [...]}."""
    idx = link_index()
    clips = load_clips()
    out = {"video": [], "sound": []}
    for c in clips:
        i = (idx["video"] if c["kind"] == "video" else idx["sound"]).get(c["key"])
        if i is None or i["state"] != "matched":
            out[c["kind"]].append({"job_id": c["job_id"], "rel": c["rel"], "name": c["name"], "state": (i or {}).get("state", "unmatched"), "candidates": (i or {}).get("cands", [])[:3]})
    from . import syncstatus                       # each entry gains reason / explained / waiting (a room-tone file or a MOS shot is explained, not a problem)
    return syncstatus.annotate_unmatched(out)
