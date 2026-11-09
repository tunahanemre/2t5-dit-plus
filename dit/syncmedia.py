"""Dailies / RAW (spec section 8): which file a clip plays and links to. SYNC+ makes NO dailies; it only recognizes dailies the person dropped in (sp_dailies) and, in DIT+, the
clip's ready proxy. One resolver serves both apps. Dailies are probed AGAIN at export and fall back to the RAW on a timecode or length difference of more than one frame."""
from __future__ import annotations
import os, re
from . import db, meta, tc as tcm


def dailies_for(job_id, rel):
    """Absolute path of this clip's dailies, or None. (a) SYNC+: a file the user dropped in; (b) DIT+: the clip's ready proxy."""
    try:
        r = db.one("SELECT path FROM sp_dailies WHERE job_id=? AND rel=? AND state='attached'", (int(job_id), rel))
        if r and os.path.isfile(r["path"]):
            return r["path"]
    except Exception:
        pass                                                      # the table exists in the private SYNC+ database only
    try:
        from . import proxy
        return proxy.proxy_file(int(job_id), rel)
    except Exception:
        return None


def stem(name):
    s = os.path.splitext(os.path.basename(name))[0].lower()
    return re.sub(r"[ _.-]*(proxy|dailies|daily|lowres|low|prores|h264|web)$", "", s)


def facts(path):
    """Re-probe a dailies file: {tc, fps, dur, w, h, size} (all may be None)."""
    m = meta.probe(path)
    return {"tc": m.get("timecode"), "fps": m.get("fps"), "dur": m.get("duration"), "w": m.get("width"), "h": m.get("height"), "size": m.get("size")}


def frame_diff(raw_tech, d):
    """How far (in frames) a dailies file is from its RAW: -> (timecode frames diff | None, duration frames diff | None)."""
    fps = float(raw_tech.get("fps") or d.get("fps") or 25)
    tcd = dd = None
    if raw_tech.get("timecode") and d.get("tc"):
        try:
            a, b = tcm.label_to_seconds(raw_tech["timecode"], fps), tcm.label_to_seconds(d["tc"], float(d.get("fps") or fps))
            diff = a - b
            diff = diff - 86400 if diff > 43200 else (diff + 86400 if diff < -43200 else diff)
            tcd = abs(diff) * fps
        except Exception:
            tcd = None
    if raw_tech.get("duration") and d.get("dur"):
        dd = abs(float(raw_tech["duration"]) - float(d["dur"])) * fps
    return tcd, dd


def usable(raw_tech, path):
    """-> (ok, reason). The dailies must carry the RAW's timecode and length to within one frame; a file that cannot be probed is not used."""
    try:
        d = facts(path)
    except Exception as e:
        return False, "could not be read (%s)" % type(e).__name__
    tcd, dd = frame_diff(raw_tech, d)
    if tcd is None and dd is None:
        return False, "has no timecode or length to check"
    if tcd is not None and tcd > 1.0001:
        return False, "its timecode is %s, the original's is %s" % (d.get("tc"), raw_tech.get("timecode"))
    if dd is not None and dd > 1.0001:
        return False, "its length differs from the original by %.1f frames" % dd
    return True, ""


def link_mode(raw_tech, job_id, rel, media):
    """-> (mode word for the JSON, path used). media = 'raw' | 'dailies'."""
    raw = None
    if media != "dailies":
        return "raw", raw
    p = dailies_for(job_id, rel)
    if not p:
        return "raw (no dailies)", None
    ok, why = usable(raw_tech, p)
    return ("dailies", p) if ok else ("raw (timecode differed)", None)
