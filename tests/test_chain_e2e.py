import os, time, json
from conftest import new_project, drive, card, plug
from helpers import wait_for, tree_hash, tree_listing
from dit import db, notify


def job(w):
    return db.q("SELECT * FROM job ORDER BY id DESC")


def test_plug_in_alone_makes_two_verified_copies_and_a_report(w):
    new_project(w)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    name = card(w, "CAMA_A001")
    # register the card so identity is 'known': card <-> Cam A
    from dit import projects
    projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name="CAMA_A001")
    before = None
    mp = plug(w, name)                     # <- the ONLY input
    j = wait_for(lambda: (job(w) or [None])[0] if job(w) and job(w)[0]["state"] in ("done", "failed", "one_copy", "attention") else None, 120, what="job to finish")
    assert j["state"] == "done", j
    assert j["unsafe"] == 0
    d = {x["role"]: x for x in db.q("SELECT * FROM job_dest WHERE job_id=?", (j["id"],))}
    assert d["A"]["state"] == d["B"]["state"] == "complete"
    assert d["A"]["mhl_ok"] == 1 and d["B"]["mhl_ok"] == 1
    # both copies identical to the card, byte for byte
    ra, rb = os.path.join(a, d["A"]["rel_dir"]), os.path.join(b, d["B"]["rel_dir"])
    skip = ("ascmhl",)
    assert tree_hash(ra, skip) == tree_hash(rb, skip)
    la, lc = set(tree_listing(ra)), set(tree_listing(mp))
    assert la - {"ascmhl/"} - {x for x in la if x.startswith("ascmhl/")} == {x for x in lc if not x.startswith((".Spotlight", ".fseventsd", ".Trashes", ".metadata", ".TemporaryItems")) and "/._" not in "/" + x}, (la ^ lc)
    # reports exist, on disk and on the drives
    # the job flips to done first and the reports follow a moment later (best effort, they never change the copy's status): wait for them
    wait_for(lambda: {r["fmt"] for r in db.q("SELECT fmt FROM report WHERE level='card'")} >= {"html", "pdf", "csv", "json"}, 60, what="card reports")
    reps = db.q("SELECT * FROM report WHERE level='card'")
    assert {r["fmt"] for r in reps} >= {"html", "pdf", "csv", "json"}
    proj = db.one("SELECT name FROM project")["name"]
    assert os.path.isdir(os.path.join(a, proj, "01-DOCs", "DIT-REPORTs", "card"))
    # per-file metadata beside the camera folders, not inside
    meta_dir = os.path.join(a, os.path.dirname(d["A"]["rel_dir"]), "_METADATA", os.path.basename(d["A"]["rel_dir"]))
    assert any(f.endswith(".json") for _, _, fs in os.walk(meta_dir) for f in fs), meta_dir
    # safe to eject message went out once
    wait_for(lambda: any("safe to eject" in t and t.startswith("✅ ") for t in w.tg.texts()), 30, what="telegram")
