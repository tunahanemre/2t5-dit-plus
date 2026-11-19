"""What a paired phone may do to a job or a drive, and the plain-words "Safe / Not safe yet: why" for each (plan section 3.3).

Every check here is a READ: it answers {ok, why} so the phone can show the reason BEFORE the tap, with no internet (the Mac and the phone only talk to each other). The same function is run
again, on the server, when the action arrives; the page is never the rule.

  Stop      = the existing pause (halts at a file boundary, nothing is deleted, half-written `.partial` files stay)
  Restart   = the existing resume (only unfinished files are redone)
  Cancel    = the existing cancel_job, only for a job that has copied nothing
  Remove from list ("dismiss") = a flag in a per-Mac table (`job_dismiss`) that hides a stale job from the lists. No media file, copy, report, MHL, journal or audit line is touched.
  Eject     = door.eject_volume (`diskutil eject` only), after the strict preconditions below
  Start over = abandon a stopped job (it stays, marked cancelled / abandoned, its files stay) and copy the same card again into a NEW folder. Off until the owner switches it on.

Nothing in this file deletes, formats or erases anything.
"""
from __future__ import annotations
import time
from . import audit, db, door, driveformat, guard, node, phone, role as rolemod

STALE_STATES_DONE = ("failed", "cancelled")                       # old enough is enough
STALE_STATES_GONE = ("paused", "queued", "waiting", "blocked")     # old enough AND the card is no longer connected


def _ts_age_s(ts):
    """Seconds since a local-time stamp (db.now() writes local time)."""
    try:
        return max(0.0, time.time() - time.mktime(time.strptime((ts or "")[:19], "%Y-%m-%dT%H:%M:%S")))
    except (ValueError, TypeError):
        return None


def _human_age(s):
    if s is None:
        return "a while"
    return "%d min" % max(1, round(s / 60)) if s < 5400 else "%.1f hours" % (s / 3600)


def my_slot():
    s = node.slot()
    return s if s >= 0 else 0                       # a Mac that is not a group node has ids in range 0


def is_own(jid):
    """Job ids are per Mac (id >> 40 = the Mac's slot) and the other Mac's jobs replicate in. A job belongs to the Mac that made it: only that Mac acts on it."""
    return node.slot_of(jid) == my_slot()


def assert_own(jid):
    if not is_own(jid):
        raise door.Denied("That job belongs to the other Mac: use that Mac's own controls.", 409)


def stale_hours():
    try:
        return float(db.get_setting("phone_stale_hours", 6) or 6)
    except (TypeError, ValueError):
        return 6.0


def _ok(**k):
    return {"ok": True, "why": "", **k}


def _no(why, **k):
    return {"ok": False, "why": why, **k}


def copied(jid):
    """True when any file of the job was copied or verified, or a copy is complete: it is a real offload, never erased, never "just cancelled"."""
    if db.one("SELECT 1 FROM job_file_dest WHERE job_id=? AND state NOT IN ('pending','skipped') LIMIT 1", (jid,)) or db.one("SELECT 1 FROM job_dest WHERE job_id=? AND state='complete' LIMIT 1", (jid,)):
        return True
    j = db.one("SELECT state, started FROM job WHERE id=?", (jid,))
    return bool(j and j["state"] == "paused" and j["started"])            # stopped mid-way (a file may be half written under its .partial name while its row still says pending): a real offload, never "just cancelled" (F19)


def _label(j):
    return j.get("card_label") or j.get("source_name") or "Job %d" % j["id"]


# --------------------------------------------------------------------------------------------------------- remove from list
def last_activity_age_s(j):
    stamps = [j.get("finished"), j.get("started"), j.get("created")]
    r = db.one("SELECT MAX(verified_at) v FROM job_file_dest WHERE job_id=?", (j["id"],))
    if r and r["v"]:
        stamps.append(r["v"])
    r = db.one("SELECT MAX(finished) f FROM job_dest WHERE job_id=?", (j["id"],))
    if r and r["f"]:
        stamps.append(r["f"])
    ages = [a for a in (_ts_age_s(s) for s in stamps if s) if a is not None]
    return min(ages) if ages else None


def _source_connected(hub, j):
    sp = j.get("source_path")
    if sp and sp in getattr(hub, "vols", {}):
        v = hub.vols[sp]
        return not (j.get("source_uuid") and v.get("volume_uuid") and j["source_uuid"] != v["volume_uuid"])
    return any(j.get("source_uuid") and v.get("volume_uuid") == j["source_uuid"] for v in list(getattr(hub, "vols", {}).values()))


def stale_check(hub, j):
    """May this job come off the list? Stale means ALL of: failed / cancelled / stopped or waiting with its card gone; not running and no copy mid-write; no activity for `phone_stale_hours`
    (default 6 h); and not the only record of verified files that a report lists (that is history). -> {ok, why}"""
    jid = j["id"]
    if db.one("SELECT 1 FROM job_dismiss WHERE job_id=? AND restored IS NULL", (jid,)):
        return _no("It is already off the list.")
    st = j["state"]
    if jid in getattr(hub, "running", {}) or st == "running":
        return _no("It is still working. Stop it first.")
    if st == "done":
        return _no("It finished and is kept as history.")
    if st in ("mhl_error", "attention", "one_copy"):
        return _no("It still needs you (%s). It stays on the list until it is dealt with." % ("the MHL has to be redone" if st == "mhl_error" else "a copy is missing or failed"))
    if st not in STALE_STATES_DONE + STALE_STATES_GONE:
        return _no("A job in this state cannot be taken off the list.")
    hours = stale_hours()
    age = last_activity_age_s(j)
    if age is None or age < hours * 3600:
        return _no("It was active %s ago. A job can come off the list after %g hours without activity." % (_human_age(age), hours), age_s=age)
    if st in STALE_STATES_GONE and _source_connected(hub, j):
        return _no("Its card is still connected. Restart it or cancel it instead.")
    if db.one("SELECT 1 FROM job_file_dest WHERE job_id=? AND state='verified' LIMIT 1", (jid,)) and db.one("SELECT 1 FROM report WHERE level='card' AND ref=? LIMIT 1", ("job%d" % jid,)):
        return _no("Its verified files are listed in a report: it stays as history.")
    return _ok(age_s=age, hours=hours)


def dismiss(hub, jid, device=None, via="phone"):
    assert_own(jid)
    j = db.one("SELECT * FROM job WHERE id=?", (jid,))
    if not j:
        raise KeyError("no such job")
    c = stale_check(hub, j)
    if not c["ok"]:
        raise door.Denied(c["why"], 409)
    db.run("INSERT INTO job_dismiss(job_id, at, device, via, restored) VALUES(?,?,?,?,NULL) ON CONFLICT(job_id) DO UPDATE SET at=excluded.at, device=excluded.device, via=excluded.via, restored=NULL",
           (jid, db.now(), device, via))
    audit.log("job_dismissed", job=jid, card=_label(j), state=j["state"], note="record only: no file, copy, report or MHL touched")
    _bust()
    return {"ok": True, "job": jid, "undo_s": phone.UNDO_S if via == "phone" else None}


def undismiss(jid, device=None, via="phone"):
    assert_own(jid)
    r = db.one("SELECT * FROM job_dismiss WHERE job_id=? AND restored IS NULL", (jid,))
    if not r:
        raise door.Denied("That job is not off the list.", 409)
    if via == "phone":
        age = _ts_age_s(r["at"])
        if age is None or age > phone.UNDO_S:
            raise door.Denied("The undo time is over. Bring it back from the Mac (Setup, Phone, Jobs removed from the list).", 403)
    db.run("UPDATE job_dismiss SET restored=? WHERE job_id=?", (db.now(), jid))
    audit.log("job_undismissed", job=jid, by=via)
    _bust()
    return {"ok": True, "job": jid}


def dismissed_rows():
    return db.q("SELECT d.job_id, d.at, d.device, d.via, j.card_label, j.source_name, j.state FROM job_dismiss d LEFT JOIN job j ON j.id=d.job_id WHERE d.restored IS NULL ORDER BY d.at DESC LIMIT 200")


_cache = {"t": 0.0, "ids": frozenset()}


def _bust():
    _cache["t"] = 0.0


def dismissed_ids():
    """Job ids taken off the list (a display filter only, read about every 2 s: the live stream asks every second). Only while the job is still in a stale state: a removed job that later goes wrong (mhl_error, attention) comes back by itself (F15)."""
    if time.monotonic() - _cache["t"] > 2.0:
        try:
            _cache["ids"] = frozenset(r["job_id"] for r in db.q("SELECT d.job_id FROM job_dismiss d JOIN job j ON j.id=d.job_id WHERE d.restored IS NULL AND j.state IN ('failed','cancelled','paused','queued','waiting','blocked')"))
        except Exception:
            _cache["ids"] = frozenset()
        _cache["t"] = time.monotonic()
    return _cache["ids"]


# ------------------------------------------------------------------------------------------------------------------ job controls
def job_controls(hub, j):
    """The six buttons of one job with their reasons: {stop, restart, cancel, retry, dismiss, start_over} each {ok, why}."""
    jid, st = j["id"], j["state"]
    running = jid in getattr(hub, "running", {})
    out = {}
    if not is_own(jid):
        why = "This job belongs to the other Mac: use that Mac's own controls."
        return {k: _no(why) for k in ("stop", "restart", "cancel", "retry", "dismiss", "start_over")}
    out["stop"] = _ok() if running and st == "running" and jid not in getattr(hub, "post_phase", ()) else _no("It is not copying right now.")
    out["restart"] = _ok() if st == "paused" and not running else _no("Only a stopped job can be restarted.")
    if running or st not in hub.CANCELABLE:
        out["cancel"] = _no("It is %s: only a job that has not started copying can be cancelled." % ("running" if running else st))
    elif copied(jid):
        out["cancel"] = _no("It has copied files: it is a real offload. Stop it instead, or use Start over.")
    else:
        out["cancel"] = _ok()
    out["retry"] = _ok() if st in ("mhl_error", "failed", "attention", "one_copy") and not running else _no("Nothing to retry in this state.")
    out["dismiss"] = stale_check(hub, j)
    out["start_over"] = start_over_check(hub, j)
    return out


def start_over_check(hub, j):
    """May the phone abandon this stopped job and copy its card again into a new folder? (Built, but OFF until the owner switches `phone_start_over` on.)"""
    jid, st = j["id"], j["state"]
    if not db.get_setting("phone_start_over", False):
        return _no("Start over is switched off on this Mac (Setup, Phone).", off=True)
    if not rolemod.may_offload():
        return _no("This Mac is not the primary.")
    if jid in getattr(hub, "running", {}) or st == "running":
        return _no("Stop it first.")
    if st not in ("paused", "failed", "attention", "one_copy", "blocked"):
        return _no("Only a stopped or failed job can be started over.")
    if not copied(jid):
        return _no("It has copied nothing: cancel it, then start the card again.")
    if not hub.source_is_job_card(j, need_known=True):
        return _no("Its card is not connected. Plug the same card back in first.")
    p = hub.active_project()
    if not p or p["id"] != j["project_id"]:
        return _no("Switch to this job's project first.")
    if j.get("source_uuid") and db.one("SELECT 1 FROM job WHERE source_uuid=? AND id!=? AND state IN ('running','queued','waiting') LIMIT 1", (j["source_uuid"], jid)):
        return _no("Another copy of this card is already active.")
    ready, _n = hub.backup_ready(j["project_id"])
    if not ready:
        return _no("No backup drive is ready.")
    return _ok()


def start_over(hub, jid, device=None):
    """Abandon the stopped job (it stays, marked cancelled with the reason; its files and `.partial` files are not touched) and copy the SAME card again into a new folder (the engine
    gives a clashing name a `-2`). One audit line per step."""
    assert_own(jid)
    j = db.one("SELECT * FROM job WHERE id=?", (jid,))
    if not j:
        raise KeyError("no such job")
    c = start_over_check(hub, j)
    if not c["ok"]:
        raise door.Denied(c["why"], 409)
    v = hub.vols.get(j["source_path"])
    if v is None:
        v = next((x for x in hub.vols.values() if j.get("source_uuid") and x.get("volume_uuid") == j["source_uuid"]), None)
    if v is None:
        raise door.Denied("Its card is not connected.", 409)
    with hub.lock:
        if jid in hub.running:
            raise door.Denied("It started working again. Stop it first.", 409)
        c2 = start_over_check(hub, db.one("SELECT * FROM job WHERE id=?", (jid,)) or j)                 # checked again under the lock: nothing changed since the first look (F16)
        if not c2["ok"]:
            raise door.Denied(c2["why"], 409)
        why = "abandoned: started over from the phone%s" % (" (%s)" % device if device else "")
        db.run("UPDATE job SET state='cancelled', reason=?, finished=? WHERE id=? AND state NOT IN ('running','done')", (why[:200], db.now(), jid))
        db.run("UPDATE alert SET active=0 WHERE job_id=? AND active=1", (jid,))
        v["copy_again_ok"], v["copy_again_reason"] = True, ("start over after job %d" % jid)
        for k in ("awaiting_copy", "waiting_project", "no_target"):
            v.pop(k, None)
    audit.log("job_start_over", job=jid, card=_label(j), note="abandoned, nothing erased; the same card is copied again into a new folder")
    import threading
    act = audit.actor() or {}
    def go():
        with audit.via(act.get("via", "phone"), **{k: x for k, x in act.items() if k != "via"}):          # the new copy's own audit lines still say who started it (F24)
            hub._safe(hub._run_start, v)
    threading.Thread(target=go, daemon=True).start()
    return {"ok": True, "abandoned": jid}


# -------------------------------------------------------------------------------------------------------------------- eject
def _vol_row(hub, mount):
    v = getattr(hub, "vols", {}).get(mount)
    if not v or v.get("kind") not in ("card", "drive"):
        raise ValueError("that volume is not connected any more")
    return v


def eject_check(hub, mount):
    """-> {ok, name, kind, mount, reasons: [plain words], notes: [plain words], clearance}. Safe means: no reasons. The phone shows 'Safe' or 'Not safe yet: <first reason>'.
    Rules (plan 3.3 c): never a protected or system volume; no copy reading or writing it (verify and MHL steps included); a card is copied and verified on both drives; a drive holds no
    unverified, queued, stopped or failed copy; when the day needs clearance the card is cleared (the phone never signs)."""
    v = _vol_row(hub, mount)
    name = v.get("name") or mount
    reasons, notes = [], []
    if driveformat.protected_name(name) or driveformat.protected_uuid(v.get("volume_uuid"), v.get("hw_serial")) or guard.is_drive_copy(name) or guard.system_volume_name(name):
        reasons.append("%s is a system or protected volume: it is never ejected from here." % name)
    reading = set(door._copying(hub))
    for jid in list(getattr(hub, "running", {})):
        j = db.one("SELECT source_path FROM job WHERE id=?", (jid,))
        if jid in reading and j and j.get("source_path") == mount:
            reasons.append("a copy is reading %s" % name)
        if v.get("drive_id") and db.one("SELECT 1 FROM job_dest WHERE job_id=? AND drive_id=?", (jid, v["drive_id"])):
            reasons.append("a copy is running on %s" % name)
    clr = None
    if v.get("kind") == "card":
        if hub.card_awaiting(v):
            reasons.append("%s has not been copied yet" % name)
        if v.get("volume_uuid"):
            j = db.one("SELECT id,state FROM job WHERE source_uuid=? AND (id >> 40)=? ORDER BY id DESC LIMIT 1", (v["volume_uuid"], my_slot()))             # this Mac's own jobs only: ids are per Mac (Z1)
        else:
            j = db.one("SELECT id,state FROM job WHERE source_uuid IS NULL AND source_name=? AND (id >> 40)=? ORDER BY id DESC LIMIT 1", (name, my_slot()))
        if not j or j["state"] != "done":
            reasons.append("%s is not verified on both drives yet" % name)
        elif db.get_setting("day_close_requires_clearance", False) is True:
            from . import clearance
            clr = clearance.status_of(j["id"])["status"]
            if clr != "cleared":
                reasons.append("Needs clearance on the Mac (the phone never signs)")
    else:
        rows = db.q("SELECT d.job_id, d.role, d.state dstate, d.mhl_ok, d.mhl_path, j.state jstate, j.card_label, j.source_name FROM job_dest d JOIN job j ON j.id=d.job_id "
                    "WHERE d.role IN ('A','B') AND ((d.drive_id IS NOT NULL AND d.drive_id=?) OR d.root=?) ORDER BY d.job_id", (v.get("drive_id") or -1, mount))
        kept = []
        for r in rows:
            lab = r["card_label"] or r["source_name"] or "job %d" % r["job_id"]
            if r["jstate"] == "cancelled":
                if r["dstate"] != "complete" and db.one("SELECT 1 FROM job_file_dest WHERE job_id=? AND role=? AND state NOT IN ('pending','skipped') LIMIT 1", (r["job_id"], r["role"])):
                    reasons.append("%s still has a partial copy of %s (abandoned)" % (name, lab))
                elif r["dstate"] == "complete" and db.one("SELECT 1 FROM job_file_dest WHERE job_id=? AND role=? AND state IN ('copying','failed','mismatch') LIMIT 1", (r["job_id"], r["role"])):
                    reasons.append("%s still has a copy of %s with a failed file (abandoned)" % (name, lab))
                else:
                    notes.append("%s holds the abandoned first attempt of %s: its files are all there." % (name, lab))      # a complete copy that was started over is not a reason to keep the drive (F17)
                continue
            if r["jstate"] != "done":
                reasons.append("%s still has a copy of %s that is not finished (%s)" % (name, lab, r["jstate"]))
            elif r["dstate"] != "complete" or r["mhl_ok"] == 0 or not r["mhl_path"]:
                reasons.append("%s still has an unverified copy of %s" % (name, lab))
            else:
                kept.append(r)
        seen = set()
        for r in kept:
            if r["job_id"] in seen:
                continue
            seen.add(r["job_id"])
            tot = db.q("SELECT root FROM job_dest WHERE job_id=? AND role IN ('A','B') AND state='complete'", (r["job_id"],))
            left = [x for x in tot if x["root"] and x["root"] != mount and x["root"] in hub.vols]
            if len(seen) <= 3:
                notes.append("After this, %d of %d copies of %s stay connected." % (len(left), len(tot), r["card_label"] or r["source_name"]))
        notes.append("Day report built: yes." if db.one("SELECT 1 FROM report WHERE level='day' LIMIT 1") else "Day report built: no.")
        if kept and not reasons:
            notes.insert(0, "%s holds %d verified card%s." % (name, len(seen), "" if len(seen) == 1 else "s"))
    out = {"ok": not reasons, "name": name, "kind": v.get("kind"), "mount": mount, "reasons": list(dict.fromkeys(reasons)), "notes": notes, "clearance": clr}
    out["why"] = out["reasons"][0] if reasons else ""
    return out


def eject(hub, mount, device=None):
    """The phone's own door to the same guard the Mac's Eject uses (`door.eject_volume`), after the strict check above. `diskutil eject` only: nothing is ever erased."""
    c = eject_check(hub, mount)
    if not c["ok"]:
        raise door.Denied("Not safe yet: " + c["why"], 409)
    r = door.eject_volume(hub, mount)
    audit.log("phone_eject", drive=c["name"], mount=mount, kind=c["kind"])
    return {**r, "name": c["name"], "text": "Safe to unplug.", "notes": c["notes"]}


def ejectable(hub):
    """Every connected card and backup drive with its check (the phone's drive list)."""
    out = []
    for m, v in sorted(list(getattr(hub, "vols", {}).items())):
        if v.get("kind") not in ("card", "drive"):
            continue
        try:
            out.append(eject_check(hub, m))
        except Exception:
            continue
    return out


def controls(hub):
    """One answer for the phone's buttons: every job that matters with its reasons, every drive with its check, the waiting cards. Cheap, read-only."""
    gone = dismissed_ids()
    rows = db.q("SELECT * FROM job WHERE state IN ('running','paused','queued','waiting','blocked','one_copy','attention','mhl_error','failed','cancelled') AND (id >> 40)=? ORDER BY id DESC LIMIT 60", (my_slot(),))          # this Mac's own range: ids are per Mac and the other Mac's jobs replicate in (F13)
    jobs = []
    for j in rows:
        if j["id"] in gone:
            continue
        jobs.append({"id": j["id"], "card": _label(j), "state": j["state"], "copied": copied(j["id"]), **{"can": job_controls(hub, j)}})
    return {"jobs": jobs, "drives": ejectable(hub), "stale_hours": stale_hours(), "start_over": bool(db.get_setting("phone_start_over", False)),
            "primary": bool(rolemod.may_offload()), "remote_actions": bool(db.get_setting("remote_actions", False))}
