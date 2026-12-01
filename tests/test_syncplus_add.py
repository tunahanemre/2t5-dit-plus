"""SYNC+ A1 (adding in place), C1 (track model), S1 (read-only sources). Sandbox media only; the A001 drive is never touched."""
import json, os, stat, subprocess, sys
import pytest
from sp_rig import sp, add, make_set, sweep, tree, wait_batch  # noqa: F401
from dit import db, syncplus, synclanes, avsync, names, slate


def test_roots_are_refused_with_plain_reasons(sp, monkeypatch):
    from dit import config
    monkeypatch.setattr(config, "VOLUMES", "/Volumes")       # test mode points the volumes folder at a private empty one; the off-limits decision is made from the TEXT of the path, the drive is never touched
    home = os.path.expanduser("~")
    for p in ("/", "/Volumes", home):
        with pytest.raises(syncplus.Refused) as e:
            syncplus.add(sp.session, [p])
        assert str(e.value) == "Choose a folder with media in it, not a whole drive."
    for p in ("/Volumes/A001", "/Volumes/A001/PRIVATE/M4ROOT/CLIP", "/Volumes/a001/x.mov"):
        with pytest.raises(syncplus.Refused) as e:
            syncplus.add(sp.session, [p])
        assert str(e.value) == "%s is off limits and cannot be added." % p.split("/")[2]      # the drive is named as the path spells it (the list comes from DIT_OFF_LIMITS_VOLUMES)
    # STUDIO-SYS-01 / STUDIO-SYS-04 paths are NOT refused: other drives are read-only sources
    assert syncplus.refuse_root(__import__("tempfile").gettempdir() + "/dit-sandbox/_tmp") is None
    assert syncplus.refuse_root("/Volumes/STUDIO-SYS-04/09-PROJECTS") is None


def test_no_drive_is_off_limits_by_default_in_the_product():
    """The product has NO built-in drive name: on a stranger's Mac (DIT_OFF_LIMITS_VOLUMES unset) nothing is refused by name; the maintainer's launch file sets the variable."""
    # the child is a stranger's Mac: no test mode (which points the volumes folder at a private empty one) and no off-limits list; it only decides from the TEXT of a path and never touches a drive
    env = {k: v for k, v in os.environ.items() if k not in ("DIT_OFF_LIMITS_VOLUMES", "DIT_TEST_MODE", "DIT_TEST_FAKE_DIR", "DIT_VOLUMES")}
    code = "import sys; sys.path.insert(0, %r); from dit import config, syncplus; print(config.OFF_LIMITS_VOLUMES, syncplus.off_limits('/Volumes/A001/x'))" % os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "() None", r.stdout + r.stderr
    env["DIT_OFF_LIMITS_VOLUMES"] = "Some Drive, Other"
    r = subprocess.run([sys.executable, "-c", code.replace("/Volumes/A001/x", "/Volumes/some drive/x")], env=env, capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "('some drive', 'other') some drive", r.stdout + r.stderr          # the name is reported as the path spells it


def test_add_registers_in_place_and_syncs(sp):
    m = make_set(sp)
    before = tree(sp.media)
    d = add(sp, sp.media)
    assert d["state"] == "done" and d["added"] == {"video": 2, "sound": 1}, d
    assert d["message"] == "Added 2 video and 1 sound files."
    jobs = db.q("SELECT * FROM job WHERE project_id=?", (sp.session,))
    assert jobs and all(j["state"] == "inplace" for j in jobs)
    files = db.q("SELECT f.rel, f.src_hash, f.state, d.root FROM job_file f JOIN job_dest d ON d.job_id=f.job_id AND d.role='A'")
    assert len(files) == 3
    for f in files:
        p = os.path.join(f["root"], f["rel"])
        st = os.stat(p)
        assert f["src_hash"] == "inplace:%d:%d" % (st.st_size, st.st_mtime_ns) and f["root"] == os.path.realpath(f["root"])
    sweep(sp.session)
    m_ = synclanes.lanes(sp.session)
    vt = {t["label"]: t for t in m_["tracks"]["video"]}
    assert set(vt) == {"A cam", "B cam"}, vt.keys()
    assert len(m_["tracks"]["sound"]) == 1 and m_["tracks"]["sound"][0]["n"] == 1
    a = vt["A cam"]["clips"][0]
    assert a["state"] in ("matched", "locked") and a["links"] and a["links"][0]["method"]
    assert a["start_s"] is not None and a["placed_by_hand"] is False
    # nothing was written beside the sources
    assert tree(sp.media) == before
    # never counted as a copy: no job_file_dest row, no job in a settled state
    assert db.one("SELECT COUNT(*) n FROM job_file_dest")["n"] == 0
    assert not db.q("SELECT 1 FROM job WHERE state IN ('done','one_copy')")


def test_skips_duplicates_symlinks_nonmedia_and_fifo(sp):
    m = make_set(sp)
    os.symlink("/etc/hosts", os.path.join(sp.media, "SOUND", "link.wav"))
    os.symlink(m["snd"], os.path.join(sp.media, "SOUND", "inside.wav"))
    open(os.path.join(sp.media, "notes.txt"), "w").write("x")
    os.mkfifo(os.path.join(sp.media, "pipe.mov"))
    open(os.path.join(sp.media, "SOUND", "._S001.WAV"), "w").write("x")
    os.makedirs(os.path.join(sp.media, ".hidden"))
    d = add(sp, sp.media)
    reasons = {s["name"]: s["reason"] for s in d["skipped"]}
    assert reasons["link.wav"] == "the link points outside the folder"
    assert reasons["inside.wav"] == "already in this session"
    assert reasons["notes.txt"] == "not a media file" and reasons["pipe.mov"] == "not a media file"
    assert "._S001.WAV" not in reasons and d["added"] == {"video": 2, "sound": 1}
    again = add(sp, sp.media)
    assert again["added"] == {"video": 0, "sound": 0} and all(s["reason"] in ("already in this session", "the link points outside the folder", "not a media file") for s in again["skipped"])


def test_walk_limits(sp, monkeypatch):
    deep = os.path.join(sp.media, *["d%d" % i for i in range(10)])
    os.makedirs(deep)
    open(os.path.join(deep, "x.wav"), "w").write("x")
    root = os.path.realpath(sp.media)
    fl, sk, note = syncplus.walk_root(root, os.stat(root).st_dev, __import__("time").time() + 30, 100)
    assert not fl and any(r.startswith("cannot be read: too deep") for _n, r in sk)
    # entry cap and file cap
    flat = os.path.join(sp.media, "flat")
    os.makedirs(flat)
    for i in range(30):
        open(os.path.join(flat, "f%02d.wav" % i), "w").write("x")
    monkeypatch.setitem(syncplus.LIM, "entries_per_drop", 10)
    fl, sk, note = syncplus.walk_root(root, os.stat(root).st_dev, __import__("time").time() + 30, 1000)
    assert note and "entries" in note
    monkeypatch.setitem(syncplus.LIM, "entries_per_drop", 100000)
    fl, sk, note = syncplus.walk_root(root, os.stat(root).st_dev, __import__("time").time() + 30, 5)
    assert len(fl) == 5 and note and "Only 5 media files" in note
    fl, sk, note = syncplus.walk_root(root, os.stat(root).st_dev, __import__("time").time() - 1, 100)
    assert note and "seconds" in note                                       # the wall-clock limit stops the walk and says so


def test_ffmpeg_protocol_whitelist():
    g = syncplus.guard_argv
    assert g(["/x/ffprobe", "-v", "error", "a.mov"])[:3] == ["/x/ffprobe", "-protocol_whitelist", "file"]
    out = g(["/x/ffmpeg", "-ss", "1", "-i", "a.mov", "-i", "b.wav", "-f", "null", "-"])
    assert out.count("-protocol_whitelist") == 2 and out[out.index("-protocol_whitelist") + 2] == "-i"
    assert g(["/x/ffmpeg", "-f", "rawvideo", "-i", "-", "o.jpg"]) == ["/x/ffmpeg", "-f", "rawvideo", "-i", "-", "o.jpg"]
    assert g(["/usr/bin/open", "-i", "x"]) == ["/usr/bin/open", "-i", "x"]
    assert g(["/x/ffmpeg", "-protocol_whitelist", "file,http", "-i", "a"]) == ["/x/ffmpeg", "-protocol_whitelist", "file,http", "-i", "a"]


def test_a_three_day_drop_makes_three_days(sp):
    import avsynth as S
    import numpy as np
    from sp_rig import R, mic
    x = S.speech(5, R, 3)
    for k, day in enumerate(("2026-11-05", "2026-11-06", "2026-11-07")):
        S.make_video(os.path.join(sp.media, "CARD_%d" % k, "A00%dC001.mov" % (k + 1)), mic(x), R, 25, "10:00:00:00", day + "T12:00:00Z")
    d = add(sp, sp.media)
    assert d["added"]["video"] == 3
    days = db.q("SELECT date FROM shoot_day WHERE project_id=? ORDER BY n", (sp.session,))
    assert [x["date"] for x in days] == ["2026-11-05", "2026-11-06", "2026-11-07"]


def test_s1_read_only_tree_full_flow(sp):
    """The whole flow on a tree with files 0444 and folders 0555: names, sizes, mtimes, inodes, xattrs identical afterwards."""
    m = make_set(sp)
    for dp, dn, fn in os.walk(sp.media, topdown=False):
        for n in fn:
            os.chmod(os.path.join(dp, n), 0o444)
        os.chmod(dp, 0o555)
    try:
        before = tree(sp.media)
        d = add(sp, sp.media)
        assert d["added"]["video"] == 2
        sweep(sp.session)
        synclanes.lanes(sp.session)
        from dit import syncexport
        r = syncexport.start(sp.session, {"target": "resolve", "folder": sp.out})
        import time
        for _ in range(300):
            st = syncexport.status(r["export"])
            if st["state"] != "running":
                break
            time.sleep(0.2)
        assert st["state"] == "done", st
        assert tree(sp.media) == before
    finally:
        for dp, dn, fn in os.walk(sp.media):
            os.chmod(dp, 0o755)
