"""Reddit-research folds: verification method on reports + change alert, first-frame decode flag, clip-number gaps / expected cards, cleared-to-format record."""
import json
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import db, projects, expect, door, reports2


def test_gap_detection_and_expected_cards(w):
    pid = new_project(w)
    day = projects.add_day(pid, None, "")
    expect.set_("day", day, {"cards": "A01, A02"})
    assert expect.get("day", day) == {"cards": ["A01", "A02"]}
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,camera_id,card_label) VALUES(?,?,?,?,?,?)", (pid, day, "done", db.now(), w.cams["Cam A"], "A01"))
    for n in ("C0001.MP4", "C0002.MP4", "C0005.MP4", "C0001M01.XML"):
        db.run("INSERT INTO job_file(job_id,rel,size) VALUES(?,?,1)", (jid, "PRIVATE/M4ROOT/CLIP/" + n))
    g = expect.gaps(jid)
    assert any("No clips C0003 to C0004" in x for x in g), g
    assert any("expected cards not offloaded yet today: A02" in x for x in g)


def test_method_text_clearance_and_decode_flag(w):
    pid = new_project(w)
    assert "XXH64 checksum" in reports2.method_text("xxh64", 1) and "DIFFERED" in reports2.method_text("xxh64", 0)
    drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    name = card(w, "CAMA_A001")
    projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name="CAMA_A001")
    plug(w, name)
    wait_for(lambda: db.one("SELECT 1 FROM job WHERE state='done'"), 240, what="job")
    jid = db.one("SELECT id FROM job")["id"]
    assert db.get_setting("last_verify_method") == "xxh64+readback+source"
    rec = json.loads(db.one("SELECT meta_json FROM clip WHERE meta_json LIKE '%decode_ok%' LIMIT 1")["meta_json"])
    assert rec["decode_ok"] is True
    assert "Verification method" in dict(reports2.summary(jid, reports2._clip_info(jid)[2], ["A", "B"])["kv"])
    # a changed method raises an alert
    db.set_setting("source_verify", False)
    from dit import chain
    db.set_setting("last_verify_method", "xxh64+readback+source")
    w.hub._settle(jid, db.one("SELECT * FROM job WHERE id=?", (jid,)), None, {}, 1)
    assert db.one("SELECT 1 FROM alert WHERE kind='verify_method_changed'")
    # cleared-to-format: an agent can never sign (a person signs in the page); the door answers 409 and writes nothing
    import pytest
    with pytest.raises(door.Denied) as e:
        door._do(w.hub, "card.clearance", {"job_id": jid, "signed_by": ["Ayse", "Bora"]})
    assert e.value.code == 409 and not db.q("SELECT 1 FROM format_clear") and not db.q("SELECT 1 FROM card_clearance")
    assert door.WRITE_VERBS["card.clearance"] == 1 and "card.clearance" not in door.RIGHTS["read"]
