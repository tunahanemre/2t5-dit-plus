"""First real offload, Items 2-6 of the fix pass.
Fake volumes are plain directories (see tests/test_drive_ask_once.py); no disk image, no real volume."""
import os
import pytest
from conftest import new_project
from dit import api, choice, config, db, notify, projects
from test_drive_ask_once import ask, _vol, _plug  # noqa: F401  (ask is a fixture)


# ---- 2. a refusal that has a confirm flag has a way to confirm ----
def test_card_layout_refusal_names_its_second_step_and_the_second_step_works(ask):
    w = ask
    m = _vol(w, "SOUND_REC", dirs=["PRIVATE/M4ROOT/CLIP"], uuid="U-SR", serial="SR1", cap=64 * 10**9)
    v = _plug(w, m)
    key = v["drive_key"]
    with pytest.raises(choice.NeedsConfirm) as ei:
        w.hub.choose_drive(key, "target")
    e = ei.value
    assert e.flag == "confirm_card_layout" and e.label == "Use it as a backup drive anyway" and "has a folder layout like a" in str(e) and "confirm_card_layout" not in str(e)
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL)), "nothing written by the refusal"
    r = w.hub.choose_drive(key, "target", confirm_card_layout=True)             # the page's button resends with the flag
    assert r["role"] == "target" and os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))


def test_server_answers_a_confirmable_refusal_with_the_flag_and_label():
    import inspect, importlib.util, pathlib
    src = (pathlib.Path(__file__).resolve().parent.parent / "server.py").read_text()
    assert '"confirm": e.flag, "confirm_label": e.label' in src
    js = (pathlib.Path(__file__).resolve().parent.parent / "ui" / "drives.js").read_text()
    assert "data-dvt-confirm" in js and "confirm_leave_off_limits" in js and "confirm(" not in js.replace("confirmLabel", "").replace("pconf", "")      # in-page buttons, no native dialog


# ---- 3. any role, any time ----
def test_off_limits_to_backup_is_one_confirmed_step_not_a_dead_end(ask):
    w = ask
    db.run("INSERT INTO drive_choice(drive_key,role,name,serial,volume_uuid,size,fs,family,source,chosen_at,last_seen) VALUES('k-off1','off_limits','2T5-X1',NULL,'U-OFF1',0,NULL,NULL,'user',?,NULL)", (db.now(),))
    choice.refresh_registry()
    with pytest.raises(choice.NeedsConfirm) as ei:
        w.hub._rechoose("k-off1", "target")
    assert ei.value.flag == "confirm_leave_off_limits"
    assert db.one("SELECT role FROM drive_choice WHERE drive_key='k-off1'")["role"] == "off_limits"
    r = w.hub._rechoose("k-off1", "target", confirm_leave_off_limits=True)
    assert r["ok"] and db.one("SELECT role FROM drive_choice WHERE drive_key='k-off1'")["role"] == "target"


def test_a_drive_with_only_an_old_drive_table_row_can_get_a_role_unplugged(ask):
    w = ask
    did = db.run("INSERT INTO drive(name,hw_serial,volume_uuid,capacity,first_seen) VALUES('OLD-SEAGATE','HWSER123456','U-OLD',4000000000000,?)", (db.now(),))
    r = w.hub._rechoose("d:%d" % did, "ignore")
    assert r["ok"] and db.one("SELECT role FROM drive_choice WHERE volume_uuid='U-OLD'")["role"] == "ignore"
    r = w.hub._rechoose("d:%d" % did, "target")                                   # and back again, any time
    assert db.one("SELECT role FROM drive_choice WHERE volume_uuid='U-OLD'")["role"] == "target"
    from dit import alldrives
    lst = {d["name"]: d for d in alldrives.listing(w.hub)["drives"]}
    assert lst["OLD-SEAGATE"]["role"] == "backup" and lst["OLD-SEAGATE"]["can_change_role"] is True


def test_moving_a_drive_between_copy_a_and_b_and_clearing_a_slot(ask):
    w = ask
    a = db.run("INSERT INTO drive(name,volume_uuid,first_seen) VALUES('DRV-1','U-D1',?)", (db.now(),))
    projects.assign_drive(a, w.pid, "A")
    projects.assign_drive(a, w.pid, "B")                                            # used to be refused: "already Copy A of this project"
    roles = {r["role"] for r in db.q("SELECT role FROM drive_assign WHERE project_id=?", (w.pid,))}
    assert roles == {"B"}
    assert projects.unassign_drive(w.pid, "B") == "DRV-1"
    assert db.q("SELECT * FROM drive_assign WHERE project_id=?", (w.pid,)) == []
    with pytest.raises(projects.Refused, match="no drive"):
        projects.unassign_drive(w.pid, "B")


def test_assigning_a_drive_of_another_project_offers_force(ask):
    w = ask
    a = db.run("INSERT INTO drive(name,volume_uuid,first_seen) VALUES('DRV-2','U-D2',?)", (db.now(),))
    other = projects.create_project("2026-11-OTHER-TEST", "T")
    projects.assign_drive(a, other, "A")
    with pytest.raises(projects.RefusedForce):
        projects.assign_drive(a, w.pid, "A")
    projects.assign_drive(a, w.pid, "A", force=True)


# ---- 4. no suggestion unless camera media ----
def test_only_camera_media_is_ever_suggested(ask):
    for name, cap in (("STUDIO-SYS-03", 4 * 10**12), ("STUDIO-SYS-04", 2 * 10**12), ("STUDIO-ARCHIVE-A", 8 * 10**12), ("BIGDRIVE", 4 * 10**12), ("TINY", 32 * 10**9)):
        v = {"name": name, "volume_name": name, "mount": "/nonexistent/" + name, "capacity": cap}
        for kind in ("unclassified", "drive"):
            assert choice.suggest(v, kind, None) == (None, ""), (name, kind)
    sug, why = choice.suggest({"name": "CARD_A", "volume_name": "CARD_A", "mount": "/nonexistent/CARD_A", "capacity": 64 * 10**9, "family": "Sony"}, "card", None)
    assert sug == "card" and "camera card layout" in why


def test_a_plain_drive_raises_no_alert_and_no_notification_but_camera_media_does(ask):
    w = ask
    m = _vol(w, "PLAIN_DRIVE", uuid="U-PL", serial="PL123456", cap=2 * 10**12, dirs=["Stuff"])
    v = _plug(w, m)
    assert v["kind"] == "needs_choice" and v["suggestion"] is None
    assert not [a for a in api.state(w.hub)["alerts"] if a["kind"] == "new_drive"] and not w.notes
    it = [p for p in w.hub.pending_drives() if p["name"] == "PLAIN_DRIVE"][0]
    assert it["suggestion"] is None and not it["why"]
    m2 = _vol(w, "CARD_NEW", dirs=["PRIVATE/M4ROOT/CLIP"], uuid="U-CN", serial="CN123456")
    v2 = _plug(w, m2)
    assert v2["suggestion"] == "card" and [a for a in api.state(w.hub)["alerts"] if a["kind"] == "new_drive"] and w.notes


# ---- 5. stale alerts clear themselves ----
def test_alerts_whose_condition_no_longer_holds_clear_themselves(ask):
    w = ask
    notify.alert("no_project", "A card (Untitled) was plugged in but no project is active.", card_key="Untitled", level="warn", dedupe="noproj:Untitled")
    notify.alert("card_waiting_drive", "Untitled is waiting for a backup drive.", card_key="Untitled", level="warn", dedupe="cardnodrive:x")
    notify.alert("card_waiting", "Untitled is a remembered card.", card_key="Untitled", level="info", dedupe="cardwait:x")
    notify.alert("ro_failed", "Could not make Untitled read-only.", card_key="Untitled", level="info", dedupe="rofail:Untitled")
    assert {a["kind"] for a in api.state(w.hub)["alerts"]} >= {"no_project", "card_waiting_drive"}
    n = w.hub.sweep_stale_alerts()                                                  # a project is active and no such card is plugged in
    assert n == 4
    assert not [a for a in api.state(w.hub)["alerts"] if a["kind"] in ("no_project", "card_waiting_drive", "card_waiting", "ro_failed")]


def test_an_alert_that_still_holds_stays(ask):
    w = ask
    m = _vol(w, "CARD_Z", dirs=["DCIM/100CANON"], uuid="U-Z", serial="SZ")
    v = _plug(w, m)
    v["kind"] = "card"; v["no_target"] = True; v["awaiting_copy"] = True
    notify.alert("card_waiting_drive", "CARD_Z is waiting for a backup drive.", card_key="CARD_Z", level="warn", dedupe="cardnodrive:z")
    live = lambda: db.one("SELECT active FROM alert WHERE dedupe='cardnodrive:z'")["active"]
    w.hub.sweep_stale_alerts()
    assert live() == 1, "the card still waits for a drive: the alert stays"
    v.pop("no_target")
    w.hub.sweep_stale_alerts()
    assert live() == 0


# ---- 6. Ignore / Off limits drives are never offered in Copy A / B ----
def test_an_ignored_drive_with_an_old_drive_row_is_not_a_backup_choice(ask):
    w = ask
    m = _vol(w, "STUDIO-SYS-04-LIKE", uuid="U-W4", serial="W4SER123", cap=2 * 10**12)
    v = _plug(w, m)
    key = v["drive_key"]
    did = db.run("INSERT INTO drive(name,hw_serial,volume_uuid,capacity,sentinel_id,first_seen) VALUES('STUDIO-SYS-04-LIKE','W4SER123','U-W4',2000000000000,'tok',?)", (db.now(),))
    w.hub.choose_drive(key, "ignore")
    w.hub.vols[m].update(kind="drive", drive_id=did)
    w.hub.vols[m].pop("drive_key", None)                                            # the plugged volume carries a drive row but no key (the live case)
    from dit import alldrives
    d = [x for x in alldrives.listing(w.hub)["drives"] if x["name"] == "STUDIO-SYS-04-LIKE"]
    assert len(d) == 1 and d[0]["role"] == "ignore" and d[0]["selectable_as_target"] is False
    with pytest.raises(projects.Refused, match="Drives tab"):
        projects.assign_drive(did, w.pid, "A")
