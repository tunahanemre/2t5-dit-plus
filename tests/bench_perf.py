"""Measurement for the three perf items (not a test: pytest does not collect bench_*). Run:  DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1 ~/.2t5-dit/test-venv/bin/python tests/bench_perf.py [card_walk|sync|sweep|state]
Dataset: 20 picture cards x 300 clips (4 shooting days) + 6 sound rolls x 20 files, ~2.5 KB of meta each, written straight into a throw-away database (no media).
Works on the base and on the branch so the same numbers are printed before and after."""
import json, os, shutil, sys, tempfile, threading, time, types
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from helpers import SANDBOX
from dit import config, db, role, node, avsync, syncstatus, engine

CARDS, PER = 20, 300


def boot():
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="bench-", dir=SANDBOX)
    config.DATA = os.path.join(root, "data"); config.STATE_DIR = os.path.join(root, "state")
    role.reset_cache(); node.reset_cache(); role.seed("primary")
    config.ensure_dirs()
    db._path = None; db._local = threading.local()
    db.init(os.path.join(config.DATA, "dit.db"))
    return root


def meta(i, kind, day):
    pad = {"probe": {"streams": [{"i": k, "codec": "h264", "profile": "High", "pix": "yuv422p10le", "tags": {"timecode": "10:00:00:00", "encoder": "x" * 40}} for k in range(6)]}, "thumbs": [{"kind": k, "frame": f, "file": "%d_%s.jpg" % (i, k), "sha256": "x" * 64} for k, f in (("first", 0), ("poster", 12), ("last", 24))]}
    if kind == "video":
        tc = "%02d:%02d:%02d:00" % (10 + i // 3600 % 10, i // 60 % 60, i % 60)
        return {"schema": "2t5-dit-clip/1", "file": "C%04d.MP4" % i, "technical": {"duration": 4.0, "fps": 25, "width": 1920, "height": 1080, "codec": "h264", "timecode": tc, "audio": "pcm_s16le 1 ch", "date": "2026-11-0%dT10:%02d:00Z" % (day, i // 60 % 60)}, "camera": {"label": "CAM A"}, **pad}
    return {"schema": "2t5-dit-clip/1", "file": "S%04d.WAV" % i, "technical": {"duration": 60.0, "timecode": "10:%02d:00:00" % (i % 60)}, "sound": {"rate": 48000, "channels": 4, "bits": 24, "tc_label": "10:%02d:00:00" % (i % 60), "ixml": {"tracks": []}, "recorder": {"make": "SD", "model": "833", "serial": "SN1"}}, **pad}


def dataset():
    pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-BENCH", "T", db.now()))
    days = [db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, d + 1, "2026-11-0%d" % (d + 1))) for d in range(4)]
    cid = db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (pid, "CAM A", "Sony", "FX6"))
    jobs, n = [], 0
    def job(name, day, files):
        jid = db.run("INSERT INTO job(project_id,day_id,state,created,finished,source_name,card_label,camera_id,roll,algo,total_files,total_bytes,source_verified,source_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (pid, day, "done", db.now(), db.now(), name, name, cid, name, "xxh64", len(files), 0, 1, "/Volumes/" + name))
        rows = []
        for rel, m in files:
            rows.append((jid, rel, json.dumps(m), None))
        db.many("INSERT INTO clip(job_id,rel,meta_json,thumb) VALUES(?,?,?,?)", rows)
        db.many("INSERT INTO job_file(job_id,rel,size,src_hash,state,mtime_ns) VALUES(?,?,?,?,?,?)", [(jid, r, 1000, "h", "done", 1) for r, _m in files])
        return jid
    for c in range(CARDS):
        files = []
        for k in range(PER):
            n += 1; files.append(("CLIP/C%04d.MP4" % n, meta(n, "video", c // 5 + 1)))
        jobs.append(job("CAM%02d" % c, days[c // 5], files))
    snd = []
    for r in range(6):
        files = [("SOUND/S%04d.WAV" % (r * 20 + k), meta(r * 20 + k, "sound", 1)) for k in range(20)]
        snd.append(job("SND%02d" % r, days[r % 4], files))
    return pid, jobs, snd


def timed(fn, n=5):
    ts = []
    for _ in range(n):
        t = time.perf_counter(); fn(); ts.append((time.perf_counter() - t) * 1000)
    return "%.0f ms (min %.0f, max %.0f over %d)" % (sum(ts) / len(ts), min(ts), max(ts), n)


def card_walk():
    root = tempfile.mkdtemp(prefix="bench-card-", dir=SANDBOX)
    for c in range(1):
        for d in range(20):
            os.makedirs(os.path.join(root, "CLIP%02d" % d))
            for k in range(300):
                open(os.path.join(root, "CLIP%02d" % d, "C%04d.MP4" % k), "wb").close()
    print("card tree:", root, "(6000 files; scratch to delete)")
    print("BEFORE (copy plan walk + plug-in re-check walk, both full, side by side):")
    t = time.perf_counter(); a = threading.Thread(target=lambda: engine.list_source(root, [], deadline=time.time() + 20, cap=300000)); b = threading.Thread(target=lambda: engine.list_source(root, []))
    a.start(); b.start(); a.join(); b.join(); print("   2 walks, wall %.0f ms" % ((time.perf_counter() - t) * 1000))
    if hasattr(engine, "shared_listing"):
        engine.LIST_CACHE_REQUIRE_RO = False
        engine.SETTLE_S = 3.0
        engine.COUNTERS.update(walks=0, reused=0, low_walks=0)
        print("AFTER (copy plan walk publishes, re-check reuses; then the re-check alone at low priority):")
        t = time.perf_counter(); res = {}
        a = threading.Thread(target=lambda: res.setdefault("plan", engine.shared_listing(root, [])))
        b = threading.Thread(target=lambda: res.setdefault("rc", engine.card_changes(1, root, deadline=time.time() + 20, cap=300000, shared=True) if False else engine.shared_listing(root, None, deadline=time.time() + 20, cap=300000, low_priority=True)))
        a.start(); time.sleep(0.01); b.start(); a.join(); b.join()
        print("   walks %s, wall %.0f ms, same list: %s" % (dict(engine.COUNTERS), (time.perf_counter() - t) * 1000, res["plan"] == res["rc"]))
        engine.forget_listing(); engine.COUNTERS.update(walks=0, reused=0, low_walks=0)
        t = time.perf_counter(); engine.shared_listing(root, None, low_priority=True); print("   re-check alone (waits %.1f s for a copy that never comes, then walks at throttled IO): %.0f ms, %s" % (engine.SETTLE_S, (time.perf_counter() - t) * 1000, dict(engine.COUNTERS)))


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what == "card_walk":
        return card_walk()
    boot()
    t = time.perf_counter(); pid, jobs, snd = dataset(); print("dataset: %d picture clips + %d sound files, built in %.1f s" % (CARDS * PER, 6 * 20, time.perf_counter() - t))
    if what in ("all", "sync"):
        avsync.sweep()
        print("load_clips(project) full parse:", timed(lambda: avsync.load_clips(pid)))
        print("syncstatus.card(one picture card):", timed(lambda: syncstatus.card(jobs[3])))
        print("syncstatus.run_alerts() (all 26 cards):", timed(lambda: syncstatus.run_alerts(), 3))
    if what in ("all", "sweep"):
        def idle_pass():
            clips = avsync.load_clips(); avsync.sweep(clips=clips)
            from dit import multicam
            multicam.sweep(clips=clips)
        idle_pass()
        print("idle sweep pass (nothing changed; the worker did this every 15 s):", timed(idle_pass))
        if hasattr(avsync, "SKIPPED"):
            from dit import changetoken
            print("skip check (db_epoch):", timed(changetoken.db_epoch, 200))
    if what in ("all", "state"):
        from dit import api
        hub = types.SimpleNamespace(live=True, running={}, vols={}, keep=types.SimpleNamespace(active=False), last_wake=None, active_project=lambda: db.one("SELECT * FROM project"), active_day=lambda p, create=True: db.one("SELECT * FROM shoot_day"),
                                    pending_drives=lambda: [], system_ignored=lambda: [], assignments=lambda pid: {}, drive_roles=lambda i: [], card_awaiting=lambda v: False)
        print("api.state(hub) full answer:", timed(lambda: api.state(hub), 5))
        try:
            from dit import changetoken
            print("changetoken.state_token (the 304 path):", timed(lambda: changetoken.state_token(hub, []), 50))
        except ImportError:
            pass


if __name__ == "__main__":
    main()
