"""Agents fill unreadable slates.

The slate reader (dit/slatereader.py) never writes a value it is not sure of, so many real boards end as "Slate found, couldn't read" with the frame kept.
Here a connected agent (the `dit` agent through the door) or the AI the user chose (dit/slateai.py: Claude, Gemini, OpenAI or a local model, by CLI or API key) looks at those frames and fills what is plainly written.

Rules (docs/slate-agents.md):
  * Provenance on every slate field entry in clip.user[field]: no "src" = typed by a person · "slate" = the reader · "agent:<name>" = an agent · "agent-undone" = an agent's value
    a person took back (stays empty; neither the reader nor an agent fills it again).
  * An agent never writes over anything: a field that has ANY entry (typed, cleared, slate, agent, undone) or that the camera file carries is not empty.
  * confidence "clear" fills the EMPTY fields and marks them agent:<name>; "unsure" stores a suggestion and fills nothing (a person accepts or dismisses it).
  * Only the Mac that authored the clip's row (the one that offloaded it) is asked: an edit made on the other Mac to a clip it does not own stays on that Mac (same as every
    clip edit), so two Macs can never both fill one clip. A claim (slate_claim) covers overlapping runs on one Mac and is visible to the peer.
  * Setting `slate_agent_fill` (default ON). Off: every fill / suggestion is refused, no runner starts.
  * The runner (bin/slate-agent-run) is started by EVENTS (a slate found but not read; a job's slates read; start-up; the setting switched on), debounced, and only when
    the internet is up, the chosen AI provider is usable (CLI found or API key saved), Power saver allows light work and no run is going. No timer polls.
"""
from __future__ import annotations
import json, logging, os, re, shutil, socket, subprocess, sys, threading, time, urllib.parse
from . import audit, config, db, dual, node, power, proxy, slate, slateparse

log = logging.getLogger("dit.slateagent")
CORE = slateparse.CORE                      # scene, shot, take: what "empty" is judged on
OPTIONAL = ("roll", "camera")               # an agent may fill these too; they never make a clip "pending" on their own
FIELDS = CORE + OPTIONAL
CLAIM_TTL_S = 20 * 60
SETTING = "slate_agent_fill"
FRAME_W = 1600
_lock = threading.RLock()


class Refused(Exception):
    """The request is understood but not allowed now (setting off, claimed by another run, no slate on the clip ...). code 409; 400 for a bad request."""
    def __init__(self, msg, code=409):
        super().__init__(msg); self.code = code


def enabled():
    return bool(db.get_setting(SETTING, True))


# ---------------------------------------------------------------------------------------------------------------- helpers
def _ms(ts):
    return dual._to_ms(ts) if ts else 0


def _row(job_id, rel):
    c = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (int(job_id), rel))
    if not c:
        raise KeyError("no such clip")
    return json.loads(c["meta_json"] or "{}")


def _save(job_id, rel, m):
    db.run("UPDATE clip SET meta_json=? WHERE job_id=? AND rel=?", (json.dumps(m), int(job_id), rel))


def owned(job_id):
    """True when this Mac authored the clip's row (always true on a lone Mac)."""
    return (not node.configured()) or node.slot_of(job_id) == node.slot()


def provenance(entry):
    """'typed' | 'slate' | 'agent:<name>' | 'undone' for one clip.user[field] entry."""
    s = (entry or {}).get("src")
    if not s:
        return "typed"
    return "undone" if s == "agent-undone" else s


def provenance_map(m):
    return {f: provenance(e) for f, e in (m.get("user") or {}).items() if f in FIELDS}


def is_empty(m, f):
    if (m.get("user") or {}).get(f) is not None:
        return False                                              # typed, cleared, read from the slate, filled by an agent, or taken back: not ours to write
    if f in CORE and (m.get("technical") or {}).get(f) not in (None, ""):
        return False                                              # the camera file itself carries it
    return True


def empty_fields(m):
    return [f for f in CORE if is_empty(m, f)]


def clean_value(field, raw):
    """An agent's value -> the exact value to store, or raises ValueError. No repairs: the agent must give the value as written (the reader's shape and plausibility rules apply)."""
    v = str(raw if raw is not None else "").strip()
    if not v:
        raise ValueError("empty value")
    if field == "take":                                           # an agent says what is written: a number, or one letter A to E (the reader's O/B/S repairs do not apply to a transcription)
        t = v.upper()
        if re.fullmatch(r"[A-E]", t) or (re.fullmatch(r"\d{1,2}", t) and 1 <= int(t) <= 40):
            return t
        raise ValueError("%r is not a plausible take (a number 1 to 40, or a letter A to E)" % v)
    if field in CORE:
        t = v.upper()
        got, repaired = slateparse.fix_digits(field, t)
        if got is None or repaired or got != t.strip(slateparse.STRIP):
            raise ValueError("%r does not look like a %s" % (v, field))
        if not slateparse._plausible(field, got):
            raise ValueError("%r is not a plausible %s" % (v, field))
        return got
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_\-./ ]{0,15}", v):
        raise ValueError("%r does not look like a %s" % (v, field))
    return v.upper() if field == "camera" else v


def _claim_live(m, now_ms=None):
    c = m.get("slate_claim")
    return c if c and (c.get("until_ms") or 0) > (now_ms or int(time.time() * 1000)) else None


def _me():
    return "slot%d" % max(node.slot(), 0)


# ---------------------------------------------------------------------------------------------------------------- the copy a frame is cut from
def copy_path(job_id, rel):
    d = db.one("SELECT root, rel_dir FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL ORDER BY role LIMIT 1", (int(job_id),))
    if not d:
        return None
    p = os.path.join(d["root"], d["rel_dir"] or "", rel)
    return p if os.path.isfile(p) else None


def _fmt_tc(t, fps):
    fps = float(fps or 25)
    n = int(round(float(t) * fps))
    nom = int(round(fps))
    return "%02d:%02d:%02d:%02d" % (n // (nom * 3600), n // (nom * 60) % 60, n // nom % 60, n % nom)


def frame_jpeg(job_id, rel, t, w=FRAME_W):
    """One frame of the clip, upright, from the verified copy (cut on request, nothing is stored). -> bytes. KeyError when the copy is not connected."""
    from . import slatereader
    m = _row(job_id, rel)
    p = copy_path(job_id, rel)
    if not p:
        raise KeyError("the verified copy is not connected: only the small stored slate frame is available")
    src = slatereader.source_for(p, m.get("technical") or {})
    if src is None:
        raise KeyError("no frame can be cut from this kind of file")
    dur = src.duration or float((m.get("technical") or {}).get("duration") or 0) or None
    t = max(0.0, float(t))
    if dur:
        t = min(t, max(0.0, dur - 0.1))
    j = src.frame_at(t, w=max(320, min(int(w), 3840)))
    if not j:
        raise KeyError("could not cut that frame")
    if (m.get("slate_read") or {}).get("upside_down"):
        j = _rotate(j)
    return j


def _rotate(jpeg):
    from io import BytesIO
    from PIL import Image
    im = Image.open(BytesIO(jpeg)).rotate(180)
    out = BytesIO()
    im.convert("RGB").save(out, "JPEG", quality=90)
    return out.getvalue()


def crop_jpeg(job_id, rel, t):
    """The board: the straightened rectangle Vision finds in the frame, else the whole frame at 2400 px. Cut on request."""
    from io import BytesIO
    from PIL import Image
    from . import slatereader, slateboard
    m = _row(job_id, rel)
    p = copy_path(job_id, rel)
    if not p:
        raise KeyError("the verified copy is not connected")
    src = slatereader.source_for(p, m.get("technical") or {})
    if src is None:
        raise KeyError("no frame can be cut from this kind of file")
    j = src.frame_at(max(0.0, float(t)), w=2400)
    if not j:
        raise KeyError("could not cut that frame")
    try:
        rs = slatereader.rects(j)
        im = Image.open(BytesIO(j)).convert("RGB")
        quads = slateboard.pick_quads(rs, im.width, im.height, limit=1)
        if quads:
            im = slateboard.straighten(im, quads[0])
            j = slateboard.jpeg(im)
    except Exception:
        log.info("board crop: no rectangle, whole frame")
    if (m.get("slate_read") or {}).get("upside_down"):
        j = _rotate(j)
    return j


# ---------------------------------------------------------------------------------------------------------------- pending
def _brief(m, rel):
    u = m.get("user") or {}
    return {"clip_name": os.path.basename(rel), **{f: (u.get(f) or {}).get("v") for f in FIELDS}, "provenance": provenance_map(m)}


def _neighbour(rows, i):
    if i < 0 or i >= len(rows):
        return None
    r, m = rows[i]
    return {"clip_id": proxy.clip_id(r["job_id"], r["rel"]), **_brief(m, r["rel"])}


def _checked(m):
    """The agent already answered for THIS reading of the slate (filled, suggested, skipped or taken back)."""
    a, s = m.get("slate_agent"), m.get("slate_read") or {}
    return bool(a) and (a.get("read_at") or "") >= (s.get("at") or "")


def pending(limit=20, project=None, include_checked=False, scope="mine"):
    """Clips whose slate was found but whose scene / shot / take is not all filled. Only clips this Mac authored (scope "mine"), newest job first."""
    out = []
    now_ms = int(time.time() * 1000)
    jobs = db.q("SELECT j.id, j.card_label, j.source_name, p.name pname FROM job j LEFT JOIN project p ON p.id=j.project_id WHERE EXISTS (SELECT 1 FROM clip c WHERE c.job_id=j.id AND c.meta_json LIKE '%\"slate_read\"%') ORDER BY j.id DESC")
    for j in jobs:
        if scope == "mine" and not owned(j["id"]):
            continue
        if project and str(project) not in (str(j["pname"]), str(j.get("project_id", ""))):
            continue
        rows = []
        for r in db.q("SELECT job_id, rel, meta_json FROM clip WHERE job_id=? ORDER BY rel", (j["id"],)):
            rows.append((r, json.loads(r["meta_json"] or "{}")))
        for i, (r, m) in enumerate(rows):
            s = m.get("slate_read")
            if not s:
                continue
            empt = empty_fields(m)
            if not empt:
                continue
            sg = m.get("slate_suggest")
            if not include_checked and (_checked(m) or (sg and sg.get("status") == "open")):
                continue
            cl = _claim_live(m, now_ms)
            if cl and not include_checked:
                continue
            cid = proxy.clip_id(r["job_id"], r["rel"])
            tech = m.get("technical") or {}
            t = float(s.get("t") or 0)
            ts = sorted({round(max(0.0, t + d), 2) for d in (0.0, -0.5, 0.5)})
            frames = [{"url": "/api/thumb/%d/%s?kind=slate" % (r["job_id"], urllib.parse.quote(r["rel"], safe="")), "tc": _fmt_tc(t, tech.get("fps")), "t": t, "kind": "stored"}] if s.get("thumb") else []
            frames += [{"url": "/api/door/slates/%s/frame?t=%s&w=%d" % (cid, x, FRAME_W), "tc": _fmt_tc(x, tech.get("fps")), "t": x, "kind": "frame"} for x in ts]
            out.append({"clip_id": cid, "clip_name": os.path.basename(r["rel"]), "rel": r["rel"], "job_id": r["job_id"], "project": j["pname"], "card": j["card_label"] or j["source_name"],
                        "frames": frames, "board_crops": ["/api/door/slates/%s/crop?t=%s" % (cid, t)],
                        "ocr_partial": {k: {"v": v.get("v"), "conf": v.get("conf")} for k, v in (s.get("fields") or {}).items() if k in FIELDS},
                        "ocr_maybe": s.get("maybe") or {}, "ocr_text": (s.get("text") or "")[:600], "upside_down": bool(s.get("upside_down")),
                        "empty_fields": empt, "optional_fields": [f for f in OPTIONAL if is_empty(m, f)],
                        "neighbours": {"previous": _neighbour(rows, i - 1), "next": _neighbour(rows, i + 1)}, "claimed_by": (cl or {}).get("by")})
            if len(out) >= limit:
                return out
    return out


def pending_count():
    return len(pending(limit=1000))


# ---------------------------------------------------------------------------------------------------------------- claim / fill / suggest / skip
def _check_claim(m, owner):
    cl = _claim_live(m)
    if cl and cl.get("by") != owner:
        raise Refused("another run (%s) has claimed this clip until %s" % (cl.get("by"), time.strftime("%H:%M", time.localtime(cl["until_ms"] / 1000.0))))


def _prepare(clip_id, agent):
    if not enabled():
        raise Refused("'Agents can fill unreadable slates' is switched off on this Mac")
    if not agent:
        raise Refused("an agent name is needed", 400)
    jid, rel = proxy.parse_id(clip_id)
    m = _row(jid, rel)
    if not m.get("slate_read"):
        raise Refused("no slate was found on this clip: agents only help where the reader saw a slate")
    if not owned(jid):
        raise Refused("this clip was offloaded on the other Mac: its own agent run handles it (an edit here would never reach it)")
    return jid, rel, m


def claim(clip_id, agent, owner=None):
    with _lock:
        jid, rel, m = _prepare(clip_id, agent)
        owner = owner or "%s@%s" % (agent, _me())
        _check_claim(m, owner)
        now = int(time.time() * 1000)
        m["slate_claim"] = {"by": owner, "agent": agent, "ts": dual.stamp((m.get("slate_claim") or {}).get("ts")), "until_ms": now + CLAIM_TTL_S * 1000}
        _save(jid, rel, m)
        return {"claimed": True, "by": owner, "until_ms": m["slate_claim"]["until_ms"]}


def _release(m, owner):
    c = m.get("slate_claim")
    if c and c.get("by") == owner:
        m["slate_claim"] = {"by": None, "ts": dual.stamp(c.get("ts")), "until_ms": 0}


def _mark(m, agent, result, note, fields):
    m["slate_agent"] = {"ts": dual.stamp((m.get("slate_agent") or {}).get("ts")), "agent": agent, "result": result, "note": (note or "")[:500], "fields": fields,
                        "read_at": (m.get("slate_read") or {}).get("at") or ""}


def _clean_fields(fields):
    if not isinstance(fields, dict) or not fields:
        raise Refused("fields: an object like {\"scene\": \"12A\"} is needed", 400)
    unknown = [k for k in fields if k not in FIELDS]
    if unknown:
        raise Refused("unknown slate field %s (one of: %s)" % (", ".join(unknown), ", ".join(FIELDS)), 400)
    ok, bad = {}, {}
    for k, v in fields.items():
        try:
            ok[k] = clean_value(k, v)
        except ValueError as e:
            bad[k] = str(e)
    return ok, bad


def fill(clip_id, fields, agent, confidence="clear", note="", owner=None):
    """-> {"result": "filled"|"suggested"|"nothing", "filled": {...}, "suggested": {...}, "skipped": {field: why}, "rejected": {field: why}}."""
    if confidence not in ("clear", "unsure"):
        raise Refused('confidence is "clear" or "unsure"', 400)
    ok, bad = _clean_fields(fields)
    with _lock:
        jid, rel, m = _prepare(clip_id, agent)
        owner = owner or "%s@%s" % (agent, _me())
        _check_claim(m, owner)
        skipped = {k: "already has a value (%s)" % provenance((m.get("user") or {}).get(k)) if (m.get("user") or {}).get(k) is not None else "the camera file carries it" for k in ok if not is_empty(m, k)}
        todo = {k: v for k, v in ok.items() if k not in skipped}
        ts_now = dual.stamp()
        res = {"filled": {}, "suggested": {}, "skipped": skipped, "rejected": bad}
        if confidence == "clear" and todo:
            user = dict(m.get("user") or {})
            for k, v in todo.items():
                user[k] = {"v": v, "ts": dual.stamp((user.get(k) or {}).get("ts")), "by": max(node.slot(), 0), "src": "agent:" + agent, "conf": "clear"}
            m["user"] = user
            res["filled"] = todo
            _mark(m, agent, "filled", note, sorted(todo))
            audit.log("slate_agent_fill", job=jid, clip=rel, agent=agent, fields=todo, note=(note or "")[:200])
        elif confidence == "unsure" and todo:
            old = m.get("slate_suggest") or {}
            m["slate_suggest"] = {"status": "open", "fields": todo, "agent": agent, "note": (note or "")[:500], "ts": dual.stamp(old.get("ts")), "by": max(node.slot(), 0)}
            res["suggested"] = todo
            _mark(m, agent, "suggested", note, sorted(todo))
            audit.log("slate_agent_suggest", job=jid, clip=rel, agent=agent, fields=todo, note=(note or "")[:200])
        else:
            _mark(m, agent, "skipped", note or "; ".join("%s: %s" % kv for kv in {**skipped, **bad}.items()), [])
        _release(m, owner)
        _save(jid, rel, m)
    res["result"] = "filled" if res["filled"] else "suggested" if res["suggested"] else "nothing"
    return res


def skip(clip_id, agent, note="", owner=None):
    """The agent looked and could not tell: remember it (so the same reading is not asked again) with the reason."""
    with _lock:
        jid, rel, m = _prepare(clip_id, agent)
        owner = owner or "%s@%s" % (agent, _me())
        _check_claim(m, owner)
        _mark(m, agent, "skipped", note, [])
        _release(m, owner)
        _save(jid, rel, m)
        audit.log("slate_agent_skip", job=jid, clip=rel, agent=agent, note=(note or "")[:200])
    return {"result": "skipped"}


# ---------------------------------------------------------------------------------------------------------------- the person's side (page buttons)
def suggestion_view(m):
    """The OPEN suggestion of a clip for the page: {fields, agent, note} or None (dismissed / accepted ones are not shown)."""
    sg = m.get("slate_suggest")
    return {"fields": sg.get("fields"), "agent": sg.get("agent"), "note": sg.get("note")} if sg and sg.get("status") == "open" else None


def restore_suggestion(clip_id):
    """Undo of Dismiss: a dismissed suggestion is open again."""
    jid, rel = proxy.parse_id(clip_id)
    with _lock:
        m = _row(jid, rel)
        sg = m.get("slate_suggest")
        if not sg or sg.get("status") != "dismissed":
            raise Refused("there is no dismissed suggestion on this clip")
        m["slate_suggest"] = {**sg, "status": "open", "ts": dual.stamp(sg.get("ts"))}
        _save(jid, rel, m)
        audit.log("slate_agent_restore", job=jid, clip=rel, agent=sg.get("agent"))
    return {"ok": True, "suggestion": suggestion_view(m), "user": m.get("user") or {}}


def accept_suggestion(clip_id, fields=None):
    """Take the agent's suggestion: the values still empty are written AS TYPED (a person accepted them; "from" keeps who suggested). -> {"filled": {...}, "skipped": {...}}"""
    jid, rel = proxy.parse_id(clip_id)
    with _lock:
        m = _row(jid, rel)
        sg = m.get("slate_suggest")
        if not sg or sg.get("status") != "open":
            raise Refused("there is no open suggestion on this clip")
        user, done, skipped = dict(m.get("user") or {}), {}, {}
        for k, v in (sg.get("fields") or {}).items():
            if fields and k not in fields:
                continue
            if not is_empty({"user": user, "technical": m.get("technical")}, k):
                skipped[k] = "already has a value (%s)" % provenance(user.get(k)) if user.get(k) is not None else "the camera file carries it"
                continue
            user[k] = {"v": v, "ts": dual.stamp((user.get(k) or {}).get("ts")), "by": max(node.slot(), 0), "from": "agent:" + str(sg.get("agent"))}
            done[k] = v
        m["user"] = user
        left = {k: v for k, v in (sg.get("fields") or {}).items() if k not in done and k not in skipped and fields}
        m["slate_suggest"] = {**sg, "status": "open" if left else "accepted", "fields": left or sg.get("fields"), "ts": dual.stamp(sg.get("ts"))}
        _save(jid, rel, m)
        audit.log("slate_agent_accept", job=jid, clip=rel, agent=sg.get("agent"), fields=done)
    return {"ok": True, "filled": done, "skipped": skipped, "user": m["user"], "suggestion": suggestion_view(m)}


def dismiss_suggestion(clip_id):
    jid, rel = proxy.parse_id(clip_id)
    with _lock:
        m = _row(jid, rel)
        sg = m.get("slate_suggest")
        if not sg or sg.get("status") != "open":
            raise Refused("there is no open suggestion on this clip")
        m["slate_suggest"] = {**sg, "status": "dismissed", "ts": dual.stamp(sg.get("ts"))}
        _save(jid, rel, m)
        audit.log("slate_agent_dismiss", job=jid, clip=rel, agent=sg.get("agent"))
    return {"ok": True, "suggestion": None, "user": m.get("user") or {}}


def undo_agent(clip_id):
    """Take back every field an agent filled on this clip: they go back to empty. The entry stays as a stamped 'taken back' mark (empty value) so the other Mac's copy
    loses the value too, and neither the reader nor an agent fills it again; type it yourself."""
    jid, rel = proxy.parse_id(clip_id)
    with _lock:
        m = _row(jid, rel)
        user, undone = dict(m.get("user") or {}), []
        for k, e in list(user.items()):
            if str(e.get("src") or "").startswith("agent:"):
                user[k] = {"v": "", "ts": dual.stamp(e.get("ts")), "by": max(node.slot(), 0), "src": "agent-undone"}
                undone.append(k)
        if not undone:
            raise Refused("no field on this clip was filled by an agent")
        m["user"] = user
        _mark(m, "person", "undone", "undone by a person", undone)
        _save(jid, rel, m)
        audit.log("slate_agent_undo", job=jid, clip=rel, fields=undone)
    return {"ok": True, "cleared": undone, "user": user, "suggestion": suggestion_view(m)}


# ---------------------------------------------------------------------------------------------------------------- when to run the runner
AUTO = False                                   # server.boot() turns this on; tests and scripts never start a runner by themselves
DEBOUNCE_S = float(os.environ.get("DIT_SLATE_AGENT_DEBOUNCE", "120"))
RETRY_S = (600, 600, 1800)                     # a blocked start (offline, battery, offload running) is tried again at most three times, then it waits for the next event
BATTERY_FLOOR = 15
_state = {"timer": None, "proc": None, "retry": 0, "last": None, "reason": None}
NET_CHECK = None                               # tests replace these
READY_CHECK = None                             # () -> (ok, why): the chosen AI provider can be used (dit/slateai.ready)
SPAWN = None


def ai_ready():
    if READY_CHECK is not None:
        return READY_CHECK()
    from . import slateai
    return slateai.ready()


def online():
    """The service the chosen provider talks to answers on TCP 443 (a local model server needs no internet)."""
    if NET_CHECK is not None:
        return NET_CHECK()
    from . import slateai
    host = slateai.host_to_check()
    if host is None:
        return True
    try:
        socket.create_connection((host, 443), timeout=3).close()
        return True
    except OSError:
        return False


_net = {"t": 0.0, "v": False}


def online_cached(ttl=60.0):
    """online(), remembered for a minute (the page asks often; a failed connect costs up to 3 s)."""
    if time.time() - _net["t"] > ttl:
        _net["v"], _net["t"] = bool(online()), time.time()
    return _net["v"]


def _running():
    p = _state["proc"]
    return p is not None and p.poll() is None


def can_run():
    """-> (ok, why, transient). transient: worth trying again later (no network, battery, an offload or a run going)."""
    if not enabled():
        return False, "the setting is off", False
    ok, why = ai_ready()
    if not ok:
        return False, why, False
    if _running():
        return False, "a run is going", False
    if pending_count() == 0:
        return False, "nothing is pending", False
    if db.one("SELECT 1 x FROM job WHERE state='running' LIMIT 1"):
        return False, "an offload is running", True
    ok, why = power.gate(light=True)
    if not ok:
        return False, why, True
    if not online():
        return False, "no internet", True
    return True, "", False


def kick(reason="event"):
    """An event happened that may have created work. Debounced: the run starts DEBOUNCE_S after the LAST event."""
    if not AUTO:
        return
    with _lock:
        _state["retry"] = 0
        _arm(DEBOUNCE_S, reason)


def _on_power(why):
    """The charger was connected. A run that gave up because of the battery starts again (after the usual short debounce)."""
    if _state.get("battery_blocked"):
        _state["battery_blocked"] = False
        kick("charger")


power.LISTENERS.append(_on_power)


def _arm(delay, reason):
    if _state["timer"] is not None:
        _state["timer"].cancel()
    t = threading.Timer(delay, _fire, args=(reason,))
    t.daemon = True
    _state["timer"] = t
    t.start()


def _fire(reason):
    with _lock:
        _state["timer"] = None
        ok, why, transient = can_run()
        _state["last"], _state["reason"] = time.time(), reason
        _state["battery_blocked"] = (not ok) and str(why).startswith("Waiting: battery")
        if not ok:
            log.info("slate agent: not started (%s): %s", reason, why)
            if transient and _state["retry"] < len(RETRY_S):
                _arm(RETRY_S[_state["retry"]], reason)
                _state["retry"] += 1
            return
        _state["retry"] = 0
        try:
            _spawn()
        except OSError:
            log.exception("slate agent: could not start the runner")


def _spawn():
    """The run happens in a thread of the server (dit/slateai.py: the chosen provider's CLI or API); the provider's CLI is its own nice'd child process."""
    if SPAWN is not None:
        _state["proc"] = SPAWN()
        return
    from . import slateai
    _state["proc"] = slateai.Job()
    log.info("slate agent: run started")


def _release_claim(clip_id, owner):
    jid, rel = proxy.parse_id(clip_id)
    with _lock:
        m = _row(jid, rel)
        _release(m, owner)
        _save(jid, rel, m)


def status():
    ok, why, transient = can_run() if enabled() else (False, "the setting is off", False)
    return {"enabled": enabled(), "pending": pending_count(), "running": _running(), "can_run_now": ok, "why_not": why or None, "auto": AUTO,
            "last_event": _state["reason"], "last_event_at": _state["last"]}
