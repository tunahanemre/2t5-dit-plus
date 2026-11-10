"""The file browser's data about COPIED CARDS (docs/BROWSER-API.md). Read-only: it reads DIT+'s own database (jobs, job_file, clip records), never a card and never a drive.
cards()        every offload (a copied card), newest first, as a short row for the browser's sidebar
card_files(id) the files of ONE copied card as the browser's file rows (same shape as the index rows: name, path, size, mtime, icon, facts, thumb, where_now)"""
from __future__ import annotations
import json, os, urllib.parse
from . import db, mediafacts, truth, visible

MAX_FILES = 20000


def cards(project=None, limit=300):
    limit = max(1, min(int(limit), 1000))
    args = []
    sql = ("SELECT j.id job_id, j.state, (CASE WHEN " + truth.copied_sql("j") + " THEN 1 ELSE 0 END) copied, j.card_label, j.source_name, j.roll, j.total_files, j.total_bytes, j.created, j.finished, j.project_id, p.name project, d.n day_n, d.date day_date, cam.label camera "
           "FROM job j JOIN project p ON p.id=j.project_id LEFT JOIN shoot_day d ON d.id=j.day_id LEFT JOIN camera cam ON cam.id=j.camera_id WHERE " + visible.live_job_sql("j"))
    if project not in (None, ""):
        sql += " AND j.project_id=?"; args.append(int(project))
    sql += " ORDER BY j.id DESC LIMIT ?"; args.append(limit)
    out, pending = [], []
    for r in db.q(sql, args):
        r["name"] = r["card_label"] or r["source_name"] or ("Card %d" % r["job_id"])
        r["thumbs"] = None
        r["copied"] = bool(r["copied"])
        r["status"] = truth.state_label(r["state"], r["copied"])
        (out if r["copied"] else pending).append(r)           # "Copied cards" holds ONLY a card with a verified copy; everything else shows its true state in its own group
    return {"cards": out, "not_copied": [p for p in pending if p["state"] != "cancelled"]}


def card_files(job_id):
    j = db.one("SELECT j.id, j.state, j.card_label, j.source_name, j.total_files, j.total_bytes, j.finished, j.project_id FROM job j WHERE j.id=? AND " + visible.live_job_sql("j"), (int(job_id),))
    if not j:
        raise LookupError("no such copied card")
    rows = db.q("SELECT f.rel, f.size, f.mtime_ns, (SELECT GROUP_CONCAT(role||':'||state) FROM job_file_dest d WHERE d.job_id=f.job_id AND d.rel=f.rel) copies, c.meta_json, c.thumb "
                "FROM job_file f LEFT JOIN clip c ON c.job_id=f.job_id AND c.rel=f.rel WHERE f.job_id=? ORDER BY f.rel LIMIT ?", (int(job_id), MAX_FILES + 1))
    capped = len(rows) > MAX_FILES
    out = []
    for r in rows[:MAX_FILES]:
        rel = r["rel"]
        name = os.path.basename(rel)
        t = {}
        if r["meta_json"]:
            try:
                t = (json.loads(r["meta_json"]).get("technical") or {})
            except ValueError:
                t = {}
        w, h = t.get("width"), t.get("height")
        facts = {"codec": t.get("codec"), "duration": t.get("duration"), "width": w, "height": h, "resolution": ("%sx%s" % (w, h)) if w and h else None,
                 "res_label": mediafacts.res_label(mediafacts._int(w), mediafacts._int(h)), "fps": t.get("fps"), "audio": t.get("audio"), "timecode": t.get("timecode"), "source": "offload"} if t else None
        copies = [x.split(":", 1) for x in (r["copies"] or "").split(",") if ":" in x]
        out.append({"name": name, "path": rel, "size": r["size"], "mtime": int(r["mtime_ns"] // 1_000_000_000) if r["mtime_ns"] else None, "job_id": j["id"],
                    "icon": mediafacts.icon_for(name), "facts": facts,
                    "thumb": ("/api/thumb/%d/%s" % (j["id"], urllib.parse.quote(rel))) if r["thumb"] else None,
                    "copies": [{"role": a, "state": b} for a, b in copies]})
    return {"card": {"job_id": j["id"], "name": j["card_label"] or j["source_name"], "state": j["state"], "files": j["total_files"], "bytes": j["total_bytes"], "finished": j["finished"]},
            "files": out, "capped": capped}


def live_waiting_cards(hub, project=None):
    """Cards plugged in right now that have NO job and are not copied: rows for "Not copied yet" with the real first blocker, in this order:
      1. no project picked      -> "Waiting: no project picked"
      2. no backup drive chosen -> "Waiting: no backup drive"
      3. otherwise              -> "Not started: press Start"
    With or without an active project. job_id is None. Reads the hub's in-memory volumes only; no card is touched."""
    proj = hub.active_project()
    if proj and project not in (None, "") and int(project) != proj["id"]:
        return []
    ready = bool(proj and hub.backup_ready(proj["id"])[0])
    out = []
    with hub.lock:
        vols = list(hub.vols.values())
    for v in vols:
        if v.get("kind") != "card":
            continue
        if hub.find_job_for(v):                                          # it has a job: the job rows carry its state
            continue
        if proj and not hub.card_awaiting(v):                            # a project is set and the card is being identified / started right now: not a waiting card yet
            continue
        status = "Waiting: no project picked" if not proj else ("Waiting: no backup drive" if not ready else "Not started: press Start")
        out.append({"job_id": None, "state": "waiting_copy", "card_label": None, "source_name": v.get("name"), "name": v.get("name"), "roll": None, "total_files": 0, "total_bytes": 0, "created": None,
                    "finished": None, "project_id": proj["id"] if proj else None, "project": proj["name"] if proj else "", "day_n": None, "day_date": None, "camera": None, "thumbs": None, "copied": False,
                    "status": status, "live": True})
    return out
