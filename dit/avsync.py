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
MIN_WINDOW_S = 3.0         # the shortest stretch the waveform search will use; below it the result says "too short" (never a silent None)
WINDOW_MARGIN_S = 1.0      # a window is cut this much shorter than the sound file, so the two starts may differ by up to this
SOUND_EXT = {".wav", ".bwf", ".w64", ".aif", ".aiff", ".flac", ".mp3", ".m4a", ".aac"}
STILL_EXT = metam.STILL_EXT
NO_AUDIO_DECODE = {".braw", ".r3d", ".arx", ".ari", ".crm"}       # ffmpeg cannot demux these: timecode / slate only (BRAW needs the Blackmagic SDK)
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
    if t.get("width") and ext not in STILL_EXT:
        return "video"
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


_CLIP_SQL = ("SELECT c.job_id, c.rel, c.meta_json, j.project_id, j.day_id, j.card_label, j.source_name, d.date day_date FROM clip c JOIN job j ON j.id=c.job_id "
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
            "day_date": r["day_date"], "card": r["card_label"] or r["source_name"], "key": (r["job_id"], r["rel"])}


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


def _eligible(v, a):
    if v["project_id"] != a["project_id"]:
        return False
    bound = user_val(a["m"], "bound_angle")
    if bound:                                            # sound bound to one camera by hand: matched only against that camera's clips
        from . import names
        if names.norm_label(names.angle_of(v["m"], v.get("card"))) != names.norm_label(bound):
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
        pos += len(b)                                          # always advances. `blk` is a multiple of d, so only the LAST block can end inside a bin: that tail (under 1 ms) is dropped, like `_env` does for the camera side, so bin i is still exactly frames i*d .. (i+1)*d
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


def camera_audio(v, path, rate, start, dur):
    return soundqc.decode_ffmpeg(path, rate, True, start=start, dur=dur)


def wave_align(v, vpath, a, apath, want_drift=True):
    """Waveform alignment of the camera's scratch audio against a WAV: {a_at_v0 (WAV sample at the clip's first frame), conf, z, drift_frames, drift_note}. None when either side
    has no usable audio. Coarse: envelope NCC over the whole WAV. Fine: GCC-PHAT on the raw samples around the coarse hit."""
    if not HAVE_NP:
        return None
    ext = os.path.splitext(v["rel"])[1].lower()
    if ext in NO_AUDIO_DECODE or not (v["m"].get("technical") or {}).get("audio"):
        return None
    info = bwf.read(apath)
    if not info.get("ok") or not info.get("frames"):
        return None
    rate = info["format"]["rate"]
    head = camera_audio(v, vpath, rate, 0, 60.0)
    if head is None or len(head) < rate:
        return None
    W = int(min(len(head), WINDOW_S * rate))
    room = int(info["frames"] - WINDOW_MARGIN_S * rate)       # a window must fit inside the WAV (with room for the offset between the two starts): a short take against a short WAV uses the overlap that exists
    shrunk = W > room
    if shrunk:
        W = room
    if W < MIN_WINDOW_S * rate:
        return {"conf": 0.0, "z": 0.0, "too_short": True, "note": "the sound file (%.1f s) or the clip is too short to compare: needs a stretch of at least %.0f s inside both" % (info["frames"] / rate, MIN_WINDOW_S + WINDOW_MARGIN_S)}
    if shrunk and len(head) > W:                              # the window was cut to fit the sound file: the middle of the clip overlaps the file whichever start is later, by up to half the margin
        st = (len(head) - W) // 2
    elif len(head) > W:                                       # the loudest stretch of the first minute carries the most information
        c2 = np.concatenate([[0.0], np.cumsum(head.astype(np.float64) ** 2)])
        e = c2[W:] - c2[:-W]
        st = int(np.argmax(e))
    else:
        st = 0
    win = head[st:st + W]
    if float(np.abs(win).max()) < 1e-4:
        return {"conf": 0.0, "z": 0.0, "note": "the camera audio is silent"}
    env_w = sound_env(a, apath)
    if env_w is None:
        return None
    env_c = _env(win, rate)
    c = _ncc(env_w, env_c)
    if c is None:
        return {"conf": 0.0, "z": 0.0, "too_short": True, "note": "the sound file is too short to compare against the clip"}
    k = int(np.argmax(c))
    z = _z(c, k, guard=COARSE_HZ // 2)
    d = int(round(rate / COARSE_HZ))
    guess = k * d                                              # WAV sample where the camera window starts (coarse)
    pad = int(0.2 * rate)
    s0 = max(0, guess - pad)
    seg = soundqc.read_block(apath, info, s0, len(win) + 2 * pad + (guess - s0 - pad if guess - pad < 0 else 0))
    if seg is None or not len(seg):
        return None
    seg = seg.mean(axis=1) if seg.shape[1] > 1 else seg[:, 0]
    lag, zr = _gcc(seg, win, rate)
    if lag is None:
        return None
    L1 = s0 + lag                                              # WAV sample aligned with the window start
    conf = min(_conf(z), _conf(zr)) if zr else _conf(z)
    res = {"a_at_v0": int(L1 - st), "conf": conf, "z": round(z, 1), "z_fine": round(zr, 1), "window_start_s": st / rate, "rate": rate, "drift_frames": None, "drift_flag": False}
    fps = (v["m"].get("technical") or {}).get("fps") or 25
    vd = (v["m"].get("technical") or {}).get("duration") or 0
    if want_drift and conf >= MATCH_MIN and vd and vd > WINDOW_S * 2 + 5:
        t2 = max(res["window_start_s"] + WINDOW_S, vd - WINDOW_S - 2)
        tail = camera_audio(v, vpath, rate, t2, WINDOW_S)
        if tail is not None and len(tail) > rate * 4 and float(np.abs(tail).max()) > 1e-4:
            exp = int(res["a_at_v0"] + t2 * rate)
            span = int(1.5 * rate)
            s1 = max(0, exp - span)
            sg = soundqc.read_block(apath, info, s1, len(tail) + 2 * span)
            if sg is not None and len(sg) > len(tail):
                sg = sg.mean(axis=1) if sg.shape[1] > 1 else sg[:, 0]
                lg, z2 = _gcc(sg, tail, rate)
                if lg is not None and _conf(z2) >= MATCH_MIN:
                    drift = (s1 + lg) - exp
                    res["drift_samples"] = int(drift)
                    res["drift_t_s"] = round(float(t2), 3)             # the video time the slip was measured at (the head was matched at window_start_s): the export's piecewise correction uses both
                    res["drift_frames"] = round(drift / rate * fps, 3)
                    res["drift_flag"] = abs(res["drift_frames"]) > DRIFT_FRAMES
                else:
                    res["drift_note"] = "end of the take could not be matched, drift unknown"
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
    as 'backup copy of <name>' with no track and no extra lane (a sound team's second card is not a second recorder)."""
    groups = {}
    for a in pool:
        s, ck = _snd(a), (a["m"].get("checksum") or {}).get("value")
        uid = (s.get("ixml") or {}).get("file_uid")
        if ck:
            groups.setdefault(("ck", ck, s.get("channels"), s.get("frames")), []).append(a)
        if uid:
            groups.setdefault(("uid", uid, s.get("tc_samples"), s.get("frames"), s.get("channels")), []).append(a)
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
            k = ("uid", rk, fs.get("family_uid") or fs.get("family_name"), s.get("tc_samples"), s.get("frames"))
        elif s.get("tc_samples") is not None and s.get("frames") and _unit_known(rk):
            # no FILE_SET: only a recorder we can tell apart (a serial), the same start and length, the SAME scene and take written in iXML, and a track name of its own in each
            # file. Two overlapping files of one unit with no such marks stay what they were: one is the stronger match, the other a candidate (UNVERIFIED against a real mono
            # recorder: the family rule is conservative until a sample file shows what that recorder writes).
            sl = sound_slate(a["m"])
            tn = [t.get("name") for t in ((s.get("ixml") or {}).get("tracks") or []) if t.get("name")]
            if not (sl["scene"] and sl["take"] and tn):
                continue
            k = ("tc", rk, s["tc_samples"], s["frames"], sl["scene"], sl["take"])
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
    for a in pool:
        if not _eligible(v, a):
            continue
        ev = evidence(v, a)
        scored.append((combined(ev), a, ev))
    scored.sort(key=lambda t: (-t[0], t[1]["job_id"], t[1]["rel"]))
    has_cam_audio = bool((v["m"].get("technical") or {}).get("audio")) and os.path.splitext(v["rel"])[1].lower() not in NO_AUDIO_DECODE
    wave_targets = [t for t in scored if t[0] >= CAND_MIN][:4]
    if not wave_targets and has_cam_audio:
        wave_targets = scored[:6]                           # nothing else to go on: the waveform search over the day's sound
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
    links = []
    for sc, a, ev, wv, apath in results:
        method, conf, off, extra = None, 0.0, None, {}
        tco = ev.get("tc_offset")
        s = a["m"]["sound"]
        if wv and wv.get("conf", 0) >= MATCH_MIN and "a_at_v0" in wv:
            off = wv["a_at_v0"]; extra = {k: wv.get(k) for k in ("z", "z_fine", "drift_frames", "drift_flag", "drift_note", "drift_samples", "drift_t_s", "window_start_s")}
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
                    "drift_frames": lk.get("drift_frames"), "drift_flag": bool(lk.get("drift_flag")), "locked": e["locked"], "notes": lk.get("notes") or [], "rate": lk.get("rate"), "fps": lk.get("fps"), "no_evidence": bool(lk.get("no_evidence")),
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
            sound[ak]["cands"].append({"score": c["score"], "method": c.get("method"), "pair": pair_id(k, ak), "other": {"job_id": k[0], "rel": k[1], "name": vname, "kind": "video"}})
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
        if not _eligible(v, a):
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
        state, links, cands, pending = evaluate(v, pool, audio_ok, cw, fam)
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
    r = db.one("SELECT c.job_id, c.rel, c.meta_json, j.project_id, j.day_id, j.card_label, j.source_name FROM clip c JOIN job j ON j.id=c.job_id WHERE c.job_id=? AND c.rel=?", (int(job_id), rel))
    if not r:
        raise KeyError("no such clip: %s" % rel)
    m = json.loads(r["meta_json"] or "{}")
    return {"job_id": r["job_id"], "rel": r["rel"], "name": os.path.basename(r["rel"]), "kind": kind_of(m), "m": m, "project_id": r["project_id"], "day_id": r["day_id"], "key": (r["job_id"], r["rel"]),
            "card": r["card_label"] or r["source_name"]}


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
