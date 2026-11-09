"""Folder structure builder on two private dual-active databases (spec v2 sections 6 and 16): the structure, the templates and the rolls replicate; a hostile or damaged structure is refused on arrival;
two Macs saving from one base show two versions; PROTOCOL moved; upgrade is idempotent and changes no existing project."""
import copy, json, os, sys, sqlite3
import pytest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_dual_rules import macs, proj, serve_all  # noqa: F401  (fixtures and helpers of the dual-active suite)
from dit import db, dual, foldertree as ft


def tree(name="03-EXPORTs", to=None):
    t = copy.deepcopy(ft.builtin_2t5())
    if to:
        for n, _c, _d in ft.walk(t):
            if n["name"] == name:
                n["name"] = to
    return t


def save_on(mac, pname, t, expect=None):
    mac.use()
    pid = db.one("SELECT id FROM project WHERE name=?", (pname,))["id"]
    return pid, ft.save(pid, t, expect, "t")


def test_protocol_moved_and_the_new_tables_are_registered():
    assert dual.PROTOCOL >= 5
    for t in ("project_tree", "folder_tpl"):
        assert t in dual.PK and t in dual.ID_TABLES and dual.CLS[t] == 1 and t in dual.RECOVERY_ORDER
    assert "project_tree" in dual.FK_PROJECT and "folder_tpl" not in dual.FK_PROJECT          # a template belongs to no project


def test_a_structure_and_a_template_replicate_and_a_resend_is_a_noop(macs):
    macs.a.use()
    pa = proj("2026-11-ACME-X")
    ft.save(pa, ft.builtin_2t5(), None, "a")
    ft.save_template("Mine", tree(to="03-MINE"))
    items = serve_all()
    assert {i["tbl"] for i in items} >= {"project_tree", "folder_tpl"}
    macs.b.use()
    proj("2026-11-ACME-X")                                                                    # the same project exists on Mac B
    dual.apply_items(items, 0, dual.now_utc())
    snap = (db.q("SELECT * FROM project_tree ORDER BY id"), db.q("SELECT * FROM folder_tpl ORDER BY id"))
    dual.apply_items(items, 0, dual.now_utc())
    assert (db.q("SELECT * FROM project_tree ORDER BY id"), db.q("SELECT * FROM folder_tpl ORDER BY id")) == snap and len(snap[0]) == 1 and len(snap[1]) == 1
    canon = db.one("SELECT canon_id FROM alias WHERE tbl='project'")["canon_id"]
    cur = ft.current(canon)
    assert cur["rev"] == 1 and len(ft.fixed_paths(cur["tree"], "P")) == 17                    # Mac B sees Mac A's structure on the one canonical project
    assert [t["name"] for t in ft.templates()] == ["2T5", "Mine"]
    with pytest.raises(sqlite3.DatabaseError):
        db.conn().execute("UPDATE project_tree SET json='{}'")                              # still append-only for everyone else


def test_two_macs_saving_from_the_same_base_show_two_versions_and_lose_nothing(macs):
    macs.a.use()
    pa = proj("2026-11-ACME-X")
    ft.save(pa, ft.builtin_2t5(), None, "a")
    base = serve_all()
    macs.b.use()
    proj("2026-11-ACME-X")
    dual.apply_items(base, 0, dual.now_utc())
    canon = db.one("SELECT canon_id FROM alias WHERE tbl='project'")["canon_id"]
    ft.save(canon, tree(to="03-FROM-B"), 1, "b")
    macs.a.use()
    ft.save(pa, tree(to="03-FROM-A"), 1, "a")                                                  # both saved from revision 1
    from_a = [i for i in serve_all() if i["tbl"] == "project_tree" and json.loads(i["row"]["json"] if isinstance(i.get("row"), dict) else "{}") ] if False else serve_all()
    macs.b.use()
    dual.apply_items(from_a, 0, dual.now_utc())
    cur = ft.current(canon)
    assert len(cur["conflict"]) == 1 and cur["rev"] == 2                                       # two heads: both kept, one is current
    names = {n["name"] for n, _c, _d in ft.walk(cur["tree"])} | {n["name"] for h in cur["conflict"] for n, _c, _d in ft.walk(json.loads(h["json"]))}
    assert {"03-FROM-A", "03-FROM-B"} <= names
    ft.save(canon, cur["tree"], cur["rev"], "b")                                              # saving the chosen one settles it
    assert ft.current(canon)["conflict"] == [] and ft.current(canon)["rev"] == 3


def test_a_hostile_structure_from_the_other_mac_is_refused_on_arrival(macs):
    macs.a.use()
    pa = proj("2026-11-ACME-X")
    ft.save(pa, ft.builtin_2t5(), None, "a")
    items = serve_all()
    evil = copy.deepcopy(items)
    for i in evil:
        if i["tbl"] == "project_tree":
            row = i["row"]
            t = json.loads(row["json"])
            t["nodes"][0]["name"] = "../../etc"
            row["json"] = json.dumps(t)
    macs.b.use()
    proj("2026-11-ACME-X")
    res = dual.apply_items(evil, 0, dual.now_utc())
    assert db.q("SELECT * FROM project_tree") == [] and (res[0] if isinstance(res, tuple) else res)["refused"] >= 1
    big = copy.deepcopy(items)
    for i in big:
        if i["tbl"] == "project_tree":
            i["row"]["json"] = json.dumps({"v": 2, "nodes": []})
    dual.apply_items(big, 0, dual.now_utc())
    assert db.q("SELECT * FROM project_tree") == []
    dual.apply_items(items, 0, dual.now_utc())                                                # the genuine one is applied
    assert len(db.q("SELECT * FROM project_tree")) == 1


def test_roll_numbers_come_from_the_replicated_jobs_of_both_macs(macs):
    macs.a.use()
    pa = proj("2026-11-ACME-X")
    cam = db.run("INSERT INTO camera(project_id,label,slug) VALUES(?,?,?)", (pa, "Cam A", "CAMA"))
    day = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pa, 1, "2026-11-09"))
    db.run("INSERT INTO job(project_id,day_id,state,source_path,source_name,created,algo,cam_slug,roll_no,day_n) VALUES(?,?,?,?,?,?,?,?,?,?)", (pa, day, "done", "/x", "X", db.now(), "xxh64", "CAMA", 1, 1))
    items = serve_all()
    macs.b.use()
    proj("2026-11-ACME-X")
    dual.apply_items(items, 0, dual.now_utc())
    canon = db.one("SELECT canon_id FROM alias WHERE tbl='project'")["canon_id"]
    assert ft.next_roll_no(canon, "CAMA", 1, False) == 2                                       # Mac B continues Mac A's count
    assert ft.next_roll_no(canon, "CAMA", 2, True) == 1                                        # restarting each day
    cam_b = db.run("INSERT INTO camera(project_id,label,slug) VALUES(?,?,?)", (canon, "Cam B", "CAMB"))
    assert ft.next_roll_no(canon, "CAMB", 1, False) == 1


def test_a_roll_number_clash_between_two_macs_is_found(macs):
    macs.a.use()
    pa = proj("2026-11-ACME-X")
    day = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pa, 1, "2026-11-09"))
    for rn in (1, 1, 2):
        db.run("INSERT INTO job(project_id,day_id,state,source_path,source_name,created,algo,cam_slug,roll_no,day_n) VALUES(?,?,?,?,?,?,?,?,?,?)", (pa, day, "done", "/x", "X", db.now(), "xxh64", "CAMA", rn, 1))
    c = ft.roll_clashes(pa)
    assert len(c) == 1 and c[0]["cam_slug"] == "CAMA" and c[0]["roll_no"] == 1


def test_upgrade_is_idempotent_and_changes_no_existing_project(macs):
    macs.a.use()
    pa = proj("2026-11-OLD-X")
    db.set_setting("dest_template", "{project}/{date}/{camera}/{bin}")
    db.run("INSERT INTO camera(project_id,label) VALUES(?,?)", (pa, "Cam A"))
    ft.snapshot_legacy(); ft.snapshot_legacy(); ft.backfill_slugs(); ft.backfill_slugs()
    assert db.q("SELECT * FROM project_tree") == []                                            # nothing is converted behind anyone's back
    assert ft.legacy_tpl(pa) == "{project}/{date}/{camera}/{bin}"
    db.set_setting("dest_template", "changed later")
    assert ft.legacy_tpl(pa) == "{project}/{date}/{camera}/{bin}"                              # frozen at upgrade
    assert db.one("SELECT slug FROM camera")["slug"] == "CAMA"
    p2 = proj("2026-11-NEW-X")
    assert ft.legacy_tpl(p2) == "changed later"                                                # a project made after the snapshot has no snapshot yet: the machine setting
    assert ft.tree_for_day(pa, 1) is None


def test_two_cameras_whose_names_give_one_slug_get_a_number_on_backfill(macs):
    macs.a.use()
    pa = proj("2026-11-OLD-X")
    for label in ("Cam A", "Cam-A", "cam a"):
        db.run("INSERT INTO camera(project_id,label) VALUES(?,?)", (pa, label))
    ft.backfill_slugs()
    assert [r["slug"] for r in db.q("SELECT slug FROM camera ORDER BY id")] == ["CAMA", "CAMA2", "CAMA3"]


def test_adding_a_camera_with_a_taken_slug_is_refused(macs):
    from dit import projects
    macs.a.use()
    pid = projects.create_project("2026-11-ACME-X", "A")
    projects.add_camera(pid, "Cam A")
    with pytest.raises(projects.Refused, match="Another camera already uses CAMA"):
        projects.add_camera(pid, "Cam-A")
    cb = projects.add_camera(pid, "Cam B")
    with pytest.raises(projects.Refused):
        projects.set_camera_slug(cb, "cama")
    assert projects.set_camera_slug(cb, "bmd6k") == "BMD6K"
    with pytest.raises(projects.Refused, match="Use 1 to 12"):
        projects.set_camera_slug(cb, "bad name!")
    db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-09"))
    db.run("INSERT INTO job(project_id,day_id,state,source_path,source_name,created,algo,camera_id) VALUES(?,?,?,?,?,?,?,?)", (pid, 1, "done", "/x", "X", db.now(), "xxh64", cb))
    with pytest.raises(projects.Refused, match="has offloads"):
        projects.set_camera_slug(cb, "NEWNAME")
    assert projects.set_camera_slug(cb, "NEWNAME", confirm=True) == "NEWNAME"
