"""Projects, shooting days, cameras, the card roster, drive assignment. Plain functions over the database; each change is audited."""
from __future__ import annotations
import re, time, unicodedata
from . import db, audit
from .chain import PROJECT_RE

ILLEGAL_FOLDER_RE = re.compile(r"[/\\:*?\"<>|\x00-\x1f\x7f]")
RESERVED_FOLDER_RE = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$", re.IGNORECASE)
_INTERNAL_FOLDERS = {"_REPORTS", "_HANDOVER", "_REPORT", "_QUARANTINE", "_player", "_UNRESOLVED", "_METADATA", "_DIT-OFFLOADS"}
_TR_UPPER = str.maketrans({"ç": "C", "Ç": "C", "ğ": "G", "Ğ": "G", "ı": "I", "İ": "I", "ö": "O", "Ö": "O", "ş": "S", "Ş": "S", "ü": "U", "Ü": "U"})


def sanitize_project_name(raw, ym=None):
    """Clean a raw string into a legal macOS/exFAT folder name while keeping the user's words and casing."""
    s = unicodedata.normalize("NFC", str(raw or ""))
    s = "".join("-" if ILLEGAL_FOLDER_RE.match(c) or unicodedata.category(c) in ("Cf", "Cc") else c for c in s)
    s = re.sub(r"\s+", " ", s).strip(" .")[:120].strip(" .")
    if s and (RESERVED_FOLDER_RE.match(s) or s in _INTERNAL_FOLDERS):
        s = (s[:118] + "-1").strip(" .")
    return s or ("%s-PROJECT" % (ym or time.strftime("%Y-%m")))


def house_format_name(raw, ym=None):
    """Auto-format into 2T5 house style: YYYY-MM-UPPER-HYPHENS."""
    s = str(raw or "").translate(_TR_UPPER)
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch)).upper().strip()
    m = re.match(r"^(\d{4})[-_\s]+(0[1-9]|1[0-2])(?:[-_\s]+(.*))?$", s)
    prefix = "%s-%s" % (m.group(1), m.group(2)) if m else (ym or time.strftime("%Y-%m"))
    rest = (m.group(3) or "") if m else s
    rest = re.sub(r"[^A-Z0-9]+", "-", rest).strip("-") or "PROJECT"
    return ("%s-%s" % (prefix, rest))[:120].rstrip("-")


def validate_project_name(raw):
    """Accept any name usable as a folder on macOS and exFAT, keeping the user's casing and spaces. Reject only truly unusable folder names."""
    s = unicodedata.normalize("NFC", str(raw or "")).strip()
    if not s:
        raise Refused("Type a project name first.")
    if s in (".", "..") or s.startswith(".") or s.endswith("."):
        raise Refused("Folder names cannot start or end with a dot. Try %s." % sanitize_project_name(s))
    if ILLEGAL_FOLDER_RE.search(s) or any(unicodedata.category(c) in ("Cf", "Cc") for c in s):
        raise Refused("Folder names cannot contain / \\ : * ? \" < > |. Try %s." % sanitize_project_name(s))
    if RESERVED_FOLDER_RE.match(s) or s in _INTERNAL_FOLDERS:
        raise Refused("%s is a reserved folder name. Try %s." % (s, sanitize_project_name(s)))
    if len(s) > 120 or len(s.encode("utf-8")) > 200:
        raise Refused("Project name is too long (120 characters at most).")
    return s


class Refused(ValueError):
    pass


class RefusedForce(Refused):
    """A refusal his own second step overrules (the request again with force true): the route answers can_force and the page offers the button."""


# Project details: all optional, stored on the project row (details_json) so they replicate with it.
# `client` and `notes` are the project's own columns; the cameras are the project's camera list (Setup -> Cameras), never copied here.
DETAIL_FIELDS = ("company", "producer", "director", "dop", "dit", "first_ac", "location")
DETAIL_LABELS = {"company": "Production company", "client": "Client", "producer": "Producer", "director": "Director", "dop": "DOP", "dit": "DIT", "first_ac": "1st AC / camera assistant",
                 "location": "Location", "notes": "Notes"}
REMEMBER = ("company", "dit", "dop")          # pre-filled as plain values in the next new project (no suggestion popup)
MAX_LEN = {"notes": 2000}


def _clean(v, key):
    return " ".join(str(v or "").split())[: MAX_LEN.get(key, 200)] if key != "notes" else str(v or "").strip()[: MAX_LEN["notes"]]


def clean_details(d):
    """{company, producer, director, dop, dit, first_ac, location}: only the known keys, trimmed, blank allowed."""
    d = d or {}
    return {k: _clean(d.get(k), k) for k in DETAIL_FIELDS}


def details(pid):
    """Everything the project form shows: the seven detail fields plus client and notes (all strings, '' when empty)."""
    import json as _json
    p = db.one("SELECT client, notes, details_json FROM project WHERE id=?", (pid,))
    if not p:
        raise Refused("unknown project")
    try:
        d = _json.loads(p.get("details_json") or "{}")
    except ValueError:
        d = {}
    out = {k: str(d.get(k) or "") for k in DETAIL_FIELDS}
    out["client"], out["notes"] = p.get("client") or "", p.get("notes") or ""
    return out


def defaults():
    """The values a NEW project form starts with: the last company, DIT and DOP that were saved on any project (this Mac)."""
    return {k: str(db.get_setting("last_" + k, "") or "") for k in REMEMBER}


def _remember(d):
    for k in REMEMBER:
        if d.get(k):
            db.set_setting("last_" + k, d[k])


def update_details(pid, fields):
    """Edit at any time (never blocked by a running copy): the given keys change, the rest stay. Name never changes here. Replicates (the project row is a stamped shared row)."""
    import json as _json
    p = db.one("SELECT details_json FROM project WHERE id=?", (pid,))
    if not p:
        raise Refused("unknown project")
    try:
        raw_dj = _json.loads(p.get("details_json") or "{}")
    except ValueError:
        raw_dj = {}
    cur = details(pid)
    new = {**cur, **{k: _clean(v, k) for k, v in (fields or {}).items() if k in DETAIL_FIELDS + ("client", "notes")}}
    kept = {k: new[k] for k in DETAIL_FIELDS}
    if raw_dj.get("report"):
        kept["report"] = raw_dj["report"]
    dj = _json.dumps(kept)
    db.run("UPDATE project SET client=?, notes=?, details_json=? WHERE id=?", (new["client"][:200], new["notes"] or None, dj, pid))
    _remember(new)
    audit.log("project_details", project_id=pid, fields=sorted(k for k in new if new[k] != cur.get(k)))
    return new


REPORT_ROLE_FIELDS = ("second_camera_assistant", "data_manager", "sound_mixer", "script_supervisor", "copyright")


def report_defaults(pid):
    """Per-project report defaults stored on the project row (preset, layout, contact, extra Production Info roles)."""
    import json as _json
    p = db.one("SELECT details_json FROM project WHERE id=?", (pid,))
    if not p:
        raise Refused("unknown project")
    try:
        r = (_json.loads(p.get("details_json") or "{}") or {}).get("report") or {}
    except ValueError:
        r = {}
    roles = r.get("roles") or {}
    return {
        "preset": str(r.get("preset") or ""),
        "layout": str(r.get("layout") or ""),
        "contact": str(r.get("contact") or ""),
        "roles": {k: str(roles.get(k) or "") for k in REPORT_ROLE_FIELDS},
    }


def update_report_defaults(pid, data):
    """Save per-project report defaults onto project.details_json so they replicate with the project."""
    import json as _json
    from . import reports2
    p = db.one("SELECT details_json FROM project WHERE id=?", (pid,))
    if not p:
        raise Refused("unknown project")
    try:
        dj = _json.loads(p.get("details_json") or "{}") or {}
    except ValueError:
        dj = {}
    d = data or {}
    preset = _clean(d.get("preset", ""), "preset")
    if preset and preset not in reports2.presets():
        raise Refused("unknown report preset: " + preset)
    layout = _clean(d.get("layout", ""), "layout")
    if layout and layout not in reports2.layouts():
        raise Refused("unknown report layout: " + layout)
    contact = _clean(d.get("contact", ""), "contact")
    in_roles = d.get("roles") or {}
    roles = {k: _clean(in_roles.get(k, ""), k) for k in REPORT_ROLE_FIELDS}
    rep = {"preset": preset, "layout": layout, "contact": contact, "roles": {k: v for k, v in roles.items() if v}}
    if any([preset, layout, contact, rep["roles"]]):
        dj["report"] = rep
    else:
        dj.pop("report", None)
    db.run("UPDATE project SET details_json=? WHERE id=?", (_json.dumps(dj) if any(dj.values()) else None, pid))
    audit.log("project_report_defaults", project_id=pid, preset=preset, layout=layout)
    return report_defaults(pid)


def refusal_log_line(reason, body, headers, when=None):
    """One line of server evidence for a REFUSED POST /api/project (showed with the name still in the field). Time, the refusal text, the length of the
    name the server received, the body KEYS (values are never logged, except the name itself), the User-Agent (WKWebView app vs browser) and the Referer."""
    b = body if isinstance(body, dict) else {}
    nm = b.get("name")
    g = lambda k: (headers.get(k) if headers is not None else None) or "-"
    return "project create refused at %s: %s | name_len=%s name=%r | body_keys=%s | user_agent=%s | referer=%s" % (
        when or time.strftime("%Y-%m-%dT%H:%M:%S"), reason, len(str(nm)) if nm is not None else "missing", (str(nm)[:120] if nm is not None else None),
        ",".join(sorted(str(k) for k in b)) or "-", g("User-Agent"), g("Referer"))


def create_project(name, client="", descr="", daily_gb=200, details=None, notes=""):
    name = validate_project_name(name)
    ex = db.one("SELECT * FROM project WHERE lower(name)=lower(?)", (name,))
    if ex:
        is_del = bool(ex.get("deleted_at") and (not ex.get("restored_at") or ex["restored_at"] < ex["deleted_at"]))
        raise Refused("that project already exists (in Deleted projects: restore it below)" if is_del else "that project already exists")
    import json as _json
    dd = clean_details(details)
    pid = db.run("INSERT INTO project(name,client,descr,created,daily_gb,notes,details_json) VALUES(?,?,?,?,?,?,?)", (name, client, descr, db.now(), float(daily_gb or 200), _clean(notes, "notes") or None,
                 _json.dumps(dd) if any(dd.values()) else None))
    _remember(dd)
    audit.log("project_created", project=name)
    try:
        from . import foldertree
        foldertree.seed_new_project(pid)               # a new project starts from the default folder template (2T5) unless the setting says 'legacy'
    except Exception:
        import logging
        logging.getLogger("dit.projects").exception("seed folder structure")
    return pid


def rename_project(pid, name):
    """Rename a project at any time. Folders already copied on backup drives stay untouched; new offloads and reports use the new name."""
    p = db.one("SELECT * FROM project WHERE id=?", (pid,))
    if not p:
        raise Refused("unknown project")
    if p.get("deleted_at") and (not p.get("restored_at") or p["restored_at"] < p["deleted_at"]):
        raise Refused("that project was deleted: restore it first")
    new = validate_project_name(name)
    old = p["name"]
    if new == old:
        return {"id": pid, "old_name": old, "name": new, "has_offloads": False}
    ex = db.one("SELECT * FROM project WHERE lower(name)=lower(?) AND id!=?", (new, pid))
    if ex:
        is_del = bool(ex.get("deleted_at") and (not ex.get("restored_at") or ex["restored_at"] < ex["deleted_at"]))
        raise Refused("that project already exists (in Deleted projects: restore it below)" if is_del else "that project already exists")
    has_offloads = db.one("SELECT 1 FROM job WHERE project_id=? AND state!='cancelled' LIMIT 1", (pid,)) is not None
    db.run("UPDATE project SET name=? WHERE id=?", (new, pid))
    audit.log("project_renamed", project_id=pid, old=old, name=new)
    return {"id": pid, "old_name": old, "name": new, "has_offloads": has_offloads}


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


def next_camera_label(pid):
    """The first free 'Cam A', 'Cam B' ... of a project (used by the one-step 'add the detected camera' offer)."""
    have = {r["label"] for r in db.q("SELECT label FROM camera WHERE project_id=?", (pid,))}
    for i in range(26):
        lab = "Cam " + chr(65 + i)
        if lab not in have:
            return lab
    return "Cam %d" % (len(have) + 1)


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
    from . import foldertree
    slug = foldertree.slug_of(label)                         # the camera name used in folder names (BMD6K): two cameras of a project never share one
    if foldertree.camera_slug_taken(pid, slug):
        raise Refused("Another camera already uses %s in folder names. Pick a different camera name." % slug)
    cid = db.run("INSERT INTO camera(project_id,label,brand,model,body_serial,body_match_ok,gear_uid,operator,formats,colour,model_id,slug) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, label, brand, model, (body_serial or "").strip() or None, int(bool(body_match_ok)), gear_uid, operator, formats, colour, model_id or None, slug))
    for l in lenses:
        db.run("INSERT OR IGNORE INTO camera_lens(camera_id,gear_uid) VALUES(?,?)", (cid, l))
    audit.log("camera_added", project_id=pid, label=label, model_id=model_id)
    return cid


def camera_slug_locked(camera_id):
    """True once a card of this camera has been offloaded: its folder name stays as it is."""
    return db.one("SELECT 1 FROM job WHERE camera_id=? AND state!='cancelled' LIMIT 1", (camera_id,)) is not None


def set_camera_slug(camera_id, slug, confirm=False):
    """Change the camera name used in folder names. Uppercase A-Z and 0-9 only, unique in the project. After the first offload it needs confirm=True: old folders stay as they are."""
    from . import foldertree
    cam = db.one("SELECT * FROM camera WHERE id=?", (camera_id,))
    if not cam:
        raise Refused("unknown camera")
    slug = (slug or "").strip().upper()
    import re as _re
    if not _re.match(r"^[A-Z0-9]{1,12}$", slug):
        raise Refused("Use 1 to 12 letters A-Z and digits 0-9.")
    if foldertree.camera_slug_taken(cam["project_id"], slug, camera_id):
        raise Refused("Another camera already uses %s in folder names. Pick a different camera name." % slug)
    if cam.get("slug") and cam["slug"] != slug and camera_slug_locked(camera_id) and not confirm:
        raise Refused("%s has offloads. A new name starts a new folder name; old folders stay." % cam["slug"])
    db.run("UPDATE camera SET slug=? WHERE id=?", (slug, camera_id))
    audit.log("camera_slug", camera_id=camera_id, slug=slug)
    return slug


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
    from . import alldrives
    rr = alldrives._row_by_identity({r["drive_key"]: r for r in db.q("SELECT * FROM drive_choice")}, d.get("volume_uuid"), d.get("hw_serial"), d["name"])
    if rr and not guard.is_drive_copy(d["name"]) and rr["role"] in ("ignore", "off_limits", "card"):
        raise Refused("%s is set to %s, so it is not offered as a backup drive. Open the Drives tab and set it to Backup drive, then choose it again." % (d["name"], {"ignore": "Ignore", "off_limits": "Off limits", "card": "Camera card"}[rr["role"]]))
    if (role == "D") != guard.is_drive_copy(d["name"]):
        raise Refused("role D (Drive copy) is for %s only, and %s can only be the Drive copy" % (config.DRIVE_COPY_VOLUME, config.DRIVE_COPY_VOLUME))
    if guard.is_drive_copy(d["name"]) and not db.get_setting("drive_copy_enabled", False):
        raise Refused("Drive copy is switched off: turn on 'drive_copy_enabled' in the settings to use it")
    other = db.one("SELECT p.name FROM drive_assign a JOIN project p ON p.id=a.project_id WHERE a.drive_id=? AND a.project_id!=?", (drive_id, pid))
    if other and not force:
        raise RefusedForce("%s belongs to %s. Assign it here anyway only if that project is finished (the reason is logged)." % (d["name"], other["name"]))
    mine = db.one("SELECT role FROM drive_assign WHERE drive_id=? AND project_id=?", (drive_id, pid))
    if mine and mine["role"] != role:                      # moving a drive from Copy A to Copy B is his choice: the old slot is freed (a slot assignment, not media)
        db.run("DELETE FROM drive_assign WHERE project_id=? AND drive_id=?", (pid, drive_id))
        audit.log("drive_moved", drive=d["name"], project_id=pid, was=mine["role"], now=role)
    db.run("DELETE FROM drive_assign WHERE project_id=? AND role=?", (pid, role))        # a slot assignment, not media
    db.run("INSERT INTO drive_assign(drive_id,project_id,role,created) VALUES(?,?,?,?)", (drive_id, pid, role, db.now()))
    audit.log("drive_assigned", drive=d["name"], project_id=pid, role=role, forced=bool(other))


def unassign_drive(pid, role):
    """Take a drive out of Copy A / Copy B of a project (his undo of a wrong choice). Only the slot assignment goes; the drive, its role and every copied file stay. A copy that is running to it keeps its own destination."""
    if role not in ("A", "B", "D"): raise Refused("role is A, B or D")
    row = db.one("SELECT d.name FROM drive_assign a JOIN drive d ON d.id=a.drive_id WHERE a.project_id=? AND a.role=?", (pid, role))
    if not row: raise Refused("Copy %s has no drive in this project" % role)
    db.run("DELETE FROM drive_assign WHERE project_id=? AND role=?", (pid, role))
    audit.log("drive_unassigned", drive=row["name"], project_id=pid, role=role)
    return row["name"]


def days_left(drive_id, pid, free_bytes):
    p = db.one("SELECT daily_gb FROM project WHERE id=?", (pid,))
    done = db.q("SELECT COALESCE(SUM(j.total_bytes),0) b FROM job j JOIN shoot_day d ON d.id=j.day_id WHERE j.project_id=? AND d.status='closed' GROUP BY d.id", (pid,))
    avg = (sum(x["b"] for x in done) / len(done)) if done else p["daily_gb"] * 1e9
    margin = float(db.get_setting("day_margin", 0.10))
    return int(max(0, (free_bytes * (1 - margin)) // avg)) if avg else None, bool(not done)
