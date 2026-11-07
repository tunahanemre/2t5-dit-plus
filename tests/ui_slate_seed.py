"""Seeds a private DIT data folder for the slate page check (not collected by pytest): one job whose verified copy holds three fixture clips (a printed EN board, a
handwritten-style TR board, an upside-down tail board) and one with no slate; the REAL slate reader runs over it, so the thumbnails and records are real.
A person-typed scene is put on the fourth clip to show it is kept. usage: ui_slate_seed.py ROOT FIXTURE_DIR"""
import json, os, shutil, sys, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
root, fix = sys.argv[1], sys.argv[2]
os.environ.update(DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_ROLE="primary")
from dit import config, db, role, node, meta, slatereader as R
config.DATA = os.path.join(root, "data"); config.STATE_DIR = os.path.join(root, "state")
role.reset_cache(); node.reset_cache(); role.seed("primary"); config.ensure_dirs()
db._path = None; db._local = threading.local(); db.init(os.path.join(config.DATA, "dit.db"))
from helpers_lite import seed, tech
class L: pass
l = L(); l.root = root
names = ["en_marker.mp4", "tr_hand.mp4", "tail_upside_down.mp4", "no_slate_plain.mp4"]
croot = os.path.join(root, "volA", "P", "D01", "A001", "CLIPS"); os.makedirs(croot, exist_ok=True)
clips = []
for n in names:
    shutil.copy(os.path.join(fix, n), os.path.join(croot, n))
    clips.append({"rel": "CLIPS/" + n, "size": os.path.getsize(os.path.join(croot, n)), "tech": tech(24.0, 25, 1280, 720)})
clips[3]["user"] = {"scene": {"v": "TYPED-7", "ts": "2026-11-08T09:00:00.000Z", "by": 0}}
jid = seed(l, clips, pname="2026-11-DEMO-SLATE", cam="Cam A")
db.run("UPDATE job SET meta_done=1")
db.run("UPDATE clip SET meta_json=json_set(meta_json, '$.user', json(?)) WHERE job_id=? AND rel=?", (json.dumps(clips[3]["user"]), jid, clips[3]["rel"]))
w = R.Worker()
w.do_job(jid, os.path.join(root, "volA", "P", "D01", "A001"))
print(json.dumps({"job": jid, "scans": db.q("SELECT rel, found FROM slate_scan")}))
