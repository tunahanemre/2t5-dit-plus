"""Cleared to format (card safety A): a signed, replicated RECORD that people checked a card. Nothing here formats, erases or deletes anything.

* card_clearance is append-only and authored by the Mac where the person clicked (id slot), replicated like av_sync.
* The effective state is computed from the rows with no clocks and FAILS CLOSED: a sign nobody withdrew is active; a sign and a withdraw made without seeing each other are `disputed`;
  a sign on a job that stopped being valid (a copy failed its re-check, clips failed the decode check since) is `invalid`. Recomputed on every read.
* Checks that did not run (decode pending, card not here) are blockers with a typed-reason skip path, never a tick. Findings (a failed clip, a gap) need one tick per group.
* A person signs in the page. The door (agents) can read, withdraw and explain, never sign.
"""
from __future__ import annotations
import hashlib, json, os, threading, time, logging
from . import db, engine, guard, audit, notify, safetyutil, config

log = logging.getLogger("dit.clearance")
SKIPPABLE = ("decode.pending", "meta.pending", "card.not_here", "card.recheck_unfinished")
RECHECK_TTL = 120.0              # a card re-check result is fresh for two minutes
RECHECK_DEADLINE = 20.0
RECHECK_CAP = 300000
_RECHECK = {}                    # job_id -> {state, at, ...}: process memory on the Mac that has the card (not replicated, spec 3.6)
_RLOCK = threading.Lock()


# ===================================================================================================================== rows and effective state
def rows(job_id):
    return db.q("SELECT * FROM card_clearance WHERE job_id=? ORDER BY id", (int(job_id),))


def _js(s, d=None):
    try:
        return json.loads(s) if s else (d if d is not None else [])
    except ValueError:
        return d if d is not None else []


def effective(job_id, rs=None):
    """-> {signs, withdraws, active[], disputed, status: none|withdrawn|disputed|legacy|cleared, newest}. Validity (invalid) is layered on by status_of()."""
    rs = rs if rs is not None else rows(job_id)
    signs = [r for r in rs if r["kind"] == "sign"]
    wds = [r for r in rs if r["kind"] == "withdraw"]
    covered = set()
    for w in wds:
        covered |= set(_js(w["withdraws_json"]))
    active = [s for s in signs if s["id"] not in covered]
    disputed = False
    for s in active:
        saw = set(_js(s["saw_json"]))
        for w in wds:
            if s["id"] not in set(_js(w["withdraws_json"])) and w["id"] not in saw:
                disputed = True                          # a withdraw and a sign made without seeing each other
    if not signs:
        st = "none"
    elif not active:
        st = "withdrawn"
    elif disputed:
        st = "disputed"
    elif all(s["via"] == "legacy" for s in active):
        st = "legacy"
    else:
        st = "cleared"
    newest = max(active, key=lambda r: (r["ts_utc"] or "", r["id"])) if active else (max(wds, key=lambda r: (r["ts_utc"] or "", r["id"])) if wds else None)
    return {"signs": signs, "withdraws": wds, "active": active, "disputed": disputed, "status": st, "newest": newest}


def _valid(job, eff):
    """-> (True, None) or (False, reason). The job must still be done with good copies, and no more clips may fail the decode check than at signing."""
    if job["state"] != "done" or job.get("unsafe"):
        why = "the job is no longer verified (%s)" % (job.get("reason") or job["state"])
        if (job.get("reason") or "").startswith("re-verify") or any((d.get("reason") or "").startswith("re-verify found") for d in db.q("SELECT reason FROM job_dest WHERE job_id=?", (job["id"],))):
            why = "a copy failed its re-check"
        return False, why
    for d in db.q("SELECT role, reason FROM job_dest WHERE job_id=?", (job["id"],)):
        if (d.get("reason") or "").startswith("re-verify found"):
            return False, "a copy failed its re-check"
    from . import clipmeta
    cnt = clipmeta.job_counts(job["id"]) or {}
    now_failed = int(cnt.get("failed") or 0) + int((cnt.get("sound") or {}).get("truncated") or 0) + int((cnt.get("sound") or {}).get("unreadable") or 0)
    base, signed = 0, []
    mine = [s for s in eff["active"] if s["via"] != "legacy"]
    if mine:
        b = _js(max(mine, key=lambda r: (r["ts_utc"] or "", r["id"]))["basis_json"], {})
        base = int(b.get("failed_count") or 0)
        signed = [str(x) for x in (b.get("failed_rels") or [])]
    if now_failed > base:
        n = now_failed - base
        return False, "%d clip%s failed the decode check since" % (n, "" if n == 1 else "s")
    # The same NUMBER of failures is not the same clips: one ticked clip re-decoded fine while another began to fail. Compare the clips when both lists are complete
    # (the signed list is cut at 50, and dropped when the basis was over 64 KB; the stored current list is cut at 50 too: then only the count can be compared).
    cur = [str(x) for x in (cnt.get("failed_rels") or [])]
    if len(signed) == base and len(cur) == now_failed:
        new = [r for r in cur if r not in set(signed)]
        if new:
            names = ", ".join(os.path.basename(r) for r in new[:3]) + (" and %d more" % (len(new) - 3) if len(new) > 3 else "")
            return False, "%s failed the decode check since (not among the clips checked when this was signed)" % names
    return True, None


def status_of(job_id):
    """-> {status: none|withdrawn|disputed|legacy|cleared|invalid, reason, eff}"""
    job = db.one("SELECT * FROM job WHERE id=?", (int(job_id),))
    eff = effective(job_id)
    st, reason = eff["status"], None
    if st == "cleared" and job:
        ok, why = _valid(job, eff)
        if not ok:
            st, reason = "invalid", why
    elif st == "disputed":
        reason = "Two people disagree about this card. Check it on set, then withdraw and sign again."
    elif st == "legacy":
        reason = "Recorded before the clearance checks existed"
    return {"status": st, "reason": reason, "eff": eff}


def _names(r):
    return ", ".join(_js(r["who_json"]))


def _hhmm(ts):
    return (ts or "")[11:16]


# ===================================================================================================================== the card re-check (background task)
def card_here(hub, job):
    try:
        return bool(hub.source_is_job_card(job, need_known=True))
    except Exception:
        return False


def _uuid_match(hub, job):
    v = (getattr(hub, "vols", {}) or {}).get(job.get("source_path")) or {}
    a, b = job.get("source_uuid"), v.get("volume_uuid")
    if a and b:
        return "equal" if a == b else "different"
    return "unknown"


def recheck_state(job_id):
    with _RLOCK:
        r = _RECHECK.get(int(job_id))
    return dict(r) if r else None


def fresh_recheck(job_id):
    r = recheck_state(job_id)
    if r and r["state"] == "checking":
        return r
    if r and time.time() - r["at"] < RECHECK_TTL:
        return r
    return None


def recheck_card(hub, job_id, force=False):
    """Start the card re-check as a background task. -> {"state": "checking"} (or the fresh cached result when one is under two minutes old and force is off)."""
    job = db.one("SELECT * FROM job WHERE id=?", (int(job_id),))
    if not job:
        raise KeyError("no such job")
    cur = recheck_state(job_id)
    if cur and cur["state"] == "checking":
        return {"state": "checking"}
    if cur and not force and time.time() - cur["at"] < RECHECK_TTL:
        return {"state": cur["state"], "cached": True}
    if not card_here(hub, job):
        _set(job_id, state="not_here", text="The card is not plugged into this Mac, so it was not checked against the copies.", new=[], changed=[], n_card=None, uuid_match="unknown")
        return {"state": "not_here"}
    _set(job_id, state="checking", text="Checking the card...", new=[], changed=[], n_card=None, uuid_match=_uuid_match(hub, job))
    threading.Thread(target=_run_recheck, args=(hub, job), daemon=True, name="dit-card-recheck").start()
    return {"state": "checking"}


def _set(job_id, **kw):
    with _RLOCK:
        _RECHECK[int(job_id)] = {"at": time.time(), "checked_at": db.now(), **kw}


def _run_recheck(hub, job):
    um = _uuid_match(hub, job)
    try:
        res = engine.card_changes(job["id"], job["source_path"], deadline=time.time() + RECHECK_DEADLINE, cap=RECHECK_CAP)
    except engine.ListUnfinished:
        return _set(job["id"], state="unfinished", text="The card check did not finish in time (a very large or slow card).", new=[], changed=[], n_card=None, uuid_match=um)
    except (engine.SourceLost, OSError) as e:
        return _set(job["id"], state="error", text="The card could not be read: %s" % safetyutil_clean(e), new=[], changed=[], n_card=None, uuid_match=um)
    new, ch = res["new"], res["changed"]
    if new:
        st, text = "new_files", "The card now holds %d file%s that %s not in this offload: %s. Offload it again before clearing." % (len(new), "" if len(new) == 1 else "s", "was" if len(new) == 1 else "were", _eg(new))
    elif ch:
        st, text = "changed_files", "%d file%s on the card %s from the offload (other size or time): %s. Do not format it." % (len(ch), "" if len(ch) == 1 else "s", "differs" if len(ch) == 1 else "differ", _eg(ch))
    else:
        st, text = "clean", "Checked just now: the card holds the same %d files (name, size and time) as the offload." % res["n_card"]
    _set(job["id"], state=st, text=text, new=new[:50], changed=ch[:50], n_new=len(new), n_changed=len(ch), n_card=res["n_card"], missing_on_card=res["missing_on_card"], uuid_match=um)


def safetyutil_clean(e):
    return str(getattr(e, "strerror", None) or e)[:150]


def _eg(rels):
    n = os.path.basename(rels[0])
    return n if len(rels) == 1 else "%s and %d more" % (n, len(rels) - 1)


def plug_check(hub, v, job_id):
    """At plug-in: when the card belongs to a finished job, list it ONCE and keep the answer on the volume dict (api.state reads it; never recomputed per poll)."""
    job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    if not job or not job.get("source_path"):
        return
    um = "unknown"
    a, b = job.get("source_uuid"), v.get("volume_uuid")
    if a and b:
        um = "equal" if a == b else "different"
    out = {"job_id": job_id, "at": db.now(), "uuid_match": um, "state": "unfinished", "n_new": 0, "n_changed": 0, "new": []}
    try:
        res = engine.card_changes(job_id, v.get("mount") or job["source_path"], deadline=time.time() + RECHECK_DEADLINE, cap=RECHECK_CAP, shared=True)      # perf-05: reuses the copy job's walk, or walks once at throttled disk priority
        out.update(state="new_files" if res["new"] else "changed_files" if res["changed"] else "clean", n_new=len(res["new"]), n_changed=len(res["changed"]), new=res["new"][:20], n_card=res["n_card"], missing_on_card=res["missing_on_card"])
    except (engine.ListUnfinished, engine.SourceLost, OSError) as e:
        out["state"] = "unfinished"
    v["recheck"] = out


# ===================================================================================================================== blockers, warnings, panel
def _copies(job):
    out = []
    for d in db.q("SELECT d.*, dr.name drive FROM job_dest d LEFT JOIN drive dr ON dr.id=d.drive_id WHERE d.job_id=? AND d.role IN ('A','B') ORDER BY d.role", (job["id"],)):
        miss = engine.missing_files(job["id"], d["role"])
        connected = bool(d.get("root")) and guard.prove(d["root"]) is None
        last = db.one("SELECT MAX(verified_at) v FROM job_file_dest WHERE job_id=? AND role=?", (job["id"], d["role"]))
        out.append({"role": d["role"], "drive": d.get("drive") or d.get("root"), "files": "%d of %d" % (job["total_files"] - len(miss), job["total_files"]), "missing": len(miss), "mhl": "checked" if d.get("mhl_ok") == 1 and d.get("mhl_path") else "failed or missing",
                    "mhl_ok": bool(d.get("mhl_ok") == 1 and d.get("mhl_path")), "connected": connected, "verified_at": (last or {}).get("v") or d.get("finished"), "state": d["state"],
                    "how": "a fingerprint (xxh64 checksum) of every file while reading, the copy re-read from the drive, the card re-read at the end: %s" % ("matched" if job["source_verified"] != 0 else "DID NOT match"),
                    "reason": d.get("reason")})
    return out


def _hash_items(items):
    return hashlib.sha256(json.dumps(sorted(map(str, items)), separators=(",", ":")).encode()).hexdigest()[:12]


def _warn(wid, group, level, title, text, items, section):
    return {"id": wid, "group": group, "level": level, "title": title, "text": text, "items": list(items)[:50], "items_total": len(items), "section": section, "items_hash": _hash_items(items)}


def compute(hub, job_id):
    """The whole panel input: blockers (skippable or not), warnings (need a tick), info."""
    from . import clipmeta, gaps, takes
    job = db.one("SELECT * FROM job WHERE id=?", (int(job_id),))
    if not job:
        raise KeyError("no such job")
    blockers, warnings, info = [], [], []
    copies = _copies(job)

    def B(i, text):
        blockers.append({"id": i, "skippable": i in SKIPPABLE, "text": text})
    if job["state"] == "running":
        B("job.running", "This offload is still running.")
    elif job["state"] != "done":
        B("job.not_done", "Not ready: the copies are not verified yet (%s)." % (job.get("reason") or job["state"]))
    for c in copies:
        if c["missing"]:
            B("copy.missing_files", "Copy %s lacks %d file%s." % (c["role"], c["missing"], "" if c["missing"] == 1 else "s"))
        if c["state"] == "complete" and not c["mhl_ok"]:
            B("copy.mhl", "The ASC MHL for copy %s is missing or failed its check." % c["role"])
    if db.one("SELECT 1 x FROM job_file_dest WHERE job_id=? AND state='skipped' LIMIT 1", (job["id"],)):
        B("copy.skipped", "Some files were skipped on a copy. Retry the offload before clearing.")
    if job["source_verified"] == 0 or job.get("unsafe"):
        if job["state"] == "done" and job["source_verified"] == 0:
            B("source.differs", "Re-reading the card gave different bytes than the copies (a flaky card or reader).")
    rc = fresh_recheck(job["id"])
    here = card_here(hub, job)
    if not here:
        B("card.not_here", "The card is not plugged into this Mac, so it was not checked against the copies. If it is in the other Mac's reader, sign on that Mac.")
    elif rc is None:
        B("card.recheck_unfinished", "The card has not been checked against the copies yet. Press Check the card now.")
    elif rc["state"] == "checking":
        B("card.recheck_unfinished", "The card check is still running.")
    elif rc["state"] == "new_files":
        B("card.new_files", rc["text"])
    elif rc["state"] == "changed_files":
        B("card.changed_files", rc["text"])
    elif rc["state"] in ("unfinished", "error", "not_here"):
        B("card.recheck_unfinished", rc["text"])
    recs = clipmeta._recs_of(job["id"])                       # the clip table is parsed once per panel, not once per use
    cnt = clipmeta.counts_of(recs)
    if cnt["pending"]:
        B("decode.pending", "The decode check is still running on %d clip%s." % (cnt["pending"], "" if cnt["pending"] == 1 else "s"))
    if not job.get("meta_done"):
        B("meta.pending", "The clip details are still being read.")
    # ---- warnings
    bad, warn, nc, holes = [], [], [], []
    for r in recs:
        k = clipmeta.clip_kind(r)
        if k in ("seq", "still"):
            continue
        st, txt = clipmeta.clip_state(r)
        if st == "warn" and (r.get("decode") or {}).get("seq_holes"):
            holes.append((r.get("file"), txt))
            continue
        (bad if st == "failed" else warn if st == "warn" else nc if st == "not_checked" else []).append((r.get("file"), txt))
    sound_bad = [x for x in bad if clipmeta.clip_kind(next(r for r in recs if r.get("file") == x[0])) == "sound"]
    vid_bad = [x for x in bad if x not in sound_bad]
    if vid_bad:
        names = ", ".join(os.path.basename(x[0]) for x in vid_bad[:5])
        warnings.append(_warn("decode.failed", "decode", "bad", "%d clip%s did not decode" % (len(vid_bad), "" if len(vid_bad) == 1 else "s"),
                              "%d clip%s did not decode: %s. The copies match the card byte for byte, so the damage is on the card or was added while it was read (a bad cable, reader or port). Try the card in another reader before it is formatted." % (len(vid_bad), "" if len(vid_bad) == 1 else "s", names),
                              [x[0] for x in vid_bad], "decode"))
    if warn:
        warnings.append(_warn("decode.warn", "decode", "warn", "%d clip%s decoded with errors" % (len(warn), "" if len(warn) == 1 else "s"), "%d clip%s decoded with errors: %s." % (len(warn), "" if len(warn) == 1 else "s", ", ".join(os.path.basename(x[0]) for x in warn[:5])), [x[0] for x in warn], "decode"))
    if holes:
        warnings.append(_warn("decode.seq_holes", "decode", "bad", "%d picture sequence%s with missing frames" % (len(holes), "" if len(holes) == 1 else "s"),
                              "%s. The copies match the card, so the frames were never written or were lost on the card. Check the camera's own clip list before the card is formatted." % "; ".join(x[1] for x in holes[:3]),
                              [x[0] for x in holes], "decode"))
    if nc:
        whys = sorted({x[1] or "" for x in nc})
        warnings.append(_warn("decode.not_checked", "decode", "warn", "%d clip%s could not be checked" % (len(nc), "" if len(nc) == 1 else "s"),
                              "%d clip%s could not be checked: %s." % (len(nc), "" if len(nc) == 1 else "s", "; ".join(w for w in whys if w)[:240] or "no reason given"), [x[0] for x in nc], "decode"))
    if sound_bad:
        warnings.append(_warn("sound.bad", "sound", "bad", "%d sound file%s damaged" % (len(sound_bad), "" if len(sound_bad) == 1 else "s"), "%d sound file%s: %s." % (len(sound_bad), "" if len(sound_bad) == 1 else "s", "; ".join("%s (%s)" % (os.path.basename(x[0]), x[1]) for x in sound_bad[:3])), [x[0] for x in sound_bad], "sound"))
    max_h = db.num_setting("clearance_verify_max_hours", 24)
    for c in copies:
        if c["state"] == "complete" and not c["connected"]:
            warnings.append(_warn("copy.not_connected:%s" % c["role"], "copies", "warn", "Copy %s is not connected" % c["role"],
                                  "Copy %s (%s) is not connected. It was recorded as verified at %s; it has not been read again." % (c["role"], c["drive"] or "drive", _hhmm(c["verified_at"]) or "an earlier time"), [c["role"]], "copies"))
        v = c.get("verified_at")
        if v:
            try:
                age = (time.time() - time.mktime(time.strptime(v[:19], "%Y-%m-%dT%H:%M:%S"))) / 3600.0
                if age > max_h:
                    warnings.append(_warn("copy.stale:%s" % c["role"], "copies", "warn", "Copy %s was verified long ago" % c["role"], "Copy %s was last fully verified %d hours ago. Check the copies again before formatting." % (c["role"], int(age)), [c["role"]], "copies"))
            except ValueError:
                pass
    cg = gaps.card_gaps(job["id"])
    gap_info = {"summary": "No clip or reel gaps touch this card.", "open": [], "day_info": [], "explained": []}
    if cg:
        for kind in ("clip", "reel", "title"):
            by_cam = {}
            for g in cg[kind]:
                by_cam.setdefault(g["camera"], []).append(g)
            for cam, gs in by_cam.items():
                warnings.append(_warn("gap.%ss:%s" % (kind, cam), "gaps", "warn", ("%d card sequence break%s on %s" if kind == "title" else "%d " + kind + " gap%s on %s") % (len(gs), "" if len(gs) == 1 else "s", cam), " ".join(g["text"] for g in gs[:3]), [g["id"] for g in gs], "gaps"))
                gap_info["open"] += [{"id": g["id"], "kind": kind, "touches_card": True, "text": g["text"], "keys": g["keys"][:50]} for g in gs]
        if cg["unparsed"]:
            warnings.append(_warn("gap.unparsed", "gaps", "info", "%d file name%s not understood" % (cg["unparsed"], "" if cg["unparsed"] == 1 else "s"),
                                  "%d file name%s on this card %s not understood, so %s not checked for gaps." % (cg["unparsed"], "" if cg["unparsed"] == 1 else "s", "was" if cg["unparsed"] == 1 else "were", "it was" if cg["unparsed"] == 1 else "they were"), [str(cg["unparsed"])], "gaps"))
        gap_info["summary"] = "%d clip gap%s and %d reel gap%s touch this card" % (len(cg["clip"]), "" if len(cg["clip"]) == 1 else "s", len(cg["reel"]), "" if len(cg["reel"]) == 1 else "s")
        if cg["title"]:
            gap_info["summary"] += "; %d card sequence break%s" % (len(cg["title"]), "" if len(cg["title"]) == 1 else "s")
        if cg.get("not_checked"):                          # the check did not run for this card: say so, never "no gaps"
            why = "; ".join(sorted({x["reason"] for x in cg["not_checked"]}))
            gap_info["not_checked"] = cg["not_checked"]
            gap_info["summary"] = "The gap check did not run for this card (%s)." % why if not (cg["clip"] or cg["reel"] or cg["title"]) else gap_info["summary"] + ". The gap check did not run for some of its files (%s)" % why
    res = gaps.compute(job["project_id"])
    for x in res.get("expected_all", []):
        if x["day_id"] == job["day_id"] and x["missing"]:
            gap_info["day_info"].append({"text": "Expected cards not offloaded yet today: %s." % ", ".join(x["missing"])})
    if job["identity"] == "unresolved":
        warnings.append(_warn("identity.unresolved", "identity", "warn", "The camera was never chosen", "The camera for this card was never chosen.", ["unresolved"], "identity"))
    authored = clipmeta.authored_here(job["id"])
    age = {"authored_here": authored, "peer_link": None, "last_sync": None}
    if not authored:
        try:
            from . import dual
            li = dual.link_info(hub)
            age.update(peer_link="up" if li.get("state") == "synced" else "down", last_sync=li.get("synced_at"))
            if li.get("state") != "synced" or (time.time() - float(li.get("synced_at") or 0)) > 120:
                warnings.append(_warn("peer.stale", "peer", "warn", "Information from the other Mac may be old", "This card was offloaded on the other Mac; this Mac last heard from it a while ago, so changes since then are not shown.", ["peer"], "peer"))
        except Exception:
            pass
    sync = {"advisory": True, "available": False, "summary": "Sync status not available"}
    try:
        from . import avsync
        if hasattr(avsync, "card_status"):
            sync = {**avsync.card_status(job["id"]), "advisory": True, "available": True}
            sync["summary"] = _sync_summary(sync)
    except Exception:
        pass
    return {"job": job, "recs": recs, "copies": copies, "blockers": blockers, "warnings": warnings, "recheck": rc, "counts": cnt, "gap_info": gap_info, "sync": sync, "data_age": age, "here": here,
            "failed_count": len(vid_bad) + len(sound_bad)}


def basis_of(c):
    """Only what the person ticks or what blocks: never sync counts, other cards' gaps, timestamps or prose."""
    return {"job_state": c["job"]["state"], "copies": [[x["role"], x["files"], x["connected"]] for x in c["copies"]], "blockers": sorted(b["id"] for b in c["blockers"]),
            "warnings": sorted([w["id"], w["items_hash"]] for w in c["warnings"]), "failed": sorted(c["counts"]["failed_rels"])}


def basis_hash(c):
    return hashlib.sha256(json.dumps(basis_of(c), sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


def _history(job_id):
    out = []
    rs = rows(job_id)
    wd_by_sign = {}
    for w in rs:
        if w["kind"] == "withdraw":
            for sid in _js(w["withdraws_json"]):
                wd_by_sign[sid] = w
    for r in rs:
        out.append({"id": r["id"], "kind": r["kind"], "who": _js(r["who_json"]), "note": r["note"], "ts": r["ts"], "host": r["host"], "via": r["via"], "entered_by": safetyutil.entered_by(r["via"]),
                    "skipped": _js(r["skipped_json"]), "skip_reason": r["skip_reason"], "withdrawn_by": _js(wd_by_sign[r["id"]]["who_json"]) if r["id"] in wd_by_sign else None})
    return out


def _signer_suggestions(job):
    names = []
    try:
        from . import reports2
        roles = (reports2.header(job["project_id"]).get("roles") or {})
        for k in ("dit", "camera_assistant", "second_camera_assistant", "data_manager"):
            v = roles.get(k)
            names += [x.strip() for x in (v if isinstance(v, list) else str(v or "").split(",")) if x and x.strip()]
    except Exception:
        pass
    if job.get("operator"):
        names.append(job["operator"])
    for r in db.q("SELECT who_json FROM card_clearance WHERE kind='sign' ORDER BY id DESC LIMIT 30"):
        names += _js(r["who_json"])
    out = list(dict.fromkeys(n for n in names if n))
    last = db.get_setting("clearance_last_signer", "")
    pre = [out[0]] if out and False else ([last] if last else (out[:1]))
    return {"prefill": pre, "suggest": out[:12]}


def _sync_summary(s):
    """One plain line about sound sync for the panel. Information only: clips the sync pass explains (wild, room tone, MOS) are not counted as unmatched."""
    try:
        v, a = s.get("video") or {}, s.get("sound") or {}
        parts = []
        if v.get("clips"):
            expl = sum((v.get("explained") or {}).values())
            want = max(0, v["clips"] - expl)
            wsc = v.get("waiting_sound_card", 0)
            left = max(0, want - v.get("matched", 0) - v.get("waiting", 0) - wsc)
            nos = (v.get("explained") or {}).get("nosound", 0)
            if wsc and wsc >= want - v.get("matched", 0):   # every clip still open is waiting for a sound card that was not offloaded: say so instead of "0 of N matched"
                parts.append("%d clip%s with no camera audio; no sound card offloaded for this day" % (wsc, "" if wsc == 1 else "s"))
            elif want == 0 and nos:                         # "0 of 0 matched" reads as done; nobody expects sound for these
                parts.append("%d clip%s with no camera audio; no sound expected" % (nos, "" if nos == 1 else "s"))
            else:
                p = "%d of %d clips matched to sound" % (v.get("matched", 0), want)
                if wsc:
                    p += "; %d waiting for a sound card (none offloaded for this day)" % wsc
                if v.get("waiting"):
                    p += "; %d still waiting" % v["waiting"]
                if left:
                    p += "; %d not matched yet" % left
                parts.append(p)
        if a.get("files"):
            expl = sum((a.get("explained") or {}).values())
            want = max(0, a["files"] - expl)
            p = "%d of %d sound files matched" % (a.get("matched", 0), want)
            if a.get("waiting"):
                p += "; %d waiting for the picture" % a["waiting"]
            parts.append(p)
        if not parts:
            return "No sound sync to report for this card (information only)"
        return "; ".join(parts) + " (information only)"
    except Exception:
        return "Sync status not available"


def panel(hub, job_id):
    """GET /api/clearance/<job_id>"""
    c = compute(hub, job_id)
    job = c["job"]
    s = status_of(job["id"])
    eff = s["eff"]
    cam = db.one("SELECT label FROM camera WHERE id=?", (job.get("camera_id"),)) if job.get("camera_id") else None
    day = db.one("SELECT n,date FROM shoot_day WHERE id=?", (job["day_id"],))
    blockers = c["blockers"]
    if s["status"] in ("cleared", "invalid", "disputed", "legacy", "withdrawn"):
        status = s["status"]
    else:
        status = "blocked" if blockers else "can_sign"
    from . import clipmeta
    summary = clipmeta.summary_line(c["counts"])
    clr = None
    if eff["active"]:
        n = eff["newest"]
        clr = {"id": n["id"], "who": _js(n["who_json"]), "note": n["note"], "ts": n["ts"], "host": n["host"], "via": n["via"], "entered_by": safetyutil.entered_by(n["via"]), "skipped": _js(n["skipped_json"]), "skip_reason": n["skip_reason"], "withdrawable": True,
               "active_ids": [x["id"] for x in eff["active"]]}
    p = {"job_id": job["id"], "status": status, "status_reason": s["reason"],
         "card": {"label": job.get("card_label"), "camera": cam["label"] if cam else None, "operator": job.get("operator"), "name": job.get("source_name"), "volume_uuid": job.get("source_uuid"),
                  "day": ("D%02d %s" % (day["n"], day["date"])) if day else None, "files": job["total_files"], "bytes": job["total_bytes"]},
         "blockers": blockers, "copies": c["copies"], "card_recheck": {**(c["recheck"] or {"state": "not_run", "text": "The card has not been checked against the copies yet."}), "here": c["here"]},
         "decode": {"summary": summary, "chip": clipmeta.chip_text(c["counts"]), "counts": {k: c["counts"][k] for k in ("ok", "warn", "failed", "not_checked", "pending", "total")}, "sound": c["counts"]["sound"],
                    "worst": [], "help": "This decodes the first and last picture of every clip. It catches a card or cable that damaged the start of a recording, or a recording cut short by a power loss. It does not play every frame."},
         "gaps": c["gap_info"], "sync": c["sync"], "warnings": c["warnings"], "skippable": [{"id": b["id"], "reason_required": True} for b in blockers if b["skippable"]],
         "signers": _signer_suggestions(job), "clearance": clr, "history": _history(job["id"]), "data_age": c["data_age"], "basis_hash": basis_hash(c),
         "note": "This only records that people checked this card. Nothing here formats or erases anything."}
    for r in c["recs"]:
        st, txt = clipmeta.clip_state(r)
        if st == "failed" and len(p["decode"]["worst"]) < 20:
            d = r.get("decode") or {}
            p["decode"]["worst"].append({"rel": r.get("file"), "state": st, "text": txt, "first": d.get("first"), "last": d.get("last")})
    return p


# ===================================================================================================================== sign and withdraw
class Conflict(Exception):
    def __init__(self, msg, **extra):
        super().__init__(msg)
        self.extra = extra


def _insert(row):
    cols = list(row)
    return db.run("INSERT INTO card_clearance(%s) VALUES(%s)" % (",".join(cols), ",".join("?" * len(cols))), [row[c] for c in cols])


def _write(row, action, **audit_kw):
    """The audit line first (carrying a digest of the row), then the row. If the insert fails a compensating line says so; if the audit write fails the action is refused."""
    try:
        audit.log(action, **audit_kw, sha256=safetyutil.row_digest(row))
    except Exception as e:
        raise Conflict("could not write the audit line (%s)" % type(e).__name__)
    try:
        return _insert(row)
    except Exception as e:
        try:
            audit.log("card_clearance_failed", for_action=action, **{k: v for k, v in audit_kw.items() if k in ("job", "card")}, error=str(e)[:200])
        except Exception:
            pass
        raise


def sign(hub, body, via="page"):
    """POST /api/clearance/sign. Raises ValueError (400), Conflict (409), KeyError (404)."""
    if safetyutil.is_fenced():
        raise Conflict("This Mac is fenced; sign on the active Mac.")
    ro = safetyutil.read_only_reason()
    if ro:
        raise Conflict(ro)
    if via != "page":
        raise Conflict("A person signs a card off in the 2T5 DIT+ window; read the warnings with the clearance read verb and ask them to sign there.")
    job_id = int(body["job_id"])
    job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    if not job:
        raise KeyError("no such job")
    who = safetyutil.clean_names(body.get("signed_by"), 2, 1)
    note = safetyutil.clean_text(body.get("note"), what="note")
    seen_in = body.get("seen") or []
    skipped_in = body.get("skipped") or []
    if not isinstance(seen_in, list) or len(seen_in) > 100 or not isinstance(skipped_in, list) or len(skipped_in) > 20:
        raise ValueError("too many ticks")
    skip_reason = safetyutil.clean_text(body.get("skip_reason"), what="reason")
    if body.get("recheck") and False:
        pass
    # a card check that was never run is started now and the person asked to try again (once)
    if card_here(hub, job) and fresh_recheck(job_id) is None:
        recheck_card(hub, job_id)
        raise Conflict("Checking the card against the copies. Try again in a moment.", state="checking")
    c = compute(hub, job_id)
    cur_hash = basis_hash(c)
    ids_w = [w["id"] for w in c["warnings"]]
    block_ids = [b["id"] for b in c["blockers"]]
    if any(b["id"] == "card.recheck_unfinished" and "still running" in b["text"] for b in c["blockers"]):
        raise Conflict("The card check is still running. Try again in a moment.", state="checking")
    hard = [b for b in c["blockers"] if not b["skippable"]]
    if hard:
        raise Conflict("Cannot clear this card yet: " + hard[0]["text"], blockers=c["blockers"])
    skippable = [b["id"] for b in c["blockers"] if b["skippable"]]
    skipped = [s for s in skipped_in if s in skippable]
    if set(skippable) - set(skipped):
        raise Conflict("A check did not run: " + next(b["text"] for b in c["blockers"] if b["id"] in set(skippable) - set(skipped)), blockers=c["blockers"])
    if skipped and len(skip_reason) < 3:
        raise ValueError("Write a reason of at least 3 characters for signing without a check.")
    if str(body.get("basis_hash") or "") != cur_hash:
        raise Conflict("Something changed while you were looking.", panel=panel(hub, job_id))
    seen = [s for s in seen_in if isinstance(s, str) and s in ids_w]
    need = [w["id"] for w in c["warnings"] if w["level"] != "info"]
    miss = [w for w in need if w not in seen]
    if miss:
        raise Conflict("Tick every warning first.", missing=miss)
    st = status_of(job_id)
    ts, ts_utc = safetyutil.stamps()
    withdraw_ids = [w["id"] for w in st["eff"]["withdraws"]]
    basis = {"v": 1, "failed_count": c["failed_count"], "failed_rels": c["counts"]["failed_rels"][:50], "blockers": block_ids, "warnings": [[w["id"], w["items_hash"]] for w in c["warnings"]],
             "copies": [[x["role"], x["files"], x["connected"]] for x in c["copies"]], "decode": c["counts"]["ok"]}
    basis_js = json.dumps(basis, separators=(",", ":"))
    if len(basis_js) > 65536:
        basis_js = json.dumps({**basis, "failed_rels": []}, separators=(",", ":"))
    vol = (getattr(hub, "vols", {}) or {}).get(job.get("source_path")) or {}
    from . import takes
    cam = db.one("SELECT label FROM camera WHERE id=?", (job.get("camera_id"),)) if job.get("camera_id") else None
    row = {"kind": "sign", "job_id": job_id, "withdraws_json": None, "saw_json": json.dumps(withdraw_ids), "card_key": takes.card_key(job), "card_label": job.get("card_label"), "camera_label": cam["label"] if cam else None,
           "volume_uuid": job.get("source_uuid") or vol.get("volume_uuid"), "who_json": json.dumps(who), "note": note, "seen_json": json.dumps(seen), "skipped_json": json.dumps(skipped) if skipped else None,
           "skip_reason": skip_reason if skipped else None, "basis_json": basis_js, "basis_hash": cur_hash, "via": "page", "host": safetyutil.host(), "ts": ts, "ts_utc": ts_utc, "legacy_src": None}
    cid = _write(row, "card_cleared", job=job_id, card=job.get("card_label"), who=who, via="page", warnings_seen=len(seen), skipped=len(skipped))
    db.set_setting("clearance_last_signer", who[0])
    try:
        notify.resolve("clearwd:%s" % job_id)
        notify.resolve("clearinv:%s" % job_id)
    except Exception:
        pass
    _reports(job_id)
    return {"ok": True, "id": cid, "clearance": panel(hub, job_id)["clearance"], "skipped": skipped, "report": "queued"}


def withdraw(hub, body, via="page"):
    """POST /api/clearance/withdraw: ONE row listing every active sign of the job. `all` also resolves a disputed set."""
    ro = safetyutil.read_only_reason()
    if ro:
        raise Conflict(ro)
    job_id = int(body["job_id"])
    job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    if not job:
        raise KeyError("no such job")
    who = safetyutil.clean_name(body.get("who"))
    reason = safetyutil.clean_text(body.get("reason"), minlen=3, what="reason")
    rs = rows(job_id)
    eff = effective(job_id, rs)
    sign_ids = {r["id"] for r in rs if r["kind"] == "sign"}
    posted = [int(x) for x in (body.get("clearance_ids") or [])]
    if any(x not in sign_ids for x in posted):
        raise KeyError("no such clearance for that job")
    if not eff["active"]:
        raise Conflict("This card has no active clearance to withdraw.")
    ids = sorted({s["id"] for s in eff["active"]} | set(posted))
    ts, ts_utc = safetyutil.stamps()
    row = {"kind": "withdraw", "job_id": job_id, "withdraws_json": json.dumps(ids), "saw_json": None, "card_key": None, "card_label": job.get("card_label"), "camera_label": None, "volume_uuid": job.get("source_uuid"),
           "who_json": json.dumps([who]), "note": reason, "seen_json": None, "skipped_json": None, "skip_reason": None, "basis_json": None, "basis_hash": None, "via": via, "host": safetyutil.host(), "ts": ts, "ts_utc": ts_utc, "legacy_src": None}
    wid = _write(row, "card_clearance_withdrawn", job=job_id, card=job.get("card_label"), who=who, via=via, withdrew=ids)
    try:
        notify.alert("clearance_withdrawn", "Clearance withdrawn for card %s by %s%s: %s" % (job.get("card_label") or job_id, who, safetyutil.entered_by(via), reason), card_key=job.get("source_uuid"), level="warn",
                     dedupe="clearwd:%s:%s" % (job_id, wid), job_id=job_id)
    except Exception:
        log.exception("withdraw alert")
    _reports(job_id)
    return {"ok": True, "id": wid, "withdrew": ids}


def _reports(job_id):
    try:
        from . import reports
        reports.build_job_reports(job_id)
    except Exception:
        log.exception("reports after clearance")


def after_settle(job_id):
    """Called when a job settles, a copy is re-verified or a decode recheck finishes: a signed job that is no longer valid raises ONE alert; valid again resolves it."""
    s = status_of(job_id)
    if s["status"] == "invalid":
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        notify.alert("clearance_invalid", "Clearance no longer valid for card %s: %s. Do not format it." % (job.get("card_label") or job_id, s["reason"]), card_key=job.get("source_uuid"), level="bad", dedupe="clearinv:%s" % job_id, job_id=job_id)
    else:
        notify.resolve("clearinv:%s" % job_id)


# ===================================================================================================================== tile, replug, lists, day close
def tile(job_id, job=None):
    """The fixed clearance row of a card tile: {state, text, level, id, who, ts, host}. Cheap: the job row, the clearance rows of this job, the stored decode counts."""
    job = job or db.one("SELECT * FROM job WHERE id=?", (job_id,))
    if job["state"] != "done":
        return {"state": "not_ready", "text": "Not ready: copies not verified yet", "level": "muted", "id": None}
    s = status_of(job_id)
    eff = s["eff"]
    rc = fresh_recheck(job_id)
    st = s["status"]
    if st == "none":
        if rc and rc["state"] in ("new_files", "changed_files"):
            n = (rc.get("n_new") or 0) + (rc.get("n_changed") or 0)
            return {"state": "blocked", "text": "Cannot clear: %d file%s not offloaded" % (n, "" if n == 1 else "s"), "level": "bad", "id": None}
        return {"state": "none", "text": "Not cleared to format in the camera", "level": "neutral", "id": None}
    n = eff["newest"]
    who = ", ".join(_js(n["who_json"])) + safetyutil.entered_by(n["via"])
    base = {"id": n["id"], "who": who, "ts": n["ts"], "host": n["host"]}
    if st == "cleared":
        skipped = _js(n["skipped_json"])
        extra = " · card not checked" if "card.not_here" in skipped or "card.recheck_unfinished" in skipped else (" · signed without a check" if skipped else "")
        if rc and rc["state"] in ("new_files", "changed_files"):
            k = (rc.get("n_new") or 0) + (rc.get("n_changed") or 0)
            return {**base, "state": "cleared_but_changed", "text": "Cleared %s, but %d file%s on the card %s. Do not format." % (_short_date(n["ts"]), k, "" if k == 1 else "s", "is new or changed" if k == 1 else "are new or changed"), "level": "bad"}
        return {**base, "state": "cleared", "text": "Cleared to format in the camera · %s · %s%s" % (who, _hhmm(n["ts"]), extra), "level": "warn" if extra else "ok"}
    if st == "withdrawn":
        return {**base, "state": "withdrawn", "text": "Clearance withdrawn · %s · %s" % (who, _hhmm(n["ts"])), "level": "warn"}
    if st == "invalid":
        return {**base, "state": "invalid", "text": "Clearance no longer valid: %s. Do not format." % s["reason"], "level": "bad"}
    if st == "disputed":
        return {**base, "state": "disputed", "text": "Two people disagree. Check on set.", "level": "warn"}
    return {**base, "state": "legacy", "text": "Recorded before the clearance checks existed · %s" % who, "level": "neutral"}


def _short_date(ts):
    try:
        t = time.strptime((ts or "")[:19], "%Y-%m-%dT%H:%M:%S")
        return time.strftime("%-d %b", t)
    except ValueError:
        return ts or ""


def replug(job_id, v):
    """The sentence a re-plugged card carries (spec A.7): -> {text, level} or None. 'Cleared' needs the volume UUID known and equal AND a clean (name, size, time) listing."""
    job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    if not job or job["state"] != "done":
        return None
    s = status_of(job_id)
    st = s["status"]
    rc = (v or {}).get("recheck") or {}
    n = s["eff"]["newest"]
    when = "%s, %s" % (_short_date(n["ts"]), _hhmm(n["ts"])) if n else ""
    if st == "none":
        return {"text": "Verified, not cleared to format in the camera yet.", "level": "neutral"}
    if st == "withdrawn":
        return {"text": "Clearance withdrawn on %s by %s: %s" % (when, ", ".join(_js(n["who_json"])), n["note"]), "level": "warn"}
    if st == "invalid":
        return {"text": "Clearance no longer valid: %s. Do not format." % s["reason"], "level": "bad"}
    if st == "disputed":
        return {"text": "Two people disagree about this card. Check it on set.", "level": "warn"}
    if st == "legacy":
        return {"text": "Recorded before the clearance checks existed · %s" % ", ".join(_js(n["who_json"])), "level": "neutral"}
    names = " and ".join(_js(n["who_json"]))
    if rc.get("uuid_match") == "different":
        return None
    if rc.get("state") == "new_files":
        return {"text": "Cleared to format in the camera on %s by %s, but this card now holds %d files that were not in that offload. Do not format it." % (when, names, rc.get("n_new", 0)), "level": "bad"}
    if rc.get("state") == "changed_files":
        return {"text": "Cleared to format in the camera on %s by %s, but %d files on this card differ from the offload (other size or time). Do not format it." % (when, names, rc.get("n_changed", 0)), "level": "bad"}
    if rc.get("state") == "clean" and rc.get("uuid_match") == "equal" and any(x.get("volume_uuid") and x.get("volume_uuid") == (v or {}).get("volume_uuid") for x in s["eff"]["active"]):
        if (rc.get("missing_on_card") or 0) > 0:
            return {"text": "This card was cleared and has since been formatted or emptied (it holds fewer files than the offload).", "level": "warn"}
        return {"text": "Cleared to format in the camera on %s by %s." % (when, names), "level": "ok"}
    return {"text": "This looks like card %s, but it cannot be proven. Not cleared." % (job.get("card_label") or "?"), "level": "warn"}


def list_(project=None, day=None, job=None, state=None, limit=500):
    where, args = [], []
    if job:
        where.append("c.job_id=?"); args.append(int(job))
    if project:
        where.append("j.project_id=?"); args.append(int(project))
    if day:
        where.append("j.day_id=?"); args.append(int(day))
    from . import visible
    if not job:
        where.append(visible.live_job_sql("j"))                # a soft-deleted project's cards are not listed (display filter); a job asked for by id still answers
    rs = db.q("SELECT c.job_id FROM card_clearance c JOIN job j ON j.id=c.job_id %s GROUP BY c.job_id ORDER BY c.job_id DESC LIMIT ?" % (("WHERE " + " AND ".join(where)) if where else ""), args + [limit])
    out = []
    for r in rs:
        t = tile(r["job_id"])
        if state and t["state"] != state:
            continue
        out.append({"job_id": r["job_id"], **t, "history": _history(r["job_id"]), "project_deleted": bool(visible.has_stamps() and db.one("SELECT 1 FROM job j WHERE j.id=? AND %s" % visible.job_project_deleted_sql("j"), (r["job_id"],)))})
    return out


def closing(day_id):
    """GET /api/day/<id>/closing"""
    from . import clipmeta, gaps
    jobs = db.q("SELECT j.*, c.label cam FROM job j LEFT JOIN camera c ON c.id=j.camera_id WHERE j.day_id=? AND j.state NOT IN ('cancelled') ORDER BY j.id", (int(day_id),))
    unfinished, not_cleared, dfail = [], [], []
    for j in jobs:
        if j["state"] != "done":
            unfinished.append({"job": j["id"], "camera": j["cam"], "card": j.get("card_label"), "state": j["state"]})
            continue
        t = tile(j["id"], j)
        if t["state"] != "cleared":
            not_cleared.append({"job": j["id"], "camera": j["cam"], "card": j.get("card_label"), "status": t["state"]})
        cnt = clipmeta.job_counts(j["id"]) or {}
        if cnt.get("failed"):
            dfail.append({"job": j["id"], "card": j.get("card_label"), "failed": cnt["failed"]})
    d = db.one("SELECT project_id FROM shoot_day WHERE id=?", (int(day_id),))
    open_n, cards = 0, []
    if d:
        res = gaps.compute(d["project_id"], day_id=day_id)
        open_n = res["totals"]["open"]
        for x in res.get("expected_all", []):             # read per day, not per camera: a day where no card has finished yet still names its missing cards
            if x["day_id"] == int(day_id):
                cards += [m for m in x["missing"] if m not in x["explained"]]
    verified = sum(1 for j in jobs if j["state"] == "done")
    return {"unfinished": unfinished, "not_cleared": not_cleared, "decode_failed": dfail, "gaps_open": open_n, "gaps_unexplained_cards": cards, "verified": verified, "cleared": verified - len([x for x in not_cleared if True]),
            "cards": len(jobs)}


# ===================================================================================================================== old table
def migrate_legacy():
    """format_clear rows (names-only, never replicated) -> card_clearance 'legacy' signs, grouped by job and a 2 second window. Idempotent through legacy_src. The old table stays."""
    if not db.one("SELECT name FROM sqlite_master WHERE type='table' AND name='format_clear'"):
        return 0
    mark = (db.one("SELECT MAX(legacy_src) m FROM card_clearance WHERE legacy_src IS NOT NULL") or {}).get("m") or 0      # legacy_src = the LAST old row of a group: everything up to it is migrated
    todo = [r for r in db.q("SELECT * FROM format_clear WHERE id>? ORDER BY id", (mark,))]
    groups = []
    for r in todo:
        t = _epoch(r["ts"])
        if groups and groups[-1]["job_id"] == r["job_id"] and abs(t - groups[-1]["t"]) <= 2:
            groups[-1]["rows"].append(r)
        else:
            groups.append({"job_id": r["job_id"], "t": t, "rows": [r]})
    n = 0
    from . import dual
    for g in groups:
        first = g["rows"][0]
        j = db.one("SELECT card_label FROM job WHERE id=?", (g["job_id"],))
        row = {"kind": "sign", "job_id": g["job_id"], "withdraws_json": None, "saw_json": "[]", "card_key": None, "card_label": (j or {}).get("card_label") or first.get("card_label"), "camera_label": None, "volume_uuid": None,
               "who_json": json.dumps([x["who"] for x in g["rows"]]), "note": first.get("note"), "seen_json": None, "skipped_json": None, "skip_reason": None, "basis_json": None, "basis_hash": None, "via": "legacy",
               "host": safetyutil.host(), "ts": first["ts"], "ts_utc": dual.now_utc(), "legacy_src": g["rows"][-1]["id"]}
        _insert(row)
        n += 1
    return n


def _epoch(ts):
    try:
        return time.mktime(time.strptime((ts or "")[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return 0.0
