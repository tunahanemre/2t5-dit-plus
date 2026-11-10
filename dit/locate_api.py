"""Handlers behind the object finder's routes, door verbs and CLI (spec 8): state, settings (Mac default / project override), the live estimate, analyze / run, schedule, search, doctor.
The server only wires these to URLs; everything here returns plain dicts and raises ApiError(status, message) with the fix in the message (every refusal says what to do)."""
from __future__ import annotations
import json
import os
import re
import threading
import time

from . import db, locate, locate_store as S, locate_vocab as V, locate_frames as F

DEFAULT_S = 4.5               # seconds per prompt: the quiet-Mac measurement (wave 0); replaced by this Mac's own median as soon as it has units
DEFAULT_S_LABEL = "default (wave-0 measurement on a quiet Mac)"
DEFAULT_SKIP = 0.40           # the skip share of an unknown mix of footage at the default threshold; replaced by this Mac's measured share
AVG_CLIP_S = 40.0
HEAD = 3


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def _opts(body, base=None):
    try:
        return V.normalize({k: body[k] for k in ("labels", "groups", "phrases", "every_s", "dedupe") if k in body}, base=base)
    except V.OptsError as e:
        raise ApiError(400, str(e))


def engine():
    return locate.ENGINE


# ------------------------------------------------------------------------------------------------ the estimate (ONE formula, spec 4.7)
def work_seconds(clip_s, opts, s, skip):
    """work(clip) = s x [ H x h + max(N - H, 0) x (1 - skip_eff) x g ] seconds."""
    o = V.normalize(opts)
    cap = int(locate.fnum("locate_max_frames_clip", 900))
    n = min(max(1, int(round(clip_s / o["every_s"]))), cap)
    h_ = min(HEAD, n)
    g = len(V.group_ids(o))
    h = len(V.head_groups(o))
    gap = locate.fnum("locate_max_gap_s", 10)
    skip_eff = min(skip if o["dedupe"] else 0.0, 1 - o["every_s"] / gap) if o["every_s"] < gap and o["dedupe"] else 0.0
    skip_eff = max(skip_eff, 0.0)
    return s * (h_ * h + max(n - h_, 0) * (1 - skip_eff) * g)


def measured():
    """(s, s_label, skip, skip_label): this Mac's median seconds on its last 500 units and its measured skip share, else the defaults (labelled)."""
    mine = S.my_slot()
    rows = db.q("SELECT seconds FROM locate_frame WHERE slot=? AND kind='analyzed' AND seconds IS NOT NULL AND seconds>0 ORDER BY seq DESC LIMIT 500", (mine,))
    if rows:
        v = sorted(r["seconds"] for r in rows)
        s, sl = v[len(v) // 2], "%.1f s per prompt, %d measured" % (v[len(v) // 2], len(v))
    else:
        s, sl = DEFAULT_S, "%.1f s per prompt, %s" % (DEFAULT_S, DEFAULT_S_LABEL)
    c = db.one("SELECT SUM(CASE WHEN kind='same' THEN 1 ELSE 0 END) a, COUNT(DISTINCT run_id||'|'||t_ms) b FROM locate_frame WHERE slot=? AND kind IN ('same','analyzed')", (mine,))
    if c and c["b"] and c["b"] >= 200:
        skip, kl = (c["a"] or 0) / c["b"], "%d%% skipped, measured" % round(100 * (c["a"] or 0) / c["b"])
    else:
        skip, kl = DEFAULT_SKIP, "%d%% skipped, assumed until a run has measured it" % round(DEFAULT_SKIP * 100)
    return s, sl, skip, kl


def clip_seconds(job_id, rel):
    return F.duration_of(job_id, rel) or AVG_CLIP_S


def backlog_seconds(s, skip):
    """Remaining work of every queued clip at each project's effective settings (an open run: its pending units; a clip with no run yet: the whole formula)."""
    tot, clips, seen = 0.0, 0, set()
    for e in db.q("SELECT job_id, rel, run_id, MIN(prio) prio FROM locate_queue WHERE state IN ('queued','running') GROUP BY job_id, rel, run_id"):
        key = (e["job_id"], e["rel"])
        if key in seen:
            continue
        seen.add(key)
        clips += 1
        run = S.get_run(e["run_id"]) if e["run_id"] else None
        if run:
            o = json.loads(run["opts"] or "{}")
            units = sum(len(S.pending_units(run, st)) for st in S.STAGES)
            done_s3 = db.one("SELECT 1 FROM locate_queue WHERE run_id=? AND stage='S3' AND state IN ('running','done')", (run["run_id"],))
            if not done_s3 and not run["quick"]:                              # S3 not planned yet: the grid minus what S0 will skip
                ts, head = S.times_of(run)
                g = len(V.group_ids(o))
                hs = set(head)
                gap = locate.fnum("locate_max_gap_s", 10)
                se = max(min(skip if o.get("dedupe") else 0.0, 1 - o["every_s"] / gap), 0.0) if o["every_s"] < gap and o.get("dedupe") else 0.0
                units = sum(len(S.pending_units(run, st)) for st in ("S1", "S2")) + (len([t for t in ts if t not in hs]) * g * (1 - se))
            tot += units * s
        else:
            o = locate.effective_opts(locate.project_of(e["job_id"]))
            tot += work_seconds(clip_seconds(*key), o, s, skip)
    return tot, clips


def _check_project_live(pid):
    if pid is None:
        return
    from . import visible
    if pid in visible.deleted_project_ids() or db.one("SELECT 1 FROM project WHERE id=? AND status='deleted'", (pid,)):
        raise ApiError(404, "no such project: %s. Pick an active project" % pid)
    if db.one("SELECT 1 FROM project LIMIT 1") and not db.one("SELECT 1 FROM project WHERE id=?", (pid,)) and not db.one("SELECT 1 FROM job WHERE project_id=? LIMIT 1", (pid,)):
        raise ApiError(404, "no such project: %s. Pick an active project" % pid)


def estimate(params):
    """GET /api/locate/estimate: the work per hour of footage at the given settings on THIS Mac, and the backlog.  Answered from the formula; no model call."""
    pid = params.get("project")
    try:
        pid = int(pid) if pid not in (None, "", "None") else None
    except (TypeError, ValueError):
        raise ApiError(400, "project: a project number")
    _check_project_live(pid)
    base = locate.effective_opts(pid)
    body = {}
    for k, pk in (("labels", "labels"), ("groups", "groups"), ("phrases", "phrases"), ("every_s", "every"), ("dedupe", "dedupe")):
        if params.get(pk) not in (None, ""):
            body[k] = params[pk]
    if isinstance(body.get("phrases"), str):
        body["phrases"] = [p for p in re.split(r"\s*[|\n]\s*", body["phrases"]) if p.strip()]
    o = _opts(body, base=base)
    s, sl, skip, kl = measured()
    avg = AVG_CLIP_S
    if pid is not None:
        d = db.one("SELECT AVG(CAST(json_extract(c.meta_json,'$.technical.duration') AS REAL)) a FROM clip c JOIN job j ON j.id=c.job_id WHERE j.project_id=? AND json_extract(c.meta_json,'$.technical.duration') IS NOT NULL", (pid,))
        avg = (d or {}).get("a") or AVG_CLIP_S
    per_clip = work_seconds(avg, o, s, skip)
    per_hour_h = per_clip * (3600.0 / avg) / 3600.0
    back_s, back_clips = backlog_seconds(s, skip)
    return {"opts": o, "prompts_per_frame": len(V.group_ids(o)), "head_prompts": len(V.head_groups(o)), "work_per_hour_of_footage_h": round(per_hour_h, 2), "per_clip_s": round(per_clip, 1),
            "avg_clip_s": round(avg, 1), "s_per_prompt": round(s, 2), "s_label": sl, "skip": round(skip, 3), "skip_label": kl, "backlog_clips": back_clips, "backlog_h": round(back_s / 3600.0, 1),
            "line": "≈ %.1f h of work per hour of footage on this Mac · current backlog ≈ %.0f h (%s; %s)" % (per_hour_h, back_s / 3600.0, sl, kl)}


# ------------------------------------------------------------------------------------------------ settings
PIN = {"state": "idle", "note": None}


def _pin_in_background(d):
    def go():
        PIN.update(state="checking", note="Checking the model files (one time, about a minute)")
        try:
            locate.pin_model(d)
            PIN.update(state="done", note=None)
        except Exception as e:                                              # noqa: BLE001
            PIN.update(state="failed", note="Could not read the model folder: %s. Choose it again" % str(e)[:120])
        if engine():
            engine()._model = (0.0, None)
            engine().wake.set()
    threading.Thread(target=go, daemon=True, name="locate-pin").start()


def settings_get(project_id=None):
    mac = locate.mac_opts()
    po = locate.project_override(project_id) if project_id is not None else None
    ok, note, _i = locate.model_status()
    return {"on": bool(db.get_setting("locate_on", False)), "mac": mac, "project": po, "effective": locate.effective_opts(project_id),
            "groups": {g: {"labels": l, "name": V.GROUP_NAMES.get(g, g)} for g, l in V.GROUPS.items() if g != "H"}, "presets": V.PRESETS,
            "schedule": {"mode": db.get_setting("locate_schedule", "any"), "hours": db.get_setting("locate_hours", [])},
            "model": {"ok": ok, "note": PIN["note"] or note, "dir": db.get_setting("locate_model_dir", ""), "python": db.get_setting("locate_worker_python", ""), "pin": PIN["state"]},
            "memory": {"min_avail_gb": db.get_setting("locate_min_avail_gb"), "keep_avail_gb": db.get_setting("locate_keep_avail_gb"), "idle_unload_min": db.get_setting("locate_idle_unload_min")},
            "summary": bool(db.get_setting("locate_summary", True)), "report_refresh": bool(db.get_setting("locate_report_refresh", True))}


NUM_KEYS = {"min_avail_gb": ("locate_min_avail_gb", 1, 128), "keep_avail_gb": ("locate_keep_avail_gb", 0.5, 64), "idle_unload_min": ("locate_idle_unload_min", 0, 240)}


_DOC_CACHE = {"ts": 0.0, "val": None}


def _invalidate_doc_cache():
    _DOC_CACHE["ts"] = 0.0
    _DOC_CACHE["val"] = None


def settings_set(body):
    """POST /api/locate/settings.  With `project_id`: that project's override (the three values).  Without: this Mac's defaults.  A change applies to clips not yet started."""
    changed = []
    keys = {"labels", "groups", "phrases", "every_s", "dedupe"} & set(body)
    if keys:
        if body.get("project_id") not in (None, ""):
            pid = int(body["project_id"])
            _check_project_live(pid)
            o = _opts(body, base=locate.effective_opts(pid))
            db.run("INSERT INTO locate_project_opt(project_id,opts,ts) VALUES(?,?,?) ON CONFLICT(project_id) DO UPDATE SET opts=excluded.opts, ts=excluded.ts", (pid, json.dumps(o, sort_keys=True), db.now()))
            changed.append("project %d override" % pid)
        else:
            o = _opts(body, base=locate.mac_opts())
            for k, sk in (("labels", "locate_labels"), ("groups", "locate_groups"), ("phrases", "locate_phrases"), ("every_s", "locate_every_s"), ("dedupe", "locate_dedupe")):
                db.set_setting(sk, o[k])
            changed.append("Mac default")
    for k, (sk, lo, hi) in NUM_KEYS.items():
        if k in body:
            try:
                v = float(body[k])
            except (TypeError, ValueError):
                raise ApiError(400, "%s: a number between %g and %g" % (k, lo, hi))
            if not lo <= v <= hi:
                raise ApiError(400, "%s: between %g and %g" % (k, lo, hi))
            db.set_setting(sk, v)
            changed.append(k)
    for k, sk in (("on", "locate_on"), ("summary", "locate_summary"), ("report_refresh", "locate_report_refresh")):
        if k in body:
            db.set_setting(sk, bool(body[k]))
            changed.append(k)
    if "model_dir" in body:
        d = str(body["model_dir"] or "")
        if d and (not os.path.isdir(d) or F.path_disallowed(d)):
            raise ApiError(400, "model_dir: that folder is not usable here. Pick the folder on this Mac or a normal drive that holds the model files")
        db.set_setting("locate_model_dir", d)
        if d:
            _pin_in_background(d)
        changed.append("model_dir")
    if "worker_python" in body:
        p = str(body["worker_python"] or "")
        if p and (not os.path.isfile(p) or not os.access(p, os.X_OK) or F.path_disallowed(p)):
            raise ApiError(400, "worker_python: that file is not a program you can run. Pick the python of the environment that has torch, transformers and Pillow")
        db.set_setting("locate_worker_python", p)
        changed.append("worker_python")
    if not changed:
        raise ApiError(400, "nothing to change: give labels, groups, phrases, every_s, dedupe, on, model_dir, worker_python, summary ...")
    _invalidate_doc_cache()
    e = engine()
    if e is not None:
        e._model = (0.0, None)
        e.queue_scan()
        e.wake.set()
    return {"ok": True, "changed": changed, "settings": settings_get(int(body["project_id"]) if body.get("project_id") not in (None, "") else None)}


def settings_default(body):
    """POST /api/locate/settings/default: this project goes back to the Mac default (the override is dropped)."""
    if body.get("project_id") in (None, ""):
        raise ApiError(400, "project_id is needed: say which project should use the Mac default")
    pid = int(body["project_id"])
    db.run("DELETE FROM locate_project_opt WHERE project_id=?", (pid,))
    return {"ok": True, "settings": settings_get(pid)}


def schedule_set(body):
    mode = str(body.get("mode") or "").lower()
    if mode not in ("any", "hours", "manual"):
        raise ApiError(400, "mode: any (any time), hours (only in these hours) or manual (only when I start it)")
    if mode == "hours":
        try:
            hrs = locate.validate_hours(body.get("hours") if body.get("hours") is not None else db.get_setting("locate_hours", []))
        except V.OptsError as e:
            raise ApiError(400, str(e))
        db.set_setting("locate_hours", hrs)
    db.set_setting("locate_schedule", mode)
    e = engine()
    if e is not None:
        e.wake.set()                       # applies at once: a pass outside the new hours pauses at the next unit boundary, a waiting pass that is now allowed starts
        e.queue_scan()
    return {"ok": True, "schedule": {"mode": mode, "hours": db.get_setting("locate_hours", [])}}


# ------------------------------------------------------------------------------------------------ analyze and run
def _clip_ref(c):
    if isinstance(c, str):
        from . import proxy
        try:
            jid, rel = proxy.parse_id(c)
        except ValueError as e:
            raise ApiError(400, str(e))
        return jid, rel
    if isinstance(c, dict) and "job_id" in c and "rel" in c:
        return int(c["job_id"]), c["rel"]
    raise ApiError(400, "a clip is its clip id (<job>~<name>) or {job_id, rel}")


def analyze(body):
    """POST /api/locate/analyze: the user's Analyze / Re-analyze of one or more clips, now, with optional settings for that run only."""
    e = engine()
    if e is None:
        raise ApiError(503, "the object finder is not running on this Mac yet: try again in a moment")
    refs = [_clip_ref(c) for c in (body.get("clips") if body.get("clips") is not None else [body.get("clip")] if body.get("clip") else [])]
    if not refs:
        raise ApiError(400, "give clip (one clip id) or clips (a list)")
    ok, note, _i = locate.model_status()
    if not ok:
        raise ApiError(409, "%s" % note)
    run_opts = None
    if any(k in body for k in ("labels", "groups", "phrases", "every_s", "dedupe")):
        run_opts = _opts(body, base=locate.effective_opts(locate.project_of(refs[0][0])))
    quick = bool(body.get("quick"))
    for jid, rel in refs:
        if not F.source_for(jid, rel).ok:
            raise ApiError(409, "%s has no verified copy on a drive connected to this Mac. Connect the drive that holds the copy, then try again" % rel)
    if body.get("dry_run"):
        s, _sl, skip, _kl = measured()
        o = locate.effective_opts(locate.project_of(refs[0][0]), run_opts)
        if quick:
            o = dict(o)
        return {"dry_run": True, "clips": len(refs), "seconds": round(sum(work_seconds(clip_seconds(j, r), o, s, skip) for j, r in refs)), "opts": o, "quick": quick}
    had = [S.shown_run(j, r) is not None for j, r in refs]
    rids = e.analyze(refs, opts=run_opts, quick=quick, reanalyze=bool(body.get("reanalyze")))
    return {"ok": True, "runs": rids, "replaces_current": quick and any(had), "note": "this replaces the current result; the earlier one stays in history" if quick and any(had) else None}


def _live_job_ids(rows):
    from . import visible
    dead = visible.deleted_project_ids()
    out = []
    for r in rows:
        if r.get("project_id") in dead or r.get("pstatus") == "deleted":
            continue
        out.append(r["id"])
    return out


def _scope_clips(body):
    jobs = []
    if body.get("job_id") not in (None, ""):
        jobs = _live_job_ids(db.q("SELECT j.id, j.project_id, p.status pstatus FROM job j LEFT JOIN project p ON p.id=j.project_id WHERE j.id=?", (int(body["job_id"]),)))
    elif body.get("day_id") not in (None, ""):
        jobs = _live_job_ids(db.q("SELECT j.id, j.project_id, p.status pstatus FROM job j LEFT JOIN project p ON p.id=j.project_id WHERE j.day_id=? ORDER BY j.id DESC", (int(body["day_id"]),)))
    elif body.get("project_id") not in (None, ""):
        _check_project_live(int(body["project_id"]))
        jobs = _live_job_ids(db.q("SELECT j.id, j.project_id, p.status pstatus FROM job j LEFT JOIN project p ON p.id=j.project_id WHERE j.project_id=? ORDER BY j.id DESC", (int(body["project_id"]),)))
    out = []
    for j in jobs:
        for rel in locate.clip_identities(j):
            out.append((j, rel))
    return jobs, out


def run(body):
    """POST /api/locate/run: Start (no scope: manual mode starts working), or analyze a project / day / job.  `reanalyze` re-runs with the current settings: it counts first and asks for confirm."""
    e = engine()
    if e is None:
        raise ApiError(503, "the object finder is not running on this Mac yet: try again in a moment")
    jobs, clips = _scope_clips(body)
    scoped = any(body.get(k) not in (None, "") for k in ("project_id", "day_id", "job_id"))
    if scoped and not jobs:
        raise ApiError(404, "no job found for that project, day or job number. Check the number (the project page lists its days and cards)")
    if not scoped:
        e.start()
        return {"ok": True, "started": True}
    if not body.get("reanalyze"):
        n = 0
        queued = S.queued_clip_keys()
        for j, rel in clips:
            if (j, rel) not in queued and not S.has_usable_run(j, rel) and F.source_for(j, rel).ok:
                S.enqueue(j, rel)
                n += 1
        e.start()
        return {"ok": True, "queued": n}
    # Re-analyze with the current settings: only clips whose shown run used other options
    changed = []
    for j, rel in clips:
        sh = S.shown_run(j, rel)
        if sh is None:
            continue
        eff = locate.effective_opts(locate.project_of(j))
        if json.loads(sh[0]["opts"] or "{}") != eff or sh[0]["quick"]:
            if F.source_for(j, rel).ok:
                changed.append((j, rel))
    s, _sl, skip, _kl = measured()
    secs = sum(work_seconds(clip_seconds(j, r), locate.effective_opts(locate.project_of(j)), s, skip) for j, r in changed)
    info = {"clips": len(clips), "other_settings": len(changed), "seconds": round(secs), "hours": round(secs / 3600.0, 1)}
    if not body.get("confirm"):
        return {"ok": True, "confirm_needed": True, **info, "message": "%d of %d clips were analyzed with other settings. Re-analyzing them takes about %.1f h of work. Send confirm=true to start" % (len(changed), len(clips), secs / 3600.0)}
    rids = e.analyze(changed, project_wide=True)
    e.start()
    return {"ok": True, "started": len(rids), **info}


SESSION = {"back0": None}


def _scope_keys(body):
    jobs, clips = _scope_clips(body)
    if body.get("clips") is not None or body.get("clip"):
        refs = [_clip_ref(c) for c in (body.get("clips") if body.get("clips") is not None else [body["clip"]])]
        return refs
    if any(body.get(k) not in (None, "") for k in ("project_id", "day_id", "job_id")):
        if not jobs:
            raise ApiError(404, "no job found for that project, day or job number. Check the number")
        return clips
    allj = _live_job_ids(db.q("SELECT DISTINCT j.id, j.project_id, p.status pstatus FROM job_dest d JOIN job j ON j.id=d.job_id LEFT JOIN project p ON p.id=j.project_id WHERE d.state='complete' AND d.root IS NOT NULL AND d.role!='D' ORDER BY j.id DESC"))
    return [(j, rel) for j in allj for rel in locate.clip_identities(j)]


def _queue_now(body, counts=None):
    """The one click: every clip of the scope that has no result yet goes to the head of the queue and runs NOW with the current settings (no menu, no schedule wait).
    `counts` (a dict) gets why clips were left out: done (it has a result already) and no_copy (no verified copy on a drive connected to this Mac)."""
    e = engine()
    n = 0
    c = counts if counts is not None else {}
    c.setdefault("done", 0)
    c.setdefault("no_copy", 0)
    queued = S.queued_clip_keys()
    for j, rel in _scope_keys(body):
        own = S.resumable_partial(j, rel)
        if S.has_usable_run(j, rel) and own is None and (j, rel) not in queued:
            c["done"] += 1
            continue
        if not F.source_for(j, rel).ok:
            c["no_copy"] += 1
            continue
        if (j, rel) in queued:
            db.run("UPDATE locate_queue SET prio=0, ord=? WHERE job_id=? AND rel=? AND state IN ('queued','running','stopped')", (-int(j), j, rel))
            db.run("UPDATE locate_queue SET state='queued' WHERE job_id=? AND rel=? AND state='stopped'", (j, rel))
        else:
            rid = own["run_id"] if (own is not None and own["engine"] == (e._engine_id() or "")) else ""
            S.enqueue(j, rel, run_id=rid, prio=0, ord_=-int(j))
        n += 1
    s, _sl, skip, _kl = measured()
    back_s, _c = backlog_seconds(s, skip)
    if SESSION["back0"] is None or back_s > SESSION["back0"]:
        SESSION["back0"] = back_s
    e.start()
    return n


def start(body):
    """POST /api/locate/start: Find objects, in one click.  Switches the feature on, finds the model and its Python by itself, sets up what is missing from the app's own window (progress in
    `setup`, a plain line and a button in `setup.need` when the person must decide), and starts on the scope (a clip, a project, a day, a job, or everything without a result)."""
    from . import locate_setup
    e = engine()
    if e is None:
        raise ApiError(503, "the object finder is not starting yet: give it a moment and press the button again")
    db.set_setting("locate_on", True)
    locate.auto_setup()
    ok, note, _i = locate.model_status()
    py_ok = bool(db.get_setting("locate_worker_cmd", [])) or locate_setup.python_ready(db.get_setting("locate_worker_python", ""))
    _invalidate_doc_cache()
    if ok and py_ok and not body.get("consent_check"):
        locate_setup.reset()
        counts = {}
        n = _queue_now(body, counts)
        return {"ok": True, "queued": n, "skipped": counts, "setup": None, "state": state()}
    st = locate_setup.start(consent=bool(body.get("consent")), then=lambda: _queue_now(body))
    return {"ok": True, "queued": 0, "setup": st, "state": state()}


def fix():
    """The "Fix it" button for a stuck or failing run: the model worker leaves memory and starts fresh, the failure pause and every wait are cleared, and the queue goes on."""
    e = engine()
    if e is None:
        raise ApiError(503, "the object finder is not starting yet: give it a moment and press Fix it again")
    _invalidate_doc_cache()
    e._unload("fix")
    e.breaker.update(n=0, strikes=0, until=0.0)
    e.mem.reset()
    e._skip.clear()
    e._unit_wait.clear()
    e._retry_lock_at = 0.0
    e._model = (0.0, None)
    e.paused = False
    S.resume_entries()
    e.wake.set()
    return {"ok": True, "state": state()}


def log_tail(n=60):
    e = engine()
    return {"events": list(e.events)[-int(n):] if e is not None else [], "stats": dict(e.stats) if e is not None else {}}


def control(what, body=None):
    """Pause / Resume / Stop of the whole pass, or Stop of some clips only (`clips` / `clip`: the card's Stop; the units done are kept and the clip can be resumed)."""
    e = engine()
    if e is None:
        raise ApiError(503, "the object finder is not running on this Mac yet: try again in a moment")
    body = body or {}
    if what == "stop" and (body.get("clips") is not None or body.get("clip")):
        refs = [_clip_ref(c) for c in (body.get("clips") if body.get("clips") is not None else [body["clip"]])]
        for j, rel in refs:
            S.stop_entries(j, rel)
        e.wake.set()
        return {"ok": True, "stopped": len(refs), "state": e.state()}
    {"pause": e.pause, "resume": e.resume, "stop": e.stop}[what]()
    return {"ok": True, "state": e.state()}


# ------------------------------------------------------------------------------------------------ state, search, doctor
def _left(sec):
    return "%d min" % max(1, round(sec / 60)) if sec < 5400 else "%.1f h" % (sec / 3600.0) if sec < 36 * 3600 else "%.1f days" % (sec / 86400.0)


def state():
    e = engine()
    st = e.state() if e is not None else {"state": "off", "text": "Object finder is not running"}
    s, sl, skip, kl = measured()
    back_s, back_clips = backlog_seconds(s, skip)
    from . import locate_setup
    pct = None
    if back_clips > 0 and (SESSION["back0"] is None or back_s > SESSION["back0"]):
        SESSION["back0"] = back_s
    if SESSION["back0"]:
        pct = max(0.0, min(100.0, 100.0 * (1 - back_s / SESSION["back0"])))
        if back_clips == 0:
            SESSION["back0"], pct = None, 100.0
    label = None
    if st.get("state") not in ("off", "idle") or back_clips:
        label = "%s · %s%s" % ("Paused" if st.get("paused") else "Analyzing", ("%d%%" % round(pct)) if pct is not None else "starting", (" · ~%s left" % _left(back_s)) if back_clips else "")
    return {**st, "setup": locate_setup.status(), "progress": {"pct": None if pct is None else round(pct, 1), "eta_s": round(back_s), "label": label},
            "on": bool(db.get_setting("locate_on", False)), "backlog_clips": back_clips, "backlog_h": round(back_s / 3600.0, 1), "s_per_prompt": round(s, 2), "s_label": sl,
            "schedule": db.get_setting("locate_schedule", "any"), "schedule_hours": db.get_setting("locate_hours", [])}


def search(q, project_id=None, limit=100):
    """The instant find: the text is matched against the indexed labels (aliases and plurals: "red car" finds `car`; colors are not indexed), answered from locate_tag."""
    text = re.sub(r"\s+", " ", (q or "").strip().lower())
    if not text:
        raise ApiError(400, "q: type what to find, for example: car, steering wheel")
    labels, used = [], set()
    cands = sorted((set(V.ALL_LABELS) | set(V.ALIAS)) - set(V.OFF_LABELS), key=lambda x: -len(x))
    for c in cands:
        m = re.search(r"(?<![a-z])%s(?:s|es)?(?![a-z])" % re.escape(c), text)
        if m and not any(m.start() >= a and m.end() <= b for a, b in used):
            used.add((m.start(), m.end()))
            lab = V.norm_label(c)
            if lab and lab not in V.OFF_LABELS and lab not in labels:
                labels.append(lab)
    if not labels:
        raise ApiError(404, "nothing in the index is called \"%s\". The finder knows labels like car, person, door, tree. Try one of those, or add it as an own phrase in Settings" % text)
    left = [w for w in re.findall(r"[a-z]+", text) if not any(w in c for c in labels) and w not in ("a", "the", "of", "with", "and")]
    where = "WHERE label IN (%s)" % ",".join("?" * len(labels))
    args = list(labels)
    rows = db.q("SELECT t.job_id, t.rel, t.label, t.frames, t.of_frames FROM locate_tag t %s ORDER BY t.frames*1.0/t.of_frames DESC, t.of_frames DESC LIMIT ?" % where, args + [int(limit) * 5])
    from . import visible
    dead = visible.deleted_project_ids()
    if project_id is not None:
        _check_project_live(int(project_id))
        ok = {r["id"] for r in db.q("SELECT j.id, j.project_id, p.status pstatus FROM job j LEFT JOIN project p ON p.id=j.project_id WHERE j.project_id=?", (int(project_id),))
              if r["project_id"] not in dead and r["pstatus"] != "deleted"}
        rows = [r for r in rows if r["job_id"] in ok]
    elif dead or db.one("SELECT 1 FROM project WHERE status='deleted' LIMIT 1"):
        badj = {r["id"] for r in db.q("SELECT j.id, j.project_id, p.status pstatus FROM job j LEFT JOIN project p ON p.id=j.project_id")
                if r["project_id"] in dead or r["pstatus"] == "deleted"}
        rows = [r for r in rows if r["job_id"] not in badj]
    by = {}
    for r in rows:
        if r["label"] in V.OFF_LABELS:
            continue
        d = by.setdefault((r["job_id"], r["rel"]), {"job_id": r["job_id"], "rel": r["rel"], "found": {}})
        prefix = "possible: " if V.DISPLAY_GATE.get(r["label"]) == "possible" else ""
        d["found"][r["label"]] = "%sfound in %d of %d analyzed frames" % (prefix, r["frames"], r["of_frames"])
    from . import proxy
    clips = []
    for (j, rel), d in list(by.items())[:limit]:
        sh = S.shown_run(j, rel)
        d["clip_id"] = proxy.clip_id(j, rel)
        d["coverage_pct"] = sh[1]["pct"] if sh else None
        clips.append(d)
    return {"query": q, "labels": labels, "ignored": left, "note": ("%s is not indexed: only what is in the picture is" % ", ".join(left)) if left else None, "clips": clips, "total": len(by),
            "wording": "AI-estimated, not verified. Not found is not proof of absence."}


def clip_summaries(keys):
    """What a card shows, for many clips in a few queries: {(job_id, rel): {state, pct, labels[], skip_pct, frames_done, frames_total, queue}}.
    state: none | queued | running | stopped | partial | complete | failed.  Labels come from the SHOWN run, most frames first; support is 'frames found in / frames looked at'."""
    keys = list(dict.fromkeys(keys))
    out = {k: {"state": "none", "pct": None, "labels": [], "skip_pct": None, "frames_done": None, "frames_total": None, "queue": None} for k in keys}
    jobs = sorted({k[0] for k in keys})
    if not jobs:
        return out
    ph = ",".join("?" * len(jobs))
    for r in db.q("SELECT job_id, rel, label, frames, of_frames FROM locate_tag WHERE job_id IN (%s) ORDER BY frames DESC, label" % ph, jobs):
        if r["label"] in V.OFF_LABELS:
            continue
        k = (r["job_id"], r["rel"])
        if k in out:
            out[k]["labels"].append({"label": r["label"], "frames": r["frames"], "of_frames": r["of_frames"], "gate": V.DISPLAY_GATE.get(r["label"])})
    for r in db.q("SELECT job_id, rel, state, pct, frames_total, skip_pct, looked FROM locate_clip WHERE job_id IN (%s)" % ph, jobs):
        k = (r["job_id"], r["rel"])
        if k in out:
            out[k].update(state=r["state"], pct=r["pct"], frames_total=r["frames_total"], skip_pct=r["skip_pct"])
    for k, o in out.items():                                                  # results made before the per-clip summary row existed: build it once
        if o["state"] == "none" and o["labels"] and S.runs_of(*k):
            try:
                S.rebuild_tags(*k)
                r = db.one("SELECT state, pct, frames_total, skip_pct FROM locate_clip WHERE job_id=? AND rel=?", k)
                if r:
                    o.update(state=r["state"], pct=r["pct"], frames_total=r["frames_total"], skip_pct=r["skip_pct"])
            except Exception:                                                 # noqa: BLE001
                pass
    q = {}
    for r in db.q("SELECT job_id, rel, run_id, state, MIN(prio) prio FROM locate_queue WHERE job_id IN (%s) AND state IN ('queued','running','stopped') GROUP BY job_id, rel, run_id, state" % ph, jobs):
        k = (r["job_id"], r["rel"])
        if k in out and (k not in q or r["state"] == "running"):
            q[k] = r
    for k, r in q.items():
        o = out[k]
        o["queue"] = {"state": r["state"], "explicit": r["prio"] == 0}
        run = S.get_run(r["run_id"]) if r["run_id"] else None
        e = engine()
        if run:
            st = S.stats(run)
            o["frames_done"], o["frames_total"], o["pct"] = st["covered"], st["frames_total"], st["pct"]
        if r["state"] == "stopped":
            o["state"] = "stopped"
        elif e is not None and e.current == k and e.status.get("state") not in ("idle", "off"):
            o["state"] = "running"                                            # the clip the engine is working on right now
        else:
            o["state"] = "queued"
    return out


def _one_ref(clip_id):
    from . import proxy
    try:
        return proxy.parse_id(clip_id)
    except (ValueError, TypeError):
        raise ApiError(400, "clip: a clip id looks like <job>~<name>")


def boxes(clip_id):
    """GET /api/locate/boxes?clip=<id>: the boxes of every analyzed frame of the SHOWN run, for the player's box overlay (on demand).  A skipped frame carries the boxes of the
    frame it copies.  Coordinates are 0-1000 on the frame the model saw.  No result yet -> frames [] with a plain note (never an error)."""
    from . import locate_report
    j, rel = _one_ref(clip_id)
    rel = locate_report._canonical_rel(j, rel)
    sh = S.shown_run(j, rel)
    if not sh:
        return {"clip": clip_id, "frames": [], "coverage_pct": None, "note": "Not analyzed yet. Press Find objects to look at this clip."}
    run, st = sh
    per, refs = {}, {}
    for r in S.unit_rows(run["run_id"]):
        if r["kind"] == "analyzed" and r["grp"] != S.STAR:
            per.setdefault(r["t_ms"], []).extend(S.parse_boxes(r["boxes"]))
        elif r["kind"] == "same" and r["ref_ms"] is not None:
            refs[r["t_ms"]] = r["ref_ms"]
    for t, ref in refs.items():
        if ref in per and t not in per:
            per[t] = list(per[ref])
    every = float(json.loads(run["opts"] or "{}").get("every_s") or 1.0)
    return {"clip": clip_id, "run_id": run["run_id"], "coverage_pct": st["pct"], "span_ms": int(every * 1000), "frames": [{"t_ms": t, "boxes": per[t]} for t in sorted(per)],
            "note": None if st["complete"] else "analyzed %d%% of frames so far" % round(st["pct"]), "wording": "AI-estimated, not verified. Not found is not proof of absence."}


def clip_detail(clip_id):
    """GET /api/locate/clip?id=<id>: what the clip's Details show: the card summary, every label with its support, the settings the clip would run with now, and the run history."""
    from . import locate_report
    j, rel = _one_ref(clip_id)
    rel = locate_report._canonical_rel(j, rel)
    sm = clip_summaries([(j, rel)])[(j, rel)]
    sh = S.shown_run(j, rel)
    hist = []
    for r, st in sorted(S.runs_with_stats(j, rel), key=lambda x: (x[0]["ts"] or "", x[0]["seq"] or 0), reverse=True):
        o = json.loads(r["opts"] or "{}")
        hist.append({"run_id": r["run_id"], "ts": r["ts"], "slot": r["slot"], "engine": r["engine"], "quick": bool(r["quick"]), "explicit": r["explicit"], "state": S.run_state(r, st),
                     "shown": bool(sh and sh[0]["run_id"] == r["run_id"]), "pct": st["pct"], "errors": st["errors"],
                     "settings": "%s labels · every %g s · near-duplicate skip %s" % (str(o.get("labels", "full")).capitalize(), float(o.get("every_s") or 1), "on" if o.get("dedupe") else "off")})
    eff = locate.effective_opts(locate.project_of(j))
    return {"clip": clip_id, "summary": sm, "effective": eff, "runs": hist, "verified_copy": bool(F.source_for(j, rel).ok),
            "wording": "AI-estimated, not verified. Not found is not proof of absence."}


def clips_by_id(ids):
    from . import proxy
    keys = []
    for i in ids:
        try:
            keys.append(proxy.parse_id(i))
        except ValueError:
            raise ApiError(400, "ids: clip ids look like <job>~<name>")
    sm = clip_summaries(keys)
    return {"clips": {proxy.clip_id(j, r): v for (j, r), v in sm.items()}}


def doctor():
    now = time.monotonic()
    if _DOC_CACHE["val"] is not None and now - _DOC_CACHE["ts"] < 5.0:
        return dict(_DOC_CACHE["val"])
    val = locate.doctor()
    _DOC_CACHE["ts"] = now
    _DOC_CACHE["val"] = val
    return dict(val)


def index(project_id=None):
    from . import locate_report
    try:
        return locate_report.project_index(project_id)
    except ValueError as e:
        raise ApiError(404, str(e))


def report_refresh(body):
    from . import audit, locate_report
    body = body or {}
    try:
        r = locate_report.refresh_reports(job_id=body.get("job_id"), day_id=body.get("day_id"), project_id=body.get("project_id"))
    except ValueError as e:
        raise ApiError(400, str(e))
    audit.log("locate_report_refresh", jobs=r["jobs"], files=r["files_written"])
    return r
