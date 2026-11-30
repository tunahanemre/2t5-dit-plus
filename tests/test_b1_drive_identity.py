"""Review batch B1: a lookalike drive never inherits an old answer; no prompt for disk images or for an empty drive's Enter key; weak folder names do not make a card;
seeding only from drives that really were backup drives. No disk image is attached: plain directories and faked probe facts."""
import os
import pytest
from dit import choice, db, volumes
from helpers import wait_for
from test_drive_ask_once import ask, _vol, _plug, _unplug, FACTS, REMOUNTS     # noqa: F401  (fixture + helpers)

BRIDGE = "123456789012"          # a serial cheap bridges share


def test_placeholder_serials_are_not_identities():
    for s in ("123456789012", "0123456789AB", "000000000000", "AAAAAAAAAA", "12345", "", None, "345678901234"):
        assert not choice.usable_serial(s), s
    assert choice.usable_serial("WD-WX12A3456789")


def test_shared_bridge_serial_stranger_does_not_take_a_card_answer(ask):
    w = ask
    m = _vol(w, "Untitled", dirs=["PRIVATE/M4ROOT/CLIP"], uuid="AAAA", serial=BRIDGE)
    key = _plug(w, m)["drive_key"]
    w.hub.choose_drive(key, "ignore")
    _unplug(w, m)
    # a real card with the same bridge serial and a similar label: still asked, not "ignored"
    m2 = _vol(w, "Untitled 1", dirs=["PRIVATE/M4ROOT/CLIP"], uuid="BBBB", serial=BRIDGE)
    v = _plug(w, m2)
    assert v["kind"] == "needs_choice" and v["suggestion"] == "card"


def test_remembered_card_is_not_applied_to_a_big_archive_with_the_same_serial(ask):
    w = ask
    m = _vol(w, "Untitled", dirs=["PRIVATE/M4ROOT/CLIP"], uuid="AAAA", serial="REAL-SERIAL-77")
    key = _plug(w, m)["drive_key"]
    w.hub.choose_drive(key, "card"); wait_for(lambda: REMOUNTS, 20, what="remount")
    _unplug(w, m)
    m2 = _vol(w, "Untitled 1", dirs=["Photos", "Weddings"], uuid="BBBB", serial="REAL-SERIAL-77", cap=4 * 10**12)
    n = len(REMOUNTS)
    v = _plug(w, m2)
    assert v["kind"] == "needs_choice" and len(REMOUNTS) == n


def test_card_reformatted_in_camera_is_still_the_remembered_card(ask):
    w = ask
    m = _vol(w, "NO NAME", dirs=["PRIVATE/M4ROOT/CLIP"], uuid="AAAA", serial="REAL-SERIAL-88")
    key = _plug(w, m)["drive_key"]
    choice.remember(FACTS[m], "card")
    _unplug(w, m)
    m2 = _vol(w, "NO NAME 1", uuid="CCCC", serial="REAL-SERIAL-88")        # empty, same size, new UUID
    row = choice.find(FACTS[m2])
    assert row and row["drive_key"] == key


def test_ignored_drive_does_not_hide_a_card_layout(ask):
    w = ask
    m = _vol(w, "Stick", dirs=["Docs"], uuid="AAAA", serial="REAL-SERIAL-99")
    key = _plug(w, m)["drive_key"]
    w.hub.choose_drive(key, "ignore")
    _unplug(w, m)
    m2 = _vol(w, "Stick 1", dirs=["DCIM/100CANON"], uuid="BBBB", serial="REAL-SERIAL-99")
    assert _plug(w, m2)["kind"] == "needs_choice"


def test_empty_drive_has_no_default(ask):
    w = ask
    m = _vol(w, "FRESH", uuid="U-E1")
    v = _plug(w, m)
    # an empty drive has no suggestion and no explanation text (choice.suggest returns (None, "")); it shows its facts and the role buttons
    assert v["kind"] == "needs_choice" and v["suggestion"] is None and not v["sug_why"]
    assert w.hub.pending_drives()[0]["suggestion"] is None


def test_disk_images_are_ignored_by_default(ask, monkeypatch):
    w = ask
    monkeypatch.delenv("DIT_ALLOW_DISK_IMAGES", raising=False)
    m = _vol(w, "Installer", uuid="U-I1")
    v = _plug(w, m)
    assert v["kind"] == "system" and not w.notes and not w.hub.pending_drives()
    db.set_setting("allow_disk_images", True)
    try:
        _unplug(w, m)
        assert _plug(w, m)["kind"] == "needs_choice"
    finally:
        db.set_setting("allow_disk_images", False)       # the test database lives for the whole run: left on, every later format test said "This is a disk image, not a drive" (night run 2026-11-21: 120 failures)


def test_weak_folder_names_on_a_big_or_mixed_drive_are_not_a_card(tmp_path):
    big = tmp_path / "big"; (big / "DCIM" / "100CANON").mkdir(parents=True); (big / "Weddings").mkdir()
    assert volumes.camera_family(str(big), 4 * 10**12) is None
    work = tmp_path / "work"
    for d in ("Clip", "Misc", "Private"):
        (work / d).mkdir(parents=True)
    assert volumes.camera_family(str(work), 2 * 10**12) is None
    mixed = tmp_path / "mixed"; (mixed / "DCIM").mkdir(parents=True); (mixed / "Weddings").mkdir()
    assert volumes.camera_family(str(mixed), 64 * 10**9) is None
    card = tmp_path / "card"; (card / "DCIM" / "100CANON").mkdir(parents=True); (card / "MISC").mkdir()
    assert volumes.camera_family(str(card), 64 * 10**9)
    strong = tmp_path / "strong"; (strong / "PRIVATE" / "M4ROOT").mkdir(parents=True)
    assert volumes.camera_family(str(strong), 4 * 10**12)           # a Sony layout is not demoted


def test_seed_only_from_drives_really_used_as_backups(ask):
    w = ask
    db.run("DELETE FROM setting WHERE key='drive_choice_seeded'")
    db.run("DELETE FROM drive_choice")
    t = db.now()
    for n, s in (("BACKUP-1", "SENT1"), ("OLD-REGISTRATION", None), ("STUDIO-ARCHIVE-A", "SENT2")):
        db.run("INSERT INTO drive(name,hw_serial,volume_uuid,capacity,sentinel_id,first_seen,last_seen) VALUES(?,?,?,?,?,?,?)", (n, None, "U-" + n, 10**12, s, t, t))
    assert choice.seed_once() == 1
    assert [r["name"] for r in db.q("SELECT name FROM drive_choice")] == ["BACKUP-1"]
