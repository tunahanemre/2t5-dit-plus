"""(2026-11-11): the project folder is at the drive root; reports and DIT documents live in <project>/01-DOCs/DIT-REPORTs; proxies in <project>/00-ASSETs/05-PROXIES;
_UNRESOLVED exists only while a card waits in it; the one-time migration of the old layout (same-volume renames, collision stops, DB repath, ascmhl diff) and its Undo.
Real offloads on disk images (tests/conftest.py World)."""
import os, json
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import db, projects, projroot, proxy, scratch, guard
from test_auto_camera import gopro_card, run_card, NO_CAM


def two_drives(w):
    return drive(w, "DRV_A", "A"), drive(w, "DRV_B", "B")


def finished(w):
    return wait_for(lambda: next((j for j in db.q("SELECT * FROM job ORDER BY id DESC") if j["state"] in ("done", "failed", "one_copy", "attention")), None), 180, what="job to finish")


def one_offload(w):
    new_project(w)
    a, b = two_drives(w)
    name = card(w, "CAMA_A001")
    projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name="CAMA_A001")
    plug(w, name)
    j = finished(w)
    assert j["state"] == "done", j
    wait_for(lambda: {r["fmt"] for r in db.q("SELECT fmt FROM report WHERE level='card'")} >= {"html", "pdf", "csv", "json"}, 60, what="card reports")
    return j, a, b


# ---------------------------------------------------------------------------------------------------------------- the new layout
def test_new_offload_writes_the_project_at_the_drive_root_reports_in_docs_proxies_in_assets(w, monkeypatch):
    j, a, b = one_offload(w)
    proj = db.one("SELECT name FROM project")["name"]
    d = {x["role"]: x for x in db.q("SELECT * FROM job_dest WHERE job_id=?", (j["id"],))}
    for root, role in ((a, "A"), (b, "B")):
        assert d[role]["rel_dir"].startswith(proj + "/"), d[role]["rel_dir"]                      # no _DIT-OFFLOADS wrapper
        assert os.path.isdir(os.path.join(root, d[role]["rel_dir"], "ascmhl"))                    # ASC MHL stays with the media
        wait_for(lambda: os.path.isdir(os.path.join(root, proj, "01-DOCs", "DIT-REPORTs", "card")), 60, what="reports in 01-DOCs")
        top = set(os.listdir(os.path.join(root, proj)))
        assert "_REPORTS" not in top and "_UNRESOLVED" not in top, top                             # no top-level report folder, no empty leftovers
        assert "_DIT-OFFLOADS" not in os.listdir(root) and "_DIT-PROXIES" not in os.listdir(root)
        assert os.listdir(os.path.join(root, proj, "01-DOCs", "DIT-REPORTs", "card"))
    # proxies: inside the project, under 00-ASSETs, mirroring the media structure
    monkeypatch.setattr(guard, "free_bytes", lambda r: 10 ** 12)                                     # the test disk images are tiny
    dd, root, folder = proxy.target_for(j["id"])
    assert folder == proj + "/00-ASSETs/05-PROXIES", folder
    pd = projroot.player_dir(d["A"]["rel_dir"])
    assert pd.startswith(folder + "/_player/") and "_DIT-" not in pd, pd
    rest = d["A"]["rel_dir"].split("/", 1)[1]
    if rest.startswith("00-ASSETs/"):
        assert pd == folder + "/_player/" + "/".join(rest.split("/")[2:])                          # 00-ASSETs/00-VIDEOs/ is dropped: D01-.../D01-RV-CAMA-R01
    from dit import dailies
    assert scratch.is_ours(os.path.join(root, pd, "x.mp4"))                                         # our own player proxy may be re-made; a dailies output never matches
    assert not scratch.is_ours(os.path.join(root, folder, "Avid", "x.mp4"))


def test_unresolved_exists_only_while_a_card_waits_in_it(w):
    new_project(w, cams=NO_CAM)
    a, b = two_drives(w)
    db.set_setting("auto_camera_add", False)
    j = run_card(w, gopro_card(w, "HERO8_CARD"))
    pname = db.one("SELECT name FROM project WHERE id=?", (w.pid,))["name"]
    assert j["identity"] == "unresolved"
    assert os.path.isdir(os.path.join(a, pname, "_UNRESOLVED"))                                      # created because it is needed
    db.set_setting("auto_camera_add", True)
    w.hub.auto_identity(j["id"])
    for root in (a, b):
        assert not os.path.exists(os.path.join(root, pname, "_UNRESOLVED")), os.listdir(os.path.join(root, pname))     # empty after the re-file: removed
    d = db.one("SELECT * FROM job_dest WHERE job_id=? AND role='A'", (j["id"],))
    assert os.path.isdir(os.path.join(a, d["rel_dir"], "ascmhl"))


def test_drop_empty_dirs_never_removes_a_file_or_a_non_empty_folder(tmp_path):
    top = tmp_path / "_UNRESOLVED"
    (top / "s1" / "CARD").mkdir(parents=True)
    (top / "s2" / "CARD").mkdir(parents=True)
    (top / "s2" / "CARD" / "keep.bin").write_bytes(b"x")
    gone = scratch.drop_empty_dirs(str(top))
    assert str(top / "s1" / "CARD") in gone and str(top / "s1") in gone
    assert (top / "s2" / "CARD" / "keep.bin").exists() and top.exists()                                # the file and every folder above it stay
    import pytest
    with pytest.raises(ValueError):
        scratch.drop_empty_dirs(str(tmp_path / "s1"))                                                  # only folders of ours


# ---------------------------------------------------------------------------------------------------------------- migration + undo
def make_old_layout(w, j, a):
    """Turn the freshly written new layout on drive A back into the old one (the shape the live drives have), DB included."""
    proj = db.one("SELECT name FROM project")["name"]
    d = db.one("SELECT * FROM job_dest WHERE job_id=? AND role='A'", (j["id"],))
    rd = d["rel_dir"]
    os.makedirs(os.path.join(a, "_DIT-OFFLOADS"))
    os.rename(os.path.join(a, proj), os.path.join(a, "_DIT-OFFLOADS", proj))
    base = os.path.join(a, "_DIT-OFFLOADS", proj)
    os.rename(os.path.join(base, "01-DOCs", "DIT-REPORTs"), os.path.join(base, "_REPORTS"))
    os.makedirs(os.path.join(base, "_UNRESOLVED", "20261111-000000-Untitled", "CARD"))                  # the empty leftover
    clip = db.one("SELECT rel FROM clip WHERE job_id=? ORDER BY rel LIMIT 1", (j["id"],))["rel"]
    pdir = os.path.join(a, "_DIT-OFFLOADS", "_DIT-PROXIES", "_player", "_DIT-OFFLOADS", rd)
    os.makedirs(pdir)
    open(os.path.join(pdir, "x.mp4"), "wb").write(b"proxy-bytes")
    old_proxy_rel = "_DIT-OFFLOADS/_DIT-PROXIES/_player/_DIT-OFFLOADS/%s/x.mp4" % rd
    proxy.set_state(j["id"], clip, state="ready", rel=old_proxy_rel, role="A")
    old = "_DIT-OFFLOADS/" + rd
    mp = d["mhl_path"]
    db.run("UPDATE job_dest SET rel_dir=?, mhl_path=? WHERE job_id=? AND role='A'", (old, (os.path.join(a, old) + mp[len(os.path.join(a, rd)):]) if mp else mp, j["id"]))
    db.run("UPDATE job SET rel_dest=? WHERE id=?", (old, j["id"]))
    return proj, rd, clip, old_proxy_rel


def test_migration_moves_by_rename_repaths_the_db_verifies_the_mhl_and_undo_puts_it_back(w):
    j, a, b = one_offload(w)
    proj, rd, clip, old_proxy_rel = make_old_layout(w, j, a)
    assert projroot.old_layout_holds(a, proj)                                                           # reports / proxies wait for the move: no second project folder at the root
    # a project that collides with a folder that is already at the drive root: stopped, never merged
    os.makedirs(os.path.join(a, "_DIT-OFFLOADS", "OTHER-PROJECT"))
    open(os.path.join(a, "_DIT-OFFLOADS", "OTHER-PROJECT", "f.txt"), "w").write("wrapper side")
    os.makedirs(os.path.join(a, "OTHER-PROJECT"))
    open(os.path.join(a, "OTHER-PROJECT", "g.txt"), "w").write("root side")
    listing = lambda root: sorted(os.path.relpath(os.path.join(r, f), root) for r, _, fs in os.walk(root) for f in fs if not f.startswith("._") and "/." not in os.path.join(r, f)[len(root):])
    before = [x for x in listing(a) if not x.startswith(("ASSETS", ".fseventsd", ".Spotlight", ".Trashes"))]
    plan = projroot.migrate([a], dry_run=True)
    assert plan["drives"][a]["moved"] == sorted([proj]) and plan["drives"][a]["collisions"], plan
    assert os.path.isdir(os.path.join(a, "_DIT-OFFLOADS", proj))                                         # a dry run touches nothing
    r = projroot.migrate([a])
    res = r["drives"][a]
    assert res["moved"] == [proj] and not res["errors"], res
    assert any("OTHER-PROJECT" in c for c in res["collisions"]), res["collisions"]
    assert open(os.path.join(a, "OTHER-PROJECT", "g.txt")).read() == "root side" and not os.path.exists(os.path.join(a, "OTHER-PROJECT", "f.txt"))
    assert open(os.path.join(a, "_DIT-OFFLOADS", "OTHER-PROJECT", "f.txt")).read() == "wrapper side"      # left exactly where it was
    # new layout
    assert os.path.isdir(os.path.join(a, rd, "ascmhl")) and os.path.isdir(os.path.join(a, proj, "01-DOCs", "DIT-REPORTs", "card"))
    assert not os.path.exists(os.path.join(a, proj, "_REPORTS")) and not os.path.exists(os.path.join(a, proj, "_UNRESOLVED"))
    assert not os.path.exists(os.path.join(a, "_DIT-OFFLOADS", "_DIT-PROXIES"))
    assert os.path.isdir(os.path.join(a, "_DIT-OFFLOADS"))                                               # not empty (the collision stayed): the wrapper stays
    newp = os.path.join(a, projroot.player_dir(rd), "x.mp4")
    assert open(newp, "rb").read() == b"proxy-bytes"
    # DB follows
    d = db.one("SELECT * FROM job_dest WHERE job_id=? AND role='A'", (j["id"],))
    assert d["rel_dir"] == rd and (d["mhl_path"] is None or d["mhl_path"].startswith(os.path.join(a, rd)))
    assert db.one("SELECT rel_dest FROM job WHERE id=?", (j["id"],))["rel_dest"] == rd
    assert proxy.get_state(j["id"], clip)["rel"] == os.path.relpath(newp, a) and proxy.proxy_file(j["id"], clip) == newp
    # ascmhl diff on every moved card folder passed
    assert res["mhl"] and all(m["ok"] is True for m in res["mhl"]), res["mhl"]
    # undo: everything back, DB included, nothing copied or deleted
    u = projroot.undo(r["batch"])
    assert not u["errors"], u
    assert os.path.isdir(os.path.join(a, "_DIT-OFFLOADS", rd, "ascmhl")) and os.path.isdir(os.path.join(a, "_DIT-OFFLOADS", proj, "_REPORTS", "card"))
    assert os.path.isdir(os.path.join(a, "_DIT-OFFLOADS", proj, "_UNRESOLVED", "20261111-000000-Untitled", "CARD"))
    assert open(os.path.join(a, old_proxy_rel), "rb").read() == b"proxy-bytes"
    d2 = db.one("SELECT * FROM job_dest WHERE job_id=? AND role='A'", (j["id"],))
    assert d2["rel_dir"] == "_DIT-OFFLOADS/" + rd and proxy.get_state(j["id"], clip)["rel"] == old_proxy_rel
    assert not os.path.exists(os.path.join(a, proj))
    with __import__("pytest").raises(ValueError):
        projroot.undo(r["batch"])                                                                         # a batch is undone once
    after = [x for x in listing(a) if not x.startswith(("ASSETS", ".fseventsd", ".Spotlight", ".Trashes"))]
    assert after == before                                                                                # every file is where it was


def test_migration_removes_the_wrapper_only_when_it_is_empty_and_never_touches_other_folders(w):
    j, a, b = one_offload(w)
    proj, rd, clip, _ = make_old_layout(w, j, a)
    os.makedirs(os.path.join(a, "ARCHIVE", "keep"))
    open(os.path.join(a, "ARCHIVE", "keep", "k.txt"), "w").write("not ours")
    res = projroot.migrate([a])["drives"][a]
    assert not res["collisions"] and not res["errors"], res
    assert not os.path.exists(os.path.join(a, "_DIT-OFFLOADS"))                                          # empty after the moves: removed
    assert open(os.path.join(a, "ARCHIVE", "keep", "k.txt")).read() == "not ours"
    assert projroot.status([a])[a] == {"wrapper": False, "projects": [], "proxies": False}
    again = projroot.migrate([a])["drives"][a]                                                           # nothing left to do: idempotent
    assert not again["moved"] and not again["docs"] and not again["proxies"] and not again["errors"], again
