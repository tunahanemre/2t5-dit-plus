"""Seed a private data folder for tests/ui_relink.py: two 'drives' (plain folders) with REAL playable clips, copied the way an offload leaves them (xxh64 on record, thumbnails).
Usage: ui_relink_seed.py <root>. Not collected by pytest."""
import json, os, sys, threading
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
root = sys.argv[1]
from dit import config, db, role, node, engine, meta
config.DATA = os.path.join(root, "data"); config.STATE_DIR = os.path.join(root, "state")
role.reset_cache(); node.reset_cache(); role.seed("primary"); config.ensure_dirs()
db._path = None; db._local = threading.local(); db.init(os.path.join(config.DATA, "dit.db"))
from helpers import make_clip
from helpers_lite import jpeg

UUID = "AAAAAAAA-1111-2222-3333-444444444444"
pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-RELINK", "T", db.now()))
db.set_setting("active_project_id", pid)
did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-11"))
cid = db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (pid, "Cam A", "Sony", "FX6"))
mnt = os.path.join(root, "mnt")
src = os.path.join(root, "src.mp4")
make_clip(src, seconds=1)
data = open(src, "rb").read()
tech = meta.probe(src)


def job(drive, rel_dir, names, uuid, pad=0):
    drv = db.run("INSERT INTO drive(name,volume_uuid,first_seen) VALUES(?,?,?)", (drive, uuid, db.now()))
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,card_label,camera_id,roll,algo,total_files,total_bytes,source_verified,source_name) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, did, "done", db.now(), "A001", cid, "A001", "xxh64", len(names), len(data) * len(names), 1, "CARD_A001"))
    db.run("INSERT INTO job_dest(job_id,role,drive_id,root,state,rel_dir,verified_files) VALUES(?,?,?,?,?,?,?)", (jid, "A", drv, os.path.join(mnt, drive), "complete", rel_dir, len(names)))
    for i, n in enumerate(names):
        body = data + (b"\0" * (pad + i * 7))                      # a different size per clip (the tail is ignored by every reader)
        p = os.path.join(mnt, drive, rel_dir, n)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(body)
        h = engine.hash_file(p, "xxh64")
        db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state,mtime_ns) VALUES(?,?,?,?,?,?)", (jid, n, len(body), h, "done", 1))
        db.run("INSERT INTO job_file_dest(job_id,rel,role,state,hash) VALUES(?,?,?,?,?)", (jid, n, "A", "verified", h))
        th = jpeg(os.path.join(root, "thumbs", str(jid), n + ".jpg"), (40 + 60 * i, 120, 80))
        m = {"schema": "2t5-dit-clip/1", "file": n, "name": n, "size": len(body), "technical": tech, "camera": {"label": "Cam A"}, "checksum": {"algo": "xxh64", "value": h},
             "thumbs": [{"kind": "poster", "frame": 0, "sha256": "x", "w": 440, "file": os.path.basename(th)}], "thumb_mode": "fpl"}
        db.run("INSERT INTO clip(job_id,rel,meta_json,thumb) VALUES(?,?,?,?)", (jid, n, json.dumps(m), th))
    return jid


j1 = job("DRV-A", "P/D01/A001", ["A001C001.mp4", "A001C002.mp4", "A001C003.mp4"], UUID)
j2 = job("DRV-B", "P/D01/B001", ["B001C001.mp4"], "BBBBBBBB-1111-2222-3333-444444444444", pad=101)
db.set_setting("make_proxies", False)
print(json.dumps({"j1": j1, "j2": j2, "pid": pid, "mnt": mnt}))
