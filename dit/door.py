"""The agent door: what an agent (dit, the read-only agent) may read and do, over loopback only, with a per-agent token, every call audit-logged.

Rights (the maintainer, 2026-11-07; docs/AGENT-DOOR.md):
  read   - anyone on this Mac, no token needed (a token only adds attribution)
  dit    - token with rights "full": every write verb below, including the privileged ones (report / project delete, eject, unlock the Drive-copy volume, group changes)
  the read-only agent - token with rights "read": REFUSED on every write verb
  never  - format or erase a volume, delete media on any drive, start an offload without a physically inserted card: no verb exists; asking for one
           is refused and logged.
Tokens are random, shown once, stored only as a SHA-256 in <data>/door/tokens.json (0600).
"""
from __future__ import annotations
import hashlib, hmac, json, os, re, secrets, time
from . import audit, config, db, dual, node, expect, guard, projects, reports, reports2, clipmeta, notify, live, volumes, visible

READ_VERBS = {"whoami", "projects", "project", "days", "cameras", "drives", "jobs", "job", "live", "verify", "reports", "checks", "running", "alerts", "audit", "group", "door_log", "drives_pending", "clearance", "clearances", "decode", "gaps", "sync.card", "mc.groups", "names.list",
              "locate", "locate.search", "locate.settings", "locate.estimate", "locate.index"}              # the object finder (dit/locate_api.py): reads need no token
# verb -> (rights needed, privileged). privileged = needs the dit token even though the read-only agent is also "read": same rule, listed for the page and the tests
WRITE_VERBS = {
    "project.create": 0, "project.rename": 0, "day.create": 0, "day.rename": 0, "camera.expect": 0, "expect.set": 0, "drive.assign": 0, "report.build": 0,
    "job.second_copy": 0, "job.reverify": 0, "clip.poster": 0,
    "report.delete": 1, "report.restore": 1, "project.delete": 1, "project.restore": 1, "project.purge": 1, "drive.eject": 1, "drive_copy.unlock": 1, "drive_copy.lock": 1,
    "setting.set": 1,                                          # one named setting of THIS Mac (SETTING_SET below); audit-logged with the agent's name
    "card.clearance": 1, "clearance.withdraw": 1, "gap.explain": 1, "gap.reopen": 1, "group.invite": 1, "group.revoke": 1, "group.rotate": 1,
    "names.set": 0, "mc.regroup": 0, "mc.release": 0,           # track names and multicam groups: rows, audited with via='door:<agent>' (docs/AGENT-DOOR.md)
    "locate.set": 0, "locate.analyze": 0, "locate.run": 0, "locate.pause": 0, "locate.resume": 0, "locate.stop": 0, "locate.schedule": 0,      # the object finder: settings of THIS Mac or one project, analyze, run, pause, schedule; never writes media, reads a card or sends a frame anywhere
    "slate.claim": 0, "slate.fill": 0, "slate.skip": 0,        # agents fill unreadable slates (dit/slateagent.py, docs/slate-agents.md); fill never overwrites a value, "unsure" only suggests
}
SETTING_SET = {"card_start": ("ask", "auto")}                  # the only setting an agent may change: when a remembered card starts copying (this Mac only)
# Old verb names an existing agent may still send, from the launch file only: DIT_DOOR_VERB_ALIASES="old.name=new.name,..." (empty on any other install).
ALIASES = dict(p.split("=", 1) for p in (x.strip() for x in os.environ.get("DIT_DOOR_VERB_ALIASES", "").split(",")) if "=" in p)
NEVER = {"volume.format", "volume.erase", "media.delete", "file.delete", "offload.start_without_card", "card.format", "card.erase", "drive.format"}
RIGHTS = {"full": set(WRITE_VERBS), "read": set()}


class Denied(Exception):
    def __init__(self, msg, code=403):
        super().__init__(msg); self.code = code


def _path():
    return config.path("door", "tokens.json")


def _load():
    try:
        return json.load(open(_path()))
    except (OSError, ValueError):
        return {}


def issue(agent, rights):
    """Create (or replace) the token of an agent. Returns the token ONCE. rights: 'full' | 'read'."""
    if rights not in RIGHTS:
        raise ValueError("rights must be 'full' or 'read'")
    if not isinstance(agent, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", agent):
        raise ValueError("an agent name is 1 to 40 letters, digits, dots, dashes or underscores")      # it is shown in the history lines of every clearance it touches
    tok = secrets.token_urlsafe(32)
    t = _load()
    t[agent] = {"sha": hashlib.sha256(tok.encode()).hexdigest(), "rights": rights, "issued": time.strftime("%Y-%m-%dT%H:%M:%S")}
    os.makedirs(os.path.dirname(_path()), exist_ok=True)
    tmp = _path() + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(t, f, indent=1)
    os.rename(tmp, _path())
    audit.log("door_token_issued", agent=agent, rights=rights)
    return tok


def authenticate(headers):
    """-> (agent, rights) or (None, None) for an anonymous caller. A wrong token is an error, not anonymous."""
    auth = headers.get("Authorization") or ""
    agent = (headers.get("X-DIT-Agent") or "").strip()
    if not auth.startswith("Bearer "):
        return None, None
    tok = auth[7:]
    ent = _load().get(agent)
    if not ent or not hmac.compare_digest(ent["sha"], hashlib.sha256(tok.encode()).hexdigest()):
        raise Denied("unknown agent or wrong token", 401)
    return agent, ent["rights"]


def _log(agent, verb, args, outcome, undo=None):
    db.run("INSERT INTO door_log(ts,agent,verb,args,outcome,undo) VALUES(?,?,?,?,?,?)", (db.now(), agent or "anonymous", verb, json.dumps(args, default=str)[:2000], outcome, undo))
    audit.log("door", agent=agent or "anonymous", verb=verb, outcome=outcome)
    if outcome.startswith("done"):
        try:
            notify.alert("door", "%s: %s %s" % (agent, verb, outcome[4:].strip()), level="info", telegram=False)
        except Exception:
            pass


def act(hub, agent, rights, verb, args):
    """Run one write verb. Raises Denied (refused), ValueError/KeyError (bad arguments). Always logged."""
    args = args or {}
    verb = ALIASES.get(verb, verb)
    if verb in NEVER or (verb not in WRITE_VERBS):
        _log(agent, verb, args, "refused: no such action; formatting, erasing, deleting media and starting an offload without a card are never available")
        raise Denied("'%s' is not an action any agent can take" % verb)
    if agent is None:
        _log(agent, verb, args, "refused: no token")
        raise Denied("this action needs an agent token", 401)
    if verb not in RIGHTS.get(rights, set()):
        _log(agent, verb, args, "refused: %s token is read only" % agent)
        raise Denied("the %s token is read only" % agent)
    try:
        res, undo = _do(hub, verb, args, agent)
    except Exception as e:                                   # a refusal of the slate-agent verbs (setting off, claimed ...) is logged too
        if verb.startswith(("slate.", "locate.")):
            _log(agent, verb, args, "refused: %s" % e)
        raise
    _log(agent, verb, args, "done " + str(res.get("summary", "")), undo)
    return {"ok": True, "undo": undo, **{k: v for k, v in res.items() if k != "summary"}}


def _copying(hub):
    """Jobs that really read the card: a job already committed 'done' that is only building thumbnails / metadata / reports does not (the card may go once it is verified)."""
    f = getattr(hub, "copying", None)
    return set(f()) if callable(f) else set(getattr(hub, "running", {}))


def _eject_check(hub, drive_id):
    d = db.one("SELECT * FROM drive WHERE id=?", (int(drive_id),))
    if not d:
        raise KeyError("no such drive")
    v = next((x for x in hub.vols.values() if x.get("drive_id") == d["id"]), None)
    if not v:
        raise ValueError("that drive is not connected")
    reading = _copying(hub)
    for jid in list(getattr(hub, "running", {})):
        if db.one("SELECT 1 FROM job_dest WHERE job_id=? AND drive_id=?", (jid, d["id"])):
            raise Denied("a copy or verify is running on %s: eject refused until it ends" % d["name"], 409)
        j = db.one("SELECT source_path FROM job WHERE id=?", (jid,))
        if jid in reading and j and j.get("source_path") == v["mount"]:
            raise Denied("a copy is reading %s: eject refused until it ends" % d["name"], 409)
    return d, v


def eject_volume(hub, mount):
    """The person's Eject button (review ux-shoot-day-04). Same guard as the door's drive.eject. A camera card is only ejected when its last copy is verified and safe;
    a backup drive only when nothing is copying to it or from it. Never erases: `diskutil eject` only."""
    v = hub.vols.get(mount)
    if not v or v.get("kind") not in ("card", "drive"):
        raise ValueError("that volume is not connected any more")
    reading = _copying(hub)
    for jid in list(getattr(hub, "running", {})):
        j = db.one("SELECT source_path FROM job WHERE id=?", (jid,))
        if jid in reading and j and j.get("source_path") == mount:
            raise Denied("a copy is reading %s: it cannot be ejected until it ends" % v["name"], 409)
        if v.get("drive_id") and db.one("SELECT 1 FROM job_dest WHERE job_id=? AND drive_id=?", (jid, v["drive_id"])):
            raise Denied("a copy is running on %s: it cannot be ejected until it ends" % v["name"], 409)
    if v.get("kind") == "card":
        if hub.card_awaiting(v):
            raise Denied("%s has not been copied yet: it is not safe to eject" % v["name"], 409)
        if v.get("volume_uuid"):
            j = db.one("SELECT state FROM job WHERE source_uuid=? ORDER BY id DESC LIMIT 1", (v["volume_uuid"],))
        else:
            j = db.one("SELECT state FROM job WHERE source_uuid IS NULL AND source_name=? ORDER BY id DESC LIMIT 1", (v["name"],))
        if not j or j["state"] != "done":
            raise Denied("%s is not verified on both drives yet: it is not safe to eject" % v["name"], 409)
    ok, why = volumes.eject(mount)
    audit.log("eject", name=v["name"], mount=mount, ok=ok, note=why)
    if not ok:
        raise ValueError(why)
    return {"ok": True, "ejected": v["name"]}


LOCATE_SET_KEYS = {"project_id", "labels", "groups", "phrases", "every_s", "dedupe", "default"}      # model folder and Python are the owner's own settings: never through the door


def _do_locate(verb, a):
    """The object finder's write verbs (spec 8).  A refusal carries what to do about it."""
    from . import locate_api as L
    try:
        if verb == "locate.set":
            bad = sorted(set(a) - LOCATE_SET_KEYS)
            if bad:
                raise L.ApiError(400, "not settable through the door: %s. Use labels, groups, phrases, every_s, dedupe, project_id, default" % ", ".join(bad))
            if a.get("default"):
                r = L.settings_default(a)
                return {**r, "summary": "project %s uses the Mac default" % a.get("project_id")}, None
            r = L.settings_set(a)
            return {**r, "summary": "settings changed: %s" % ", ".join(r["changed"])}, None
        if verb == "locate.analyze":
            r = L.analyze(a)
            return {**r, "summary": "%d analyze run(s) started" % len(r.get("runs") or [])}, None
        if verb == "locate.run":
            r = L.run(a)
            return {**r, "summary": "run: %s" % ", ".join("%s=%s" % kv for kv in r.items() if kv[0] in ("started", "queued", "confirm_needed"))}, None
        if verb in ("locate.pause", "locate.resume", "locate.stop"):
            r = L.control(verb.split(".", 1)[1])
            return {**r, "summary": verb.split(".", 1)[1]}, None
        if verb == "locate.schedule":
            r = L.schedule_set(a)
            return {**r, "summary": "schedule %s" % r["schedule"]["mode"]}, None
    except L.ApiError as e:
        raise Denied(e.message, e.status)
    raise Denied("unhandled action %s" % verb)


def _do(hub, verb, a, agent=None):
    if verb.startswith("locate."):
        return _do_locate(verb, a)
    if verb.startswith("slate."):
        from . import slateagent
        try:
            if verb == "slate.claim":
                r = slateagent.claim(a["clip_id"], agent)
                return {**r, "summary": "claimed %s" % a["clip_id"]}, None
            if verb == "slate.skip":
                r = slateagent.skip(a["clip_id"], agent, a.get("note", ""))
                return {**r, "summary": "looked at %s and left it" % a["clip_id"]}, None
            if verb == "slate.fill":
                if a.get("agent") and a["agent"] != agent:
                    raise ValueError("agent in the body (%s) is not the agent of the token (%s)" % (a["agent"], agent))
                r = slateagent.fill(a["clip_id"], a.get("fields"), agent, a.get("confidence", "clear"), a.get("note", ""))
                undo = "/api/clip/%s/slate/undo-agent" % a["clip_id"] if r["filled"] else None
                return {**r, "summary": "slate %s %s" % (r["result"], a["clip_id"])}, undo
        except slateagent.Refused as e:
            if e.code == 400:
                raise ValueError(str(e))
            raise Denied(str(e), e.code)
    if verb == "project.create":
        pid = projects.create_project(a["name"], a.get("client", ""), a.get("descr", ""))
        return {"id": pid, "summary": "created project %s" % a["name"]}, None
    if verb == "project.rename":
        pid = int(a["id"])
        if db.one("SELECT 1 FROM job WHERE project_id=?", (pid,)):
            raise projects.Refused("a project that already has offloads keeps its name: its folders are on the drives")
        new = projects.validate_project_name(a.get("name"))
        if db.one("SELECT 1 FROM project WHERE lower(name)=lower(?) AND id!=?", (new, pid)):
            raise projects.Refused("that project already exists")
        db.run("UPDATE project SET name=? WHERE id=?", (new, pid))
        return {"summary": "renamed project %s to %s" % (pid, new)}, None
    if verb == "day.create":
        return {"id": projects.add_day(int(a["project_id"]), a.get("date"), a.get("label", "")), "summary": "created a shooting day"}, None
    if verb == "day.rename":
        db.run("UPDATE shoot_day SET label=? WHERE id=?", (a.get("label", ""), int(a["id"])))
        return {"summary": "relabelled day %s" % a["id"]}, None
    if verb in ("camera.expect", "expect.set"):
        res = expect.set_(a.get("scope", "camera"), int(a["id"]), a.get("settings") or {})
        return {"set_here": res, "summary": "expected settings on %s %s" % (a.get("scope", "camera"), a["id"])}, None
    if verb == "drive.assign":
        projects.assign_drive(int(a["drive_id"]), int(a["project_id"]), a["role"], bool(a.get("force")))
        hub.reconcile_jobs()
        return {"summary": "assigned drive %s as Copy %s" % (a["drive_id"], a["role"])}, None
    if verb == "report.build":
        lvl, jid = a["level"], int(a["id"])
        if lvl == "card": reports.build_job_reports(jid)
        elif lvl == "day": reports.build_day_reports(jid)
        elif lvl == "project": reports.build_project_report(jid)
        elif lvl == "thumbs": reports.issue(reports2.thumb_doc(jid), reports._roots_for_job(jid))
        elif lvl == "clips": reports.issue(reports2.clips_doc(jid, a.get("layout") or "Standard"), reports._roots_for_job(jid))
        elif lvl == "volume": reports.issue(reports2.volume_doc(jid, a["role"]), reports._roots_for_job(jid))
        else: raise ValueError("unknown report level %r" % lvl)
        return {"summary": "built %s report for %s" % (lvl, jid)}, None
    if verb == "job.second_copy":
        hub.retry(int(a["job_id"]))
        return {"summary": "queued the missing copy of job %s" % a["job_id"]}, None
    if verb == "job.reverify":
        return {"result": hub.reverify([int(a["job_id"])], True), "summary": "re-verify of job %s" % a["job_id"]}, None
    if verb == "clip.poster":
        return {**clipmeta.set_poster(int(a["job_id"]), a["rel"], a.get("frame"), a.get("mark_in"), a.get("mark_out")), "summary": "poster of %s" % a["rel"]}, None
    if verb in ("report.delete", "report.restore", "project.delete", "project.restore", "project.purge") and node.slot() < 0:
        raise ValueError("deleting (and restoring) reports and projects needs dual-active mode on this machine; this one is not a node")
    if verb == "report.delete":
        dual.delete_report(int(a["id"]))
        return {"summary": "deleted report %s (kept in _deleted/)" % a["id"]}, "/api/report/%s/restore" % a["id"]
    if verb == "report.restore":
        dual.restore_report(int(a["id"]))
        return {"summary": "restored report %s" % a["id"]}, None
    if verb == "project.delete":
        dual.delete_project(int(a["id"]))
        return {"summary": "deleted project %s" % a["id"]}, "/api/project/%s/restore" % a["id"]
    if verb == "project.purge":
        # PERMANENT, this Mac only (run it on each Mac): the projects, with everything tied to them, are removed and the sync is told never to bring them back (dit/purge.py). Nothing on any drive is
        # touched. The projects must be soft-deleted (Setup > Deleted) unless include_live is true. A DB restore point and a JSON of every removed row are written first.
        from . import purge
        ids = [int(x) for x in (a.get("ids") or [])]
        if not ids:
            raise ValueError("ids: the project ids to purge")
        r = purge.purge({i: None for i in ids}, hub=hub, include_live=bool(a.get("include_live")), alerts_all=bool(a.get("old_alerts")), drives=bool(a.get("stale_drives")))
        if r.get("skipped"):
            raise ValueError(r["skipped"])
        return {"removed": r["removed"], "projects": r["projects"], "media_folders": r["media_folders"], "restore_file": r.get("restore_file"), "live_skipped": r.get("live_skipped"),
                "summary": "purged %d project(s)" % len(r["projects"])}, None
    if verb == "project.restore":
        dual.restore_project(int(a["id"]))
        return {"summary": "restored project %s" % a["id"]}, None
    if verb == "setting.set":
        key, val = a.get("key"), a.get("value")
        if key not in SETTING_SET or val not in SETTING_SET[key]:
            raise ValueError("setting.set takes key %s with a value from its list: %s" % ("/".join(SETTING_SET), "; ".join("%s: %s" % (k, "/".join(v)) for k, v in SETTING_SET.items())))
        old = db.get_setting(key, "ask")
        db.set_setting(key, val)
        audit.log("setting_set_by_agent", key=key, old=old, new=val, agent=agent)
        return {"summary": "%s %s -> %s" % (key, old, val), "key": key, "old": old, "new": val}, None
    if verb == "drive.eject":
        d, v = _eject_check(hub, a["drive_id"])
        ok, why = volumes.eject(v["mount"])
        if not ok:
            raise ValueError(why)
        return {"summary": "ejected %s" % d["name"]}, None
    if verb == "card.clearance":
        raise Denied("A person signs a card off in the 2T5 DIT+ window; read the warnings with the clearance read verb and ask them to sign there.", 409)
    if verb == "clearance.withdraw":
        from . import clearance
        try:
            r = clearance.withdraw(hub, {"job_id": a["job_id"], "clearance_ids": a.get("clearance_ids"), "who": a.get("who"), "reason": a.get("reason")}, via="door:" + (agent or "agent"))
        except clearance.Conflict as e:
            raise Denied(str(e), 409)
        return {"summary": "clearance withdrawn for job %s (entered by the %s agent)" % (a["job_id"], agent), **r}, None
    if verb in ("gap.explain", "gap.reopen"):
        from . import gaps
        via = "door:" + (agent or "agent")
        from . import clearance
        try:
            if verb == "gap.explain":
                r = gaps.explain(int(a["project_id"]), a.get("camera_label", ""), a.get("scope", "clip"), a.get("keys"), a.get("title"), a.get("who"), a.get("note"), via=via)
            else:
                r = gaps.reopen(int(a["id"]), a.get("who"), a.get("note"), via=via)
        except clearance.Conflict as e:
            raise Denied(str(e), 409)
        return {"summary": "%s (entered by the %s agent)" % (verb, agent), **r}, None
    if verb == "names.set":
        from . import names
        try:
            r = names.set_name(a["project_id"], a["scope"], a["ref"], a.get("ch", 0), a.get("name", ""), a.get("from_name"), a.get("swap_with"), a.get("on"), who=agent or "agent", via="door:%s" % agent)
        except names.NameError_ as e:
            raise ValueError(str(e))
        return {**r, "summary": "name set (%s %s)" % (a["scope"], a.get("ch", 0))}, None
    if verb in ("mc.regroup", "mc.release"):
        from . import multicam
        via = "door:%s" % agent
        if verb == "mc.regroup":
            r = multicam.regroup(a.get("members"), a.get("anchor"), a.get("name"), agent or "agent", via)
            return {**r, "summary": "group %s made" % (r["group"] or {}).get("gid")}, None
        r = multicam.release(a["gid"], agent or "agent", via)
        return {**r, "summary": "group %s given back to the automatic grouping" % a["gid"]}, None
    if verb in ("drive_copy.unlock", "drive_copy.lock"):
        db.set_setting("drive_copy_enabled", verb.endswith(".unlock"))
        hub.reattach_drive_copy(verb.endswith(".unlock"))                 # an already plugged the Drive-copy volume follows the switch at once, in both directions
        return {"summary": "Drive copy %s" % ("unlocked" if verb.endswith(".unlock") else "locked")}, ("/api/settings" if verb.endswith(".unlock") else None)
    if verb.startswith("group."):
        from . import group
        return group.door_action(verb, a)
    raise Denied("unhandled action %s" % verb)


def read(hub, what, q):
    """Read verbs: thin, JSON, no side effects."""
    from . import api
    if what == "projects":
        hide = " WHERE %s AND id NOT IN (SELECT alias_id FROM alias WHERE tbl='project')" % dual.LIVE if node.configured() else ""      # soft-deleted projects are hidden, as on the page
        return {"projects": db.q("SELECT id,name,client,status FROM project%s ORDER BY id" % hide)}
    if what == "project": return api.project_detail(int(q["id"]))
    if what == "days": return {"days": db.q("SELECT * FROM shoot_day WHERE project_id=? ORDER BY n", (int(q["project"]),))}
    if what == "cameras": return {"cameras": db.q("SELECT id,label,brand,model,operator,expected_json FROM camera WHERE project_id=?", (int(q["project"]),))}
    if what == "drives_pending": return {"pending": hub.pending_drives()}      # read only: an agent cannot answer (no write verb exists)
    if what == "drives": return {"cards": [c for c in api.state(hub)["cards"] if c["type"] == "drive"]}
    if what == "jobs": return {"jobs": visible.tag_jobs([api.job_card(hub, j) for j in db.q("SELECT * FROM job ORDER BY id DESC LIMIT %d" % min(int(q.get("n", 30)), 200))])}      # unfiltered, tagged project_deleted
    if what == "job": return visible.tag_jobs([api.job_card(hub, db.one("SELECT * FROM job WHERE id=?", (int(q["id"]),)))])[0]
    if what == "live": return live.snapshot(hub)
    if what == "verify": return {"files": db.q("SELECT rel,role,state,error FROM job_file_dest WHERE job_id=? AND state!='verified' LIMIT 500", (int(q["job"]),))}
    if what == "reports": return {"reports": db.q("SELECT id,level,ref,rev,fmt,path,created FROM report ORDER BY id DESC LIMIT 200")}
    if what == "checks": return {"checks": [{"rel": c["rel"], **((json.loads(c["meta_json"] or "{}")).get("checks") or {})} for c in db.q("SELECT rel, meta_json FROM clip WHERE job_id=?", (int(q["job"]),))]}
    if what == "running": return expect.running(int(q["project"]))
    if what == "alerts": return {"alerts": api.hide_silent_new_drive(db.q("SELECT * FROM alert WHERE active=1 ORDER BY id DESC LIMIT 100"))}      # every active alert, deleted project or not; only new_drive rows of a silent system volume are dropped
    if what == "audit": return {"chain": audit.verify_chain(), "tail": audit.tail(int(q.get("n", 50)))}
    if what == "group":
        try:
            from . import group
            return group.state()
        except ImportError:
            return {"mode": "single", "members": []}
    if what == "door_log": return {"log": db.q("SELECT * FROM door_log ORDER BY id DESC LIMIT %d" % min(int(q.get("n", 50)), 500))}
    if what == "clearance":
        from . import clearance
        return clearance.panel(hub, int(q["job"]))
    if what == "clearances":
        from . import clearance
        return {"clearances": clearance.list_(q.get("project"), q.get("day"), q.get("job"), q.get("state"))}
    if what == "decode":
        from . import clipmeta
        return clipmeta.decode_summary(int(q["job"]), q.get("state"), int(q.get("limit", 200)), int(q.get("offset", 0)))
    if what == "gaps":
        from . import gaps
        return gaps.compute(int(q["project"]), q.get("camera"), q.get("day"))
    if what == "sync.card":
        from . import syncstatus
        return syncstatus.card(int(q["job_id"]))
    if what == "mc.groups":
        from . import multicam
        return multicam.groups_payload(int(q["project_id"]), int(q["day_id"]) if q.get("day_id") else None)
    if what == "names.list":
        from . import names
        return names.listing(int(q["project_id"]), q.get("recorder"), int(q["job_id"]) if q.get("job_id") else None)
    if what.startswith("locate"):
        from . import locate_api as L
        try:
            if what == "locate":
                return L.state()
            if what == "locate.search":
                return L.search(q.get("q"), int(q["project"]) if q.get("project") else None)
            if what == "locate.settings":
                return L.settings_get(int(q["project"]) if q.get("project") else None)
            if what == "locate.estimate":
                return L.estimate(q)
            if what == "locate.index":
                return L.index(int(q["project"]) if q.get("project") not in (None, "") else None)
        except L.ApiError as e:
            raise KeyError(e.message)                          # the route answers it as {"error": ...} with the fix in the text
    raise KeyError("no such read: %s" % what)
