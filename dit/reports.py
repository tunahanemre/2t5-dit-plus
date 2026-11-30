"""Reports: per clip, card (one offload), shooting day and project, as HTML (one self-contained file), PDF, CSV and JSON,
plus ALE and the Resolve handover folder. A report, once issued, is fixed: a correction is a new revision (_rN); an old
revision file is never overwritten. Reports also go to <project>/01-DOCs/DIT-REPORTs/ on every complete copy drive."""
from __future__ import annotations
import base64, csv, hashlib, html, io, json, os, time
from . import projroot, config, db, guard, ident, audit, takes, node, brand, categories, VERSION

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
_STILL = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".dng", ".cr3", ".arw", ".nef", ".exr", ".dpx", ".gpr", ".heic", ".insp"}


def _group_of(rel, tech):
    """Which clips table a file belongs in: 'video', 'sound', 'still', or None (a sidecar, a document, a system file: listed in the appendix only)."""
    ext = os.path.splitext(rel)[1].lower()
    if ext in _STILL:
        return "still"
    cat = categories.category(rel, tech)
    return {"video": "video", "audio": "sound"}.get(cat)


def _day_nice(d):
    try:
        t = time.strptime(str(d)[:10], "%Y-%m-%d")
        return time.strftime("%a %d %b %Y", t)
    except ValueError:
        return str(d or "")


def _ago(a, b):
    """'19 min 9 s' between two ISO local stamps, '' when unknown."""
    try:
        s = time.mktime(time.strptime(b[:19], "%Y-%m-%dT%H:%M:%S")) - time.mktime(time.strptime(a[:19], "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, TypeError):
        return ""
    s = int(s)
    return ("%d h %02d min" % (s // 3600, (s // 60) % 60)) if s >= 3600 else ("%d min %02d s" % (s // 60, s % 60))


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
    det = ident.detect(ev)                                                    # what the card's OWN files say the camera is (sidecar model + clip metadata outweigh folder guesses)
    comp = [d for d in dests if d["state"] == "complete"]
    status = "SAFE: two verified copies" if j["state"] == "done" else ("ONE COPY ONLY - not safe to eject or format" if j["state"] == "one_copy" else j["state"].upper())
    flags = []
    if j["state"] != "done": flags.append(status + (": " + j["reason"] if j.get("reason") else ""))
    if j["identity"] == "unresolved":
        flags.append(("Camera detected as %s from the card's own files. The project has no camera for it yet, so this card is filed under _UNRESOLVED until one is added." % det["label"]) if det
                     else "Identity not resolved: " + (j.get("identity_reason") or ""))
    if j["source_verified"] == 0: flags.append("Source re-read differed from the copy hash.")
    nf = 0
    info = {}
    for c in clips:
        m = json.loads(c["meta_json"]) if c.get("meta_json") else {}
        info[c["rel"]] = (c, m, m.get("technical") or {})
    # split and chaptered files are ONE take (docs/TAKES.md); every file keeps its own hash and copy status under it
    tks = takes.group([{"rel": r, "size": i[0]["size"], "tech": i[2]} for r, i in info.items()])
    take_of = {}
    for tk in tks:
        for r in tk["members"] + tk["sidecars"]:
            take_of[r] = tk

    def _row(c, m, t):
        ex = t.get("fps_expected")
        return {"name": c["rel"], "size": c["size"], "duration": _dur(t.get("duration")), "tc_in": t.get("timecode") or "", "tc_out": t.get("tc_out") or "",
                "fps": ("%s%s" % (t.get("fps"), (" (NOT %s)" % (ex or "the project rate")) if t.get("fps_flag") else "")) if t.get("fps") else "", "fps_val": t.get("fps"),
                "fps_note": (("not %g" % float(ex)) if ex else "not the project rate") if t.get("fps_flag") else "", "codec": t.get("codec") or "",
                "res": ("%sx%s" % (t.get("width"), t.get("height"))) if t.get("width") else "", "camera": t.get("camera") or "", "lens": m.get("lens") or "",
                "checksum": c["src_hash"] or "", "note": t.get("note") or "", "thumb": c.get("thumb"), "name_disp": os.path.basename(c["rel"]), "sub": [],
                **{"v_" + r: ver.get((c["rel"], r), "-") for r in roles}}
    groups = {"video": [], "sound": [], "still": []}
    for tk in tks:
        mem = tk["members"]
        c, m, t = info[mem[0]]
        grp = _group_of(mem[0], t)
        if not grp:
            continue                                                          # not a clip: it is in the appendix file list
        row = _row(c, m, t)
        if t.get("fps_flag"): nf += 1
        gp = tk.get("gopro")
        allr = mem + tk["sidecars"]
        if len(mem) > 1 or tk["sidecars"]:
            durs = [info[r][2].get("duration") for r in mem if info[r][2].get("duration")]
            row.update(name=takes.title(tk), size=sum(info[r][0]["size"] or 0 for r in allr), duration=_dur(sum(float(d) for d in durs)) if durs else row["duration"],
                       tc_out=info[mem[-1]][2].get("tc_out") or row["tc_out"], checksum=info[mem[0]][0]["src_hash"] or "",
                       note="one take, %d files: %s; %s%s" % (len(allr), ", ".join(os.path.basename(r) for r in allr), tk["basis"], ("; " + tk["note"]) if tk["note"] else ""))
            for r in roles:
                st = {ver.get((x, r), "-") for x in allr}
                row["v_" + r] = "verified" if st == {"verified"} else "; ".join(sorted(st))
            row["files_list"] = ["%s %s %s" % (os.path.basename(x), info[x][0]["size"], info[x][0]["src_hash"] or "") for x in allr]
        if gp and tk["kind"] == "series":
            row.update(name_disp="%s · %d photos" % (gp["label"], len(mem)), res=row["res"], sub=["%s–%s" % (os.path.basename(mem[0]), os.path.basename(mem[-1]))], duration="", tc_in="", tc_out="")
        elif gp:
            row["name_disp"] = gp["label"]
            row["sub"] = ([("%d chapters" % gp["chapters"])] if gp["chapters"] > 1 else []) + [gp["line"]] + ([gp["note"]] if gp["note"] else [])
        elif len(mem) > 1:
            row["sub"] = ["%d %s" % (len(mem), "chapters" if tk["kind"] == "chapters" else "parts")] + (["with %d sidecar file%s" % (len(tk["sidecars"]), "" if len(tk["sidecars"]) == 1 else "s")] if tk["sidecars"] else [])
        elif tk["sidecars"]:
            row["sub"] = ["with %d sidecar file%s" % (len(tk["sidecars"]), "" if len(tk["sidecars"]) == 1 else "s")]
        elif os.path.dirname(mem[0]):
            row["sub"] = [os.path.dirname(mem[0])]
        flags += [x for x in tk.get("flags") or []]
        groups[grp].append(row)
    n_files = len(info)
    if nf:
        rates = sorted({str(i[2].get("fps_expected")) for i in info.values() if i[2].get("fps_flag") and i[2].get("fps_expected")})
        flags.append("%d clip(s) are not %s fps." % (nf, " / ".join(rates)) if rates else "%d clip(s) are not at the project frame rate." % nf)
    errs = [e["text"] for e in db.q("SELECT text FROM event WHERE job_id=? AND kind IN ('dest_lost','quarantined','retry') ORDER BY id", (job_id,))]
    sec = []
    # ---- one "Camera and card" block: empty rows are dropped by the renderer, each fact appears once (the volume, its UUID, the capacity)
    try:
        from . import cardinfo
        ci = cardinfo.for_job(j) or {}
    except Exception:
        ci = {}
    body = " ".join(x for x in (((gcam or {}).get("name") or ((cam or {}).get("brand") or "") + " " + ((cam or {}).get("model") or "")),) if x).strip()
    cap = (ci.get("capacity") or (card or {}).get("capacity") or 0)
    serial = ci.get("serial") or (card or {}).get("serial") or j.get("source_serial") or ""
    serial_label = ("Reader serial" if ci.get("serial_kind") == "reader" else "Card serial") if ci.get("serial") else "Card serial (registered)"
    cam_rows = [("Camera", cam["label"] if cam else ((det["label"] + " (detected from the card's files)") if det else "not resolved")),
                ("Identified from", "; ".join(det["basis"]) if (det and not cam) else ""),
                ("Camera added", ("%s was %s and this card was filed under it by the app, from the card's own files (%s)." % (g["auto_camera"]["label"], "added to the project as " + g["auto_camera"]["camera"] if g["auto_camera"]["how"] == "added" else "found in the project as " + g["auto_camera"]["camera"], g["auto_camera"].get("at") or ""))
                 if (g.get("auto_camera") and not g["auto_camera"].get("undone")) else ""),
                ("Camera body", body), ("Camera asset", ((gcam or {}).get("code") or "") + (" / " + gcam["uid"] if gcam else "")), ("Body serial", (cam or {}).get("body_serial") or ""),
                ("Lens", "; ".join(lenses)), ("Operator", j.get("operator") or ""), ("Card", j.get("card_label") or ""),
                ("Card brand / model", (" ".join(x for x in (((card or {}).get("brand") or ci.get("brand") or ""), ((card or {}).get("model") or ci.get("model") or "")) if x))),
                ("Card asset", (gcard or {}).get("code") or ""), (serial_label, serial or ("No serial could be read from this card or its reader." if ci else "")),
                ("Volume name", ci.get("volume_name") or j.get("source_name") or ""), ("Volume UUID", ci.get("volume_uuid") or j.get("source_uuid") or ""),
                ("Capacity", _fmt_b(cap) if cap else ""), ("File system", ci.get("filesystem") or ""), ("Roll", j.get("roll") or "")]
    sec.append({"h": "Camera and card", "kv": [(k, v) for k, v in cam_rows if v not in (None, "")]})
    off = [("Started", j.get("started") or ""), ("Finished", j.get("finished") or ""), ("Duration", _ago(j.get("started") or "", j.get("finished") or "")), ("Files", j["total_files"]),
           ("Takes", ("%d (%d files: split, chaptered and paired files grouped)" % (len(tks), n_files)) if len(tks) != n_files else str(len(tks))), ("Total size", _fmt_b(j["total_bytes"])), ("Checksum", j["algo"].upper())]
    sec.append({"h": "Offload", "kv": off})
    sec.append({"h": "Destinations", "table": {"cols": ["Copy", "Drive", "Path", "Verified files", "State", "MHL", "Official ascmhl check"],
        "rows": [[d["role"], d["drive_name"] or "-", os.path.join(d["root"] or "", d["rel_dir"] or ""), "%s/%s" % (d["verified_files"], j["total_files"]),
                  d["state"] + ((": " + d["reason"]) if d.get("reason") else ""), os.path.basename(d["mhl_path"] or "") or "-",
                  {1: "passed", 0: "FAILED", None: "not run"}[d["mhl_ok"]]] for d in dests],
        "fmt": {2: "path", 4: "state", 5: "mhl", 6: "state"}, "hide": [1]}})        # the drive name is the first part of the short path: shown once
    if errs: sec.append({"h": "Errors and warnings", "paras": errs})
    try:
        from . import safetyreport
        flags += safetyreport.failed_flags(job_id)[:20]
        ss = safetyreport.section(job_id, with_kv=False)                         # the decode / gap / cleared lines are in the summary: only the details are here
        if ss.get("table") or ss.get("paras"):
            sec.append(ss)
    except Exception:
        pass
    labels = {"video": "Clips", "sound": "Sound files", "still": "Stills"}
    for gname in ("video", "sound", "still"):
        if groups[gname]:
            sec.append({"h": labels[gname], "clips": groups[gname], "roles": roles, "group": gname, "algo": j["algo"].upper()})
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
        s0 = reports2.summary(job_id, reports2._clip_info(job_id)[2], [d["role"] for d in comp])
        s0["kv"].insert(0, ("Status", status))
        sec.insert(0, s0)
    except Exception:
        sec.insert(0, {"h": "Status", "kv": [("Status", status)]})
    # ---- appendix: the full paths and names (what the Copy buttons copy), every file with its checksum, and the camera evidence
    ap_paths = [["Card (source)", j.get("source_path") or ""]]
    for d in dests:
        ap_paths.append(["Copy %s folder" % d["role"], os.path.join(d["root"] or "", d["rel_dir"] or "")])
        if d.get("mhl_path"):
            ap_paths.append(["Copy %s MHL" % d["role"], d["mhl_path"]])
    appendix = [{"h": "Full paths and names", "table": {"cols": ["Item", "Full path or name"], "rows": [r for r in ap_paths if r[1]], "fmt": {1: "mono"}}},
                {"h": "All files and checksums", "table": {"cols": ["File", "Size", "Checksum (%s)" % j["algo"].upper(), "Take"] + ["Copy " + r for r in roles],
                    "rows": [[r, _fmt_b(c["size"]), c["src_hash"] or "", (take_of[r].get("gopro") or {}).get("label") or (os.path.basename(take_of[r]["id"]) if r in take_of and len(take_of[r]["members"]) > 1 else "")] + [ver.get((r, ro), "-") for ro in roles]
                             for r, (c, _m, _t) in sorted(info.items())],
                    "fmt": {0: "mono", 2: "mono", **{4 + k: "state" for k in range(len(roles))}}}}]
    if ev:
        if det:
            paras = ["Identified as %s: %s." % (det["label"], "; ".join(det["basis"]))]
            if det.get("overruled"):
                paras.append("Weaker folder and file-name guesses, overruled by the sidecar and the clip metadata: " + "; ".join(det["overruled"]) + ".")
            if j["identity"] == "unresolved":
                paras.append("When the card was read: %s" % (j.get("identity_reason") or ""))
        else:
            paras = [j.get("identity_reason") or "", "Decision: %s" % ((g.get("decision") or {}).get("reason") or "")]
        appendix.append({"h": "How the camera was identified", "paras": [p for p in paras if p], "table": {"cols": ["Evidence", "Field", "Value", "Source"], "rows": [[e["kind"], e["field"], e["value"], e["source"]] for e in ev], "fmt": {2: "wrap"}}})
    cardname = j.get("card_label") or j["source_name"]
    meta = [("Project", proj["name"]), ("Day", "D%02d · %s" % (day["n"], _day_nice(day["date"]))), ("Card", cardname), ("Offloaded", j.get("started") or "")]
    return {"level": "card", "ref": "job%d" % job_id, "project": proj["name"], "kind": "Card report", "name": cardname, "title": "Card report · %s" % cardname, "meta": meta,
            "subtitle": "%s · D%02d %s · %s" % (proj["name"], day["n"], day["date"], (cam or {}).get("label") or (det or {}).get("label") or "camera not resolved"),
            "flags": flags, "sections": sec, "appendix": appendix, "project_id": proj["id"]}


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
    return {"level": "day", "ref": "day%d" % day_id, "project": proj["name"], "title": "Shooting day report - D%02d" % day["n"], "kind": "Shooting day report", "name": "D%02d" % day["n"], "meta": [("Project", proj["name"]), ("Date", day["date"]), ("Cards", len(jobs)), ("Total size", _fmt_b(tot))], "subtitle": "%s · %s" % (proj["name"], day["date"]),
            "flags": (["Cards outstanding: " + "; ".join(outstanding)] if outstanding else []), "project_id": proj["id"],
            "sections": [{"h": "Totals", "kv": [("Cards", len(jobs)), ("Files", files), ("Total size", _fmt_b(tot)), ("Day status", day["status"]), ("Cleared to format in the camera", "%d of %d cards" % (n_cleared, n_verified))]},
                         {"h": "Cards", "table": {"cols": ["Camera", "Card", "Roll", "Operator", "Files", "Size", "Status", "Cleared"], "rows": rows}},
                         *_day_stats(day_id),
                         {"h": "Free space per drive", "table": {"cols": ["Copy", "Drive", "Capacity", "Free"], "rows": drives}},
                         *_day_objects(day_id),
                         *_seq_sections(proj["id"]),
                         {"h": "Errors and warnings", "paras": errs or ["None."]},
                         {"h": "Hand-off checklist", "paras": ["[%s] %s" % ("x" if ok else " ", t) for t, ok in check]}]}


def _seq_sections(project_id):
    """The project's card-title sequence breaks (unexplained in amber, explained with who, when and why); empty when there are none or the check is unavailable."""
    try:
        from . import safetyreport
        sec = safetyreport.sequence_section(project_id)
        return [sec] if sec else []
    except Exception:
        return []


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
    return {"level": "project", "ref": "project%d" % project_id, "project": proj["name"], "title": "Project report", "kind": "Project report", "name": proj["name"], "meta": [("Project", proj["name"]), ("Shooting days", len(days))], "subtitle": proj["name"], "flags": [], "project_id": project_id,
            "sections": [*_seq_sections(project_id), {"h": "Totals", "kv": [("Shooting days", len(days)), ("Cards", sum(d["cards"] for d in days)), ("Total size", _fmt_b(sum(d["b"] for d in days)))]},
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
    return {"level": "clip", "ref": "job%d-%s" % (job_id, _safe(rel)), "project": m.get("project") or "", "title": "Clip report", "kind": "Clip report", "name": os.path.basename(rel), "meta": [("Project", m.get("project") or ""), ("Day", m.get("shooting_day") or ""), ("Card", (m.get("card") or {}).get("label") or ""), ("Camera", (m.get("camera") or {}).get("label") or "")], "subtitle": rel, "flags": [t["note"]] if t.get("note") else [],
            "sections": [{"h": "Clip", "kv": kv}, *obj_sec], "project_id": db.one("SELECT project_id p FROM job WHERE id=?", (job_id,))["p"], "thumb": c and c.get("thumb")}


# ---------- renderers -------------------------------------------------------
# The HTML and the PDF of EVERY report are drawn by dit/reportdoc.py (the 2T5 house document style). CSS and the helpers stay importable from here.
from . import reportdoc
CSS = reportdoc.CSS


def _clip_cols(roles):
    return ["", "Clip", "Size", "Duration", "TC in", "TC out", "fps", "Codec", "Res", "Camera", "Lens", "Checksum"] + ["Copy " + r for r in roles]


def render_html(doc):
    return reportdoc.render_html(doc)


def render_pdf(doc):
    return reportdoc.render_pdf(doc)


def render_csv(doc):
    from . import csvout                                  # (csvout imports reports2, which imports this module: so here, at call time)
    b = io.StringIO(); w = csvout.safe_writer(csv.writer(b))
    for s in list(doc["sections"]) + list(doc.get("appendix") or []):          # the appendix (full paths, every file with its checksum, the evidence) is in the CSV too
        if s.get("clips") is not None:
            w.writerow([s["h"]])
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
        for root, sub in drive_roots:                           # also on the copy drives: <drive>/<project>/01-DOCs/DIT-REPORTs/
            try:
                nm = os.path.basename(root.rstrip("/"))
                if guard.is_drive_copy(nm) and lvl in ("day", "project"):
                    continue                                 # the Drive-copy volume (Drive copy): only the job's own reports, once; no day / project revisions there
                if guard.prove(root): continue
                if projroot.old_layout_holds(root, doc["project"]): continue          # still in the old _DIT-OFFLOADS layout: no second project folder at the root
                d = guard.safe_mkdirs(root, "%s/%s/%s" % (doc["project"], projroot.REPORTS_DIR, lvl))        # <drive>/<project>/01-DOCs/DIT-REPORTs/<level>/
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
    """<drive>/<project>/01-DOCs/DIT-HANDOVER/D01_date/ : ALE, CSV, report (PDF+HTML), media paths, MHL list. Written to every connected assigned drive."""
    day = db.one("SELECT * FROM shoot_day WHERE id=?", (day_id,))
    proj = db.one("SELECT * FROM project WHERE id=?", (day["project_id"],))
    doc = day_doc(day_id)
    ale_data, ale_warn = ale_for_day(day_id, True)
    files = {"%s_D%02d.ale" % (_safe(proj["name"]), day["n"]): ale_data, "day_report.pdf": render_pdf(doc), "day_report.html": render_html(doc), "day_report.csv": render_csv(doc)}
    from . import csvout
    paths = io.StringIO(); w = csvout.safe_writer(csv.writer(paths)); w.writerow(["job", "copy", "path"])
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
        if guard.prove(root) or projroot.old_layout_holds(root, proj["name"]): continue
        d = guard.safe_mkdirs(root, "%s/%s/D%02d_%s" % (proj["name"], projroot.HANDOVER_DIR, day["n"], day["date"]))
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
