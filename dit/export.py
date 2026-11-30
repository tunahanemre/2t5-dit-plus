"""User-run export: pick a report, a format and a scope (card, day or project), a filename preset and a folder. The folder is remembered.
Files written here are one-off deliveries for people; they are NOT the issued, revisioned reports (reports.issue) and never overwrite anything:
a clash gets -2, -3 ... Never a folder on the Drive-mirror volume, never a folder that does not exist (no mkdir -p onto an unproven path)."""
from __future__ import annotations
import os, re, time
from . import config, db, audit, reports, reports2, reports3, csvout, ale

REPORTS = ("clips", "thumbs", "contact", "shootday", "volume", "ale")
FORMATS = {"clips": ("html", "pdf", "csv"), "thumbs": ("html", "pdf"), "contact": ("html", "pdf", "csv"), "shootday": ("html", "pdf"), "volume": ("html", "pdf", "csv"), "ale": ("ale",)}
NAMES = {"clips": "Clip Report", "thumbs": "Thumbnail Report", "contact": "Contact Print", "shootday": "Shooting Day Report", "volume": "Volume Report", "ale": "ALE"}
PRESETS = {"report-scope-date": "{report} - {scope} - {date}-{time}", "scope-report": "{scope} - {report}", "date-scope-report": "{date} - {scope} - {report}", "project-scope-report-date": "{project} {scope} {report} {date}"}


def _safe(s):
    return re.sub(r"[^\w .,()+-]+", "_", str(s)).strip(" .") or "x"


CARD_ROOT_MARKS = ("DCIM", "PRIVATE", "CONTENTS", "XDROOT", "BPAV", "AVF_INFO", "MP_ROOT")      # a camera card's root folders: a volume that has one is a card


def on_camera_card(volume_root):
    """True when the volume at `volume_root` looks like a camera card (one place for the export folders of DIT+ and SYNC+)."""
    return any(os.path.exists(os.path.join(volume_root, m)) for m in CARD_ROOT_MARKS)


def folder_ok(folder):
    """-> error text or None."""
    if not folder or not os.path.isabs(folder):
        return "choose a full folder path"
    if not os.path.isdir(folder):
        return "that folder does not exist (it is not created for you)"
    real = os.path.realpath(folder)
    from . import guard
    vol_root = config.VOLUMES.rstrip("/") + "/"
    if real.startswith(vol_root):
        top = real[len(vol_root):].split("/")[0]
        if guard.is_drive_copy(top) and not db.get_setting("drive_copy_enabled", False):
            return guard.PROTECTED_DRIVE_TEXT
        if guard.excluded_name(top):
            return "%s is excluded (never written to)" % top
        if guard.excluded_uuid(guard.volume_uuid(os.path.join(vol_root, top))):
            return "%s is excluded (never written to)" % top
        if on_camera_card(os.path.join(vol_root, top)):
            return "choose a folder that is not on a camera card"
    if not os.access(real, os.W_OK):
        return "that folder is not writable"
    return None


def remembered_folder():
    f = db.get_setting("export_folder", None)
    return f if f and not folder_ok(f) else config.path("exports")


def scope_jobs(scope):
    k = scope.get("kind")
    if k == "clip":                                              # chosen clips: {"kind": "clip", "clips": [{"job_id": 3, "rel": "A007/C0001.MP4"}, ...]}
        jobs = sorted({int(c["job_id"]) for c in scope.get("clips") or []})
        n = len(scope.get("clips") or [])
        if not jobs:
            raise ValueError("no clips chosen")
        return jobs, ("%d clips" % n) if n != 1 else os.path.splitext(os.path.basename(scope["clips"][0]["rel"]))[0]
    i = int(scope["id"])
    if k == "job":
        return [i], db.one("SELECT COALESCE(card_label, source_name) l FROM job WHERE id=?", (i,))["l"]
    if k == "day":
        d = db.one("SELECT n, date FROM shoot_day WHERE id=?", (i,))
        return [r["id"] for r in db.q("SELECT id FROM job WHERE day_id=? ORDER BY id", (i,))], "D%02d %s" % (d["n"], d["date"])
    if k == "project":
        return [r["id"] for r in db.q("SELECT id FROM job WHERE project_id=? ORDER BY id", (i,))], db.one("SELECT name FROM project WHERE id=?", (i,))["name"]
    raise ValueError("scope kind must be job, day or project")


def filename(preset, report, scope_label, project, fmt, now=None, template=None):
    t = time.localtime(now) if now else time.localtime()
    tpl = template or PRESETS.get(preset or "report-scope-date") or PRESETS["report-scope-date"]
    vals = {"report": NAMES.get(report, report), "scope": scope_label, "project": project, "date": time.strftime("%Y-%m-%d", t), "time": time.strftime("%H%M", t)}
    base = re.sub(r"\{([^{}]*)\}", lambda m: str(vals.get(m.group(1), "")), tpl)          # plain placeholders only: no attribute access, an unknown one is empty (audit L5)
    return _safe(base) + "." + fmt


def _write(folder, name, data):
    stem, ext = os.path.splitext(name)
    k = 1
    while True:
        p = os.path.join(folder, name if k == 1 else "%s-%d%s" % (stem, k, ext))
        try:
            with open(p, "xb") as f:                         # exclusive: never overwrites
                f.write(data)
            return p
        except FileExistsError:
            k += 1


def _volume_csv(doc, opts):
    tree = [s for s in doc["sections"] if s.get("tree")][0]["tree"]
    types = [s for s in doc["sections"] if s.get("tree")][0]["hash_types"]
    rows = []
    def walk(n, path):
        f = n["file"]
        if f:
            rows.append([path, n["name"], f["size"], f["source"]] + [(f["hashes"].get(t) or "") for t in types])
        for k in n["kids"]:
            walk(k, (path + "/" if path else "") + k["name"] if not k["file"] else path)
    for k in tree["kids"]:
        walk(k, k["name"] if not k["file"] else "")
    return csvout.render(["Path", "Clip", "Size", "Source"] + types, rows, opts)


def run(spec):
    """spec: {report, format, scope{kind,id}, layout, opts{...report options...}, csv{...}, ale{...}, folder, filename_preset, filename_template, role}. -> {files: [...], warnings: [...], folder}"""
    rep, fmt = spec["report"], spec["format"]
    if rep not in REPORTS or fmt not in FORMATS[rep]:
        raise ValueError("%s cannot be exported as %s (allowed: %s)" % (rep, fmt, ", ".join(FORMATS.get(rep, ()))))
    folder = spec.get("folder") or remembered_folder()
    if not spec.get("folder") and not os.path.isdir(folder):
        config.makedirs(folder)                              # only our own internal default exports folder
    why = folder_ok(folder)
    if why:
        raise ValueError(why)
    jobs, label = scope_jobs(spec["scope"])
    if not jobs:
        raise ValueError("nothing in that scope yet")
    opts, layout = dict(spec.get("opts") or {}), spec.get("layout") or "Standard"
    if spec["scope"].get("kind") == "clip":
        only = {}
        for c in spec["scope"]["clips"]:
            only.setdefault(int(c["job_id"]), set()).add(c["rel"])
        opts["only"] = only
    if opts.get("only_sound"):                               # the Sound log: only offloads that hold sound files
        jobs = [j for j in jobs if any('"sound"' in (c["meta_json"] or "") for c in db.q("SELECT meta_json FROM clip WHERE job_id=?", (j,)))]
        if not jobs:
            raise ValueError("no sound files in that scope yet")
    pid = db.one("SELECT project_id p FROM job WHERE id=?", (jobs[0],))["p"]
    pname = db.one("SELECT name FROM project WHERE id=?", (pid,))["name"]
    nm = lambda lab: filename(spec.get("filename_preset"), rep, lab, pname, fmt if fmt != "ale" else "ale", template=spec.get("filename_template"))
    files, warns = [], []
    if rep == "ale":
        data, warns = ale.build(jobs, {**(spec.get("ale") or {}), **({"only": opts["only"]} if "only" in opts else {})})
        files.append(_write(folder, nm(label), data))
    elif rep == "shootday":
        days = [spec["scope"]["id"]] if spec["scope"]["kind"] == "day" else [r["id"] for r in db.q("SELECT DISTINCT day_id id FROM job WHERE id IN (%s)" % ",".join("?" * len(jobs)), jobs)]
        for d in days:
            lab = label if spec["scope"]["kind"] == "day" else "D%02d" % db.one("SELECT n FROM shoot_day WHERE id=?", (d,))["n"]
            files.append(_write(folder, nm(lab), reports.RENDER[fmt](reports3.shootday_doc(int(d), opts))))
    elif fmt == "csv" and rep in ("clips", "contact"):
        cols, rows = None, []
        for j in jobs:
            c, r = csvout.clip_rows(j, layout, opts)
            cols = cols or c; rows += r
        files.append(_write(folder, nm(label), csvout.render(cols, rows, spec.get("csv"))))
    else:
        for j in jobs:
            lab = label if len(jobs) == 1 else "%s %s" % (label, db.one("SELECT COALESCE(card_label, source_name) l FROM job WHERE id=?", (j,))["l"])
            if rep == "clips": doc = reports2.clips_doc(j, layout, opts)
            elif rep == "thumbs": doc = reports2.thumb_doc(j, opts=opts)
            elif rep == "contact": doc = reports3.contact_doc(j, opts)
            else: doc = reports2.volume_doc(j, spec.get("role") or "A", opts)
            data = _volume_csv(doc, spec.get("csv")) if (rep == "volume" and fmt == "csv") else reports.RENDER[fmt](doc)
            files.append(_write(folder, nm(lab), data))
    if os.path.realpath(folder) != os.path.realpath(config.path("exports")):
        db.set_setting("export_folder", folder)               # remembered for next time
    audit.log("export_run", report=rep, format=fmt, scope=spec["scope"], files=files)
    return {"files": files, "warnings": warns, "folder": folder, "open_after": bool(spec.get("open_after"))}
