"""AUTO CAMERA: a card whose own files name the camera with confidence (the model in MISC/version.txt plus the GoPro names or the clip metadata), in a project with NO camera of
that model: the camera is added (next free letter, model from the detection) and the card is filed under it, no _UNRESOLVED, no "identity needs you". A project camera of the same model: the card goes under it.
Two cameras of the model, or a weak detection (no model): ask as before. A card already in _UNRESOLVED gets the same rule through the normal re-file path (a same-volume rename: nothing re-copied, MHL valid), with Undo.
Real offloads on disk images (tests/conftest.py World)."""
import json, os, random, shutil
from conftest import new_project, drive, card, plug
from helpers import wait_for, tree_hash
from dit import db, mhl, projects

NO_CAM = ()


def gopro_card(w, name, version=True, seed=3):
    """A HERO8 Black card: DCIM/100GOPRO GH01/GH02 chapters of take 8953 (+ THM, LRV, WAV) and MISC/version.txt."""
    w.imgs.make(name, 64, "ExFAT")

    def fill(mp):
        rnd = random.Random(seed)
        d = os.path.join(mp, "DCIM", "100GOPRO")
        os.makedirs(d, exist_ok=True)
        base = os.path.join(os.path.dirname(__file__), "_sample_clip.mp4")
        if not os.path.exists(base):
            from helpers import make_clip
            make_clip(base)
        for n in ("GH018953", "GH028953"):
            shutil.copy(base, os.path.join(d, n + ".MP4"))
            with open(os.path.join(d, n + ".MP4"), "ab") as f:
                f.write(rnd.randbytes(200 * 1024))
            open(os.path.join(d, n + ".THM"), "wb").write(rnd.randbytes(4000))
            open(os.path.join(d, n.replace("GH", "GL") + ".LRV"), "wb").write(rnd.randbytes(30000))
        if version:
            os.makedirs(os.path.join(mp, "MISC"), exist_ok=True)
            open(os.path.join(mp, "MISC", "version.txt"), "w").write('{"info version":"1.0","firmware version":"HD8.01.02.51.00","camera type":"HERO8 Black"}')
    w.imgs.prefill(name, fill)
    return name


def run_card(w, name):
    plug(w, name)
    return wait_for(lambda: next((j for j in db.q("SELECT * FROM job ORDER BY id DESC") if j["state"] in ("done", "failed", "one_copy", "attention")), None), 180, what="job to finish")


def two_drives(w):
    return drive(w, "DRV_A", "A"), drive(w, "DRV_B", "B")


def dest_dirs(j):
    return {d["role"]: d for d in db.q("SELECT * FROM job_dest WHERE job_id=?", (j["id"],))}


def test_confident_detection_adds_the_camera_and_files_the_card_under_it(w):
    new_project(w, cams=NO_CAM)
    a, b = two_drives(w)
    j = run_card(w, gopro_card(w, "HERO8_CARD"))
    assert j["state"] == "done" and j["identity"] == "resolved", j
    cams = db.q("SELECT * FROM camera WHERE project_id=?", (w.pid,))
    assert [(c["label"], c["model"], c["brand"]) for c in cams] == [("Cam A", "HERO8 Black", "GoPro")]
    assert j["camera_id"] == cams[0]["id"]
    for r, d in dest_dirs(j).items():
        assert "_UNRESOLVED" not in d["rel_dir"] and "CamA" in d["rel_dir"], d["rel_dir"]
        assert d["mhl_ok"] == 1
    g = json.loads(j["guess_json"])
    assert g["auto_camera"]["how"] == "added" and g["auto_camera"]["camera"] == "Cam A" and g["auto_camera"]["label"] == "GoPro HERO8 Black"
    from dit import reports
    doc = reports.card_doc(j["id"])
    cam = next(s for s in doc["sections"] if s["h"] == "Camera and card")["kv"]
    assert any(k == "Camera added" and "Cam A" in x for k, x in cam)
    assert not any("_UNRESOLVED" in f or "Identity not resolved" in f for f in doc["flags"])


def test_a_project_camera_of_the_same_model_gets_the_card(w):
    new_project(w, cams=(("Cam G", "GoPro", "HERO8 Black", "", "Ayse"),))
    two_drives(w)
    j = run_card(w, gopro_card(w, "HERO8_CARD"))
    assert j["state"] == "done" and j["identity"] == "resolved" and j["camera_id"] == w.cams["Cam G"]
    assert len(db.q("SELECT 1 FROM camera WHERE project_id=?", (w.pid,))) == 1                       # no second camera
    assert "auto_camera" not in json.loads(j["guess_json"])


def test_two_cameras_of_that_model_still_ask(w):
    new_project(w, cams=(("Cam G", "GoPro", "HERO8 Black", "", "Ayse"), ("Cam H", "GoPro", "HERO8 Black", "", "Bo")))
    two_drives(w)
    j = run_card(w, gopro_card(w, "HERO8_CARD"))
    assert j["identity"] == "unresolved" and len(db.q("SELECT 1 FROM camera WHERE project_id=?", (w.pid,))) == 2
    assert all("_UNRESOLVED" in d["rel_dir"] for d in dest_dirs(j).values())


def test_a_weak_detection_still_asks(w):
    new_project(w, cams=NO_CAM)
    two_drives(w)
    j = run_card(w, gopro_card(w, "GOPRO_NOVER", version=False))                                       # GoPro names only: no model, nothing to add
    assert j["identity"] == "unresolved" and not db.q("SELECT 1 FROM camera WHERE project_id=?", (w.pid,))


def test_a_card_already_in_unresolved_is_filed_by_the_re_file_path_with_undo_and_valid_mhl(w):
    new_project(w, cams=NO_CAM)
    a, b = two_drives(w)
    db.set_setting("auto_camera_add", False)                                                            # the card arrives the old way: copied into _UNRESOLVED
    j = run_card(w, gopro_card(w, "HERO8_CARD"))
    assert j["identity"] == "unresolved" and j["state"] == "done"
    before = {r: tree_hash(os.path.join(d["root"], d["rel_dir"]), ()) for r, d in dest_dirs(j).items()}
    old = {r: d["rel_dir"] for r, d in dest_dirs(j).items()}
    db.set_setting("auto_camera_add", True)
    w.hub.auto_identity(j["id"])
    j2 = db.one("SELECT * FROM job WHERE id=?", (j["id"],))
    assert j2["identity"] == "resolved" and db.one("SELECT label FROM camera WHERE id=?", (j2["camera_id"],))["label"] == "Cam A"
    for r, d in dest_dirs(j2).items():
        assert "_UNRESOLVED" not in d["rel_dir"] and d["rel_dir"] != old[r]
        root = os.path.join(d["root"], d["rel_dir"])
        assert tree_hash(root, ()) == before[r]                                                         # byte for byte the same files: moved, not copied
        assert not os.path.exists(os.path.join(d["root"], old[r]))
        ok, text = mhl.official_check(root)
        assert ok, text                                                                                  # the MHL still describes exactly what is there
        assert d["mhl_path"] and d["mhl_path"].startswith(root) and os.path.isfile(d["mhl_path"]), d["mhl_path"]
    assert j2["total_files"] == j["total_files"] and db.one("SELECT COUNT(*) n FROM job_file_dest WHERE job_id=? AND state='verified'", (j["id"],))["n"] == 2 * db.one("SELECT COUNT(*) n FROM job_file WHERE job_id=?", (j["id"],))["n"]
    # Undo: back under _UNRESOLVED, the camera the app added is gone, nothing deleted, MHL valid
    w.hub.undo_auto_camera(j["id"])
    j3 = db.one("SELECT * FROM job WHERE id=?", (j["id"],))
    assert j3["identity"] == "unresolved" and j3["camera_id"] is None and not db.q("SELECT 1 FROM camera WHERE project_id=?", (w.pid,))
    for r, d in dest_dirs(j3).items():
        assert "_UNRESOLVED" in d["rel_dir"]
        root = os.path.join(d["root"], d["rel_dir"])
        assert tree_hash(root, ()) == before[r]
        ok, text = mhl.official_check(root)
        assert ok, text
    assert json.loads(j3["guess_json"])["auto_camera"]["undone"] is True
    try:
        w.hub.undo_auto_camera(j["id"])
        assert False, "a second undo must refuse"
    except ValueError:
        pass


def test_refiling_on_a_system_volume_stays_under_its_dedicated_folder(w):
    """The two copy drives are SYSTEM volumes (written only under _DIT-OFFLOADS, never at the volume root): filing a card later must keep that folder (found live 2026-11-11: it landed at the drive root)."""
    from dit import config
    old = config.SYSTEM_VOLUMES
    config.SYSTEM_VOLUMES = ("DRV_A", "DRV_B")
    try:
        new_project(w, cams=NO_CAM)
        two_drives(w)
        db.set_setting("auto_camera_add", False)
        j = run_card(w, gopro_card(w, "HERO8_CARD"))
        assert j["identity"] == "unresolved" and all(not d["rel_dir"].startswith("_DIT-OFFLOADS") and "/_UNRESOLVED/" in d["rel_dir"] for d in dest_dirs(j).values()), dest_dirs(j)
        db.set_setting("auto_camera_add", True)
        w.hub.auto_identity(j["id"])
        j2 = db.one("SELECT * FROM job WHERE id=?", (j["id"],))
        pname = db.one("SELECT name FROM project WHERE id=?", (w.pid,))["name"]
        for r, d in dest_dirs(j2).items():
            assert d["rel_dir"].startswith(pname + "/") and "_UNRESOLVED" not in d["rel_dir"], d["rel_dir"]
            assert os.path.isdir(os.path.join(d["root"], d["rel_dir"]))
            assert not os.path.exists(os.path.join(d["root"], pname, "_UNRESOLVED"))                  # the _UNRESOLVED folder is gone once the card left it (empty folders only)
            assert not os.path.exists(os.path.join(d["root"], "_DIT-OFFLOADS"))
            ok, text = mhl.official_check(os.path.join(d["root"], d["rel_dir"]))
            assert ok, text
        w.hub.undo_auto_camera(j["id"])
        j3 = db.one("SELECT * FROM job WHERE id=?", (j["id"],))
        assert all(not d["rel_dir"].startswith("_DIT-OFFLOADS") and "/_UNRESOLVED/" in d["rel_dir"] for d in dest_dirs(j3).values())
    finally:
        config.SYSTEM_VOLUMES = old
