"""Round 4 group 9: offload guard rails (free-space reserve, partial / duplicate switches, MHL error state with Retry, per-job log, MHL never empty)."""
import json, os, time
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import db, projects, mhl, joblog, choice, dupcard

FINAL = ("done", "failed", "one_copy", "attention", "blocked", "mhl_error")


def reg(w, cardname, label="A01", cam="Cam A", op="Ayse"):
    return projects.add_card(w.pid, w.cams[cam], label, op, volume_name=cardname)


def job_in(w, n, states=FINAL, timeout=150):
    return wait_for(lambda: (db.q("SELECT * FROM job ORDER BY id")[n - 1] if len(db.q("SELECT * FROM job")) >= n and db.q("SELECT * FROM job ORDER BY id")[n - 1]["state"] in states else None), timeout, what="job %d in %s" % (n, states))


def dest(jid, role):
    return db.one("SELECT * FROM job_dest WHERE job_id=? AND role=?", (jid, role))


def test_free_space_reserve_per_destination(w):
    new_project(w); drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    db.set_setting("reserve_gb_by_role", {"B": 1.0})                 # B (a 96 MB image) cannot leave 1 GB free; A has no reserve
    n = card(w, "CAMA_A001"); reg(w, n); plug(w, n)
    j = job_in(w, 1)
    assert j["state"] == "one_copy"
    assert dest(j["id"], "A")["state"] == "complete"
    r = dest(j["id"], "B")["reason"]
    assert "Free After Copy" in r and "1.00 GB reserve" in r, r
    assert "Free After Copy" in joblog.build(j["id"]) or "reserve" in joblog.build(j["id"])


def test_duplicate_and_partial_switches(w):
    new_project(w); dr_a = drive(w, "DRV_A", "A"); dr_b = drive(w, "DRV_B", "B")
    n = card(w, "CAMA_A001"); reg(w, n); plug(w, n)
    j1 = job_in(w, 1, ("done",))
    nfiles = db.one("SELECT COUNT(*) c FROM job_file WHERE job_id=?", (j1["id"],))["c"]
    # all files known + duplicates off: blocked, says why
    db.set_setting("allow_duplicates", False)
    # since the SAME card plugged again in the SAME project is held ("already copied") and no second job starts by itself; a second full job for it exists only through the typed
    # "Copy again", and that job is an intended copy. The duplicate switch guards a second full job WITHOUT that recorded reason (what the old click made, tests/test_already_copied.py
    # make_duplicate): make that job, then run it again with duplicates off.
    w.imgs.detach(n); time.sleep(2.5); mp = plug(w, n)
    wait_for(lambda: w.hub.vols.get(mp, {}).get("already_copied"), 90, what="the card held as already copied")
    w.hub.copy_again(w.hub.vols[mp].get("drive_key") or choice.make_key(w.hub.vols[mp]), mp, "test: a second full job")
    j2 = job_in(w, 2, ("done",))
    gj = json.loads(j2["guess_json"]); gj.pop(dupcard.GUESS_AGAIN); db.run("UPDATE job SET guess_json=? WHERE id=?", (json.dumps(gj), j2["id"]))
    db.run("DELETE FROM job_file WHERE job_id=?", (j2["id"],)); db.run("DELETE FROM job_file_dest WHERE job_id=?", (j2["id"],))
    wait_for(lambda: j2["id"] not in w.hub.running, 120, what="the finished job to leave the running set (a retry under a running job is refused: F18)")
    db.run("UPDATE job SET state='failed' WHERE id=?", (j2["id"],)); db.run("UPDATE job_dest SET state='failed' WHERE job_id=?", (j2["id"],))      # as if its copy never finished: Retry runs it again
    w.hub.retry(j2["id"])
    j2 = job_in(w, 2, ("blocked",))
    assert "duplicate card" in j2["reason"] and ("job %d" % j1["id"]) in j2["reason"]
    # some files known, partial off: blocked with the other message; partial on: only the new files are copied
    gone = [r["rel"] for r in db.q("SELECT rel FROM job_file WHERE job_id=? ORDER BY rel LIMIT 2", (j1["id"],))]
    for rel in gone:
        db.run("UPDATE job_file_dest SET state='failed' WHERE job_id=? AND rel=?", (j1["id"], rel))      # as if these two had never verified: they are new again
    db.run("DELETE FROM job_file WHERE job_id=?", (j2["id"],)); db.run("DELETE FROM job_file_dest WHERE job_id=?", (j2["id"],))
    db.set_setting("allow_partial", False)
    w.hub.retry(j2["id"])
    j2 = job_in(w, 2, ("blocked",))
    assert "were already offloaded" in j2["reason"] and "Continue a partly offloaded card" in j2["reason"]
    db.set_setting("allow_partial", True)
    db.run("DELETE FROM job_file WHERE job_id=?", (j2["id"],)); db.run("DELETE FROM job_file_dest WHERE job_id=?", (j2["id"],))
    w.hub.retry(j2["id"])
    j2 = job_in(w, 2, ("done", "one_copy", "attention", "mhl_error"))
    got = {r["rel"] for r in db.q("SELECT rel FROM job_file WHERE job_id=?", (j2["id"],))}
    assert got == set(gone) and nfiles - len(gone) > 0                          # only the files that were not verified before
    assert any(e["kind"] == "partial_offload" for e in db.q("SELECT kind FROM event WHERE job_id=?", (j2["id"],)))


def test_mhl_is_never_empty_when_the_destination_matches_old_images(w):
    """A destination template that resolves to a folder already holding old images must not give an empty MHL: the engine never reuses the folder (-2),
    and the MHL of the new copy lists every verified clip."""
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    db.set_setting("dest_template", "{project}/{bin}")
    for mp in (a, b):                                                     # old images already sitting where the template will point
        old = os.path.join(mp, "2026-11-TEST-DIT", "A01")
        os.makedirs(old)
        for i in range(3):
            open(os.path.join(old, "OLD_%04d.jpg" % i), "wb").write(os.urandom(2048))
    n = card(w, "CAMA_A001"); reg(w, n); plug(w, n)
    j = job_in(w, 1, ("done",))
    for role, mp in (("A", a), ("B", b)):
        d = dest(j["id"], role)
        assert d["rel_dir"] == "2026-11-TEST-DIT/A01-2", d["rel_dir"]               # the old folder was not reused
        listed = mhl.entries(d["mhl_path"])
        files = {r["rel"] for r in db.q("SELECT rel FROM job_file WHERE job_id=?", (j["id"],))}
        assert listed and files <= listed and not any(x.startswith("OLD_") for x in listed)
        assert os.path.exists(os.path.join(mp, "2026-11-TEST-DIT", "A01", "OLD_0000.jpg")) and not os.path.exists(os.path.join(mp, "2026-11-TEST-DIT", "A01", "ascmhl"))
    # even when old images ARE inside the sealed folder, the new files are listed (and the stray ones are hashed for real, not dropped)
    d = dest(j["id"], "A")
    open(os.path.join(a, d["rel_dir"], "STRAY.jpg"), "wb").write(os.urandom(1024))
    path = mhl.write_generation(os.path.join(a, d["rel_dir"]), {os.path.join(a, d["rel_dir"], r["rel"]): r["hash"] for r in db.q("SELECT rel,hash FROM job_file_dest WHERE job_id=? AND role='A'", (j["id"],))}, "xxh64")
    assert "STRAY.jpg" in mhl.entries(path) and files <= mhl.entries(path)


def test_empty_hash_list_is_an_mhl_error_with_retry_and_a_log(w):
    new_project(w); drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    n = card(w, "CAMA_A001"); reg(w, n); plug(w, n)
    j = job_in(w, 1, ("done",))
    jid = j["id"]
    # the hash list of copy A goes empty (the situation that gave an empty MHL elsewhere): seal must refuse, not write an empty one
    db.run("UPDATE job_file_dest SET state='pending' WHERE job_id=? AND role='A'", (jid,))
    d = dest(jid, "A")
    w.hub._seal(jid, "A", d, None)
    assert dest(jid, "A")["mhl_ok"] == 0 and "hash list" in dest(jid, "A")["reason"]
    db.run("UPDATE job_file_dest SET state='verified' WHERE job_id=? AND role='A'", (jid,))          # the copy itself is fine; only the hash list failed (_settle recounts verified files, audit C1)
    w.hub._settle(jid, db.one("SELECT * FROM job WHERE id=?", (jid,)), None, {}, 1)
    j = db.one("SELECT * FROM job WHERE id=?", (jid,))
    assert j["state"] == "mhl_error" and j["unsafe"] == 1 and "MHL error" in j["reason"] and "verified byte for byte" in j["reason"]
    from dit import api
    assert api.job_card(w.hub, j)["label"].startswith("MHL error")
    log = joblog.build(jid)
    assert "mhl_error" in log and "hash list for this copy is empty" in log and "Copy A" in log
    # put the verified rows back, Retry: only the MHL is redone, the job returns to done
    db.run("UPDATE job_file_dest SET state='verified' WHERE job_id=? AND role='A'", (jid,))
    w.hub.retry(jid)
    wait_for(lambda: db.one("SELECT state FROM job WHERE id=?", (jid,))["state"] == "done", 90, what="mhl retry")
    assert dest(jid, "A")["mhl_ok"] == 1 and not dest(jid, "A")["reason"]
    assert "retry_mhl" in joblog.build(jid) or "Copy A" in joblog.build(jid)
