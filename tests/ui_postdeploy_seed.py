"""Seeds a PRIVATE data folder for tests/ui_postdeploy.py before its server starts: one live project with one done job, one soft-deleted ZZZ project with the test-junk jobs
(Cam A / A01 rolls A001-A003) and a proxy/dailies job. Same environment as the server (DIT_DATA, DIT_STATE_DIR ...). Raw rows through dit.db only; never a real data folder.
usage: DIT_DATA=<private> python3 tests/ui_postdeploy_seed.py"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: F401
from dit import config, db

assert "00-SANDBOX" in (config.DATA or ""), "refusing a data folder outside the sandbox: " + str(config.DATA)
db.init()
cols = {r["name"] for r in db.q("PRAGMA table_info(project)")}
for c in ("deleted_at", "restored_at"):
    if c not in cols:
        db.run("ALTER TABLE project ADD COLUMN %s TEXT" % c)
live = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-DEMO-LIVE", "DEMO", db.now()))
dead = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-ZZZ-AUTO-DELETE-DEMO", "ZZZ", db.now()))
db.run("UPDATE project SET deleted_at=? WHERE id=?", ("2026-11-08T10:00:00.000Z", dead))
cams = {}
for pid in (live, dead):
    cams[pid] = db.run("INSERT INTO camera(project_id,label) VALUES(?,?)", (pid, "Cam A"))
day_l = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (live, 1, "2026-11-09"))
day_d = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (dead, 1, "2026-11-08"))


def job(pid, day, roll, label="A01"):
    return db.run("INSERT INTO job(project_id,day_id,state,card_label,source_name,roll,camera_id,created,finished,total_files,total_bytes) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  (pid, day, "done", label, "ZZZ-CARD-" + roll, roll, cams[pid], db.now(), db.now(), 3, 2899403))


jl = job(live, day_l, "A001")
jd = [job(dead, day_d, r) for r in ("A001", "A002", "A003")]
p = db.run("INSERT INTO pjob(name,kind,preset_json,state,created) VALUES(?,?,?,?,?)", ("ZZZ proxy DEMO", "dailies", "{}", "done", db.now()))
for j in jd:
    db.run("INSERT INTO pjob_clip(pjob,job_id,rel,state) VALUES(?,?,?,?)", (p, j, "A001C001.mov", "done"))
print("seeded live job", jl, "dead jobs", jd, "pjob", p)
