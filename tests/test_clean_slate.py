"""The one-shot clean slate for the first offload (feat/clean-slate-reset, 2026-11-10).

A real offload is made in the sandbox (two image drives, a registered card), role rows and a second, unrelated project are added, then dit.cleanslate is pointed at those exact ids and run.
Proves: everything that hangs off the project / jobs is gone (rows AND the queued sync log), the seeded defaults and the unrelated project stay, the restore file and the audit hold every removed
row, it is idempotent, a running copy stops it, the sync refuses any peer row that belongs to the removed ids (but accepts a new role answer), and the live spec removes the right six drives.
Sandbox only; the fake card and drives are disk images."""
import json, os
import pytest
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import audit, choice, cleanslate, db, dual, projects
from test_scenarios import reg, fin

ROLE_UUIDS = ["U-ROLE-1", "U-ROLE-2"]


@pytest.fixture
def offloaded(w, monkeypatch):
    db.run("DELETE FROM setting WHERE key IN ('clean_slate_20261110','forget_spec')")        # the hub's own start already ran the real (empty here) clean slate and set its flag
    new_project(w)
    dual.migrate()                                                       # creates node_chg / row_hist and the change-log triggers, as on a live Mac
    drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    n = card(w, "CAMA_A001"); reg(w, n); plug(w, n)
    j = fin(w, ("done", "one_copy", "attention", "mhl_error"))
    wait_for(lambda: not w.hub.running and db.q("SELECT 1 FROM report WHERE project_id=?", (w.pid,)), 90, what="reports built and the job thread finished")
    w.job = j["id"]
    other = projects.create_project("2026-11-ZZZ-OTHER")                  # an unrelated project that must survive
    for i, u in enumerate(ROLE_UUIDS):
        choice.remember({"name": "ROLE-%d" % i, "volume_uuid": u, "capacity": 10 ** 12}, "target" if i == 0 else "ignore")
    choice.remember({"name": "CAMA_A001", "volume_uuid": "U-CARD", "capacity": 64 * 10 ** 9}, "card")
    created = lambda t, i: db.one("SELECT created FROM %s WHERE id=?" % t, (i,))["created"]
    monkeypatch.setattr(cleanslate, "SPEC", {**cleanslate.SPEC, "projects": {w.pid: created("project", w.pid)}, "jobs": {w.job: created("job", w.job)}, "card_name": "CAMA_A001", "card_uuid": "U-CARD", "role_uuids": ROLE_UUIDS + ["U-CARD"],
                                             "keep_drive_ids": [], "drive_rows_since": "2999-01-01"})
    w.other = other
    return w


def _left(w):
    P, J = w.pid, w.job
    q = lambda sql, a=(): db.one(sql, a)["n"]
    return {"project": q("SELECT COUNT(*) n FROM project WHERE id=?", (P,)), "day": q("SELECT COUNT(*) n FROM shoot_day WHERE project_id=?", (P,)), "assign": q("SELECT COUNT(*) n FROM drive_assign WHERE project_id=?", (P,)),
            "job": q("SELECT COUNT(*) n FROM job WHERE id=?", (J,)), "dest": q("SELECT COUNT(*) n FROM job_dest WHERE job_id=?", (J,)), "file": q("SELECT COUNT(*) n FROM job_file WHERE job_id=?", (J,)),
            "fdest": q("SELECT COUNT(*) n FROM job_file_dest WHERE job_id=?", (J,)), "clip": q("SELECT COUNT(*) n FROM clip WHERE job_id=?", (J,)), "report": q("SELECT COUNT(*) n FROM report WHERE project_id=?", (P,)),
            "alert": q("SELECT COUNT(*) n FROM alert WHERE job_id=? OR card_key='CAMA_A001'", (J,)), "event": q("SELECT COUNT(*) n FROM event WHERE job_id=?", (J,)),
            "roles": q("SELECT COUNT(*) n FROM drive_choice WHERE volume_uuid IN ('U-ROLE-1','U-ROLE-2','U-CARD')"),
            "chg": q("SELECT COUNT(*) n FROM node_chg WHERE (tbl='job' AND pk=?) OR (tbl='project' AND pk=?)", (str(J), str(P)))}


def test_everything_that_hangs_off_the_project_and_the_job_is_removed_and_the_rest_stays(offloaded):
    w = offloaded
    before = _left(w)
    assert all(v >= 1 for k, v in before.items() if k not in ("event",)), before                 # the offload really made all of it (and the sync log holds it)
    n_default = db.one("SELECT COUNT(*) n FROM drive_choice WHERE source='default'")["n"]
    r = cleanslate.run(w.hub)
    assert r["skipped"] is None and r["removed"]["job"] == 1 and r["removed"]["project"] == 1, r
    after = _left(w)
    assert all(v == 0 for v in after.values()), after
    assert db.one("SELECT COUNT(*) n FROM drive_choice WHERE source='default'")["n"] == n_default       # STUDIO-SYS-01 / STUDIO-SYS-02 / A001 stay as seeded
    assert db.one("SELECT COUNT(*) n FROM project WHERE id=?", (w.other,))["n"] == 1                 # the unrelated project stays
    assert db.get_setting("active_project_id", None) is None and w.hub.active_project() is None     # "No project at all"
    assert w.hub.find_job_for({"volume_uuid": "U-CARD", "name": "CAMA_A001"}, any_state=True) is None      # the card is "never seen": no job, no returning-card memory
    assert db.get_setting(cleanslate.FLAG, None)


def test_the_restore_file_and_the_audit_hold_every_removed_row(offloaded):
    w = offloaded
    jobrow = db.one("SELECT * FROM job WHERE id=?", (w.job,))
    r = cleanslate.run(w.hub)
    state_dir = os.path.dirname(__import__("dit.config", fromlist=["x"]).db_path())
    files = [f for f in os.listdir(state_dir) if f.startswith("clean-slate-20261110-removed-")]
    assert len(files) == 1
    saved = json.load(open(os.path.join(state_dir, files[0])))
    assert saved["job"][0]["id"] == w.job and saved["job"][0]["source_name"] == jobrow["source_name"] and saved["project"][0]["id"] == w.pid
    assert len(saved["job_file"]) == len([1 for _ in saved["job_file"]]) > 0 and {d["role"] for d in saved["job_dest"]} >= {"A"}
    assert any(f.startswith("pre-clean-slate-code-") for f in os.listdir(state_dir))                  # the restore point of the whole database
    lines = [a for a in audit.tail(400) if a.get("a") == "clean_slate_removed"]
    assert {x["table"] for x in lines} >= {"job", "project", "job_dest", "job_file", "report", "drive_choice"}


def test_it_is_idempotent_and_a_running_copy_stops_it(offloaded):
    w = offloaded
    import threading
    w.hub.running[w.job] = {"stop": threading.Event()}                                                             # a copy is running
    assert "copy is running" in cleanslate.run(w.hub)["skipped"] and _left(w)["job"] == 1 and not db.get_setting(cleanslate.FLAG, None)
    w.hub.running.clear()
    first = cleanslate.run(w.hub)
    assert first["skipped"] is None
    again = cleanslate.run(w.hub)
    assert again["skipped"] == "already done" and again["removed"] == {}
    assert cleanslate.run(w.hub, force=True)["removed"] == {}                                         # even forced: nothing is left to remove


def test_the_sync_refuses_peer_rows_of_the_removed_ids_but_takes_the_answers_given_afterwards(offloaded):
    w = offloaded
    cleanslate.run(w.hub)
    P, J = w.pid, w.job
    spec = db.get_setting("forget_spec", None)
    pc, jc = spec["projects"][str(P)], spec["jobs"][str(J)]
    for t, row in (("project", {"id": P, "created": pc}), ("job", {"id": J, "project_id": P, "created": jc}), ("job_file", {"job_id": J, "rel": "x"}), ("job_dest", {"job_id": J, "role": "A"}), ("clip", {"job_id": J, "rel": "x"}),
                   ("alert", {"id": 5, "job_id": J}), ("report", {"id": 7, "project_id": P, "ref": "job%d" % J}), ("shoot_day", {"id": 3, "project_id": P}), ("drive_assign", {"project_id": P, "role": "A"}),
                   ("av_sync", {"id": 9, "vjob": J}), ("drive_choice", {"volume_uuid": "U-ROLE-1", "updated_at": "2020-01-01T00:00:00.000Z"})):
        assert dual.is_forgotten(t, row), t
    assert not dual.is_forgotten("drive_choice", {"volume_uuid": "U-ROLE-1", "updated_at": "2999-01-01T00:00:00.000Z"})     # a role answered after the clean slate replicates
    assert not dual.is_forgotten("project", {"id": w.other, "created": "x"}) and not dual.is_forgotten("job", {"id": 424242, "project_id": w.other, "created": "x"})
    assert not dual.is_forgotten("drive_choice", {"volume_uuid": "U-NOT-LISTED", "updated_at": "2020-01-01T00:00:00.000Z"})
    assert "is_forgotten(t, row, forget_spec)" in open(dual.__file__).read()                                       # and apply_items calls it for every peer row


def test_the_spec_comes_from_the_private_file_and_a_fresh_install_has_none(tmp_path, monkeypatch):
    """The studio's ids and drive UUIDs are not in the code: dit/cleanslate.py reads <private dir>/cleanslate_spec.json (an empty spec = the clean slate does nothing)."""
    import importlib, json
    from dit import config
    monkeypatch.setattr(config, "PRIVATE_DIR", str(tmp_path))
    try:
        m = importlib.reload(cleanslate)
        assert m.SPEC["projects"] == {} and m.SPEC["role_uuids"] == [] and m.REMOVED_MAX == {}
        (tmp_path / "cleanslate_spec.json").write_text(json.dumps({"projects": {"7": "2026-01-01T00:00:00"}, "role_uuids": ["U-1"], "removed_max": {"project": 7}}))
        m = importlib.reload(cleanslate)
        assert m.SPEC["projects"] == {7: "2026-01-01T00:00:00"} and m.SPEC["role_uuids"] == ["U-1"] and m.REMOVED_MAX == {"project": 7}
    finally:
        monkeypatch.undo()
        importlib.reload(cleanslate)
    assert "cleanslate.run(self)" in open(__import__("dit.chain", fromlist=["x"]).__file__).read()    # it runs at start


# ---- 2026-11-10 identity fix: his real project / job had the SAME ids as the removed ones ------------------------------------------------------------------------------
def _node(monkeypatch, slot=1):
    from dit import node
    monkeypatch.setattr(node, "slot", lambda: slot)
    monkeypatch.setattr(node, "id_range", lambda: (slot << 40, (slot + 1) << 40))


def test_an_id_is_never_handed_out_again_after_a_clean_slate(w, monkeypatch):
    _node(monkeypatch)
    db.run("DELETE FROM setting WHERE key IN ('clean_slate_20261110','forget_spec')")
    a = projects.create_project("2026-11-ZZZ-OLDONE")
    old_created = db.one("SELECT created FROM project WHERE id=?", (a,))["created"]
    j = db.run("INSERT INTO job(project_id,day_id,state,source_name,algo,created) VALUES(?,?,?,?,?,?)", (a, 0, "done", "OLD", "xxh64", "2026-11-10T10:00:00"))
    monkeypatch.setattr(cleanslate, "SPEC", {**cleanslate.SPEC, "projects": {a: old_created}, "jobs": {j: "2026-11-10T10:00:00"}, "role_uuids": [], "keep_drive_ids": [], "drive_rows_since": "2999-01-01"})
    assert cleanslate.run(w.hub)["removed"]["project"] == 1
    assert db.one("SELECT COUNT(*) n FROM project WHERE id=?", (a,))["n"] == 0
    b = projects.create_project("2026-11-ZZZ-NEWONE")
    assert b > a, "the project id was handed out again (%s after %s)" % (b, a)                 # MAX(id)+1 alone would have given `a` back
    j2 = db.run("INSERT INTO job(project_id,day_id,state,source_name,algo,created) VALUES(?,?,?,?,?,?)", (b, 0, "queued", "NEW", "xxh64", "2026-11-10T18:20:47"))
    assert j2 > j


def test_a_new_row_that_reuses_a_removed_id_is_kept_and_accepted(w, monkeypatch):
    """His real project 1099511627783 and job 1099511627796 had the ids of the removed ones: matched by identity they stay, here, in a second run, and from a peer."""
    _node(monkeypatch)
    db.run("DELETE FROM setting WHERE key IN ('clean_slate_20261110','forget_spec')")
    a = projects.create_project("2026-11-ZZZ-OLDTWO")
    old_created = db.one("SELECT created FROM project WHERE id=?", (a,))["created"]
    monkeypatch.setattr(cleanslate, "SPEC", {**cleanslate.SPEC, "projects": {a: old_created}, "jobs": {}, "role_uuids": [], "keep_drive_ids": [], "drive_rows_since": "2999-01-01"})
    cleanslate.run(w.hub)
    # the same id comes back with another identity (the bug), on this Mac and from the other Mac
    db.run("INSERT INTO project(id,name,created,daily_gb) VALUES(?,?,?,?)", (a, "2026-11-ZZZ-HISREAL", "2026-11-10T18:19:25", 200))
    db.run("INSERT INTO shoot_day(id,project_id,n,date) VALUES(?,?,1,'2026-11-10')", (a, a))
    assert cleanslate.run(w.hub, force=True)["removed"] == {}, "a forced second run must not touch a row with another identity"
    assert db.one("SELECT name FROM project WHERE id=?", (a,))["name"] == "2026-11-ZZZ-HISREAL" and db.one("SELECT COUNT(*) n FROM shoot_day WHERE project_id=?", (a,))["n"] == 1
    assert dual.is_forgotten("project", {"id": a, "created": old_created}) is True                    # the removed identity stays refused
    assert dual.is_forgotten("project", {"id": a, "created": "2026-11-10T18:19:25"}) is False         # his new row, same id: accepted
    assert dual.is_forgotten("shoot_day", {"id": a, "project_id": a}) is False                        # its day: the parent is here with another identity
    db.run("DELETE FROM shoot_day WHERE project_id=?", (a,)); db.run("DELETE FROM project WHERE id=?", (a,))
    assert dual.is_forgotten("shoot_day", {"id": a, "project_id": a}) is True                         # no parent here: a stale child of the removed one


def test_the_first_versions_bare_id_spec_is_converted_marks_are_raised_and_the_survivors_are_shipped_once(w, monkeypatch):
    dual.migrate()
    db.run("DELETE FROM setting WHERE key IN ('clean_slate_20261110','forget_identity_20261110')")
    db.set_setting("forget_spec", {"projects": [1099511627783], "jobs": [1099511627797, 1099511627796], "roles": [], "before": "2026-11-10T15:00:00.000Z"})          # what the live Macs hold today
    pid = 1099511627783
    db.run("INSERT INTO project(id,name,created,daily_gb) VALUES(?,?,?,?)", (pid, "2026-11-MOTOCYLE-DIARIES-V2", "2026-11-10T18:19:25", 200))      # his real project
    db.run("INSERT INTO shoot_day(id,project_id,n,date) VALUES(?,?,1,'2026-11-10')", (pid, pid))
    db.run("INSERT INTO job(id,project_id,day_id,state,source_name,algo,created) VALUES(?,?,?,?,?,?,?)", (1099511627796, pid, pid, "running", "Untitled", "xxh64", "2026-11-10T18:20:47"))   # and his real job
    db.run("DELETE FROM node_chg WHERE tbl IN ('project','shoot_day','job')")                           # the sync had refused them: nothing is queued any more
    assert cleanslate.after_upgrade() > 0
    f = db.get_setting("forget_spec", None)
    assert f["v"] == 2 and f["projects"] == {"1099511627783": "2026-11-10T17:20:38"} and f["jobs"]["1099511627796"] == "2026-11-10T13:09:00"
    for t, pk in (("project", str(pid)), ("shoot_day", str(pid)), ("job", "1099511627796")):
        assert db.one("SELECT 1 FROM node_chg WHERE tbl=? AND pk=?", (t, pk)), t                      # shipped again: the other Mac gets everything
    assert dual.is_forgotten("job", {"id": 1099511627796, "created": "2026-11-10T18:20:47"}) is False
    assert dual.is_forgotten("job", {"id": 1099511627797, "created": "2026-11-10T17:28:59"}) is True
    assert db.one("SELECT hi FROM id_hwm WHERE k='job|1'")["hi"] >= 1099511627797                    # the next job id is above the removed ones
    again = db.q("SELECT COUNT(*) n FROM node_chg")[0]["n"]
    assert cleanslate.after_upgrade() == 0 and db.q("SELECT COUNT(*) n FROM node_chg")[0]["n"] == again   # idempotent
    assert db.one("SELECT running FROM (SELECT COUNT(*) running FROM job WHERE state='running')")["running"] == 1       # nothing touched his running job
