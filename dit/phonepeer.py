"""Control BOTH Macs from one page (one page that controls both Macs of a group; ).

Either Mac's page, and the phone's /m, lists the cards, jobs and drives of this Mac AND of the other Mac in the group, and can Start, Stop, Restart, Cancel, Retry, Remove from list, Start over
and Eject on either. The action RUNS on the Mac where the card is plugged in:

  page or phone --(its own auth: paired phone + Remote actions, or the window's page token)--> THIS Mac  POST /api/mac/<slot>/act
  THIS Mac --(the existing node link: a SIGNED request with the pair key, nonce, time, key epoch)--> the OTHER Mac  POST /api/node/act
  the OTHER Mac verifies the signature, checks its OWN switches, runs the SAME preconditions live (`phoneops`), acts, and audits `via=other-mac` (with the device when a phone started it).

Rules this file keeps:
  * The preconditions are evaluated on the Mac that owns the drive, when the action arrives. A cached "Safe" shown on a page is never what allows an Eject. If that Mac cannot be reached
    the page shows it as "away" with NO controls, and a forwarded action answers 503; nothing is ever done "blind".
  * The verbs are a fixed list (below). There is no verb that formats, erases, deletes media, changes settings, signs clearance or answers for a drive's role.
  * A phone's action on the other Mac needs that Mac's own "Remote actions" switch too; a click in a Mac's own window (page token) travels as origin "mac".
  * One request id acts once on each Mac.
  * Nothing here deletes, formats or erases anything (scanned by tests/test_scenarios.py::test_static_no_delete_or_format_code_in_the_package).
"""
from __future__ import annotations
import threading, time
from . import audit, db, door, dual, node, phoneops, phone, role as rolemod

VERBS = ("start", "stop", "restart", "cancel", "retry", "dismiss", "undismiss", "start-over", "eject")
_CACHE = {}                                  # slot -> (monotonic time, answer): the other Mac is asked at most every 1.5 s however many pages look
_CL = threading.Lock()


def my_slot():
    s = node.get().get("slot") if node.configured() else 0
    return s if isinstance(s, int) else 0


def this_mac():
    return {"slot": my_slot(), "name": node.display_name() if node.configured() else "This Mac", "this": True, "up": True}


def macs():
    """This Mac first, then the other Macs of the group with their state. Only a Mac whose slot is known can be controlled."""
    out = [this_mac()]
    if node.configured():
        for m in dual.macs_info():
            if m.get("self"):
                continue
            out.append({"slot": m.get("slot"), "name": m.get("name") or "Other Mac", "this": False, "up": m.get("state") in ("connected", "paused"), "state": m.get("state"), "cause": m.get("cause"),
                        "away_s": m.get("away_s") or 0, "controllable": isinstance(m.get("slot"), int)})
    return out


def peer_base(slot):
    if not node.configured():
        return None
    for m in dual.macs_info():
        if not m.get("self") and m.get("slot") == slot and m.get("url"):
            return m["url"]
    return None


# ------------------------------------------------------------------------------------------------------------------ the Mac that owns the card
def perform(hub, verb, a, who=None, via="phone"):
    """Do ONE verb on THIS Mac, after the preconditions are checked live. `who` is the plain-words actor for a cancel reason; `via` is "phone" (a phone is the origin: its undo window is 5 minutes)
    or "mac" (a click in a Mac's own window). Raises door.Denied (status + words) when it may not."""
    if verb not in VERBS:
        raise door.Denied("There is no such action.", 400)
    if not rolemod.may_offload() and verb != "stop":
        raise door.Denied("This Mac is not the primary (role: %s): it starts and ends no offload." % rolemod.role(), 409)
    who = who or "another Mac"
    if verb == "eject":
        return phoneops.eject(hub, str(a.get("mount") or ""), device=who)
    if verb == "start":
        key = str(a.get("key") or "")
        waiting = [p for p in hub.pending_drives() if p.get("kind") == "start" and p.get("key") == key]
        if not waiting:
            raise door.Denied("That card is not waiting for a click any more.", 409)
        try:
            return hub.copy_card(key, a.get("mount") or None)
        except KeyError as e:
            raise door.Denied(str(e.args[0]) if e.args else "no such card", 404)
        except ValueError as e:
            raise door.Denied(str(e), 409)
    try:
        jid = int(a.get("job"))
    except (TypeError, ValueError):
        raise door.Denied("Which job? (job is a number)", 400)
    j = db.one("SELECT * FROM job WHERE id=?", (jid,))
    if not j:
        raise door.Denied("No such job on this Mac.", 404)
    phoneops.assert_own(jid)                                                  # a replicated job of the other Mac is never acted on from here (F14)
    if verb == "dismiss":
        return phoneops.dismiss(hub, jid, device=who, via=via)
    if verb == "undismiss":
        return phoneops.undismiss(jid, device=who, via=via)
    if verb == "start-over":
        return phoneops.start_over(hub, jid, device=who)
    key = {"stop": "stop", "restart": "restart", "cancel": "cancel", "retry": "retry"}[verb]
    c = phoneops.job_controls(hub, j)[key]
    if not c["ok"]:
        raise door.Denied(c["why"], 409)
    try:
        if verb == "stop":
            hub.pause(jid)
            return {"ok": True, "state": "stopping"}
        if verb == "restart":
            db.run("UPDATE job SET state='queued', reason=NULL WHERE id=? AND state='paused'", (jid,))
            hub.schedule(jid)
            return {"ok": True}
        if verb == "cancel":
            hub.cancel_job(jid, "cancelled from %s" % who)
            return {"ok": True}
        hub.retry(jid)
        return {"ok": True}
    except KeyError as e:
        raise door.Denied(str(e.args[0]) if e.args else "no such job", 404)
    except ValueError as e:
        raise door.Denied(str(e), 409)


def controls_here(hub):
    out = phoneops.controls(hub)
    pend = []
    for p in hub.pending_drives():
        if p.get("kind") == "start":
            pend.append({"key": p.get("key"), "name": p.get("name"), "camera": p.get("camera"), "kind": "start"})
    out["pending"] = pend
    out["mac"] = this_mac()
    return out


# ------------------------------------------------------------------------------------------------------------------ the Mac you are looking at
def remote_controls(slot):
    """The other Mac's controls, asked live over the signed node link. -> (200, answer) or (200, {"away": True, ...}): an unreachable Mac has NO controls."""
    now = time.monotonic()
    with _CL:
        hit = _CACHE.get(slot)
        if hit and now - hit[0] < 1.5:
            return hit[1]
    base = peer_base(slot)
    nm = next((m["name"] for m in macs() if m.get("slot") == slot and not m["this"]), "Other Mac")
    res = (200, {"away": True, "mac": {"slot": slot, "name": nm, "this": False, "up": False}, "jobs": [], "drives": [], "pending": [], "why": "%s is not reachable from this Mac: its cards show here as away, with no controls." % nm})
    if base:
        try:
            code, j, _ = dual._call(base, "/api/node/controls", timeout=3)
            if code == 200 and isinstance(j, dict) and "jobs" in j:
                j["away"] = False
                j["mac"] = {**(j.get("mac") or {}), "this": False, "up": True}
                res = (200, j)
            elif code != 200:                                                    # it answered, but not with its controls (older DIT+, a refusal): say so, never "away" (F23)
                msg = (j.get("error") if isinstance(j, dict) else None) or "it answered with status %s" % code
                res = (200, {"away": False, "mac": {"slot": slot, "name": nm, "this": False, "up": True}, "jobs": [], "drives": [], "pending": [], "error": "%s cannot show its controls here: %s. It may need the same DIT+ version." % (nm, msg)})
        except dual.PeerDown:
            pass
    with _CL:
        _CACHE[slot] = (now, res)
    return res


def forward(slot, verb, args, origin, rid):
    """Send ONE action to the other Mac over the node link (signed). -> (http status, answer). Unreachable: 503 and nothing happened."""
    base = peer_base(slot)
    if not base:
        return 503, {"error": "That Mac is not reachable from this Mac, so nothing was done.", "away": True}
    body = {"verb": verb, "args": args, "origin": origin, "rid": rid}
    try:
        code, j, _ = dual._call(base, "/api/node/act", timeout=20, method="POST", body=body)
    except dual.PeerDown as e:
        return 503, {"error": "That Mac did not answer (%s), so nothing was confirmed. Look at it before you try again." % e, "away": True}
    with _CL:
        _CACHE.pop(slot, None)
    if code in (404, 405, 501) and isinstance(j, dict) and j.get("error") in (None, "", "not found"):      # the other Mac has no such route: an older DIT+ that cannot take actions from here yet (mixed versions)
        return 501, {"error": "That Mac runs an older DIT+ that cannot take this action yet, so nothing was done. Update DIT+ on it.", "older": True, "away": False}
    return code, (j if isinstance(j, dict) else {"error": "unexpected answer"})
