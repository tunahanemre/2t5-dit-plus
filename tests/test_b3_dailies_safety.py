"""Batch B3 (2026-11-08 deep review): dailies / proxy writes never replace an existing file, a custom folder is never a card or the offload copy, crash leftovers are swept,
GET /play has no side effect, a stale pid file never ends a stranger's process, the player proxy uses the media engine."""
import json, os, re, time
import pytest
from helpers_lite import lite
from pfix import pj, drain
from dit import dailies, db, guard, proxy, scratch
from test_dailies import preset, outs, ORIG_DEST_GUARD


def test_an_existing_file_at_the_output_name_is_never_replaced(pj, tmp_path):
    rel = "A/C001.mov"
    jid = pj.add("CARDX", {rel: dict(fps=25, dur=0.5)})
    dest = str(tmp_path / "out")
    target = os.path.join(dest, "CARDX", "A")
    os.makedirs(target)
    orig = os.path.join(target, "C001.mov")
    open(orig, "wb").write(b"VERIFIED-ORIGINAL")
    os.chmod(orig, 0o444)
    pid = create_job_custom(preset(), jid, rel, dest)
    drain(pj.worker())
    c = outs(pid)[0]
    assert c["state"] == "failed" and "already exists" in (c["reason"] or "")
    assert open(orig, "rb").read() == b"VERIFIED-ORIGINAL"                       # untouched
    assert not [f for f in os.listdir(target) if ".part-" in f]                   # and no half-written file left


def test_a_retry_after_a_refusal_still_never_replaces_the_file(pj, tmp_path):
    rel = "A/C001.mov"
    jid = pj.add("CARDX", {rel: dict(fps=25, dur=0.5)})
    dest = str(tmp_path / "out")
    target = os.path.join(dest, "CARDX", "A")
    os.makedirs(target)
    orig = os.path.join(target, "C001.mov")
    open(orig, "wb").write(b"VERIFIED-ORIGINAL")
    os.chmod(orig, 0o444)
    pid = create_job_custom(preset(), jid, rel, dest)
    wk = pj.worker()
    drain(wk)
    assert outs(pid)[0]["state"] == "failed"
    db.run("UPDATE pjob_clip SET state='queued' WHERE pjob=?", (pid,))           # the Retry button
    db.run("UPDATE pjob SET state='queued' WHERE id=?", (pid,))
    drain(wk)
    c = outs(pid)[0]
    assert c["state"] == "failed" and "already exists" in (c["reason"] or "")
    assert open(orig, "rb").read() == b"VERIFIED-ORIGINAL"


def create_job_custom(pr, jid, rel, dest):
    return dailies.create_job(pr, [(jid, rel)], dest={"mode": "custom", "path": dest})


def test_our_own_earlier_output_is_still_remade_on_retry(pj, tmp_path):
    rel = "A/C002.mov"
    jid = pj.add("CARDY", {rel: dict(fps=25, dur=0.5)})
    dest = str(tmp_path / "out")
    os.makedirs(dest)
    pid = create_job_custom(preset(), jid, rel, dest)
    wk = pj.worker()
    drain(wk)
    c = outs(pid)[0]
    assert c["state"] == "done"
    db.run("UPDATE pjob_clip SET state='queued' WHERE pjob=?", (pid,))
    db.run("UPDATE pjob SET state='queued' WHERE id=?", (pid,))
    drain(wk)
    assert outs(pid)[0]["state"] == "done"                                        # the queue's own earlier file may be replaced


def test_unique_name_for_a_taken_ale_name(tmp_path):
    p = str(tmp_path / "R.ale")
    assert dailies._unique(p) == p
    open(p, "w").write("x")
    assert dailies._unique(p) == str(tmp_path / "R-2.ale")


def test_destination_guard_refuses_a_camera_card_and_the_offload_copy(pj, tmp_path, monkeypatch):
    card = tmp_path / "SOMECARD"
    (card / "DCIM").mkdir(parents=True)
    (card / "PRIVATE" / "M4ROOT").mkdir(parents=True)
    monkeypatch.setattr(guard, "_mounted", lambda r: None)
    monkeypatch.setattr(guard, "excluded_uuid", lambda u: False)
    monkeypatch.setattr(guard, "volume_uuid", lambda r: "X")
    real_guard = dailies.__dict__["_looks_like_card"]
    assert real_guard(str(card))
    assert "camera card" in ORIG_DEST_GUARD(str(card))
    plain = tmp_path / "PLAIN"
    plain.mkdir()
    assert not real_guard(str(plain))
    rel = "A/C003.mov"
    jid = pj.add("CARDZ", {rel: dict(fps=25, dur=0.5)})
    inside = os.path.join(pj.root, "CARDZ", "A")                                  # inside the offload copy (job_dest root)
    assert "offloaded copy" in dailies._custom_problem(inside, [jid])
    assert dailies._custom_problem(str(tmp_path / "elsewhere"), [jid]) is None
    with pytest.raises(ValueError):
        create_job_custom(preset(), jid, rel, inside)
    monkeypatch.setattr(dailies, "_looks_like_card", lambda r: True)             # the card the footage was read from
    db.run("UPDATE job SET source_path=? WHERE id=?", (str(tmp_path), jid))
    assert "card the footage" in dailies._custom_problem(str(tmp_path / "x"), [jid])


def test_recover_sweeps_crash_leftovers_but_not_fresh_files(pj, tmp_path):
    rel = "A/C004.mov"
    jid = pj.add("CARDS", {rel: dict(fps=25, dur=0.5)})
    root = os.path.join(pj.root, "CARDS")
    pdir = os.path.join(root, proxy.FOLDER, "_player", "A")
    os.makedirs(pdir)
    old_part = os.path.join(pdir, "C004.part-4242.mp4")
    new_part = os.path.join(pdir, "C005.part-4243.mp4")
    keep = os.path.join(pdir, "C006.mp4")
    for f in (old_part, new_part, keep):
        open(f, "wb").write(b"x")
    px = os.path.join(pdir, "dit-px-abc")
    os.makedirs(px)
    open(os.path.join(px, "inter.mov"), "wb").write(b"y")
    past = time.time() - 3600
    for f in (old_part, px, os.path.join(px, "inter.mov"), keep):
        os.utime(f, (past, past))
    pj.worker()                                                                    # a restart: recover() runs
    assert not os.path.exists(old_part) and not os.path.exists(px)
    assert os.path.exists(new_part) and os.path.exists(keep)                       # a fresh file might belong to a live encode; a finished proxy is never touched


def test_get_play_queues_no_proxy_and_writes_nothing(pj):
    import server
    rel = "A/C007.mov"
    jid = pj.add("CARDP", {rel: dict(fps=25, dur=0.5)})
    db.set_setting("make_proxies", True)
    n0 = db.one("SELECT COUNT(*) n FROM pjob")["n"]
    m0 = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (jid, rel))["meta_json"]
    server._play(proxy.clip_id(jid, rel), {}, None, None)
    assert db.one("SELECT COUNT(*) n FROM pjob")["n"] == n0
    assert db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (jid, rel))["meta_json"] == m0


def test_stale_pid_record_of_a_different_process_is_not_killed(monkeypatch, tmp_path):
    killed = []
    monkeypatch.setattr(dailies.config, "STATE_DIR", str(tmp_path))
    json.dump({"31337": {"name": "ffmpeg", "start": "Mon Jan  1 00:00:00 2001"}, "31338": "ffmpeg"}, open(dailies._pidfile(), "w"))
    monkeypatch.setattr(dailies.os, "kill", lambda pid, sig: killed.append(pid))

    class R:
        stdout = "/usr/bin/ffmpeg"
    monkeypatch.setattr(dailies.subprocess, "run", lambda argv, **kw: R() if "comm=" in argv else type("L", (), {"stdout": "Tue Nov  3 10:00:00 2026"})())
    dailies.reap_orphans()
    assert 31337 not in killed                                                     # same pid, other start time: a stranger's process
    assert 31338 in killed                                                         # an older pid file (name only) is still honoured


def test_player_proxy_uses_the_media_engine_and_falls_back(monkeypatch):
    hw = dailies._vcodec_args("player", True, 1920, 1080)
    sw = dailies._vcodec_args("player", False, 1920, 1080)
    assert "h264_videotoolbox" in hw and "-allow_sw" not in hw and "12" in hw
    assert "libx264" in sw
    assert "-allow_sw" not in dailies._vcodec_args("h264", True, 1920, 1080)
    assert dailies.J_PER_MPIX[("player", True)] < dailies.J_PER_MPIX[("player", False)]


def test_scratch_never_takes_an_original():
    assert not scratch.is_ours("/Volumes/X/Copy A/day/C001.mov")
