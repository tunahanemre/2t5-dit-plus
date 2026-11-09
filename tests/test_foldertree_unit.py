"""Folder structure builder: validator, resolver, names, built-in template, legacy conversion, templates (spec v2 sections 4, 5, 8, 10, 11). No disk images, no drives."""
import copy, json, os, sys, tempfile, threading, unicodedata
import pytest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: F401
from dit import foldertree as ft, wildcards, config, db, projects, role


@pytest.fixture
def dbx(tmp_path):
    """A bare database (no hub, no drives)."""
    config.DATA = str(tmp_path / "data")
    config.STATE_DIR = str(tmp_path / "state")
    role.reset_cache(); role.seed("primary")
    config.ensure_dirs()
    db._path = None
    db._local = threading.local()
    db.init(os.path.join(config.DATA, "dit.db"))
    db.set_setting("default_folder_template", "2T5")
    return db


def T():
    return copy.deepcopy(ft.builtin_2t5())


def node(tree, name):
    for n, _c, _d in ft.walk(tree):
        if n["name"] == name:
            return n
    raise KeyError(name)


def problems(tree):
    return [p["msg"] for p in ft.validate(tree, "2026-11-ACME-X")["problems"]]


# ---- the built-in tree ----
def test_2t5_has_exactly_the_17_folders_of_the_real_project_and_no_raws():
    paths = ft.fixed_paths(ft.builtin_2t5(), "P")
    assert len(paths) == 17, paths
    assert "P/00-ASSETs/00-VIDEOs" in paths and "P/01-DOCs/00-D-PROJECTs/02-LOCATION" in paths and "P/02-IMPORTs/01-STILLs" in paths and "P/03-EXPORTs" in paths
    assert not any("RAWs" in p for p in paths) and not any("04-AI" in p for p in paths)
    assert [p for p in paths if p.endswith("03-SEQs")] == []                      # 03-SEQs is a Resolve bin, never a disk folder
    assert ft.validate(ft.builtin_2t5(), "2026-11-ACME-X")["problems"] == []


def test_2t5_landing_paths_go_straight_into_the_media_folders():
    ctx = ft.make_ctx("2026-10-MERZIGO-X", 1, "2026-10-15", "BMD6K", "RV", 1)
    assert ft.landing(ft.builtin_2t5(), "footage", ctx, "2026-10-MERZIGO-X")[0] == "2026-10-MERZIGO-X/00-ASSETs/00-VIDEOs/D01-10-15OCT/D01-RV-BMD6K-R01"
    assert ft.landing(ft.builtin_2t5(), "sound", dict(ctx, kind="RA", roll_dir=ft.roll_dir(1, "RA", "SD688", 1), cam_slug="SD688"), "2026-10-MERZIGO-X")[0].endswith("/02-AUDIOs/D01-10-15OCT/D01-RA-SD688-R01")
    assert ft.landing(ft.builtin_2t5(), "stills", dict(ctx, kind="RP", roll_dir=ft.roll_dir(1, "RP", "EOSR5", 1)), "2026-10-MERZIGO-X")[0].endswith("/01-PHOTOs/D01-10-15OCT/D01-RP-EOSR5-R01")


def test_day_and_roll_names_dashes_only_sorted_by_date_and_locale_free():
    assert ft.day_dir(1, "2026-10-15") == "D01-10-15OCT"
    assert ft.day_dir(12, "2026-01-05") == "D12-01-05JAN"
    assert ft.day_dir(100, "2026-12-31") == "D100-12-31DEC"
    assert ft.roll_dir(1, "RV", "BMD6K", 1) == "D01-RV-BMD6K-R01" and ft.roll_dir(3, "RA", "SD688", 100) == "D03-RA-SD688-R100"
    names = [ft.day_dir(i + 1, d) for i, d in enumerate(["2026-09-30", "2026-10-01", "2026-10-15", "2026-11-02"])]
    assert names == sorted(names)
    assert "_" not in ft.day_dir(1, "2026-10-15") + ft.roll_dir(1, "RV", "A", 1)
    assert ft.MONTHS[9] == "OCT" and len(ft.MONTHS) == 12


@pytest.mark.parametrize("label,slug", [("Cam A", "CAMA"), ("CamA", "CAMA"), ("BMD 6K", "BMD6K"), ("SD688", "SD688"), ("Cam-A", "CAMA"), ("Çekim", "CEKIM"), ("Şehir Çekim", "SEHIRCEKIM"), ("ığöşüçİ", "IGOSUCI"), ("", "CAM"), ("--", "CAM"), ("a/b", "AB")])
def test_camera_slug_is_uppercase_az09_only(label, slug):
    assert ft.slug_of(label) == slug and "-" not in ft.slug_of(label)


# ---- validation: one row per rule of spec section 10 ----
def bad_name(name):
    t = {"v": 1, "nodes": [{"id": "a", "name": name, "role": None, "children": [{"id": "r", "name": "{roll_dir}", "role": "footage", "lazy": True, "children": []}]}]}
    return [p["msg"] for p in ft.validate(t, "2026-11-ACME-X")["problems"]]


@pytest.mark.parametrize("name,fragment", [
    ("", "Give the folder a name"), ("   ", "Give the folder a name"), ("a/b", "cannot contain"), ("a\\b", "cannot contain"), ("a:b", "cannot contain"), ("a*b", "cannot contain"), ("a?b", "cannot contain"),
    ('a"b', "cannot contain"), ("a<b", "cannot contain"), ("a>b", "cannot contain"), ("a|b", "cannot contain"), ("a\x01b", "cannot contain"), ("a‮b", "cannot contain"),
    (".", "dot or a space"), ("..", "dot or a space"), (" x", "dot or a space"), ("x ", "dot or a space"), ("x.", "dot or a space"), (".hidden", "dot or a space"),
    ("CON", "reserved name"), ("con.txt", "reserved name"), ("LPT3", "reserved name"), ("NUL", "reserved name"), (".DS_Store", "dot or a space"), ("._x", "dot or a space"),
    ("_REPORTS", "used by DIT+"), ("_UNRESOLVED", "used by DIT+"), ("x" * 65, "Too long"), ("é" * 60 + "{day_dir}" if False else "é" * 130, "Too long"),
    ("{nope}", "Unknown piece"), ("{camera", "not closed"), ("camera}", "not closed"), ("{folder_structure}", "Unknown piece"), ("{}", "not closed")])
def test_a_bad_folder_name_is_refused_with_its_message(name, fragment):
    assert any(fragment in m for m in bad_name(name)), (name, bad_name(name))


def test_good_names_pass_and_pieces_inside_a_name_are_fine():
    for ok in ("01_RAW", "{project}", "{day_dir}", "Dailies 2", "SCENE-{scene}"):
        assert not [m for m in bad_name(ok) if "Unknown" in m or "cannot" in m or "reserved" in m], ok


def test_sibling_names_equal_ignoring_case_and_unicode_form_are_refused():
    t = T()
    t["nodes"].append({"id": "zz", "name": "03-exports", "role": None, "children": []})
    assert any("Two folders here are called" in m for m in problems(t))
    t2 = T()
    t2["nodes"].append({"id": "y1", "name": unicodedata.normalize("NFC", "é"), "role": None, "children": []})
    t2["nodes"].append({"id": "y2", "name": unicodedata.normalize("NFD", "é"), "role": None, "children": []})
    assert any("Two folders here are called" in m for m in problems(t2))


def test_limits_depth_nodes_bytes_version_and_shape():
    deep = {"id": "d0", "name": "x0", "role": None, "children": []}
    cur = deep
    for i in range(1, 13):
        n = {"id": "d%d" % i, "name": "x%d" % i, "role": None, "children": []}
        cur["children"].append(n)
        cur = n
    assert any("Too deep" in m for m in problems({"v": 1, "nodes": [deep]}))
    many = {"v": 1, "nodes": [{"id": "n%d" % i, "name": "f%d" % i, "role": None, "children": []} for i in range(301)]}
    assert any("Too many" in m for m in problems(many))
    huge = T()
    huge["pad"] = "x" * 50000
    assert any("too big" in m for m in problems(huge))
    assert problems({"v": 2, "nodes": []}) and problems({"v": 1}) and problems("nope") and problems({"v": 1, "nodes": [{"id": 5}]})
    assert problems({"v": 1, "nodes": [{"id": "a", "name": "A", "children": [], "role": "bogus"}]})
    dup = {"v": 1, "nodes": [{"id": "a", "name": "A", "role": None, "children": []}, {"id": "a", "name": "B", "role": None, "children": []}]}
    assert problems(dup)


def test_roles_footage_required_once_leaf_and_per_card():
    t = T()
    node(t, "{roll_dir}")["role"] = None
    assert any("Mark one folder for camera footage" in m for m in problems(t))
    t = T()
    kids = node(t, "02-AUDIOs")["children"][0]["children"]
    kids[0]["role"] = "footage"
    assert any("Only one folder can hold camera footage" in m for m in problems(t))
    t = T()
    node(t, "{roll_dir}")["children"] = [{"id": "c1", "name": "sub", "role": None, "children": []}]
    assert any("cannot have subfolders" in m for m in problems(t))
    t = T()
    node(t, "{roll_dir}")["name"] = "fixedroll"
    assert any("must change per card" in m for m in problems(t))


def test_dynamic_folder_on_no_landing_path_and_lazy_rules():
    t = T()
    t["nodes"].append({"id": "q", "name": "{camera}", "role": None, "children": []})
    assert any("Nothing is copied into this folder" in m for m in problems(t))
    t = T()
    node(t, "{day_dir}")["children"].append({"id": "q", "name": "fixed", "role": None, "children": []})
    assert any("inside a per-card folder" in m for m in problems(t))


def test_path_length_error_warning_and_missing_camera_piece():
    t = T()
    node(t, "00-VIDEOs")["name"] = "V" * 60
    t["nodes"][0]["name"] = "A" * 60
    r = ft.validate(t, "P" * 40)
    assert any("characters; 180 is the limit" in p["msg"] for p in r["problems"]), r
    node(t, "00-VIDEOs")["name"] = "V" * 40
    t["nodes"][0]["name"] = "A" * 30
    r = ft.validate(t, "P" * 40)
    assert not r["problems"] and any("Keep it under 140" in w["msg"] for w in r["warnings"]), r
    t = T()
    node(t, "{roll_dir}")["name"] = "{day_nn}-{card}"
    w = [x["msg"] for x in ft.validate(t, "2026-11-ACME-X")["warnings"]]
    assert any("No camera in the path" in m for m in w)
    t = T()
    node(t, "{roll_dir}")["name"] = "{cam_slug}"
    assert any("must change per card" in m for m in problems(t))                  # a landing folder without a per-card piece is an error (two cards would share it)


def test_a_note_when_sound_or_photos_have_no_folder():
    t = T()
    t["nodes"][0]["children"] = [t["nodes"][0]["children"][0]]
    notes = ft.validate(t, "2026-11-ACME-X")["notes"]
    assert any("Sound" in n for n in notes) and any("Photos" in n for n in notes)


# ---- the resolver ----
def test_an_empty_piece_prints_no_token_and_a_card_prints_no_card():
    ctx = ft.make_ctx("P-X", 1, "2026-10-15", "A", "RV", 1, card="")
    p, miss = wildcards.resolve("{card}-{scene}", ctx)
    assert p == "no-card-no-scene" and len(miss) == 2


def test_resolution_is_single_pass_a_value_with_a_piece_in_it_is_not_expanded_again():
    ctx = ft.make_ctx("P-X", 1, "2026-10-15", "A", "RV", 1, card="{day_dir}")
    p, _ = wildcards.resolve("{card}", ctx)
    assert "D01-10-15OCT" not in p


def test_value_pipeline_reserved_bidi_unicode_and_bytes():
    ctx = ft.make_ctx("P-X", 1, "2026-10-15", "CON", "RV", 1, camera="CON", card="a‮b", volume="é")
    assert wildcards.resolve("{camera}", ctx)[0] == "CON-"                 # reserved name gets a dash after safe()
    assert "‮" not in wildcards.resolve("{card}", ctx)[0]
    assert wildcards.resolve("{volume}", ctx)[0] == "é"                # NFC
    long_ctx = ft.make_ctx("P-X", 1, "2026-10-15", "A", "RV", 1, card="é" * 200)
    assert len(wildcards.resolve("{card}", long_ctx)[0].encode()) <= 255
    legacy = wildcards.safe("CON")                                           # the legacy pipeline is unchanged
    assert legacy == "CON"


def test_check_segment_refuses_what_cannot_be_a_folder():
    for bad in ("", ".", "..", "a/b", "a​b", "x" * 300):
        with pytest.raises(ft.TreeError):
            ft.check_segment(bad)
    assert ft.check_segment("D01-10-15OCT") == "D01-10-15OCT"


def test_folder_structure_alone_in_a_node_is_an_error():
    assert any("Unknown piece" in m for m in bad_name("{folder_structure}"))


# ---- create full tree ----
def test_create_full_tree_adds_the_ai_and_export_folders_and_is_idempotent():
    base = ft.builtin_2t5()
    full = ft.with_full(base)
    assert ft.with_full(full) == full
    names = {"/".join(c["name"] for c in ch) for _n, ch, _d in ft.walk(full)}
    assert "00-ASSETs/04-AI/01-IMG/00-I-BASE/04-CNET" in names and "03-EXPORTs/00-E-TO-AI/06-AUDIOs" in names and "03-EXPORTs/03-E-VIDEOs" in names
    assert "00-ASSETs/04-AI/05-READY/02-RDY-AUDs" in names
    assert not any(x in " ".join(names) for x in ("AX", "SDX", "PX", "CPX"))       # no stage folders, ever
    assert ft.full_count(base) > 40
    assert ft.validate(full, "2026-11-ACME-X")["problems"] == []
    assert len(ft.fixed_paths(base, "P")) == 17                                     # the default tree is untouched


# ---- legacy conversion ----
def test_from_legacy_original_layout_and_custom_and_invalid():
    t = ft.from_legacy("")["tree"]
    assert [n["name"] for n, _c, _d in ft.walk(t)] == ["{day}_{date}", "{camera}_{operator}", "{roll}"]
    assert ft.validate(t, "2026-11-ACME-X")["problems"] == []
    c = ft.from_legacy("{project}/{date}/{camera}/{bin}")
    assert c["lossless"] and [n["name"] for n, _c, _d in ft.walk(c["tree"])] == ["{date}", "{camera}", "{bin}"]
    nop = ft.from_legacy("{date}/{camera}/{bin}")
    assert not nop["lossless"] and "project folder is added" in nop["note"]
    inv = ft.from_legacy("{project}/{nope}/x")                                       # invalid template: layout() falls back to the original layout
    assert [n["name"] for n, _c, _d in ft.walk(inv["tree"])] == ["{day}_{date}", "{camera}_{operator}", "{roll}"]
    folder_only = ft.from_legacy("{project}/{folder_structure}")
    assert [n["name"] for n, _c, _d in ft.walk(folder_only["tree"])] == ["{day}_{date}", "{camera}_{operator}", "{roll}"]


def test_from_legacy_gives_the_legacy_path_for_sample_jobs():
    from dit.chain import slug
    cases = [(1, "2026-11-09", "Cam A", "Ayse", "A001"), (10, "2026-11-19", "Sony FX6", None, "R012"), (3, "2026-02-01", "CamB", "Mehmet Ali", "B100")]
    for n, date, cam, op, roll in cases:
        legacy = "%s/D%02d_%s/%s_%s/%s" % ("2026-11-ACME-X", n, date, slug(cam), slug(op or "NoOperator"), roll)
        ctx = ft.make_ctx("2026-11-ACME-X", n, date, ft.slug_of(cam), "RV", 1, camera=slug(cam), operator=slug(op or "NoOperator"), roll=roll)
        assert ft.landing(ft.from_legacy("")["tree"], "footage", ctx, "2026-11-ACME-X")[0] == legacy


# ---- stored revisions, templates, conflicts, hostile rows (database) ----
def test_save_revisions_conflict_and_undo(dbx):
    pid = projects.create_project("2026-11-ACME-X", "ACME")
    cur = ft.current(pid)
    assert cur["rev"] == 1 and cur["started_from"] == "2T5" and len(ft.fixed_paths(cur["tree"], "P")) == 17
    t2 = copy.deepcopy(cur["tree"])
    node(t2, "03-EXPORTs")["name"] = "03-OUT"
    r = ft.save(pid, t2, 1, "me")
    assert r["rev"] == 2 and r["diff"]["renamed"] == [{"from": "03-EXPORTs", "to": "03-OUT"}]
    with pytest.raises(ft.Conflict):
        ft.save(pid, t2, 1, "me")                                                    # stale expect_rev: the structure changed elsewhere
    bad = copy.deepcopy(t2)
    node(bad, "03-OUT")["name"] = "a/b"
    with pytest.raises(ft.TreeError):
        ft.save(pid, bad, 2, "me")
    undo = ft.save(pid, cur["tree"], 2, "me")                                         # Undo = the previous tree saved as a new revision
    assert undo["rev"] == 3 and ft.current(pid)["tree"] == cur["tree"]
    with pytest.raises(Exception):
        db.conn().execute("UPDATE project_tree SET json='{}'")                       # append-only


def test_a_save_without_the_revision_it_started_from_is_a_conflict_when_a_structure_exists(dbx):
    pid = projects.create_project("2026-11-ACME-X", "ACME")
    with pytest.raises(ft.Conflict):
        ft.save(pid, T(), None, "page")                                              # the page must say which revision it edited
    db.set_setting("default_folder_template", "legacy")
    p2 = projects.create_project("2026-11-BBB-X", "B")
    assert ft.save(p2, T(), None, "page")["rev"] == 1                                # the first structure of a project needs no base


def test_two_heads_are_two_versions_and_a_merge_save_settles_it(dbx):
    pid = projects.create_project("2026-11-ACME-X", "ACME")
    base = ft.current(pid)
    a = copy.deepcopy(base["tree"]); node(a, "03-EXPORTs")["name"] = "03-A"
    b = copy.deepcopy(base["tree"]); node(b, "03-EXPORTs")["name"] = "03-B"
    ft.save(pid, a, 1, "mac1")
    db.run("INSERT INTO project_tree(project_id,rev,base_id,json,roll_reset_daily,legacy,merges,who,created) VALUES(?,?,?,?,0,0,'[]','mac2',?)", (pid, 2, base["id"], json.dumps(b), db.now()))
    cur = ft.current(pid)
    assert len(cur["conflict"]) == 1                                                  # "two versions": nothing is lost, the other head is returned
    ft.save(pid, a, cur["rev"], "me")
    assert ft.current(pid)["conflict"] == []


def test_new_project_default_template_setting_2t5_legacy_or_user_template(dbx):
    p1 = projects.create_project("2026-11-AAA-X", "A")
    assert ft.current(p1) is not None
    db.set_setting("default_folder_template", "legacy")
    p2 = projects.create_project("2026-11-BBB-X", "B")
    assert ft.current(p2) is None and ft.tree_for_day(p2, 1) is None
    own = T(); node(own, "03-EXPORTs")["name"] = "03-MINE"
    ft.save_template("Mine", own)
    db.set_setting("default_folder_template", "Mine")
    p3 = projects.create_project("2026-11-CCC-X", "C")
    assert any(n["name"] == "03-MINE" for n, _c, _d in ft.walk(ft.current(p3)["tree"]))


def test_templates_names_reserved_unique_builtin_readonly_and_delete(dbx):
    assert [t["name"] for t in ft.templates()] == ["2T5"] and ft.templates()[0]["builtin"]
    k = ft.save_template("Mine", T())
    with pytest.raises(ValueError, match="2T5 is built in"):
        ft.save_template("2t5", T())
    with pytest.raises(ValueError, match="exists"):
        ft.save_template("MINE", T())
    with pytest.raises(ValueError):
        ft.save_template("", T())
    with pytest.raises(ValueError):
        ft.save_template("x" * 41, T())
    with pytest.raises(ValueError, match="read-only"):
        ft.delete_template("2T5")
    ft.delete_template(k)
    assert [t["name"] for t in ft.templates()] == ["2T5"]


def test_use_original_layout_and_apply_from_day(dbx):
    pid = projects.create_project("2026-11-ACME-X", "ACME")
    assert ft.tree_for_day(pid, 5) is not None
    cur = ft.current(pid)
    ft.save(pid, cur["tree"], 1, "me", apply_from_day=3)
    assert ft.tree_for_day(pid, 2) is None and ft.tree_for_day(pid, 3) is not None        # earlier days keep the legacy layout
    ft.use_original_layout(pid)
    assert ft.tree_for_day(pid, 9) is None and ft.current(pid)["legacy"]


def test_a_hostile_or_damaged_replicated_row_is_refused():
    good = {"json": json.dumps(ft.builtin_2t5()), "legacy": 0}
    assert ft.row_ok("project_tree", good)
    assert not ft.row_ok("project_tree", {"json": json.dumps({"v": 1, "nodes": [{"id": "a", "name": "../x", "role": None, "children": []}]})})
    assert not ft.row_ok("project_tree", {"json": json.dumps({"v": 2, "nodes": []})})
    assert not ft.row_ok("project_tree", {"json": "not json"})
    assert not ft.row_ok("folder_tpl", {"json": "x" * 50000})
    assert ft.row_ok("project_tree", {"json": "{}", "legacy": 1}) and ft.row_ok("folder_tpl", {"json": "", "deleted": 1})


def test_diff_names_renamed_moved_removed_added_and_merges():
    old = T()
    new = copy.deepcopy(old)
    node(new, "03-EXPORTs")["name"] = "03-OUT"
    removed = node(new, "01-STILLs"); new["nodes"][2]["children"].remove(removed)
    new["nodes"].append({"id": "nn", "name": "05-LUTS", "role": None, "children": []})
    new["nodes"].append({"id": "mm", "name": "03-exports", "role": None, "children": []})        # same name as an existing folder ignoring case: a merge into it
    d = ft.diff(old, new)
    assert {"from": "03-EXPORTs", "to": "03-OUT"} in d["renamed"] and "02-IMPORTs/01-STILLs" in d["removed"] and "05-LUTS" in d["added"] and "03-exports" in d["added"]
    assert d["merges"] == ["03-exports"]


def test_destination_refusal_cloudstorage_dropbox_style_paths_and_card_markers(tmp_path):
    assert ft.destination_refusal(os.path.expanduser("~/Library/CloudStorage/GoogleDriveACCOUNT/My Drive"), "A")
    card = tmp_path / "card"; (card / "DCIM").mkdir(parents=True)
    assert "camera card" in ft.destination_refusal(str(card), "A")
    ok = tmp_path / "drive"; ok.mkdir()
    assert ft.destination_refusal(str(ok), "A") is None
    assert ft.destination_refusal(str(ok), "A", source_path=str(ok)) == "that is the card being copied"
    sub = ok / "src"; sub.mkdir()
    assert ft.destination_refusal(str(ok), "A", source_path=str(sub)) == "that is the card being copied"
    assert ft.destination_refusal(str(ok), "D")                                         # D is only the configured Drive-copy volume
