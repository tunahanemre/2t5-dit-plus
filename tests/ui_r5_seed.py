"""Seeds a private DIT data folder for the round-5 page checks (not collected by pytest): two cards of clips with real thumbnails, slate fields written by two
different Macs, a mixed 24 / 25 fps clip, and a job in the mhl_error state. usage: ui_r5_seed.py ROOT"""
import json, os, sys, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
root = sys.argv[1]
os.environ.update(DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_ROLE="primary")
from dit import config, db, role, node, group, slate
config.DATA = os.path.join(root, "data"); config.STATE_DIR = os.path.join(root, "state")
role.reset_cache(); node.reset_cache(); role.seed("primary"); config.ensure_dirs()
db._path = None; db._local = threading.local(); db.init(os.path.join(config.DATA, "dit.db"))
from helpers_lite import seed, tech
class L: pass
l = L(); l.root = root
NAMES = ["A001_C001", "A001_C002", "A001_C003", "A001_C004", "A001_C005", "A001_C006"]
clips = [{"rel": "CLIPS/%s.mov" % n, "size": 900_000_000 + i * 70_000_000, "tech": tech(12.0 + i, fps=24 if i == 3 else 25, w=3840, h=2160, codec="ProRes 422 HQ", tc="10:%02d:00:00" % i, reel="A001")} for i, n in enumerate(NAMES)]
j1 = seed(l, clips, pname="2026-11-DEMO-SPOT", cam="Cam A")
l.root = os.path.join(root, "second"); os.makedirs(l.root, exist_ok=True)
c2 = [{"rel": "CLIPS/B002_C%03d.mov" % i, "size": 400_000_000, "tech": tech(8.0, fps=25, w=1920, h=1080, codec="h264", tc="11:00:%02d:00" % i, reel="B002")} for i in range(1, 5)]
j2 = seed(l, c2, pname="2026-11-DEMO-SECOND", cam="Cam B", job_state="mhl_error")
group.make_group("MacBook", "127.0.0.1:2599")
db.run("INSERT INTO grp_member(slot,uuid,name,url,joined) VALUES(?,?,?,?,?)", (1, "u-mini", "Mac mini", "100.64.0.2:2560", db.now()))
slate.set_fields(j1, clips[0]["rel"], {"scene": "12", "shot": "A", "take": "3", "rating": 4, "label": "Green", "caption": "Wide, rain on the window"})
slate.set_fields(j1, clips[1]["rel"], {"scene": "12", "shot": "B", "take": "1", "flag": True, "comment": "Focus soft in the last second"})
# a field written by the other Mac, newer than anything above
m = json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (j1, clips[0]["rel"]))["meta_json"])
m["user"]["comment"] = {"v": "Director likes this one", "ts": "2099-01-01T00:00:00.000Z", "by": 1}
db.run("UPDATE clip SET meta_json=? WHERE job_id=? AND rel=?", (json.dumps(m), j1, clips[0]["rel"]))
db.run("UPDATE job SET reason=? WHERE id=?", ("MHL error: both copies are verified byte for byte, but the ASC MHL for copy B is missing or failed its check. Not marked safe.", j2))
db.run("UPDATE job SET meta_done=1")           # else the server rebuilds the clip records from the (fake) copy folders at start
print(json.dumps({"j1": j1, "j2": j2, "project1": db.one("SELECT project_id p FROM job WHERE id=?", (j1,))["p"], "day1": db.one("SELECT day_id d FROM job WHERE id=?", (j1,))["d"]}))
