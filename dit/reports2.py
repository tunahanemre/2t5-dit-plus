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
from . import config, db, reports, expect, takes, meta, categories, columns, slate, brand, VERSION

LAYOUTS = columns.LAYOUTS
PRESETS = {
    "Auto per card": {"kinds": ["card", "thumbs", "clips"], "layout": "Standard", "thumb_mode": "fpl", "formats": ["html", "pdf"]},
    "Thumbnails only": {"kinds": ["thumbs"], "layout": "Standard", "thumb_mode": "fpl", "formats": ["html", "pdf"]},
    "Post handover": {"kinds": ["clips", "volume"], "layout": "Post", "thumb_mode": "p105090", "formats": ["html", "pdf", "csv"]},
}
HEADER_DEFAULT = {"production": "", "company": os.environ.get("DIT_REPORT_COMPANY", ""), "director": "", "producer": "", "contact": "", "logos": [], "roles": {}}
# Production Info box: eleven roles, in two columns (crew on the left, production on the right). Key = stored name in report_header["roles"].
ROLES = [("director", "Director"), ("cinematographer", "Cinematographer"), ("camera_assistant", "Camera Assistant"), ("second_camera_assistant", "2nd Camera Assistant"),
         ("dit", "DIT"), ("data_manager", "Data Manager"), ("producer", "Producer"), ("location", "Location"), ("sound_mixer", "Sound Mixer"),
         ("script_supervisor", "Script Supervisor"), ("copyright", "Copyright")]


def production_info(hd):
    """The 11 roles as (label, value) in box order. Older headers kept `director` and `producer` as top-level keys: they still fill their role."""
    roles = dict(hd.get("roles") or {})
    for k in ("director", "producer"):
        if not roles.get(k) and hd.get(k):
            roles[k] = hd[k]
    return [(label, roles.get(k) or "") for k, label in ROLES]



def layouts():
    return {**LAYOUTS, **(db.get_setting("report_layouts", {}) or {})}


def presets():
    return {**PRESETS, **(db.get_setting("report_presets", {}) or {})}


def apply_project_details(h, p):
    """The project's own fields (Project -> Details & Reports defaults) win over the Mac-wide report header: company, director, producer and the crew roles DOP, 1st AC, DIT and the location fill the
    Production Info box and the header line of every report, plus any per-project report defaults (contact and extra roles). A blank project field leaves the Mac-wide value alone."""
    try:
        pd = json.loads((p or {}).get("details_json") or "{}")
    except ValueError:
        pd = {}
    rd = pd.get("report") or {}
    roles = dict(h.get("roles") or {})
    for k, v in (rd.get("roles") or {}).items():
        if v:
            roles[k] = v
    for src, role in (("director", "director"), ("dop", "cinematographer"), ("first_ac", "camera_assistant"), ("dit", "dit"), ("producer", "producer"), ("location", "location")):
        if pd.get(src):
            roles[role] = pd[src]
    out = {**h, "roles": roles}
    if rd.get("contact"):
        out["contact"] = rd["contact"]
    for k in ("company", "director", "producer"):
        if pd.get(k):
            out[k] = pd[k]
    return out


def preset_for_project(project_id):
    """Return the per-project automatic card report preset when set, else the Mac-wide `report_preset` setting."""
    p = db.one("SELECT details_json FROM project WHERE id=?", (project_id,)) if project_id else None
    try:
        rd = (json.loads((p or {}).get("details_json") or "{}") or {}).get("report") or {}
    except ValueError:
        rd = {}
    pr = rd.get("preset") or ""
    return pr if pr and pr in presets() else db.get_setting("report_preset", "Auto per card")


def layout_for_project(project_id, fallback="Standard"):
    """Return the per-project default clip-report layout when set, else `fallback`."""
    p = db.one("SELECT details_json FROM project WHERE id=?", (project_id,)) if project_id else None
    try:
        rd = (json.loads((p or {}).get("details_json") or "{}") or {}).get("report") or {}
    except ValueError:
        rd = {}
    ly = rd.get("layout") or ""
    return ly if ly and ly in layouts() else fallback


def header(project_id, rows=None):
    """Production header: the user's own fields from the `report_header` setting + project name + date range of the shoot. Logos are FILES the user names
    (paths in the setting); a missing file is skipped, nothing is bundled."""
    h = {**HEADER_DEFAULT, **(db.get_setting("report_header", {}) or {})}
    p = db.one("SELECT * FROM project WHERE id=?", (project_id,))
    h = apply_project_details(h, p)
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
            "producer": h.get("producer"), "contact": h.get("contact"), "roles": production_info(h), "date_from": days[0]["date"] if days else None, "date_to": days[-1]["date"] if days else None, "logos": logos}


def _job_files(job_id, opts=None):
    """EVERY file of the job (media, sidecars, documents, transcodes) with its probed technical data when it has any: the basis of the summary by category."""
    opts = opts or {}
    out = []
    for f in db.q("SELECT f.rel, f.size, c.meta_json FROM job_file f LEFT JOIN clip c ON c.job_id=f.job_id AND c.rel=f.rel WHERE f.job_id=? ORDER BY f.rel", (job_id,)):
        t = (json.loads(f["meta_json"]).get("technical") if f.get("meta_json") else None) or {}
        k = categories.category(f["rel"], t)
        if (opts.get("ignore_audio") and k == "audio") or (opts.get("ignore_sidecars") and k in ("sidecar", "document")):
            continue
        out.append({"rel": f["rel"], "size": f["size"], "tech": t})
    return out


def _clip_info(job_id, opts=None):
    """Every clip of a job with its record, verification state per copy and thumbs. One entry per file; takes are NOT merged here (a thumbnail report shows files)."""
    j = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    dests = db.q("SELECT role, state FROM job_dest WHERE job_id=? ORDER BY role", (job_id,))
    ver = {}
    for r in db.q("SELECT rel, role, state FROM job_file_dest WHERE job_id=?", (job_id,)):
        ver.setdefault(r["rel"], {})[r["role"]] = r["state"]
    out = []
    try:
        from . import avsync
        lidx = avsync.link_index()
    except Exception:
        lidx = {"video": {}, "sound": {}}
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
        only = (opts or {}).get("only")                              # export of chosen clips: {job_id: {rel, ...}}
        if only is not None and c["rel"] not in (only.get(job_id) or ()):
            continue
        if (opts or {}).get("only_sound") and not m.get("sound"):
            continue                                                  # the Sound log lists sound files only
        if (opts or {}).get("ignore_audio") and categories.is_audio_clip(t, c["rel"]):
            continue                                                  # "ignore audio clips": sound files stay out of the clip and thumbnail reports
        out.append({"rel": c["rel"], "job_id": job_id, "link": (lidx["sound"] if m.get("sound") else lidx["video"]).get((job_id, c["rel"])), "name": os.path.basename(c["rel"]), "size": c["size"], "hash": c["src_hash"], "tech": t, "meta": m, "frames": frames, "ver": v,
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


def summary(job_id, clips, roles, opts=None):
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
          ("Actual GB per recorded minute", "%.3f" % act if act else ""), ("Predicted GB per recorded minute", "%.3f" % (sum(pred) / len(pred)) if pred else "no prediction (%s is not in the data-rate library, or the project has no expected format; the actual figure above is measured from the clips)" % (next((c["tech"].get("camera") for c in clips if c["tech"].get("camera")), None) or "this camera")),
          ("Settings differences (information)", flags)]
    try:
        from . import safetyreport
        kv += safetyreport.kv_rows(job_id)
    except Exception:
        pass
    rows, _ = categories.summary_rows(_job_files(job_id, opts), hide_empty=bool((opts or {}).get("hide_empty")))
    return {"h": "Report Summary", "kv": kv, "table": {"cols": ["Files", "Clips", "Duration", "Size"], "rows": rows}}


COLS = columns.COLS            # layout column name -> function(clip info, roles) -> text; the registry lives in columns.py


def _base(level, ref, project_id, title, subtitle, sections, flags=(), opts=None):
    """opts["production_info"]: a Production Info box after the summary. Not given: it appears by itself once any role is filled in Setup; an explicit false switches it off."""
    p = db.one("SELECT name FROM project WHERE id=?", (project_id,))
    hd = header(project_id)
    sections = list(sections)
    pi = (opts or {}).get("production_info")
    if pi or (pi is None and any(v for _, v in (hd.get("roles") or []))):
        sections.insert(1 if sections and sections[0].get("h") == "Report Summary" else 0, {"h": "Production Info", "kv": hd["roles"]})
    return {"level": level, "ref": ref, "project": p["name"], "title": title, "subtitle": subtitle, "flags": list(flags), "sections": sections, "project_id": project_id,
            "header": hd}


def thumb_doc(job_id, mode=None, opts=None):
    j, dests, clips = _clip_info(job_id, opts)
    roles = [d["role"] for d in dests if d["state"] == "complete"]
    day = db.one("SELECT * FROM shoot_day WHERE id=?", (j["day_id"],))
    card_cols = layouts().get((opts or {}).get("card_layout")) if (opts or {}).get("card_layout") else None      # key/value card per clip, e.g. "Thumbnail Report"
    sec = [summary(job_id, clips, roles, opts), {"h": "Thumbnails", "thumbs": [
        {"name": c["rel"], "frames": [{"kind": f["kind"], "frame": f["frame"], "path": f["path"], "sha256": f["sha256"]} for f in c["frames"]],
         "line": " · ".join(x for x in [reports._dur(c["tech"].get("duration")), c["tech"].get("timecode") or "", str(c["tech"].get("fps") or ""), c["tech"].get("codec") or "",
                                        (c["meta"].get("camera") or {}).get("label") or ""] if x),
         "verified": "verified" if c["verified"] else "NOT fully verified",
         **({"kv": [(k, COLS[k](c, roles)) for k in card_cols if k in COLS], "flag": bool(slate.get(c["meta"], "flag", False))} if card_cols else {})} for c in clips]}]
    try:
        from . import locate_report
        sec.extend(locate_report.job_sections(job_id))
    except Exception:
        pass
    return _base("thumbs", "job%d" % job_id, j["project_id"], "Thumbnail report - %s" % (j.get("card_label") or j["source_name"]),
                 "D%02d %s · %s" % (day["n"], day["date"], j.get("card_label") or j["source_name"]), sec, opts=opts)


def clips_doc(job_id, layout="Standard", opts=None):
    j, dests, clips = _clip_info(job_id, opts)
    roles = [d["role"] for d in dests if d["state"] == "complete"]
    cols = layouts().get(layout) or LAYOUTS["Standard"]
    layout_cols = list(cols)
    day = db.one("SELECT * FROM shoot_day WHERE id=?", (j["day_id"],))
    rows = [[COLS.get(k, lambda c, r: "")(c, roles) for k in cols] for c in clips]
    imgcols = 0
    n_th = int((opts or {}).get("thumb_cols") or 0)
    if n_th in (1, 3):                                   # 1 = the poster frame; 3 = first / custom (poster) / last. A missing frame file prints the offline placeholder.
        want = [("poster", "p50")] if n_th == 1 else [("first", "p10"), ("poster", "p50"), ("last", "p90")]
        heads = ["Frame"] if n_th == 1 else ["First frame", "Custom frame", "Last frame"]
        for i, c in enumerate(clips):
            cells = [{"img": next((f["path"] for f in c["frames"] if f["kind"] in w_), None)} for w_ in want]
            rows[i] = cells + rows[i]
        cols = heads + cols
        imgcols = n_th
    blocks = [{"name": c["rel"], "frames": [{"kind": f["kind"], "frame": f["frame"], "path": f["path"], "sha256": f["sha256"]} for f in c["frames"]],
               "kv": [(k, COLS[k](c, roles)) for k in layout_cols if k != "Clip" and k in COLS]} for c in clips]
    sec = [summary(job_id, clips, roles, opts), {"h": "Layout: %s" % layout, "table": {"cols": cols, "rows": rows, "imgcols": imgcols}}, {"h": "Clips", "clipblocks": blocks}]
    try:
        from . import locate_report
        sec.extend(locate_report.job_sections(job_id))
    except Exception:
        pass
    return _base("clips", "job%d-%s" % (job_id, layout.lower()), j["project_id"], "Clip report - %s" % (j.get("card_label") or j["source_name"]),
                 "D%02d %s · layout %s" % (day["n"], day["date"], layout), sec, opts=opts)


def _tree(files, root_name):
    """Folder tree from relative paths: {name, size, files, children[], file entries}. Sizes roll up."""
    root = {"name": root_name, "size": 0, "kids": {}, "file": None}
    for f in files:
        node_ = root
        parts = f["rel"].split("/")
        node_["size"] += f["size"] or 0
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            kid = node_["kids"].setdefault(part, {"name": part, "size": 0, "kids": {}, "file": None})
            kid["size"] += f["size"] or 0
            if last:
                kid["file"] = f
            node_ = kid
    def fin(n):
        return {"name": n["name"], "size": n["size"], "file": n["file"], "kids": [fin(k) for k in sorted(n["kids"].values(), key=lambda k: (k["file"] is not None, k["name"].lower()))]}
    return fin(root)


def volume_doc(job_id, role, opts=None):
    """What one volume holds for a job: the card ("source") or a copy (A, B, D). Folder tree with sizes, 'X of Y used', source path per file, hash types."""
    opts = opts or {}
    j = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    _, dests, clips = _clip_info(job_id, opts)
    files = _job_files(job_id, opts)
    ver = {(r["rel"], r["role"]): r for r in db.q("SELECT rel, role, state, hash FROM job_file_dest WHERE job_id=?", (job_id,))}
    shash = {r["rel"]: r["src_hash"] for r in db.q("SELECT rel, src_hash FROM job_file WHERE job_id=?", (job_id,))}
    meta_by = {c["rel"]: c["meta"] for c in clips}
    algo = (j.get("algo") or "xxh64")
    types = [t.lower() for t in (opts.get("hashes") or [algo])]
    free = cap = None
    if role == "source":
        d = {"drive_name": j.get("source_name"), "root": j.get("source_path"), "rel_dir": "", "state": "source", "mhl_path": None, "cap": None}
    else:
        d = next((x for x in db.q("SELECT d.*, dr.name drive_name, dr.capacity cap FROM job_dest d LEFT JOIN drive dr ON dr.id=d.drive_id WHERE d.job_id=? AND d.role=?", (job_id, role))), None)
        if not d:
            raise ValueError("no destination %s on job %s" % (role, job_id))
    try:
        if d.get("root") and os.path.isdir(d["root"]):
            st = os.statvfs(d["root"]); free = st.f_bavail * st.f_frsize; cap = st.f_blocks * st.f_frsize
    except OSError:
        pass
    cap = cap or d.get("cap")
    states = {c["rel"]: c["ver"].get(role, "-") for c in clips}
    ents = []
    for f in files:
        rel = f["rel"]
        v = ver.get((rel, role))
        h = {t: ((shash.get(rel) if role == "source" else (v or {}).get("hash") or shash.get(rel)) if t == algo else None) for t in types}
        src = (meta_by.get(rel) or {}).get("source_path") or ("%s/%s" % (j.get("source_path") or "", rel))
        ents.append({"rel": rel, "size": f["size"], "source": src, "hashes": h, "state": "source" if role == "source" else (v or {}).get("state", "-")})
    used = ("%s of %s used" % (reports._fmt_b(cap - free), reports._fmt_b(cap))) if (cap and free is not None) else "volume not connected: %s written by this job" % reports._fmt_b(sum(e["size"] or 0 for e in ents))
    kv = [("Volume", d.get("drive_name") or ""), ("Copy", "card (source)" if role == "source" else role), ("State", d["state"]), ("Path", os.path.join(d.get("root") or "", d.get("rel_dir") or "")),
          ("Capacity", reports._fmt_b(cap)), ("Used", used), ("Free now", reports._fmt_b(free) if free is not None else "volume not connected"),
          ("Files verified", "%s of %s" % (sum(1 for s_ in states.values() if s_ == "verified"), len(states))), ("ASC MHL", os.path.basename(d.get("mhl_path") or "") or "-"),
          ("Hash types", ", ".join(t + ("" if t == algo else " (not recorded for this job)") for t in types))]
    sec = [{"h": "Volume", "kv": kv},
           {"h": "Files", "table": {"cols": ["File", "Size", "Checksum", "State"], "rows": [[c["rel"], reports._fmt_b(c["size"]), c["hash"] or "", states[c["rel"]]] for c in clips]}},
           {"h": "Folder tree", "tree": _tree(ents, j.get("source_name") or "volume"), "hash_types": types}]
    return _base("volume", "job%d-%s" % (job_id, role), j["project_id"], "Volume report - %s" % ("card" if role == "source" else "Copy " + role), "%s · job %d" % (d.get("drive_name") or role, job_id), sec, opts=opts)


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
OFFLINE_SVG = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 160 90' role='img' aria-label='media offline'><rect width='160' height='90' fill='#d9d7d2'/>"
               "<text x='80' y='50' font-size='11' text-anchor='middle' fill='#5f636c' font-family='sans-serif'>media offline</text></svg>")


def _img(path):
    try:
        return "data:image/jpeg;base64,%s" % base64.b64encode(open(path, "rb").read()).decode()
    except OSError:                                      # the frame went away between building and rendering: the offline placeholder, never a failed report
        return "data:image/svg+xml;base64,%s" % base64.b64encode(OFFLINE_SVG.encode()).decode()


def _cell_html(x):
    if isinstance(x, dict):                              # an image cell: the frame, or the placeholder when the file is gone
        p = x.get("img")
        return "<td class=ic>%s</td>" % (("<img alt='' src='%s'>" % _img(p)) if p and os.path.isfile(p) else OFFLINE_SVG)
    return "<td>%s</td>" % html.escape(str(x if x is not None else ""))


def render_html(doc):
    e = html.escape
    body = [brand.header_html()]                         # BRAND: 2T5 logo above the production header (dit/brand.py)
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
        for p in s.get("paras") or []:
            if p: body.append("<p>%s</p>" % e(str(p)))
        if s.get("links"):
            lks = [("<a href='%s'>%s %s</a>" % (e(str(lk["href"]), quote=True), e(str(lk["label"])), e(str(lk["count"])))) if lk.get("href")
                   else ("%s %s" % (e(str(lk["label"])), e(str(lk["count"])))) for lk in s["links"]]
            body.append("<p class=obj-idx><b>Clips with:</b> " + " · ".join(lks) + "</p>")
        if s.get("kv"):
            body.append("<dl>" + "".join("<dt>%s</dt><dd>%s</dd>" % (e(str(k)), e(str(v if v is not None else ""))) for k, v in s["kv"]) + "</dl>")
        if s.get("table"):
            t = s["table"]
            body.append("<table><tr>%s</tr>%s</table>" % ("".join("<th>%s</th>" % e(c) for c in t["cols"]), "".join("<tr>%s</tr>" % "".join(_cell_html(x) for x in r) for r in t["rows"])))
        if s.get("thumbs") is not None:
            body.append("<div class=tg>" + "".join("<figure class=tc><div class=fr>%s</div><figcaption><b>%s</b><br>%s<br><span class='%s'>%s</span></figcaption>%s</figure>" % (
                "".join("<span><img alt='%s' src='%s'><small>%s</small></span>" % (e(f["kind"], quote=True), _img(f["path"]), e(f["kind"])) for f in t["frames"]) or "<span class=none>no frames</span>",
                e(t["name"]), e(t["line"]), "ok" if t["verified"] == "verified" else "bad", e(t["verified"]),
                ("<dl class=card>%s</dl>" % "".join("<dt>%s</dt><dd>%s</dd>" % (e(k), e(str(v))) for k, v in t["kv"])) if t.get("kv") else "") for t in s["thumbs"]) + "</div>")
        if s.get("tree") is not None:
            def _t(n, types):
                f = n["file"]
                if f:
                    hs = "".join("<span class=mono> %s %s</span>" % (e(k), e(v or "-")) for k, v in f["hashes"].items())
                    return "<li><b>%s</b> <small>%s</small><div class=src>Source: %s%s</div></li>" % (e(n["name"]), e(reports._fmt_b(n["size"])), e(f["source"]), hs)
                return "<li><details open><summary><b>%s</b> <small>%s</small></summary><ul>%s</ul></details></li>" % (e(n["name"]), e(reports._fmt_b(n["size"])), "".join(_t(k, types) for k in n["kids"]))
            body.append("<ul class=tree>%s</ul>" % _t(s["tree"], s.get("hash_types")))
        if s.get("gallery") is not None:
            body.append("<div class=gal>" + "".join("<figure class=gt>%s<figcaption>%s</figcaption></figure>" % (
                ("<img alt='' src='%s'>" % _img(t["path"])) if t.get("path") and os.path.isfile(t["path"]) else OFFLINE_SVG, e(t["name"])) for t in s["gallery"]) + "</div>")
        if s.get("stats") is not None:
            body.append("<table class=st><tr><th></th><th>Clips</th><th>Duration</th><th>Size</th><th class=barc></th></tr>%s</table>" % "".join(
                "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class=barc>%s</td></tr>" % (e(r["label"]), r["clips"], e(reports._dur(r["sec"]) if r["sec"] else ""), e(reports._fmt_b(r["bytes"])),
                    ("<div class=bar><i style='width:%s%%'></i></div><small>%s%%</small>" % (r["pct"], r["pct"])) if r.get("pct") is not None else "") for r in s["stats"]))
        if s.get("clipblocks") is not None:
            for b in s["clipblocks"]:
                body.append("<section class=cb><h3>%s</h3><div class=fr>%s</div><dl>%s</dl></section>" % (e(b["name"]), "".join("<span><img alt='%s' src='%s'><small>%s · frame %s</small></span>" % (
                    e(f["kind"], quote=True), _img(f["path"]), e(f["kind"]), f["frame"]) for f in b["frames"]), "".join("<dt>%s</dt><dd>%s</dd>" % (e(k), e(str(v))) for k, v in b["kv"])))
    body.append("<p class=foot>Issued %s by 2T5 DIT+ %s. Revision %s. A correction is a new revision; this file is not edited.</p>%s" % (time.strftime("%Y-%m-%d %H:%M"), VERSION, doc.get("rev", 1), brand.footer_html()))
    css = reports.CSS % reports.ACCENT + brand.CSS + """
.hd{display:flex;gap:16px;align-items:center;border-bottom:2px solid var(--accent);padding-bottom:10px}.logo{height:42px}.prod{font-size:18px;font-weight:650}
.tg{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:14px}.tc{margin:0;border:1px solid var(--line);background:var(--surface);padding:8px;break-inside:avoid}
.fr{display:flex;gap:4px}.fr span{flex:1;min-width:0}.fr img{width:100%;display:block;border-radius:3px}.fr small{display:block;color:var(--muted);font-size:10.5px}
figcaption{font-size:12px;margin-top:6px}.ok{color:var(--ok)}.bad{color:var(--warn);font-weight:650}.cb{break-inside:avoid;margin:12px 0}.cb h3{margin:0 0 6px;font-size:14px}.none{color:var(--muted)}
ul.tree{list-style:none;padding-left:14px;font-size:12.5px}ul.tree ul{list-style:none;padding-left:16px;border-left:1px solid var(--line)}.src{color:var(--muted);font-size:11px;overflow-wrap:anywhere}.mono{font-family:ui-monospace,Menlo,monospace;font-size:11px}
dl.card{grid-template-columns:42% 1fr;font-size:11.5px;margin-top:6px}dl.card dt,dl.card dd{padding:2px 6px}td.ic{width:96px;padding:2px}td.ic img,td.ic svg{width:96px;display:block}.gal{display:flex;flex-wrap:wrap;gap:10px}.gt{margin:0;width:200px;break-inside:avoid}.gt img,.gt svg{width:100%;display:block;border-radius:3px}.gt figcaption{font-size:11px;text-align:center;overflow-wrap:anywhere}
.barc{width:34%}.bar{display:inline-block;width:70%;height:9px;background:var(--line);border-radius:2px;vertical-align:middle}.bar i{display:block;height:100%;background:var(--accent);border-radius:2px}.barc small{margin-left:6px;color:var(--muted)}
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
    d = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm, topMargin=10 * mm, bottomMargin=15 * mm, title=doc["title"], author="2T5 DIT+")
    hd = doc.get("header") or {}
    fl = [brand.pdf_header(), Spacer(1, 4), Paragraph("<font color='%s'><b>%s</b></font> &nbsp; %s" % (reports.ACCENT, html.escape(hd.get("company") or ""), html.escape(hd.get("production") or "")), st["BodyText"]),
          P(" · ".join(x for x in [hd.get("client"), "%s to %s" % (hd["date_from"], hd["date_to"]) if hd.get("date_from") else None, hd.get("contact")] if x)),
          Paragraph(html.escape(doc["title"]), st["Title"]), Paragraph(html.escape(doc["subtitle"]), st["BodyText"])]
    ts = TableStyle([("GRID", (0, 0), (-1, -1), .25, colors.HexColor("#d6d3cc")), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#faf9f7")), ("VALIGN", (0, 0), (-1, -1), "TOP")])
    def _kvt(kv):
        k = Table([[P(a), P(b)] for a, b in kv], colWidths=[40 * mm, 90 * mm]); k.setStyle(ts); return k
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
        for p in s.get("paras") or []:
            if p: fl.append(P(p))
        if s.get("links"):
            fl.append(P("Clips with: " + " · ".join("%s %s" % (lk["label"], lk["count"]) for lk in s["links"])))
        if s.get("kv"):
            t = Table([[P(k), P(v)] for k, v in s["kv"]], colWidths=[55 * mm, 200 * mm]); t.setStyle(ts); fl.append(t)
        if s.get("table"):
            tb = s["table"]
            def _pc(x):
                if isinstance(x, dict):
                    try:
                        return Image(x["img"], width=24 * mm, height=13.5 * mm) if x.get("img") and os.path.isfile(x["img"]) else P("media offline")
                    except Exception:
                        return P("media offline")
                return P(x)
            t = Table([[P(c) for c in tb["cols"]]] + [[_pc(x) for x in r] for r in tb["rows"]], repeatRows=1); t.setStyle(ts); fl.append(t)
        if s.get("tree") is not None:
            def _flat(n, depth, out):
                f = n["file"]
                out.append(Paragraph("&nbsp;" * 4 * depth + "<b>%s</b> %s%s" % (html.escape(n["name"]), reports._fmt_b(n["size"]), ("  Source: " + html.escape(f["source"]) + "".join("  %s %s" % (k, html.escape(v or "-")) for k, v in f["hashes"].items())) if f else ""), small))
                for k in n["kids"]:
                    _flat(k, depth + 1, out)
            rows_ = []
            _flat(s["tree"], 0, rows_)
            fl.extend(rows_)
        if s.get("gallery") is not None:
            cells = []
            for t in s["gallery"]:
                try:
                    im = Image(t["path"], width=44 * mm, height=44 * mm * 9 / 16) if t.get("path") and os.path.isfile(t["path"]) else P("media offline")
                except Exception:
                    im = P("media offline")
                cells.append([im, P(t["name"])])
            per = 6
            rows = [[Table([[c[0]], [c[1]]], colWidths=[46 * mm]) for c in cells[i:i + per]] for i in range(0, len(cells), per)]
            if rows:
                tt = Table(rows, hAlign="LEFT"); fl.append(tt)
        if s.get("stats") is not None:
            from reportlab.graphics.shapes import Drawing, Rect
            data = [[P(""), P("Clips"), P("Duration"), P("Size"), P("")]]
            for r in s["stats"]:
                bar = ""
                if r.get("pct") is not None:
                    bar = Drawing(60 * mm, 3 * mm); bar.add(Rect(0, 0, 40 * mm, 3 * mm, fillColor=colors.HexColor("#e5e3de"), strokeColor=None)); bar.add(Rect(0, 0, 40 * mm * r["pct"] / 100.0, 3 * mm, fillColor=colors.HexColor(reports.ACCENT), strokeColor=None))
                data.append([P(r["label"]), P(r["clips"]), P(reports._dur(r["sec"]) if r["sec"] else ""), P(reports._fmt_b(r["bytes"])), bar])
            t = Table(data, colWidths=[60 * mm, 20 * mm, 30 * mm, 30 * mm, 60 * mm]); t.setStyle(ts); fl.append(t)
        for t in s.get("thumbs") or []:
            fl.append(KeepTogether([P("%s   %s   [%s]" % (t["name"], t["line"], t["verified"]), ParagraphStyle("b", parent=small, fontSize=8, fontName="Helvetica-Bold")), frames(t["frames"], 56 * mm)] + ([_kvt(t["kv"])] if t.get("kv") else []) + [Spacer(1, 4)]))
        for b in s.get("clipblocks") or []:
            kv = Table([[P(k), P(v)] for k, v in b["kv"]], colWidths=[40 * mm, 90 * mm]); kv.setStyle(ts)
            fl.append(KeepTogether([P(b["name"], ParagraphStyle("b", parent=small, fontSize=9, fontName="Helvetica-Bold")), frames(b["frames"], 56 * mm), kv, Spacer(1, 6)]))
    fl.append(P("Issued %s by 2T5 DIT+ %s. Revision %s. A correction is a new revision." % (time.strftime("%Y-%m-%d %H:%M"), VERSION, doc.get("rev", 1))))
    d.build(fl, onFirstPage=brand.pdf_footer, onLaterPages=brand.pdf_footer)   # BRAND: "Made with 2T5 DIT+ · 2T5 Film" on every page
    return buf.getvalue()


def _use_renderers():
    """Teach reports.issue() the new section kinds: its renderers are looked up in reports.RENDER; docs of the new levels use ours."""
    base = dict(reports.RENDER)
    def pick(fmt):
        def f(doc):
            if doc.get("level") in ("thumbs", "clips", "volume", "contact", "shootday"):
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
    ly = layout_for_project(j["project_id"], pr.get("layout", "Standard")) if j else pr.get("layout", "Standard")
    made = []
    if "thumbs" in pr["kinds"]:
        made.append(reports.issue(thumb_doc(job_id), reports._roots_for_job(job_id)))
    if "clips" in pr["kinds"]:
        made.append(reports.issue(clips_doc(job_id, ly), reports._roots_for_job(job_id)))
    if "contact" in pr["kinds"]:
        from . import reports3
        made.append(reports.issue(reports3.contact_doc(job_id), reports._roots_for_job(job_id)))
    if "volume" in pr["kinds"]:
        for d in db.q("SELECT role FROM job_dest WHERE job_id=? AND state='complete'", (job_id,)):
            made.append(reports.issue(volume_doc(job_id, d["role"]), reports._roots_for_job(job_id)))
    return made
