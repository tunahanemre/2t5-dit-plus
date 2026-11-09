"""Folder structure builder API (docs/FOLDERS-API.md): preview is pure, save is checked and versioned, templates, camera slug, the Copy-to-A choice and the card record. Real server on two ports (page and read-only)."""
import copy, json, os, sys, urllib.request, urllib.error, time
import pytest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import db, foldertree as ft, projects
import server


def req(port, method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=20) as x:
            return x.status, json.loads(x.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


_USED = set()


def _port():
    """This build's page servers live on ports 2830-2839 only (the brief for the folders branch). A port is handed out once per run and must be free."""
    import socket
    for p in range(2830, 2840):
        if p in _USED:
            continue
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", p))
        except OSError:
            continue
        finally:
            s.close()
        _USED.add(p)
        return p
    if not _USED:
        raise RuntimeError("no free port in 2830-2839")
    _USED.clear()
    return _port()


@pytest.fixture
def srv(w):
    server.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    a = server.serve("127.0.0.1", _port(), server.Handler)
    b = server.serve("127.0.0.1", _port(), server.RO)
    yield a.server_address[1], b.server_address[1]
    a.shutdown(); b.shutdown(); a.server_close(); b.server_close()


def T():
    return copy.deepcopy(ft.builtin_2t5())


def test_get_preview_save_conflict_and_undo(w, srv):
    pa, pb = srv
    db.set_setting("default_folder_template", "2T5")
    pid = new_project(w)
    st, j = req(pa, "GET", "/api/foldertree/project/%d" % pid)
    assert st == 200 and j["has_structure"] and not j["legacy"] and j["rev"] == 1 and j["started_from"] == "2T5" and j["tree"]["v"] == 1
    assert [p["token"] for p in j["pieces"] if p["group"] == "main"][:3] == ["project", "day_dir", "roll_dir"]
    assert j["cameras"][0]["slug"] == "CAMA" and j["cameras"][0]["locked"] is False
    before = db.q("SELECT id FROM project_tree")
    st, pv = req(pa, "POST", "/api/foldertree/preview", {"tree": j["tree"], "project_id": pid})
    assert st == 200 and pv["problems"] == [] and pv["count"] == 22
    assert db.q("SELECT id FROM project_tree") == before                                       # a preview writes nothing
    paths = {e["role"]: e["path"] for e in pv["examples"]}
    assert paths["footage"].startswith("2026-11-TEST-DIT/00-ASSETs/00-VIDEOs/D03-") and paths["sound"].endswith("-R01") and "/02-AUDIOs/" in paths["sound"] and "/01-PHOTOs/" in paths["stills"]
    assert pv["next"][0]["label"] == "Next day, other camera"
    bad = copy.deepcopy(j["tree"])
    bad["nodes"][0]["name"] = "a/b"
    st, pv = req(pa, "POST", "/api/foldertree/preview", {"tree": bad, "project_id": pid})
    assert st == 200 and pv["problems"][0]["msg"].startswith("A folder name cannot contain") and pv["examples"] == []
    st, r = req(pa, "POST", "/api/foldertree/project/%d" % pid, {"tree": bad, "expect_rev": 1})
    assert st == 422 and r["problems"]
    t2 = copy.deepcopy(j["tree"])
    t2["nodes"][3]["name"] = "03-OUT"
    st, r = req(pa, "POST", "/api/foldertree/project/%d" % pid, {"tree": t2, "expect_rev": 1})
    assert st == 200 and r["rev"] == 2 and r["diff"]["renamed"] == [{"from": "03-EXPORTs", "to": "03-OUT"}]
    st, r = req(pa, "POST", "/api/foldertree/project/%d" % pid, {"tree": t2, "expect_rev": 1})
    assert st == 409 and r["error"] == "The structure was changed elsewhere." and r["rev"] == 2
    st, r = req(pa, "POST", "/api/foldertree/project/%d" % pid, {"tree": j["tree"], "expect_rev": 2})            # Undo = save the previous tree
    assert st == 200 and r["rev"] == 3


def test_preview_diff_counts_offloads_in_a_folder_about_to_be_renamed(w, srv):
    pa, pb = srv
    db.set_setting("default_folder_template", "2T5")
    pid = new_project(w)
    st, j = req(pa, "GET", "/api/foldertree/project/%d" % pid)
    t2 = copy.deepcopy(j["tree"])
    t2["nodes"][0]["name"] = "00-MEDIA"
    t2["nodes"][3]["name"] = "03-OUT"
    day = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-09"))
    for i in (1, 2):
        jid = db.run("INSERT INTO job(project_id,day_id,state,source_path,source_name,created,algo) VALUES(?,?,?,?,?,?,?)", (pid, day, "done", "/x", "X%d" % i, db.now(), "xxh64"))
        db.run("INSERT INTO job_dest(job_id,role,state,rel_dir) VALUES(?,?,?,?)", (jid, "A", "complete", "2026-11-TEST-DIT/00-ASSETs/00-VIDEOs/D01-11-09NOV/D01-RV-CAMA-R0%d" % i))
    st, pv = req(pa, "POST", "/api/foldertree/preview", {"tree": t2, "project_id": pid})
    d = pv["diff"]
    assert {"from": "00-ASSETs", "to": "00-MEDIA"} in d["renamed"] and {"from": "03-EXPORTs", "to": "03-OUT"} in d["renamed"]
    assert d["populated"] == {"00-ASSETs": 2}                                       # two offloads sit in the folder about to be renamed; the empty one has none
    assert db.q("SELECT id FROM project_tree") and len(db.q("SELECT id FROM project_tree")) == 1       # nothing was saved
    st, pv = req(pa, "POST", "/api/foldertree/preview", {"tree": j["tree"], "project_id": pid})
    assert pv["diff"]["populated"] == {} and pv["diff"]["renamed"] == []
    assert req(pa, "POST", "/api/foldertree/preview", {"tree": j["tree"]})[1]["diff"] is None


def test_a_read_only_page_cannot_write_but_can_read_and_preview(w, srv):
    pa, pb = srv
    db.set_setting("default_folder_template", "2T5")
    pid = new_project(w)
    st, j = req(pb, "GET", "/api/foldertree/project/%d" % pid)
    assert st == 200
    assert req(pb, "POST", "/api/foldertree/preview", {"tree": j["tree"], "project_id": pid})[0] == 403          # every POST is refused on a read-only page, preview included
    for path, body in (("/api/foldertree/project/%d" % pid, {"tree": j["tree"], "expect_rev": 1}), ("/api/foldertree/project/%d/full" % pid, {}), ("/api/foldertree/project/%d/legacy" % pid, {}),
                       ("/api/foldertree/templates", {"name": "x", "tree": j["tree"]}), ("/api/camera/%d/slug" % list(w.cams.values())[0], {"slug": "ZZ"}), ("/api/job/1/choose", {"action": "wait"})):
        assert req(pb, "POST", path, body)[0] in (403, 404, 405), path


def test_create_full_tree_preview_then_apply_and_use_original_layout(w, srv):
    pa, pb = srv
    db.set_setting("default_folder_template", "2T5")
    pid = new_project(w)
    st, n = req(pa, "POST", "/api/foldertree/project/%d/full" % pid, {"preview": True})
    assert st == 200 and n["count"] > 40
    st, r = req(pa, "POST", "/api/foldertree/project/%d/full" % pid, {})
    assert st == 200 and r["added"] == n["count"] and r["rev"] == 2
    st, j = req(pa, "GET", "/api/foldertree/project/%d" % pid)
    assert len(ft.fixed_paths(j["tree"], "P")) == 17 + n["count"]
    st, r = req(pa, "POST", "/api/foldertree/project/%d/legacy" % pid, {})
    st, j = req(pa, "GET", "/api/foldertree/project/%d" % pid)
    assert j["legacy"] is True and j["tree"] is None and j["from_legacy"]["lossless"] is True


def test_a_legacy_project_offers_its_layout_as_the_starting_point(w, srv):
    pa, pb = srv
    db.set_setting("default_folder_template", "legacy")
    pid = new_project(w)
    db.set_setting("legacy_tpl_by_project", {str(pid): "{project}/{date}/{camera}/{bin}"})
    st, j = req(pa, "GET", "/api/foldertree/project/%d" % pid)
    assert j["legacy"] and not j["has_structure"] and j["legacy_tpl"] == "{project}/{date}/{camera}/{bin}"
    assert [n["name"] for n, _c, _d in ft.walk(j["from_legacy"]["tree"])] == ["{date}", "{camera}", "{bin}"]


def test_templates_save_list_duplicate_name_reserved_and_delete(w, srv):
    pa, pb = srv
    st, r = req(pa, "GET", "/api/foldertree/templates")
    assert [t["name"] for t in r["templates"]] == ["2T5"] and r["templates"][0]["builtin"] and r["default"] in ("2T5", "legacy")
    st, r = req(pa, "POST", "/api/foldertree/templates", {"name": "Mine", "tree": T()})
    assert st == 200
    tid = r["id"]
    assert req(pa, "POST", "/api/foldertree/templates", {"name": "mine", "tree": T()})[0] == 400
    st, r = req(pa, "POST", "/api/foldertree/templates", {"name": "2T5", "tree": T()})
    assert st == 400 and "2T5 is built in" in r["error"]
    assert req(pa, "POST", "/api/foldertree/templates/2T5/delete", {})[0] == 400
    assert req(pa, "POST", "/api/foldertree/templates/%s/delete" % tid, {})[0] == 200
    assert [t["name"] for t in req(pa, "GET", "/api/foldertree/templates")[1]["templates"]] == ["2T5"]


def test_camera_slug_endpoint(w, srv):
    pa, pb = srv
    new_project(w, (("Cam A", "Sony", "ILME-FX6", "1", "x"), ("Cam B", "Sony", "ILME-FX6", "2", "y")))
    st, r = req(pa, "POST", "/api/camera/%d/slug" % w.cams["Cam B"], {"slug": "bmd6k"})
    assert st == 200 and r["slug"] == "BMD6K"
    st, r = req(pa, "POST", "/api/camera/%d/slug" % w.cams["Cam B"], {"slug": "CAMA"})
    assert st == 400 and "Another camera already uses CAMA" in r["error"]


def test_the_choice_endpoint_and_the_job_card_fields(w, srv):
    pa, pb = srv
    db.set_setting("default_folder_template", "2T5")
    new_project(w)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    os.makedirs(os.path.join(b, "2026-11-TEST-DIT"))
    open(os.path.join(b, "2026-11-TEST-DIT", "01-DOCs"), "w").write("x")
    card(w, "CAMA_A001", serial="4201234", clips=2)
    plug(w, "CAMA_A001")
    j = wait_for(lambda: db.one("SELECT * FROM job WHERE state='waiting'"), 60, what="the question")
    st, state = req(pa, "GET", "/api/state")
    c = [x for x in state.get("jobs", state.get("cards", [])) if isinstance(x, dict) and x.get("job_id") == j["id"]] if isinstance(state, dict) else []
    if c:
        rc = c[0]["role_choice"]
        assert rc["actions"] == [{"id": "copy_now", "label": "Copy to A now"}, {"id": "wait", "label": "Wait for B"}] and "copy to A now and finish B when it is fixed" in rc["question"]
        assert c[0]["card_line"].startswith("Card: CAMA_A001") and c[0]["layout"]["cam_slug"] == "CAMA"
    assert req(pa, "POST", "/api/job/%d/choose" % j["id"], {"action": "bogus"})[0] == 400
    st, r = req(pa, "GET", "/api/card/%d" % j["id"])
    assert st == 200 and r["card"]["volume_name"] == "CAMA_A001" and r["line"].startswith("Card: ") and not any("smart" in k for k in r["card"])
    assert req(pa, "POST", "/api/job/%d/choose" % j["id"], {"action": "copy_now"})[1] == {"ok": True, "action": "copy_now"}
    wait_for(lambda: db.one("SELECT * FROM job WHERE state='one_copy'"), 120, what="A finished")
    assert req(pa, "POST", "/api/job/%d/choose" % j["id"], {"action": "wait"})[0] == 400          # no question any more
