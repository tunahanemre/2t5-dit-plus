"""Fix round after the technical critic's bug audit (2026-11-07). Each test failed before its fix. Sandbox only."""
import os, time
from conftest import new_project, drive, plug, card
from helpers import wait_for
from dit import db, projects


def test_c1_resumed_one_copy_job_with_new_clips_reaches_both_copies(w):
    new_project(w); a = drive(w, "DRV_A", "A")
    n = card(w, "CAMA_A001", clips=2, size_kb=300); projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name=n)
    plug(w, n)
    wait_for(lambda: (x := db.q("SELECT * FROM job")) and x[0]["state"] == "one_copy" and x[0], 90, what="one_copy")
    time.sleep(2); w.imgs.detach(n); time.sleep(1)
    def add(mp):
        open(os.path.join(mp, "PRIVATE", "M4ROOT", "CLIP", "C0099.MP4"), "wb").write(os.urandom(200000))
    w.imgs.prefill(n, add)                       # one more clip on the SAME card (same volume UUID, not formatted)
    b = drive(w, "DRV_B", "B")
    plug(w, n)
    j = wait_for(lambda: (x := db.q("SELECT * FROM job")) and x[0]["state"] in ("done", "attention", "failed", "mhl_error") and x[0], 120, what="final")
    assert j["state"] == "done", (j["state"], j["reason"])
    for role, mp in (("A", a), ("B", b)):
        d = db.one("SELECT * FROM job_dest WHERE job_id=? AND role=?", (j["id"], role))
        assert os.path.exists(os.path.join(mp, d["rel_dir"], "PRIVATE/M4ROOT/CLIP/C0099.MP4")), "copy %s lacks the new clip" % role

