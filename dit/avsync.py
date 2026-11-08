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
from . import db, dual, node, tc as tcm, bwf, soundqc, slate as slatem, config, meta as metam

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
SOUND_EXT = {".wav", ".bwf", ".w64", ".aif", ".aiff", ".flac", ".mp3", ".m4a", ".aac"}
STILL_EXT = metam.STILL_EXT
NO_AUDIO_DECODE = {".braw", ".r3d", ".arx", ".ari", ".crm"}       # ffmpeg cannot demux these: timecode / slate only (BRAW needs the Blackmagic SDK)
SHARED_FIELDS = ("scene", "shot", "take", "episode", "flag", "circled", "label", "rating", "caption", "comment", "wild", "roomtone", "falsestart")
_wake = threading.Event()
_env_cache: dict = {}
_lock = threading.RLock()


def kick():
    """Something that can change a match happened: wake the worker now."""
    _wake.set()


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


def load_clips(project_id=None):
    """Every clip of the (open) project(s) with its context: [{job_id, rel, name, kind, m, project_id, day_id, day_date, card, key}]."""
    sql = ("SELECT c.job_id, c.rel, c.meta_json, j.project_id, j.day_id, j.card_label, j.source_name, d.date day_date FROM clip c JOIN job j ON j.id=c.job_id "
           "LEFT JOIN shoot_day d ON d.id=j.day_id" + (" WHERE j.project_id=?" if project_id else "") + " ORDER BY c.job_id, c.rel")
    out = []
    for r in db.q(sql, (project_id,) if project_id else ()):
        try:
            m = json.loads(r["meta_json"] or "{}")
        except ValueError:
            continue
        k = kind_of(m)
        if k == "other":
            continue
        out.append({"job_id": r["job_id"], "rel": r["rel"], "name": os.path.basename(r["rel"]), "kind": k, "m": m, "project_id": r["project_id"], "day_id": r["day_id"],
                    "day_date": r["day_date"], "card": r["card_label"] or r["source_name"], "key": (r["job_id"], r["rel"])})
    return out


def media_path(job_id, rel):
    """The first connected verified copy of a clip; None when no copy is attached."""
    if not isinstance(rel, str) or not rel or os.path.isabs(rel) or "\0" in rel or ".." in rel.replace("\\", "/").split("/"):
        return None                                                  # a clip path is always relative and stays inside the card's folder
    if not (db.one("SELECT 1 FROM job_file WHERE job_id=? AND rel=?", (job_id, rel)) or db.one("SELECT 1 FROM clip WHERE job_id=? AND rel=?", (job_id, rel))):
        return None                                                  # and it must be a file this job really copied
    for d in db.q("SELECT root, rel_dir FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL ORDER BY role", (job_id,)):
        base = os.path.realpath(os.path.join(d["root"], d["rel_dir"] or ""))
        p = os.path.realpath(os.path.join(base, rel))
        if os.path.commonpath([base, p]) == base and os.path.isfile(p):
            return p
    return None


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
        parts.append(m[:n].reshape(-1, d).mean(axis=1).astype(np.float32))
        pos += len(b)
        if len(b) % d:
            pos -= len(b) % d
    env = np.concatenate(parts) if parts else np.zeros(0, np.float32)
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
    if len(head) > W:                                         # the loudest stretch of the first minute carries the most information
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
        return None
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
    r = (a["m"].get("sound") or {}).get("recorder") or {}
    # Identity is make + model + SERIAL. The BWF originator_reference (`unit_id`) is a unique id of each FILE (EBU R99), not of the device, so it never names a recorder.
    return "|".join(str(x) for x in (r.get("make"), r.get("model"), r.get("serial"))) if (r.get("serial") or r.get("model")) else "job%s" % a["job_id"]


def _unit_known(key):
    """True when the recorder key carries a serial, so two files with the same key really came from one unit."""
    return not (key.endswith("|None") or key.startswith("job"))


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
    return (c["job_id"], os.path.dirname(c["rel"]), os.path.splitext(os.path.basename(c["rel"]))[0].upper())


def camera_wavs(clips):
    """{(job, folder, stem): [sound clip]} of the sound files that sit next to a video of the same name (the camera's own WAV). They belong to that video only."""
    vs = {_stem_key(c) for c in clips if c["kind"] == "video"}
    out = {}
    for c in clips:
        if c["kind"] == "sound" and _stem_key(c) in vs:
            out.setdefault(_stem_key(c), []).append(c)
    return out


def evaluate(v, pool, audio_ok=True, camwav=None):
    """Match one video clip against the sound pool -> (state, links, cands, pending). Pure given the files; `audio_ok` False defers the waveform work (a copy is running)."""
    cands, pending = [], False
    own = _stem_key(v)
    pool = [a for a in pool if _stem_key(a) not in (camwav or {})]            # a camera WAV (same name, same folder as a video) belongs to that video only: it never competes in the general pool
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
                pending = True
            elif vpath and apath:
                try:
                    wv = wave_align(v, vpath, a, apath)
                except Exception:
                    log.exception("waveform alignment")
        results.append((sc, a, ev, wv, apath))
    links = []
    for sc, a, ev, wv, apath in results:
        method, conf, off, extra = None, 0.0, None, {}
        tco = ev.get("tc_offset")
        s = a["m"]["sound"]
        if wv and wv.get("conf", 0) >= MATCH_MIN and "a_at_v0" in wv:
            off = wv["a_at_v0"]; extra = {k: wv.get(k) for k in ("z", "z_fine", "drift_frames", "drift_flag", "drift_note", "drift_samples")}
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
    # a WAV the camera itself recorded next to the video (GoPro RAW Audio: same name, same folder): linked at once, offset 0, confirmed by the waveform when the camera has audio
    for a in (camwav or {}).get(_stem_key(v), []):
        s = a["m"].get("sound") or {}
        if not s.get("rate"):
            continue
        off, method, conf, extra = 0, "camera-wav", 0.8, {"notes": ["camera WAV recorded next to the video: offset 0, not confirmed by the waveform"]}
        apath = media_path(*a["key"]) if audio_ok else None
        if vpath and apath and has_cam_audio:
            try:
                wv = local_align(v, vpath, a, apath)
            except Exception:
                wv = None
            if wv and wv.get("conf", 0) >= MATCH_MIN and "a_at_v0" in wv:
                off, method, conf = wv["a_at_v0"], "camera-wav+waveform", max(wv["conf"], 0.97)
                extra = {"z": wv.get("z"), "notes": ["camera WAV confirmed by the waveform"] + ([] if abs(off) <= s["rate"] // 25 else ["the waveform puts it %.2f s from the video start" % (off / s["rate"])])}
        elif not audio_ok and has_cam_audio:
            pending = True
        lk = _mklink(v, a, off, method, conf, {}, extra)
        links.append(lk)
        cands.append({"ajob": a["job_id"], "arel": a["rel"], "aname": a["name"], "score": conf, "method": method, "offset": off, "evidence": {}})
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
    chosen.sort(key=lambda l: (l["lane"], l["seq"]))
    used = {(l["ajob"], l["arel"]) for l in chosen}
    rest = sorted([c for c in cands if (c["ajob"], c["arel"]) not in used and c["score"] >= CAND_MIN], key=lambda c: -c["score"])[:3]
    state = "matched" if chosen else ("candidates" if rest else "unmatched")
    return state, chosen, rest, pending


# ---------------------------------------------------------------------------------------------------------------- store
def _now():
    return dual.now_utc()


def put(kind, vkey, state, links, cands, sig="", note="", pending=0):
    return db.run("INSERT INTO av_sync(kind,vjob,vrel,state,links_json,cand_json,sig,created,pending,note) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (kind, vkey[0], vkey[1], state, json.dumps(links), json.dumps(cands), sig, _now(), 1 if pending else 0, note))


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
    rows = db.q("SELECT * FROM av_sync ORDER BY created DESC, id DESC")
    newest_ctl = {}
    for r in rows:
        k = (r["vjob"], r["vrel"])
        if r["kind"] in ("manual", "release") and k not in newest_ctl:
            newest_ctl[k] = r
    for r in rows:
        k = (r["vjob"], r["vrel"])
        if k in out:
            continue
        ctl = newest_ctl.get(k)
        if ctl is not None and ctl["kind"] == "manual":
            out[k] = {"state": ctl["state"], "locked": True, "links": json.loads(ctl["links_json"]), "cands": json.loads(ctl["cand_json"] or "[]"), "pending": False, "created": ctl["created"], "by": "manual"}
        elif r["kind"] == "auto":
            out[k] = {"state": r["state"], "locked": False, "links": json.loads(r["links_json"]), "cands": json.loads(r["cand_json"] or "[]"), "pending": bool(r["pending"]), "created": r["created"], "by": "auto", "sig": r["sig"]}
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
                    "drift_frames": lk.get("drift_frames"), "drift_flag": bool(lk.get("drift_flag")), "locked": e["locked"], "notes": lk.get("notes") or [], "rate": lk.get("rate"), "fps": lk.get("fps"), "no_evidence": bool(lk.get("no_evidence"))}
            vl.append({**base, "other": {"job_id": ak[0], "rel": ak[1], "name": lk.get("aname") or os.path.basename(ak[1]), "kind": "sound"}})
            sound.setdefault(ak, {"state": "matched", "locked": False, "links": [], "cands": []})
            sound[ak]["links"].append({**base, "other": {"job_id": k[0], "rel": k[1], "name": vname, "kind": "video"}})
            sound[ak]["locked"] = sound[ak]["locked"] or e["locked"]
        video[k] = {"state": e["state"], "locked": e["locked"], "links": vl, "pending": e.get("pending", False),
                    "cands": [{**c, "pair": pair_id(k, (c["ajob"], c["arel"])), "other": {"job_id": c["ajob"], "rel": c["arel"], "name": c.get("aname"), "kind": "sound"}} for c in e["cands"]]}
        for c in e["cands"]:
            ak = (c["ajob"], c["arel"])
            sound.setdefault(ak, {"state": "candidates", "locked": False, "links": [], "cands": []})
            sound[ak]["cands"].append({"score": c["score"], "method": c.get("method"), "pair": pair_id(k, ak), "other": {"job_id": k[0], "rel": k[1], "name": vname, "kind": "video"}})
    for ak, i in sound.items():
        i["state"] = "matched" if i["links"] else ("candidates" if i["cands"] else "unmatched")
    return {"video": video, "sound": sound}


# ---------------------------------------------------------------------------------------------------------------- live sweep
def _sig(v, pool):
    t = v["m"].get("technical") or {}
    vs = video_slate(v["m"])
    base = [v["job_id"], v["rel"], t.get("timecode"), user_val(v["m"], "tc"), t.get("fps"), t.get("duration"), t.get("date"), vs, bool(t.get("audio")), (v["m"].get("checksum") or {}).get("value")]
    ps = []
    for a in pool:
        if not _eligible(v, a):
            continue
        s = a["m"].get("sound") or {}
        ps.append([a["job_id"], a["rel"], s.get("start_seconds"), s.get("duration"), sound_slate(a["m"]), user_val(a["m"], "tc"), (a["m"].get("checksum") or {}).get("value"),
                   ((a["m"].get("sound") or {}).get("recorder") or {}).get("serial")])
    return hashlib.sha1(json.dumps([base, sorted(ps, key=str)], default=str, sort_keys=True).encode()).hexdigest()[:16]


def sweep(project_id=None, audio_ok=True, limit=50):
    """Re-evaluate every video clip whose evidence changed (or whose last result was deferred). Returns the number of clips evaluated. Safe to call at any time, from any thread."""
    if not db.get_setting("sync_sound", True):
        return 0
    clips = load_clips(project_id)
    vids = [c for c in clips if c["kind"] == "video"]
    pool = [c for c in clips if c["kind"] == "sound" and (c["m"].get("sound") or {}).get("rate")]
    eff = effective_all()
    done = 0
    cw = camera_wavs(clips)
    for v in vids:
        e = eff.get(v["key"])
        if e and e["locked"]:
            continue
        sg = _sig(v, pool)
        if e and e.get("sig") == sg and not (e.get("pending") and audio_ok):
            continue
        if not pool and not e:
            put("auto", v["key"], "unmatched", [], [], sg)
            done += 1
            continue
        state, links, cands, pending = evaluate(v, pool, audio_ok, cw)
        if e and (e["state"], [(l["ajob"], l["arel"], l["a_at_v0"], l["method"]) for l in e["links"]]) == (state, [(l["ajob"], l["arel"], l["a_at_v0"], l["method"]) for l in links]) and not pending:
            put("auto", v["key"], state, links, cands, sg, note="unchanged")
        else:
            put("auto", v["key"], state, links, cands, sg, pending=pending)
        done += 1
        if done >= limit:
            break
    return done


class Worker(threading.Thread):
    """Background thread of the Hub: sweeps when woken or every 15 s. The waveform work waits while a copy is running (it would compete for the drives)."""
    def __init__(self, hub):
        super().__init__(daemon=True, name="dit-avsync")
        self.hub = hub
        self.stop_ev = threading.Event()

    def run(self):
        while not self.stop_ev.is_set():
            _wake.wait(15)
            _wake.clear()
            if self.stop_ev.is_set():
                return
            try:
                if not getattr(self.hub, "live", True):
                    continue
                busy = bool(getattr(self.hub, "running", None))
                # Power saver: below the light floor on battery the waveform work waits (timecode / slate matching still runs, it costs almost nothing); the clips are marked
                # pending and are finished when the battery is back above the floor or the Mac is plugged in.
                from . import power
                light_ok, _why = power.gate(light=True)
                sweep(audio_ok=not busy and light_ok)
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
    return {"job_id": r["job_id"], "rel": r["rel"], "name": os.path.basename(r["rel"]), "kind": kind_of(m), "m": m, "project_id": r["project_id"], "day_id": r["day_id"], "key": (r["job_id"], r["rel"])}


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


def pair(vjob, vrel, ajob, arel, offset_samples=None, offset_frames=None, replace=False):
    """A person pairs a video clip with a sound file. The offset is worked out (timecode, waveform, clap) unless given. Locks the clip against auto runs."""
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
    kick()
    return lk


def unpair(vjob, vrel, ajob=None, arel=None):
    cur, _e = _current_links((int(vjob), vrel))
    keep = [l for l in cur if ajob is not None and (l["ajob"], l["arel"]) != (int(ajob), arel)]
    links = _relane(keep) if keep else []
    put("manual", (int(vjob), vrel), "matched" if links else "unmatched", links, [], note="unpair" if links else "unpaired by hand")
    kick()
    return links


def nudge(vjob, vrel, ajob, arel, delta_frames=None, delta_samples=None, set_samples=None):
    v = _clip(vjob, vrel)
    cur, _e = _current_links(v["key"])
    out = []
    hit = False
    for l in cur:
        if (l["ajob"], l["arel"]) == (int(ajob), arel):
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
    kick()
    return [l for l in out if (l["ajob"], l["arel"]) == (int(ajob), arel)][0]


def release(vjob, vrel):
    """Give the clip back to the automatic matching."""
    put("release", (int(vjob), vrel), "unmatched", [], [], note="released")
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
    return out
