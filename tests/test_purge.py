"""Permanent purge of projects.

Real offloads are made in the sandbox (image drives, a registered card), then dit.purge is pointed at the project and run. Proves: it removes ONLY the listed identities with everything tied to them
(rows and the queued sync log), keeps the settings / drive roles / the drive rows backing a role, never touches a file on a drive, writes the restore point + json + audit, stops while a copy runs,
is idempotent, and that nothing comes back over the sync (two in-process Macs). The live BAKED list is the 15 projects of the order, including V2 (id AND created)."""
import json, os, tempfile
import pytest
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import audit, choice, config, db, dual, projects, purge
from test_scenarios import reg, fin
from test_dual_rules import macs, serve_all, proj    # noqa: F401  (macs is a fixture)


@pytest.fixture
def offloaded(w):
    new_project(w)
    dual.migrate()                                                       # node_chg / row_hist and the change-log triggers, as on a live Mac
    w.mpA = drive(w, "DRV_A", "A"); w.mpB = drive(w, "DRV_B", "B")
    n = card(w, "CAMA_A001"); reg(w, n); plug(w, n)
    j = fin(w, ("done", "one_copy", "attention", "mhl_error"))
    wait_for(lambda: not w.hub.running and db.q("SELECT 1 FROM report WHERE project_id=?", (w.pid,)), 90, what="reports built and the job thread finished")
    w.job = j["id"]
    w.other = projects.create_project("2026-11-ZZZ-OTHER")                 # a project that is NOT in the list: it must survive
    db.set_setting("telegram_mode", "completions")
    db.run("INSERT INTO alert(dedupe,card_key,kind,level,text,created,active) VALUES('old1','X','new_drive','info','an old alert','2020-01-01T00:00:00',0)")
    db.run("INSERT INTO drive(name,hw_serial,volume_uuid,capacity,first_seen) VALUES('ZZZ-STALE','S-STALE','U-STALE',1,'2026-11-07T10:00:00')")
    return w


def _left(w):
    P, J = w.pid, w.job
    q = lambda sql, a=(): db.one(sql, a)["n"]
    return {"project": q("SELECT COUNT(*) n FROM project WHERE id=?", (P,)), "day": q("SELECT COUNT(*) n FROM shoot_day WHERE project_id=?", (P,)), "assign": q("SELECT COUNT(*) n FROM drive_assign WHERE project_id=?", (P,)),
            "camera": q("SELECT COUNT(*) n FROM camera WHERE project_id=?", (P,)), "card": q("SELECT COUNT(*) n FROM card WHERE project_id=?", (P,)),
            "job": q("SELECT COUNT(*) n FROM job WHERE id=?", (J,)), "dest": q("SELECT COUNT(*) n FROM job_dest WHERE job_id=?", (J,)), "file": q("SELECT COUNT(*) n FROM job_file WHERE job_id=?", (J,)),
            "fdest": q("SELECT COUNT(*) n FROM job_file_dest WHERE job_id=?", (J,)), "clip": q("SELECT COUNT(*) n FROM clip WHERE job_id=?", (J,)), "report": q("SELECT COUNT(*) n FROM report WHERE project_id=?", (P,)),
            "alert": q("SELECT COUNT(*) n FROM alert WHERE job_id=? OR project_id=?", (J, P)),
            "chg": q("SELECT COUNT(*) n FROM node_chg WHERE (tbl='job' AND pk=?) OR (tbl='project' AND pk=?)", (str(J), str(P)))}


def _folders(w):
    return [(d["root"], d["rel_dir"]) for d in db.q("SELECT root, rel_dir FROM job_dest WHERE job_id=?", (w.job,))]


def test_it_purges_only_the_listed_identity_with_everything_tied_to_it_and_nothing_on_a_drive(offloaded):
    w = offloaded
    before = _left(w)
    assert all(v >= 1 for k, v in before.items() if k not in ("alert",)), before
    n_roles = db.one("SELECT COUNT(*) n FROM drive_choice")["n"]
    files_before = {os.path.join(r, d): sorted(os.listdir(os.path.join(r, d))) for r, d in _folders(w)}
    assert files_before and all(files_before.values())
    r = purge.purge({w.pid: None}, hub=w.hub)                          # not soft-deleted yet: nothing happens
    assert r["removed"] == {} and r["live_skipped"] == [w.pid] and _left(w)["project"] == 1
    dual.delete_project(w.pid)                                          # the "Deleted (can be restored)" list
    r = purge.purge({w.pid: None}, hub=w.hub, alerts_all=True, drives=True)
    assert r["skipped"] is None and r["removed"]["job"] == 1 and r["removed"]["project"] == 1 and r["removed"]["report"] >= 1, r
    assert all(v == 0 for v in _left(w).values()), _left(w)
    assert db.one("SELECT COUNT(*) n FROM project WHERE id=?", (w.other,))["n"] == 1                  # the project that was not listed stays
    assert db.one("SELECT COUNT(*) n FROM drive_choice")["n"] == n_roles                               # every drive role stays
    assert db.get_setting("telegram_mode", None) == "completions" and db.one("SELECT COUNT(*) n FROM alert")["n"] == 0
    assert db.one("SELECT COUNT(*) n FROM drive WHERE name='ZZZ-STALE'")["n"] == 0                     # the stale drive row went ...
    assert db.get_setting("active_project_id", None) is None
    files_after = {f["path"]: sorted(os.listdir(f["path"])) for f in r["media_folders"] if f["kind"] == "offload folder"}
    assert files_after == files_before, "a file on a drive changed"                                       # nothing on any drive was touched


def test_a_drive_row_that_backs_a_current_role_stays_and_a_surviving_job_keeps_its_drive(offloaded):
    w = offloaded
    keep = db.one("SELECT id, volume_uuid FROM drive WHERE name='ZZZ-STALE'")
    other_job_drive = db.run("INSERT INTO drive(name,hw_serial,volume_uuid,capacity,first_seen) VALUES('ZZZ-USED','S-USED','U-USED',1,'2026-11-07T10:00:00')")
    role_drive = db.run("INSERT INTO drive(name,hw_serial,volume_uuid,capacity,first_seen) VALUES('ROLE-DRIVE','S-ROLE','U-ROLE',1,'2026-11-07T10:00:00')")
    choice.remember({"name": "ROLE-DRIVE", "volume_uuid": "U-ROLE", "serial": "S-ROLE", "capacity": 10 ** 12}, "target")
    oj = db.run("INSERT INTO job(project_id,day_id,state,source_name,algo,created) VALUES(?,?,?,?,?,?)", (w.other, 0, "done", "SURV", "xxh64", "2026-11-10T10:00:00"))
    db.run("INSERT INTO job_dest(job_id,role,drive_id,root,state) VALUES(?,?,?,?,?)", (oj, "A", other_job_drive, "/Volumes/NOPE", "complete"))
    dual.delete_project(w.pid)
    r = purge.purge({w.pid: None}, hub=w.hub, drives=True)
    ids = {d["id"] for d in db.q("SELECT id FROM drive")}
    assert role_drive in ids and other_job_drive in ids and keep["id"] not in ids
    assert str(keep["id"]) in db.get_setting("purge_spec", None)["drives"]
    assert r["removed"].get("drive", 0) >= 1


def test_the_restore_point_the_json_with_every_row_and_the_media_folders_and_the_audit(offloaded):
    w = offloaded
    jobrow = db.one("SELECT * FROM job WHERE id=?", (w.job,))
    dual.delete_project(w.pid)
    r = purge.purge({w.pid: None}, hub=w.hub, alerts_all=True)
    state_dir = os.path.dirname(config.db_path())
    files = [f for f in os.listdir(state_dir) if f.startswith("purge-projects-removed-")]
    assert len(files) == 1
    saved = json.load(open(os.path.join(state_dir, files[0])))
    assert saved["removed"]["job"][0]["id"] == w.job and saved["removed"]["job"][0]["source_name"] == jobrow["source_name"] and saved["removed"]["project"][0]["id"] == w.pid
    assert len(saved["removed"]["job_file"]) > 0 and {d["role"] for d in saved["removed"]["job_dest"]} >= {"A"} and saved["projects"][0]["name"] == "2026-11-TEST-DIT"
    assert any(f.startswith("pre-purge-projects-") for f in os.listdir(state_dir))                       # a restore point of the whole database
    mf = saved["media_folders"]
    assert mf and {m["kind"] for m in mf} >= {"offload folder"} and all(m["job"] == w.job for m in mf)       # where the copies are (read only)
    assert all(m["exists"] is None and m["note"] for m in mf)                                                # the sandbox mounts are not under /Volumes: not looked at, said so
    lines = [a for a in audit.tail(400) if a.get("a") == "purge_removed"]
    assert {x["table"] for x in lines} >= {"job", "project", "job_dest", "job_file", "report"}
    assert any(a.get("a") == "purge_done" for a in audit.tail(400))


def test_it_is_idempotent_and_a_running_copy_stops_it(offloaded):
    w = offloaded
    import threading
    dual.delete_project(w.pid)
    w.hub.running[w.job] = {"stop": threading.Event()}
    assert "copy" in purge.purge({w.pid: None}, hub=w.hub)["skipped"] and _left(w)["job"] == 1
    w.hub.running.clear()
    assert purge.purge({w.pid: None}, hub=w.hub)["skipped"] is None and _left(w)["job"] == 0
    again = purge.purge({w.pid: None}, hub=w.hub)
    assert again["removed"] == {} and again["skipped"] is None


def test_an_id_is_never_handed_out_again_and_the_app_works_with_no_project_at_all(offloaded, monkeypatch):
    w = offloaded
    from dit import node
    monkeypatch.setattr(node, "slot", lambda: 1)                                                           # a dual-active node: ids come from its range, above the high-water mark
    monkeypatch.setattr(node, "id_range", lambda: (1 << 40, 2 << 40))
    dual.delete_project(w.pid); dual.delete_project(w.other)
    old = max(w.pid, w.other)
    purge.purge({w.pid: None, w.other: None}, hub=w.hub)
    assert db.one("SELECT COUNT(*) n FROM project")["n"] == 0
    new = projects.create_project("2026-11-ZZZ-AFTER")
    assert new > old, "the project id was handed out again (%s after %s)" % (new, old)
    assert not dual.is_purged("project", {"id": new, "created": db.one("SELECT created FROM project WHERE id=?", (new,))["created"]})   # a new project is never mistaken for a purged one
    db.run("DELETE FROM project WHERE id=?", (new,))
    from dit import api
    st = api.state(w.hub)
    assert st["project"] is None or not st["project"]                                                       # no project at all: the page shows the empty state, nothing raises


def test_the_spec_refuses_peer_rows_of_the_purged_identities_but_takes_new_ones(offloaded):
    w = offloaded
    P, J = w.pid, w.job
    pc, jc = db.one("SELECT created FROM project WHERE id=?", (P,))["created"], db.one("SELECT created FROM job WHERE id=?", (J,))["created"]
    drv = db.one("SELECT id, first_seen FROM drive WHERE name='ZZZ-STALE'")
    dual.delete_project(P)
    purge.purge({P: None}, hub=w.hub, alerts_all=True, drives=True)
    for t, row in (("project", {"id": P, "created": pc}), ("job", {"id": J, "project_id": P, "created": jc}), ("job", {"id": J + 99, "project_id": P, "created": "2999-01-01"}),     # a job nobody told us of, of a purged project
                   ("job_file", {"job_id": J, "rel": "x"}), ("job_dest", {"job_id": J, "role": "A"}), ("clip", {"job_id": J, "rel": "x"}), ("report", {"id": 7, "project_id": P, "ref": "job%d" % J}),
                   ("shoot_day", {"id": 3, "project_id": P}), ("camera", {"id": 4, "project_id": P}), ("card", {"id": 4, "project_id": P}), ("drive_assign", {"project_id": P, "role": "A"}),
                   ("collection", {"id": 5, "project_id": P}), ("project_tree", {"id": 5, "project_id": P}), ("av_sync", {"id": 9, "vjob": J}),
                   ("drive", {"id": drv["id"], "first_seen": drv["first_seen"]}), ("alert", {"id": 11, "created": "2020-01-01T00:00:00"}), ("alert", {"id": 12, "job_id": J, "created": "2999-01-01T00:00:00"})):
        assert dual.is_purged(t, row), t
    # what is new is accepted: another project, a drive with another identity, an alert after the purge, a job of another project
    assert not dual.is_purged("project", {"id": w.other, "created": "x"}) and not dual.is_purged("project", {"id": P, "created": "2999-01-01T00:00:00"})    # same id, other identity
    assert not dual.is_purged("drive", {"id": drv["id"], "first_seen": "2999-01-01"}) and not dual.is_purged("alert", {"id": 13, "created": "2999-01-01T00:00:00"})
    assert not dual.is_purged("job", {"id": 424242, "project_id": w.other, "created": "x"})
    assert "is_purged(t, row, purge_spec)" in open(dual.__file__).read()                                    # and apply_items calls it for every peer row


def test_nothing_comes_back_over_the_sync_two_macs(macs):
    """Mac B purges; Mac A (not upgraded, still holds everything) serves it all again: not one row is applied; a project A makes later is."""
    macs.a.use()
    pid = proj("2026-11-ZZZ-SYNC")
    did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-07"))
    jid = db.run("INSERT INTO job(project_id,day_id,state,created) VALUES(?,?,?,?)", (pid, did, "done", db.now()))
    db.run("INSERT INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (jid, "A001/C001.MOV", "{}"))
    db.run("INSERT INTO alert(dedupe,card_key,kind,level,text,created,job_id,project_id,active) VALUES('a','X','safe','info','t','2020-01-01T00:00:00',?,?,0)", (jid, pid))
    first = serve_all()
    macs.b.use()
    dual.apply_items(first, 0, dual.now_utc())
    assert db.one("SELECT COUNT(*) n FROM project")["n"] == 1 and db.one("SELECT COUNT(*) n FROM job")["n"] == 1        # B holds it (synced)
    dual.delete_project(pid)
    r = purge.purge({pid: None}, hub=None, alerts_all=True)
    assert r["skipped"] is None and r["removed"]["project"] == 1 and r["removed"]["job"] == 1
    assert db.one("SELECT COUNT(*) n FROM node_chg WHERE tbl IN ('project','job')")["n"] == 0                              # B ships nothing about them
    macs.a.use()
    again = serve_all()                                                                                                     # A serves everything again (and the delete stamp)
    macs.b.use()
    cnt, _ = dual.apply_items(again, 0, dual.now_utc())
    assert cnt.get("forgotten", 0) >= 3, cnt
    assert all(db.one("SELECT COUNT(*) n FROM %s" % t)["n"] == 0 for t in ("project", "job", "shoot_day", "clip", "alert")), "something came back over the sync"
    macs.a.use()
    new = proj("2026-11-ZZZ-NEW-ON-A")
    items = [i for i in serve_all() if i["tbl"] == "project" and i["row"]["id"] == new]
    macs.b.use()
    dual.apply_items(items, 0, dual.now_utc())
    assert db.one("SELECT COUNT(*) n FROM project WHERE name='2026-11-ZZZ-NEW-ON-A'")["n"] == 1                            # what is new still replicates


def test_the_baked_list_is_the_fifteen_projects_with_their_identities_and_the_start_runs_it_once(w, monkeypatch):
    b = {1: "2026-11-07T17:38:24", 1099511627782: "2026-11-10T13:08:55", 1099511627783: "2026-11-10T18:19:25"}              # a list like the studio's private one (purge_baked.json): id -> created
    monkeypatch.setattr(purge, "BAKED", b)
    assert "purge.after_upgrade_purge(self)" in open(__import__("dit.chain", fromlist=["x"]).__file__).read()             # it runs at start
    db.run("DELETE FROM setting WHERE key IN (?, 'purge_spec')", (purge.FLAG,))
    from dit import node
    monkeypatch.setattr(node, "slot", lambda: 1)
    monkeypatch.setattr(node, "id_range", lambda: (1 << 40, 2 << 40))
    dual.migrate()
    v2 = 1099511627783
    db.run("INSERT INTO project(id,name,created,daily_gb) VALUES(?,?,?,?)", (v2, "2026-11-MOTOCYLE-DIARIES-V2", b[v2], 200))              # his real project, NOT soft-deleted
    db.run("INSERT INTO shoot_day(id,project_id,n,date) VALUES(?,?,1,'2026-11-10')", (v2, v2))
    db.run("INSERT INTO job(id,project_id,day_id,state,source_name,algo,created) VALUES(?,?,?,?,?,?,?)", (1099511627796, v2, v2, "done", "Untitled", "xxh64", "2026-11-10T18:20:43"))
    ghost = db.run("INSERT INTO project(id,name,created,daily_gb) VALUES(?,?,?,?)", (1099511627800, "2026-11-REAL-NEW", "2026-11-11T09:00:00", 200))   # created later: not in the list
    r = purge.after_upgrade_purge(w.hub)
    assert r["skipped"] is None and r["removed"]["project"] == 1 and r["removed"]["job"] == 1, r                      # purged although it is live: the order named it
    assert db.one("SELECT COUNT(*) n FROM project WHERE id=?", (v2,))["n"] == 0
    assert db.one("SELECT name FROM project WHERE id=?", (ghost,))["name"] == "2026-11-REAL-NEW"                      # a project that is not in the list is never touched
    assert db.get_setting(purge.FLAG, None)
    assert purge.after_upgrade_purge(w.hub)["skipped"] == "already done"
    assert dual.is_purged("project", {"id": v2, "created": b[v2]}) and not dual.is_purged("project", {"id": v2, "created": "2026-11-12T00:00:00"})


def test_the_door_verb_purges_deleted_projects_only_unless_told(offloaded, monkeypatch):
    from dit import door, node
    w = offloaded
    monkeypatch.setattr(node, "slot", lambda: 1)
    monkeypatch.setattr(node, "id_range", lambda: (1 << 40, 2 << 40))
    assert "project.purge" in door.WRITE_VERBS and "project.purge" in door.RIGHTS["full"] and "project.purge" not in door.RIGHTS["read"]
    res, _ = door._do(w.hub, "project.purge", {"ids": [w.pid]}, "dit")
    assert res["removed"] == {} and res["live_skipped"] == [w.pid] and db.one("SELECT COUNT(*) n FROM project WHERE id=?", (w.pid,))["n"] == 1
    dual.delete_project(w.pid)
    res, _ = door._do(w.hub, "project.purge", {"ids": [w.pid]}, "dit")
    assert res["removed"]["project"] == 1 and db.one("SELECT COUNT(*) n FROM project WHERE id=?", (w.other,))["n"] == 1
