"""Round-4 documents: Contact Print, Shooting Day statistics, and the data they share. Our own layouts (no third-party text, CSS or artwork).

  contact_doc(job_id)          a gallery of poster frames with the clip name under each
  shootday_doc(day_id, opts)   statistics only, no clip list: Clips, Workflow, Labels, Backups (verified 3+/2/1/0), Ratings, formats table, bins table,
                               percentage bars; opts["sections"] picks the boxes, opts["bars"] the bars, opts["group_by_reel"] a per-reel table
"""
from __future__ import annotations
import json, os, re
from . import db, reports, reports2, categories, slate

SECTIONS = ["clips", "workflow", "labels", "backups", "ratings", "formats", "bins"]


# ---------- shared data ----------------------------------------------------------------------------------------------------------------------
def _sec(tc, fps):
    try:
        h, m, s, f = [int(x) for x in re.split(r"[:;]", tc)]
        return h * 3600 + m * 60 + s + f / float(fps or 25)
    except Exception:
        return None


def day_clips(day_id, opts=None):
    """Every file of the day's jobs as one flat list (with category, verified copy count, slate fields)."""
    opts = opts or {}
    out = []
    for j in db.q("SELECT * FROM job WHERE day_id=? ORDER BY id", (day_id,)):
        cam = db.one("SELECT label FROM camera WHERE id=?", (j["camera_id"],)) if j.get("camera_id") else None
        ver = {}
        for r in db.q("SELECT rel, COUNT(*) n FROM job_file_dest WHERE job_id=? AND state='verified' GROUP BY rel", (j["id"],)):
            ver[r["rel"]] = r["n"]
        for f in db.q("SELECT f.rel, f.size, c.meta_json FROM job_file f LEFT JOIN clip c ON c.job_id=f.job_id AND c.rel=f.rel WHERE f.job_id=? ORDER BY f.rel", (j["id"],)):
            m = json.loads(f["meta_json"]) if f.get("meta_json") else {}
            t = m.get("technical") or {}
            k = categories.category(f["rel"], t)
            if (opts.get("ignore_audio") and k == "audio") or (opts.get("ignore_sidecars") and k in ("sidecar", "document")):
                continue
            out.append({"job": j, "rel": f["rel"], "size": f["size"] or 0, "tech": t, "m": m, "cat": k, "copies": ver.get(f["rel"], 0), "camera": (cam or {}).get("label") or "",
                        "dur": float(t.get("duration") or 0), "bin": j.get("card_label") or j.get("roll") or j["source_name"], "reel": t.get("reel") or j.get("roll") or ""})
    return out


def _external_audio(video, audios, eff=None):
    """True when a sound file is linked to this video. The answer is the sound-sync result (the same source the Sync column and the NLE export use), so a repeating time-of-day
    timecode on another day cannot count. Only a video the matching has not looked at yet (no result at all) falls back to an overlap of timecode ranges within the scope."""
    if eff is not None:
        e = eff.get((video["job"]["id"], video["rel"]))
        if e is not None:
            return bool(e["links"])
    a0 = _sec(video["tech"].get("timecode") or "", video["tech"].get("fps"))
    if a0 is None:
        return False
    a1 = a0 + video["dur"]
    for a in audios:
        b0 = _sec(a["tech"].get("timecode") or "", a["tech"].get("fps") or video["tech"].get("fps"))
        if b0 is not None and b0 < a1 and b0 + a["dur"] > a0:
            return True
    return False


def _row(label, items, total):
    n = len(items)
    return {"label": label, "clips": n, "sec": sum(i["dur"] for i in items), "bytes": sum(i["size"] for i in items), "pct": round(100.0 * n / total, 1) if total else 0.0}


def stats_boxes(clips, opts=None):
    """-> list of sections of kind 'stats' (rows with a percentage bar) or 'table'."""
    opts = opts or {}
    want = opts.get("sections") or SECTIONS
    boxes = []
    media = [c for c in clips if c["cat"] in ("video", "audio", "transcoded")]
    video = [c for c in clips if c["cat"] == "video"]
    audios = [c for c in clips if c["cat"] == "audio"]
    trans_stems = {os.path.splitext(os.path.basename(c["rel"]))[0].lower().replace("_proxy", "") for c in clips if c["cat"] == "transcoded"}
    tot = len(clips)
    if "clips" in want:
        rows = [_row(label, [c for c in clips if c["cat"] == k], tot) for k, label in categories.ORDER]
        rows.append(_row("All Files", clips, tot))
        boxes.append({"h": "Clips", "stats": rows})
    if "workflow" in want:
        nv = len(video)
        try:
            from . import avsync
            eff = avsync.effective_cached()
        except Exception:
            eff = None
        boxes.append({"h": "Workflow", "stats": [
            _row("All Video", video, nv), _row("With Custom Look", [c for c in video if c["m"].get("technical", {}).get("look") or c["m"].get("look")], nv),
            _row("With External Audio", [c for c in video if _external_audio(c, audios, eff)], nv),
            _row("With Transcoded Clips", [c for c in video if os.path.splitext(os.path.basename(c["rel"]))[0].lower() in trans_stems], nv)]})
    if "labels" in want:
        rows = [_row(l, [c for c in video if slate.get(c["m"], "label") == l], len(video)) for l in slate.LABELS]
        rows.append(_row("No Label", [c for c in video if not slate.get(c["m"], "label")], len(video)))
        boxes.append({"h": "Labels", "stats": rows})
    if "backups" in want:
        nv = len(media)
        b = lambda lo, hi: [c for c in media if lo <= c["copies"] <= hi]
        boxes.append({"h": "Backups (verified copies)", "stats": [_row("3+ copies", b(3, 999), nv), _row("2 copies", b(2, 2), nv), _row("1 copy", b(1, 1), nv), _row("0 copies", b(0, 0), nv)]})
    if "ratings" in want:
        rows = [_row("%d star%s" % (r, "" if r == 1 else "s"), [c for c in video if int(slate.get(c["m"], "rating", 0) or 0) == r], len(video)) for r in range(5, -1, -1)]
        boxes.append({"h": "Ratings", "stats": rows})
    if "formats" in want:
        g = {}
        for c in media:
            t = c["tech"]
            key = (t.get("codec") or "unknown", "Audio" if c["cat"] == "audio" else "Video", ("%sx%s" % (t.get("width"), t.get("height"))) if t.get("width") else "", str(t.get("fps") or ""),
                   "Transcoded" if c["cat"] == "transcoded" else "Source")
            g.setdefault(key, []).append(c)
        rows = [list(k) + [len(v), reports._dur(sum(i["dur"] for i in v)), reports._fmt_b(sum(i["size"] for i in v))] for k, v in sorted(g.items())]
        boxes.append({"h": "Formats", "table": {"cols": ["Codec", "Type", "Resolution", "FPS", "Input", "Files", "Duration", "Size"], "rows": rows}})
    if "bins" in want:
        g = {}
        for c in media:
            g.setdefault(c["bin"], []).append(c)
        rows = [[k, ", ".join(sorted({i["camera"] for i in v if i["camera"]})), len(v), reports._dur(sum(i["dur"] for i in v)), reports._fmt_b(sum(i["size"] for i in v))] for k, v in sorted(g.items())]
        boxes.append({"h": "Bins", "table": {"cols": ["Bin", "Camera(s)", "Files", "Duration", "Size"], "rows": rows}})
    if opts.get("group_by_reel"):
        g = {}
        for c in media:
            g.setdefault(c["reel"] or "No Reel", []).append(c)
        boxes.append({"h": "Reels", "table": {"cols": ["Reel", "Files", "Duration", "Size"], "rows": [[k, len(v), reports._dur(sum(i["dur"] for i in v)), reports._fmt_b(sum(i["size"] for i in v))] for k, v in sorted(g.items())]}})
    if not opts.get("bars", True):
        for b in boxes:
            for r in b.get("stats") or []:
                r["pct"] = None
    return boxes


def mc_boxes(project_id, day_id):
    """The Multicam block of the shooting-day document: each group with its angles (start offsets) and sound, and the clips that were not placed with the reason. Names as the user set them."""
    try:
        from . import multicam
        p = multicam.groups_payload(project_id, day_id)
    except Exception:
        return []
    boxes = []
    if p["groups"]:
        boxes.append({"h": "Multicam", "table": {"cols": ["Group", "Angles (start from the group's first frame)", "Sound", "Made"], "rows": [
            [g["name"], ", ".join("%s +%.2f s%s" % (a["angle"], a["start_samples"] / 48000.0, " (check drift)" if a.get("drift_flag") else "") for a in g["angles"]),
             ", ".join(l["name"] for l in g["sound"]) or "no recorder: the first angle's own sound", "by hand" if g["locked"] else "automatic"] for g in p["groups"]]}})
    if p["not_placed"]:
        boxes.append({"h": "Not placed", "table": {"cols": ["Clip", "Angle", "Why"], "rows": [[n["name"], n["angle"], n["reason"]] for n in p["not_placed"]]}})
    return boxes


def shootday_doc(day_id, opts=None):
    day = db.one("SELECT * FROM shoot_day WHERE id=?", (day_id,))
    proj = db.one("SELECT * FROM project WHERE id=?", (day["project_id"],))
    clips = day_clips(day_id, opts)
    sec = stats_boxes(clips, opts) + mc_boxes(proj["id"], day_id)
    try:
        from . import safetyreport, gaps as _gaps
        _w, n_cl, n_ver = safetyreport.day_columns(day_id)
        from . import clipmeta
        fails = sum((clipmeta.job_counts(j["id"]) or {}).get("failed", 0) for j in db.q("SELECT id FROM job WHERE day_id=?", (day_id,)))
        okc = sum((clipmeta.job_counts(j["id"]) or {}).get("ok", 0) for j in db.q("SELECT id FROM job WHERE day_id=?", (day_id,)))
        from .reports import _seq_sections
        sec = sec + _seq_sections(proj["id"]) + [{"h": "Card safety", "kv": [("Cards verified", n_ver), ("Cleared to format in the camera", n_cl), ("Clips decoded OK", okc), ("Clips that failed the decode check", fails), ("Open gaps", _gaps.compute(proj["id"], day_id=day_id)["totals"]["open"])]}]
    except Exception:
        pass
    return reports2._base("shootday", "day%d" % day_id, proj["id"], "Shooting Day statistics - D%02d" % day["n"], "%s · %s" % (proj["name"], day["date"]),
                          [{"h": "Report Summary", "kv": [("Files", len(clips)), ("Clips", sum(1 for c in clips if c["cat"] == "video")), ("Cards", len({c["job"]["id"] for c in clips}))]}] + sec, opts=opts)


# ---------- contact print ----------------------------------------------------------------------------------------------------------------------
def contact_doc(job_id, opts=None):
    j, dests, clips = reports2._clip_info(job_id, opts)
    roles = [d["role"] for d in dests if d["state"] == "complete"]
    day = db.one("SELECT * FROM shoot_day WHERE id=?", (j["day_id"],))
    tiles = []
    for c in clips:
        f = next((x for x in c["frames"] if x["kind"] in ("poster", "p50")), c["frames"][0] if c["frames"] else None)
        tiles.append({"name": os.path.splitext(c["name"])[0], "path": f["path"] if f else None})
    sec = [reports2.summary(job_id, clips, roles, opts), {"h": "Contact print", "gallery": tiles}]
    return reports2._base("contact", "job%d" % job_id, j["project_id"], "Contact print - %s" % (j.get("card_label") or j["source_name"]),
                          "D%02d %s · %s" % (day["n"], day["date"], j.get("card_label") or j["source_name"]), sec, opts=opts)
