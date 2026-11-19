"""Stop, Restart and Start over on a REAL offload (S15; ): disk-image cards and drives, the real engine. The action goes through the one door a page or a phone uses (/api/mac/<slot>/act).
Stop halts at a file boundary, deletes nothing, leaves the files already copied; Restart redoes only the unfinished files; Cancel is refused once a file was copied; Start over (off until the owner switches it on)
abandons the stopped job, keeps its files, and copies the same card again into a NEW folder."""
import json, os, threading, time, urllib.request, urllib.error
import pytest
from conftest import new_project, drive, card, plug
from helpers import wait_for, tree_hash
from test_scenarios import reg, fin, dest
from dit import audit, db, phoneops
import server


def call(port, method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=20) as x:
            return x.status, json.loads(x.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def _tree(root):
    out = {}
    for r, ds, fs in os.walk(root):
        for f in fs:
            p = os.path.join(r, f)
            out[os.path.relpath(p, root)] = os.path.getsize(p)
    return out


def test_s15_stop_keeps_every_file_restart_redoes_only_the_unfinished_and_cancel_is_refused(w):
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    n = card(w, "CAMA_A001", clips=4, size_kb=400); reg(w, n)
    server.HUB = w.hub
    pa = server.serve("127.0.0.1", 0, server.Handler).server_address[1]
    gate, held = threading.Event(), {"at": None}
    copies = []

    def hold(i, rel):
        if i == 2 and held["at"] is None:
            held["at"] = rel
            gate.wait(60)
    w.hub.hooks["after_file"] = hold
    w.hub.hooks["after_copy"] = lambda role, rel, path: copies.append((role, rel))
    plug(w, n)
    wait_for(lambda: held["at"], 60, what="the copy is mid-way")
    jid = db.one("SELECT id FROM job")["id"]
    ctl = {x["id"]: x for x in phoneops.controls(w.hub)["jobs"]}[jid]["can"]
    assert ctl["stop"]["ok"] and not ctl["restart"]["ok"] and not ctl["cancel"]["ok"]                                   # the reasons are right while it runs
    c, j = call(pa, "POST", "/api/mac/0/act", {"verb": "cancel", "job": jid})
    assert c == 409 and ("running" in j["error"] or "copied" in j["error"])
    c, j = call(pa, "POST", "/api/mac/0/act", {"verb": "stop", "job": jid})
    assert c == 200 and j["state"] == "stopping"
    before = {m: _tree(m) for m in (a, b)}
    gate.set()
    jr = wait_for(lambda: (x := db.one("SELECT * FROM job WHERE id=?", (jid,))) and x["state"] == "paused" and x, 60, what="stopped at a file boundary")
    after = {m: _tree(m) for m in (a, b)}
    for m in (a, b):                                                                                                    # nothing deleted: every file that was there is still there with its size
        assert all(after[m].get(k) == v for k, v in before[m].items() if not k.endswith(".partial")), m
    done_before = {r["rel"] for r in db.q("SELECT rel FROM job_file_dest WHERE job_id=? AND role='A' AND state IN ('written','verified')", (jid,))}
    assert 0 < len(done_before) < 9
    ctl = {x["id"]: x for x in phoneops.controls(w.hub)["jobs"]}[jid]["can"]
    assert ctl["restart"]["ok"] and not ctl["cancel"]["ok"] and "real offload" in ctl["cancel"]["why"]
    c, j = call(pa, "POST", "/api/mac/0/act", {"verb": "cancel", "job": jid})
    assert c == 409 and "real offload" in j["error"] and db.one("SELECT state FROM job WHERE id=?", (jid,))["state"] == "paused"      # the existing refusal, in its own words
    c, j = call(pa, "POST", "/api/mac/0/act", {"verb": "restart", "job": jid})
    assert c == 200
    fin(w, ("done",), 150)
    per = {}
    for role, rel in copies:
        per[(role, rel)] = per.get((role, rel), 0) + 1
    assert all(v == 1 for v in per.values()), per                                                                       # a file copied before the Stop was NOT copied again
    assert dest(jid, "A")["state"] == "complete" and dest(jid, "B")["state"] == "complete"
    assert tree_hash(os.path.join(a, dest(jid, "A")["rel_dir"]), ("ascmhl",)) == tree_hash(os.path.join(b, dest(jid, "B")["rel_dir"]), ("ascmhl",))
    assert call(pa, "POST", "/api/mac/0/act", {"verb": "stop", "job": jid})[0] == 409                                   # a finished job has nothing to stop


def test_start_over_is_off_until_switched_on_then_abandons_and_copies_into_a_new_folder(w):
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    n = card(w, "CAMA_A001", clips=4, size_kb=400); reg(w, n)
    server.HUB = w.hub
    pa = server.serve("127.0.0.1", 0, server.Handler).server_address[1]
    gate, held = threading.Event(), {"at": None}

    def hold(i, rel):
        if i == 2 and held["at"] is None:
            held["at"] = rel
            gate.wait(60)
    w.hub.hooks["after_file"] = hold
    plug(w, n)
    wait_for(lambda: held["at"], 60, what="mid-way")
    jid = db.one("SELECT id FROM job")["id"]
    assert call(pa, "POST", "/api/mac/0/act", {"verb": "stop", "job": jid})[0] == 200
    gate.set()
    wait_for(lambda: db.one("SELECT 1 FROM job WHERE id=? AND state='paused'", (jid,)), 60, what="stopped")
    c, j = call(pa, "POST", "/api/mac/0/act", {"verb": "start-over", "job": jid})
    assert c == 409 and "switched off" in j["error"]                                                                    # built, off by default: nothing happened
    assert db.one("SELECT state FROM job WHERE id=?", (jid,))["state"] == "paused"
    db.set_setting("phone_start_over", True)
    old_a = {k: v for k, v in _tree(os.path.join(a, dest(jid, "A")["rel_dir"])).items()}
    old_dir = dest(jid, "A")["rel_dir"]
    c, j = call(pa, "POST", "/api/mac/0/act", {"verb": "start-over", "job": jid})
    assert c == 200 and j["abandoned"] == jid, j
    old = db.one("SELECT * FROM job WHERE id=?", (jid,))
    assert old["state"] == "cancelled" and "abandoned: started over" in old["reason"]                                    # kept, marked
    j2 = wait_for(lambda: (x := db.q("SELECT * FROM job WHERE id!=? ORDER BY id", (jid,))) and x[0]["state"] in ("done", "failed", "one_copy", "attention") and x[0], 150, what="the new job finishes")
    assert j2["state"] == "done"
    assert dest(j2["id"], "A")["rel_dir"] != old_dir and dest(j2["id"], "B")["state"] == "complete"                         # a NEW folder
    now_old = _tree(os.path.join(a, old_dir))
    assert all(now_old.get(k) == v for k, v in old_a.items() if not k.endswith(".partial"))                             # the first attempt's files are all still there, unchanged
    acts = [x["a"] for x in audit.tail(500)]
    assert "job_start_over" in acts
    assert phoneops.start_over_check(w.hub, db.one("SELECT * FROM job WHERE id=?", (j2["id"],)))["ok"] is False
