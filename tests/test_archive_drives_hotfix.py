"""Hotfix 2026-11-08: his archive drives (STUDIO-ARCHIVE-A, ARCH05) were taken for cards, remounted read-only under a running ingest, and given jobs.
A volume is a card only on positive evidence of a camera/recorder card layout at its ROOT; 2T5-* / 4TE## names and any 2T5 marker file are never cards;
a restart never remounts a volume that was mounted before it; a remount is refused while any process holds files open on the volume."""
import os, time
import numpy as np
import pytest
from conftest import new_project, card
import avsynth as S
from helpers import wait_for
from dit import audit, chain, config, db, guard, volumes

R = 48000


def _bwf(path, originator="Sound Devices 833"):
    S.write_wav(path, S.speech(1, R, 2), R, 24, tc_samples=0, originator=originator)


def _vol(root, name, files=(), dirs=(), markers=()):
    m = os.path.join(root, name)
    os.makedirs(m, exist_ok=True)
    for d in dirs:
        os.makedirs(os.path.join(m, d), exist_ok=True)
    for mk in markers:
        open(os.path.join(m, mk), "w").write("x")
    for f in files:
        _bwf(os.path.join(m, f))
    return m


def _classify(m, name=None):
    name = name or os.path.basename(m)
    return volumes.classify({"mount": m, "name": name, "volume_name": name, "internal": False, "disk_image": True, "capacity": 64 * 10**9})


def test_big_drive_with_a_deep_bwf_soundbank_and_2t5_sentinels_is_not_a_card(w):
    """The real STUDIO-ARCHIVE-A shape: ASSETS/01-SFX-SOUNDBANK/02-S-AUDIO/x.wav (three levels down) plus .2t5-assets-drive and .system-vault-id."""
    m = _vol(w.root, "STUDIO-ARCHIVE-A", files=["ASSETS/01-SFX-SOUNDBANK/02-S-AUDIO/a.wav"], dirs=["2026-10-MOST-SHOW-SPONSOR/cam1"], markers=[".2t5-assets-drive", ".system-vault-id"])
    kind, why = _classify(m)
    assert kind == "unclassified" and "never a card" in why, (kind, why)         # 2026-11-10: a normal drive the popup asks about (he can set it to Backup), never a card


def test_deep_soundbank_alone_is_not_a_card_even_under_an_innocent_name_and_without_sentinels(w):
    m = _vol(w.root, "GRAID-X", files=["ASSETS/01-SFX-SOUNDBANK/02-S-AUDIO/a.wav", "ASSETS/01-SFX-SOUNDBANK/b.wav"])
    assert volumes.camera_family(m) is None and _classify(m)[0] == "unclassified"


def test_named_archive_drives_and_2t5_markers_are_never_cards_even_with_a_perfect_card_layout(w):
    for nm in ("ARCH05", "ARCH09", "4TEX12", "ARCH05 1", "STUDIO-ARCHIVE-B", "STUDIO-VAULT-B", "STUDIO-anything"):
        m = _vol(w.root, nm, dirs=["DCIM/100GOPRO", "PRIVATE/M4ROOT"])                       # looks exactly like a camera card
        kind, why = _classify(m)
        assert kind in ("system", "unclassified") and "never a card" in why, (nm, kind, why)      # system-list names are "system" now, the rest "unclassified"
    for mk in (".2t5-assets-drive", ".system-vault-id", ".system-mount-sentinel", ".2t5-volume", ".2t5-drive-id"):
        m = _vol(w.root, "SOMEDISK" + mk.replace(".", "-"), dirs=["DCIM/100GOPRO"], markers=[mk])
        kind, why = _classify(m)
        assert kind == "unclassified" and "never a card" in why, (mk, kind, why)


def test_the_plist_default_lists_his_archive_drives():
    for n in ("STUDIO-ARCHIVE-A", "STUDIO-ARCHIVE-B", "STUDIO-VAULT-B", "ARCH05", "ARCH09"):
        assert n in config.SYSTEM_VOLUMES


def test_real_card_layouts_are_still_cards(w):
    cases = {"CARD_DCIM": ["DCIM/100GOPRO"], "CARD_SONY": ["PRIVATE/M4ROOT/CLIP", "PRIVATE/M4ROOT/SUB"], "CARD_P2": ["CONTENTS", "BPAV"], "CARD_BMD": ["Blackmagic"],
             "CARD_RED": ["A001_C001_1108AB.RDM"], "CARD_ARRI": ["A001C002"]}
    for nm, dirs in cases.items():
        m = _vol(w.root, nm, dirs=dirs)
        kind, why = _classify(m)
        assert kind == "card", (nm, kind, why)
    rec = _vol(w.root, "REC", files=["FOLDER01/ZOOM0001.WAV"])                              # a recorder card: BWF one folder down
    assert _classify(rec)[0] == "card"
    rec2 = _vol(w.root, "REC2", files=["SD0001.WAV"])                                         # or in the root
    assert _classify(rec2)[0] == "card"


def test_a_drive_with_a_huge_top_level_is_not_read_as_a_card(w):
    m = _vol(w.root, "BIGTOP", dirs=["DCIM"] + ["folder%03d" % i for i in range(config.CARD_ROOT_MAX + 5)])
    assert _classify(m)[0] == "unclassified"


def test_remount_refuses_an_archive_drive_and_a_busy_volume_without_calling_diskutil(w, monkeypatch):
    import subprocess
    def boom(*a, **k): raise AssertionError("diskutil/subprocess was called: %s" % (a,))
    monkeypatch.setattr(volumes.subprocess, "run", boom)
    m = _vol(w.root, "ARCH05", dirs=["DCIM"])
    ok, note = volumes.remount_readonly({"mount": m, "name": "ARCH05", "volume_name": "ARCH05", "device": "disk99s1", "readonly_mount": False})
    assert not ok and "refused" in note
    m2 = _vol(w.root, "STUDIO-ARCHIVE-A", markers=[".2t5-assets-drive"])
    ok, note = volumes.remount_readonly({"mount": m2, "name": "STUDIO-ARCHIVE-A", "device": "disk99s2", "readonly_mount": False})
    assert not ok and "refused" in note
    c = _vol(w.root, "REALCARD", dirs=["DCIM"])
    monkeypatch.setattr(volumes, "open_by", lambda mount: ([4242], None))                    # rsync holds the volume
    ok, note = volumes.remount_readonly({"mount": c, "name": "REALCARD", "device": "disk99s3", "readonly_mount": False})
    assert not ok and "files open" in note and "4242" in note
    monkeypatch.setattr(volumes, "open_by", lambda mount: ([], "could not check whether the volume is in use (lsof missing)"))     # cannot tell: treated as busy
    ok, note = volumes.remount_readonly({"mount": c, "name": "REALCARD", "device": "disk99s3", "readonly_mount": False})
    assert not ok and "could not check" in note


def _remounts():
    return [e for e in audit.tail(400) if e.get("a") in ("remount_readonly", "card_attached", "job_created")]


def test_a_plugged_archive_drive_is_unknown_untouched_and_gets_no_job(w):
    new_project(w)
    w.imgs.make("2T5-TESTARCH", 24, "Journaled HFS+")
    w.imgs.prefill("2T5-TESTARCH", lambda mp: (os.makedirs(os.path.join(mp, "DCIM", "100GOPRO")), open(os.path.join(mp, ".2t5-assets-drive"), "w").write("x"),
                                                _bwf(os.path.join(mp, "ASSETS", "01-SFX", "02-S", "a.wav"))))
    n0 = len(_remounts())
    mp = w.imgs.attach("2T5-TESTARCH")
    wait_for(lambda: mp in w.hub.vols, 20, what="volume seen")
    time.sleep(1.5)
    v = w.hub.vols[mp]
    assert v["kind"] == "unclassified" and "unknown drive" in v["why"], v
    assert volumes.probe(mp)["readonly_mount"] is False                                       # still writable: never remounted
    assert len(_remounts()) == n0 and not db.q("SELECT id FROM job")


def test_restart_with_a_premounted_non_card_does_not_remount_it(w):
    w.imgs.make("2T5-PREMOUNT", 24, "Journaled HFS+")
    w.imgs.prefill("2T5-PREMOUNT", lambda mp: os.makedirs(os.path.join(mp, "DCIM", "100GOPRO")))
    mp = w.imgs.attach("2T5-PREMOUNT")                                                        # mounted BEFORE the new server starts
    w.hub.stop(); w.hub.watcher.join(6); w.hub.house.join(1)                                  # "restart": a second hub on the same volumes dir
    n0 = len(_remounts())
    h2 = chain.Hub(volumes_dir=w.imgs.vols)
    h2.start()
    try:
        wait_for(lambda: mp in h2.vols, 20, what="volume seen after the restart")
        time.sleep(1.5)
        assert mp in h2.boot_mounts and h2.vols[mp]["kind"] == "unclassified"
        assert volumes.probe(mp)["readonly_mount"] is False
        assert len(_remounts()) == n0
    finally:
        h2.stop(); h2.watcher.join(6); h2.house.join(1)
    w.hub = h2                                                                                # fixture teardown joins these


def test_a_premounted_card_with_an_open_job_is_left_alone_by_a_restart(w, monkeypatch):
    new_project(w)
    h = w.hub
    m = _vol(w.root, "CARDJOB", dirs=["DCIM"])
    v = {"name": "CARDJOB", "mount": m, "volume_uuid": "AAAA-1", "hw_serial": None, "readonly_mount": False, "kind": "card", "family": "DCIM"}
    day = h.active_day(h.active_project())
    db.run("INSERT INTO job(project_id,day_id,state,source_path,source_uuid,source_name,created) VALUES(?,?,?,?,?,?,?)", (h.active_project()["id"], day["id"], "paused", m, "AAAA-1", "CARDJOB", db.now()))
    called = []
    monkeypatch.setattr(volumes, "remount_readonly", lambda vv: called.append(vv) or (True, "x"))
    monkeypatch.setattr(h, "schedule", lambda jid: None)
    h.boot_mounts = {m}
    h._on_card(v)
    assert not called and any(e.get("a") == "remount_skipped" for e in audit.tail(50))
    h.boot_mounts = set()                                                                     # a card plugged in later IS remounted
    h._on_card(v)
    assert called


def _job(w, state="waiting"):
    h = w.hub
    day = h.active_day(h.active_project())
    return db.run("INSERT INTO job(project_id,day_id,state,reason,source_path,source_name,created) VALUES(?,?,?,?,?,?,?)", (h.active_project()["id"], day["id"], state, "no backup drive", "/Volumes/X", "X", db.now()))


def test_cancel_a_phantom_job_changes_only_its_row_and_refuses_real_offloads(w):
    new_project(w)
    jid = _job(w)
    w.hub.cancel_job(jid, "phantom: archive drive taken for a card")
    j = db.one("SELECT state,reason,finished FROM job WHERE id=?", (jid,))
    assert j["state"] == "cancelled" and "phantom" in j["reason"] and j["finished"]
    with pytest.raises(ValueError):
        w.hub.cancel_job(jid)                                                                 # already cancelled
    done = _job(w, "done")
    with pytest.raises(ValueError):
        w.hub.cancel_job(done)
    copied = _job(w, "paused")
    db.run("INSERT INTO job_file_dest(job_id,rel,role,state) VALUES(?,?,?,?)", (copied, "a.mov", "A", "verified"))
    with pytest.raises(ValueError, match="copied files"):
        w.hub.cancel_job(copied)
    assert db.one("SELECT state FROM job WHERE id=?", (copied,))["state"] == "paused"
    with pytest.raises(KeyError):
        w.hub.cancel_job(999999)
