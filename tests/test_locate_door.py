"""Wave 3: the door verbs and bin/dit-locate (T15) and the overlay text (T27a).  Real server on a free loopback port, a real door token, the real CLI as a subprocess."""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

import pytest

import server
from dit import db, door

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI = os.path.join(ROOT, "bin", "dit-locate")
WRITE = ["locate.set", "locate.analyze", "locate.run", "locate.pause", "locate.resume", "locate.stop", "locate.schedule"]
READ = ["locate", "locate.search", "locate.settings", "locate.estimate", "locate.index"]


def call(port, method, path, body=None, agent=None, token=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
        h["X-DIT-Agent"] = agent or ""
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=20) as x:
            return x.status, json.loads(x.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


@pytest.fixture
def srv(w):
    server.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    a = server.serve("127.0.0.1", 0, server.Handler)
    b = server.serve("127.0.0.1", 0, server.RO)
    yield a.server_address[1], b.server_address[1]
    a.shutdown()
    b.shutdown()


def cli(port, *args, token=None, agent="dit"):
    env = {**os.environ, "DIT_DOOR_URL": "http://127.0.0.1:%d" % port}
    env.pop("DIT_DOOR_TOKEN", None)
    env.pop("DIT_DOOR_AGENT", None)
    if token:
        env["DIT_DOOR_TOKEN"], env["DIT_DOOR_AGENT"] = token, agent
    r = subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True, timeout=60, env=env)
    out = r.stdout.strip()
    try:
        j = json.loads(out)
    except ValueError:
        j = out
    return r.returncode, j


def test_the_verbs_exist_with_the_right_rights_and_a_read_agent_is_refused_on_every_write_verb(srv, w):
    assert set(READ) <= door.READ_VERBS and set(WRITE) <= set(door.WRITE_VERBS)
    assert all(door.WRITE_VERBS[v] == 0 for v in WRITE)                              # not privileged: audited as door:<agent>
    port, ro_port = srv
    tok_r = door.issue("reader", "read")
    for v in WRITE:
        st, j = call(port, "POST", "/api/door/act", {"verb": v, "args": {}}, "reader", tok_r)
        assert st == 403 and "read only" in j["error"], v
    rows = db.q("SELECT verb, outcome FROM door_log WHERE agent='reader'")
    assert {r["verb"] for r in rows} >= set(WRITE) and all(r["outcome"].startswith("refused") for r in rows)       # every refusal is logged
    tok_f = door.issue("dit", "full")
    assert call(port, "POST", "/api/door/act", {"verb": "locate.set", "args": {"labels": "basic"}})[0] == 401      # no token
    st, j = call(ro_port, "POST", "/api/door/act", {"verb": "locate.pause", "args": {}}, "dit", tok_f)
    assert st == 403 and "read-only" in j["error"]                                   # a read-only listener refuses every write


def test_read_verbs_need_no_token_and_refusals_carry_the_fix(srv, w):
    port, _ = srv
    st, j = call(port, "GET", "/api/door/read/locate")
    assert st == 200 and "state" in j and "backlog_clips" in j
    st, j = call(port, "GET", "/api/door/read/locate.settings")
    assert st == 200 and j["mac"]["labels"] == "full" and j["schedule"]["mode"] == "any"
    st, j = call(port, "GET", "/api/door/read/locate.estimate?labels=standard&every=2")
    assert st == 200 and j["opts"]["labels"] == "standard" and j["opts"]["every_s"] == 2.0 and "work per hour of footage" in j["line"]
    st, j = call(port, "GET", "/api/door/read/locate.estimate?labels=custom")
    assert st == 404 and "tick a group" in j["error"]                                # the field and the fix
    st, j = call(port, "GET", "/api/door/read/locate.search?q=zeppelin")
    assert st == 404 and "Try one of those" in j["error"]


def test_write_verbs_change_settings_audited_and_refuse_owner_only_ones_with_the_exact_fix(srv, w):
    port, _ = srv
    tok = door.issue("dit", "full")
    act = lambda v, a: call(port, "POST", "/api/door/act", {"verb": v, "args": a}, "dit", tok)
    st, j = act("locate.set", {"labels": "standard", "every_s": 2, "dedupe": False})
    assert st == 200 and j["ok"] and db.get_setting("locate_labels") == "standard" and db.get_setting("locate_every_s") == 2.0
    st, j = act("locate.set", {"model_dir": "/x"})                                   # the model folder and the Python are the owner's own settings
    assert st == 400 and "not settable through the door" in j["error"] and "labels" in j["error"]
    st, j = act("locate.set", {"labels": "custom"})
    assert st == 400 and "tick a group" in j["error"]
    st, j = act("locate.schedule", {"mode": "hours", "hours": [{"from": "22:00", "to": "07:00", "days": "all"}]})
    assert st == 200 and db.get_setting("locate_schedule") == "hours"
    st, j = act("locate.schedule", {"mode": "hours", "hours": [{"from": "09:00", "to": "09:00"}]})
    assert st == 400 and "different times" in j["error"]
    st, j = act("locate.analyze", {})
    assert st == 400 and "clip" in j["error"]
    db.run("INSERT INTO job(id,project_id,day_id,state,created) VALUES(?,?,?,?,?)", (77, 1, 1, "done", db.now()))
    st, j = act("locate.run", {"project_id": 9999, "reanalyze": True})
    assert st == 404 and "Check the number" in j["error"]                              # an unknown scope is refused with the fix
    st, j = act("locate.run", {"project_id": 1, "reanalyze": True})
    assert st == 200 and j.get("confirm_needed") is True and "confirm" in j["message"]      # asks first
    assert act("locate.pause", {})[0] == 200 and act("locate.resume", {})[0] == 200 and act("locate.stop", {})[0] == 200
    rows = db.q("SELECT verb, outcome FROM door_log WHERE agent='dit' ORDER BY id")
    assert [r["verb"] for r in rows][0] == "locate.set" and any(r["outcome"].startswith("refused") and r["verb"] == "locate.set" for r in rows)
    assert any(r["outcome"].startswith("done") and r["verb"] == "locate.schedule" for r in rows)


def test_the_command_line_reads_without_a_token_writes_with_one_and_says_what_to_do(srv, w):
    port, _ = srv
    rc, j = cli(port, "status")
    assert rc == 0 and "state" in j
    rc, j = cli(port, "estimate", "--labels", "basic", "--every", "5")
    assert rc == 0 and j["opts"]["labels"] == "basic" and j["opts"]["every_s"] == 5.0
    rc, j = cli(port, "settings")
    assert rc == 0 and j["mac"]["every_s"] == 1.0
    rc, j = cli(port, "settings", "--labels", "basic")                                 # a write without a token
    assert rc == 2 and "DIT_DOOR_TOKEN" in j["error"] and "dit-door issue" in j["error"]
    tok = door.issue("dit", "full")
    rc, j = cli(port, "settings", "--labels", "standard", "--every", "2", "--dedupe", "off", token=tok)
    assert rc == 0 and db.get_setting("locate_labels") == "standard" and db.get_setting("locate_dedupe") is False
    rc, j = cli(port, "settings", "--default", token=tok)
    assert rc == 2 and "--project" in j                                                # prints the fix, exits 2
    rc, j = cli(port, "settings", "--project", "1", "--labels", "basic", token=tok)
    assert rc == 0
    rc, j = cli(port, "settings", "--project", "1", "--default", token=tok)
    assert rc == 0 and j["settings"]["project"] is None
    rc, j = cli(port, "schedule", "hours", "22:00-07:00", "13:00-14:00", "--days", "mon,tue", token=tok)
    assert rc == 0 and j["schedule"]["mode"] == "hours" and len(j["schedule"]["hours"]) == 2 and j["schedule"]["hours"][0]["days"] == ["mon", "tue"]
    rc, j = cli(port, "schedule", "any", token=tok)
    assert rc == 0 and db.get_setting("locate_schedule") == "any"
    rc, j = cli(port, "--clip", "1~A.mp4", "--dry-run", token=tok)
    assert rc == 2 and "error" in j                                                    # no such clip / no model: a plain reason, exit 2
    rc, j = cli(port, "--quick")
    assert rc == 2                                                                      # no --clip
    rc, j = cli(port, "search", "zeppelin")
    assert rc == 2 and "Try one of those" in json.dumps(j)
    rc, j = cli(port, "pause")
    assert rc == 2 and "token" in j["error"]
    rc, j = cli(port, "doctor")
    assert rc == 0 and "lock" in j and j["model"]["ok"] is False


def test_overlay_text_lists_every_verb_with_a_description_and_passes_the_leak_scan():
    agents = open(next(p for p in (os.path.join(ROOT, "packaging", "public-overlay", "AGENTS.md"), os.path.join(ROOT, "AGENTS.md")) if os.path.exists(p))).read()
    sec = agents.split("## Finding objects in clips")[1].split("## The calculator")[0]
    for v in READ + WRITE:
        assert re.search(r"(?<![\w.])%s(?![\w.])" % re.escape(v), sec), v
    assert len(sec) > 1200 and "never" in sec.lower() and "not verified" in sec
    pats = [l.rstrip("\n") for l in open(os.path.join(ROOT, "packaging", "leak-patterns.txt")) if l.strip()]
    for p in pats:
        assert not re.search(p, agents, re.I), "the overlay would leak: %s" % p
    cli_src = open(CLI).read()
    for p in pats:
        assert not re.search(p, cli_src, re.I), "bin/dit-locate would leak: %s" % p
