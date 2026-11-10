"""Project details.
All optional, stored on the project row, replicated, editable at any time, printed in the header of every report, the DIT name and the location in the ASC MHL creator info, the last
company / DIT / DOP remembered as plain values. Sandbox only; the fake cards and drives are disk images, the two servers are real processes."""
import os
import xml.etree.ElementTree as ET
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import db, projects, reports, reports2
from test_scenarios import reg, fin
from test_dual import pair, link_up, in_sync  # noqa: F401

FULL = {"company": "Moto Films", "producer": "Ayse Producer", "director": "Deniz Director", "dop": "Cem DOP", "dit": "Sam Operator", "first_ac": "Ali AC", "location": "Istanbul"}


def test_every_field_is_optional_round_trips_and_is_editable_at_any_time(w):
    pid = projects.create_project("2026-11-ZZZ-DETAILS")
    assert all(v == "" for v in projects.details(pid).values())                                # nothing filled in: all blank, nothing breaks
    pid2 = projects.create_project("2026-11-ZZZ-DETAILS2", client="ACME", details={**FULL, "bogus": "x"}, notes="  shoot on Friday ")
    d = projects.details(pid2)
    assert {k: d[k] for k in FULL} == FULL and d["client"] == "ACME" and d["notes"] == "shoot on Friday" and "bogus" not in d
    d2 = projects.update_details(pid2, {"dop": "New DOP", "notes": "", "unknown": "x"})            # partial edit: the rest stays
    assert d2["dop"] == "New DOP" and d2["producer"] == FULL["producer"] and d2["notes"] == ""
    assert db.one("SELECT name, details_json FROM project WHERE id=?", (pid2,))["name"] == "2026-11-ZZZ-DETAILS2"      # the name never changes here
    assert "New DOP" in db.one("SELECT details_json FROM project WHERE id=?", (pid2,))["details_json"]                  # stored on the project row itself
    long = projects.update_details(pid2, {"location": "x" * 999})
    assert len(long["location"]) == 200
    from dit import api
    assert api.project_detail(pid2)["details"]["director"] == FULL["director"]                   # the Setup page reads it with the project
    assert api.project_detail(pid)["details"]["producer"] == ""


def test_the_last_company_dit_and_dop_are_remembered_and_offered_as_plain_values(w):
    assert projects.defaults() == {"company": "", "dit": "", "dop": ""}
    projects.create_project("2026-11-ZZZ-FIRST", details={"company": "Moto Films", "dit": "Sam Operator", "dop": "Cem DOP", "producer": "P"})
    assert projects.defaults() == {"company": "Moto Films", "dit": "Sam Operator", "dop": "Cem DOP"}      # the producer is not one of the three
    projects.create_project("2026-11-ZZZ-SECOND", details={"company": "Other Co"})                       # a blank DIT does not wipe the remembered one
    assert projects.defaults() == {"company": "Other Co", "dit": "Sam Operator", "dop": "Cem DOP"}
    pid = projects.create_project("2026-11-ZZZ-THIRD")
    projects.update_details(pid, {"dit": "New DIT"})                                                       # an edit counts too
    assert projects.defaults()["dit"] == "New DIT"


def test_the_filled_fields_head_every_report_and_a_blank_project_adds_nothing(w):
    new_project(w)
    projects.update_details(w.pid, {**FULL, "client": "ACME", "notes": "Night shoot"})
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    n = card(w, "CAMA_A001"); reg(w, n); plug(w, n)
    j = fin(w, ("done", "one_copy"))
    wait_for(lambda: not w.hub.running, 60, what="job thread finished")
    day = db.one("SELECT id FROM shoot_day WHERE project_id=?", (w.pid,))["id"]
    for doc in (reports.card_doc(j["id"]), reports.day_doc(day), reports.project_doc(w.pid)):
        sec = doc["sections"][0]
        assert sec["h"] == "Production"
        kv = dict(sec["kv"])
        assert kv["Production company"] == "Moto Films" and kv["Producer"] == "Ayse Producer" and kv["Director"] == "Deniz Director" and kv["DOP"] == "Cem DOP"
        assert kv["DIT"] == "Sam Operator" and kv["1st AC / camera assistant"] == "Ali AC" and kv["Location"] == "Istanbul" and kv["Client"] == "ACME" and kv["Notes"] == "Night shoot"
        html = reports.render_html(doc).decode()
        assert "Production company" in html and "Moto Films" in html and "Cem DOP" in html
        assert reports.render_pdf(doc)[:4] == b"%PDF"
    hd = reports2.header(w.pid)                                                                       # the contact print / clip list header and its Production Info box
    roles = dict(hd["roles"])
    assert hd["company"] == "Moto Films" and roles["Cinematographer"] == "Cem DOP" and roles["DIT"] == "Sam Operator" and roles["Camera Assistant"] == "Ali AC" and roles["Producer"] == "Ayse Producer" and roles["Location"] == "Istanbul"
    blank = projects.create_project("2026-11-ZZZ-BLANK")
    assert reports.production_section(blank) is None and dict(reports2.header(blank)["roles"])["DIT"] == ""


def test_the_dit_name_and_the_location_are_in_the_mhl_creator_info(w):
    new_project(w)
    projects.update_details(w.pid, {"dit": "Sam Operator", "location": "Istanbul"})
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    n = card(w, "CAMA_A001"); reg(w, n); plug(w, n)
    j = fin(w, ("done", "one_copy"))
    paths = [d["mhl_path"] for d in db.q("SELECT mhl_path FROM job_dest WHERE job_id=? AND mhl_path IS NOT NULL", (j["id"],))]
    assert paths
    for pth in paths:
        root = ET.parse(pth).getroot()
        ci = next(e for e in root.iter() if e.tag.split("}")[-1] == "creatorinfo")
        kids = {e.tag.split("}")[-1]: ((e.text or "").strip(), e.attrib.get("role")) for e in ci}
        assert kids["author"] == ("Sam Operator", "DIT") and kids["location"][0] == "Istanbul", kids      # <author role="DIT">name</author> and <location>


def test_without_a_dit_name_the_mhl_creator_stays_the_tool_name(w):
    new_project(w)
    drive(w, "DRV_A", "A"); n = card(w, "CAMA_A001"); reg(w, n); plug(w, n)
    j = fin(w, ("done", "one_copy"))
    pth = db.one("SELECT mhl_path FROM job_dest WHERE job_id=? AND mhl_path IS NOT NULL", (j["id"],))["mhl_path"]
    ci = next(e for e in ET.parse(pth).getroot().iter() if e.tag.split("}")[-1] == "creatorinfo")
    assert {e.tag.split("}")[-1]: (e.text or "").strip() for e in ci}.get("author") == "2T5 DIT+"


def test_the_details_replicate_between_two_real_servers_and_an_edit_on_the_other_mac_comes_back(pair):
    w = pair
    link_up(w)
    in_sync(w)
    pid = w.a.post("/api/project", {"name": "2026-11-ZZZ-REPL", "client": "ACME", "details": FULL, "notes": "from A"})[1]["id"]
    wait_for(lambda: any(r["name"] == "2026-11-ZZZ-REPL" for r in w.b.rows("SELECT name FROM project")), 60, what="the project reaches B")
    wait_for(lambda: "Cem DOP" in (w.b.rows("SELECT details_json FROM project WHERE id=?", (pid,))[0]["details_json"] or ""), 60, what="the details reach B")
    got = w.b.get("/api/project/%d" % pid)[1]["details"]
    assert {k: got[k] for k in FULL} == FULL and got["client"] == "ACME" and got["notes"] == "from A"
    code, r, _ = w.b.post("/api/project/%d/details" % pid, {"dop": "DOP from B", "notes": "edited on B"})        # editing on the OTHER Mac, at any time
    assert code == 200, r
    wait_for(lambda: w.a.get("/api/project/%d" % pid)[1]["details"]["dop"] == "DOP from B", 60, what="the edit reaches A")
    assert w.a.get("/api/project/%d" % pid)[1]["details"]["notes"] == "edited on B"
    assert w.a.get("/api/project/defaults")[1]["company"] == "Moto Films"
