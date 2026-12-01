"""Fix round 2 (re-audit N1-N11, 2026-11-07). Each test failed before its fix. Sandbox only."""
import json, os, subprocess, sys, time
import pytest
from conftest import new_project, drive, plug, card
from helpers import wait_for
from dit import db, projects


def test_n1_a_card_returning_to_an_mhl_error_job_with_a_new_clip_gets_it_copied_before_done(w, monkeypatch):
    from dit import chain
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    n = card(w, "CAMA_A001", clips=2, size_kb=300); projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name=n)
    real = chain.mhl.write_generation
    def boom(*a, **k): raise RuntimeError("forced mhl failure")
    monkeypatch.setattr(chain.mhl, "write_generation", boom)
    plug(w, n)
    wait_for(lambda: (x := db.q("SELECT * FROM job")) and x[0]["state"] == "mhl_error" and x[0], 120, what="mhl_error")
    time.sleep(2); w.imgs.detach(n); time.sleep(1)
    def add(mp):
        open(os.path.join(mp, "PRIVATE", "M4ROOT", "CLIP", "C0099.MP4"), "wb").write(os.urandom(200000))
    w.imgs.prefill(n, add)                                        # one more clip on the SAME card (same volume UUID)
    plug(w, n)
    has = lambda mp, d: os.path.exists(os.path.join(mp, d["rel_dir"], "PRIVATE/M4ROOT/CLIP/C0099.MP4"))
    wait_for(lambda: all(has(mp, db.one("SELECT * FROM job_dest WHERE job_id=1 AND role=?", (r,))) for r, mp in (("A", a), ("B", b))), 120, what="new clip on both copies")
    monkeypatch.setattr(chain.mhl, "write_generation", real)
    wait_for(lambda: db.one("SELECT state FROM job WHERE id=1")["state"] in ("mhl_error", "done", "attention"), 60, what="settled")
    if db.one("SELECT state FROM job WHERE id=1")["state"] == "mhl_error":
        wait_for(lambda: 1 not in w.hub.running, 120, what="the settled job to leave the running set (a retry under a running job is refused: F18)")
        w.hub.retry(1)
    wait_for(lambda: db.one("SELECT state FROM job WHERE id=1")["state"] == "done", 90, what="done")
    for r, mp in (("A", a), ("B", b)):
        assert has(mp, db.one("SELECT * FROM job_dest WHERE job_id=1 AND role=?", (r,))), "copy %s lacks the new clip" % r


def test_n4_sweep_lists_done_jobs_that_lack_files_on_a_copy(w):
    new_project(w)
    day = projects.add_day(w.pid, "2026-11-07", "D1")
    jid = db.run("INSERT INTO job(project_id,day_id,state,source_name,algo,created) VALUES(?,?,?,?,?,?)", (w.pid, day, "done", "OLDCARD", "xxh64", db.now()))
    db.run("INSERT INTO job_dest(job_id,role,state) VALUES(?,?,?)", (jid, "A", "complete"))
    db.run("INSERT INTO job_file(job_id,rel,size) VALUES(?,?,?)", (jid, "CLIP/C1.MP4", 10))
    db.run("INSERT INTO job_file(job_id,rel,size) VALUES(?,?,?)", (jid, "CLIP/C2.MP4", 10))
    db.run("INSERT INTO job_file_dest(job_id,rel,role,state) VALUES(?,?,?,?)", (jid, "CLIP/C1.MP4", "A", "verified"))      # C2 never reached copy A
    ok = db.run("INSERT INTO job(project_id,day_id,state,source_name,algo,created) VALUES(?,?,?,?,?,?)", (w.pid, day, "done", "GOODCARD", "xxh64", db.now()))
    db.run("INSERT INTO job_dest(job_id,role,state) VALUES(?,?,?)", (ok, "A", "complete"))
    db.run("INSERT INTO job_file(job_id,rel,size) VALUES(?,?,?)", (ok, "CLIP/G1.MP4", 10))
    db.run("INSERT INTO job_file_dest(job_id,rel,role,state) VALUES(?,?,?,?)", (ok, "CLIP/G1.MP4", "A", "verified"))
    assert w.hub.sweep_done_jobs() == [jid]
    assert db.one("SELECT state FROM job WHERE id=?", (jid,))["state"] == "done"                  # read-only: no job state changes
    assert any("lacks 1 file" in a["text"] for a in db.q("SELECT text FROM alert"))


def test_n2_the_volume_uuid_is_asked_every_time_not_cached_by_device_number(monkeypatch):
    import plistlib
    from dit import guard
    seq = iter(["AAAAAAAA-0000-0000-0000-000000000001", "BBBBBBBB-0000-0000-0000-000000000002"])
    class R:
        def __init__(self): self.stdout = plistlib.dumps({"VolumeUUID": next(seq)})
    from dit import sysguard
    monkeypatch.setattr(sysguard, "run", lambda *a, **k: R())          # since the test-mode volume gateway guard asks diskutil through sysguard.run, never subprocess.run directly
    assert guard.volume_uuid("/tmp") != guard.volume_uuid("/tmp")                                  # same device number, two different volumes


def test_n3_the_keeper_rotates_once_when_it_migrates_an_old_group(w):
    from dit import group
    group.start_single(); group.make_group("keeper", "100.64.0.1:2560")
    db.run("DELETE FROM grp_meta WHERE k IN ('key_design','rotated_at')")                           # what a group made by the first build looks like
    e0 = group.epoch()
    group._migrate_legacy()
    assert group.epoch() == e0 + 1 and group._get("key_design") == "pair1"
    group._migrate_legacy()
    assert group.epoch() == e0 + 1                                                                   # once only


def test_n3_a_member_drops_the_old_shared_secret_when_it_migrates(w):
    from dit import group
    group.start_single()
    group._set("mode", "group"); group._set("my_slot", 1); group._set("keeper_slot", 0); group._set("epoch", 1); group._set("secret", "ab" * 32)
    group._migrate_legacy()
    assert group._get("secret") is None and group._get("key_design") == "pair1"
    assert db.one("SELECT key FROM grp_pairkey WHERE peer=0")["key"] == group._derive("ab" * 32, 1, 0)


def test_n5_home_copy_fingerprint_ignores_the_gear_refresh_and_does_not_scan(w):
    from dit import homecopy, node, dual
    new_project(w); node.seed(0, name="T", recovering=False); dual.migrate()
    base = homecopy._fp()
    db.set_setting("gear_last_refresh", "2026-11-07T20:00:00")
    db.run("INSERT INTO gear(uid,fetched) VALUES('x',?)", (time.time(),)) if db.one("SELECT 1 FROM sqlite_master WHERE name='gear'") and False else None
    assert homecopy._fp() == base
    sql = []
    real_q, real_one = db.q, db.one
    db.q = lambda s, a=(): (sql.append(s), real_q(s, a))[1]
    db.one = lambda s, a=(): (sql.append(s), real_one(s, a))[1]
    try:
        homecopy._fp()
    finally:
        db.q, db.one = real_q, real_one
    assert not any("job_file_dest" in s or "FROM clip" in s or "FROM event" in s for s in sql), sql          # a counter, not a scan of the big tables
    projects.create_project("2026-11-ZZZ-N5", "", "", 100)
    assert homecopy._fp() != base


def test_n6_an_a001_volume_gets_one_alert_instead_of_silence(w, monkeypatch):
    from dit import config
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", tuple(config.SYSTEM_VOLUMES) + ("STUDIO-SYS-01",))       # the maintainer's env names the system volume; the code carries no drive name
    m =os.path.join(w.root, "A001"); os.makedirs(m)
    w.hub._attach(m); w.hub._attach(m)
    al = [a for a in db.q("SELECT * FROM alert") if "A001" in a["text"]]
    assert len(al) == 1 and "ignored" in al[0]["text"] and "off limits" in al[0]["text"]
    m1 = os.path.join(w.root, "STUDIO-SYS-01"); os.makedirs(m1)
    n0 = len(db.q("SELECT * FROM alert"))
    w.hub._attach(m1)
    assert len(db.q("SELECT * FROM alert")) == n0                                                   # STUDIO-SYS-01 is always there: no alert


def test_n7_pair_key_asks_the_keeper_at_most_once_per_30_s_per_member(w, monkeypatch):
    from dit import group
    group.start_single()
    group._set("mode", "group"); group._set("my_slot", 1); group._set("keeper_slot", 0); group._set("epoch", 1); group._set("key_design", "pair1")
    calls = []
    monkeypatch.setattr(group, "fetch_pair", lambda peer: calls.append(peer))
    for _ in range(3):
        with pytest.raises(group.Refused):
            group.pair_key(7)
    assert calls == [7]


def test_n8_the_not_applied_notice_clears_after_ten_minutes():
    from dit import dual
    class Fake:
        def __init__(self, at): self.at = at
        def info(self):
            return {"state": "synced", "peer": "X", "synced_at": time.time(), "refused_rows": 3, "refused_at": self.at, "reason": "", "applied_rows": 0}
    old = dual.SYNC
    try:
        Fake.peers = {"X": 1}                                       # a second Mac is set up (with none, the link shows "This Mac only")
        dual.SYNC = Fake(time.time() - 5)
        assert "NOT applied" in dual.link_info()["text"]
        dual.SYNC = Fake(time.time() - 700)
        assert "NOT applied" not in dual.link_info()["text"]
    finally:
        dual.SYNC = old


def test_n10_every_volume_gets_the_project_folder_at_its_root_no_wrapper(w):          # no _DIT-OFFLOADS wrapper on any volume
    assert w.hub.dest_prefix({"name": "STUDIO-VAULT-A"}) == ""
    assert w.hub.dest_prefix({"name": "STUDIO-SYS-04"}) == ""
    assert w.hub.dest_prefix({"name": "DRV_A"}) == ""


def test_n11_install_refuses_a_non_dual_active_or_dirty_tree(tmp_path):
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "install.sh")
    root = str(tmp_path / "tree"); os.makedirs(root + "/bin")
    open(root + "/bin/install.sh", "w").write(open(src).read()); os.chmod(root + "/bin/install.sh", 0o755)
    open(root + "/bin/install_env.py", "w").write(open(src.replace("install.sh", "install_env.py")).read())      # install.sh reads the installed plist through it
    home = str(tmp_path / "home"); os.makedirs(home)
    git = lambda *a: subprocess.run(["git", "-C", root] + list(a), check=True, capture_output=True)
    git("init", "-q", "-b", "feature"); git("add", "-A"); git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "x")
    env = {**os.environ, "HOME": home}
    r = subprocess.run([root + "/bin/install.sh"], env=env, capture_output=True, text=True)
    assert r.returncode == 1 and "not the dual-active build" in r.stdout, r.stdout + r.stderr          # refused before anything is synced
    git("checkout", "-q", "-b", "dual-active"); open(root + "/bin/install.sh", "a").write("\n# change\n")
    r = subprocess.run([root + "/bin/install.sh"], env=env, capture_output=True, text=True)
    assert r.returncode == 1 and "uncommitted" in r.stdout, r.stdout + r.stderr
    assert not os.path.exists(home + "/.2t5-dit/app/bin")


def test_export_open_validates_the_file_and_calls_open_once(w, monkeypatch):
    import http.client, server
    from dit import config
    server.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    vols = os.path.join(w.root, "vols"); os.makedirs(os.path.join(vols, "GOODDRIVE"))
    monkeypatch.setattr(config, "VOLUMES", vols)
    from dit import guard
    monkeypatch.setattr(guard, "volume_uuid", lambda r: None)
    f = os.path.join(vols, "GOODDRIVE", "report.pdf"); open(f, "w").write("x")
    monkeypatch.delenv("DIT_NO_GUI_OPEN", raising=False)    # subprocess.run is replaced below, so /usr/bin/open never really runs
    calls = []
    real = subprocess.run
    monkeypatch.setattr(server.subprocess, "run", lambda args, **k: (calls.append(args), real(["/usr/bin/true"], capture_output=True, text=True))[1] if args and args[0] == "/usr/bin/open" else real(args, **k))
    a = server.serve("127.0.0.1", 0, server.Handler)
    try:
        port = a.server_address[1]
        def post(body):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("POST", "/api/export/open", body=json.dumps(body), headers={"Content-Type": "application/json", "Origin": "http://127.0.0.1:%d" % port}); r = c.getresponse(); r.read(); c.close(); return r.status
        assert post({"path": f}) == 200 and post({"path": f, "reveal": True}) == 200
        assert calls == [["/usr/bin/open", os.path.realpath(f)], ["/usr/bin/open", "-R", os.path.realpath(f)]]
        assert post({"path": os.path.join(vols, "GOODDRIVE", "missing.pdf")}) == 400
        os.makedirs(os.path.join(vols, "A001")); g = os.path.join(vols, "A001", "x.pdf"); open(g, "w").write("x")
        assert post({"path": g}) == 400                                                             # an excluded volume's file is never opened by this route
    finally:
        a.shutdown()
