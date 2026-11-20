"""Control both Macs from one page (dit/phonepeer.py): TWO real server processes (slot 0 and slot 1) form a group; an action started on one Mac's page RUNS on the other Mac
over the signed node link, after that Mac checks its own switches and the same preconditions live, and audits via=other-mac. No card is plugged in: stale jobs are seeded in the other Mac's database."""
import json, os, shutil, sqlite3, tempfile, time
import pytest
from helpers import SANDBOX, wait_for
from test_dual import NodeProc, free_port, DEAD
from test_mesh import signed, secret_of
from dit import group


@pytest.fixture
def duo():
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="phdual-", dir=SANDBOX)
    vols = tempfile.mkdtemp(prefix="phdualvols-")
    w = type("W", (), {})()
    w.root = root
    w.a, w.b = [NodeProc(root, nm, i, free_port(), vols) for i, nm in enumerate(("macbook", "mini"))]
    for n in (w.a, w.b):
        n.start()
        n.post("/api/settings", {"assets_url": "http://127.0.0.1:9"})
    url = lambda n: "127.0.0.1:%d" % n.port
    assert w.a.post("/api/group/make", {"name": "macbook", "url": url(w.a)})[0] == 200
    code = w.a.post("/api/group/invite", {"url": url(w.a)})[1]["code"]
    st, j, _ = w.b.post("/api/group/accept", {"keeper": "http://" + url(w.a), "code": code, "name": "mini", "url": url(w.b)})
    assert st == 200, j
    for n in (w.a, w.b):
        wait_for(lambda: len([m for m in n.get("/api/group")[1]["members"] if m["url"]]) == 2, 60, what=n.name + " knows both members")
    wait_for(lambda: any(m.get("slot") == (1 if n is w.a else 0) and m["state"] in ("connected", "paused") for n in (w.a,) for m in n.get("/api/node/macs")[1]["macs"] if not m["self"]), 60, what="a sees b")
    yield w
    for n in (w.a, w.b):
        n.kill()
    keep = os.path.join(SANDBOX, "_last-phdual-logs"); os.makedirs(keep, exist_ok=True)
    for f in os.listdir(root):
        if f.endswith(".log"):
            shutil.copy(os.path.join(root, f), os.path.join(keep, f))
    shutil.rmtree(root, ignore_errors=True)


def seed(n, state="failed", age_h=9, card="A001", n_files=0):
    pid = n.post("/api/project", {"name": "2026-11-PH-%s-%s" % (n.name.upper(), card), "client": "T"})[1]["id"]
    did = n.post("/api/day", {"project_id": pid, "date": "2026-11-19"})[1]["id"]
    ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - age_h * 3600))
    jid = (n.slot << 40) + int(time.time() * 1000) % 100000
    c = sqlite3.connect(os.path.join(n.data, "dit.db"), timeout=10)
    c.create_function("dit_applying", 0, lambda: 0)                    # the database's own triggers call it
    c.create_function("dit_slot", 0, lambda: n.slot)
    c.create_function("dit_stamp", 1, lambda old: int(time.time() * 1000))
    try:
        c.execute("INSERT INTO job(id,project_id,day_id,state,created,started,finished,source_name,card_label,roll,algo,total_files,total_bytes,source_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (jid, pid, did, state, ts, ts, ts, card, card, "R01", "xxh64", n_files, n_files * 100, "/nowhere/" + card))
        c.commit()
    finally:
        c.close()
    return jid


def audit_lines(n):
    p = os.path.join(n.data, "logs", "audit.jsonl")
    return [json.loads(x) for x in open(p)] if os.path.exists(p) else []


def test_a_mac_lists_the_other_macs_jobs_and_acts_on_them_there(duo):
    w = duo
    stale = seed(w.b, "failed", 9, "B001"); young = seed(w.b, "failed", 2, "B002")
    macs = w.a.get("/api/phone/macs")[1]
    assert macs["this"] == 0 and [m["slot"] for m in macs["macs"]] == [0, 1] and macs["macs"][0]["this"] and not macs["macs"][1]["this"] and macs["macs"][1]["up"]
    c, j, _ = w.a.get("/api/phone/controls?mac=1")
    assert c == 200 and j["away"] is False and j["mac"]["slot"] == 1 and {x["id"] for x in j["jobs"]} >= {stale, young}                   # the other Mac's jobs, with reasons from the other Mac
    by = {x["id"]: x for x in j["jobs"]}
    assert by[stale]["can"]["dismiss"]["ok"] and not by[young]["can"]["dismiss"]["ok"]
    # refused over there, with that Mac's words: the preconditions run on the Mac that owns the card, now
    c, j, _ = w.a.post("/api/mac/1/act", {"verb": "dismiss", "job": young})
    assert c == 409 and "after 6 hours" in j["error"]
    c, j, _ = w.a.post("/api/mac/1/act", {"verb": "stop", "job": stale})
    assert c == 409 and "not copying" in j["error"]
    assert w.b.rows("SELECT * FROM job_dismiss") == []
    # allowed: it RUNS on the mini, and the mini's own audit log says who asked
    c, j, _ = w.a.post("/api/mac/1/act", {"verb": "dismiss", "job": stale})
    assert c == 200 and j["ok"], j
    assert [r["job_id"] for r in w.b.rows("SELECT job_id FROM job_dismiss WHERE restored IS NULL")] == [stale]
    assert w.a.rows("SELECT * FROM job_dismiss") == []                                                                                # nothing on the Mac that forwarded it
    lines = [x for x in audit_lines(w.b) if x["a"] == "job_dismissed" and x["job"] == stale]
    assert lines and lines[-1]["via"] == "other-mac" and lines[-1]["origin"] == "mac" and lines[-1]["from_slot"] == 0
    assert any(x["a"] == "node_act" and x["verb"] == "dismiss" and x["status"] == 200 and x["via"] == "other-mac" for x in audit_lines(w.b))
    assert w.b.rows("SELECT state FROM job WHERE id=?", (stale,))[0]["state"] == "failed"                                           # the job record itself is untouched
    c, j, _ = w.a.post("/api/mac/1/act", {"verb": "undismiss", "job": stale})                                                        # a click in a Mac's own window may undo at any time
    assert c == 200 and w.b.rows("SELECT * FROM job_dismiss WHERE restored IS NULL") == []
    # the same page controls its own Mac through the same door
    own = seed(w.a, "failed", 9, "A001")
    assert w.a.post("/api/mac/0/act", {"verb": "dismiss", "job": own})[0] == 200
    assert w.a.post("/api/mac/0/act", {"verb": "format", "job": own})[0] == 400                                                       # no such verb: nothing formats, erases or deletes
    assert w.a.post("/api/mac/0/act", {"verb": "eject", "mount": "/nowhere"})[0] in (400, 409)


def test_the_other_mac_is_never_acted_on_blind_when_it_is_away(duo):
    w = duo
    stale = seed(w.b, "failed", 9, "B003")
    assert w.a.get("/api/phone/controls?mac=1")[1]["away"] is False
    w.b.kill()
    time.sleep(1.7)                                                                                                                    # the 1.5 s answer cache
    c, j, _ = w.a.get("/api/phone/controls?mac=1")
    assert c == 200 and j["away"] is True and j["jobs"] == [] and j["drives"] == [] and "no controls" in j["why"]
    c, j, _ = w.a.post("/api/mac/1/act", {"verb": "dismiss", "job": stale})
    assert c == 503 and j["away"] is True and "nothing" in j["error"]
    w.b.start()
    wait_for(lambda: w.a.get("/api/phone/controls?mac=1")[1].get("away") is False, 60, what="the mini is back")


def test_the_node_door_is_signed_only_and_a_phone_needs_the_other_macs_own_switch(duo):
    w = duo
    stale = seed(w.a, "failed", 9, "A002")
    assert w.a.post("/api/node/act", {"verb": "dismiss", "args": {"job": stale}, "origin": {"kind": "mac"}})[0] == 401             # unsigned
    assert w.a.get("/api/node/controls")[0] == 401
    sec, ep = secret_of(w.a)
    k1 = group._derive(sec, 1, 0)
    body = json.dumps({"verb": "dismiss", "args": {"job": stale}, "origin": {"kind": "phone", "device": "Test iPhone", "mac": "mini"}, "rid": "rid-0000-0001"}).encode()
    st, j, h = signed(w.a, "/api/node/act", 1, k1, ep, method="POST", body=body)
    assert st == 403 and j["code"] == "remote_actions_off"                                                                           # a phone's action needs THIS Mac's Remote actions switch
    st, _, _ = signed(w.a, "/api/node/act", 1, k1, ep, method="POST", hdr=h, body=body)
    assert st == 401                                                                                                                  # a replay of the same signed request
    assert w.a.rows("SELECT * FROM job_dismiss") == []
    assert w.a.post("/api/settings", {"remote_actions": True})[0] == 200
    body2 = json.dumps({"verb": "dismiss", "args": {"job": stale}, "origin": {"kind": "phone", "device": "Test iPhone", "mac": "mini"}, "rid": "rid-0000-0002"}).encode()
    st, j, _ = signed(w.a, "/api/node/act", 1, k1, ep, method="POST", body=body2)
    assert st == 200 and j["ok"] and j["undo_s"] == 300
    line = [x for x in audit_lines(w.a) if x["a"] == "job_dismissed" and x["job"] == stale][-1]
    assert line["via"] == "other-mac" and line["origin"] == "phone" and line["device"] == "Test iPhone" and line["from_mac"] == "mini"
    st, j, _ = signed(w.a, "/api/node/act", 1, k1, ep, method="POST", body=body2)                                                    # the same request id from a fresh signature acts once
    assert st == 200 and j.get("replayed") is True and len(w.a.rows("SELECT * FROM job_dismiss")) == 1
    for verb in ("format", "erase", "delete", "sign", "settings"):
        b = json.dumps({"verb": verb, "args": {}, "origin": {"kind": "mac"}, "rid": "rid-0000-%s" % verb}).encode()
        assert signed(w.a, "/api/node/act", 1, k1, ep, method="POST", body=b)[0] == 400                                               # a fixed list of verbs, nothing destructive on it
    assert signed(w.a, "/api/node/controls", 1, k1, ep)[0] == 200
