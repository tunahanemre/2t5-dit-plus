"""Volume rules decided by the maintainer 2026-11-07: STUDIO-SYS-01 and the boot disk are excluded ALWAYS (no card, no target); STUDIO-SYS-02/03/04 are never cards and only opt-in
destinations, written under one dedicated folder; STUDIO-SYS-02 is the 'Drive copy' (role D), LOCKED until drive_copy_enabled is switched on."""
import os
import pytest
from dit import config, db, projects, volumes


def _mkvol(w, name, sentinel=None, dcim=True):
    p = os.path.join(w.root, name)
    os.makedirs(p, exist_ok=True)
    if dcim:
        os.makedirs(os.path.join(p, "DCIM", "100GOPRO"), exist_ok=True)           # looks exactly like a camera card
    if sentinel:
        open(os.path.join(p, sentinel), "w").write("x")
    return p


def test_ws01_decoy_is_excluded_never_probed_never_classified_never_a_job(w):
    m = _mkvol(w, "STUDIO-SYS-01", ".system-mount-sentinel")
    w.hub._attach(m)
    v = w.hub.vols[m]
    assert v["kind"] == "system" and v["role"] == "ignore" and "Ignore" in v["why"]                  # 2026-11-10: STUDIO-SYS-01 is a seeded default role (Ignore) that he can change in the app
    assert not db.q("SELECT id FROM job") and not db.q("SELECT id FROM drive")
    with pytest.raises(ValueError):
        w.hub.mark_card(m)
    with pytest.raises(ValueError):
        w.hub.prepare_drive(m)
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))                      # nothing was written there


def test_ws02_ws03_ws04_are_never_cards_even_when_they_look_like_one(w):
    m = _mkvol(w, "STUDIO-SYS-02")
    kind, why = volumes.classify({"mount": m, "name": "STUDIO-SYS-02", "internal": False, "disk_image": True})
    assert kind == "system" and "Drive-copy" in why, (kind, why)                           # the Drive copy keeps its own lock (drive_copy_enabled), not a role
    for nm in ("STUDIO-SYS-03", "STUDIO-SYS-04"):                                                  # 2026-11-10: ordinary drives the popup asks about (any external drive can be a backup by his click) ...
        m = _mkvol(w, nm)
        kind, why = volumes.classify({"mount": m, "name": nm, "internal": False, "disk_image": True})
        assert kind == "unclassified" and "never a card" in why, (nm, kind, why)             # ... and still NEVER a camera card (cards are what gets formatted)
        with pytest.raises(ValueError):
            w.hub.mark_card(m) if m in w.hub.vols else (_ for _ in ()).throw(ValueError("not attached"))
    m = _mkvol(w, "STUDIO-SYS-04", ".system-mount-sentinel")
    kind, _ = volumes.classify({"mount": m, "name": "STUDIO-SYS-04", "internal": False, "disk_image": True})
    assert kind == "unclassified"                                                           # its own mount sentinel does not make it a drive; Prepare (his click) writes .2t5-dit-drive
    m = _mkvol(w, "STUDIO-SYS-03", ".2t5-dit-drive")
    kind, _ = volumes.classify({"mount": m, "name": "STUDIO-SYS-03", "internal": False, "disk_image": True})
    assert kind == "drive"                                                                  # a prepared backup drive, whatever it is called


def test_system_volumes_get_the_project_folder_at_the_root_too(w):          # the wrapper and its setting are gone
    assert w.hub.dest_prefix({"name": "STUDIO-SYS-03"}) == ""
    assert w.hub.dest_prefix({"name": "DRV_A"}) == ""
    db.set_setting("system_volume_folder", "MY-DIT")                         # a stale setting changes nothing
    assert w.hub.dest_prefix({"name": "STUDIO-SYS-04"}) == ""


def test_drive_copy_role_d_is_locked_until_switched_on_and_only_for_ws02(w):
    pid = projects.create_project("2026-11-LOCK-TEST")
    studio_sys_02 = db.run("INSERT INTO drive(name,first_seen) VALUES('STUDIO-SYS-02',?)", (db.now(),))
    studio_sys_03 = db.run("INSERT INTO drive(name,first_seen) VALUES('STUDIO-SYS-03',?)", (db.now(),))
    studio_sys_01 = db.run("INSERT INTO drive(name,first_seen) VALUES('STUDIO-SYS-01',?)", (db.now(),))
    other = db.run("INSERT INTO drive(name,first_seen) VALUES('SSD1',?)", (db.now(),))
    assert db.get_setting("drive_copy_enabled") is False                                     # shipped locked
    with pytest.raises(projects.Refused, match="is switched off"):
        projects.assign_drive(studio_sys_02, pid, "D")                                                # locked: STUDIO-SYS-02 cannot be picked as a target
    with pytest.raises(projects.Refused, match="excluded"):
        projects.assign_drive(studio_sys_01, pid, "A")                                                # STUDIO-SYS-01 never
    with pytest.raises(projects.Refused, match="role D"):
        projects.assign_drive(other, pid, "D")                                               # D is STUDIO-SYS-02 only
    with pytest.raises(projects.Refused, match="role D"):
        projects.assign_drive(studio_sys_02, pid, "A")                                                # and STUDIO-SYS-02 is only the Drive copy
    projects.assign_drive(studio_sys_03, pid, "A")                                                    # STUDIO-SYS-03 is an ordinary opt-in destination
    db.set_setting("drive_copy_enabled", True)                                               # The maintainer switches it on himself
    projects.assign_drive(studio_sys_02, pid, "D")
    assert db.one("SELECT drive_id FROM drive_assign WHERE project_id=? AND role='D'", (pid,))["drive_id"] == studio_sys_02


def test_a001_is_off_limits_like_ws01_never_probed_classified_indexed_or_written(w):
    m = _mkvol(w, "A001")                                                    # looks exactly like a camera card (DCIM/100GOPRO)
    w.hub._attach(m)
    v = w.hub.vols[m]
    assert v["kind"] == "system" and v["role"] == "off_limits" and "volume_uuid" not in v          # not probed: no diskutil facts were read
    assert not db.q("SELECT id FROM job") and not db.q("SELECT id FROM drive")
    assert volumes.classify({"mount": m, "name": "A001", "internal": False, "disk_image": True})[0] == "system"
    with pytest.raises(ValueError):
        w.hub.mark_card(m)
    with pytest.raises(ValueError):
        w.hub.prepare_drive(m)
    assert os.listdir(m) == ["DCIM"]                                                         # nothing was written
    assert "A001" in config.EXCLUDED_VOLUMES and "STUDIO-SYS-01" in config.EXCLUDED_VOLUMES
    pid = projects.create_project("2026-11-A001-TEST")
    did = db.run("INSERT INTO drive(name,first_seen) VALUES('A001',?)", (db.now(),))
    with pytest.raises(projects.Refused, match="excluded"):
        projects.assign_drive(did, pid, "A")
