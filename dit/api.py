"""Everything the page and agents see, as plain functions returning JSON-able data."""
from __future__ import annotations
import json, logging, os, re, shutil, time
from . import truth, choice, firstrun, config, db, guard, notify, audit, ident, gear as gearmod, projects, reports, chain, takes, visible, repl, node, dual, slate, dupcard, VERSION

log = logging.getLogger("dit.api")


def fmt_free():
    _d = os.path.dirname(config.db_path()); u = shutil.disk_usage(_d if os.path.isdir(_d) else "/")
    return {"free": u.free, "total": u.total, "pct": round(u.free / u.total * 100, 1)}


def _job_progress(hub, jid):
    r = hub.running.get(jid)
    return r["progress"].snapshot() if r else None


def _safety(j):
    """Card safety on the tile (spec 7.1): the fixed clearance row, the decode chip and the gap chip. Cheap: stored numbers and one indexed query; never a card walk, never a gap computation."""
    out = {"clearance": None, "decode_chip": None, "gap_chip": None, "decode": None}
    try:
        from . import clearance, clipmeta, gaps
        out["clearance"] = clearance.tile(j["id"], j)
        if j["state"] in ("done", "one_copy", "attention", "mhl_error"):
            c = clipmeta.job_counts(j["id"])
            out["decode_chip"] = (c or {}).get("chip") or "Decode: not checked"
            out["decode"] = {k: (c or {}).get(k) for k in ("ok", "warn", "failed", "not_checked", "pending", "total", "summary")} if c else None
            g = gaps.card_gaps(j["id"], warm_only=True)
            out["gap_chip"] = "Gaps: checking" if g is None else ("Gaps: none" if g["count"] == 0 else "Gaps: %d" % g["count"])
    except Exception:
        log.exception("card safety payload")
    return out


def card_title(j):
    """The card's own name for every title: an old stored label 'card-<name>' shows as '<name>'. Display only: no file is renamed."""
    l = j.get("card_label")
    if l and l.startswith("card-") and l == "card-" + (j.get("source_name") or ""):
        return l[5:]
    return l


def _partial(j, g):
    pj = g.get("partial_of")
    if not pj:
        return None
    o = db.one("SELECT roll FROM job WHERE id=?", (pj,)) or {}
    return {"job": pj, "roll": o.get("roll"), "new": g.get("partial_new"),
            "text": "Only the %s new file(s) were copied: the rest of this card is already in %s." % (g.get("partial_new") or j.get("total_files") or "", o.get("roll") or "an earlier roll")}


def job_card(hub, j):
    cam = db.one("SELECT * FROM camera WHERE id=?", (j["camera_id"],)) if j.get("camera_id") else None
    gcam = db.one("SELECT code,uid,name FROM gear WHERE uid=?", (cam["gear_uid"],)) if cam and cam.get("gear_uid") else None
    dests = db.q("SELECT d.role, d.state, d.reason, d.verified_files, d.mhl_ok, dr.name drive FROM job_dest d LEFT JOIN drive dr ON dr.id=d.drive_id WHERE d.job_id=? ORDER BY d.role", (j["id"],))
    g = json.loads(j.get("guess_json") or "{}")
    prog = _job_progress(hub, j["id"])
    alerts = db.q("SELECT id,kind,level,text FROM alert WHERE job_id=? AND active=1 ORDER BY id", (j["id"],))
    state = j["state"]
    label = {"done": "Verified: safe to eject", "one_copy": "ONE COPY ONLY: not safe to eject or format", "running": (prog or {}).get("phase", "working"), "waiting": "Waiting for a backup drive",
             "paused": "Paused", "blocked": "Blocked", "attention": "Needs attention: do not format the card", "mhl_error": "MHL error: copies verified, ASC MHL needs a retry", "failed": "Failed", "queued": "Starting", "cancelled": "Canceled (nothing was copied)"}.get(state, state)
    copied = truth.is_copied(j["id"])
    if state == "done" and not copied:                        # nothing verified means nothing is "safe": never show a green card for a job without a verified copy
        state, label = "failed", "Failed: no verified copy"
    return {"job_id": j["id"], "copied": copied, "state": state, "label": label, "reason": j.get("reason"), "camera": cam["label"] if cam else None, "camera_model": ((cam or {}).get("brand") or "") + " " + ((cam or {}).get("model") or ""),
            "camera_code": gcam and gcam.get("code"), "operator": j.get("operator"), "card_label": card_title(j), "roll": j.get("roll"), "source_name": j["source_name"],
            "duplicate": dupcard.duplicate_info(j), "partial_of": _partial(j, g),
            "identity": j["identity"], "identity_reason": j.get("identity_reason"), "evidence": ((g.get("evidence") or {}).get("items") or [])[:12], "decision": g.get("decision"),
            "progress": prog, "files": j["total_files"], "bytes": j["total_bytes"], "copies": dests, "safe": state == "done" and copied, "unsafe": bool(j["unsafe"]),
            "source_verified": j["source_verified"], "alerts": alerts, "started": j.get("started"), "finished": j.get("finished"), "day_id": j["day_id"], "project_id": j["project_id"],
            "can_resolve": j["identity"] == "unresolved", "identity_offer": _identity_offer(j), "auto_camera": _auto_camera(j, g), "detected": _detected(j["id"]), **_folders(j), **_safety(j)}


def _folders(j):
    """Folder structure fields of a job card: the card it came from, the pinned layout, and the open question when a copy could not get its folders."""
    from . import cardinfo
    out = {"card_info": cardinfo.for_job(j) or None, "card_line": cardinfo.line(cardinfo.for_job(j)) or None, "layout": None, "role_choice": None}
    try:
        if j.get("layout_json"):
            lay = json.loads(j["layout_json"])
            out["layout"] = {k: lay.get(k) for k in ("rel", "rev", "day_n", "day_date", "roll_no", "cam_slug", "kind", "clip_type")}
        st = json.loads(j.get("role_choice") or "{}")
        if st.get("state") == "ask":
            out["role_choice"] = {"failed": st.get("failed"), "ok": st.get("ok"), "waiting": bool(st.get("waiting")),
                                  "question": "Backup %s could not create its folders. You can choose to copy to %s now and finish %s when it is fixed." % (" and ".join(st.get("failed") or {}), " and ".join(st.get("ok") or []), " and ".join(st.get("failed") or {})),
                                  "actions": [{"id": "copy_now", "label": "Copy to %s now" % " and ".join(st.get("ok") or [])}, {"id": "wait", "label": "Wait for %s" % " and ".join(st.get("failed") or {})}]}
    except ValueError:
        pass
    return out


def drive_card(hub, v=None, row=None):
    row = row or db.one("SELECT * FROM drive WHERE id=?", (v["drive_id"],))
    roles = hub.drive_roles(row["id"])
    proj = hub.active_project()
    mount = v["mount"] if v else None
    free = guard.free_bytes(mount) if v else None
    used_by = []
    for r in roles:
        b = db.one("SELECT COALESCE(SUM(j.total_bytes),0) b FROM job_dest d JOIN job j ON j.id=d.job_id WHERE d.drive_id=? AND j.project_id=?", (row["id"], r["project_id"]))["b"]
        used_by.append({"project": r["project"], "role": r["role"], "bytes": b})
    mine = next((r for r in roles if proj and r["project_id"] == proj["id"]), None)
    left, est = (projects.days_left(row["id"], proj["id"], free) if (proj and mine and free is not None) else (None, None))
    state = "Not attached" if not v else ("Not proven (no sentinel)" if v["kind"] != "drive" else ("Assigned" if mine else ("Belongs to another project" if roles else "Unassigned")))
    if v and free is not None and free < float(db.get_setting("min_free_block_gb", 5)) * 1e9:
        state = "Full"
    return {"drive_id": row["id"], "name": row["name"], "serial": row["hw_serial"], "uuid": row["volume_uuid"], "capacity": row["capacity"], "free": free, "attached": bool(v),
            "role": mine["role"] if mine else None, "state": state, "used_by": used_by, "days_left": left, "days_estimate": est, "mount": mount, "other_projects": [r["project"] for r in roles if not mine]}


def report_title(level, ref):
    """A name a person can read for a made report: 'Card report, Cam A A007 (CAMA_A007)' instead of 'card · job3' (review ux-shoot-day-09)."""
    ref = str(ref or "")
    kind = {"card": "Card report", "thumbs": "Thumbnail sheet", "clips": "Clip list", "day": "Day report", "project": "Project report", "clip": "Clip report", "volume": "Drive report", "contact": "Contact sheet"}.get(level, str(level).capitalize())
    import re
    m = re.match(r"^job(\d+)(?:-(.+))?$", ref)
    if m:
        j = db.one("SELECT j.card_label, j.source_name, j.roll, cam.label cam FROM job j LEFT JOIN camera cam ON cam.id=j.camera_id WHERE j.id=?", (int(m.group(1)),))
        if j:
            who = " ".join(x for x in (j.get("cam"), j.get("card_label")) if x) or j["source_name"]
            extra = ", roll " + j["roll"] if j.get("roll") else ""
            lay = " (%s layout)" % m.group(2) if level == "clips" and m.group(2) else ""
            return "%s, %s%s%s" % (kind, who, extra, lay)
        return "%s, card %s" % (kind, m.group(1))
    m = re.match(r"^day(\d+)$", ref)
    if m:
        d = db.one("SELECT n, date FROM shoot_day WHERE id=?", (int(m.group(1)),))
        if d:
            return "%s, D%02d %s" % (kind, d["n"], d["date"])
    m = re.match(r"^project(\d+)$", ref)
    if m:
        p = db.one("SELECT name FROM project WHERE id=?", (int(m.group(1)),))
        if p:
            return "%s, %s" % (kind, p["name"])
    return "%s, %s" % (kind, ref)


def report_groups(rows):
    """For the Reports tab: every report row gets job_id / day_id, and `jobs` / `days` describe them:
    a job = the card name with the camera the card's own files name ('GoPro HERO8 Black · Untitled'), start-end time, the Copy A / B drive names, files and bytes; a day = D01 and its date."""
    import re
    from . import ident
    jobs, days = {}, {}
    for r in rows:
        ref = str(r.get("ref") or "")
        m = re.match(r"^job(\d+)(?:-.+)?$", ref)
        d = re.match(r"^day(\d+)$", ref)
        r["job_id"] = int(m.group(1)) if m else None
        r["day_id"] = int(d.group(1)) if d else None
        if m and r["job_id"] not in jobs:
            j = db.one("SELECT j.id, j.day_id, j.card_label, j.source_name, j.started, j.finished, j.total_files, j.total_bytes, j.guess_json, j.identity, cam.label cam FROM job j LEFT JOIN camera cam ON cam.id=j.camera_id WHERE j.id=?", (r["job_id"],))
            if not j:
                continue
            try:
                det = ident.detect(((json.loads(j.get("guess_json") or "{}")).get("evidence") or {}).get("items") or [])
            except ValueError:
                det = None
            dests = db.q("SELECT d.role, dr.name drive FROM job_dest d LEFT JOIN drive dr ON dr.id=d.drive_id WHERE d.job_id=? AND d.state='complete' ORDER BY d.role", (j["id"],))
            jobs[r["job_id"]] = {"id": j["id"], "day_id": j["day_id"], "card": j["card_label"] or j["source_name"], "camera": j.get("cam") or (det or {}).get("label") or "", "started": j.get("started"), "finished": j.get("finished"),
                                 "files": j["total_files"], "bytes": j["total_bytes"], "copies": [{"role": x["role"], "drive": x["drive"]} for x in dests]}
    for r in rows:
        did = r["day_id"] or (jobs.get(r["job_id"]) or {}).get("day_id")
        if did and did not in days:
            dd = db.one("SELECT id, n, date FROM shoot_day WHERE id=?", (did,))
            if dd:
                days[did] = {"id": dd["id"], "n": dd["n"], "date": dd["date"]}
    return {"jobs": {str(k): v for k, v in jobs.items()}, "days": {str(k): v for k, v in days.items()}}


_NC = {}                     # (mount, name, uuid) -> (checked at, reason or None)
_NC_TTL = 300


def _never_card(v):
    """choice.card_blocked reads the root of the volume; /api/state is the page's poll and an unknown (maybe failing) drive can stall that read, so the answer is
    kept per mount for a few minutes instead of listing the drive on every poll."""
    k = (v.get("mount"), v.get("name"), v.get("volume_uuid"))
    t = time.monotonic()
    hit = _NC.get(k)
    if hit and t - hit[0] < _NC_TTL:
        return hit[1]
    if len(_NC) > 64:
        _NC.clear()
    r = choice.card_blocked(v)
    _NC[k] = (t, r)
    return r


def state(hub):
    proj = hub.active_project()
    day = hub.active_day(proj, create=False) if proj else None
    cards = []
    seen_jobs = set()
    for m, v in sorted(hub.vols.items()):
        k = v.get("kind")
        if k in ("system", "needs_choice", "ignored"):       # a drive waiting for its first answer is listed in pending_drives, not as a card
            continue
        if k == "drive":
            cards.append({"key": "d:%s" % v["drive_id"], "type": "drive", **drive_card(hub, v)})
        elif k == "card":
            if v.get("volume_uuid"):
                j = db.one("SELECT * FROM job WHERE source_uuid=? ORDER BY id DESC LIMIT 1", (v["volume_uuid"],))
            else:
                j = db.one("SELECT * FROM job WHERE source_uuid IS NULL AND (source_name=? OR source_name=?) ORDER BY id DESC LIMIT 1", (v["name"], chain.base_name(v["name"])))
            c = {"key": "c:%s" % (v.get("volume_uuid") or v["name"]), "type": "card", "name": v["name"], "serial": v.get("hw_serial"), "capacity": v.get("capacity"), "uuid": v.get("volume_uuid"),
                 "family": v.get("family"), "read_only": bool(v.get("readonly_mount")), "ro_note": v.get("ro_note"),
                 "drive_key": v.get("drive_key") or choice.make_key(v), "awaiting_copy": bool(hub.card_awaiting(v)), "mount": m}
            if j and j["state"] == "cancelled":
                seen_jobs.add(j["id"])                                   # a cancelled job with nothing copied is not the card's story: the card shows its own waiting state
                j = None
            if j:
                seen_jobs.add(j["id"]); c.update(job_card(hub, j))
                try:
                    from . import clearance
                    c["replug"] = clearance.replug(j["id"], v)       # the sentence a re-plugged card carries (A.7); the listing ran once at plug-in
                except Exception:
                    log.exception("replug sentence")
            ac = v.get("already_copied")
            if ac:                                                   # warned and stopped: the tile shows the warning, "Copy again" (typed reason) and "Eject card"; never a Start button
                c["already_copied"] = {k: ac.get(k) for k in ("job_id", "roll", "finished", "copy_a", "copy_b", "text", "compared")}
                c["awaiting_copy"] = False
            if c["awaiting_copy"]:
                nt = bool(v.get("no_target"))
                br = bool(hub.backup_ready(proj["id"])[0]) if proj else False
                lbl = ("Waiting: no backup drive selected" if nt else "No project is set: pick or create one below, then press Start" if not proj else "Ready: press Start to copy this card") if (v.get("copy_chosen") or nt) else ("No project is set: pick or create one below, then press Start offload" if not proj else ("Ready: press Start offload to copy this card" if br else "Waiting: choose a backup drive below, then press Start offload"))
                c.update({"state": "waiting_copy", "copied": False, "copy_chosen": bool(v.get("copy_chosen")), "project_set": bool(proj), "no_target": nt, "backup_ready": br, "identity": None, "identity_reason": None, "can_resolve": False, "label": lbl})
            elif j:
                pass
            elif ac:
                c.update({"state": "already_copied", "copied": True, "label": ac.get("text") or "Already copied"})
            elif v.get("pending_project") or not proj:
                auto = db.get_setting("card_start", "ask") == "auto"
                c.update({"state": "waiting", "copied": False, "backup_ready": False, "label": ("No active project: pick or create one below, choose a backup drive, and it starts by itself" if auto else "No active project: pick or create one below, choose a backup drive, then press Start offload") if not proj else "Identifying"})
            else:
                c.update({"state": "queued", "label": "Starting: the copy begins in a moment"})      # no job, nothing it waits for: the housekeeping pass (resume_waiting_cards) starts it within seconds; never a bare "Identifying"
            cards.append(c)
        else:
            nc = _never_card({**v, "mount": m})                    # the same rule mark_card enforces: the page hides "Treat as a card" when it is set (2T5-*, 4TE##, system volume, any .2t5- marker)
            tb = choice.target_blocked({**v, "mount": m})              # UI contract: target_allowed / target_blocked_why (a system drive is never a backup drive; the page shows no Prepare button)
            cards.append({"key": "u:%s" % (v.get("volume_uuid") or v["name"]), "type": "unclassified", "name": v["name"], "serial": v.get("hw_serial"), "capacity": v.get("capacity"), "free": v.get("free"), "mount": m, "why": v.get("why"),
                          "never_card": nc is not None, "never_card_why": nc, "target_allowed": tb is None, "target_blocked_why": tb})
    need = [c for c in cards if c.get("type") == "card" and c.get("state") in ("waiting", "waiting_copy") and not c.get("copied")]
    if need:                                          # a card that waits for a backup drive carries the known backup drives, so its Copy A / Copy B choosers repaint by themselves
        try:
            from . import alldrives
            ch = alldrives.listing(hub)["options"]
        except Exception:
            log.exception("backup choices")
            ch = []
        for c in need:                                # the dropdown options (group backup / other, state ready | unmounted | absent): dit/alldrives.backup_options
            c["backup_choices"], c["other_known"] = ch, len([x for x in ch if x["group"] == "other"])
    attached_ids = {v.get("drive_id") for v in hub.vols.values() if v.get("kind") == "drive"}
    if proj:
        for role, row in hub.assignments(proj["id"]).items():
            if row and row["id"] not in attached_ids:
                cards.append({"key": "d:%s" % row["id"], "type": "drive", **drive_card(hub, None, row)})
    try:                                              # known backup drives that are connected but not mounted (e.g. STUDIO-VAULT-A/B): a tile with a Mount button, mounted only on his click (POST /api/drive/mount)
        from . import unmounted as _unm
        if _unm.snapshot():                           # the cached scan (never waits for diskutil, keeps its rate limits); an empty cache costs nothing
            from . import alldrives
            have = {c.get("drive_id") for c in cards if c.get("type") == "drive"} | {(c.get("name") or "").upper() for c in cards if c.get("type") == "drive"}
            for d in alldrives.listing(hub)["drives"]:
                if d.get("state") == "unmounted" and d.get("mountable") and d.get("role") in ("backup", "choose", "ignore") and d.get("drive_id") not in have and (d.get("name") or "").upper() not in have:
                    cards.append({"key": ("d:%s" % d["drive_id"]) if d.get("drive_id") else "m:%s" % d["key"], "type": "drive", "drive_id": d.get("drive_id"), "name": d["name"], "serial": None, "uuid": d.get("uuid"), "capacity": d.get("capacity"), "free": d.get("free"),
                                  "attached": False, "mountable": True, "mount_key": d["key"], "role": None, "state": "Connected, not mounted", "used_by": [], "days_left": None, "days_estimate": None, "mount": None, "other_projects": []})
    except Exception:
        log.exception("unmounted drive tiles")
    from . import phoneops
    _off = phoneops.dismissed_ids()                                                   # taken off the list from the phone (a display filter; the job and its files stay)
    recent = visible.tag_jobs([job_card(hub, j) for j in db.q("SELECT * FROM job j WHERE %s ORDER BY j.id DESC LIMIT 30" % visible.live_job_sql("j")) if j["id"] not in seen_jobs and j["id"] not in _off])       # SETTLED jobs of a soft-deleted project are not listed (display filter, post-deploy 2026-11-09); the others stay, tagged project_deleted
    # every active failure and warning always reaches the page; routine ok/info rows (a "safe to eject" per card) are capped, so an old failure never drops out behind them
    _cols = "id,kind,level,text,card_key,created,tg_state,job_id"
    _live = visible.live_alert_sql("alert")                    # a SETTLED alert of a soft-deleted project is not shown; a bad/warn one of an unsettled job stays, tagged project_deleted
    _pd = "(CASE WHEN %s THEN 1 ELSE 0 END) project_deleted" % visible.alert_project_deleted_sql("alert")
    alerts = sorted(db.q("SELECT %s, %s FROM alert WHERE active=1 AND level IN ('bad','warn') AND %s ORDER BY id DESC LIMIT 200" % (_cols, _pd, _live))
                    + db.q("SELECT %s, %s FROM alert WHERE active=1 AND level NOT IN ('bad','warn') AND %s ORDER BY id DESC LIMIT 40" % (_cols, _pd, _live)), key=lambda r: -r["id"])
    alerts = hide_silent_new_drive(alerts)
    for a_ in alerts:
        a_["project_deleted"] = bool(a_.get("project_deleted"))
    return {"version": VERSION, "now": db.now(), "project": proj, "day": day, "cards": cards, "pending_drives": hub.pending_drives(), "drives_pending": len(hub.pending_drives()), "system_ignored": hub.system_ignored(), "recent_jobs": recent, "hidden_offloads": {"count": hidden_offloads_count()}, "alerts": alerts, "internal": fmt_free(), "telegram": notify.status(),
            "setup_needed": firstrun.needed(), "keep_awake": hub.keep.active, "last_wake": hub.last_wake, "link": (dual.link_info(hub) if node.configured() else repl.link_info(hub)), "live": getattr(hub, "live", True), "settings": {**{k: db.get_setting(k) for k in config.DEFAULTS}, "slate_ai_key_set": _ai_keys()},
            "slate_ai_provider": db.get_setting("slate_ai_provider", "none"), "slate_ai_mode": db.get_setting("slate_ai_mode", "cli"), "slate_ai_model": db.get_setting("slate_ai_model", ""), "slate_ai_key_set": _ai_keys()}


def hide_silent_new_drive(alerts):
    """Drop new_drive alerts of a volume the app never asks about (system / excluded / Drive-copy). In Python, after the query: the other Mac's next ship re-activates rows the once-cleanup
    resolved, so this is the display-time guard (review ops-2). Telegram never carried them (telegram=False)."""
    return [a for a in alerts if not (a.get("kind") == "new_drive" and guard.silent_system(a.get("card_key")))]


def hidden_offloads_count():
    return db.one("SELECT COUNT(*) n FROM job j WHERE %s" % visible.hidden_job_sql("j"))["n"]


def hidden_offloads(hub):
    """GET /api/hidden_offloads: the settled jobs of soft-deleted projects that the Offload page does not list, in the shape of recent_jobs rows (report / MHL / clearance links included),
    plus project_name and deleted_at. Read-only, no row limit."""
    out = []
    if not visible.has_stamps():
        return {"jobs": []}
    for j in db.q("SELECT j.*, p.name project_name, p.deleted_at project_deleted_at FROM job j JOIN project p ON p.id=j.project_id WHERE %s ORDER BY j.id DESC" % visible.hidden_job_sql("j")):
        pn, da = j.pop("project_name"), j.pop("project_deleted_at")
        c = job_card(hub, j)
        c.update(project_deleted=True, project_name=pn, deleted_at=da)
        out.append(c)
    return {"jobs": out}


def deleted_projects():
    """The soft-deleted projects with how many offloads are hidden and how many unfinished rows are still shown (Setup -> Deleted)."""
    if not visible.has_stamps():
        return []
    out = []
    for p in db.q("SELECT id,name,client,deleted_at FROM project dp WHERE %s ORDER BY deleted_at DESC LIMIT 100" % visible.project_deleted_sql("dp")):
        hid = db.one("SELECT COUNT(*) n FROM job j WHERE j.project_id=? AND %s" % visible.settled_job_sql("j"), (p["id"],))["n"]
        unf = db.one("SELECT COUNT(*) n FROM job j WHERE j.project_id=? AND NOT %s" % visible.settled_job_sql("j"), (p["id"],))["n"]
        out.append({**p, "hidden_offloads": hid, "unfinished_visible": unf})
    return out


def _ai_keys():
    """{claude|gemini|openai|local: bool}: is an API key stored in this Mac's Keychain (existence only, never the key)."""
    try:
        from . import slateai
        return slateai.keys_set()
    except Exception:
        return {}


def project_detail(pid):
    p = db.one("SELECT * FROM project WHERE id=?", (pid,))
    return {"project": p, "details": projects.details(pid) if p else None, "days": db.q("SELECT d.*, (SELECT COUNT(*) FROM job j WHERE j.day_id=d.id) cards FROM shoot_day d WHERE project_id=? ORDER BY n DESC", (pid,)),
            "cameras": [{**c, "lenses": db.q("SELECT g.uid,g.code,g.name FROM camera_lens l JOIN gear g ON g.uid=l.gear_uid WHERE l.camera_id=?", (c["id"],)),
                         "gear": db.one("SELECT uid,code,name FROM gear WHERE uid=?", (c["gear_uid"],)) if c.get("gear_uid") else None} for c in db.q("SELECT * FROM camera WHERE project_id=? ORDER BY label", (pid,))],
            "cards": db.q("SELECT c.*, cam.label camera FROM card c LEFT JOIN camera cam ON cam.id=c.camera_id WHERE c.project_id=? ORDER BY c.card_label", (pid,)),
            "drives": db.q("SELECT a.role, d.* FROM drive_assign a JOIN drive d ON d.id=a.drive_id WHERE a.project_id=?", (pid,))}


def _slate_brief(m):
    """What the Clips row needs of a slate reading: where, how sure, the other values read, whether a frame is kept. None when no slate was read."""
    s = m.get("slate_read")
    if not s:
        return None
    sg, ag = m.get("slate_suggest"), m.get("slate_agent")
    return {"suggestion": {"agent": sg.get("agent"), "fields": sg.get("fields"), "note": sg.get("note"), "ts": sg.get("ts")} if sg and sg.get("status") == "open" else None,
            "agent": {"agent": ag.get("agent"), "result": ag.get("result"), "note": ag.get("note"), "ts": ag.get("ts")} if ag else None,
            "provenance": {f: ("typed" if not e.get("src") else "undone" if e.get("src") == "agent-undone" else e["src"]) for f, e in (m.get("user") or {}).items() if f in ("scene", "shot", "take", "roll", "camera")},
            "thumb": bool(s.get("thumb")), "region": s.get("region"), "t": s.get("t"), "upside_down": bool(s.get("upside_down")), "conf": s.get("conf"), "filled": s.get("filled") or [],
            "unread": bool(s.get("unread")),
            "fields": {k: v.get("v") for k, v in (s.get("fields") or {}).items()}, "text": s.get("text")}


def _auto_camera(j, g):
    """The camera the app added or picked by itself for this card (shown as a one-line note with Undo), while it is still the card's camera."""
    a = (g or {}).get("auto_camera")
    if not a or a.get("undone") or j.get("camera_id") != a.get("camera_id"):
        return None
    return {"label": a["label"], "camera": a["camera"], "how": a["how"]}


def _identity_offer(j):
    try:
        from . import chain
        return chain.Hub.detected_offer(None, j)
    except Exception:
        return None


def _detected(job_id):
    try:
        from . import camprofile
        return camprofile.summary(job_id) or None
    except Exception:
        return None


OBJECT_FILTERS = ("object", "objects_min")
_OBJ_TOKEN = re.compile(r'(?:(?<=\s)|^)(-?object:"[^"]*"|-?object:\S+|objects_min:\S+)')


def object_tokens(q):
    """The object tokens of a search text, quote-aware, taken out BEFORE the whitespace split: `object:car`, `object:"steering wheel"`, `-object:person`, `objects_min:3` (several `object:` = any of).
    -> (the rest of the text, {"any": [...], "none": [...], "min": n}).  Every other key is left to the existing split."""
    out = {"any": [], "none": [], "min": 0}
    text = q or ""

    def take(m):
        t = m.group(1)
        neg = t.startswith("-")
        key, _, val = t.lstrip("-").partition(":")
        val = val.strip().strip('"').strip().lower()
        if key == "objects_min":
            try:
                out["min"] = max(out["min"], int(val))
            except ValueError:
                pass
        elif val:
            (out["none"] if neg else out["any"]).append(val)
        return " "
    return _OBJ_TOKEN.sub(take, text).strip(), out


SOUND_FILTERS =("kind", "scene", "take", "shot", "circled", "wild", "roomtone", "falsestart", "rate", "qc", "recorder", "tape", "state", "track", "locked")


def _sound_view(m):
    """What the Clips row and the sound log need of a sound clip, small: format, TC, tracks with levels, flags, recorder, chips (QC)."""
    s = m.get("sound") or {}
    return {k: s.get(k) for k in ("ok", "rate", "bits", "channels", "duration", "tc_label", "tc_source", "tc_fps", "tracks", "track_names", "flags", "recorder", "chips", "ixml", "problems", "error")}


def _sound_filter(key, val, m, kind, link):
    """key:value filters for the Clips search. kind:sound  scene:12a  take:3  circled:yes  wild:yes  rate:44100  qc:clipping  recorder:zoom  track:boom  state:unmatched  locked:yes"""
    s = m.get("sound") or {}
    fl = dict(s.get("flags") or {})
    for f_ in ("wild", "roomtone", "falsestart"):
        fl[f_] = bool(fl.get(f_)) or bool(slate.get(m, f_, False))
    ix = s.get("ixml") or {}
    yes = val in ("yes", "true", "1", "")
    if key == "kind": return kind == val
    if key == "scene": return val in str(slate.get(m, "scene") or ix.get("scene") or (m.get("technical") or {}).get("scene") or "").lower()
    if key == "take":
        from . import avsync as _a
        return _a._norm_id(val) == _a._norm_id(slate.get(m, "take") or ix.get("take") or (m.get("technical") or {}).get("take") or "")
    if key == "shot": return val in (slate.get(m, "shot") or "").lower()
    if key == "circled": return slate.circled(m, fl.get("circled")) == yes
    if key in ("wild", "roomtone", "falsestart"): return bool(fl.get(key)) == yes
    if key == "rate": return str(s.get("rate") or "") == val
    if key == "qc": return any(c.get("id") == val for c in s.get("chips") or [])
    if key == "recorder": return val in json.dumps(s.get("recorder") or {}).lower()
    if key == "tape": return val in (ix.get("tape") or "").lower()
    if key == "track": return any(val in (n or "").lower() for n in s.get("track_names") or [])
    if key == "state": return (link or {}).get("state", "unmatched") == val
    if key == "locked": return bool((link or {}).get("locked")) == yes
    return True


LIBRARY_MAX_ROWS = 50000                     # clip rows read per call; a bigger library reports truncated=true instead of dropping the oldest silently


def library(q=None, limit=300, offset=0, job=None):
    """The clips of one page (a list). See library_page for the total."""
    return library_page(q, limit, offset, job)["clips"]


def library_page(q=None, limit=300, offset=0, job=None):
    """One entry per TAKE (split and chaptered files grouped, see takes.py). A card offloaded twice is listed once (matched by card, never by
    file name); the same file name on two different cards stays two clips.
    Newest first, in pages: {clips, total, offset, limit, truncated}. `total` counts every matching take, so the page can say 'N of M'. `job` limits to one job."""
    limit = max(1, min(int(limit), 20000))
    offset = max(0, int(offset))
    total = 0
    out = []
    if job is not None:
        rows = db.q("SELECT c.job_id, c.rel, c.meta_json, c.thumb, j.project_id, j.source_uuid, j.card_label, j.source_name FROM clip c JOIN job j ON j.id=c.job_id WHERE c.job_id=? AND %s ORDER BY c.job_id DESC, c.rel LIMIT ?" % visible.live_job_sql("j"), (int(job), LIBRARY_MAX_ROWS))        # a settled job of a soft-deleted project is not a clip anywhere
    else:
        rows = db.q("SELECT c.job_id, c.rel, c.meta_json, c.thumb, j.project_id, j.source_uuid, j.card_label, j.source_name FROM clip c JOIN job j ON j.id=c.job_id WHERE %s ORDER BY c.job_id DESC, c.rel LIMIT ?" % visible.live_job_sql("j"), (LIBRARY_MAX_ROWS,))
    truncated = len(rows) >= LIBRARY_MAX_ROWS
    metas = {(r["job_id"], r["rel"]): json.loads(r["meta_json"] or "{}") for r in rows}
    keep = takes.dedupe_by_card([{"card_key": takes.card_key(r), "rel": r["rel"], "job_id": r["job_id"], "checksum": (metas[(r["job_id"], r["rel"])].get("checksum") or {}).get("value"), "row": r} for r in rows])
    per = {}
    for k in keep:
        per.setdefault(k["job_id"], []).append(k["row"])
    q, ofil = object_tokens(q)
    oset = None
    if ofil["any"] or ofil["none"] or ofil["min"]:
        from . import locate_store
        oset = locate_store.clip_ids(ofil["any"], ofil["none"], ofil["min"])        # ONE indexed query per request; rows are kept by membership
    ql = [t for t in (q or "").lower().split() if ":" not in t or t.split(":", 1)[0] not in SOUND_FILTERS]
    flt = [tuple(t.split(":", 1)) for t in (q or "").lower().split() if ":" in t and t.split(":", 1)[0] in SOUND_FILTERS]
    from . import avsync
    try:
        lidx = avsync.link_index()
    except Exception:
        lidx = {"video": {}, "sound": {}}
    det_by_job = {}                                   # the "Detected: ..." line is a per-JOB fact: worked out once per job, not once per take
    for jid in sorted(per, reverse=True):
        rs = {r["rel"]: r for r in per[jid]}
        extras = [{"rel": x["rel"], "size": x["size"], "tech": {}} for x in db.q("SELECT rel,size FROM job_file WHERE job_id=?", (jid,)) if x["rel"] not in rs and not x["rel"].upper().endswith("MISC/VERSION.TXT")]   # LRV, THM, SRT ...: attached to their take, never listed as clips
        tks = [t for t in takes.group([{"rel": rel, "size": metas[(jid, rel)].get("size") or 0, "tech": metas[(jid, rel)].get("technical") or {}} for rel in sorted(rs)] + extras) if t["members"][0] in rs]
        for tk in tks:
            r = rs[tk["members"][0]]
            m = metas[(jid, r["rel"])]
            allr = [x for x in tk["members"] + tk["sidecars"] if x in rs]
            hay = " ".join(json.dumps(metas[(jid, x)]).lower() for x in allr)
            if ql and not all(t in hay for t in ql):
                continue
            kind = avsync.kind_of(m)
            lk = ((lidx["video"] if kind == "video" else lidx["sound"]).get((jid, r["rel"])) or {"state": "unmatched" if kind == "sound" else "pending", "locked": False, "links": [], "cands": []}) if kind != "other" else None
            if flt and not all(_sound_filter(k_, v_, m, kind, lk) for k_, v_ in flt):
                continue
            if oset is not None and (jid, r["rel"]) not in oset:
                continue
            total += 1
            if total <= offset or len(out) >= limit:                  # counted for 'N of M', but only the asked page is built
                continue
            t = m.get("technical") or {}
            dests = db.q("SELECT role,state FROM job_file_dest WHERE job_id=? AND rel IN (%s)" % ",".join("?" * len(allr)), (jid, *allr))
            copies = {}
            for d in dests:
                copies[d["role"]] = d["state"] if copies.get(d["role"], d["state"]) == d["state"] else "mixed"
            durs = [metas[(jid, x)].get("technical", {}).get("duration") for x in tk["members"] if x in rs and metas[(jid, x)].get("technical", {}).get("duration")]
            out.append({"job_id": jid, "rel": r["rel"], "name": takes.title(tk) if (len(allr) > 1 or tk.get("gopro")) else m.get("name"), "parts": len(allr), "take": tk["kind"] if len(allr) > 1 else None,
                        "sub": ((tk.get("gopro") or {}).get("line") or "") + ((" · " + tk["gopro"]["note"]) if (tk.get("gopro") or {}).get("note") else ""), "camera_audio": (tk.get("gopro") or {}).get("audio") or [],
                        "camera": (m.get("camera") or {}).get("label"), "lens": m.get("lens"), "operator": m.get("operator"), "roll": m.get("roll"),
                        "day": m.get("shooting_day"), "codec": t.get("codec"), "res": ("%sx%s" % (t.get("width"), t.get("height"))) if t.get("width") else None, "fps": t.get("fps"), "fps_flag": t.get("fps_flag"), "fps_expected": t.get("fps_expected"),
                        "duration": sum(float(d) for d in durs) if len(durs) > 1 else t.get("duration"), "tc": t.get("timecode"), "checksum": (m.get("checksum") or {}).get("value"),
                        "size": sum(metas[(jid, x)].get("size") or 0 for x in allr), "thumb": bool(r["thumb"]), "copies": copies, "rels": allr,
                        "user": (m.get("user") or {}), "slate": _slate_brief(m), "suggestion": __import__("dit.slateagent", fromlist=["x"]).suggestion_view(m), "card": r["card_label"] or r["source_name"], "project_id": r["project_id"],
                        "take_flags": tk.get("flags") or [], "take_members": tk["members"] if len(tk["members"]) > 1 else None, "sidecars": tk["sidecars"] or None,
                        "thumb_last": tk["members"][-1] if len(tk["members"]) > 1 else None, "detected": (det_by_job[jid] if jid in det_by_job else det_by_job.setdefault(jid, (_detected(jid) or {}).get("line"))),
                        "has_audio": bool(t.get("audio") or t.get("audio_tracks")), **__import__("dit.meta", fromlist=["x"]).squeeze_fields(t),
                        "kind": kind, "link": lk,"sound": _sound_view(m) if kind == "sound" else None, "slate_read": m.get("slate_read"),
                        "circled": slate.circled(m), "recorder_circled": bool(((m.get("sound") or {}).get("flags") or {}).get("circled")), "clip_id": "%d~%s" % (jid, __import__("urllib.parse", fromlist=["x"]).quote(r["rel"], safe="")), "proxy_state": (m.get("proxy") or {}).get("state"),
                        "note": "; ".join(x for x in (t.get("note"), tk["basis"] if len(allr) > 1 else None, tk["note"] or None) if x) or None})
    if out:                                           # a clip whose file cannot be found says so (Media Offline), with the reason; None when it is there
        from . import relink
        for c in out:
            c["offline"] = relink.flags(c["job_id"], c["take_members"] or [c["rel"]])
    if out and (db.get_setting("locate_on", False) or db.one("SELECT 1 FROM locate_clip LIMIT 1") or db.one("SELECT 1 FROM locate_tag LIMIT 1") or db.one("SELECT 1 FROM locate_queue LIMIT 1")):   # the object finder: one summary per card, in a few queries for the whole page
        try:
            from . import locate_api
            sm = locate_api.clip_summaries([(c["job_id"], c["rel"]) for c in out])
            for c in out:
                c["locate"] = sm.get((c["job_id"], c["rel"]))
        except Exception:
            log.exception("locate summaries")
    return {"clips": out, "total": total, "offset": offset, "limit": limit, "truncated": truncated}
