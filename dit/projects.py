"""Projects, shooting days, cameras, the card roster, drive assignment. Plain functions over the database; each change is audited."""
from __future__ import annotations
import re, time
from . import db, audit
from .chain import PROJECT_RE


class Refused(ValueError):
    pass


def create_project(name, client="", descr="", daily_gb=200):
    name = (name or "").strip().upper()
    if not PROJECT_RE.match(name):
        raise Refused("project names look like YYYY-MM-CLIENTCODE-DESCRIPTION, upper case, hyphens (for example 2026-11-ACME-COMMERCIAL)")
    if db.one("SELECT 1 FROM project WHERE name=?", (name,)):
        raise Refused("that project already exists")
    pid = db.run("INSERT INTO project(name,client,descr,created,daily_gb) VALUES(?,?,?,?,?)", (name, client, descr, db.now(), float(daily_gb or 200)))
    audit.log("project_created", project=name)
    return pid


def set_active(pid):
    p = db.one("SELECT * FROM project WHERE id=?", (pid,))
    if not p: raise Refused("unknown project")
    if p.get("deleted_at") and (not p.get("restored_at") or p["restored_at"] < p["deleted_at"]):
        raise Refused("that project was deleted: restore it first")
    db.set_setting("active_project_id", pid)
    audit.log("project_active", project=p["name"])


def add_day(pid, date=None, label=""):
    date = date or time.strftime("%Y-%m-%d")
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date): raise Refused("date must be YYYY-MM-DD")
    n = db.one("SELECT COALESCE(MAX(n),0) m FROM shoot_day WHERE project_id=?", (pid,))["m"] + 1
    db.run("UPDATE shoot_day SET status='closed', closed=? WHERE project_id=? AND status='open' AND date!=?", (db.now(), pid, date))
    did = db.run("INSERT INTO shoot_day(project_id,n,date,label) VALUES(?,?,?,?)", (pid, n, date, label))
    audit.log("day_added", project_id=pid, n=n, date=date)
    from . import dual
    dual.renumber_days(pid)                                  # dual-active: day number is derived from the date
    return did


def add_camera(pid, label, brand="", model="", body_serial="", gear_uid=None, operator="", formats="", colour="", body_match_ok=False, lenses=(), model_id=None):
    label = (label or "").strip()
    if not label: raise Refused("a camera needs a name such as Cam A")
    if db.one("SELECT 1 FROM camera WHERE project_id=? AND label=?", (pid, label)): raise Refused("that camera name is taken in this project")
    from . import cameras
    cm = cameras.by_id(model_id) if model_id else None
    if model_id and not cm: raise Refused("unknown camera model " + str(model_id))
    if cm:                                                   # picked from the built-in catalogue: fill what was left blank
        brand, model, formats = brand or cm["brand"], model or cm["model"], formats or cm["formats"]
    if gear_uid and not (body_serial or "").strip():             # an Assets unit is a shortcut: it fills in the serial when Assets has one
        g = db.one("SELECT serial FROM gear WHERE uid=?", (gear_uid,))
        body_serial = (g or {}).get("serial") or ""
    cid = db.run("INSERT INTO camera(project_id,label,brand,model,body_serial,body_match_ok,gear_uid,operator,formats,colour,model_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, label, brand, model, (body_serial or "").strip() or None, int(bool(body_match_ok)), gear_uid, operator, formats, colour, model_id or None))
    for l in lenses:
        db.run("INSERT OR IGNORE INTO camera_lens(camera_id,gear_uid) VALUES(?,?)", (cid, l))
    audit.log("camera_added", project_id=pid, label=label, model_id=model_id)
    return cid


def add_card(pid, camera_id, card_label, operator="", serial="", volume_uuid="", volume_name="", brand="", model="", capacity=None, gear_uid=None):
    if not (card_label or "").strip(): raise Refused("a card needs a label such as B02")
    cid = db.run("INSERT INTO card(project_id,camera_id,operator,card_label,brand,model,serial,capacity,volume_uuid,volume_name,gear_uid,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, camera_id, operator, card_label.strip(), brand, model, serial or None, capacity, volume_uuid or None, volume_name or None, gear_uid, db.now()))
    audit.log("card_registered", project_id=pid, card=card_label)
    return cid


def assign_drive(drive_id, pid, role, force=False):
    if role not in ("A", "B", "D"): raise Refused("role is A, B or D (Drive copy)")
    d = db.one("SELECT * FROM drive WHERE id=?", (drive_id,))
    if not d: raise Refused("unknown drive")
    from . import config
    from . import guard
    if guard.excluded_name(d["name"]) or guard.excluded_uuid(d.get("volume_uuid")): raise Refused("%s is excluded: never a card, never a target" % d["name"])
    if (role == "D") != guard.is_drive_copy(d["name"]):
        raise Refused("role D (Drive copy) is for %s only, and %s can only be the Drive copy" % (config.DRIVE_COPY_VOLUME, config.DRIVE_COPY_VOLUME))
    if guard.is_drive_copy(d["name"]) and not db.get_setting("drive_copy_enabled", False):
        raise Refused("Drive copy is switched off: turn on 'drive_copy_enabled' in the settings to use it")
    other = db.one("SELECT p.name FROM drive_assign a JOIN project p ON p.id=a.project_id WHERE a.drive_id=? AND a.project_id!=?", (drive_id, pid))
    if other and not force:
        raise Refused("%s belongs to %s. Assign it here anyway only if that project is finished (the reason is logged)." % (d["name"], other["name"]))
    mine = db.one("SELECT role FROM drive_assign WHERE drive_id=? AND project_id=?", (drive_id, pid))
    if mine and mine["role"] != role:
        raise Refused("%s is already Copy %s of this project" % (d["name"], mine["role"]))
    db.run("DELETE FROM drive_assign WHERE project_id=? AND role=?", (pid, role))        # a slot assignment, not media
    db.run("INSERT INTO drive_assign(drive_id,project_id,role,created) VALUES(?,?,?,?)", (drive_id, pid, role, db.now()))
    audit.log("drive_assigned", drive=d["name"], project_id=pid, role=role, forced=bool(other))


def days_left(drive_id, pid, free_bytes):
    p = db.one("SELECT daily_gb FROM project WHERE id=?", (pid,))
    done = db.q("SELECT COALESCE(SUM(j.total_bytes),0) b FROM job j JOIN shoot_day d ON d.id=j.day_id WHERE j.project_id=? AND d.status='closed' GROUP BY d.id", (pid,))
    avg = (sum(x["b"] for x in done) / len(done)) if done else p["daily_gb"] * 1e9
    margin = float(db.get_setting("day_margin", 0.10))
    return int(max(0, (free_bytes * (1 - margin)) // avg)) if avg else None, bool(not done)
