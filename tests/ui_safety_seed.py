"""Seed a private data folder for the card-safety + sound page scripts (not collected by pytest). Usage: ui_safety_seed.py <root>.
One project (2026-11-AVSYNC): a synced take (boom WAV + camera clip, so names and sync have real rows) and three Cam A card offloads (A01, A02, A03) with a gap between A02 and A03,
a failed and an unchecked clip, so the clearance panel, gaps and decode views run on REAL server JSON. Synthetic media only."""
import json, os, sys, threading
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
root = sys.argv[1]
from dit import config, db, role, node, avsync, clipmeta
config.DATA = os.path.join(root, "data"); config.STATE_DIR = os.path.join(root, "state")
role.reset_cache(); node.reset_cache(); role.seed("primary"); config.ensure_dirs()
db._path = None; db._local = threading.local(); db.init(os.path.join(config.DATA, "dit.db"))
import avsynth as S
from test_avsync import R, mic, sl, wav_card, cam_card


class L:
    pass


l = L(); l.root = os.path.join(root, "media"); os.makedirs(l.root, exist_ok=True)
x = S.speech(70, R, 3)
wav_card(l, "SND", x, scene="12A", take="3")
cam_card(l, "CAM", mic(sl(x, 12.36, 15)), "10:00:12:09")
cam_card(l, "CAMB", mic(sl(x, 14.6, 13), 7), "10:00:14:15")                    # a second camera on the same take, so the multicam group has two angles
avsync.sweep()

pid = db.one("SELECT id FROM project WHERE name=?", ("2026-11-AVSYNC",))["id"]
did = db.one("SELECT id FROM shoot_day WHERE project_id=?", (pid,))["id"]
cid = db.run("INSERT INTO camera(project_id,label,brand,model,operator) VALUES(?,?,?,?,?)", (pid, "Cam A", "Sony", "FX6", "Ayse"))
db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (pid, "Cam B", "Sony", "FX3"))
MP = "PRIVATE/M4ROOT/CLIP/C%04d.MP4"
JOBS = {}
for i, (label, nums) in enumerate((("A01", (1, 2, 3)), ("A02", (4, 5, 6)), ("A03", (10, 11, 12)))):
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,started,finished,source_name,card_label,camera_id,roll,algo,total_files,total_bytes,source_verified,source_path,source_uuid) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, did, "done", db.now(), "2026-11-07T%02d:00:00" % (8 + i), "2026-11-07T%02d:20:00" % (8 + i), "CARD_" + label, label, cid, label, "xxh64", len(nums), 3 * 10**9, 1, "/Volumes/CARD_" + label, "U-" + label))
    JOBS[label] = jid
    for r in ("A", "B"):
        db.run("INSERT INTO job_dest(job_id,role,root,state,rel_dir,verified_files,mhl_ok,mhl_path,finished) VALUES(?,?,?,?,?,?,?,?,?)", (jid, r, os.path.join(l.root, "vol" + r), "complete", "P/D01/" + label, len(nums), 1, "ascmhl/0001.mhl", "2026-11-07T%02d:20:00" % (8 + i)))
    for n in nums:
        rel = MP % n
        db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state,mtime_ns) VALUES(?,?,?,?,?,?)", (jid, rel, 10**9, "h%d" % n, "done", 1000 + n))
        for r in ("A", "B"):
            db.run("INSERT INTO job_file_dest(job_id,rel,role,state,hash) VALUES(?,?,?,?,?)", (jid, rel, r, "verified", "h%d" % n))
        m = {"schema": "2t5-dit-clip/1", "file": rel, "size": 10**9, "technical": {"width": 3840, "height": 2160, "fps": 25, "codec": "XAVC"}, "camera": {"label": "Cam A"}, "thumbs": [],
             "checksum": {"algo": "xxh64", "value": "h%d" % n}, "source_path": "/Volumes/CARD_%s/%s" % (label, rel), "copy_paths": {}}
        if label == "A01":
            m["decode"] = {"v": 1, "state": "ok", "at": db.now(), "from": "A", "family": "ffmpeg", "first": {"frame": 0, "state": "ok"}, "last": {"frame": 99, "state": "ok"}}
        if label == "A02":
            m["decode"] = ({"v": 1, "state": "failed", "at": db.now(), "from": "A", "family": "ffmpeg", "first": {"frame": 0, "state": "failed", "msg": "Invalid data found when processing input"}, "last": {"frame": 99, "state": "ok"}}
                           if n == 5 else {"v": 1, "state": "ok", "at": db.now(), "from": "A", "family": "ffmpeg", "first": {"frame": 0, "state": "ok"}, "last": {"frame": 99, "state": "ok"}})
        db.run("INSERT INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (jid, rel, json.dumps(m)))
    clipmeta.store_counts(jid)
db.run("UPDATE job SET meta_done=1 WHERE id IN (%s)" % ",".join(str(v) for v in JOBS.values())) if "meta_done" in [c["name"] for c in db.q("PRAGMA table_info(job)")] else None
db.set_setting("active_project_id", pid)
db.set_setting("assets_url", "http://127.0.0.1:9")
json.dump({"project": pid, "day": did, "camera": cid, "jobs": JOBS}, open(os.path.join(root, "seed.json"), "w"))
print("seeded", JOBS)
