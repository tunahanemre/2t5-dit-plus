"""The phone companion's backend (plan 2026-11-18 phases 2, 2b and 4; smoke S5-S8, S12-S22).

Plain directories stand in for volumes (no disk image, no real diskutil); `volumes.eject` is a recorder; the listener tests bind this Mac's real private address only when it has one."""
import json, os, re, socket, time, urllib.request, urllib.error, uuid
import pytest
from conftest import new_project
from helpers import tree_hash
from dit import api, audit, db, door, live, phone, phoneops, projects, volumes
from test_drive_ask_once import ask, _vol, FACTS
import server


def call(port, method, path, body=None, headers=None, host="127.0.0.1"):
    r = urllib.request.Request("http://%s:%d%s" % (host, port, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(r, timeout=10) as x:
            raw = x.read(); code = x.status
    except urllib.error.HTTPError as e:
        raw = e.read(); code = e.code
    try:
        return code, json.loads(raw or b"{}")
    except ValueError:
        return code, {"raw": raw}


@pytest.fixture
def srv(ask):
    w = ask
    server.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    a = server.serve("127.0.0.1", 0, server.Handler)
    b = server.serve("127.0.0.1", 0, server.RO)
    phone._code.update(hash=None, state="none"); phone._idem.clear(); phone._flood.clear()
    yield w, a.server_address[1], b.server_address[1]
    a.shutdown(); b.shutdown()
    server.lan_stop("test over")


def ACT(port, hdr, verb, slot=0, host="127.0.0.1", **a):
    """One phone button, through the one door (POST /api/mac/<slot>/act)."""
    return call(port, "POST", "/api/mac/%d/act" % slot, {"verb": verb, **a}, hdr, host=host)


def pair(pb, name="Test phone", host="127.0.0.1"):
    code = phone.start_pairing()["code"]
    c, j = call(pb, "POST", "/api/phone/pair", {"code": code, "name": name}, host=host)
    assert c == 200 and j["token"], (c, j)
    return j["token"]


def H(tok, rid=None):
    return {"X-DIT-Phone": tok, "X-DIT-Request-Id": rid or uuid.uuid4().hex}


def _job(state="failed", age_h=7, card="A001", pid=None, files=0, verified=False, jid=None):
    pid = pid or db.one("SELECT id FROM project")["id"]
    day = db.one("SELECT id FROM shoot_day WHERE project_id=?", (pid,))
    did = day["id"] if day else projects.add_day(pid, "2026-11-19", "")
    ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - age_h * 3600))
    cols = "project_id,day_id,state,created,started,finished,source_name,card_label,roll,algo,total_files,total_bytes,source_path"
    vals = (pid, did, state, ts, ts, ts, card, card, "R01", "xxh64", files, files * 100, "/nowhere/" + card)
    jid = db.run("INSERT INTO job(%s%s) VALUES(%s%s)" % ("id," if jid else "", cols, "?," if jid else "", ",".join("?" * 13)), ((jid,) if jid else ()) + vals)
    for i in range(files):
        db.run("INSERT INTO job_file(job_id,rel,size,state) VALUES(?,?,?,?)", (jid, "f%d.mov" % i, 100, "done"))
        db.run("INSERT INTO job_file_dest(job_id,rel,role,state,verified_at) VALUES(?,?,?,?,?)", (jid, "f%d.mov" % i, "A", "verified" if verified else "failed", ts))
    return jid


# ------------------------------------------------------------------------------------------------------------------------------ pairing
def test_pairing_code_is_single_use_expires_locks_and_the_token_is_kept_as_a_hash(srv, monkeypatch):
    w, pa, pb = srv
    c = phone.start_pairing()
    assert re.fullmatch(r"[A-HJKMNP-Z2-9]{4}-[A-HJKMNP-Z2-9]{4}", c["code"]) and c["expires_in_s"] == 300
    ok, j = call(pb, "POST", "/api/phone/pair", {"code": c["code"].lower().replace("-", " "), "name": "Test iPhone"})
    assert ok == 200 and len(j["token"]) >= 40 and j["device"]["name"] == "Test iPhone"
    assert call(pb, "POST", "/api/phone/pair", {"code": c["code"], "name": "again"})[0] == 403            # one use
    stored = json.dumps(db.get_setting("phone_devices"))
    assert j["token"] not in stored and "token_hash" in stored                                             # only a hash is kept
    assert j["token"] not in json.dumps(audit.tail(200))                                                   # never in the audit log
    c2 = phone.start_pairing()                                                                              # 25 wrong tries (all addresses together) lock the code
    for i in range(25):
        phone._wrong.clear()
        e = call(pb, "POST", "/api/phone/pair", {"code": "WRONGCODE"})[1]["error"]
        assert ("tries left" in e) if i < 24 else ("locked" in e)
    phone._wrong.clear()
    assert call(pb, "POST", "/api/phone/pair", {"code": c2["code"]})[0] == 403                             # the right code no longer works either
    c3 = phone.start_pairing(now=time.time() - 400)                                                         # five minutes
    assert "expired" in call(pb, "POST", "/api/phone/pair", {"code": c3["code"]})[1]["error"]
    assert phone.pairing_state()["state"] in ("expired", "locked")


def test_unpaired_phone_reads_but_every_post_is_403(srv):
    w, pa, pb = srv
    db.set_setting("remote_actions", True)
    assert call(pb, "GET", "/api/state")[0] == 200
    c, j = ACT(pb, H("not-a-token"), "stop", job=1)
    assert c == 403 and j["code"] == "not_paired" and "paired" in j["error"]
    assert call(pb, "POST", "/api/mac/0/act", {"verb": "stop", "job": 1})[0] == 403                                  # no header at all
    assert call(pb, "GET", "/api/phone/controls")[0] == 403                                                  # the control surface needs the token too


def test_paired_phone_acts_only_with_remote_actions_on_and_only_what_is_on_the_list(srv):
    w, pa, pb = srv
    tok = pair(pb)
    c, j = ACT(pb, H(tok), "stop", job=999)
    assert c == 403 and j["code"] == "remote_actions_off"                                                    # paired is not enough: the switch is the owner's
    db.set_setting("remote_actions", True)
    assert ACT(pb, H(tok), "stop", job=999)[0] == 404
    for path, body in (("/api/settings", {"keep_awake": False}), ("/api/volume/eject", {"mount": "/x"}), ("/api/project", {"name": "2026-11-NEW"}), ("/api/clearance/sign", {}),
                       ("/api/report/1/delete", {}), ("/api/drive/format/run", {}), ("/api/job/1/discard-duplicate", {}), ("/api/repl/promote", {}), ("/api/group/make", {}), ("/api/export/open", {}),
                       ("/api/project/%d/rename" % w.pid, {"name": "x"}), ("/api/drives/k1/forget", {}), ("/api/index/forget", {}), ("/api/clip/fields", {}), ("/api/report/build", {})):
        c, j = call(pb, "POST", path, body, H(tok))
        assert c == 403, (path, c, j)
    for meth in ("DELETE", "PUT", "PATCH"):
        assert call(pb, meth, "/api/job/1", {}, H(tok))[0] == 405
    lines = [x for x in audit.tail(300) if x["a"] == "phone_action" and x["path"] == "/api/mac/0/act"]
    assert lines and lines[-1]["via"] == "phone" and lines[-1]["device"] == "Test phone" and lines[-1]["status"] == 404 and lines[-1]["verb"] == "stop"


def test_agent_headers_never_act_as_a_phone(srv):
    w, pa, pb = srv
    tok = pair(pb); db.set_setting("remote_actions", True)
    for hdr in ({"Authorization": "Bearer x"}, {"X-DIT-Agent": "dit"}, {"X-Forwarded-For": "1.2.3.4"}, {"Tailscale-User-Login": "a@b"}):
        c, j = ACT(pb, {**H(tok), **hdr}, "stop", job=999)
        assert c == 403, (hdr, c, j)
    c, j = call(pa, "POST", "/api/drives/k1234/choose", {"role": "card"}, {"X-DIT-Agent": "dit"})            # the loopback guard is unchanged
    assert c == 400 and "person at the keyboard" in j["error"]


def test_request_id_acts_once_a_refusal_is_not_kept_and_an_error_frees_the_id(srv):
    w, pa, pb = srv
    tok = pair(pb); db.set_setting("remote_actions", True)
    stale = _job("failed", 9, "R001"); other_job = _job("failed", 9, "R002")
    rid = uuid.uuid4().hex
    c1, j1 = ACT(pb, H(tok, rid), "dismiss", job=stale)
    c2, j2 = ACT(pb, H(tok, rid), "dismiss", job=stale)
    assert c1 == c2 == 200 and j2.get("replayed") is True
    assert db.one("SELECT COUNT(*) n FROM job_dismiss")["n"] == 1                                              # acted once
    assert ACT(pb, H(tok, rid), "dismiss", job=other_job)[0] == 422                                            # the same id for another request (F3)
    assert ACT(pb, {"X-DIT-Phone": tok}, "dismiss", job=other_job)[1]["code"] == "request_id"
    assert ACT(pb, H(tok, "short"), "dismiss", job=other_job)[0] == 400
    second = pair(pb, "Second phone")                                                                            # the same id from another device is another request
    assert ACT(pb, H(second, rid), "dismiss", job=other_job)[0] == 200
    # F1: a refusal is not replayed: the same sheet retries with the same id once the Mac says yes
    young = _job("failed", 1, "R003"); rid2 = uuid.uuid4().hex
    c, j = ACT(pb, H(tok, rid2), "dismiss", job=young)
    assert c == 409
    db.run("UPDATE job SET created=?, started=?, finished=? WHERE id=?", ((ts := time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 9 * 3600))), ts, ts, young))
    c, j = ACT(pb, H(tok, rid2), "dismiss", job=young)
    assert c == 200 and not j.get("replayed")
    # F2: an error inside the action frees the id (no 409 busy for ten minutes)
    boom = {"n": 0}
    real = phoneops.dismiss
    def flaky(*a, **k):
        boom["n"] += 1
        if boom["n"] == 1: raise RuntimeError("sqlite said no")
        return real(*a, **k)
    pending = _job("failed", 9, "R004"); rid3 = uuid.uuid4().hex
    phoneops.dismiss = flaky
    try:
        assert ACT(pb, H(tok, rid3), "dismiss", job=pending)[0] == 500
        assert ACT(pb, H(tok, rid3), "dismiss", job=pending)[0] == 200
    finally:
        phoneops.dismiss = real


def test_the_phone_list_is_exactly_its_buttons_and_every_source_of_it_agrees(srv):
    """F7 + F44: nothing that writes onto a card, redirects the project or changes a drive's role is on the list; the list in the page, the docs and the code are the same."""
    w, pa, pb = srv
    tok = pair(pb); db.set_setting("remote_actions", True)
    for path, body in (("/api/project/active", {"id": w.pid}), ("/api/day", {"project_id": w.pid, "date": "2026-11-20"}), ("/api/card", {"project_id": w.pid, "card_label": "x"}),
                       ("/api/drive/assign", {"drive_id": 1, "project_id": w.pid, "role": "A"}), ("/api/drives/kabc123/choose", {"role": "card"}), ("/api/job/1/resolve", {"camera_id": 1, "write_id_file": True}),
                       ("/api/job/1/retry", {}), ("/api/job/1/pause", {}), ("/api/job/1/dismiss", {}), ("/api/phone/eject", {"mount": "/x"}), ("/api/drives/kabc123/copy", {}), ("/api/alert/1/dismiss", {})):
        assert call(pb, "POST", path, body, H(tok))[0] == 403, path
    assert [rx.pattern for rx in phone.POST_ALLOWED] == [r"^/api/mac/\d+/act$", r"^/api/phone/forget$"]
    shim = open(os.path.join(os.path.dirname(server.__file__), "ui", "m-shim.js")).read()
    assert "mac\\/\\d+\\/act" in shim.replace("\\\\", "\\") or r"mac\/\d+\/act" in shim
    docs = open(os.path.join(os.path.dirname(server.__file__), "docs", "PHONE-API.md")).read()
    for v in __import__("dit.phonepeer", fromlist=["x"]).VERBS:
        assert "`%s`" % v in docs, v
    pj = open(os.path.join(os.path.dirname(server.__file__), "ui", "pctl.js")).read()
    for v in [x for x in __import__("dit.phonepeer", fromlist=["x"]).VERBS if x != "undismiss"]:                  # undismiss is the Undo, not a button
        assert re.search(r"(^|[\s{,])'?%s'?\s*:\s*\{ label" % re.escape(v), pj, re.M), v


def test_forget_and_revoke_switch_a_phone_off_and_nothing_is_deleted(srv):
    w, pa, pb = srv
    tok = pair(pb, "Phone A"); tok2 = pair(pb, "Phone B"); db.set_setting("remote_actions", True)
    c, j = call(pb, "POST", "/api/phone/forget", {}, {"X-DIT-Phone": tok})                                     # leaving works with no request id, with the switch off too
    assert c == 200
    assert ACT(pb, H(tok), "stop", job=999)[1]["code"] == "not_paired"
    dev = [d for d in phone.devices() if d["name"] == "Phone B"][0]
    assert call(pa, "POST", "/api/phone/device/revoke", {"id": dev["id"]})[0] == 200
    assert ACT(pb, H(tok2), "stop", job=999)[1]["code"] == "not_paired"
    assert len(phone.devices()) == 2 and all(d["revoked"] for d in phone.devices())                           # rows stay, switched off
    assert call(pb, "POST", "/api/phone/device/revoke", {"id": dev["id"]}, H(tok2))[0] == 403               # owner action: never over a network address


def test_owner_routes_for_the_phone_panel_are_window_only(srv):
    w, pa, pb = srv
    assert call(pb, "POST", "/api/phone/pair/start", {})[0] == 403
    assert call(pb, "GET", "/api/phone/setup")[0] == 403
    c, j = call(pa, "POST", "/api/phone/pair/start", {})
    assert c == 200 and re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}", j["code"]) and "lan" in j and "tailnet" in j
    c, s = call(pa, "GET", "/api/phone/setup")
    assert c == 200 and s["lan"]["on"] is False and s["pairing"]["state"] == "active" and s["tailnet"]["home_screen_name"] == "2T5 DIT+" and s["lan"]["home_screen_name"] == "2T5 DIT+ LAN"
    for k in ("phone_lan", "phone_stale_hours", "phone_start_over", "remote_actions"):
        assert call(pb, "POST", "/api/settings", {k: True})[0] == 403                                          # owner settings: never over the tailnet
    assert call(pa, "POST", "/api/settings", {"phone_stale_hours": 0})[0] == 400
    assert call(pa, "POST", "/api/settings", {"phone_stale_hours": 12})[0] == 200


def test_status_tells_the_phone_where_it_stands(srv):
    w, pa, pb = srv
    c, s = call(pb, "GET", "/api/phone/status")
    assert c == 200 and s["paired"] is False and s["can_act"] is False and s["kind"] == "tailnet"
    tok = pair(pb); db.set_setting("remote_actions", True)
    c, s = call(pb, "GET", "/api/phone/status", None, {"X-DIT-Phone": tok})
    assert s["paired"] is True and s["can_act"] is True and s["device"] == "Test phone"


# ------------------------------------------------------------------------------------------------------------------ remove from list (S16)
def test_s16_dismiss_hides_only_a_stale_job_and_changes_no_file(srv):
    w, pa, pb = srv
    tok = pair(pb); db.set_setting("remote_actions", True)
    keep = os.path.join(w.root, "DELIVERY"); os.makedirs(keep); open(os.path.join(keep, "A001.mov"), "wb").write(os.urandom(5000))
    before = tree_hash(keep)
    stale = _job("failed", 7, "A001", files=3)
    young = _job("failed", 2, "A002", files=1)
    running = _job("running", 9, "A003"); done = _job("done", 9, "A004", files=2, verified=True); mhl = _job("mhl_error", 9, "A005")
    cancelled = _job("cancelled", 8, "A006")
    shown = lambda: {j["job_id"] for j in api.state(w.hub)["recent_jobs"]}
    assert stale in shown()
    c, j = ACT(pb, H(tok), "dismiss", job=young)
    assert c == 409 and "after 6 hours without activity" in j["error"] and "2.0 hours ago" in j["error"]
    for jid in (running, done, mhl):
        assert ACT(pb, H(tok), "dismiss", job=jid)[0] == 409
    c, j = ACT(pb, H(tok), "dismiss", job=stale)
    assert c == 200 and j["undo_s"] == 300
    assert stale not in shown() and young in shown() and cancelled in shown()                                   # gone from the list, the others stay
    row = db.one("SELECT * FROM job WHERE id=?", (stale,))
    assert row and row["state"] == "failed" and db.one("SELECT COUNT(*) n FROM job_file_dest WHERE job_id=?", (stale,))["n"] == 3     # the record, its files and its rows are all still there
    a = [x for x in audit.tail(300) if x["a"] == "job_dismissed"][-1]
    assert a["job"] == stale and a["via"] == "phone" and a["device"] == "Test phone"
    assert ACT(pb, H(tok), "dismiss", job=stale)[0] == 409                               # already off the list
    assert ACT(pb, H(tok), "undismiss", job=stale)[0] == 200                              # undo inside five minutes
    assert stale in shown()
    ACT(pb, H(tok), "dismiss", job=stale)
    db.run("UPDATE job_dismiss SET at=? WHERE job_id=?", (time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 400)), stale))
    c, j = ACT(pb, H(tok), "undismiss", job=stale)
    assert c == 403 and "Mac" in j["error"]                                                                       # later: only the Mac
    assert call(pa, "GET", "/api/jobs/dismissed")[1]["jobs"][0]["job_id"] == stale
    assert call(pa, "POST", "/api/job/%d/undismiss" % stale, {})[0] == 200 and stale in shown()
    assert tree_hash(keep) == before                                                                              # not one file changed anywhere


def test_dismiss_keeps_a_job_that_is_the_only_record_of_verified_files_and_one_whose_card_is_still_here(srv):
    w, pa, pb = srv
    j1 = _job("failed", 9, "H001", files=2, verified=True)
    db.run("INSERT INTO report(level,ref,rev,fmt,path,created,project_id) VALUES('card',?,1,'pdf','/r.pdf',?,?)", ("job%d" % j1, db.now(), w.pid))
    c = phoneops.stale_check(w.hub, db.one("SELECT * FROM job WHERE id=?", (j1,)))
    assert not c["ok"] and "history" in c["why"]
    j2 = _job("paused", 9, "H002", files=1)
    m = _vol(w, "H002", dirs=["DCIM"], uuid="U-H2"); db.run("UPDATE job SET source_path=?, source_uuid=? WHERE id=?", (m, "U-H2", j2))
    w.hub.vols[m] = {"kind": "card", "name": "H002", "mount": m, "volume_uuid": "U-H2"}
    c = phoneops.stale_check(w.hub, db.one("SELECT * FROM job WHERE id=?", (j2,)))
    assert not c["ok"] and "card is still connected" in c["why"]
    w.hub.vols.pop(m)
    assert phoneops.stale_check(w.hub, db.one("SELECT * FROM job WHERE id=?", (j2,)))["ok"]


def test_live_queue_and_needs_do_not_show_a_dismissed_job(srv):
    w, pa, pb = srv
    q = _job("queued", 9, "Q001"); n = _job("mhl_error", 9, "Q002")
    live._queue_cache[0] = 0; live._needs_cache[0] = 0
    assert q in [x["id"] for x in live.queue()] and n in [x["id"] for x in live.needs()]
    db.run("UPDATE job SET source_path='/nowhere' WHERE id=?", (q,))
    phoneops.dismiss(w.hub, q, "t")
    live._queue_cache[0] = 0
    assert q not in [x["id"] for x in live.queue()]
    with pytest.raises(door.Denied):
        phoneops.dismiss(w.hub, n, "t")                                                                           # a job that still needs you never comes off


# ---------------------------------------------------------------------------------------------------------------------- eject (S17-S19)
def _drive_vol(w, name, uuid="U-" ):
    m = _vol(w, name, dirs=["Old"], uuid=(uuid + name), serial="S-" + name, cap=2 * 10**12)
    did = db.run("INSERT INTO drive(name,volume_uuid,first_seen) VALUES(?,?,?)", (name, uuid + name, db.now()))
    w.hub.vols[m] = {"kind": "drive", "name": name, "mount": m, "drive_id": did, "volume_uuid": uuid + name}
    return m, did


def _dest(jid, did, mount, state="complete", mhl=1, role="A"):
    db.run("INSERT INTO job_dest(job_id,role,drive_id,root,state,mhl_ok,mhl_path,rel_dir,verified_files) VALUES(?,?,?,?,?,?,?,?,?)", (jid, role, did, mount, state, mhl, "x.mhl" if mhl is not None else None, "p/A001", 3))


@pytest.fixture
def ejects(monkeypatch):
    calls = []
    monkeypatch.setattr(volumes, "eject", lambda mount: (calls.append(mount), (True, "ejected"))[1])
    return calls


def test_s17_s18_eject_is_refused_with_the_reason_and_the_check_says_the_same(srv, ejects):
    w, pa, pb = srv
    tok = pair(pb, "Test iPhone"); db.set_setting("remote_actions", True)
    m, did = _drive_vol(w, "DELIVERY-01"); m2, did2 = _drive_vol(w, "COPY-B")
    j = _job("done", 1, "A001", files=3, verified=True)
    _dest(j, did, m); _dest(j, did2, m2, role="B")
    # a copy is running on it (verify and MHL steps included: any running job with a destination here)
    w.hub.running[j] = {"stop": __import__("threading").Event()}
    c, s = call(pb, "GET", "/api/phone/safe?drive=" + urllib.request.quote(m), None, H(tok))
    assert c == 200 and not s["ok"] and s["why"] == "a copy is running on DELIVERY-01"
    c, e = ACT(pb, H(tok), "eject", mount=m)
    assert c == 409 and e["error"] == "Not safe yet: " + s["why"] and ejects == []                              # the same words before and after the tap
    w.hub.running.pop(j)
    for label, setup, text in (("unverified", lambda: db.run("UPDATE job_dest SET mhl_ok=0 WHERE job_id=? AND role='A'", (j,)), "still has an unverified copy of A001"),
                               ("incomplete", lambda: db.run("UPDATE job_dest SET mhl_ok=1, state='pending' WHERE job_id=? AND role='A'", (j,)), "still has an unverified copy of A001")):
        setup()
        s = call(pb, "GET", "/api/phone/safe?drive=" + urllib.request.quote(m), None, H(tok))[1]
        assert not s["ok"] and text in s["why"], (label, s)
        assert ACT(pb, H(tok), "eject", mount=m)[1]["error"] == "Not safe yet: " + s["why"]
    db.run("UPDATE job_dest SET state='complete', mhl_ok=1 WHERE job_id=?", (j,))
    q = _job("queued", 1, "A002"); _dest(q, did, m, state="pending", mhl=None)                                  # a queued job still targets the drive
    s = call(pb, "GET", "/api/phone/safe?drive=" + urllib.request.quote(m), None, H(tok))[1]
    assert not s["ok"] and "not finished (queued)" in s["why"]
    db.run("UPDATE job SET state='paused' WHERE id=?", (q,))
    assert "not finished (paused)" in call(pb, "GET", "/api/phone/safe?drive=" + urllib.request.quote(m), None, H(tok))[1]["why"]
    db.run("UPDATE job SET state='failed' WHERE id=?", (q,))
    assert "not finished (failed)" in call(pb, "GET", "/api/phone/safe?drive=" + urllib.request.quote(m), None, H(tok))[1]["why"]
    assert ejects == []                                                                                          # nothing was ejected in any refusal


def test_s19_eject_succeeds_only_on_a_verified_drive_once_with_the_audit_line(srv, ejects):
    w, pa, pb = srv
    tok = pair(pb, "Test iPhone"); db.set_setting("remote_actions", True)
    m, did = _drive_vol(w, "DELIVERY-02"); m2, did2 = _drive_vol(w, "COPY-B2")
    j = _job("done", 1, "A001", files=3, verified=True)
    _dest(j, did, m); _dest(j, did2, m2, role="B")
    s = call(pb, "GET", "/api/phone/safe?drive=" + urllib.request.quote(m), None, H(tok))[1]
    assert s["ok"] and s["why"] == "" and any("1 of 2 copies of A001 stay connected" in n for n in s["notes"]) and any("Day report built" in n for n in s["notes"])
    c, r = ACT(pb, H(tok), "eject", mount=m)
    assert c == 200 and r["ejected"] == "DELIVERY-02" and r["text"] == "Safe to unplug." and ejects == [m]       # `diskutil eject` once, nothing else
    ej = [x for x in audit.tail(300) if x["a"] == "eject"][-1]
    assert ej["name"] == "DELIVERY-02" and ej["via"] == "phone" and ej["device"] == "Test iPhone"
    assert any(x["a"] == "phone_eject" and x["drive"] == "DELIVERY-02" for x in audit.tail(300))
    assert ACT(pb, H(tok), "eject", mount="/no/such")[0] == 400


def test_eject_never_a_protected_volume_and_a_card_follows_the_existing_rules(srv, ejects):
    w, pa, pb = srv
    tok = pair(pb); db.set_setting("remote_actions", True)
    m, did = _drive_vol(w, "STUDIO-SYS-01")
    assert "system or protected" in call(pb, "GET", "/api/phone/safe?drive=" + urllib.request.quote(m), None, H(tok))[1]["why"]
    assert ACT(pb, H(tok), "eject", mount=m)[0] == 409
    cm = _vol(w, "CARD_Z", dirs=["DCIM/100GOPRO"], uuid="U-Z", serial="SZ")
    w.hub.vols[cm] = {"kind": "card", "name": "CARD_Z", "mount": cm, "volume_uuid": "U-Z", "drive_key": "kz"}
    assert "not verified" in call(pb, "GET", "/api/phone/safe?drive=" + urllib.request.quote(cm), None, H(tok))[1]["why"]
    jz = _job("done", 1, "CARD_Z"); db.run("UPDATE job SET source_uuid='U-Z' WHERE id=?", (jz,))
    assert call(pb, "GET", "/api/phone/safe?drive=" + urllib.request.quote(cm), None, H(tok))[1]["ok"] is True
    db.set_setting("day_close_requires_clearance", True)
    assert "Needs clearance on the Mac" in call(pb, "GET", "/api/phone/safe?drive=" + urllib.request.quote(cm), None, H(tok))[1]["why"]       # the phone never signs
    assert ejects == []


def test_s21_s22_owner_rule_and_clearance_stay_out(srv, ejects):
    w, pa, pb = srv
    m, did = _drive_vol(w, "DELIVERY-03")
    stale = _job("failed", 9, "S001")
    run = _job("queued", 9, "S002")
    tok = pair(pb)
    for state in ("remote off", "unpaired", "agent"):
        db.set_setting("remote_actions", state != "remote off")
        for verb, a in (("eject", {"mount": m}), ("dismiss", {"job": stale}), ("stop", {"job": run}), ("cancel", {"job": run})):
            hdr = {"unpaired": H("nope"), "agent": {**H(tok), "X-DIT-Agent": "dit"}}.get(state, H(tok))
            assert ACT(pb, hdr, verb, **a)[0] == 403, (state, verb)
    db.set_setting("remote_actions", True)
    for path in ("/api/clearance/sign", "/api/clearance/withdraw", "/api/gaps/explain", "/api/clearance/5/recheck-card"):
        assert call(pb, "POST", path, {}, H(tok))[0] == 403, path
    assert ejects == [] and db.one("SELECT 1 FROM job_dismiss") is None


def test_the_phone_gets_no_new_door_to_media_or_settings(srv):
    """The phone's whitelist is default deny: every POST route the server has is refused to a paired phone unless it is on the list."""
    w, pa, pb = srv
    tok = pair(pb); db.set_setting("remote_actions", True)
    listed = 0
    for m, rx, fn in server.ROUTES:
        if m != "POST": continue
        sample = re.sub(r"\((?:[^()]|\([^()]*\))*\)", "1", rx.pattern.strip("^$")).replace("\\d+", "1").replace("\\", "")      # nested groups too (F44)
        if phone.post_allowed(sample) or sample in phone.PUBLIC_POST or sample in server.TOKEN_POST or sample.startswith(("/api/standalone/", "/api/sp/")):
            listed += 1; continue
        c, j = call(pb, "POST", sample, {}, H(tok))
        assert c == 403, (sample, c, j)
    assert listed >= 10


# ------------------------------------------------------------------------------------------------------------------ stop / restart / cancel (S15)
def test_job_controls_state_the_reason_before_the_tap(srv):
    w, pa, pb = srv
    tok = pair(pb); db.set_setting("remote_actions", True)
    paused = _job("paused", 1, "C001", files=2, verified=True); fresh = _job("queued", 0, "C002"); busy = _job("running", 0, "C003")
    w.hub.running[busy] = {"stop": __import__("threading").Event()}
    c = call(pb, "GET", "/api/phone/controls", None, H(tok))[1]
    by = {j["id"]: j for j in c["jobs"]}
    assert by[busy]["can"]["stop"]["ok"] and not by[busy]["can"]["restart"]["ok"] and "running" in by[busy]["can"]["cancel"]["why"]
    assert by[paused]["can"]["restart"]["ok"] and not by[paused]["can"]["cancel"]["ok"] and "real offload" in by[paused]["can"]["cancel"]["why"]
    assert by[fresh]["can"]["cancel"]["ok"] and not by[fresh]["can"]["stop"]["ok"]
    assert ACT(pb, H(tok), "cancel", job=paused)[0] == 409                                  # copied files: refused with the existing rule
    assert db.one("SELECT state FROM job WHERE id=?", (paused,))["state"] == "paused"
    assert ACT(pb, H(tok), "stop", job=fresh)[0] == 409
    assert ACT(pb, H(tok), "cancel", job=fresh)[0] == 200
    assert db.one("SELECT reason FROM job WHERE id=?", (fresh,))["reason"] == "cancelled from Test phone"          # free text from the network is never stored: the reason is ours
    assert ACT(pb, H(tok), "restart", job=paused)[0] == 200
    w.hub.running.pop(busy)


# ----------------------------------------------------------------------------------------------------------------------------- the listener
def test_private_sources_and_the_lan_address_picker(monkeypatch):
    for ip, ok in (("192.168.1.5", True), ("10.1.2.3", True), ("172.20.10.2", True), ("172.31.0.1", True), ("169.254.3.4", True), ("127.0.0.1", True), ("172.32.0.1", False), ("8.8.8.8", False),
                   ("100.64.0.2", False), ("100.127.255.254", False), ("192.0.2.5", False), ("::1", False), ("not-an-ip", False), ("", False)):
        assert phone.private_source(ip) is ok, ip
    text = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet 172.20.10.2 netmask 0xfffffff0 broadcast 172.20.10.15
\tstatus: active
en1: flags=8863<UP> mtu 1500
\tinet 10.0.0.9 netmask 0xffffff00
\tstatus: inactive
bridge100: flags=8863<UP> mtu 1500
\tinet 192.168.2.1 netmask 0xffffff00
\tstatus: active
utun4: flags=8051<UP,POINTOPOINT> mtu 1280
\tinet 100.64.0.1 --> 100.64.0.1 netmask 0xffffffff
"""
    class R:
        def __init__(self, out): self.stdout = out
    monkeypatch.setattr(phone.subprocess, "run", lambda cmd, **k: R(text if "ifconfig" in cmd[0] else "interface: en0\n"))
    assert phone.lan_ip() == ("172.20.10.2", "en0")                                                              # the iPhone hotspot address; never the bridge, the tailnet or an inactive port
    monkeypatch.setattr(phone.subprocess, "run", lambda cmd, **k: R("lo0: flags=8049<UP>\n\tinet 127.0.0.1 netmask 0xff000000\n"))
    assert phone.lan_ip() == (None, None)


def _real_lan_ip():
    ip, _ = phone.lan_ip()
    return ip


def _ports_open(ip, port):
    s = socket.socket(); s.settimeout(1.5)
    try:
        s.connect((ip, port)); return True
    except OSError:
        return False
    finally:
        s.close()


def test_s12_the_lan_listener_is_off_by_default_binds_one_address_and_closes_at_once(srv, monkeypatch):
    w, pa, pb = srv
    ip = _real_lan_ip()
    if not ip:
        pytest.skip("this Mac has no private network address")
    monkeypatch.setattr(server, "PORT", 0)
    # http.server's bind asks DNS for the name of the address it binds (socket.getfqdn). On a private address a hosted runner has no reverse DNS and that
    # lookup outlasts the 10 s the helper waits; this test is about which address is bound, not about DNS, so the name lookup answers at once.
    monkeypatch.setattr(socket, "getfqdn", lambda name="": name or "localhost")
    server.lan_sync(force=True)
    assert server.LAN["srv"] is None and db.get_setting("phone_lan") is False                                 # off by default: no listener exists
    assert call(pa, "POST", "/api/settings", {"phone_lan": True})[0] == 200
    s = server.LAN["srv"]
    assert s is not None and s.server_address[0] == ip and s.server_address[0] not in ("0.0.0.0", "", "::") and server.LAN["why"] == "listening"
    port = s.server_address[1]
    assert _ports_open(ip, port)
    assert any(x["a"] == "phone_lan_open" and x["ip"] == ip for x in audit.tail(100))
    # unpaired = read-only: the page, health, live, state, alerts; nothing else
    assert call(port, "GET", "/api/health", host=ip)[0] == 200 and call(port, "GET", "/api/state", host=ip)[0] == 200 and call(port, "GET", "/api/alerts", host=ip)[0] == 200
    assert call(port, "GET", "/m/", host=ip)[0] == 200
    for p in ("/api/library", "/api/reports", "/api/audit", "/api/drives/all", "/api/phone/controls"):
        c, j = call(port, "GET", p, host=ip)
        assert c == 403 and j["code"] == "not_paired", p
    db.set_setting("remote_actions", True)
    assert call(port, "POST", "/api/mac/0/act", {"verb": "stop", "job": 999}, host=ip)[0] == 403
    assert call(port, "POST", "/api/mac/0/act", {"verb": "stop", "job": 999}, H("nope"), host=ip)[0] == 403
    # pairing works over the LAN, then the same rules as the tailnet apply
    tok = pair(port, "LAN phone", host=ip)
    assert call(port, "POST", "/api/mac/0/act", {"verb": "stop", "job": 999}, H(tok), host=ip)[0] == 404
    assert call(port, "GET", "/api/library", None, {"X-DIT-Phone": tok}, host=ip)[0] == 200
    assert call(port, "POST", "/api/settings", {"keep_awake": False}, H(tok), host=ip)[0] == 403
    assert [d for d in phone.devices() if d["name"] == "LAN phone"][0]["kind"] == "lan"
    m = urllib.request.Request("http://%s:%d/m/" % (ip, port)); html = urllib.request.urlopen(m, timeout=5).read().decode()
    assert 'content="2T5 DIT+ LAN"' in html and "/m-manifest-lan.json" in html                                   # its own Home Screen app
    mf = json.loads(urllib.request.urlopen("http://%s:%d/m-manifest-lan.json" % (ip, port), timeout=5).read())
    assert mf["name"] == "2T5 DIT+ LAN" and mf["scope"] == "/m/"
    # an open live stream is cut when the switch goes off, and the port is closed before the answer
    conn = socket.create_connection((ip, port), timeout=5)
    conn.sendall(("GET /api/live/stream?hz=1 HTTP/1.1\r\nHost: %s\r\n\r\n" % ip).encode()); conn.settimeout(5); assert b"200" in conn.recv(200)
    assert call(pa, "POST", "/api/settings", {"phone_lan": False})[0] == 200
    assert server.LAN["srv"] is None and not _ports_open(ip, port)
    conn.settimeout(3)
    try:
        while conn.recv(4096): pass
    except OSError:
        pass
    conn.close()
    assert any(x["a"] == "phone_lan_closed" for x in audit.tail(100))


def test_s14_the_listener_follows_an_address_change_and_never_serves_a_non_private_source(srv, monkeypatch):
    w, pa, pb = srv
    ip = _real_lan_ip()
    monkeypatch.setattr(server, "PORT", 0)
    first = ip or "127.0.0.1"
    monkeypatch.setattr(phone, "lan_ip", lambda: (first, "en0"))
    db.set_setting("phone_lan", True)
    server.lan_sync(force=True)
    p1 = server.LAN["srv"].server_address[1]; assert server.LAN["ip"] == first and _ports_open(first, p1)
    monkeypatch.setattr(phone, "lan_ip", lambda: ("127.0.0.1", "lo0")); first_closed = first != "127.0.0.1"
    server.lan_sync(force=True)
    assert server.LAN["ip"] == "127.0.0.1"
    if first_closed:
        assert not _ports_open(first, p1)                                                                        # the old address is closed, not left open
    monkeypatch.setattr(phone, "lan_ip", lambda: (None, None))
    server.lan_sync(force=True)
    assert server.LAN["srv"] is None and "no Wi-Fi" in server.LAN["why"]
    # the accept-time and request-time source checks
    h = server.LanHandler.__new__(server.LanHandler)
    assert server.LanHandler.lan is True and server.LanHandler.read_only is True
    assert server.LanServer.get_request is not None and phone.private_source("100.64.0.9") is False
    db.set_setting("phone_lan", False)


def test_the_lan_handler_refuses_a_public_source_address(srv, monkeypatch):
    w, pa, pb = srv
    monkeypatch.setattr(phone, "private_source", lambda ip: False)
    db.set_setting("phone_lan", True)
    lanh = server.serve("127.0.0.1", 0, server.LanHandler, server.LanServer)
    try:
        c = None
        try:
            c, j = call(lanh.server_address[1], "GET", "/api/health")
        except Exception:
            c = "closed"
        assert c in ("closed", 403) or c is None
    finally:
        lanh.shutdown(); lanh.server_close()
        db.set_setting("phone_lan", False)


def test_the_lan_handler_answers_nothing_while_the_switch_is_off(srv):
    w, pa, pb = srv
    lanh = server.serve("127.0.0.1", 0, server.LanHandler, server.LanServer)
    try:
        c, j = call(lanh.server_address[1], "GET", "/api/health")
        assert c == 403 and "private network" in j["error"]
        db.set_setting("phone_lan", True)
        assert call(lanh.server_address[1], "GET", "/api/health")[0] == 200
        assert call(lanh.server_address[1], "GET", "/api/library")[0] == 403
    finally:
        lanh.shutdown(); lanh.server_close()
        db.set_setting("phone_lan", False)


# ------------------------------------------------------------------------------------------------ one Mac's jobs only (F13, F14, Z1)
def test_controls_list_this_macs_own_jobs_and_never_act_on_a_replicated_job_of_the_other_mac(srv):
    w, pa, pb = srv
    tok = pair(pb); db.set_setting("remote_actions", True)
    mine = _job("paused", 1, "O001", files=1, verified=True)
    theirs = _job("paused", 1, "O002", files=1, verified=True, jid=(1 << 40) + 7)                          # slot 1's id range: a job of the other Mac that replicated in
    ids = [x["id"] for x in call(pb, "GET", "/api/phone/controls", None, H(tok))[1]["jobs"]]
    assert mine in ids and theirs not in ids                                                                  # F13: this Mac's job is listed although the other Mac's id is far larger
    c, j = ACT(pb, H(tok), "restart", job=theirs)
    assert c == 409 and "belongs to the other Mac" in j["error"]
    assert db.one("SELECT state FROM job WHERE id=?", (theirs,))["state"] == "paused"                          # F14: not queued, not scheduled here
    for verb in ("stop", "cancel", "retry", "dismiss", "undismiss", "start-over"):
        assert ACT(pb, H(tok), verb, job=theirs)[0] == 409, verb
    assert ACT(pb, H(tok), "restart", job=mine)[0] == 200


def test_eject_reads_this_macs_own_job_for_a_card_not_the_other_macs_older_done_job(srv, ejects):
    w, pa, pb = srv
    tok = pair(pb); db.set_setting("remote_actions", True)
    cm = _vol(w, "CARD_Y", dirs=["DCIM/100GOPRO"], uuid="U-Y", serial="SY")
    w.hub.vols[cm] = {"kind": "card", "name": "CARD_Y", "mount": cm, "volume_uuid": "U-Y", "drive_key": "ky"}
    mine = _job("failed", 1, "CARD_Y"); db.run("UPDATE job SET source_uuid='U-Y' WHERE id=?", (mine,))
    other = _job("done", 1, "CARD_Y", jid=(1 << 40) + 9); db.run("UPDATE job SET source_uuid='U-Y' WHERE id=?", (other,))
    s = call(pb, "GET", "/api/phone/safe?drive=" + urllib.request.quote(cm), None, H(tok))[1]
    assert not s["ok"] and "not verified" in s["why"]                                                         # the other Mac's 'done' does not make this Mac's failed copy "safe" (Z1)


def test_a_removed_job_that_goes_wrong_comes_back_by_itself_and_an_abandoned_complete_copy_does_not_block_eject(srv, ejects):
    w, pa, pb = srv
    j = _job("paused", 9, "F001", files=1, verified=True)
    db.run("UPDATE job SET source_path='/nowhere/F001' WHERE id=?", (j,))
    phoneops.dismiss(w.hub, j, "t"); phoneops._bust()
    assert j in phoneops.dismissed_ids()
    db.run("UPDATE job SET state='mhl_error' WHERE id=?", (j,)); phoneops._bust()
    assert j not in phoneops.dismissed_ids()                                                                    # F15
    m, did = _drive_vol(w, "DELIVERY-09")
    a = _job("cancelled", 9, "G001", files=2, verified=True); _dest(a, did, m)                                  # abandoned by Start over, its copy complete
    s = phoneops.eject_check(w.hub, m)
    assert s["ok"] and any("abandoned first attempt" in n for n in s["notes"])                                  # F17


def test_pairing_wrong_tries_pause_that_address_not_the_code(srv):
    w, pa, pb = srv
    c = phone.start_pairing()
    for i in range(5):
        call(pb, "POST", "/api/phone/pair", {"code": "WRONGCODE"})
    code, j = call(pb, "POST", "/api/phone/pair", {"code": c["code"]})[0:2]
    assert code == 429 and "wait 10 minutes" in j["error"]                                                      # this address is paused ...
    assert phone.pairing_state()["state"] == "active"                                                           # ... the code is not locked (F4)
    phone._wrong.clear()
    assert call(pb, "POST", "/api/phone/pair", {"code": c["code"], "name": "ok"})[0] == 200
    assert any(x["a"] == "phone_pair_failed" for x in audit.tail(100))                                          # F10
