"""Thumbnail, clip and volume reports plus the report furniture around them (our own templates; no third-party text, CSS or artwork).

  thumb_doc(job_id)   a grid: first / poster / last (or 10 / 50 / 90) frames per clip, name, TC in/out, duration, fps, codec, camera, verification state
  clips_doc(job_id)   one block per clip with the same three frames and the full technical data, in a named column layout
  volume_doc(job_id, role)   what one destination volume holds for that job: every file, size, hash, verified state, free space
Furniture shared by all of them: a header (production, date range, logos from files the user points to), a Report Summary (counts, minutes, GB,
predicted vs actual GB/min, verification roll-up), named column layouts, report presets, shooting-day statistics.
All of it renders to HTML and PDF through the same document model as reports.py (a dict with sections), so issue() versions and files them.
"""
from __future__ import annotations
import base64, html, io, json, os, time
from . import config, db, reports, expect, takes, meta, VERSION

LAYOUTS = {
    "Standard": ["Clip", "Duration", "TC in", "TC out", "fps", "Codec", "Res", "Camera", "Verified"],
    "Camera": ["Clip", "Camera", "Lens", "Roll", "Duration", "fps", "Codec", "Res", "Size", "GB/min"],
    "Post": ["Clip", "TC in", "TC out", "Duration", "fps", "Res", "Reel", "Checksum"],
    "Verification": ["Clip", "Size", "Checksum", "Verified"],
}
PRESETS = {
    "Auto per card": {"kinds": ["card", "thumbs", "clips"], "layout": "Standard", "thumb_mode": "fpl", "formats": ["html", "pdf"]},
    "Thumbnails only": {"kinds": ["thumbs"], "layout": "Standard", "thumb_mode": "fpl", "formats": ["html", "pdf"]},
    "Post handover": {"kinds": ["clips", "volume"], "layout": "Post", "thumb_mode": "p105090", "formats": ["html", "pdf", "csv"]},
}
HEADER_DEFAULT = {"production": "", "company": "2T5 Film", "director": "", "producer": "", "contact": "", "logos": []}


def layouts():
    return {**LAYOUTS, **(db.get_setting("report_layouts", {}) or {})}


def presets():
    return {**PRESETS, **(db.get_setting("report_presets", {}) or {})}


def header(project_id, rows=None):
    """Production header: the user's own fields from the `report_header` setting + project name + date range of the shoot. Logos are FILES the user names
    (paths in the setting); a missing file is skipped, nothing is bundled."""
    h = {**HEADER_DEFAULT, **(db.get_setting("report_header", {}) or {})}
    p = db.one("SELECT * FROM project WHERE id=?", (project_id,))
    days = db.q("SELECT date FROM shoot_day WHERE project_id=? ORDER BY date", (project_id,))
    logos = []
    for lp in h.get("logos") or []:
        try:
            if os.path.isfile(lp) and os.path.getsize(lp) < 2_000_000:
                ext = os.path.splitext(lp)[1].lower().lstrip(".")
                logos.append("data:image/%s;base64,%s" % ("svg+xml" if ext == "svg" else ("jpeg" if ext in ("jpg", "jpeg") else "png"), base64.b64encode(open(lp, "rb").read()).decode()))
        except OSError:
            pass
    return {"production": h.get("production") or p["name"], "project": p["name"], "client": p.get("client"), "company": h.get("company"), "director": h.get("director"),
            "producer": h.get("producer"), "contact": h.get("contact"), "date_from": days[0]["date"] if days else None, "date_to": days[-1]["date"] if days else None, "logos": logos}


def _clip_info(job_id):
    """Every clip of a job with its record, verification state per copy and thumbs. One entry per file; takes are NOT merged here (a thumbnail report shows files)."""
    j = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    dests = db.q("SELECT role, state FROM job_dest WHERE job_id=? ORDER BY role", (job_id,))
    ver = {}
    for r in db.q("SELECT rel, role, state FROM job_file_dest WHERE job_id=?", (job_id,)):
        ver.setdefault(r["rel"], {})[r["role"]] = r["state"]
    out = []
    for c in db.q("SELECT f.rel AS rel, c.meta_json, c.thumb, f.size, f.src_hash FROM job_file f LEFT JOIN clip c ON c.job_id=f.job_id AND c.rel=f.rel WHERE f.job_id=? ORDER BY f.rel", (job_id,)):
        m = json.loads(c["meta_json"]) if c.get("meta_json") else {}
        t = m.get("technical") or {}
        tdir = os.path.dirname(c["thumb"]) if c.get("thumb") else None
        frames = []
        for x in m.get("thumbs") or []:
            pth = os.path.join(tdir, x["file"]) if tdir else None
            if pth and os.path.isfile(pth):
                frames.append({**x, "path": pth})
        v = ver.get(c["rel"], {})
        if not meta.is_media(c["rel"]):
            continue                                                  # sidecars (XML, THM, LRV ...) are in the card report, not here
        out.append({"rel": c["rel"], "name": os.path.basename(c["rel"]), "size": c["size"], "hash": c["src_hash"], "tech": t, "meta": m, "frames": frames, "ver": v,
                    "verified": bool(v) and all(s == "verified" for s in v.values()) and len(v) >= len([d for d in dests if d["state"] == "complete"]) > 0})
    return j, dests, out


def verification_rollup(clips, roles):
    n = len(clips)
    per = {r: sum(1 for c in clips if c["ver"].get(r) == "verified") for r in roles}
    allv = sum(1 for c in clips if c["verified"])
    return {"clips": n, "fully_verified": allv, "per_copy": per, "state": "all verified" if n and allv == n else ("%d of %d clips verified on every copy" % (allv, n))}


def method_text(algo, source_verified=None):
    return "%s checksum computed while reading the card; every copy re-read with the cache bypassed and compared; card re-read at the end (%s); ASC MHL written and checked" % (
        algo.upper(), {1: "matched", 0: "DIFFERED", None: "not performed"}[source_verified])


def summary(job_id, clips, roles):
    mins = sum(float(c["tech"].get("duration") or 0) for c in clips) / 60
    size = sum(c["size"] or 0 for c in clips)
    roll = verification_rollup(clips, roles)
    chk = [c["meta"].get("checks") or {} for c in clips]
    flags = sum(len(x.get("flags") or []) for x in chk)
    pred = [x["predicted"]["GB_min"] for x in chk if x.get("predicted") and x["predicted"].get("GB_min")]
    act = (size / 1e9 / mins) if mins else None
    j = db.one("SELECT algo, source_verified FROM job WHERE id=?", (job_id,)) or {}
    kv = [("Verification method", method_text(j.get("algo") or "xxh64", j.get("source_verified"))), ("Clips", len(clips)), ("Recorded time", "%d min %02d s" % (mins, round((mins % 1) * 60))), ("Data", reports._fmt_b(size)), ("Verification", roll["state"]),
          ("Verified per copy", ", ".join("Copy %s %d/%d" % (r, n, len(clips)) for r, n in roll["per_copy"].items())),
          ("Actual GB per recorded minute", "%.3f" % act if act else ""), ("Predicted GB per recorded minute", "%.3f" % (sum(pred) / len(pred)) if pred else "not in the library"),
          ("Settings differences (information)", flags)]
    return {"h": "Report Summary", "kv": kv}


def _tc(t):
    return t.get("timecode") or ""


COLS = {  # layout column name -> function(clip info, roles) -> text
    "Clip": lambda c, r: c["rel"], "Duration": lambda c, r: reports._dur(c["tech"].get("duration")), "TC in": lambda c, r: _tc(c["tech"]), "TC out": lambda c, r: c["tech"].get("tc_out") or "",
    "fps": lambda c, r: str(c["tech"].get("fps") or ""), "Codec": lambda c, r: c["tech"].get("codec") or "",
    "Res": lambda c, r: ("%sx%s" % (c["tech"].get("width"), c["tech"].get("height"))) if c["tech"].get("width") else "",
    "Camera": lambda c, r: (c["meta"].get("camera") or {}).get("label") or "", "Lens": lambda c, r: c["meta"].get("lens") or "", "Roll": lambda c, r: c["meta"].get("roll") or "",
    "Reel": lambda c, r: c["tech"].get("reel") or "", "Size": lambda c, r: reports._fmt_b(c["size"]), "Checksum": lambda c, r: c["hash"] or "",
    "GB/min": lambda c, r: str(c["tech"].get("gb_per_min") or ""),
    "Verified": lambda c, r: "verified on " + "+".join(r) if c["verified"] else ", ".join("%s: %s" % (k, v) for k, v in sorted(c["ver"].items())) or "-",
}


def _base(level, ref, project_id, title, subtitle, sections, flags=()):
    p = db.one("SELECT name FROM project WHERE id=?", (project_id,))
    return {"level": level, "ref": ref, "project": p["name"], "title": title, "subtitle": subtitle, "flags": list(flags), "sections": sections, "project_id": project_id,
            "header": header(project_id)}


def thumb_doc(job_id, mode=None):
    j, dests, clips = _clip_info(job_id)
    roles = [d["role"] for d in dests if d["state"] == "complete"]
    day = db.one("SELECT * FROM shoot_day WHERE id=?", (j["day_id"],))
    sec = [summary(job_id, clips, roles), {"h": "Thumbnails", "thumbs": [
        {"name": c["rel"], "frames": [{"kind": f["kind"], "frame": f["frame"], "path": f["path"], "sha256": f["sha256"]} for f in c["frames"]],
         "line": " · ".join(x for x in [reports._dur(c["tech"].get("duration")), _tc(c["tech"]), str(c["tech"].get("fps") or ""), c["tech"].get("codec") or "",
                                        (c["meta"].get("camera") or {}).get("label") or ""] if x),
         "verified": "verified" if c["verified"] else "NOT fully verified"} for c in clips]}]
    return _base("thumbs", "job%d" % job_id, j["project_id"], "Thumbnail report - %s" % (j.get("card_label") or j["source_name"]),
                 "D%02d %s · %s" % (day["n"], day["date"], j.get("card_label") or j["source_name"]), sec)


def clips_doc(job_id, layout="Standard"):
    j, dests, clips = _clip_info(job_id)
    roles = [d["role"] for d in dests if d["state"] == "complete"]
    cols = layouts().get(layout) or LAYOUTS["Standard"]
    day = db.one("SELECT * FROM shoot_day WHERE id=?", (j["day_id"],))
    rows = [[COLS.get(k, lambda c, r: "")(c, roles) for k in cols] for c in clips]
    blocks = [{"name": c["rel"], "frames": [{"kind": f["kind"], "frame": f["frame"], "path": f["path"], "sha256": f["sha256"]} for f in c["frames"]],
               "kv": [(k, COLS[k](c, roles)) for k in cols if k != "Clip"]} for c in clips]
    sec = [summary(job_id, clips, roles), {"h": "Layout: %s" % layout, "table": {"cols": cols, "rows": rows}}, {"h": "Clips", "clipblocks": blocks}]
    return _base("clips", "job%d-%s" % (job_id, layout.lower()), j["project_id"], "Clip report - %s" % (j.get("card_label") or j["source_name"]),
                 "D%02d %s · layout %s" % (day["n"], day["date"], layout), sec)


def volume_doc(job_id, role):
    j, dests, clips = _clip_info(job_id)
    d = next((x for x in db.q("SELECT d.*, dr.name drive_name, dr.capacity cap FROM job_dest d LEFT JOIN drive dr ON dr.id=d.drive_id WHERE d.job_id=? AND d.role=?", (job_id, role))), None)
    if not d:
        raise ValueError("no destination %s on job %s" % (role, job_id))
    free = None
    try:
        free = os.statvfs(d["root"]).f_bavail * os.statvfs(d["root"]).f_frsize if d.get("root") and os.path.isdir(d["root"]) else None
    except OSError:
        pass
    states = {c["rel"]: c["ver"].get(role, "-") for c in clips}
    sec = [{"h": "Volume", "kv": [("Volume", d.get("drive_name") or ""), ("Copy", role), ("State", d["state"]), ("Path", os.path.join(d.get("root") or "", d.get("rel_dir") or "")),
                                  ("Capacity", reports._fmt_b(d.get("cap"))), ("Free now", reports._fmt_b(free) if free is not None else "volume not connected"),
                                  ("Files verified", "%s of %s" % (sum(1 for s in states.values() if s == "verified"), len(states))), ("ASC MHL", os.path.basename(d.get("mhl_path") or "") or "-")]},
           {"h": "Files", "table": {"cols": ["File", "Size", "Checksum", "State"], "rows": [[c["rel"], reports._fmt_b(c["size"]), c["hash"] or "", states[c["rel"]]] for c in clips]}}]
    return _base("volume", "job%d-%s" % (job_id, role), j["project_id"], "Volume report - Copy %s" % role, "%s · job %d" % (d.get("drive_name") or role, job_id), sec)


def day_stats(day_id):
    """Shooting-day statistics section: cards, clips, minutes, GB per camera, predicted vs actual GB/min."""
    jobs = db.q("SELECT j.id, j.state, j.total_bytes, c.label cam FROM job j LEFT JOIN camera c ON c.id=j.camera_id WHERE j.day_id=? ORDER BY j.id", (day_id,))
    per = {}
    for j in jobs:
        for r in db.q("SELECT meta_json FROM clip WHERE job_id=?", (j["id"],)):
            m = json.loads(r["meta_json"] or "{}")
            t = m.get("technical") or {}
            d = per.setdefault(j["cam"] or "unassigned", {"cards": set(), "clips": 0, "sec": 0.0, "bytes": 0, "pred": []})
            d["cards"].add(j["id"]); d["clips"] += 1; d["sec"] += float(t.get("duration") or 0); d["bytes"] += m.get("size") or 0
            p = (m.get("checks") or {}).get("predicted")
            if p and p.get("GB_min"): d["pred"].append(p["GB_min"])
    rows = [[k, len(v["cards"]), v["clips"], "%.1f" % (v["sec"] / 60), "%.2f" % (v["bytes"] / 1e9), ("%.3f" % (v["bytes"] / 1e9 / (v["sec"] / 60))) if v["sec"] else "",
             ("%.3f" % (sum(v["pred"]) / len(v["pred"]))) if v["pred"] else ""] for k, v in sorted(per.items())]
    return {"h": "Shooting-day statistics", "table": {"cols": ["Camera", "Cards", "Clips", "Minutes", "GB", "Actual GB/min", "Predicted GB/min"], "rows": rows}}


# ---------- renderers for the two new section kinds ---------------------------------------------------------------------------------------------
def _img(path):
    return "data:image/jpeg;base64,%s" % base64.b64encode(open(path, "rb").read()).decode()


def render_html(doc):
    e = html.escape
    body = []
    hd = doc.get("header") or {}
    logos = "".join("<img class=logo alt='' src='%s'>" % e(l, quote=True) for l in hd.get("logos") or [])
    body.append("<header class=hd>%s<div><div class=brand>%s</div><div class=prod>%s</div><div class=sub>%s%s</div></div></header>" % (
        logos, e(hd.get("company") or ""), e(hd.get("production") or ""),
        e(" · ".join(x for x in [hd.get("client"), "%s to %s" % (hd["date_from"], hd["date_to"]) if hd.get("date_from") else None, ("Director " + hd["director"]) if hd.get("director") else None,
                                 ("Producer " + hd["producer"]) if hd.get("producer") else None, hd.get("contact")] if x)), ""))
    body.append("<h1>%s</h1><p class=sub>%s</p>" % (e(doc["title"]), e(doc["subtitle"])))
    for f in doc.get("flags") or []:
        body.append("<div class=flag>%s</div>" % e(f))
    for s in doc["sections"]:
        body.append("<h2>%s</h2>" % e(s["h"]))
        if s.get("kv"):
            body.append("<dl>" + "".join("<dt>%s</dt><dd>%s</dd>" % (e(str(k)), e(str(v if v is not None else ""))) for k, v in s["kv"]) + "</dl>")
        if s.get("table"):
            t = s["table"]
            body.append("<table><tr>%s</tr>%s</table>" % ("".join("<th>%s</th>" % e(c) for c in t["cols"]), "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % e(str(x if x is not None else "")) for x in r) for r in t["rows"])))
        if s.get("thumbs") is not None:
            body.append("<div class=tg>" + "".join("<figure class=tc><div class=fr>%s</div><figcaption><b>%s</b><br>%s<br><span class='%s'>%s</span></figcaption></figure>" % (
                "".join("<span><img alt='%s' src='%s'><small>%s</small></span>" % (e(f["kind"], quote=True), _img(f["path"]), e(f["kind"])) for f in t["frames"]) or "<span class=none>no frames</span>",
                e(t["name"]), e(t["line"]), "ok" if t["verified"] == "verified" else "bad", e(t["verified"])) for t in s["thumbs"]) + "</div>")
        if s.get("clipblocks") is not None:
            for b in s["clipblocks"]:
                body.append("<section class=cb><h3>%s</h3><div class=fr>%s</div><dl>%s</dl></section>" % (e(b["name"]), "".join("<span><img alt='%s' src='%s'><small>%s · frame %s</small></span>" % (
                    e(f["kind"], quote=True), _img(f["path"]), e(f["kind"]), f["frame"]) for f in b["frames"]), "".join("<dt>%s</dt><dd>%s</dd>" % (e(k), e(str(v))) for k, v in b["kv"])))
    body.append("<p class=foot>Issued %s by 2T5 DIT %s. Revision %s. A correction is a new revision; this file is not edited.</p>" % (time.strftime("%Y-%m-%d %H:%M"), VERSION, doc.get("rev", 1)))
    css = reports.CSS % reports.ACCENT + """
.hd{display:flex;gap:16px;align-items:center;border-bottom:2px solid var(--accent);padding-bottom:10px}.logo{height:42px}.prod{font-size:18px;font-weight:650}
.tg{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:14px}.tc{margin:0;border:1px solid var(--line);background:var(--surface);padding:8px;break-inside:avoid}
.fr{display:flex;gap:4px}.fr span{flex:1;min-width:0}.fr img{width:100%;display:block;border-radius:3px}.fr small{display:block;color:var(--muted);font-size:10.5px}
figcaption{font-size:12px;margin-top:6px}.ok{color:var(--ok)}.bad{color:var(--warn);font-weight:650}.cb{break-inside:avoid;margin:12px 0}.cb h3{margin:0 0 6px;font-size:14px}.none{color:var(--muted)}
@media print{body{background:#fff;padding:8mm}.tg{grid-template-columns:repeat(2,1fr)}}"""
    return ("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>%s</title><style>%s</style><main>%s</main>" % (
        e(doc["title"]), css, "".join(body))).encode()


def render_pdf(doc):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, KeepTogether
    st = getSampleStyleSheet()
    small = ParagraphStyle("s", parent=st["BodyText"], fontSize=7, leading=8.5)
    h2 = ParagraphStyle("h2", parent=st["Heading4"], textColor=colors.HexColor("#5f636c"), spaceBefore=10, fontSize=9)
    P = lambda t, s=small: Paragraph(html.escape(str(t if t is not None else "")), s)
    buf = io.BytesIO()
    d = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm, topMargin=10 * mm, bottomMargin=10 * mm, title=doc["title"], author="2T5 DIT")
    hd = doc.get("header") or {}
    fl = [Paragraph("<font color='%s'><b>%s</b></font> &nbsp; %s" % (reports.ACCENT, html.escape(hd.get("company") or ""), html.escape(hd.get("production") or "")), st["BodyText"]),
          P(" · ".join(x for x in [hd.get("client"), "%s to %s" % (hd["date_from"], hd["date_to"]) if hd.get("date_from") else None, hd.get("contact")] if x)),
          Paragraph(html.escape(doc["title"]), st["Title"]), Paragraph(html.escape(doc["subtitle"]), st["BodyText"])]
    ts = TableStyle([("GRID", (0, 0), (-1, -1), .25, colors.HexColor("#d6d3cc")), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#faf9f7")), ("VALIGN", (0, 0), (-1, -1), "TOP")])
    def frames(fr, w=62 * mm):
        cells = []
        for f in fr:
            try:
                cells.append(Image(f["path"], width=w, height=w * 9 / 16))
            except Exception:
                cells.append(P("no frame"))
        return Table([cells], hAlign="LEFT") if cells else P("no frames")
    for s in doc["sections"]:
        fl.append(Paragraph(html.escape(s["h"]).upper(), h2))
        if s.get("kv"):
            t = Table([[P(k), P(v)] for k, v in s["kv"]], colWidths=[55 * mm, 200 * mm]); t.setStyle(ts); fl.append(t)
        if s.get("table"):
            tb = s["table"]; t = Table([[P(c) for c in tb["cols"]]] + [[P(x) for x in r] for r in tb["rows"]], repeatRows=1); t.setStyle(ts); fl.append(t)
        for t in s.get("thumbs") or []:
            fl.append(KeepTogether([P("%s   %s   [%s]" % (t["name"], t["line"], t["verified"]), ParagraphStyle("b", parent=small, fontSize=8, fontName="Helvetica-Bold")), frames(t["frames"], 56 * mm), Spacer(1, 4)]))
        for b in s.get("clipblocks") or []:
            kv = Table([[P(k), P(v)] for k, v in b["kv"]], colWidths=[40 * mm, 90 * mm]); kv.setStyle(ts)
            fl.append(KeepTogether([P(b["name"], ParagraphStyle("b", parent=small, fontSize=9, fontName="Helvetica-Bold")), frames(b["frames"], 56 * mm), kv, Spacer(1, 6)]))
    fl.append(P("Issued %s by 2T5 DIT %s. Revision %s. A correction is a new revision." % (time.strftime("%Y-%m-%d %H:%M"), VERSION, doc.get("rev", 1))))
    d.build(fl)
    return buf.getvalue()


def _use_renderers():
    """Teach reports.issue() the new section kinds: its renderers are looked up in reports.RENDER; docs of the new levels use ours."""
    base = dict(reports.RENDER)
    def pick(fmt):
        def f(doc):
            if doc.get("level") in ("thumbs", "clips", "volume"):
                if fmt == "html": return render_html(doc)
                if fmt == "pdf": return render_pdf(doc)
            return base[fmt](doc)
        return f
    for fmt in ("html", "pdf", "csv", "json"):
        reports.RENDER[fmt] = pick(fmt)


_use_renderers()


def build_for_job(job_id, preset="Auto per card"):
    """The automatic report set for a finished card, from a preset. Best effort at the caller; every file is a new revision, never an overwrite."""
    pr = presets().get(preset) or PRESETS["Auto per card"]
    j = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    made = []
    if "thumbs" in pr["kinds"]:
        made.append(reports.issue(thumb_doc(job_id), reports._roots_for_job(job_id)))
    if "clips" in pr["kinds"]:
        made.append(reports.issue(clips_doc(job_id, pr.get("layout", "Standard")), reports._roots_for_job(job_id)))
    if "volume" in pr["kinds"]:
        for d in db.q("SELECT role FROM job_dest WHERE job_id=? AND state='complete'", (job_id,)):
            made.append(reports.issue(volume_doc(job_id, d["role"]), reports._roots_for_job(job_id)))
    return made
