"""Batch B2 of the 2026-11-08 deep review: the offload job engine and chain.

No disk image is attached: cards and backup drives are plain folders under the test root, the mount proof (`guard.prove`) and the physical-disk check are
replaced, and `volumes.remount_readonly` is a recorder. A test proves 'nothing started' by counting calls."""
import os, time, threading
from types import SimpleNamespace
from unittest import mock
import pytest
from conftest import new_project
from helpers import wait_for
from dit import chain, choice, db, engine, guard, ident, projects, volumes, clipmeta, config


def _world(w, monkeypatch, files=4, size=64 * 1024, uuid="UUID-CARD-1"):
    monkeypatch.setattr(guard, "prove", lambda root, uuid_check=True: None)
    monkeypatch.setattr(volumes, "physical_disk", lambda m: None)
    monkeypatch.setattr(volumes, "remount_readonly", lambda v: (True, "test"))
    db.set_setting("keep_awake", False)
    db.set_setting("ro_remount", False)
    db.set_setting("make_proxies", False)
    pid = new_project(w)
    w.card = os.path.join(w.root, "CARD")
    os.makedirs(os.path.join(w.card, "DCIM"))
    w.blobs = {}
    for i in range(files):
        b = os.urandom(size)
        w.blobs["DCIM/C%04d.MOV" % i] = b
        open(os.path.join(w.card, "DCIM", "C%04d.MOV" % i), "wb").write(b)
    w.A, w.B = os.path.join(w.root, "A"), os.path.join(w.root, "B")
    os.makedirs(w.A); os.makedirs(w.B)
    a = db.run("INSERT INTO drive(name,first_seen) VALUES('DRV_A',?)", (db.now(),))
    b = db.run("INSERT INTO drive(name,first_seen) VALUES('DRV_B',?)", (db.now(),))
    db.run("INSERT INTO drive_assign(drive_id,project_id,role,created) VALUES(?,?,?,?)", (a, pid, "A", db.now()))
    db.run("INSERT INTO drive_assign(drive_id,project_id,role,created) VALUES(?,?,?,?)", (b, pid, "B", db.now()))
    w.hub.vols[w.A] = {"kind": "drive", "drive_id": a, "mount": w.A, "name": "DRV_A"}
    w.hub.vols[w.B] = {"kind": "drive", "drive_id": b, "mount": w.B, "name": "DRV_B"}
    w.v = {"mount": w.card, "name": "CARD", "volume_uuid": uuid, "hw_serial": "S1", "kind": "card"}
    day = w.hub.active_day(w.hub.active_project())
    w.jid = db.run("INSERT INTO job(project_id,day_id,state,source_path,source_uuid,source_name,source_serial,created,identity,roll,camera_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (pid, day["id"], "queued", w.card, uuid, "CARD", "S1", db.now(), "resolved", "A001", w.cams["Cam A"]))
    w.hub.vols[w.card] = w.v
    return w


def _settle(w, t=60):
    t0 = time.time()
    while w.jid in w.hub.running and time.time() - t0 < t:
        time.sleep(0.05)
    time.sleep(0.3)


def _job(w):
    return db.one("SELECT * FROM job WHERE id=?", (w.jid,))


# ---- recovery-1: a pulled card must not make the server spin -------------------------------------------------------------------------
def test_card_pulled_mid_copy_does_not_respin(w, monkeypatch):
    _world(w, monkeypatch)
    runs = {"n": 0}
    orig = w.hub._run_job
    def counted(*a, **k):
        runs["n"] += 1
        return orig(*a, **k)
    monkeypatch.setattr(w.hub, "_run_job", counted)
    pulled = {"x": False}
    def pull(i, rel):
        if i == 1 and not pulled["x"]:
            pulled["x"] = True
            os.rename(w.card, w.card + ".PULLED")
            w.hub.vols.pop(w.card, None)
    w.hub.hooks["after_file"] = pull
    w.hub.schedule(w.jid); _settle(w)
    j = _job(w)
    assert j["state"] == "paused" and j["reason"].startswith(chain.WAIT_CARD), j
    n0 = runs["n"]
    for _ in range(5):
        w.hub.reconcile_jobs(); _settle(w)
    time.sleep(1.0)                                              # the old code ran hundreds of times per second
    assert runs["n"] == n0, "the paused job was started again %d times with the card out" % (runs["n"] - n0)
    # the card comes back: its return wakes the job and it finishes
    w.hub.hooks.pop("after_file", None)
    os.rename(w.card + ".PULLED", w.card)
    w.hub.vols[w.card] = dict(w.v)
    w.hub._on_card(w.hub.vols[w.card], True)
    wait_for(lambda: _job(w)["state"] == "done", 60, what="job done after the card is back")


# ---- speed-4: 'done' is written before the thumbnails and metadata ---------------------------------------------------------------------
def test_job_is_safe_before_metadata_is_built(w, monkeypatch):
    _world(w, monkeypatch)
    db.set_setting("done_before_metadata", True)                 # the production order
    seen = {}
    real = clipmeta.build
    def spy(job_id, root, tele=None):
        seen["state"] = _job(w)["state"]
        return real(job_id, root, tele)
    monkeypatch.setattr(clipmeta, "build", spy)
    w.hub.schedule(w.jid); _settle(w)
    assert _job(w)["state"] == "done"
    assert seen.get("state") == "done", seen


# ---- data-safety-03 / recovery-7: a later run without the card cannot erase 'the card read back differently' ------------------------------
def test_source_verified_zero_survives_a_run_without_the_card(w, monkeypatch):
    _world(w, monkeypatch)
    eng = mock.MagicMock()
    eng.dest_summary.return_value = {"complete": True, "verified": 3}
    eng.source_unreadable = False
    monkeypatch.setattr(w.hub, "_seal", lambda *a, **k: None)
    settled = []
    monkeypatch.setattr(w.hub, "_settle", lambda *a, **k: settled.append(a))
    db.run("UPDATE job SET source_verified=0 WHERE id=?", (w.jid,))
    w.hub._finalize(w.jid, eng, None, {"A": {"skip": False}}, {})
    assert _job(w)["source_verified"] == 0
    w.hub._finalize(w.jid, eng, True, {"A": {"skip": False}}, {})          # only a real, successful re-read clears it
    assert _job(w)["source_verified"] == 1
    w.hub._finalize(w.jid, eng, False, {"A": {"skip": False}}, {})
    assert _job(w)["source_verified"] == 0


def test_card_gone_before_final_reread_is_not_plain_safe():
    eng = engine.Offload.__new__(engine.Offload)
    eng.settings, eng.source, eng.source_unreadable = {"source_verify": True}, "/nonexistent/card", False
    assert eng.source_verify() is None
    assert eng.source_unreadable is True
    eng2 = engine.Offload.__new__(engine.Offload)                         # a run that never had a card says nothing and is not flagged
    eng2.settings, eng2.source, eng2.source_unreadable = {"source_verify": True}, None, False
    assert eng2.source_verify() is None and eng2.source_unreadable is False


# ---- data-safety-04: a restart with an already-offloaded card still plugged in -----------------------------------------------------------
def test_restart_with_offloaded_card_starts_nothing(w, monkeypatch):
    _world(w, monkeypatch)
    w.hub.schedule(w.jid); _settle(w)
    assert _job(w)["state"] == "done"
    remounts, sched = [], []
    monkeypatch.setattr(volumes, "remount_readonly", lambda v: remounts.append(v["mount"]) or (True, "t"))
    db.set_setting("ro_remount", True)
    monkeypatch.setattr(w.hub, "schedule", lambda jid: sched.append(jid))
    w.hub.boot_mounts = {w.card}
    v = dict(w.v, drive_key="kTEST")
    w.hub._on_card(v, True)
    assert not remounts and not sched
    assert db.one("SELECT COUNT(*) n FROM job")["n"] == 1
    assert w.hub.vols[w.card].get("already_copied") and not w.hub.vols[w.card].get("awaiting_copy")      # warned and stopped, never a Start prompt
    # even an explicit start is refused now; only 'Copy again' with a typed reason copies it
    monkeypatch.setattr(volumes, "probe", lambda m: dict(v, mount=m))
    w.hub._on_card(w.hub.vols[w.card], True, True)
    assert db.one("SELECT COUNT(*) n FROM job")["n"] == 1 and not sched
    w.hub.vols[w.card].update(copy_again_ok=True, copy_again_reason="test: a second copy was asked for")
    w.hub._on_card(w.hub.vols[w.card], True, True)
    assert db.one("SELECT COUNT(*) n FROM job")["n"] == 2 and sched


# ---- data-safety-08: a re-verify that finds damage takes 'safe' away -----------------------------------------------------------------------
def test_reverify_damage_marks_the_job_unsafe_and_a_clean_one_clears_it(w, monkeypatch):
    _world(w, monkeypatch)
    w.hub.schedule(w.jid); _settle(w)
    assert _job(w)["state"] == "done"
    d = db.one("SELECT * FROM job_dest WHERE job_id=? AND role='A'", (w.jid,))
    target = os.path.join(d["root"], d["rel_dir"], "DCIM", "C0001.MOV")
    orig = open(target, "rb").read()
    os.chmod(target, 0o644)
    open(target, "wb").write(orig[:-1] + bytes([orig[-1] ^ 1]))
    out = w.hub.reverify([w.jid], True)
    assert out["bad"]
    j = _job(w)
    assert j["state"] == "one_copy" and j["unsafe"] == 1, j
    assert chain.REVERIFY_BAD in db.one("SELECT reason FROM job_dest WHERE job_id=? AND role='A'", (w.jid,))["reason"]
    w.hub.reverify([w.jid], True, sample=3)                              # a sample cannot clear it
    assert _job(w)["state"] == "one_copy"
    open(target, "wb").write(orig)                                       # put the bytes back
    out = w.hub.reverify([w.jid], True)
    assert not out["bad"]
    j = _job(w)
    assert j["state"] == "done" and j["unsafe"] == 0, j


# ---- recovery-2: finished files are adopted when the journal lost src_hash ------------------------------------------------------------------
def test_files_are_adopted_when_the_journal_lost_the_source_hash(w, monkeypatch):
    _world(w, monkeypatch)
    w.hub.schedule(w.jid); _settle(w)
    assert _job(w)["state"] == "done"
    db.run("UPDATE job_file SET src_hash=NULL WHERE job_id=?", (w.jid,))
    db.run("UPDATE job_file_dest SET state='pending', hash=NULL, error=NULL WHERE job_id=?", (w.jid,))
    db.run("UPDATE job_dest SET state='pending', mhl_ok=NULL WHERE job_id=?", (w.jid,))
    db.run("UPDATE job SET state='queued', source_verified=NULL WHERE id=?", (w.jid,))
    w.hub.schedule(w.jid); _settle(w)
    assert not db.q("SELECT 1 FROM job_file_dest WHERE job_id=? AND error LIKE '%clash%'", (w.jid,))
    assert _job(w)["state"] == "done", _job(w)


# ---- dit-practice-01 / 02: reel names ------------------------------------------------------------------------------------------------------
def test_two_cards_of_one_camera_get_two_reels(w):
    new_project(w)
    cam = w.cams["Cam A"]
    c1 = projects.add_card(w.pid, cam, "B01"); c2 = projects.add_card(w.pid, cam, "B02")
    day = w.hub.active_day(w.hub.active_project())
    rolls = []
    for cid in (c1, c2, c1):
        row = db.one("SELECT * FROM card WHERE id=?", (cid,))
        r = w.hub.next_roll(w.pid, cam, "A", row)
        db.run("INSERT INTO job(project_id,day_id,state,created,identity,roll,camera_id) VALUES(?,?,?,?,?,?,?)", (w.pid, day["id"], "done", db.now(), "resolved", r, cam))
        rolls.append(r)
    assert rolls == ["A001", "A002", "A003"]


@pytest.mark.parametrize("label,want", [("Cam A", "A"), ("Camera B", "B"), ("A CAM", "A"), ("B-CAM", "B"), ("A Cam", "A"), ("A-Cam", "A"), ("B Cam", "B"), ("CAM-C", "C"),
                                        ("CamA", "A"), ("A", "A"), ("Alexa Mini", None), ("FX6", None), ("Cam 2", None), ("", None)])
def test_camera_letter(label, want):
    assert ident.letter_of(label) == want


# ---- correctness-2 ---------------------------------------------------------------------------------------------------------------------------
def test_retry_refuses_a_cancelled_or_unknown_job(w, monkeypatch):
    _world(w, monkeypatch)
    sched = []
    monkeypatch.setattr(w.hub, "schedule", lambda jid: sched.append(jid))
    db.run("UPDATE job SET state='cancelled' WHERE id=?", (w.jid,))
    with pytest.raises(ValueError):
        w.hub.retry(w.jid)
    with pytest.raises(KeyError):
        w.hub.retry(99999)
    assert _job(w)["state"] == "cancelled" and not sched


# ---- dit-practice-03 -------------------------------------------------------------------------------------------------------------------------
def test_a_deleted_project_is_not_active(w):
    pid = new_project(w)
    assert w.hub.active_project()["id"] == pid
    for col in ("deleted_at", "restored_at"):                            # the stamps exist on a dual-active node (dit/dual.py adds them)
        if col not in [r["name"] for r in db.q("PRAGMA table_info(project)")]:
            db.run("ALTER TABLE project ADD COLUMN %s TEXT" % col)
    db.run("UPDATE project SET deleted_at='2026-11-08T10:00:00.000Z' WHERE id=?", (pid,))
    assert w.hub.active_project() is None
    with pytest.raises(projects.Refused):
        projects.set_active(pid)
    db.run("UPDATE project SET restored_at='2026-11-08T11:00:00.000Z' WHERE id=?", (pid,))
    assert w.hub.active_project()["id"] == pid


def test_settings_route_clears_and_sets_the_active_project(w):
    import server
    pid = new_project(w)
    assert w.hub.active_project()["id"] == pid
    h = SimpleNamespace(read_only=False)                                 # the request handler (a loopback caller)
    server._set({}, {"active_project_id": None}, h)
    assert db.get_setting("active_project_id") is None and w.hub.active_project() is None
    server._set({}, {"active_project_id": pid}, h)
    assert w.hub.active_project()["id"] == pid
    with pytest.raises(ValueError):
        server._set({}, {"active_project_id": "x"}, h)
    ro = server.ReadOnlyHub.__new__(server.ReadOnlyHub)
    assert ro.active_project()["id"] == pid


# ---- data-safety-01 --------------------------------------------------------------------------------------------------------------------------
def test_suffixed_system_volume_names_keep_their_rules(w, monkeypatch):
    from dit import guard as _g
    monkeypatch.setattr(w.hub, "volumes_dir", w.root)                               # the fake volume is a plain folder directly under the test root = this hub's scan root, counted as a mounted root
    monkeypatch.setattr(_g, "ismount", lambda p: os.path.dirname(os.path.realpath(p)) == os.path.realpath(w.root))
    new_project(w)
    assert guard.is_drive_copy("STUDIO-SYS-02") and guard.is_drive_copy("STUDIO-SYS-02 1") and not guard.is_drive_copy("STUDIO-SYS-020")
    assert w.hub.dest_prefix({"name": "STUDIO-SYS-03"}) == ""
    assert w.hub.dest_prefix({"name": "STUDIO-SYS-03 1"}) == ""
    assert w.hub.dest_prefix({"name": "CARD"}) == ""
    m = os.path.join(w.root, "STUDIO-SYS-02 1"); os.makedirs(m)
    with pytest.raises(ValueError, match="is off"):
        w.hub.prepare_drive(m)
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))
    did = db.run("INSERT INTO drive(name,first_seen) VALUES('STUDIO-SYS-02 1',?)", (db.now(),))
    with pytest.raises(projects.Refused):
        projects.assign_drive(did, w.pid, "A")


# ---- data-safety-06 --------------------------------------------------------------------------------------------------------------------------
def test_backup_drive_marker_is_not_written_onto_a_camera_card(w, monkeypatch):
    from dit import guard
    monkeypatch.setattr(w.hub, "volumes_dir", w.root)                               # the fake card is a plain folder directly under the test root = this hub's scan root, counted as a mounted root
    monkeypatch.setattr(guard, "ismount", lambda p: os.path.dirname(os.path.realpath(p)) == os.path.realpath(w.root))
    new_project(w)
    m = os.path.join(w.root, "SONYCARD")
    os.makedirs(os.path.join(m, "PRIVATE", "M4ROOT", "CLIP")); os.makedirs(os.path.join(m, "DCIM"))
    with pytest.raises(ValueError, match="folder layout like a"):
        w.hub.prepare_drive(m)
    assert sorted(os.listdir(m)) == ["DCIM", "PRIVATE"]


# ---- stranger-drives-player-02 ---------------------------------------------------------------------------------------------------------------
def test_two_cards_with_one_key_are_copied_one_after_the_other(w, monkeypatch):
    new_project(w)
    started = []
    monkeypatch.setattr(w.hub, "backup_ready", lambda pid: (["A"], {}))      # a backup drive is chosen (this test is about two cards sharing one key, not about the drives)
    monkeypatch.setattr(w.hub, "_on_card", lambda v, start=True, explicit=False: started.append(v["mount"]))
    for n, u in (("NO NAME", "U-A"), ("NO NAME 1", "U-B")):
        m = os.path.join(w.root, n)
        w.hub.vols[m] = {"mount": m, "name": n, "kind": "card", "drive_key": "kSAME", "volume_uuid": u, "awaiting_copy": True}
    w.hub.copy_card("kSAME"); w.hub.copy_card("kSAME")
    wait_for(lambda: len(started) == 2, 5, what="two starts")
    assert len(set(started)) == 2
    w.hub.copy_card("kSAME", os.path.join(w.root, "NO NAME 1"))            # a click can also name the card
    wait_for(lambda: len(started) == 3, 5, what="third start")
    assert started[-1].endswith("NO NAME 1")
