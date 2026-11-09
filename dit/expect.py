"""Expected camera settings and the calculator wiring.

Expected settings live on three levels, project -> shoot day -> camera; a later level overrides an earlier one and nothing is assumed: a frame rate is checked only when a level sets one.
Every offloaded clip is checked against the merged result, information only (never blocks, never changes a copy). The same clip gives the ACTUAL
GB per recorded minute (size / duration, no extra I/O) next to the library's PREDICTED figure, with a running total per camera and per project.
"""
from __future__ import annotations
import json
from . import calc, config, db, meta

KEYS = ("cards", "card_labels", "counter", "fps", "w", "h", "codec", "audio_ch", "timecode", "entry", "mbps", "transfer", "bit_depth", "make", "cfr", "setting", "sound_recorder")
LEVEL = {"project": "project", "day": "shoot_day", "camera": "camera"}
CARD_SIZES = (64, 128, 256, 512, 1024, 2048)


def _clean(d):
    out = {}
    for k, v in (d or {}).items():
        if k not in KEYS:
            raise ValueError("unknown expected setting %r (allowed: %s)" % (k, ", ".join(KEYS)))
        if v in (None, ""):
            continue
        if k in ("fps", "mbps", "w", "h", "audio_ch", "bit_depth"):
            try:
                v = float(v) if k in ("fps", "mbps") else int(float(v))
            except (TypeError, ValueError):
                raise ValueError("%s must be a number (you typed %r)" % (k, v))
        elif k == "cards":
            v = [str(x).strip() for x in (v if isinstance(v, list) else str(v).split(",")) if str(x).strip()]
        elif k == "card_labels":                     # card labels expected on a shooting day: trimmed, upper case, no duplicates, at most 100 of 40 characters
            raw = [" ".join(str(x).split()).upper() for x in (v if isinstance(v, list) else str(v).split(","))]
            v = list(dict.fromkeys(x for x in raw if x))
            if len(v) > 100 or any(len(x) > 40 for x in v):
                raise ValueError("card_labels: at most 100 labels of 40 characters")
        elif k == "counter":
            if str(v) not in ("auto", "per_card", "continuous"):
                raise ValueError("counter must be auto, per_card or continuous")
            v = str(v)
        elif k == "sound_recorder":                  # "Separate sound recorder?": yes / no; not set = decided by whether a sound roll exists
            if str(v).strip().lower() not in ("yes", "no"):
                raise ValueError("sound_recorder must be yes or no (or empty for not set)")
            v = str(v).strip().lower()
        elif k in ("timecode", "cfr"):
            v = bool(v)
        else:
            v = str(v)
        out[k] = v
    return out


def get(scope, ref_id):
    t = LEVEL[scope]
    r = db.one("SELECT expected_json FROM %s WHERE id=?" % t, (int(ref_id),))
    if r is None:
        raise KeyError("no such %s: %s" % (scope, ref_id))
    return json.loads(r["expected_json"] or "{}")


def set_(scope, ref_id, settings):
    """Replace this level's expected settings (an empty dict clears them)."""
    t = LEVEL[scope]
    clean = _clean(settings)
    if not db.one("SELECT 1 FROM %s WHERE id=?" % t, (int(ref_id),)):
        raise KeyError("no such %s: %s" % (scope, ref_id))
    db.run("UPDATE %s SET expected_json=? WHERE id=?" % t, (json.dumps(clean) if clean else None, int(ref_id)))
    try:
        from . import gaps
        gaps.bump()                      # the camera's counter setting is read by the gap report
    except Exception:
        pass
    return clean


def merge_(scope, ref_id, settings):
    """Read-modify-write only the posted keys of this level (set_ replaces the whole level). An empty value clears that key. The row is shared last-write-wins across the two Macs."""
    cur = get(scope, ref_id)
    cur.update(_clean({k: v for k, v in (settings or {}).items() if v not in (None, "", [])}))
    for k, v in (settings or {}).items():
        if v in (None, "", []) and k in KEYS:
            cur.pop(k, None)
    return set_(scope, ref_id, cur)


def effective(project_id, day_id=None, camera_id=None):
    lv = []
    for scope, ref in (("project", project_id), ("day", day_id), ("camera", camera_id)):
        if ref:
            try:
                lv.append(get(scope, ref))
            except KeyError:
                pass
    return calc.merge_expected(*lv)


def predicted(exp, cam=None):
    """Library prediction for the expected settings: {GB_min, mbps, method, verified, source, id} or None when the library has no row."""
    try:
        if exp.get("mbps"):
            return {**calc.camera_rate({"label": "expected", "mbps": exp["mbps"], "audio_ch": exp.get("audio_ch", 0)}), "id": None}
        if exp.get("entry"):
            return {**calc.camera_rate({"label": "expected", "entry": exp["entry"], "w": exp.get("w"), "h": exp.get("h"), "fps": exp.get("fps"), "audio_ch": exp.get("audio_ch", 0)}), "id": exp["entry"]}
        model = (cam or {}).get("model") or (cam or {}).get("brand")
        if model and exp.get("codec"):
            res = "%sx%s" % (exp["w"], exp["h"]) if exp.get("w") and exp.get("h") else None
            return calc.rate(camera=model, codec=exp["codec"], res=res, fps=exp.get("fps"), setting=exp.get("setting"), audio_ch=exp.get("audio_ch", 0))
    except (ValueError, KeyError):
        return None
    return None


def check_clip(tech, size, exp, pred, label=""):
    """-> {flags: [...], actual: {GB_min, mbps}, predicted: {...}, delta_pct}. Information only."""
    flags = calc.check_settings(tech, exp, label)
    out = {"flags": flags, "expected": exp, "predicted": None, "actual": None, "delta_pct": None}
    dur = tech.get("duration")
    try:
        dur = float(dur) if dur else None
    except (TypeError, ValueError):
        dur = None
    if dur and size:
        out["actual"] = {"GB_min": round(size / dur * 60 / 1e9, 4), "mbps": round(size * 8 / dur / 1e6, 2), "minutes": round(dur / 60, 3)}
    if pred:
        out["predicted"] = {k: pred.get(k) for k in ("GB_min", "mbps", "method", "verified", "source", "id", "codec")}
        if out["actual"] and pred.get("GB_min"):
            out["delta_pct"] = round((out["actual"]["GB_min"] - pred["GB_min"]) / pred["GB_min"] * 100, 1)
    return out


def card_minutes(gb_min, usable=calc.USABLE):
    return {str(c): round(c * usable / gb_min, 1) for c in CARD_SIZES} if gb_min else {}


def running(project_id):
    """Predicted vs actual GB per recorded minute, per camera and in total, over every offloaded clip of the project.
    Each clip is counted once (the latest job of a card wins, like the library)."""
    cams = {}
    rows = db.q("SELECT c.job_id, c.rel, c.meta_json, j.camera_id, j.day_id FROM clip c JOIN job j ON j.id=c.job_id WHERE j.project_id=? ORDER BY c.job_id, c.rel", (project_id,))
    camrow = {c["id"]: c for c in db.q("SELECT * FROM camera WHERE project_id=?", (project_id,))}
    seen = set()
    for r in rows:
        m = json.loads(r["meta_json"] or "{}")
        ck = (m.get("checksum") or {}).get("value")
        if ck and ck in seen:
            continue
        seen.add(ck)
        chk = m.get("checks") or {}
        a, p = chk.get("actual"), chk.get("predicted")
        cid = r["camera_id"] or 0
        d = cams.setdefault(cid, {"camera_id": cid, "label": (camrow.get(cid) or {}).get("label") or "unassigned", "clips": 0, "minutes": 0.0, "GB": 0.0, "pred_GB": 0.0, "pred_clips": 0, "flags": 0})
        d["clips"] += 1
        d["flags"] += len(chk.get("flags") or [])
        if a:
            d["minutes"] += a["minutes"]; d["GB"] += a["GB_min"] * a["minutes"]
            if p and p.get("GB_min"):
                d["pred_GB"] += p["GB_min"] * a["minutes"]; d["pred_clips"] += 1
    out = []
    for d in cams.values():
        d["actual_GB_min"] = round(d["GB"] / d["minutes"], 3) if d["minutes"] else None
        d["predicted_GB_min"] = round(d["pred_GB"] / d["minutes"], 3) if d["minutes"] and d["pred_clips"] else None
        d["delta_pct"] = round((d["GB"] - d["pred_GB"]) / d["pred_GB"] * 100, 1) if d["pred_GB"] else None
        d["card_minutes"] = card_minutes(d["actual_GB_min"] or d["predicted_GB_min"])
        for k in ("minutes", "GB", "pred_GB"):
            d[k] = round(d[k], 4)
        out.append(d)
    tot_m, tot_gb, tot_p = sum(d["minutes"] for d in out), sum(d["GB"] for d in out), sum(d["pred_GB"] for d in out)
    return {"cameras": sorted(out, key=lambda x: x["label"]), "total": {"minutes": round(tot_m, 3), "GB": round(tot_gb, 4), "predicted_GB": round(tot_p, 4),
            "actual_GB_min": round(tot_gb / tot_m, 3) if tot_m else None, "delta_pct": round((tot_gb - tot_p) / tot_p * 100, 1) if tot_p else None}}


def annotate(job_id, recs):
    """Called by the metadata step: puts `checks` into each clip record (and returns the job's flag list). Info only."""
    job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    cam = db.one("SELECT * FROM camera WHERE id=?", (job["camera_id"],)) if job.get("camera_id") else None
    exp = effective(job["project_id"], job["day_id"], job.get("camera_id"))
    pred = predicted(exp, cam)
    label = (cam or {}).get("label") or ""
    flags = []
    for rec in recs:
        chk = check_clip(rec["technical"], rec.get("size"), exp, pred)
        rec["checks"] = chk
        t_ = rec["technical"]                     # the library, the card report and the sound-sync chip read these: the project's own rate, not a fixed 25
        if exp.get("fps"):
            t_["fps_expected"] = exp["fps"]
            t_["fps_flag"] = meta._fps_off(t_.get("fps"), exp["fps"])
        else:
            t_["fps_expected"] = config.flag_fps()
        for f in chk["flags"]:
            flags.append("%s: %s" % (rec["name"], f))
    return flags                  # decode results live in rec["decode"] (clipmeta.decode_summary); gaps live in dit/gaps.py. Neither is a settings difference.


def gaps(job_id):
    """Thin shim for old readers: the plain sentences of the OPEN gaps of this job's camera and the expected cards still missing today (the engine is dit/gaps.py)."""
    from . import gaps as G
    return G.legacy_sentences(job_id)


