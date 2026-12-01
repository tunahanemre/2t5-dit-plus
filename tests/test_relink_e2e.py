"""Relink Media end to end: a REAL offload onto two sandbox disk images, then clips moved / renamed outside the app, the drives unplugged, one drive coming back under another mount
path (same volume UUID: relinked by itself through the Hub's mount hook), and Undo. Nothing is moved by DIT+ (asserted). Disk images are named like the real drives."""
import os, shutil, subprocess, time
from conftest import new_project, drive, card, plug
from helpers import wait_for, sh, tree_listing
from dit import config, db, relink, avsync, api, projects


def _done(w):
    try:
        return _done2(w)
    except AssertionError:
        raise AssertionError("no finished job: %s / vols=%s" % ([(j["state"], j["reason"]) for j in db.q("SELECT state, reason FROM job")], sorted(os.listdir(w.imgs.vols))))


def _done2(w):
    return wait_for(lambda: next((j for j in db.q("SELECT * FROM job ORDER BY id DESC") if j["state"] in ("done", "failed", "one_copy", "attention")), None), 400, what="job")


def _rig(w):
    new_project(w)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    name = card(w, "CAMA_A001")
    projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name="CAMA_A001")
    plug(w, name)
    j = _done(w)
    assert j["state"] == "done", j
    wait_for(lambda: db.one("SELECT COUNT(*) n FROM clip WHERE job_id=?", (j["id"],))["n"] >= 3, 60, what="clip rows")
    wait_for(lambda: j["id"] not in w.hub.running, 120, what="the job to leave the running set (its reports and thumbnails are still being written to the drives until then)")
    return a, b, j


def _dest(j, role):
    d = db.one("SELECT root, rel_dir FROM job_dest WHERE job_id=? AND role=?", (j["id"], role))
    return os.path.join(d["root"], d["rel_dir"])


def _clips(j):
    return [r["rel"] for r in db.q("SELECT rel FROM clip WHERE job_id=? ORDER BY rel", (j["id"],))]


def _search(folder, pairs):
    sid = relink.start_search(folder, pairs)
    for _ in range(600):
        v = relink.get(sid)
        if v["state"] in ("done", "error"):
            return sid, v
        time.sleep(0.1)
    raise AssertionError("search timeout")


def test_moved_and_renamed_clips_on_real_offloaded_copies_and_back_by_undo(w):
    a, b, j = _rig(w)
    rels = _clips(j)
    r1, r2 = rels[0], rels[1]
    ra, rb = _dest(j, "A"), _dest(j, "B")
    # both copies of clip 1 moved into another folder, clip 2 renamed: outside the app
    os.makedirs(os.path.join(a, "MOVED"), exist_ok=True); os.makedirs(os.path.join(b, "MOVED"), exist_ok=True)
    shutil.move(os.path.join(ra, r1), os.path.join(a, "MOVED", os.path.basename(r1)))
    shutil.move(os.path.join(rb, r1), os.path.join(b, "MOVED", os.path.basename(r1)))
    os.rename(os.path.join(ra, r2), os.path.join(ra, os.path.dirname(r2), "RENAMED_" + os.path.basename(r2)))
    os.rename(os.path.join(rb, r2), os.path.join(rb, os.path.dirname(r2), "RENAMED_" + os.path.basename(r2)))
    page = api.library_page()
    off = {c["rel"]: c["offline"] for c in page["clips"] if c.get("offline")}
    assert r1 in off and r2 in off and off[r1]["kind"] == "file" and off[r1]["reason"].startswith("File not found at ")      # the drives are there, the files are not
    listing = {"A": sorted(tree_listing(a)), "B": sorted(tree_listing(b))}
    sid, v = _search(a, [(j["id"], r1), (j["id"], r2)])                                           # the recorded xxh64 confirms each match
    by = {x["rel"]: x for x in v["results"]}
    assert by[r1]["status"] == "found" and by[r1]["quality"] == "name+size+checksum"
    assert by[r2]["status"] == "found" and by[r2]["quality"] == "checksum (renamed)"
    out = relink.apply_search(sid)
    assert len(out["done"]) == 2
    assert avsync.media_path(j["id"], r1).endswith("MOVED/" + os.path.basename(r1))
    assert os.path.basename(avsync.media_path(j["id"], r2)) == "RENAMED_" + os.path.basename(r2)
    assert not [c for c in api.library_page()["clips"] if c.get("offline")]
    assert {"A": sorted(tree_listing(a)), "B": sorted(tree_listing(b))} == listing                # relinking touched nothing on the drives
    relink.undo(out["batch"])
    assert {c["rel"] for c in api.library_page()["clips"] if c.get("offline")} >= {r1, r2}


def test_unplugged_drives_reason_and_a_known_drive_back_at_another_mount_path(w):
    a, b, j = _rig(w)
    config.VOLUMES = w.imgs.vols                                                                   # relink.all_mounts() reads the volume folder the Hub watches
    rels = _clips(j)
    img_a = os.path.join(w.imgs.root, "DRV_A.dmg")
    w.imgs.detach("DRV_A")
    wait_for(lambda: not os.path.isdir(a), 20, what="A gone")
    page = api.library_page()
    c0 = next(c for c in page["clips"] if c["rel"] == rels[0])
    assert c0["offline"] is None                                                                   # copy B is still plugged in: the clip is not offline
    w.imgs.detach("DRV_B")
    wait_for(lambda: not os.path.isdir(b), 20, what="B gone")
    relink.clear_cache()
    page = api.library_page()                                                                      # no view crashes with both copies unplugged
    c0 = next(c for c in page["clips"] if c["rel"] == rels[0])
    assert c0["offline"]["kind"] == "drive" and c0["offline"]["reason"] == "Drives DRV_A and DRV_B not plugged in"
    # drive A comes back under ANOTHER name and mount path (the volume UUID is the same)
    new = os.path.join(w.imgs.vols, "STUDIO-ARCHIVE-A-RENAMED")
    os.makedirs(new)
    import plistlib
    from dit import sysguard
    r = sh("hdiutil", "attach", "-nobrowse", "-mountpoint", new, "-plist", img_a)
    ent = [e for e in plistlib.loads(r.stdout.encode())["system-entities"] if e.get("mount-point")][0]
    sysguard.register_attached(ent["mount-point"], ent["dev-entry"], img_a)       # test mode: the Hub sees only the volumes the test registered itself, as Imgs.attach does
    try:
        wait_for(lambda: avsync.media_path(j["id"], rels[0]) is not None, 60, what="automatic relink of the returned drive")
        assert avsync.media_path(j["id"], rels[0]).startswith(os.path.realpath(new))
        assert db.one("SELECT root FROM job_dest WHERE job_id=? AND role='A'", (j["id"],))["root"] == a             # the recorded path is untouched
        page = api.library_page()
        assert next(c for c in page["clips"] if c["rel"] == rels[0])["offline"] is None
        batch = db.one("SELECT batch FROM relink_log WHERE kind='auto' ORDER BY id DESC LIMIT 1")["batch"]
        relink.undo(batch)
        assert avsync.media_path(j["id"], rels[0]) is None
    finally:
        subprocess.run(["hdiutil", "detach", new, "-force"], capture_output=True)
