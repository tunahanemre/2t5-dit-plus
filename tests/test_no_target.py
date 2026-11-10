"""A card must NEVER look copied when nothing was copied (fix/no-target-no-copied, 2026-11-10).

The maintainer, with a screenshot of "Copied cards" listing "Untitled": "it looks copied but it didnt start because there was no backup drives selected".
Root cause: Clips' "Copied cards" list (browserapi.cards) listed every non-hidden job whatever its state, and the card tile said "Copied, identity needs you" for any unresolved identity.
A job for a card with no backup drive was made and parked as 'waiting'. Now:
  * Start (and the automatic start) is REFUSED while no backup drive is chosen and connected; no job is made; the card waits with a plain message
  * a job with no verified copy can never be done / safe / copied (server-side guard in the job code and in the card view)
  * "Copied cards" lists only cards with at least one VERIFIED copy; the rest show their true state
  * a phantom job made earlier is repaired by the app's own logic, idempotently
Sandbox only; the fake cards and drives are disk images."""
import json, os
import pytest
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import api, browserapi, db, projects, truth
from test_scenarios import reg, fin, dest


def _held(w):
    return next((v for v in w.hub.vols.values() if v.get("kind") == "card" and v.get("no_target")), None)


def _plug_without_drives(w, name="CAMA_A001"):
    new_project(w)
    db.set_setting("card_start", "auto")
    n = card(w, name); reg(w, n)
    mp = plug(w, n)
    v = wait_for(lambda: _held(w), 40, what="the card held for the lack of a backup drive")
    return mp, v


def test_start_without_a_backup_drive_is_refused_and_no_job_is_made(w):
    mp, v = _plug_without_drives(w)
    assert db.q("SELECT id FROM job") == [], "no backup drive chosen: NO job is created, not even a waiting one"
    v["drive_key"] = "ktestkey0000001"                                  # the key the popup would have given it
    with pytest.raises(ValueError, match="No backup drive selected"):
        w.hub.copy_card("ktestkey0000001")                              # the Start button
    assert db.q("SELECT id FROM job") == [] and db.q("SELECT * FROM job_dest") == []
    assert v.get("awaiting_copy") and v.get("no_target"), "the card keeps waiting and says why"
    st = [c for c in api.state(w.hub)["cards"] if c["type"] == "card"][0]
    assert st["state"] == "waiting_copy" and st["copied"] is False and st["label"] == "Waiting: no backup drive selected" and st["backup_ready"] is False
    assert not st.get("identity") and not st.get("can_resolve"), "no 'Copied, identity needs you' for a card that was never copied"


def test_choosing_a_drive_for_the_project_releases_the_card_and_it_starts_by_itself_when_card_start_is_auto(w):
    mp, v = _plug_without_drives(w)
    a = drive(w, "DRV_A", "A")                                          # the drive is chosen for Copy A (the call the chooser uses)
    w.hub.reconcile_jobs()                                              # POST /api/drive/assign does this
    j = fin(w, ("done", "one_copy", "failed"))
    assert j["state"] == "one_copy" and dest(j["id"], "A")["state"] == "complete"
    assert truth.is_copied(j["id"]) is True


def test_with_card_start_ask_choosing_a_drive_starts_nothing_until_start(w):
    mp, v = _plug_without_drives(w)
    db.set_setting("card_start", "ask")                                 # the existing setting: shown plainly in the panel
    drive(w, "DRV_A", "A"); w.hub.reconcile_jobs()
    import time; time.sleep(3)
    assert db.q("SELECT id FROM job") == [] and v.get("awaiting_copy") and not v.get("no_target")
    v["drive_key"] = "ktestkey0000002"
    c = [c for c in api.state(w.hub)["cards"] if c["type"] == "card"][0]
    assert c["backup_ready"] is True and c["no_target"] is False
    w.hub.copy_card("ktestkey0000002")                                  # now Start is allowed
    j = fin(w, ("done", "one_copy", "failed"))
    assert truth.is_copied(j["id"])


def _job(w, state, reason=None):
    pid = w.pid
    day = db.one("SELECT id FROM shoot_day WHERE project_id=?", (pid,))
    did = day["id"] if day else projects_day(w)
    return db.run("INSERT INTO job(project_id,day_id,state,reason,source_path,source_uuid,source_name,algo,created,total_files,total_bytes,identity,identity_reason) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (pid, did, state, reason, "/Volumes/Untitled", "UU-1", "Untitled", "xxh64", db.now(), 0, 0, "unresolved", "no registered card"))


def projects_day(w):
    return w.hub.active_day(w.hub.active_project())["id"]


def test_a_job_with_no_destination_can_never_be_done_safe_or_copied(w):
    new_project(w)
    jid = _job(w, "queued")
    w.hub._settle(jid, db.one("SELECT * FROM job WHERE id=?", (jid,)), None, {})          # the settle step of a job whose destinations never existed
    j = db.one("SELECT * FROM job WHERE id=?", (jid,))
    assert j["state"] == "failed" and j["unsafe"] == 1 and j["finished"] is None
    # even a forced 'done' row with a 'complete' destination that verified nothing is not copied and not safe in the card view
    db.run("INSERT INTO job_dest(job_id,role,state,verified_files) VALUES(?,?,?,?)", (jid, "A", "complete", 0))
    db.run("UPDATE job SET state='done', unsafe=0 WHERE id=?", (jid,))
    v = api.job_card(w.hub, db.one("SELECT * FROM job WHERE id=?", (jid,)))
    assert v["copied"] is False and v["safe"] is False and v["state"] == "failed" and "Verified" not in v["label"], v


def test_copied_cards_hold_only_cards_with_a_verified_copy(w):
    new_project(w)
    waiting = _job(w, "waiting", "no backup drive connected: Copy A is not assigned to this project")
    queued = _job(w, "queued")
    good = _job(w, "done")
    db.run("INSERT INTO job_file(job_id,rel,size,mtime_ns) VALUES(?,?,?,?)", (good, "DCIM/a.mp4", 10, 1))
    db.run("INSERT INTO job_dest(job_id,role,state,verified_files) VALUES(?,?,?,?)", (good, "A", "complete", 1))
    db.run("INSERT INTO job_file_dest(job_id,rel,role,state) VALUES(?,?,?,?)", (good, "DCIM/a.mp4", "A", "verified"))
    unverified = _job(w, "done")                                         # a 'complete' copy whose files are not verified in the ledger
    db.run("INSERT INTO job_dest(job_id,role,state,verified_files) VALUES(?,?,?,?)", (unverified, "A", "complete", 1))
    db.run("INSERT INTO job_file_dest(job_id,rel,role,state) VALUES(?,?,?,?)", (unverified, "x.mp4", "A", "pending"))
    r = browserapi.cards()
    assert [c["job_id"] for c in r["cards"]] == [good] and all(c["copied"] for c in r["cards"])
    nc = {c["job_id"]: c for c in r["not_copied"]}
    assert set(nc) == {waiting, queued, unverified}
    assert nc[waiting]["status"] == "Waiting: no backup drive" and nc[queued]["status"] == "Not started"
    assert nc[unverified]["status"].startswith("Failed"), nc[unverified]["status"]


def test_the_repair_of_a_phantom_job_is_idempotent_and_leaves_a_real_offload_alone(w):
    new_project(w)
    phantom = _job(w, "waiting", "no backup drive connected: Copy A is not assigned to this project; Copy B is not assigned to this project")
    db.run("INSERT INTO job_dest(job_id,role,state,reason) VALUES(?,?,?,?)", (phantom, "A", "missing", "Copy A is not assigned to this project"))
    real = _job(w, "waiting", "no backup drive connected: Copy A is not assigned to this project")      # same words, but it holds a planned file: a real offload, never cancelled
    db.run("INSERT INTO job_file(job_id,rel,size,mtime_ns) VALUES(?,?,?,?)", (real, "a.mp4", 1, 1))
    db.run("UPDATE job SET total_files=1 WHERE id=?", (real,))
    assert w.hub.repair_phantom_jobs() == 1
    p = db.one("SELECT * FROM job WHERE id=?", (phantom,))
    assert p["state"] == "cancelled" and "no backup drive was selected" in p["reason"]
    assert db.one("SELECT state FROM job WHERE id=?", (real,))["state"] == "waiting"
    assert w.hub.repair_phantom_jobs() == 0 and w.hub.repair_phantom_jobs() == 0               # idempotent
    assert [x["state"] for x in db.q("SELECT state FROM job WHERE id=?", (phantom,))] == ["cancelled"]
    rj = api.state(w.hub)["recent_jobs"]
    assert real in [x["job_id"] for x in rj]                                                  # the real offload is still listed


def test_the_waiting_alert_is_amber_and_never_says_nothing_was_copied_twice(w):
    mp, v = _plug_without_drives(w)
    assert not [a for a in db.q("SELECT * FROM alert WHERE kind='no_drive'")], "no job, so no job alert: the panel carries the one message"
    a = db.one("SELECT * FROM alert WHERE kind='card_waiting_drive' AND active=1")
    assert a and a["level"] == "warn" and "waiting for a backup drive" in a["text"].lower()


def test_a_card_waiting_with_no_job_is_listed_under_not_copied_yet_with_its_true_state(w):
    """Live check 2026-11-10: after the repair cancelled the phantom job the Clips list showed nothing for the waiting card. It must list it, from the hub, with no job."""
    import server
    mp, v = _plug_without_drives(w)
    assert db.q("SELECT id FROM job") == []
    rows = browserapi.live_waiting_cards(w.hub)
    assert [(r["name"], r["job_id"], r["status"], r["copied"]) for r in rows] == [("CAMA_A001", None, "Waiting: no backup drive", False)]
    assert rows[0]["project"] == w.hub.active_project()["name"]
    assert browserapi.live_waiting_cards(w.hub, project=w.pid + 999) == []                # another project's list does not show it
    assert "live_waiting_cards" in open(server.__file__).read()                           # the route adds it to not_copied
    assert browserapi.cards()["cards"] == []                                              # and it is never under "Copied cards"


def _statuses(w):
    return [(r["name"], r["job_id"], r["status"], r["copied"]) for r in browserapi.live_waiting_cards(w.hub)]


def test_the_waiting_card_is_listed_with_NO_project_and_says_no_project_picked(w):
    """2026-11-10 follow-up: live_waiting_cards returned nothing when no project was active (the mini). A plugged card without a job is always listed; the first blocker is the project."""
    import server
    assert w.hub.active_project() is None
    n = card(w, "CAMA_A001")
    plug(w, n)
    wait_for(lambda: any(v.get("kind") == "card" for v in w.hub.vols.values()), 40, what="the card is seen")
    assert db.q("SELECT id FROM job") == []
    assert _statuses(w) == [("CAMA_A001", None, "Waiting: no project picked", False)]
    r = browserapi.live_waiting_cards(w.hub)[0]
    assert r["project"] == "" and r["project_id"] is None
    assert browserapi.live_waiting_cards(w.hub, project=12345)[0]["name"] == "CAMA_A001"        # a project filter does not hide it while no project exists
    assert "live_waiting_cards" in open(server.__file__).read() and browserapi.cards()["cards"] == []


def test_the_three_blockers_in_order_no_project_then_no_drive_then_press_start(w):
    n = card(w, "CAMA_A001")
    plug(w, n)
    wait_for(lambda: any(v.get("kind") == "card" for v in w.hub.vols.values()), 40, what="the card is seen")
    assert _statuses(w)[0][2] == "Waiting: no project picked"                                    # 1. no project
    new_project(w)
    db.set_setting("card_start", "ask")
    v = next(v for v in w.hub.vols.values() if v.get("kind") == "card")
    w.hub._on_card(v, True, True)                                                                   # the project is picked: the page re-offers the card
    wait_for(lambda: _held(w), 20, what="held for the lack of a drive")
    assert _statuses(w)[0][2] == "Waiting: no backup drive"                                      # 2. a project, no backup drive
    drive(w, "DRV_A", "A"); w.hub.reconcile_jobs()                                                  # card_start ask: the drive is chosen, nothing starts by itself
    wait_for(lambda: not _held(w) and next(x for x in w.hub.vols.values() if x.get("kind") == "card").get("awaiting_copy"), 20, what="released and waiting for Start")
    assert db.q("SELECT id FROM job") == []
    assert _statuses(w)[0][2] == "Not started: press Start"                                      # 3. everything ready, waiting for the click
    assert all(r[3] is False and r[1] is None for r in _statuses(w))
