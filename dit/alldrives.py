"""EVERY drive the app knows, in one list.

Read-only. Sources, all already in the app: the remembered roles (drive_choice), the backup-drive rows (drive), what the Hub has mounted right now (hub.vols) and the last free-space
note this Mac made. Nothing is scanned: a drive that is not plugged in is described from what is stored, and a drive set to Off limits is never stat'ed, listed or read (name and
role only). Nothing here changes a role: that is a click in the app window (POST /api/drives/<key>/role, human only).

role      what he set / what it is                              selectable as a backup target
card      Camera card                                           no
backup    Backup drive (stored role 'target')                   yes
ignore    Ignore                                                no (change the role first)
off_limits Off limits                                           no, never read
system    this Mac's own system disk (boot / internal), derived  no, not editable
choose    plugged in or seen, no answer yet                     yes (the popup asks)
"""
from __future__ import annotations
import json, os, time
from . import choice, db, guard, unmounted

NOTE_KEY = "drive_last_free"            # setting (this Mac only): {identity: {free, total, at, mac}}


def _mac():
    try:
        from . import node
        return node.display_name()
    except Exception:
        return None


def _identity(uuid, key):
    return (uuid or "").upper() or key


def remember_free(uuid, key, free, total):
    """Called when a drive is plugged in or polled: the last known free space and when this Mac saw it. One small write, only when the numbers changed noticeably."""
    ident = _identity(uuid, key)
    try:
        notes = db.get_setting(NOTE_KEY, {}) or {}
        old = notes.get(ident)
        if old and abs((old.get("free") or 0) - free) < 50 * 1024 * 1024 and time.time() - old.get("ts", 0) < 3600:
            return
        notes[ident] = {"free": int(free), "total": int(total or 0), "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "ts": time.time(), "mac": _mac() or "this Mac"}
        db.set_setting(NOTE_KEY, notes)
    except Exception:
        pass


def _fmt_protected(name, uuid, serial, fn=None):
    """fn is handed in by server.py (the only caller that may import dit.driveformat, tests/test_never_format.py): True / False, or None when it cannot say."""
    try:
        return bool(fn(name, uuid, serial)) if fn else None
    except Exception:
        return None


def _row_by_identity(rows, uuid, serial, name):
    """The drive_choice row for this identity without changing anything: UUID first, then a usable serial with the same name."""
    u = (uuid or "").upper()
    if u:
        for r in rows.values():
            if (r.get("volume_uuid") or "").upper() == u:
                return r
    if choice.usable_serial(serial):
        m = [r for r in rows.values() if r.get("serial") == serial and choice._norm(r.get("name")) == choice._norm(name)]
        if len(m) == 1:
            return m[0]
    return None


def listing(hub, fmt_protected=None, fresh=False):
    notes = db.get_setting(NOTE_KEY, {}) or {}
    rows = {r["drive_key"]: r for r in db.q("SELECT * FROM drive_choice")}
    drives_by_uuid = {(d["volume_uuid"] or "").upper(): d for d in db.q("SELECT * FROM drive") if d.get("volume_uuid")}
    assigns = {}
    for a in db.q("SELECT a.role, a.drive_id, p.name project FROM drive_assign a JOIN project p ON p.id=a.project_id"):
        assigns.setdefault(a["drive_id"], []).append("Copy %s of %s" % (a["role"], a["project"]))
    with hub.lock:
        vols = {m: dict(v) for m, v in hub.vols.items()}
    try:
        unm = unmounted.snapshot(fresh=fresh)                  # connected but not mounted (cache; a stale cache refreshes in the background, this call never waits for diskutil)
    except Exception:
        unm = []
    out, seen_keys = [], set()
    try:                                       # this Mac's own disk is always in the list, labelled, never selectable
        import shutil
        du = shutil.disk_usage("/")
        out.append({"key": "boot", "name": "This Mac's system disk", "role": "system", "plugged_in": True, "mount": "/", "capacity": du.total, "free": du.free, "free_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "free_is_last_known": False, "format_protected": True, "last_seen": None, "last_seen_mac": "this Mac", "selectable_as_target": False, "why": "This Mac's system disk. It cannot be chosen.", "uuid": None,
                    "assigned": [], "can_change_role": False, "group": "other"})
    except OSError:
        pass

    def entry(name, key, uuid, serial, capacity, role, mount, kind, row, v):
        off = role == "off_limits"
        free = free_at = mac = None
        if mount and not off and role != "system":
            try:
                import shutil
                du = shutil.disk_usage(mount)
                free, capacity = du.free, capacity or du.total
                free_at = time.strftime("%Y-%m-%dT%H:%M:%S")
                remember_free(uuid, key, du.free, du.total)
            except OSError:
                pass
        if free is None and not off:
            n = notes.get(_identity(uuid, key))
            if n:
                free, free_at, mac = n.get("free"), n.get("at"), n.get("mac")
        last_seen = (row or {}).get("last_seen")
        d = drives_by_uuid.get((uuid or "").upper())
        why = None
        if role == "off_limits":
            why = "Off limits: the app never reads, scans, copies to or writes this drive."
        elif role == "system":
            why = "This Mac's system disk. It cannot be chosen."
        elif role == "ignore":
            why = "Ignored: the app does not use it. Change its role to use it."
        elif role == "card":
            why = "Camera card: its files are copied to the backup drives."
        prot = _fmt_protected(name, uuid, serial, fmt_protected)
        cb = choice.name_blocked(name) if name else None
        drow = d
        selectable = role in ("backup", "choose") and not (kind == "system")
        state, device = ("ready" if mount else "absent"), None
        if not mount and role not in ("off_limits", "system"):
            hit = unmounted.match(unm, uuid, name)
            if hit:
                state, device = "unmounted", hit["device"]
        mountable = state == "unmounted" and role in ("backup", "choose", "ignore") and not unmounted.never_offer(name)
        return {"state": state, "mountable": bool(mountable), "device": device, "kind": kind, "key": key, "name": name, "role": role, "plugged_in": bool(mount), "mount": None if off else mount, "capacity": None if off else capacity,
                "chosen_at": (row or {}).get("chosen_at"), "free": free, "free_at": free_at, "free_is_last_known": bool(free is not None and not mount),
                "format_protected": prot, "last_seen": last_seen, "last_seen_mac": mac if mac else (("this Mac" if mount else None)),
                "selectable_as_target": bool(selectable), "card_allowed": cb is None, "card_blocked_why": cb, "drive_id": (drow or {}).get("id"), "why": why, "uuid": None if off else uuid, "assigned": assigns.get((d or {}).get("id"), []),
                "can_change_role": role != "system" and str(key).startswith(("k", "d:")), "group": "main" if role in ("backup", "choose", "card") else "other"}

    # 1) what is plugged in right now
    for m, v in sorted(vols.items()):
        name = v.get("name") or os.path.basename(m.rstrip("/"))
        uuid, serial = v.get("volume_uuid"), v.get("hw_serial")
        key = v.get("drive_key")
        row = rows.get(key) if key else None
        if row is None:
            row = _row_by_identity(rows, uuid, serial, name)       # a plugged-in drive whose volume has no key yet but whose remembered answer exists
            key = row["drive_key"] if row else key
        if row is None and v.get("role") in ("ignore", "off_limits"):          # held by name before it was ever probed: find its seeded / chosen row by name
            row = next((r for r in rows.values() if r.get("name") and guard._norm(r["name"]) == guard._norm(name)), None)
            key = row["drive_key"] if row else key
        k = v.get("kind")
        if row:
            role = {"target": "backup", "card": "card", "ignore": "ignore", "off_limits": "off_limits"}[row["role"]]
        elif k == "system" and v.get("role") in ("ignore", "off_limits"):
            role = v["role"]
        elif k == "system":
            role = "system"
        elif k == "card":
            role = "card"
        elif k == "drive":
            role = "backup"
        else:
            role = "choose"
        key = key or ("v:" + (uuid or name))
        seen_keys.add(key)
        out.append(entry(name, key, uuid, serial, v.get("capacity"), role, m, k, row, v))
    # 2) known but not plugged in
    for key, r in rows.items():
        if key in seen_keys:
            continue
        role = {"target": "backup", "card": "card", "ignore": "ignore", "off_limits": "off_limits"}[r["role"]]
        out.append(entry(r["name"] or "(unnamed drive)", key, r["volume_uuid"], r["serial"], r["size"] or None, role, None, None, r, None))
        seen_keys.add(key)
    # 3) backup-drive rows (drive table) that have no remembered role at all
    known_uuids = {(x["uuid"] or "").upper() for x in out if x["uuid"]}
    for u, d in drives_by_uuid.items():
        if u in known_uuids or str(d["name"]).startswith("ZZZ-AUTO-DELETE"):
            continue
        if _row_by_identity(rows, d["volume_uuid"], d.get("hw_serial"), d["name"]):
            continue                          # it HAS a remembered role (listed above or in step 2): the stale drive-table row must not list it again as a drive with no answer
        e = entry(d["name"], "d:%s" % d["id"], d["volume_uuid"], d.get("hw_serial"), d.get("capacity"), "choose", None, None, {"last_seen": d.get("last_seen")}, None)
        # A row of the old drive table is NOT a chosen role: it only says this drive was prepared with a DIT marker (by an older build, or by the dit agent's tests). Showing it as "Backup"
        # claimed a choice nobody made (2026-11-10: the MacBook listed STUDIO-ARCHIVE-A / STUDIO-VAULT-B / STUDIO-SYS-04 as Backup while the mini, where they are plugged in, said "choose").
        e["why"] = "Registered as a backup drive on %s by an earlier build. No role has been chosen for it: plug it in and choose." % str(d.get("first_seen") or "")[:10]
        out.append(e)
    order = {"backup": 0, "choose": 1, "card": 2, "ignore": 3, "off_limits": 4, "system": 5}
    out.sort(key=lambda x: (x["group"] != "main", order.get(x["role"], 9), not x["plugged_in"], (x["name"] or "").lower()))
    return {"drives": out, "options": backup_options(out), "mac": _mac(), "now": time.strftime("%Y-%m-%dT%H:%M:%S")}


_STATE_ORDER = {"ready": 0, "unmounted": 1, "absent": 2}


def backup_options(lst):
    """What the Copy A / Copy B dropdowns list.

    group 'backup'  every drive with the Backup role (or no answer yet but a drive row) that can be a target, ready first, then connected-not-mounted, then not plugged in.
    group 'other'   known drives that are not Backup yet (no answer, or Ignore). Choosing one sets its role to Backup through the existing role route, then assigns it (needs_role).
    Never offered: camera cards, Off limits, this Mac's system disk, the STUDIO-SYS-* system drives, the Drive-copy volume. Nothing here blocks: a drive that is not mounted is still
    listed (with its state), so he can mount it, or choose it for later."""
    out = []
    for d in lst:
        name, role = d.get("name"), d.get("role")
        if d.get("key") == "boot" or role in ("card", "off_limits", "system") or unmounted.never_offer(name) or d.get("kind") == "system" and role != "ignore":
            continue
        if d.get("selectable_as_target") and (role == "backup" or role == "choose" and d.get("drive_id")):
            group = "backup"                       # Backup role (or prepared, no answer yet): a drive row exists when it was plugged in as a drive
        elif role in ("choose", "ignore", "backup"):
            group = "other"
        else:
            continue
        needs_role = bool(group == "other" or not d.get("drive_id"))
        out.append({"key": d["key"], "drive_id": d.get("drive_id"), "name": name, "role": role, "group": group, "state": d.get("state") or ("ready" if d.get("plugged_in") else "absent"),
                    "plugged_in": bool(d.get("plugged_in")), "mountable": bool(d.get("mountable")), "free": d.get("free"), "free_at": d.get("free_at"),
                    "free_is_last_known": bool(d.get("free_is_last_known")), "needs_role": needs_role, "capacity": d.get("capacity")})
    out.sort(key=lambda x: (x["group"] != "backup", _STATE_ORDER.get(x["state"], 3), (x["name"] or "").lower()))
    return out
