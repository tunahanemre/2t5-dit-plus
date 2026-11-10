"""Reports: per clip, card (one offload), shooting day and project, as HTML (one self-contained file), PDF, CSV and JSON,
plus ALE and the Resolve handover folder. A report, once issued, is fixed: a correction is a new revision (_rN); an old
revision file is never overwritten. Reports also go to _REPORTS/ on every complete copy drive."""
from __future__ import annotations
import base64, csv, hashlib, html, io, json, os, time
from . import config, db, guard, ident, audit, takes, node, brand, VERSION

ACCENT = "#2a56d4"
THUMB_CAP_HTML = 150     # the card report embeds a picture for the first N clips only (file size); a note says so when more exist
THUMB_CAP_PDF = 80


def _fmt_b(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or u == "TB":
            return ("%.0f %s" % (n, u)) if u == "B" else ("%.2f %s" % (n, u))
        n /= 1000


def _dur(sec):
    if sec in (None, ""): return ""
    sec = float(sec); return "%d:%02d:%04.1f" % (sec // 3600, (sec // 60) % 60, sec % 60)


def _safe(s):
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in str(s))


# ---------- document models -------------------------------------------------
def _card_doc(job_id):
    j = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    proj = db.one("SELECT * FROM project WHERE id=?", (j["project_id"],))
    day = db.one("SELECT * FROM shoot_day WHERE id=?", (j["day_id"],))
    cam = db.one("SELECT * FROM camera WHERE id=?", (j["camera_id"],)) if j.get("camera_id") else None
    card = db.one("SELECT * FROM card WHERE id=?", (j["card_id"],)) if j.get("card_id") else None
    gcam = db.one("SELECT * FROM gear WHERE uid=?", (cam["gear_uid"],)) if cam and cam.get("gear_uid") else None
    gcard = db.one("SELECT * FROM gear WHERE uid=?", (card["gear_uid"],)) if card and card.get("gear_uid") else None
    lenses = [g["name"] + (" (" + g["code"] + ")" if g.get("code") else "") for g in db.q("SELECT g.* FROM camera_lens l JOIN gear g ON g.uid=l.gear_uid WHERE l.camera_id=?", (cam["id"],))] if cam else []
    dests = db.q("SELECT d.*, dr.name drive_name, dr.hw_serial dserial FROM job_dest d LEFT JOIN drive dr ON dr.id=d.drive_id WHERE d.job_id=? ORDER BY d.role", (job_id,))
    clips = db.q("SELECT f.rel AS rel, c.meta_json, c.thumb, f.size, f.src_hash FROM job_file f LEFT JOIN clip c ON c.job_id=f.job_id AND c.rel=f.rel WHERE f.job_id=? ORDER BY f.rel", (job_id,))
    ver = {(r["rel"], r["role"]): r["state"] for r in db.q("SELECT rel,role,state FROM job_file_dest WHERE job_id=?", (job_id,))}
    roles = [d["role"] for d in dests]
    g = json.loads(j.get("guess_json") or "{}")
    ev = (g.get("evidence") or {}).get("items") or []
    comp = [d for d in dests if d["state"] == "complete"]
    status = "SAFE: two verified copies" if j["state"] == "done" else ("ONE COPY ONLY - not safe to eject or format" if j["state"] == "one_copy" else j["state"].upper())
    flags = []
    if j["state"] != "done": flags.append(status + (": " + j["reason"] if j.get("reason") else ""))
    if j["identity"] == "unresolved": flags.append("Identity not resolved: " + (j.get("identity_reason") or ""))
    if j["source_verified"] == 0: flags.append("Source re-read differed from the copy hash.")
    clip_rows, nf = [], 0
    info = {}
    for c in clips:
        m = json.loads(c["meta_json"]) if c.get("meta_json") else {}
        info[c["rel"]] = (c, m, m.get("technical") or {})
    # split and chaptered files are ONE take (docs/TAKES.md); every file keeps its own hash and copy status under it
    tks = takes.group([{"rel": r, "size": i[0]["size"], "tech": i[2]} for r, i in info.items()])
    def _row(c, m, t):
        return {"name": c["rel"], "size": c["size"], "duration": _dur(t.get("duration")), "tc_in": t.get("timecode") or "", "tc_out": t.get("tc_out") or "",
                "fps": ("%s%s" % (t.get("fps"), (" (NOT %s)" % (t.get("fps_expected") or "the project rate")) if t.get("fps_flag") else "")) if t.get("fps") else "", "codec": t.get("codec") or "",
                "res": ("%sx%s" % (t.get("width"), t.get("height"))) if t.get("width") else "", "camera": t.get("camera") or "", "lens": m.get("lens") or "",
                "checksum": c["src_hash"] or "", "note": t.get("note") or "", "thumb": c.get("thumb"),
                **{"v_" + r: ver.get((c["rel"], r), "-") for r in roles}}
    for tk in tks:
        mem = tk["members"]
        c, m, t = info[mem[0]]
        row = _row(c, m, t)
        if t.get("fps_flag"): nf += 1
        if len(mem) > 1 or tk["sidecars"]:
            allr = mem + tk["sidecars"]
            durs = [info[r][2].get("duration") for r in mem if info[r][2].get("duration")]
            row.update(name=takes.title(tk), size=sum(info[r][0]["size"] or 0 for r in allr), duration=_dur(sum(float(d) for d in durs)) if durs else row["duration"],
                       tc_out=info[mem[-1]][2].get("tc_out") or row["tc_out"], checksum=info[mem[0]][0]["src_hash"] or "",
                       note="one take, %d files: %s; %s%s" % (len(allr), ", ".join(os.path.basename(r) for r in allr), tk["basis"], ("; " + tk["note"]) if tk["note"] else ""))
            for r in roles:
                st = {ver.get((x, r), "-") for x in allr}
                row["v_" + r] = "verified" if st == {"verified"} else "; ".join(sorted(st))
            row["files_list"] = ["%s %s %s" % (os.path.basename(x), info[x][0]["size"], info[x][0]["src_hash"] or "") for x in allr]
        clip_rows.append(row)
    n_files = len(info)
    if nf:
        rates = sorted({str(i[2].get("fps_expected")) for i in info.values() if i[2].get("fps_flag") and i[2].get("fps_expected")})
        flags.append("%d clip(s) are not %s fps." % (nf, " / ".join(rates)) if rates else "%d clip(s) are not at the project frame rate." % nf)
    errs = [e["text"] for e in db.q("SELECT text FROM event WHERE job_id=? AND kind IN ('dest_lost','quarantined','retry') ORDER BY id", (job_id,))]
    sec = []
    sec.append({"h": "Camera and card", "kv": [
        ("Camera", cam["label"] if cam else "not resolved"), ("Camera body", " ".join(x for x in ((gcam or {}).get("name") or ((cam or {}).get("brand") or "") + " " + ((cam or {}).get("model") or ""),) if x).strip()),
        ("Camera asset", ((gcam or {}).get("code") or "") + (" / " + gcam["uid"] if gcam else "")), ("Body serial", (cam or {}).get("body_serial") or ""),
        ("Lens", "; ".join(lenses)), ("Operator", j.get("operator") or ""), ("Card", j.get("card_label") or "not resolved"),
        ("Card brand / model", ((card or {}).get("brand") or "") + " " + ((card or {}).get("model") or "")), ("Card asset", (gcard or {}).get("code") or ""),
        ("Card serial (registered)", (card or {}).get("serial") or j.get("source_serial") or ""), ("Volume UUID", j.get("source_uuid") or ""), ("Volume name", j.get("source_name") or ""),
        ("Capacity", _fmt_b((card or {}).get("capacity"))), ("Roll", j.get("roll") or "")]})
    try:                                                                       # which card this roll was copied from (2026-11-09); the serial is labeled by where it came from
        from . import cardinfo
        ci = cardinfo.for_job(j)
        if ci:
            sec.append({"h": "Source card", "kv": [("Volume name", ci.get("volume_name") or ""), ("Brand", ci.get("brand") or ""), ("Model", ci.get("model") or ""),
                                                   (("Reader serial" if ci.get("serial_kind") == "reader" else "Serial") if ci.get("serial") else "Serial",
                                                    ci.get("serial") or "No serial could be read from this card or its reader."), ("Volume UUID", ci.get("volume_uuid") or ""),
                                                   ("Capacity", _fmt_b(ci.get("capacity"))), ("File system", ci.get("filesystem") or "")]})
    except Exception:
        pass
    sec.append({"h": "Offload", "kv": [("Started", j.get("started") or ""), ("Finished", j.get("finished") or ""), ("Files", j["total_files"]), ("Takes", ("%d (%d files: split, chaptered and paired files grouped)" % (len(tks), n_files)) if len(tks) != n_files else str(len(tks))), ("Total size", _fmt_b(j["total_bytes"])),
                                       ("Checksum", j["algo"].upper()), ("Source verification", {1: "passed: the card re-read matches", 0: "FAILED: card re-read differs", None: "not performed"}[j["source_verified"]]),
                                       ("Status", status)]})
    sec.append({"h": "Destinations", "table": {"cols": ["Copy", "Drive", "Path", "Verified files", "State", "MHL", "Official ascmhl check"],
        "rows": [[d["role"], d["drive_name"] or "-", os.path.join(d["root"] or "", d["rel_dir"] or ""), "%s/%s" % (d["verified_files"], j["total_files"]),
                  d["state"] + ((": " + d["reason"]) if d.get("reason") else ""), os.path.basename(d["mhl_path"] or "") or "-",
                  {1: "passed", 0: "FAILED", None: "not run"}[d["mhl_ok"]]] for d in dests]}})
    sec.append({"h": "How the camera was identified", "paras": [j.get("identity_reason") or "", "Decision: %s" % ((g.get("decision") or {}).get("reason") or "")],
                "table": {"cols": ["Evidence", "Field", "Value", "Source"], "rows": [[e["kind"], e["field"], e["value"], e["source"]] for e in ev]} if ev else None})
    if errs: sec.append({"h": "Errors and warnings", "paras": errs})
    try:
        from . import safetyreport
        flags += safetyreport.failed_flags(job_id)[:20]
        sec.append(safetyreport.section(job_id))
    except Exception:
        pass
    sec.append({"h": "Clips", "clips": clip_rows, "roles": roles})
    try:                                                                  # sync status is advisory: one short box, never a flag, never a reason a card is "not safe"
        from . import syncstatus
        st = syncstatus.card(job_id)
        if st["video"]["clips"] or st["sound"]["files"]:
            v, s_ = st["video"], st["sound"]
            kv = []
            if v["clips"]:
                kv.append(("Picture", "%d of %d clips have sound matched%s%s" % (v["matched"], v["clips"], (", %d waiting" % v["waiting"]) if v["waiting"] else "", (", %d need a look" % (v["candidates"] + v["not_placed"])) if v["candidates"] + v["not_placed"] else "")))
            if s_["files"]:
                ex = sum(s_["explained"].values())
                kv.append(("Sound", "%d of %d files matched%s%s" % (s_["matched"], s_["files"], (", %d explained (room tone, wild, backup)" % ex) if ex else "", (", %d need a look" % s_["unmatched"]) if s_["unmatched"] else "")))
            kv += [("Timecode", ch["text"]) for ch in st["health"]["chips"]]
            if st["multicam"]["groups"]:
                kv.append(("Multicam", "%d group(s), %d angles" % (st["multicam"]["groups"], st["multicam"]["angles"])))
            sec.append({"h": "Sound sync (advisory)", "kv": kv, "paras": ["Sync never holds up clearing a card: media safety rests on the two verified copies."]})
    except Exception:
        pass
    try:
        from . import locate_report
        sec.extend(locate_report.job_sections(job_id))
    except Exception:
        pass
    try:
        from . import reports2
        sec.insert(0, reports2.summary(job_id, reports2._clip_info(job_id)[2], [d["role"] for d in comp]))
    except Exception:
        pass
    return {"level": "card", "ref": "job%d" % job_id, "project": proj["name"], "title": "Card report - %s" % (j.get("card_label") or j["source_name"]),
            "subtitle": "%s · D%02d %s · %s" % (proj["name"], day["n"], day["date"], (cam or {}).get("label") or "camera not resolved"), "flags": flags, "sections": sec, "project_id": proj["id"]}


def _day_doc(day_id):
    day = db.one("SELECT * FROM shoot_day WHERE id=?", (day_id,))
    proj = db.one("SELECT * FROM project WHERE id=?", (day["project_id"],))
    jobs = db.q("SELECT j.*, c.label camera FROM job j LEFT JOIN camera c ON c.id=j.camera_id WHERE j.day_id=? ORDER BY j.id", (day_id,))
    rows, outstanding, tot, files = [], [], 0, 0
    try:
        from . import safetyreport, gaps as _gaps
        cleared_by_job, n_cleared, n_verified = safetyreport.day_columns(day_id)
        open_gaps = _gaps.compute(proj["id"], day_id=day_id)["totals"]["open"]
    except Exception:
        cleared_by_job, n_cleared, n_verified, open_gaps = {}, 0, 0, 0
    for j in jobs:
        rows.append([j.get("camera") or "UNRESOLVED", j.get("card_label") or j["source_name"], j.get("roll") or "", j.get("operator") or "", j["total_files"], _fmt_b(j["total_bytes"]),
                     "SAFE (2 copies)" if j["state"] == "done" else j["state"] + (": " + j["reason"] if j.get("reason") else ""), cleared_by_job.get(j["id"], "")])
        tot += j["total_bytes"]; files += j["total_files"]
        if j["state"] != "done": outstanding.append("%s %s: %s" % (j.get("camera") or "?", j.get("card_label") or j["source_name"], j["state"]))
    drives = []
    for a in db.q("SELECT a.role, d.* FROM drive_assign a JOIN drive d ON d.id=a.drive_id WHERE a.project_id=?", (proj["id"],)):
        free = None
        for d in db.q("SELECT root FROM job_dest WHERE drive_id=? AND root IS NOT NULL ORDER BY job_id DESC LIMIT 1", (a["id"],)):
            free = guard.free_bytes(d["root"]) if os.path.isdir(d["root"] or "") else None
        drives.append([a["role"], a["name"], _fmt_b(a["capacity"]), _fmt_b(free) if free is not None else "not attached"])
    errs = [x["text"] for x in db.q("SELECT text FROM alert WHERE project_id=? AND substr(created,1,10)=? AND level IN ('warn','bad') ORDER BY id", (proj["id"], day["date"]))]
    check = [("All cards verified on two copies", not outstanding), ("No unresolved identities", not any(j["identity"] == "unresolved" for j in jobs)),
             ("No source mismatches", not any(j["source_verified"] == 0 for j in jobs)), ("Reports and MHL on both drives", _mhl_on_both(jobs)),
             ("Every card cleared to format in the camera", bool(n_verified) and n_cleared == n_verified and not outstanding), ("No unexplained gaps", not open_gaps)]
    return {"level": "day", "ref": "day%d" % day_id, "project": proj["name"], "title": "Shooting day report - D%02d" % day["n"], "subtitle": "%s · %s" % (proj["name"], day["date"]),
            "flags": (["Cards outstanding: " + "; ".join(outstanding)] if outstanding else []), "project_id": proj["id"],
            "sections": [{"h": "Totals", "kv": [("Cards", len(jobs)), ("Files", files), ("Total size", _fmt_b(tot)), ("Day status", day["status"]), ("Cleared to format in the camera", "%d of %d cards" % (n_cleared, n_verified))]},
                         {"h": "Cards", "table": {"cols": ["Camera", "Card", "Roll", "Operator", "Files", "Size", "Status", "Cleared"], "rows": rows}},
                         *_day_stats(day_id),
                         {"h": "Free space per drive", "table": {"cols": ["Copy", "Drive", "Capacity", "Free"], "rows": drives}},
                         *_day_objects(day_id),
                         {"h": "Errors and warnings", "paras": errs or ["None."]},
                         {"h": "Hand-off checklist", "paras": ["[%s] %s" % ("x" if ok else " ", t) for t, ok in check]}]}


def _day_objects(day_id):
    try:
        from . import locate_report
        return locate_report.day_sections(day_id)
    except Exception:
        return []


def _day_stats(day_id):
    try:
        from . import reports2
        return [reports2.day_stats(day_id)]
    except Exception:
        return []


def _project_doc(project_id):
    proj = db.one("SELECT * FROM project WHERE id=?", (project_id,))
    days = db.q("SELECT d.*, (SELECT COUNT(*) FROM job j WHERE j.day_id=d.id) cards, (SELECT COALESCE(SUM(total_bytes),0) FROM job j WHERE j.day_id=d.id) b FROM shoot_day d WHERE project_id=? ORDER BY n", (project_id,))
    issues = [[a["created"], a["card_key"] or "", a["text"]] for a in db.q("SELECT * FROM alert WHERE project_id=? AND level IN ('warn','bad') ORDER BY id DESC LIMIT 80", (project_id,))]
    cams = db.q("SELECT * FROM camera WHERE project_id=? ORDER BY label", (project_id,))
    try:
        from . import locate_report
        obj_sec = locate_report.project_sections(project_id)
    except Exception:
        obj_sec = []
    return {"level": "project", "ref": "project%d" % project_id, "project": proj["name"], "title": "Project report", "subtitle": proj["name"], "flags": [], "project_id": project_id,
            "sections": [{"h": "Totals", "kv": [("Shooting days", len(days)), ("Cards", sum(d["cards"] for d in days)), ("Total size", _fmt_b(sum(d["b"] for d in days)))]},
                         {"h": "Days", "table": {"cols": ["Day", "Date", "Cards", "Size", "Status"], "rows": [["D%02d" % d["n"], d["date"], d["cards"], _fmt_b(d["b"]), d["status"]] for d in days]}},
                         {"h": "Cameras", "table": {"cols": ["Camera", "Brand / model", "Body serial", "Operator", "Formats"], "rows": [[c["label"], "%s %s" % (c.get("brand") or "", c.get("model") or ""), c.get("body_serial") or "", c.get("operator") or "", c.get("formats") or ""] for c in cams]}},
                         *obj_sec,
                         {"h": "Issue log", "table": {"cols": ["When", "Card", "Issue"], "rows": issues}},
                         {"h": "Camera identification rules", "table": {"cols": ["Format", "Looks for", "Yields", "File systems", "Evidence"], "rows": [[r["name"], r["records"], r["yields"], r.get("fs", ""), r["verified"]] for r in ident.FORMAT_RULES]}}]}


def _clip_doc(job_id, rel):
    c = db.one("SELECT * FROM clip WHERE job_id=? AND rel=?", (job_id, rel))
    m = json.loads(c["meta_json"]) if c and c["meta_json"] else {}
    t = m.get("technical") or {}
    kv = [(k, v if v not in (None, "") else "") for k, v in [("File", rel), ("Size", _fmt_b(m.get("size"))), ("Project", m.get("project")), ("Day", m.get("shooting_day")),
          ("Camera", (m.get("camera") or {}).get("label")), ("Camera model", t.get("camera")), ("Lens", m.get("lens")), ("Operator", m.get("operator")), ("Roll", m.get("roll")),
          ("Card", (m.get("card") or {}).get("label")), ("Codec", t.get("codec")), ("Resolution", "%sx%s" % (t.get("width"), t.get("height")) if t.get("width") else ""),
          ("Frame rate", t.get("fps")), ("Duration", _dur(t.get("duration"))), ("Timecode in", t.get("timecode")), ("Timecode out", t.get("tc_out")),
          ("Checksum", "%s %s" % ((m.get("checksum") or {}).get("algo"), (m.get("checksum") or {}).get("value"))), ("Copied", m.get("copied_at")), ("Source", m.get("source_path"))]]
    kv += [("Copy " + r, p) for r, p in (m.get("copy_paths") or {}).items()]
    try:
        from . import locate_report
        obj_sec = locate_report.clip_sections(job_id, rel)
    except Exception:
        obj_sec = []
    return {"level": "clip", "ref": "job%d-%s" % (job_id, _safe(rel)), "project": m.get("project") or "", "title": "Clip report", "subtitle": rel, "flags": [t["note"]] if t.get("note") else [],
            "sections": [{"h": "Clip", "kv": kv}, *obj_sec], "project_id": db.one("SELECT project_id p FROM job WHERE id=?", (job_id,))["p"], "thumb": c and c.get("thumb")}


# ---------- renderers -------------------------------------------------------
CSS = """:root{--bg:#f6f5f2;--ink:#1c1e22;--muted:#5f636c;--line:#e5e3de;--surface:#fff;--accent:%s;--warn:#b7791f;--ok:#2c8a57}
@media (prefers-color-scheme:dark){:root{--bg:#111215;--ink:#e9eaec;--muted:#a0a4ad;--line:#2a2c32;--surface:#18191d;--accent:#8ba6ff;--warn:#e0a73e;--ok:#52c18a}}
body{background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,sans-serif;margin:0;padding:24px}main{max-width:1100px;margin:auto}
.brand{font-weight:700;letter-spacing:.04em;color:var(--accent)}h1{margin:.2em 0 0;font-size:24px}.sub{color:var(--muted);margin:0 0 16px}
h2{font-size:12px;text-transform:uppercase;letter-spacing:.07em;color:var(--muted);margin:26px 0 8px}
table{border-collapse:collapse;width:100%%;background:var(--surface);border:1px solid var(--line);font-size:12.5px}th,td{padding:6px 9px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top;overflow-wrap:anywhere}th{color:var(--muted);font-weight:600}
dl{display:grid;grid-template-columns:minmax(140px,28%%) 1fr;background:var(--surface);border:1px solid var(--line);margin:0}dt,dd{margin:0;padding:6px 10px;border-bottom:1px solid var(--line)}dt{color:var(--muted)}
.flag{border-left:3px solid var(--warn);background:color-mix(in srgb,var(--warn) 10%%,transparent);padding:8px 12px;margin:6px 0}img.t{width:96px;border-radius:4px;display:block}
.foot{color:var(--muted);font-size:11.5px;margin-top:30px}.mono{font-family:ui-monospace,Menlo,monospace}"""


def _clip_cols(roles):
    return ["", "Clip", "Size", "Duration", "TC in", "TC out", "fps", "Codec", "Res", "Camera", "Lens", "Checksum"] + ["Copy " + r for r in roles]


def render_html(doc):
    e = html.escape
    out = ["<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>%s - %s</title><style>%s</style><main>" % (e(doc["title"]), e(doc["subtitle"]), CSS % ACCENT + brand.CSS),  # BRAND: 2T5 logo header + footer (dit/brand.py)
           brand.header_html() + "<h1>%s</h1><p class=sub>%s</p>" % (e(doc["title"]), e(doc["subtitle"]))]
    for f in doc.get("flags") or []:
        out.append("<div class=flag>%s</div>" % e(f))
    for s in doc["sections"]:
        out.append("<h2>%s</h2>" % e(s["h"]))
        for p in s.get("paras") or []:
            if p: out.append("<p>%s</p>" % e(str(p)))
        if s.get("links"):
            lks = [("<a href='%s'>%s %s</a>" % (e(str(lk["href"]), quote=True), e(str(lk["label"])), e(str(lk["count"])))) if lk.get("href")
                   else ("%s %s" % (e(str(lk["label"])), e(str(lk["count"])))) for lk in s["links"]]
            out.append("<p class=obj-idx><b>Clips with:</b> " + " · ".join(lks) + "</p>")
        if s.get("kv"):
            out.append("<dl>" + "".join("<dt>%s</dt><dd>%s</dd>" % (e(str(k)), e(str(v if v is not None else ""))) for k, v in s["kv"]) + "</dl>")
        if s.get("table"):
            t = s["table"]
            out.append("<table><tr>%s</tr>%s</table>" % ("".join("<th>%s</th>" % e(c) for c in t["cols"]), "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % e(str(x if x is not None else "")) for x in r) for r in t["rows"])))
        if s.get("clips") is not None:
            cols = _clip_cols(s["roles"]); rows = []
            for i, c in enumerate(s["clips"]):
                img = ""
                if c.get("thumb") and i < THUMB_CAP_HTML and os.path.isfile(c["thumb"]):
                    img = "<img class=t alt='' src='data:image/jpeg;base64,%s'>" % base64.b64encode(open(c["thumb"], "rb").read()).decode()
                cells = [img, c["name"], _fmt_b(c["size"]), c["duration"], c["tc_in"], c["tc_out"], c["fps"], c["codec"], c["res"], c["camera"], c["lens"], c["checksum"]] + [c.get("v_" + r, "") for r in s["roles"]]
                if c.get("note"): cells[1] += " (%s)" % c["note"]
                rows.append("<tr>%s</tr>" % "".join("<td%s>%s</td>" % (" class=mono" if k == 11 else "", x if k == 0 else e(str(x))) for k, x in enumerate(cells)))
            out.append("<table><tr>%s</tr>%s</table>" % ("".join("<th>%s</th>" % e(c) for c in cols), "".join(rows)))
            nth = sum(1 for c in s["clips"] if c.get("thumb"))
            if nth > THUMB_CAP_HTML:
                out.append("<p class=note>Pictures are shown for the first %d of %d clips in this report. The Thumbnails report is not limited this way.</p>" % (THUMB_CAP_HTML, len(s["clips"])))
    if doc.get("thumb") and os.path.isfile(doc["thumb"]):
        out.append("<h2>Frame</h2><img style='max-width:480px' alt='' src='data:image/jpeg;base64,%s'>" % base64.b64encode(open(doc["thumb"], "rb").read()).decode())
    out.append("<p class=foot>Issued %s by 2T5 DIT+ %s. Revision %s. A correction is a new revision; this file is not edited.</p>%s</main>" % (time.strftime("%Y-%m-%d %H:%M"), VERSION, doc.get("rev", 1), brand.footer_html()))
    return "".join(out).encode()


def render_pdf(doc):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
    st = getSampleStyleSheet()
    small = ParagraphStyle("s", parent=st["BodyText"], fontSize=7, leading=8.5)
    h2 = ParagraphStyle("h2", parent=st["Heading4"], textColor=colors.HexColor("#5f636c"), spaceBefore=10, fontSize=9)
    buf = io.BytesIO()
    d = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=15 * mm, title=doc["title"], author="2T5 DIT+")
    P = lambda t, s=small: Paragraph(html.escape(str(t if t is not None else "")), s)
    fl = [brand.pdf_header(), Spacer(1, 4), Paragraph(html.escape(doc["title"]), st["Title"]), Paragraph(html.escape(doc["subtitle"]), st["BodyText"])]
    for f in doc.get("flags") or []:
        fl.append(Paragraph("<font color='#b7791f'><b>! %s</b></font>" % html.escape(f), st["BodyText"]))
    ts = TableStyle([("GRID", (0, 0), (-1, -1), .25, colors.HexColor("#d6d3cc")), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#faf9f7")), ("VALIGN", (0, 0), (-1, -1), "TOP")])
    for s in doc["sections"]:
        fl.append(Paragraph(html.escape(s["h"]).upper(), h2))
        for p in s.get("paras") or []:
            if p: fl.append(P(p))
        if s.get("links"):
            fl.append(P("Clips with: " + " · ".join("%s %s" % (lk["label"], lk["count"]) for lk in s["links"])))
        if s.get("kv"):
            t = Table([[P(k), P(v)] for k, v in s["kv"]], colWidths=[45 * mm, 200 * mm]); t.setStyle(ts); fl.append(t)
        if s.get("table"):
            tb = s["table"]; t = Table([[P(c) for c in tb["cols"]]] + [[P(x) for x in r] for r in tb["rows"]], repeatRows=1); t.setStyle(ts); fl.append(t)
        if s.get("clips") is not None:
            cols = _clip_cols(s["roles"]); data = [[P(c) for c in cols]]
            for i, c in enumerate(s["clips"]):
                im = ""
                if c.get("thumb") and i < THUMB_CAP_PDF and os.path.isfile(c["thumb"]):
                    try: im = Image(c["thumb"], width=20 * mm, height=11.5 * mm)
                    except Exception: im = ""
                data.append([im, P(c["name"] + (" (%s)" % c["note"] if c.get("note") else "")), P(_fmt_b(c["size"])), P(c["duration"]), P(c["tc_in"]), P(c["tc_out"]), P(c["fps"]), P(c["codec"]), P(c["res"]), P(c["camera"]), P(c["lens"]), P(c["checksum"])] + [P(c.get("v_" + r, "")) for r in s["roles"]])
            if sum(1 for c in s["clips"] if c.get("thumb")) > THUMB_CAP_PDF:
                fl.append(P("Pictures are shown for the first %d of %d clips in this PDF. The Thumbnails report is not limited this way." % (THUMB_CAP_PDF, len(s["clips"]))))
            t = Table(data, repeatRows=1, colWidths=[21 * mm, 40 * mm, 15 * mm, 15 * mm, 18 * mm, 18 * mm, 12 * mm, 14 * mm, 16 * mm, 16 * mm, 16 * mm, 30 * mm] + [14 * mm] * len(s["roles"])); t.setStyle(ts); fl.append(t)
    fl += [Spacer(1, 8), P("Issued %s by 2T5 DIT+ %s. Revision %s. A correction is a new revision." % (time.strftime("%Y-%m-%d %H:%M"), VERSION, doc.get("rev", 1)))]
    d.build(fl, onFirstPage=brand.pdf_footer, onLaterPages=brand.pdf_footer)   # BRAND: "Made with 2T5 DIT+ · 2T5 Film" on every page
    return buf.getvalue()


def render_csv(doc):
    b = io.StringIO(); w = csv.writer(b)
    for s in doc["sections"]:
        if s.get("clips") is not None:
            w.writerow(_clip_cols(s["roles"])[1:] + ["Files in this take (name size hash)"])
            for c in s["clips"]:
                w.writerow([c["name"], c["size"], c["duration"], c["tc_in"], c["tc_out"], c["fps"], c["codec"], c["res"], c["camera"], c["lens"], c["checksum"]] + [c.get("v_" + r, "") for r in s["roles"]]
                           + [" | ".join(c.get("files_list") or [])])
        elif s.get("table"):
            w.writerow([s["h"]])
            for p in s.get("paras") or []:
                if p: w.writerow([p])
            for k, v in s.get("kv") or []: w.writerow([k, v])                  # a section may carry both (the Report Summary does)
            ic = s["table"].get("imgcols") or 0                                # image columns (thumbnails) are not written to CSV
            w.writerow(s["table"]["cols"][ic:])
            for r in s["table"]["rows"]: w.writerow(r[ic:])
        elif s.get("stats") is not None:
            w.writerow([s["h"]]); w.writerow(["", "Clips", "Seconds", "Bytes"])
            for r in s["stats"]: w.writerow([r["label"], r["clips"], round(r["sec"], 2), r["bytes"]])
        elif s.get("kv"):
            w.writerow([s["h"]])
            for p in s.get("paras") or []:
                if p: w.writerow([p])
            for k, v in s["kv"]: w.writerow([k, v])
        elif s.get("paras"):
            w.writerow([s["h"]])
            for p in s["paras"]:
                if p: w.writerow([p])
    return b.getvalue().encode()


def render_json(doc):
    d = {k: v for k, v in doc.items() if k != "thumb"}
    for s in d["sections"]:
        for c in s.get("clips") or []:
            c.pop("thumb", None)
    return json.dumps(d, indent=1, default=str).encode()


RENDER = {"html": render_html, "pdf": render_pdf, "csv": render_csv, "json": render_json}


# ---------- issuing ----------------------------------------------------------
def _content_key(doc):
    d = {k: v for k, v in doc.items() if k not in ("rev", "thumb")}
    return hashlib.sha256(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()


def issue(doc, drive_roots=()):
    """Write a new revision only if the content changed. Returns list of (fmt, path, rev).
    Dual-active (node mode): the key is (level, ref, author slot, rev, fmt); the content key lives in report.ckey (replicated) and is compared with
    the latest LIVE report of that ref from either Mac; a deleted revision is skipped in both lookups."""
    ref, lvl = doc["ref"], doc["level"]
    ckey = _content_key(doc)
    slot = node.slot()
    if slot >= 0:
        live = "(deleted_at IS NULL OR (restored_at IS NOT NULL AND restored_at >= deleted_at))"
        latest = db.one("SELECT ckey,rslot,rev FROM report WHERE level=? AND ref=? AND fmt='json' AND %s ORDER BY created DESC, id DESC LIMIT 1" % live, (lvl, ref))
        if latest and latest["ckey"] == ckey:
            return [(r["fmt"], r["path"], latest["rev"]) for r in db.q("SELECT fmt,path FROM report WHERE level=? AND ref=? AND rslot=? AND rev=? AND %s" % live, (lvl, ref, latest["rslot"], latest["rev"]))]
        last = db.one("SELECT MAX(rev) r FROM report WHERE level=? AND ref=? AND rslot=?", (lvl, ref, slot))["r"] or 0
    else:
        last = db.one("SELECT MAX(rev) r FROM report WHERE level=? AND ref=?", (lvl, ref))["r"] or 0
        keyfile = config.path("reports", _safe(doc["project"]) or "_", lvl, "%s_r%d.key" % (_safe(ref), last))
        if last and os.path.exists(keyfile) and open(keyfile).read() == ckey:
            return [(r["fmt"], r["path"], last) for r in db.q("SELECT fmt,path FROM report WHERE level=? AND ref=? AND rev=?", (lvl, ref, last))]
    rev = last + 1
    doc["rev"] = rev
    sfx = "" if slot <= 0 else "_s%d" % slot                 # slot 0 keeps its historical file names; other Macs' files can never collide with them
    base = config.path("reports", _safe(doc["project"]) or "_", lvl)
    os.makedirs(base, exist_ok=True)
    out = []
    for fmt, fn in RENDER.items():
        try:
            data = fn(doc)
        except Exception as e:
            audit.log("report_render_failed", ref=ref, fmt=fmt, err=str(e)); continue
        p = os.path.join(base, "%s%s_r%d.%s" % (_safe(ref), sfx, rev, fmt))
        with open(p, "xb") as f:
            f.write(data)
        os.chmod(p, 0o444)
        if slot >= 0:
            db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id,ckey,rslot) VALUES(?,?,?,?,?,?,?,?,?,?)", (lvl, ref, rev, fmt, p, hashlib.sha256(data).hexdigest(), db.now(), doc.get("project_id"), ckey, slot))
        else:
            db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id) VALUES(?,?,?,?,?,?,?,?)", (lvl, ref, rev, fmt, p, hashlib.sha256(data).hexdigest(), db.now(), doc.get("project_id")))
        out.append((fmt, p, rev))
        for root, sub in drive_roots:                           # also on the copy drives: <drive>/<project>/_REPORTS/
            try:
                nm = os.path.basename(root.rstrip("/"))
                if guard.is_drive_copy(nm) and lvl in ("day", "project"):
                    continue                                 # the Drive-copy volume (Drive copy): only the job's own reports, once; no day / project revisions there
                if guard.prove(root): continue
                pre = ((db.get_setting("system_volume_folder", "_DIT-OFFLOADS") or "_DIT-OFFLOADS").strip("/") + "/") if guard.system_volume_name(nm) else ""
                d = guard.safe_mkdirs(root, "%s%s/_REPORTS/%s" % (pre, doc["project"], lvl))
                tp = os.path.join(d, os.path.basename(p))
                if not os.path.exists(tp):
                    with open(tp + ".partial", "wb") as f:
                        f.write(data); f.flush(); os.fsync(f.fileno())
                    os.rename(tp + ".partial", tp); os.chmod(tp, 0o444)
            except OSError:
                pass
    with open(os.path.join(base, "%s%s_r%d.key" % (_safe(ref), sfx, rev)), "w") as f:
        f.write(ckey)
    audit.log("report_issued", level=lvl, ref=ref, rev=rev)
    return out


def _roots_for_job(job_id):
    return [(d["root"], None) for d in db.q("SELECT root FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL AND role!='D'", (job_id,))]      # never the Drive copy: it gets its job report once (chain._d_report_once)


def _roots_for_project(pid):
    from . import volumes
    out = []
    for a in db.q("SELECT d.id FROM drive_assign a JOIN drive d ON d.id=a.drive_id WHERE a.project_id=? AND a.role!='D'", (pid,)):
        r = db.one("SELECT root FROM job_dest WHERE drive_id=? AND root IS NOT NULL ORDER BY job_id DESC LIMIT 1", (a["id"],))
        if r and os.path.isdir(r["root"] or ""):
            out.append((r["root"], None))
    return out


def build_job_reports(job_id):
    issue(card_doc(job_id), _roots_for_job(job_id))
    for c in db.q("SELECT rel FROM clip WHERE job_id=?", (job_id,))[:400]:
        pass          # clip reports are rendered on request (api) to keep the chain quick


def build_day_reports(day_id):
    d = db.one("SELECT project_id FROM shoot_day WHERE id=?", (day_id,))
    issue(day_doc(day_id), _roots_for_project(d["project_id"]))


def build_project_report(pid):
    return issue(project_doc(pid), _roots_for_project(pid))


def build_clip_report(job_id, rel):
    return issue(clip_doc(job_id, rel), _roots_for_job(job_id))


# ---------- ALE + Resolve handover -----------------------------------------
def ale_for_day(day_id, with_warnings=False):
    """The handover ALE comes from ale.build: frame rate and format are read from the clips, never assumed 25 (audit M3). Mixed rates do not stop the handover:
    the main rate is used and the warning goes to ale_notes.txt beside it (an ALE has no comment syntax)."""
    from . import ale
    ids = [j["id"] for j in db.q("SELECT id FROM job WHERE day_id=? ORDER BY id", (day_id,))]
    data, warn = ale.build(ids, {"allow_mixed_fps": True, "copy": "A"})
    return (data, warn) if with_warnings else data


def _handover_card_reports(day_id, files):
    """The thumbnail report and the clip report of every card of the day, as HTML and PDF, into `files` (thumbnail_reports/ and clip_reports/). Returns notes for any that could not be made:
    one card's failure never stops the hand-off, and it is never silent (the notes travel in report_notes.txt)."""
    from . import reports2
    notes = []
    for j in db.q("SELECT id, card_label, source_name FROM job WHERE day_id=? ORDER BY id", (day_id,)):
        if not db.one("SELECT 1 x FROM clip WHERE job_id=? LIMIT 1", (j["id"],)):
            continue
        label = _safe(j.get("card_label") or j.get("source_name") or "card") + "_job%s" % j["id"]
        for folder, make, suffix in (("thumbnail_reports", reports2.thumb_doc, "thumbnails"), ("clip_reports", reports2.clips_doc, "clips")):
            try:
                doc = make(j["id"])
                page = reports2.render_html(doc)
                files["%s/%s_%s.html" % (folder, label, suffix)] = page.encode() if isinstance(page, str) else page
                files["%s/%s_%s.pdf" % (folder, label, suffix)] = reports2.render_pdf(doc)
            except Exception as e:
                notes.append("%s for card %s was not made: %s" % (suffix, label, type(e).__name__))
    return notes


def _mhl_on_both(jobs):
    """True only when every finished card has a written, checked MHL on each of its two verified copies (not a box that is always ticked)."""
    for j in jobs:
        if j["state"] != "done":
            continue
        dests = [d for d in db.q("SELECT mhl_ok, mhl_path FROM job_dest WHERE job_id=? AND state='complete' AND role!='D'", (j["id"],))]
        if len(dests) < 2 or any(d["mhl_ok"] != 1 or not d["mhl_path"] for d in dests):
            return False
    return True


def handover(day_id, incomplete=None):
    """<drive>/<project>/_HANDOVER/D01_date/ : ALE, CSV, report (PDF+HTML), media paths, MHL list. Written to every connected assigned drive."""
    day = db.one("SELECT * FROM shoot_day WHERE id=?", (day_id,))
    proj = db.one("SELECT * FROM project WHERE id=?", (day["project_id"],))
    doc = day_doc(day_id)
    ale_data, ale_warn = ale_for_day(day_id, True)
    files = {"%s_D%02d.ale" % (_safe(proj["name"]), day["n"]): ale_data, "day_report.pdf": render_pdf(doc), "day_report.html": render_html(doc), "day_report.csv": render_csv(doc)}
    paths = io.StringIO(); w = csv.writer(paths); w.writerow(["job", "copy", "path"])
    mhls = []
    for j in db.q("SELECT id FROM job WHERE day_id=?", (day_id,)):
        for d in db.q("SELECT * FROM job_dest WHERE job_id=? AND state='complete'", (j["id"],)):
            w.writerow([j["id"], d["role"], os.path.join(d["root"] or "", d["rel_dir"] or "")])
            if d["mhl_path"]:
                mhls.append(d["mhl_path"])
                try:                                                    # the hash lists themselves travel with the hand-off, not only their paths
                    if os.path.isfile(d["mhl_path"]) and os.path.getsize(d["mhl_path"]) <= 8 * 1024 * 1024:
                        with open(d["mhl_path"], "rb") as mf:
                            files["mhl/job%s_%s_%s" % (j["id"], d["role"], os.path.basename(d["mhl_path"]))] = mf.read()
                except OSError:
                    pass
    if incomplete:
        files["INCOMPLETE.txt"] = ("This hand-off is NOT complete. The day was closed while these cards were not finished, so their clips may be missing from the ALE, the lists and the reports:\n\n"
                                   + "\n".join("  - " + x for x in incomplete) + "\n").encode()
    if ale_warn: files["ale_notes.txt"] = ("\n".join(ale_warn) + "\n").encode()
    notes = _handover_card_reports(day_id, files)
    if notes: files["report_notes.txt"] = ("\n".join(notes) + "\n").encode()
    files["media_paths.csv"] = paths.getvalue().encode()
    try:
        from . import safetyreport
        files["card_safety.csv"] = safetyreport.card_safety_csv(day_id)
    except Exception:
        pass
    files["mhl_files.txt"] = ("\n".join(mhls) + "\n").encode()
    written = []
    for root, _ in _roots_for_project(proj["id"]):
        if guard.prove(root): continue
        d = guard.safe_mkdirs(root, "%s/_HANDOVER/D%02d_%s" % (proj["name"], day["n"], day["date"]))
        for n, data in files.items():
            tp = os.path.join(d, n)
            if "/" in n:
                os.makedirs(os.path.dirname(tp), exist_ok=True)
            k = 1
            while os.path.exists(tp):
                k += 1; stem, ext = os.path.splitext(n); tp = os.path.join(d, "%s.r%d%s" % (stem, k, ext))      # the revision goes BEFORE the extension (D01.r2.ale): post software opens by extension
            with open(tp, "wb") as f: f.write(data)
            os.chmod(tp, 0o444)
        written.append(d)
    audit.log("handover", day=day_id, folders=written)
    return written


# ---- the project's own fields in the header of EVERY report (2026-11-10: production company, producer, director, DOP, DIT, 1st AC, location, client, notes) -----------------------------
def production_section(project_id):
    """A 'Production' block of the filled project fields (labels in US spelling), or None when none is filled."""
    if not project_id:
        return None
    from . import projects
    try:
        d = projects.details(project_id)
    except projects.Refused:
        return None
    kv = [(projects.DETAIL_LABELS[k], d[k]) for k in ("company", "client", "producer", "director", "dop", "dit", "first_ac", "location", "notes") if d.get(k)]
    return {"h": "Production", "kv": kv} if kv else None


def _with_production(doc):
    sec = production_section(doc.get("project_id"))
    if sec:
        doc["sections"] = [sec] + list(doc.get("sections") or [])
    return doc


def card_doc(*a, **k):
    return _with_production(_card_doc(*a, **k))

def day_doc(*a, **k):
    return _with_production(_day_doc(*a, **k))

def project_doc(*a, **k):
    return _with_production(_project_doc(*a, **k))

def clip_doc(*a, **k):
    return _with_production(_clip_doc(*a, **k))
