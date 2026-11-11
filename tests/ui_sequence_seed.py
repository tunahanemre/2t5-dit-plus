"""Seed a private data folder for tests/ui_camera_sequence.py (not collected by pytest). Usage: ui_sequence_seed.py <root>.
One project (2026-11-SEQUENCE): an ARRI Cam A with card titles A001, A002, A004 (A003 skipped), a GoPro Cam G with "Untitled" cards. Synthetic rows only."""
import json, os, sys, threading
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
root = sys.argv[1]
from dit import config, db, role, node
config.DATA = os.path.join(root, "data"); config.STATE_DIR = os.path.join(root, "state")
role.reset_cache(); node.reset_cache(); role.seed("primary"); config.ensure_dirs()
db._path = None; db._local = threading.local(); db.init(os.path.join(config.DATA, "dit.db"))
pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-SEQUENCE", "T", db.now()))
did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-07"))
ca = db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (pid, "Cam A", "ARRI", "Alexa Mini"))
cg = db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (pid, "Cam G", "GoPro", "HERO12"))
JOBS = {}
for i, (cam, cid, label, rel) in enumerate((("A", ca, "A001", "A001C001_261107_R1AB.mov"), ("A", ca, "A002", "A002C001_261107_R1AB.mov"), ("A", ca, "A004", "A004C001_261107_R1AB.mov"),
                                           ("G", cg, "Untitled", "DCIM/100GOPRO/GX010001.MP4"), ("G", cg, "Untitled", "DCIM/100GOPRO/GX010002.MP4"))):
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,started,finished,source_name,card_label,camera_id,roll,algo,total_files,total_bytes,source_verified,source_path,source_uuid) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, did, "done", db.now(), "2026-11-07T%02d:00:00" % (8 + i), "2026-11-07T%02d:20:00" % (8 + i), "CARD_%s_%d" % (label, i), label, cid, label, "xxh64", 1, 10**9, 1, "/Volumes/CARD_%d" % i, "U-%s-%d" % (label, i)))
    JOBS["%s%d" % (label, i)] = jid
    db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state,mtime_ns) VALUES(?,?,?,?,?,?)", (jid, rel, 10**9, "h%d" % i, "done", 1000 + i))
db.set_setting("active_project_id", pid)
db.set_setting("assets_url", "http://127.0.0.1:9")
json.dump({"project": pid, "day": did, "jobs": JOBS}, open(os.path.join(root, "seed.json"), "w"))
print("seeded", JOBS)
