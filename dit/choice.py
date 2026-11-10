"""Every drive seen for the first time on THIS Mac asks the user once.

First sight of a volume (not the data volume, not the boot disk): state `needs_choice`. Nothing is remounted, no job is made, nothing is written; only the
root listing is read (the same shallow, read-only look classify() already took) to offer a suggestion. The user answers with one click:
card / target / ignore. The answer is remembered by the most stable identity the reader exposes:

  * the volume UUID, or
  * the USB bridge / media serial (diskutil does not print it; it comes from the I/O Registry, see drive_detect) TOGETHER WITH the volume name.

Match rule (find): the UUID alone, or the serial plus the same name. So a card reformatted in the camera (new UUID, same reader, camera gives it the
same label) is still the remembered card; a drive reformatted under another label asks again. That is deliberate: asking again is cheap, taking
the wrong volume for a card is not.

Since 2026-11-10 this table IS replicated between the Macs (dual.SHARED / STAMPED): the role of a drive is his and is the same on both. Roles are card / target (backup) / ignore / off_limits.
"""
from __future__ import annotations
import hashlib, logging, os, re, subprocess, time
from . import audit, config, db, guard

log = logging.getLogger("dit.choice")
ROLES = ("card", "target", "ignore", "off_limits")          # off_limits: the app never reads, scans, copies to or writes it (2026-11-10). Set only from the app window.


def refresh_registry():
    """Load the roles that exclude a drive into guard (the in-memory view of this table): every Off limits row, and the default Ignore rows (source 'default', matched by name until the drive is
    first seen and adopts its UUID). A plain Ignore he chose for one card is matched by the normal remembered-drive logic (UUID / serial), never by name."""
    names, uuids = {}, {}
    for r in db.q("SELECT name, volume_uuid, role, source FROM drive_choice WHERE role='off_limits' OR (role='ignore' AND source='default')"):
        dc = bool(r["name"]) and guard.is_drive_copy(r["name"])
        if r["name"]:
            names[_norm(r["name"])] = (r["role"], dc)
        if r["volume_uuid"]:
            uuids[r["volume_uuid"].upper()] = (r["role"], dc)
    guard.set_registry(names, uuids)


def seed_roles():
    """ONCE per database (setting role_seed_v2): the defaults of today's rules, written as ordinary drive_choice rows that he can change in the app. Reads only the old env lists
    (DIT_EXCLUDED_VOLUMES / DIT_EXCLUDED_UUIDS / DIT_OFF_LIMITS_VOLUMES / DIT_DRIVE_COPY_VOLUME); touches no volume.
      * the excluded STUDIO-SYS-01 volume ("STUDIO-SYS-01 is excluded always as a DIT target")  -> Ignore
      * the Drive-copy volume STUDIO-SYS-02 (the live Google Drive mirror, Show only)   -> Ignore
      * A001 ("a001 is off limits": never read, list, scan or write)             -> Off limits (by name and by the excluded UUID)
    Everything else (the four Seagates, STUDIO-SYS-03, STUDIO-SYS-04, ARCH05 ...) is NOT seeded: the popup asks. A later choice of his is never overwritten: a row that exists is left alone, and the
    flag means this never runs again."""
    if db.one("SELECT value FROM setting WHERE key='role_seed_v2'"):
        refresh_registry()
        return 0
    off = {x.lower() for x in config.OFF_LIMITS_VOLUMES}
    n = 0

    def add(key, role, name, uuid=None):
        nonlocal n
        if db.one("SELECT 1 FROM drive_choice WHERE drive_key=? OR (volume_uuid IS NOT NULL AND volume_uuid=?) OR (source='default' AND lower(name)=lower(?))", (key, uuid or "-", name or "-")):
            return
        db.run("INSERT INTO drive_choice(drive_key,role,name,serial,volume_uuid,size,fs,family,source,chosen_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
               (key, role, name, None, uuid, 0, None, None, "default", db.now(), None))
        n += 1
    off_names = [x for x in config.EXCLUDED_VOLUMES if x.lower() in off]
    for u in config.EXCLUDED_UUIDS:
        add("k" + hashlib.sha1(("seed|uuid|" + u).encode()).hexdigest()[:14], "off_limits", off_names[0] if off_names else None, u)
    for nm in config.EXCLUDED_VOLUMES:
        add("k" + hashlib.sha1(("seed|name|" + _norm(nm)).encode()).hexdigest()[:14], "off_limits" if nm.lower() in off else "ignore", nm)
    if config.DRIVE_COPY_VOLUME:
        add("k" + hashlib.sha1(("seed|name|" + _norm(config.DRIVE_COPY_VOLUME)).encode()).hexdigest()[:14], "ignore", config.DRIVE_COPY_VOLUME)
    db.set_setting("role_seed_v2", db.now())
    audit.log("drive_roles_seeded", rows=n)
    refresh_registry()
    return n


def repair_stale_system_ignores_once():
    """ONCE (setting role_repair_v2). Before this build a 2T5- name or a vault marker made a drive 'system, never a backup drive'; a click on Ignore at the popup (the only way out)
    left an Ignore row for it. Those rows are not his decision about the drive: delete the Ignore rows (source 'user') of drives named in the old DIT_SYSTEM_VOLUMES list so the app asks again
    ("choose"). The SEEDED rows (STUDIO-SYS-01, STUDIO-SYS-02, A001) and every row of another role are untouched. Each deleted row goes in full to the audit log (restore: INSERT it back)."""
    if db.one("SELECT value FROM setting WHERE key='role_repair_v2'"):
        return 0
    if not config.SYSTEM_VOLUMES:
        return 0
    n = 0
    for r in db.q("SELECT * FROM drive_choice WHERE role='ignore' AND source='user'"):
        if guard.system_volume_name(r["name"]) and not guard.is_drive_copy(r["name"]) and not guard.legacy_excluded_name(r["name"]):
            audit.log("drive_choice_repair", drive=r["name"], key=r["drive_key"], row={k: r[k] for k in r.keys()}, why="an Ignore left over from the old 'system drive' rule; the app asks again")
            db.run("DELETE FROM drive_choice WHERE drive_key=?", (r["drive_key"],))
            n += 1
    db.set_setting("role_repair_v2", db.now())
    audit.log("drive_roles_repaired", cleared=n)
    refresh_registry()
    return n
SMALL_CARD_MAX = 512 * 10**9          # an empty volume up to this size is offered as a card; a bigger one as a backup drive


# ---- identity -----------------------------------------------------------------------------------------------------------------------------
def _norm(name):
    return guard.base_name(name or "").strip().lower()


def make_key(v):
    """A stable id for the API and the table. serial+name when the reader exposes a serial, else the volume UUID, else name+capacity (weakest)."""
    if v.get("volume_uuid"):
        raw = "uuid|" + v["volume_uuid"]
    elif usable_serial(v.get("hw_serial")):
        raw = "hw|%s|%s" % (v["hw_serial"], _norm(v.get("name")))
    else:
        raw = "name|%s|%s" % (_norm(v.get("name")), v.get("capacity") or 0)
    return "k" + hashlib.sha1(raw.encode()).hexdigest()[:14]


_KNOWN_DUMMY_SERIALS = {"123456789", "1234567890", "12345678901", "123456789012", "0123456789ab", "0123456789abcdef", "000000000000", "ffffffffffff", "none", "null", "unknown", "n/a"}


def usable_serial(s):
    """False for a serial that cheap USB bridges share between unrelated drives: empty, short, one repeated character, a counting run, or a known dummy."""
    s = (str(s) if s else "").strip().lower()
    if len(s) < 6 or s in _KNOWN_DUMMY_SERIALS or len(set(s)) == 1:
        return False
    if s.isdigit() and all((int(b) - int(a)) % 10 in (1, 9) for a, b in zip(s, s[1:])):
        return False
    return True


def _layout_fits(row, v):
    """Does the volume that just came in still look like the role that was remembered for a drive with this serial and name but a different UUID?
    card: it has a card layout now, or it is empty and about the same size (a card reformatted in the camera). ignore / target: it has NO card layout
    (a real card must never be skipped on an old Ignore, and a stranger must never inherit a Card answer)."""
    is_card = (v.get("was_kind") or v.get("kind")) == "card" or bool(v.get("family"))
    if row["role"] != "card":
        return not is_card
    if is_card:
        return True
    names = _root_names(v.get("mount"))
    size, was = v.get("capacity") or 0, row["size"] or 0
    return names == [] and was > 0 and size > 0 and abs(size - was) <= 0.03 * was


def find(v):
    """The remembered row for this volume, or None. UUID first, then serial + same name (only for a serial that really names one drive, and a layout that still
    fits the old answer), then (no UUID, no serial) name + capacity."""
    if v.get("volume_uuid"):
        r = db.one("SELECT * FROM drive_choice WHERE volume_uuid=?", (v["volume_uuid"],))
        if r:
            return r
    if v.get("name"):
        r = db.one("SELECT * FROM drive_choice WHERE source='default' AND volume_uuid IS NULL AND lower(name)=?", (_norm(v["name"]),))
        if r:                                                 # a seeded default (STUDIO-SYS-01, STUDIO-SYS-02 ...) meets its drive for the first time: it learns the drive's UUID and serial, the role stays
            db.run("UPDATE drive_choice SET volume_uuid=?, serial=COALESCE(?,serial), size=?, fs=? WHERE drive_key=?", (v.get("volume_uuid"), v.get("hw_serial"), v.get("capacity"), v.get("fs"), r["drive_key"]))
            r = db.one("SELECT * FROM drive_choice WHERE drive_key=?", (r["drive_key"],))
            refresh_registry()
            return r
    if usable_serial(v.get("hw_serial")):
        rows = db.q("SELECT * FROM drive_choice WHERE serial=? AND lower(name)=?", (v["hw_serial"], _norm(v.get("name"))))
        if len(db.q("SELECT 1 FROM drive_choice WHERE serial=?", (v["hw_serial"],))) <= 1 and len(rows) == 1 and _layout_fits(rows[0], v):
            return rows[0]
    if not v.get("volume_uuid") and not usable_serial(v.get("hw_serial")):
        return db.one("SELECT * FROM drive_choice WHERE serial IS NULL AND volume_uuid IS NULL AND lower(name)=? AND size=?", (_norm(v.get("name")), v.get("capacity") or 0))
    return None


# ---- rules ---------------------------------------------------------------------------------------------------------------------------------
def card_blocked(v):
    """Why this volume can never be chosen as a card (plain words), or None. The hotfix rules: 2T5-*, 4TE##, the system volumes, any .2t5- marker, a DIT drive sentinel."""
    m = v.get("mount")
    if guard.system_volume_name(v.get("name"), v.get("volume_name")):
        return "it is one of your system volumes"
    never = guard.never_card_reason(m, v.get("name"), v.get("volume_name"), os.path.basename((m or "").rstrip("/")))
    if never:
        return never
    if m and (guard.sentinel_of(m) or guard.system_sentinel(m)):
        return "it carries a 2T5 drive marker"
    return None


def _root_names(m):
    try:
        return [n for n in os.listdir(m) if not n.startswith(".") and n not in ("System Volume Information", "$RECYCLE.BIN", "lost+found")]
    except OSError:
        return None


def suggest(v, kind, why):
    """-> (suggestion, plain-words why). Shallow: root listing only."""
    blocked = card_blocked(v)
    if blocked:
        return "target", "This looks like one of your own storage drives (%s), not a camera card. Use it as a backup drive, or choose Ignore." % blocked
    if kind == "card":
        return "card", "It has a camera card layout%s." % ((" (" + v["family"] + ")") if v.get("family") else "")
    if kind == "drive":
        return "target", "It has a DIT backup-drive marker, so it was prepared as a backup drive before."
    names = _root_names(v.get("mount"))
    cap = v.get("capacity") or 0
    if names == [] and 0 < cap <= SMALL_CARD_MAX:
        return None, "It is empty, so it could be a new camera card or a new backup drive. Choose which."      # no default: Enter must not pick for him
    if cap >= 10**12:
        return "target", "It is a large drive with no camera files: a backup drive?"
    return "ignore", "No camera card files found at the top of this drive. Choose Card only if it is a camera or recorder card."


def target_blocked(v):
    """Why this volume can never be a backup drive (the system-drive text), or None. The UI contract: target_allowed / target_blocked_why (2026-11-09)."""
    return guard.system_refusal(v.get("mount"), v.get("name"), v.get("volume_name"), uuid=v.get("volume_uuid"))


def pending_item(v):
    blocked = card_blocked(v)
    tb = target_blocked(v)
    return {"drive_key": v["drive_key"], "name": v.get("name"), "mount": v.get("mount"), "size": v.get("capacity"), "fs": v.get("fs"),
            "suggestion": v.get("suggestion"), "why": v.get("sug_why"), "card_family": v.get("family"), "seen_at": v.get("seen"),
            "card_allowed": blocked is None, "card_blocked_why": blocked, "target_allowed": tb is None, "target_blocked_why": tb}


# ---- remembered ----------------------------------------------------------------------------------------------------------------------------
def remember(v, role, source="user"):
    assert role in ROLES
    key = make_key(v)
    row = find(v)
    if row:
        key = row["drive_key"]
        db.run("UPDATE drive_choice SET role=?, name=?, serial=COALESCE(?,serial), volume_uuid=COALESCE(?,volume_uuid), size=?, fs=?, family=?, source=?, chosen_at=?, last_seen=? WHERE drive_key=?",
               (role, v.get("name"), v.get("hw_serial"), v.get("volume_uuid"), v.get("capacity"), v.get("fs"), v.get("family"), source, db.now(), db.now(), key))
    else:
        db.run("INSERT INTO drive_choice(drive_key,role,name,serial,volume_uuid,size,fs,family,source,chosen_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
               (key, role, v.get("name"), v.get("hw_serial"), v.get("volume_uuid"), v.get("capacity"), v.get("fs"), v.get("family"), source, db.now(), db.now()))
    audit.log("drive_choice", drive=v.get("name"), key=key, role=role, source=source)
    refresh_registry()
    return key


def touch(row, v):
    """Re-attach of a remembered drive: refresh what may have changed (a reformat gives a new UUID; a rename a new label). The role stays."""
    db.run("UPDATE drive_choice SET name=?, volume_uuid=COALESCE(?,volume_uuid), serial=COALESCE(?,serial), size=?, fs=?, last_seen=? WHERE drive_key=?",
           (v.get("name"), v.get("volume_uuid"), v.get("hw_serial"), v.get("capacity"), v.get("fs"), db.now(), row["drive_key"]))


def set_role(key, role):
    if role not in ROLES:
        raise ValueError("role is card, target, ignore or off_limits")
    r = db.one("SELECT * FROM drive_choice WHERE drive_key=?", (key,))
    if not r:
        raise KeyError("no remembered drive %s" % key)
    db.run("UPDATE drive_choice SET role=?, source='user', chosen_at=? WHERE drive_key=?", (role, db.now(), key))
    audit.log("drive_choice", drive=r["name"], key=key, role=role, source="user", was=r["role"])
    refresh_registry()
    return r


def forget(key):
    r = db.one("SELECT * FROM drive_choice WHERE drive_key=?", (key,))
    if not r:
        raise KeyError("no remembered drive %s" % key)
    db.run("DELETE FROM drive_choice WHERE drive_key=?", (key,))        # a remembered answer, not media; the drive row and its project assignments stay as they were
    audit.log("drive_forgotten", drive=r["name"], key=key, was=r["role"])
    refresh_registry()
    return r


def remembered(hub=None):
    out = []
    for r in db.q("SELECT * FROM drive_choice ORDER BY name, drive_key"):
        att = None
        if hub is not None:
            for m, v in hub.vols.items():
                if v.get("drive_key") == r["drive_key"]:
                    att = m
        av = hub.vols.get(att) if (hub is not None and att) else None
        tb = target_blocked(av) if av else guard.system_refusal(None, r["name"], uuid=r["volume_uuid"])
        out.append({"drive_key": r["drive_key"], "name": r["name"], "role": r["role"], "size": r["size"], "fs": r["fs"], "serial": r["serial"], "volume_uuid": r["volume_uuid"],
                    "source": r["source"], "chosen_at": r["chosen_at"], "last_seen": r["last_seen"], "attached": att is not None, "mount": att,
                    "card_allowed": name_blocked(r["name"]) is None, "card_blocked_why": name_blocked(r["name"]),
                    "target_allowed": tb is None, "target_blocked_why": tb})
    return out


def name_blocked(name):
    """The name-only form of card_blocked (for a drive that is not plugged in)."""
    if guard.system_volume_name(name):
        return "it is one of your system volumes"
    if config.never_card_name(guard.base_name(name or "")):
        return "named drive %s" % guard.base_name(name)
    return None


# ---- deploy seeding ------------------------------------------------------------------------------------------------------------------------
def seed_once():
    """Once per Mac, on the first start of a build that has this feature. Touches no volume (database rows only).
    Drives already registered here as backup targets count as remembered targets. card_start becomes 'auto' on a Mac that already has history
    (that is how it works today), 'ask' on a fresh one. Everything else asks once."""
    if db.one("SELECT value FROM setting WHERE key='drive_choice_seeded'"):
        return 0
    n = 0
    for d in db.q("SELECT * FROM drive"):
        # only a drive that was really used as a backup drive: it carries the DIT marker or a finished copy went to it. Never a 2T5-* / 4TE## or system volume.
        used = d["sentinel_id"] or db.one("SELECT 1 FROM job_dest WHERE drive_id=? AND state='complete' LIMIT 1", (d["id"],))
        if not used or name_blocked(d["name"]):
            continue
        if db.one("SELECT 1 FROM drive_choice WHERE (volume_uuid IS NOT NULL AND volume_uuid=?) OR (serial IS NOT NULL AND serial=? AND lower(name)=lower(?))", (d["volume_uuid"], d["hw_serial"], d["name"])):
            continue
        db.run("INSERT INTO drive_choice(drive_key,role,name,serial,volume_uuid,size,fs,family,source,chosen_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
               (make_key({"volume_uuid": d["volume_uuid"], "hw_serial": d["hw_serial"], "name": d["name"], "capacity": d["capacity"]}), "target", d["name"], d["hw_serial"], d["volume_uuid"],
                d["capacity"], None, None, "seed", db.now(), d["last_seen"]))
        n += 1
    history = any(db.one("SELECT 1 FROM %s LIMIT 1" % t) for t in ("drive", "job", "project"))
    if db.one("SELECT value FROM setting WHERE key='card_start'") is None:
        db.set_setting("card_start", "auto" if history else "ask")
    db.set_setting("drive_choice_seeded", db.now())
    audit.log("drive_choice_seeded", targets=n, card_start=db.get_setting("card_start"))
    return n


def cleanup_seeded_once():
    """Once per Mac (setting drive_choice_cleanup_1). Before the B1 fix, seeding copied every old `drive` row into drive_choice as a 'target' answer, so system drives
    (system drives ...) were 'remembered as a backup drive'. Remove ONLY rows whose source is 'seed' AND which are a configured system volume
    (guard.system_volume_name) or an excluded volume (guard.excluded_name / excluded_uuid). NOT the card-name regex: a real backup drive that only matches the name rule keeps its answer.
    An answer the user gave (any other source) is never touched. Database rows only: no volume is read or written. drive_choice is local to a Mac (not in repl.TABLES / dual).

    With no system and no excluded volume configured (the maintainer env file is missing) NOTHING can be judged: return 0 and leave the flag UNSET, so the first start
    with the lists present cleans.

    RESTORE a removed row: every removed row goes in full to the audit log (action drive_choice_cleanup, field `row`). From that `row` dict run
        INSERT INTO drive_choice(drive_key,role,name,serial,volume_uuid,size,fs,family,source,chosen_at,last_seen) VALUES(:drive_key,:role,:name,:serial,:volume_uuid,:size,:fs,:family,:source,:chosen_at,:last_seen)
    (or Setup -> Drives -> choose the role again, which stores a user answer). The full row (serial, volume uuid) stays in the audit line on purpose: it is the only copy."""
    if db.one("SELECT value FROM setting WHERE key='drive_choice_cleanup_1'"):
        return 0
    if not config.SYSTEM_VOLUMES and not config.EXCLUDED_VOLUMES:
        log.warning("drive_choice cleanup skipped: no system or excluded volumes are configured (dit-maintainer.env missing?); it runs at the first start that has them")
        return 0
    n = 0
    for r in db.q("SELECT * FROM drive_choice WHERE source='seed'"):
        if not (guard.system_volume_name(r["name"]) or guard.excluded_name(r["name"]) or guard.excluded_uuid(r["volume_uuid"])):
            continue
        row = {k: r[k] for k in r.keys()}
        audit.log("drive_choice_cleanup", drive=r["name"], key=r["drive_key"], row=row, why="seeded as a backup drive by an old build; it is a system or excluded volume")
        db.run("DELETE FROM drive_choice WHERE drive_key=?", (r["drive_key"],))
        n += 1
    db.set_setting("drive_choice_cleanup_1", db.now())
    audit.log("drive_choice_cleanup_done", removed=n)
    return n


def cleanup_system_prompts_once():
    """Once per Mac (setting newdrive_system_cleanup_1). Builds before 2026-11-09 asked about system drives (system drives ...) and left `new_drive` alerts. Resolve (active=0)
    the ACTIVE new_drive alerts THIS Mac authored (node.slot_of(id) == node.slot(); slot -1 = not a node, every row is its own) whose drive is a system / excluded / Drive-copy volume.
    Matching is by NAME ONLY (the card_key of the alert, the normalised comparison): a volume that was excluded by UUID alone, or an old `unclass:*` alert, is not caught here.
    A row the OTHER Mac authored is left alone (it would be re-activated by its next ship anyway): state() and the door hide those at display time (api.hide_silent_new_drive).

    NEVER touches drive_choice: an answer the user gave (source 'user', e.g. role ignore) stays, and classifying a system volume does not depend on it. No volume is read or written.
    The flag is stamped only when BOTH the system and the excluded lists are non-empty (a half-set maintainer env file cannot judge): otherwise return 0 and leave it unset, so the first
    start with the full lists cleans.

    The UPDATE runs first, then the audit lists only the rows that really changed (field `row`, the whole row). RESTORE: `UPDATE alert SET active=1 WHERE id=<row.id>`."""
    from . import node
    if db.one("SELECT value FROM setting WHERE key='newdrive_system_cleanup_1'"):
        return 0
    if not (config.SYSTEM_VOLUMES and config.EXCLUDED_VOLUMES):
        log.warning("new_drive alert cleanup skipped: the system and excluded volume lists are not both configured (dit-maintainer.env missing or partial?); it runs at the first start that has them")
        return 0
    me = node.slot()
    mine = [r for r in db.q("SELECT * FROM alert WHERE kind='new_drive' AND active=1")
            if guard.silent_system(r["card_key"]) and (me < 0 or node.slot_of(r["id"]) == me)]
    changed = []
    for r in mine:
        db.run("UPDATE alert SET active=0 WHERE id=? AND active=1", (r["id"],))
        if not (db.one("SELECT active FROM alert WHERE id=?", (r["id"],)) or {"active": 1})["active"]:
            changed.append(r)
    for r in changed:
        audit.log("newdrive_system_cleanup", drive=r["card_key"], alert_id=r["id"], row={k: r[k] for k in r.keys()}, why="a system, excluded or Drive-copy volume is never asked about")
    db.set_setting("newdrive_system_cleanup_1", db.now())
    audit.log("newdrive_system_cleanup_done", resolved=len(changed))
    log.info("new_drive alert cleanup: %d alert(s) resolved", len(changed))
    return len(changed)


# ---- the macOS notification (an event, never polled) ---------------------------------------------------------------------------------------
def _osascript(title, text):
    if os.environ.get("DIT_NO_MACOS_NOTIFY"):
        return
    t = re.sub(r'[\\"\n\r]', " ", text)[:120]
    try:
        subprocess.run(["/usr/bin/osascript", "-e", 'display notification "%s" with title "%s"' % (t, re.sub(r'[\\"\n\r]', " ", title)[:60])], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass


NOTIFIER = _osascript


def macos_notify(name):
    try:
        NOTIFIER("New drive: choose what it is", name or "")
    except Exception:
        log.exception("macOS notification")
