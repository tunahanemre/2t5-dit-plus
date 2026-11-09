"""Perf round (2026-11-09): perf-05 one card walk shared by the copy plan and the plug-in re-check, perf-07 a change token for the polls and the sweep worker,
perf-08 card() reads only what it needs. Synthetic data only (helpers_lite); no disk images."""
import ctypes, json, os, subprocess, sqlite3, sys, threading, time, types, urllib.request, urllib.error
import pytest
from helpers_lite import lite, seed, tech
from helpers import SANDBOX
from dit import avsync, changetoken, clearance, db, engine, names, syncstatus
import server


# ===================================================================================================================== perf-05
@pytest.fixture
def card_tree(lite, monkeypatch):
    root = os.path.join(lite.root, "CARD")
    for d in range(3):
        os.makedirs(os.path.join(root, "CLIP%d" % d))
        for k in range(20):
            open(os.path.join(root, "CLIP%d" % d, "C%03d.MP4" % k), "wb").write(b"x")
    open(os.path.join(root, "CLIP0", "._C000.MP4"), "wb").write(b"x")             # a macOS host artefact: skipped, but reported
    walks = []
    real = engine.list_source
    def counting(r, skipped=None, deadline=None, cap=None, pause_every=0):
        walks.append(pause_every)
        return real(r, skipped, deadline, cap, pause_every)
    monkeypatch.setattr(engine, "list_source", counting)
    monkeypatch.setattr(engine, "LIST_CACHE_REQUIRE_RO", False)           # the sandbox is not a read-only card
    monkeypatch.setattr(engine, "SETTLE_S", 0.3)
    engine.forget_listing()
    engine.COUNTERS.update(walks=0, reused=0, low_walks=0)
    yield root, walks
    engine.forget_listing()


def test_plan_walk_then_recheck_is_one_walk(card_tree):
    root, walks = card_tree
    sk = []
    plan = engine.shared_listing(root, sk)
    rc = engine.shared_listing(root, None, deadline=time.time() + 5, cap=1000, low_priority=True)
    assert len(walks) == 1 and plan == rc and len(plan) == 60 and sk == ["CLIP0/._C000.MP4"]
    assert engine.COUNTERS["walks"] == 1 and engine.COUNTERS["reused"] == 1


def test_recheck_started_first_waits_for_the_copy_plan_and_reuses_its_walk(card_tree):
    root, walks = card_tree
    out = {}
    # a plan walk that is still running when the re-check arrives: the re-check must wait for it, not start its own
    t_plan = threading.Thread(target=lambda: out.setdefault("plan", engine.shared_listing(root, [])))
    ev = threading.Event()
    real_walk = engine.list_source
    def held(*a, **k):
        ev.wait(3)
        return real_walk(*a, **k)
    engine.list_source = held
    try:
        t_plan.start(); time.sleep(0.1)
        t_rc = threading.Thread(target=lambda: out.setdefault("rc", engine.shared_listing(root, None, deadline=time.time() + 5, low_priority=True)))
        t_rc.start(); time.sleep(0.1); ev.set(); t_plan.join(); t_rc.join()
    finally:
        engine.list_source = real_walk
    assert out["plan"] == out["rc"] and len(walks) == 1 and engine.COUNTERS["walks"] == 1 and engine.COUNTERS["low_walks"] == 0


def test_recheck_alone_walks_once_at_low_priority_and_the_copy_then_reuses_it(card_tree):
    root, walks = card_tree
    rc = engine.shared_listing(root, None, low_priority=True)
    assert walks == [1000] and engine.COUNTERS["low_walks"] == 1           # paused every so often, throttled disk priority
    sk = []
    plan = engine.shared_listing(root, sk)
    assert plan == rc and len(walks) == 1 and sk == ["CLIP0/._C000.MP4"]


def test_a_changed_card_a_writable_card_and_an_old_walk_are_never_reused(card_tree, monkeypatch):
    root, walks = card_tree
    engine.shared_listing(root, [])
    real_tok = engine._token
    monkeypatch.setattr(engine, "_token", lambda r: ("another card in the same mount point",))      # a different volume at the same path: its identity differs
    got = engine.shared_listing(root, [])
    assert len(walks) == 2
    monkeypatch.setattr(engine, "_token", real_tok)
    engine.shared_listing(root, [])
    assert len(walks) == 3                                                          # the walk kept for the other card is not the real card's
    monkeypatch.setattr(engine, "LIST_CACHE_REQUIRE_RO", True)                      # a writable card could change at any moment
    engine.forget_listing(); walks.clear()
    engine.shared_listing(root, []); engine.shared_listing(root, [])
    assert len(walks) == 2
    monkeypatch.setattr(engine, "LIST_CACHE_REQUIRE_RO", False)
    engine.forget_listing(); walks.clear()
    engine.shared_listing(root, []); time.sleep(0.12)
    engine.shared_listing(root, [], max_age=0.05)
    assert len(walks) == 2


def test_the_copy_plan_and_the_plug_in_check_use_the_shared_walk(card_tree, lite):
    src = open(os.path.join(os.path.dirname(__file__), "..", "dit", "engine.py")).read()
    assert "files = shared_listing(self.source, skipped)" in src and "shared_listing(source, None, deadline=deadline, cap=cap, low_priority=True) if shared" in src
    assert "shared=True" in open(os.path.join(os.path.dirname(__file__), "..", "dit", "clearance.py")).read()
    root, walks = card_tree
    jid = seed(lite, [{"rel": "CLIP0/C000.MP4", "size": 1, "tech": tech()}]) or lite.jid
    db.run("UPDATE job SET source_path=? WHERE id=?", (root, lite.jid))
    engine.shared_listing(root, [])                                                  # what the job's plan did a moment ago
    v = {"mount": root}
    clearance.plug_check(types.SimpleNamespace(), v, lite.jid)
    assert len(walks) == 1 and v["recheck"]["state"] in ("new_files", "changed_files", "clean")


def test_low_io_policy_is_applied_on_the_thread_and_restored():
    if sys.platform != "darwin":
        pytest.skip("macOS only")
    libc = ctypes.CDLL(None); before = libc.getiopolicy_np(0, 2)
    with engine.low_io() as l:
        assert l.applied and libc.getiopolicy_np(0, 2) == 3
    assert libc.getiopolicy_np(0, 2) == before


# ===================================================================================================================== perf-07
def test_every_write_path_moves_the_token_and_reads_do_not(lite):
    seed(lite, [{"rel": "A.mov", "size": 1, "tech": tech()}])
    e = changetoken.db_epoch()
    db.q("SELECT * FROM clip"); db.one("SELECT 1"); db.get_setting("x", 1)
    assert changetoken.db_epoch() == e                                               # reads never move it
    steps = [
        ("db.run", lambda: db.run("UPDATE job SET notes='a' WHERE id=?", (lite.jid,))),
        ("db.many", lambda: db.many("UPDATE job SET notes=? WHERE id=?", [("b", lite.jid)])),
        ("db.tx", lambda: db.tx(lambda c: c.execute("UPDATE job SET notes='c' WHERE id=?", (lite.jid,)))),
        ("db.update_meta (a clip edit)", lambda: db.update_meta(lite.jid, "A.mov", lambda m: m.update(edited=1))),
        ("db.set_setting", lambda: db.set_setting("perf_probe", 1)),
        ("names.set_name", lambda: names.set_name(lite.pid, "angle", names.cam_ref("Cam A"), 0, "Wide")),
        ("another thread", lambda: (lambda t: (t.start(), t.join()))(threading.Thread(target=lambda: db.run("UPDATE job SET notes='t' WHERE id=?", (lite.jid,))))),
        ("a replication apply / any other connection", lambda: (lambda c: (c.execute("UPDATE job SET notes='peer' WHERE id=?", (lite.jid,)), c.commit(), c.close()))(sqlite3.connect(db._path, timeout=10))),
        ("another process", lambda: subprocess.run([sys.executable, "-I", "-c", "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute(\"UPDATE job SET notes='proc' WHERE id=?\", (sys.argv[2],)); c.commit()", db._path, str(lite.jid)], check=True)),
    ]
    for name, fn in steps:
        before = changetoken.db_epoch()
        fn()
        assert changetoken.db_epoch() != before, name
    before = changetoken.db_epoch()
    try:
        db.tx(lambda c: (c.execute("UPDATE job SET notes='rolled' WHERE id=?", (lite.jid,)), 1 / 0))
    except ZeroDivisionError:
        pass
    assert changetoken.db_epoch() == before                                          # a rolled-back write changed nothing
    before = changetoken.db_epoch(); changetoken.touch()
    assert changetoken.db_epoch() != before


def http(port, path, inm=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), headers={"If-None-Match": inm} if inm else {})
    try:
        with urllib.request.urlopen(r, timeout=20) as x:
            return x.status, x.headers.get("ETag"), x.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("ETag"), e.read()


@pytest.fixture
def web(lite, monkeypatch):
    seed(lite, [{"rel": "A.mov", "size": 1, "tech": tech()}])
    hub = types.SimpleNamespace(live=True, running={}, vols={}, keep=types.SimpleNamespace(active=False), last_wake=None, active_project=lambda: db.one("SELECT * FROM project"), active_day=lambda p, create=True: None,
                                pending_drives=lambda: [], system_ignored=lambda: [], assignments=lambda pid: {}, drive_roles=lambda i: [], card_awaiting=lambda v: False)
    server.HUB = hub
    calls = {"state": 0}
    real = server.api.state
    def counting(h):
        calls["state"] += 1
        return real(h)
    monkeypatch.setattr(server.api, "state", counting)
    s = server.serve("127.0.0.1", 0, server.Handler)
    server._STATE_TAGS.clear()
    yield lite, hub, s.server_address[1], calls
    s.shutdown()


def test_state_answers_304_without_doing_the_work_until_something_moves(web):
    l, hub, port, calls = web
    s1, tag, _b = http(port, "/api/state")
    assert s1 == 200 and tag and calls["state"] == 1
    from dit import gaps
    for _ in range(100):                                                             # the first answer starts the gap report warming in the background: that IS a change of the answer ("Gaps: checking" -> "Gaps: none")
        if not gaps._WARMING:
            break
        time.sleep(0.05)
    s1b, tag, _b = http(port, "/api/state", tag)
    n0 = calls["state"]
    s2, tag2, b2 = http(port, "/api/state", tag)
    assert s2 == 304 and tag2 == tag and b2 == b"" and calls["state"] == n0          # api.state() was NOT run
    db.run("UPDATE project SET notes='x' WHERE id=?", (l.pid,))                      # a database write (any route, sweep, replication apply)
    s3, tag3, _ = http(port, "/api/state", tag)
    assert s3 == 200 and calls["state"] == n0 + 1
    s4, _t, _ = http(port, "/api/state", tag3)
    assert s4 == 304 and calls["state"] == n0 + 1
    hub.vols["/Volumes/X"] = {"kind": "card", "name": "X", "mount": "/Volumes/X"}      # a volume appears: memory, not the database
    s5, tag5, _ = http(port, "/api/state", tag3)
    assert s5 == 200 and calls["state"] == n0 + 2 and tag5 != tag3
    hub.running[1] = {"progress": types.SimpleNamespace(snapshot=lambda: {})}
    n = calls["state"]
    http(port, "/api/state", tag5); http(port, "/api/state", tag5)
    assert calls["state"] == n + 2                                                   # a running copy: every poll is a full answer
    hub.running.clear()


def test_pure_database_routes_answer_304_from_the_token(web):
    l, hub, port, calls = web
    s1, tag, b1 = http(port, "/api/sync/unmatched")
    assert s1 == 200 and tag
    s2, _t, b2 = http(port, "/api/sync/unmatched", tag)
    assert s2 == 304 and b2 == b""
    names.set_name(l.pid, "angle", names.cam_ref("Cam A"), 0, "Wide")               # the names route's write path
    assert http(port, "/api/sync/unmatched", tag)[0] == 200
    s3, tag3, _ = http(port, "/api/names?project_id=%d" % l.pid)
    assert s3 == 200 and http(port, "/api/names?project_id=%d" % l.pid, tag3)[0] == 304
    assert http(port, "/api/names?project_id=%d" % (l.pid + 0), tag3.replace("c", "d", 1))[0] == 200            # another tag is a miss
    db.update_meta(l.jid, "A.mov", lambda m: m.update(user={"scene": {"v": "9", "src": "x"}}))               # an in-place clip edit
    assert http(port, "/api/names?project_id=%d" % l.pid, tag3)[0] == 200
    assert http(port, "/api/alerts")[1] is None                                       # routes that read memory (Telegram queue) are NOT conditional


def test_the_sweep_worker_skips_a_pass_when_nothing_changed(lite, monkeypatch):
    seed(lite, [{"rel": "A.mov", "size": 1, "tech": tech()}])
    passes = []
    monkeypatch.setattr(avsync, "sweep", lambda *a, **k: passes.append("s") or 0)
    from dit import multicam
    monkeypatch.setattr(multicam, "sweep", lambda *a, **k: passes.append("m") or 0)
    from dit import power
    monkeypatch.setattr(power, "gate", lambda light=True: (True, ""))
    class Ev:
        def __init__(self): self.flag = False
        def wait(self, t): time.sleep(0.03); f = self.flag; return f
        def clear(self): self.flag = False
        def set(self): self.flag = True
    ev = Ev()
    monkeypatch.setattr(avsync, "_wake", ev)
    w = avsync.Worker(types.SimpleNamespace(live=True, running={}))
    skipped0 = avsync.SKIPPED["n"]
    t = threading.Thread(target=w.run, daemon=True); t.start()
    time.sleep(0.4)
    assert passes == ["s", "m"] and avsync.SKIPPED["n"] > skipped0                  # one real pass, then idle passes skipped
    db.run("UPDATE job SET notes='moved' WHERE id=?", (lite.jid,))
    time.sleep(0.3)
    assert passes == ["s", "m"] * 2                                                  # a commit: one more pass
    ev.set(); time.sleep(0.2)
    assert passes == ["s", "m"] * 3                                                  # an explicit wake always runs
    w.stop(); t.join(2)


# ===================================================================================================================== perf-08
def two_cards(lite):
    """Two picture cards on two days + one sound card; returns (pid, [job ids])."""
    seed(lite, [{"rel": "CLIP/C%03d.mov" % i, "size": 1, "tech": tech(tc="10:00:%02d:00" % i)} for i in range(5)])
    pid = lite.pid
    d2 = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 2, "2026-11-08"))
    j2 = db.run("INSERT INTO job(project_id,day_id,state,created,source_name,card_label,roll,algo,total_files,total_bytes,source_verified,source_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (pid, d2, "done", db.now(), "B001", "B001", "B001", "xxh64", 3, 0, 1, "/Volumes/B"))
    for i in range(3):
        db.run("INSERT INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (j2, "CLIP/D%03d.mov" % i, json.dumps({"file": "D%03d.mov" % i, "technical": tech(tc="11:00:%02d:00" % i)})))
    j3 = db.run("INSERT INTO job(project_id,day_id,state,created,source_name,card_label,roll,algo,total_files,total_bytes,source_verified,source_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (pid, lite.did, "done", db.now(), "SND1", "SND1", "SND1", "xxh64", 2, 0, 1, "/Volumes/S"))
    for i in range(2):
        db.run("INSERT INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (j3, "S%d.WAV" % i, json.dumps({"file": "S%d.WAV" % i, "technical": {"duration": 30}, "sound": {"rate": 48000, "channels": 2, "tc_label": "10:00:00:00", "recorder": {"serial": "A"}}})))
    return pid, [lite.jid, j2, j3]


def test_scoped_loaders_return_exactly_what_the_full_load_does(lite):
    pid, jobs = two_cards(lite)
    full = avsync.load_clips(pid)
    assert [c["key"] for c in avsync.load_clips(pid, sound_only=True)] == [c["key"] for c in full if c["kind"] == "sound"] and len(full) == 10
    ks = [full[0]["key"], full[-1]["key"], (999, "nope")]
    assert [c["key"] for c in avsync.load_clips(keys=ks)] == [full[0]["key"], full[-1]["key"]]
    assert [c["key"] for c in avsync.load_clips(job_id=jobs[1])] == [c["key"] for c in full if c["job_id"] == jobs[1]]
    assert avsync.any_clip_of_kind(pid, "video") and avsync.any_clip_of_kind(pid, "sound")
    p2 = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("empty", "T", db.now()))
    assert not avsync.any_clip_of_kind(p2, "video") and not avsync.any_clip_of_kind(p2, "sound")
    # a sound file by extension only (no "sound" key) and a picture whose JSON merely mentions the word are classified by kind_of, not by the prefilter
    db.run("INSERT INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (jobs[2], "R.wav", json.dumps({"file": "R.wav", "technical": {}})))
    db.run("INSERT INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (jobs[0], "CLIP/Z.mov", json.dumps({"file": "Z.mov", "technical": tech(), "note": "\"sound\": none"})))
    assert [c["rel"] for c in avsync.load_clips(pid, sound_only=True)] == [c["rel"] for c in avsync.load_clips(pid) if c["kind"] == "sound"]


def test_card_and_health_never_load_the_whole_project(lite, monkeypatch):
    pid, jobs = two_cards(lite)
    avsync.sweep()
    calls, parsed = [], []
    real_load, real_row = avsync.load_clips, avsync._clip_row
    monkeypatch.setattr(avsync, "load_clips", lambda project_id=None, job_id=None, keys=None, sound_only=False: (calls.append((project_id, job_id, None if keys is None else len(keys), sound_only)), real_load(project_id, job_id, keys, sound_only))[1])
    monkeypatch.setattr(avsync, "_clip_row", lambda r, want=None: (parsed.append(r["rel"]), real_row(r, want))[1])
    st = syncstatus.card(jobs[0])
    assert st["video"]["clips"] == 5 and st["job_id"] == jobs[0]
    assert all(c[1] is not None or c[2] is not None or c[3] for c in calls), calls                      # job-scoped, key-scoped or sound-only: never "the whole project"
    assert not any(r.startswith("CLIP/D") for r in parsed)                                              # the other card's pictures were not even parsed
    calls.clear(); parsed.clear()
    syncstatus.health(day_id=2, project_id=pid)
    assert all(c[2] is not None for c in calls) and not parsed or all(not r.startswith("CLIP/C") for r in parsed)


def test_card_status_is_the_same_as_before_for_matched_waiting_and_unmatched(lite):
    """Equivalence with the old whole-project implementation on a scene with every state."""
    from test_avsync import R, mic, sl, wav_card, cam_card
    import avsynth as S
    x = S.speech(70, R, 21)
    wj, wr = wav_card(lite, "SND", x)
    vj, vr = cam_card(lite, "CAM", mic(sl(x, 12.36, 20), 3), "10:00:12:09")
    uj, ur = cam_card(lite, "CAMU", mic(S.speech(10, R, 55), 1), "03:00:00:00", creation="2026-11-07T03:00:00Z")
    avsync.sweep()
    def old_card(job_id):
        j = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        clips = avsync.load_clips(j["project_id"])
        mine = [c for c in clips if c["job_id"] == job_id]
        idx = avsync.link_index()
        return {"matched": sum(1 for c in mine if c["kind"] == "video" and (idx["video"].get(c["key"]) or {}).get("state") == "matched"), "n": len([c for c in mine if c["kind"] == "video"]),
                "sound_matched": sum(1 for c in mine if c["kind"] == "sound" and (idx["sound"].get(c["key"]) or {}).get("state") == "matched")}
    for jid in (vj, uj, wj):
        o, n = old_card(jid), syncstatus.card(jid)
        assert (n["video"]["clips"], n["video"]["matched"], n["sound"]["matched"]) == (o["n"], o["matched"], o["sound_matched"]), jid
    assert syncstatus.card(vj)["video"]["matched"] == 1 and syncstatus.card(uj)["video"]["matched"] == 0
