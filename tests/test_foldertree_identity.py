"""'Do not get mixed by folder names' (the maintainer, 2026-11-09; spec v2 section 4a): a card's identity, camera and roll come from the card itself (volume UUID, serial, the camera's own file metadata),
never from folder or volume names on a card or a drive. The five tests of the spec, on sandbox disk images."""
import json, os, sys, time
import pytest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from conftest import new_project, drive, card, plug
from helpers import wait_for, tree_hash, fill_sony_card
from dit import db, foldertree as ft, projects, volumes, chain

CAMS = (("Cam A", "Sony", "ILME-FX6", "4201234", "Ayse"), ("Cam B", "Sony", "ILME-FX6", "4209999", "Bora"))


def setup_world(w, cams=CAMS):
    db.set_setting("default_folder_template", "2T5")
    new_project(w, cams)
    return drive(w, "DRV_A", "A"), drive(w, "DRV_B", "B")


def jobs():
    return db.q("SELECT * FROM job ORDER BY id")


def finish(n, timeout=420):
    """A card's job reaches a settled state. The bound is only a hang detector: a job of two tiny clips takes seconds, but when the whole suite (or a render) has the Mac busy, the copy threads are
    starved for minutes, and a 120 s bound failed this test in a full run while it passed alone. The failure message says what the jobs were doing."""
    try:
        return wait_for(lambda: (jobs()[n - 1] if len(jobs()) >= n and jobs()[n - 1]["state"] in ("done", "one_copy", "attention", "failed", "blocked", "waiting") else None), timeout, what="job %d" % n)
    except AssertionError as e:
        raise AssertionError("%s; jobs now: %s" % (e, [(j["id"], j["state"], j.get("source_name")) for j in jobs()]))


def rel(j, role="A"):
    return db.one("SELECT rel_dir FROM job_dest WHERE job_id=? AND role=?", (j["id"], role))["rel_dir"]


# (a) two cards with IDENTICAL folder trees and file names, different volumes: two rolls, two folders, never merged
def test_a_two_cards_with_identical_folder_trees_are_two_rolls(w):
    a, b = setup_world(w)
    for i, name in enumerate(("CARD_ONE", "CARD_TWO"), 1):
        card(w, name, serial="4201234", clips=2, seed=7)                              # same camera, same file names, same sizes, same bytes
        plug(w, name)
        finish(i)
    j1, j2 = jobs()
    assert j1["source_uuid"] != j2["source_uuid"] and j1["card_id"] != j2["card_id"]
    assert rel(j1) != rel(j2) and rel(j1).endswith("R01") and rel(j2).endswith("R02")
    for mp in (a, b):
        assert os.path.isdir(os.path.join(mp, rel(j1))) and os.path.isdir(os.path.join(mp, rel(j2)))
    assert json.loads(j1["card_json"])["volume_uuid"] == j1["source_uuid"] and json.loads(j2["card_json"])["volume_uuid"] == j2["source_uuid"]


# (b) a reformatted card: same name, same reader serial (none here), NEW volume UUID -> a new card and a new roll, never the old folder
def test_b_a_reformatted_card_with_the_same_name_is_a_new_card_and_a_new_roll(w):
    a, b = setup_world(w)
    card(w, "CAMA_A001", serial="4201234", clips=2, seed=1)
    mp = plug(w, "CAMA_A001")
    j1 = finish(1)
    uuid1 = j1["source_uuid"]
    w.imgs.detach("CAMA_A001")
    time.sleep(1.5)
    os.remove(os.path.join(w.imgs.root, "CAMA_A001.dmg"))                           # formatted again: the same name, a new volume
    card(w, "CAMA_A001", serial="4201234", clips=2, seed=2)
    plug(w, "CAMA_A001")
    j2 = finish(2)
    assert j2["source_uuid"] != uuid1 and j2["id"] != j1["id"] and j2["card_id"] != j1["card_id"]
    assert rel(j2).endswith("R02") and rel(j2) != rel(j1)
    assert len(jobs()) == 2


# (c) a drive folder that already has the roll folder's name is not adopted (also in the e2e file; here with files inside)
def test_c_a_drive_folder_with_the_roll_name_is_not_adopted(w):
    a, b = setup_world(w)
    p = "2026-11-TEST-DIT"
    want = "%s/00-ASSETs/00-VIDEOs/%s/%s" % (p, ft.day_dir(1, time.strftime("%Y-%m-%d")), ft.roll_dir(1, "RV", "CAMA", 1))
    for mp in (a, b):
        os.makedirs(os.path.join(mp, want))
        open(os.path.join(mp, want, "C0001.MP4"), "wb").write(b"someone else's clip")
    card(w, "CAMA_A001", serial="4201234", clips=2)
    plug(w, "CAMA_A001")
    j = finish(1)
    assert j["state"] == "done" and rel(j) == want + "-2" == rel(j, "B")
    for mp in (a, b):
        assert open(os.path.join(mp, want, "C0001.MP4"), "rb").read() == b"someone else's clip" and os.listdir(os.path.join(mp, want)) == ["C0001.MP4"]
    assert any(x["kind"] == "folder_suffix" for x in db.q("SELECT kind FROM alert"))


# (d) the same two cards, offloaded in either order: the same camera and roll by serial
@pytest.mark.parametrize("order", [("A", "B"), ("B", "A")])
def test_d_camera_and_roll_follow_the_serial_not_the_order(w, order):
    a, b = setup_world(w)
    serial = {"A": "4201234", "B": "4209999"}
    for i, k in enumerate(order, 1):
        card(w, "CARD_" + k, serial=serial[k], clips=2, seed=3)
        plug(w, "CARD_" + k)
        finish(i)
    got = {("A" if "CAMA" in rel(j) else "B"): (j["cam_slug"], j["roll_no"]) for j in jobs()}
    assert got == {"A": ("CAMA", 1), "B": ("CAMB", 1)}
    assert {j["source_name"]: ("A" if j["cam_slug"] == "CAMA" else "B") for j in jobs()} == {"CARD_A": "A", "CARD_B": "B"}


# (e) no UUID, no serial: a label alone does not decide; the card asks (_UNRESOLVED) instead of silently taking the registered camera
def test_e_a_label_alone_never_resolves_a_card(w, monkeypatch):
    a, b = setup_world(w)
    projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name="EOS_DIGITAL")        # registered by hand with a label only
    real = volumes.probe
    def blind(mount):
        v = real(mount)
        if v and os.path.basename(mount).startswith("EOS_DIGITAL"):
            v["volume_uuid"], v["hw_serial"] = None, None
        return v
    monkeypatch.setattr(volumes, "probe", blind)
    card(w, "EOS_DIGITAL", serial="0000000", clips=2)                                        # the files name no camera of this project
    plug(w, "EOS_DIGITAL")
    j = wait_for(lambda: jobs()[0] if jobs() and jobs()[0]["state"] != "queued" else None, 120, what="job")
    assert j["identity"] == "unresolved", j["identity_reason"]
    assert "a name alone is not proof" in (j["identity_reason"] or "") and "A01" in j["identity_reason"]
    assert "/_UNRESOLVED/" in rel(j)


def test_e2_a_job_is_never_rematched_to_a_card_by_name_alone(w):
    setup_world(w)
    db.run("INSERT INTO job(project_id,day_id,state,source_path,source_name,source_serial,created,algo) VALUES(?,?,?,?,?,?,?,?)",
           (w.pid, db.one("SELECT id FROM shoot_day LIMIT 1")["id"] if db.one("SELECT id FROM shoot_day LIMIT 1") else 1, "paused", "/nowhere", "NO NAME", None, db.now(), "xxh64"))
    v = {"name": "NO NAME", "volume_uuid": None, "hw_serial": None, "mount": "/nowhere"}
    assert w.hub.find_job_for(v) is None                                                       # no UUID and no serial on either side: not the same card
    db.run("UPDATE job SET source_serial='S1'")
    assert w.hub.find_job_for({"name": "NO NAME", "volume_uuid": None, "hw_serial": "S1", "mount": "/nowhere"})["source_serial"] == "S1"        # name + a real serial still is


def test_e3_roster_tiers_reader_serial_cannot_override_a_different_uuid(w):
    setup_world(w)
    cid = db.run("INSERT INTO card(project_id,camera_id,card_label,serial,volume_uuid,volume_name,created) VALUES(?,?,?,?,?,?,?)",
                 (w.pid, w.cams["Cam A"], "A09", "READER1", "UUID-OLD", "CAM_CARD", db.now()))
    same_reader = {"name": "CAM_CARD", "volume_uuid": "UUID-NEW", "hw_serial": "READER1", "mount": "/x"}
    assert w.hub.match_roster(same_reader, w.pid) == (None, None)                              # two cards, one reader, one label: NOT one card
    same_card = {"name": "CAM_CARD", "volume_uuid": "UUID-OLD", "hw_serial": "READER1", "mount": "/x"}
    assert w.hub.match_roster(same_card, w.pid)[0]["id"] == cid
    no_uuid = {"name": "CAM_CARD", "volume_uuid": None, "hw_serial": "READER1", "mount": "/x"}
    assert w.hub.match_roster(no_uuid, w.pid)[0]["id"] == cid                                  # a real serial and the name together, no contradicting UUID: still the roster's card


def test_e4_a_label_plus_files_that_name_the_same_camera_is_accepted(w):
    a, b = setup_world(w)
    projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name="CAMA_A001")           # registered by hand with a label only
    card(w, "CAMA_A001", serial="4201234", clips=2)                                           # and its files carry Cam A's serial: the name AND the files agree
    plug(w, "CAMA_A001")
    j = finish(1)
    assert j["identity"] == "resolved" and j["card_label"] == "A01" and j["state"] == "done"
