"""Wave 5: Objects in reports, the project object index, automatic + manual report refresh, ALE / FCPXML / Premiere-Resolve XML / EDL keywords,
`locate.index`, `bin/dit-locate report`, and public leak + wording checks (T16, T27b)."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

from conftest import new_project
from helpers_lite import lite, seed, tech   # noqa: F401
from locate_fix import lw, drive            # noqa: F401
from test_door import srv, call             # noqa: F401
import avsynth as AV
from test_avsync import R, mic, sl, wav_card, cam_card

from dit import ale, avsync, config, db, door, locate_api as A, locate_report as LR, locate_store as S, nle, reports, reports2, role, slate

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI = os.path.join(ROOT, "bin", "dit-locate")
DTD = os.path.join(os.path.dirname(ROOT), "av-sync", "dtd", "FCPXMLv1_10.dtd")


def _load_export_public():
    spec = importlib.util.spec_from_file_location("export_public", os.path.join(ROOT, "scripts", "export-public.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ T16: reports before, partial, complete, gates, and index
def test_reports_show_not_analyzed_then_partial_then_complete_with_honest_gates(lite):
    jid = seed(lite, [
        {"rel": "Clip/B001_C001.mp4", "size": 5_000_000, "tech": tech(dur=4.0, tc="10:00:00:00")},
        {"rel": "Clip/B001_C002.mp4", "size": 5_000_000, "tech": tech(dur=4.0, tc="10:00:04:00")},
    ])
    # 1) Before any analysis exists: every report level says "not analyzed yet" and includes the AI-estimated wording
    for doc, rhtml, rpdf in (
        (reports._card_doc(jid), reports.render_html, reports.render_pdf),
        (reports._day_doc(lite.did), reports.render_html, reports.render_pdf),
        (reports._project_doc(lite.pid), reports.render_html, reports.render_pdf),
        (reports._clip_doc(jid, "Clip/B001_C001.mp4"), reports.render_html, reports.render_pdf),
        (reports2.thumb_doc(jid), reports2.render_html, reports2.render_pdf),
        (reports2.clips_doc(jid, "Post"), reports2.render_html, reports2.render_pdf),
    ):
        ht = rhtml(doc).decode("utf-8")
        assert "Objects: not analyzed yet." in ht
        assert "AI-estimated, not verified. Not found is not proof of absence." in ht
        assert rpdf(doc)[:5] == b"%PDF-"
    post_doc = reports2.clips_doc(jid, "Post")
    obj_idx = post_doc["sections"][1]["table"]["cols"].index("Objects")
    assert all(r[obj_idx] == "not analyzed yet" for r in post_doc["sections"][1]["table"]["rows"])
    csv_txt = reports.render_csv(reports._project_doc(lite.pid)).decode("utf-8")
    assert "Objects: not analyzed yet." in csv_txt

    # 2) Partial coverage (2 of 4 frames on clip 1 with detections + gated labels; 2 of 4 frames on clip 2 with 0 boxes)
    opts = {"labels": "full", "every_s": 1.0, "dedupe": True}
    r1 = S.start_run(jid, "Clip/B001_C001.mp4", opts, "e1", 4.0, 4)
    for g in ("A", "B", "C", "D", "E", "F", "G"):
        boxes = [["car", 10, 10, 200, 200], ["person", 30, 30, 150, 300]] if g == "A" else (
            [["clapperboard", 50, 50, 250, 250], ["color chart", 300, 300, 450, 450], ["gray card", 500, 500, 600, 600]] if g == "G" else []
        )
        S.put_unit(r1, jid, "Clip/B001_C001.mp4", 500, g, "analyzed", boxes=boxes)
        S.put_unit(r1, jid, "Clip/B001_C001.mp4", 1500, g, "analyzed", boxes=[["car", 12, 12, 205, 205]] if g == "A" else [])
    S.rebuild_tags(jid, "Clip/B001_C001.mp4")

    r2 = S.start_run(jid, "Clip/B001_C002.mp4", opts, "e1", 4.0, 4)
    for g in ("A", "B", "C", "D", "E", "F", "G"):
        S.put_unit(r2, jid, "Clip/B001_C002.mp4", 500, g, "analyzed", boxes=[])
        S.put_unit(r2, jid, "Clip/B001_C002.mp4", 1500, g, "analyzed", boxes=[])
    S.rebuild_tags(jid, "Clip/B001_C002.mp4")

    for doc, rhtml, has_empty_row in (
        (reports._card_doc(jid), reports.render_html, True),
        (reports._day_doc(lite.did), reports.render_html, True),
        (reports._project_doc(lite.pid), reports.render_html, False),
        (reports2.thumb_doc(jid), reports2.render_html, True),
        (reports2.clips_doc(jid, "UserInfo"), reports2.render_html, True),
    ):
        ht = rhtml(doc).decode("utf-8")
        assert "Objects: partial, analyzed 50% of frames (2 of 2 clips)." in ht
        if has_empty_row:
            assert "analyzed 50% of frames" in ht
            assert "no objects found" in ht
        else:
            assert "Clips with:</b>" in ht
        assert "gray card" not in ht.lower()
        assert "color chart found" not in ht.lower()
        assert "color chart (possible)" in ht or "possible color chart" in ht

    # 3) Complete coverage (remaining frames skipped as near-duplicates via '*' unit rows -> 100%)
    for rid, rel in ((r1, "Clip/B001_C001.mp4"), (r2, "Clip/B001_C002.mp4")):
        S.put_units(rid, jid, rel, [(2500, "same", 1500), (3500, "same", 1500)])
        S.rebuild_tags(jid, rel)

    pdoc = reports._project_doc(lite.pid)
    phtml = reports.render_html(pdoc).decode("utf-8")
    ppdf = reports.render_pdf(pdoc)
    pcsv = reports.render_csv(pdoc).decode("utf-8")
    assert "Objects: partial" not in phtml
    assert "Objects: analyzed 2 of 2 clips · locate-anything v1 · AI-estimated, not verified. Not found is not proof of absence." in phtml
    assert "Clips with:</b>" in phtml
    assert "/#library?q=object%3Acar" in phtml
    assert "/#library?q=object%3A%22color%20chart%22" in phtml
    assert "Clapperboard (found)" in phtml and "B001_C001.mp4" in phtml
    assert "Color chart (possible)" in phtml and "(possible, AI-estimated)" in phtml
    assert "gray card" not in phtml.lower() and "color chart found" not in phtml.lower()
    assert ppdf[:5] == b"%PDF-" and "B001_C001.mp4" in pcsv

    # 4) Tail grouping into "other" when labels exceed locate_index_max_labels
    db.set_setting("locate_index_max_labels", 2)
    db.set_setting("locate_index_min_clips", 1)
    idx = LR.project_index(lite.pid)
    assert len(idx["counts"]) == 2 and idx["other"] is not None and idx["other"]["clips"] == 1
    assert "other" in idx["html"]


# ------------------------------------------------------------------ Automatic (max 2) and manual report refresh
def test_engine_refreshes_reports_twice_head_then_full_and_keeps_old_revisions(lw):
    pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-TEST-OBJ", "T", db.now()))
    did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-10"))
    cid = db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (pid, "Cam A", "Sony", "FX6"))
    j, r = lw.add_clip(rel="Clip/C001.mp4", dur=6.0)
    db.run("UPDATE job SET project_id=?, day_id=?, camera_id=?, source_name='CARD_B01', card_label='B01', roll='B01', algo='xxh64', total_files=1, total_bytes=1000, source_verified=1 WHERE id=?",
           (pid, did, cid, j))
    # Issue rev 1 before analysis (as offload completion does)
    reports.build_job_reports(j)
    reports2.build_for_job(j, preset="Auto per card")
    rev1_card = db.one("SELECT rev, path FROM report WHERE level='card' AND ref=? AND fmt='html' ORDER BY rev DESC LIMIT 1", ("job%d" % j,))
    assert rev1_card["rev"] == 1 and "Objects: not analyzed yet." in open(rev1_card["path"], encoding="utf-8").read()

    # Stub worker returns the first label of each prompt (clapperboard on S1, person/car/... on S2); drive until S1+S2 finishes (rev 2: partial)
    e = lw.engine()
    e.queue_scan()
    for _ in range(200):
        e.step()
        revs = [x["rev"] for x in db.q("SELECT rev FROM report WHERE level='card' AND ref=? AND fmt='html' ORDER BY rev", ("job%d" % j,))]
        if len(revs) >= 2:
            break
    rev2_card = db.one("SELECT rev, path FROM report WHERE level='card' AND ref=? AND fmt='html' ORDER BY rev DESC LIMIT 1", ("job%d" % j,))
    rev2_thumbs = db.one("SELECT rev, path FROM report WHERE level='thumbs' AND ref=? AND fmt='html' ORDER BY rev DESC LIMIT 1", ("job%d" % j,))
    assert rev2_card["rev"] == 2 and rev2_thumbs["rev"] == 2
    assert "Objects: partial" in open(rev2_card["path"], encoding="utf-8").read()
    assert "Objects: partial" in open(rev2_thumbs["path"], encoding="utf-8").read()

    # Finish S3 -> rev 3 (complete, no partial banner)
    drive(e, 500)
    rev3_card = db.one("SELECT rev, path FROM report WHERE level='card' AND ref=? AND fmt='html' ORDER BY rev DESC LIMIT 1", ("job%d" % j,))
    assert rev3_card["rev"] == 3
    txt3 = open(rev3_card["path"], encoding="utf-8").read()
    assert "Objects: partial" not in txt3 and "person (" in txt3
    # Old revisions stay untouched on disk
    assert os.path.isfile(rev1_card["path"]) and os.path.isfile(rev2_card["path"])

    # Re-analyzing the clip does NOT trigger a 3rd automatic refresh (capped at 2 per job)
    A.analyze({"clip": "%d~%s" % (j, r), "labels": "basic", "reanalyze": True})
    drive(e, 300)
    assert db.one("SELECT MAX(rev) m FROM report WHERE level='card' AND ref=?", ("job%d" % j,))["m"] == 3

    # Manual refresh updates the project report (rev 1) and card report (rev 4 since basic settings took over)
    res = A.report_refresh({"project_id": pid})
    assert res["ok"] is True and res["files_written"] > 0
    proj_rep = db.one("SELECT rev, path FROM report WHERE level='project' AND ref=? AND fmt='html' ORDER BY rev DESC LIMIT 1", ("project%d" % pid,))
    assert proj_rep and "Object index" in open(proj_rep["path"], encoding="utf-8").read()
    # Calling manual refresh again when nothing changed writes 0 duplicate revisions
    assert A.report_refresh({"project_id": pid})["files_written"] == 0


# ------------------------------------------------------------------ Door `locate.index`, `bin/dit-locate report`, and `_LOCAL_WRITE` on report/refresh
def test_door_locate_index_cli_report_and_local_write_guard(srv, w, tmp_path):
    port, ro_port = srv
    pid = new_project(w)
    did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-10"))
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,source_name,card_label,algo,total_files,total_bytes,source_verified) VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (pid, did, "done", db.now(), "CARD_C01", "C01", "xxh64", 1, 1000, 1))
    db.run("INSERT INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (jid, "C001.mp4", json.dumps({"technical": {"duration": 2.0, "fps": 25, "width": 1920, "height": 1080}})))
    rid = S.start_run(jid, "C001.mp4", {"labels": "basic", "every_s": 1.0, "dedupe": True}, "e1", 2.0, 2)
    S.put_unit(rid, jid, "C001.mp4", 500, "A", "analyzed", boxes=[["person", 10, 10, 100, 200], ["color chart", 300, 300, 400, 400]])
    S.put_unit(rid, jid, "C001.mp4", 1500, "*", "same", ref_ms=500)
    S.rebuild_tags(jid, "C001.mp4")

    # Door read verb (no token required)
    st, j = call(port, "GET", "/api/door/read/locate.index?project=%d" % pid)
    assert st == 200 and j["project_id"] == pid and j["analyzed_clips"] == 1
    assert {c["label"]: c["clips"] for c in j["counts"]} == {"person": 1, "color chart (possible)": 1}
    assert j["flags"]["possible_color_chart"] == 1 and "<!doctype html>" in j["html"]

    # HTTP GET /api/locate/index
    st_i, ji = call(port, "GET", "/api/locate/index?project=%d" % pid)
    assert st_i == 200 and ji["counts"] == j["counts"]

    # CLI: `bin/dit-locate report --project N --html FILE`
    out_html = tmp_path / "index.html"
    env = {**os.environ, "DIT_DOOR_URL": "http://127.0.0.1:%d" % port}
    env.pop("DIT_DOOR_TOKEN", None)
    r = subprocess.run([sys.executable, CLI, "report", "--project", str(pid), "--html", str(out_html)], capture_output=True, text=True, timeout=30, env=env)
    assert r.returncode == 0 and out_html.is_file()
    ht = out_html.read_text(encoding="utf-8")
    assert "Clips with:" in ht and "person 1" in ht and "color chart (possible) 1" in ht

    # POST /api/locate/report/refresh is _LOCAL_WRITE: refused on tailnet listener even with remote_actions=True, and refused when fenced
    db.set_setting("remote_actions", True)
    st_ro, _ = call(ro_port, "POST", "/api/locate/report/refresh", {"project_id": pid})
    assert st_ro == 403
    st_ok, jok = call(port, "POST", "/api/locate/report/refresh", {"project_id": pid})
    assert st_ok == 200 and jok["ok"] is True
    role.fence(99, "peer", "http://127.0.0.1:9", "test")
    try:
        st_f, _ = call(port, "POST", "/api/locate/report/refresh", {"project_id": pid})
        assert st_f == 409
    finally:
        role.seed("primary")
        role.reset_cache()


def _cam_clip(lite, name, fname, audio, tc_label="10:00:00:00", fps=25, creation="2026-11-10T10:00:00Z"):
    d = os.path.join(lite.root, name)
    AV.make_video(os.path.join(d, fname), audio, R, fps, tc_label, creation)
    return AV.make_job(d, name, [fname]), fname


# ------------------------------------------------------------------ Keywords in ALE, FCPXML (with Apple DTD), Premiere/Resolve xmeml, EDL, sidecar JSON
def test_keywords_exported_to_ale_fcpxml_dtd_xmeml_edl_and_json(lite, monkeypatch):
    monkeypatch.setattr(config, "VOLUMES", "/nonexistent-volumes-root")
    x = AV.speech(20, R, 7)
    wav_card(lite, "BOOM1", sl(x, 0, 12), "10:00:00:00", serial="BOOMSN")
    c1 = _cam_clip(lite, "CAMA", "CAMA_001.mov", mic(sl(x, 0, 12), 40), "10:00:00:00")
    c2 = _cam_clip(lite, "CAMB", "CAMB_001.mov", mic(sl(x, 0, 12), 41), "10:00:00:00")
    avsync.sweep()
    for vj, vr in (c1, c2):
        slate.set_fields(vj, vr, {"scene": "3", "shot": "1A", "take": "2", "circled": True})

    # Analyze CAMA only; leave CAMB unanalyzed so both states are tested side by side
    rid = S.start_run(c1[0], c1[1], {"labels": "full", "every_s": 1.0, "dedupe": True}, "e1", 12.0, 12)
    S.put_unit(rid, c1[0], c1[1], 500, "A", "analyzed", boxes=[["car", 10, 10, 100, 100], ["steering wheel", 20, 20, 80, 80]])
    S.put_unit(rid, c1[0], c1[1], 500, "G", "analyzed", boxes=[["clapperboard", 10, 10, 90, 90], ["color chart", 100, 100, 180, 180], ["gray card", 200, 200, 260, 260]])
    S.rebuild_tags(c1[0], c1[1])

    out_dir = os.path.join(lite.root, "nle_out")
    os.makedirs(out_dir, exist_ok=True)
    pid = db.one("SELECT id FROM project")["id"]

    # 1) Default ALE + Avid NLE export carry the Keywords column
    raw_ale, _ = ale.build([c1[0], c2[0]])
    ale_txt = raw_ale.decode("utf-8")
    lines = ale_txt.splitlines()
    cols = lines[lines.index("Column") + 1].split("\t")
    assert "Keywords" in cols
    kw_i = cols.index("Keywords")
    data_rows = [ln.split("\t") for ln in lines[lines.index("Data") + 1:] if ln.strip()]
    kws = {r[0]: r[kw_i] for r in data_rows}
    c1_stem = os.path.splitext(os.path.basename(c1[1]))[0]
    c2_stem = os.path.splitext(os.path.basename(c2[1]))[0]
    assert "car" in kws[c1_stem] and "steering wheel" in kws[c1_stem] and "clapperboard" in kws[c1_stem] and "possible color chart" in kws[c1_stem]
    assert "gray card" not in kws[c1_stem]
    assert kws[c2_stem] == ""

    r_avid = nle.run({"target": "avid", "scope": {"kind": "project", "id": pid}, "folder": out_dir})
    avid_ale = next(f for f in r_avid["files"] if f.endswith(".ale"))
    assert "Keywords" in open(avid_ale, encoding="utf-8").read() and "possible color chart" in open(avid_ale, encoding="utf-8").read()

    # 2) FCPXML (including multicam angles) validates against Apple's FCPXMLv1_10.dtd
    r_fcpx = nle.run({"target": "fcpx", "scope": {"kind": "project", "id": pid}, "folder": out_dir})
    fcpx_path = r_fcpx["files"][0]
    if os.path.exists(DTD):
        from lxml import etree
        dtd = etree.DTD(open(DTD))
        doc = etree.fromstring(re.sub(rb"<!DOCTYPE[^>]*>", b"", open(fcpx_path, "rb").read()))
        assert dtd.validate(doc), dtd.error_log.filter_from_errors()[:5]
    froot = ET.parse(fcpx_path).getroot()
    kw_els = list(froot.iter("keyword"))
    assert kw_els and all(el.get("note") == "AI-estimated, not verified" for el in kw_els)
    assert any("possible color chart" in (el.get("value") or "") and "car" in (el.get("value") or "") for el in kw_els)
    assert all("gray card" not in (el.get("value") or "") for el in kw_els)

    # 3) Premiere & Resolve xmeml carry <mastercomment3>Objects (AI-estimated): ...</mastercomment3>
    for target in ("premiere", "resolve"):
        rx = nle.run({"target": target, "scope": {"kind": "project", "id": pid}, "folder": out_dir})
        xroot = ET.parse(rx["files"][0]).getroot()
        mc3 = [el.text for el in xroot.iter("mastercomment3") if el.text]
        assert mc3 and any(t.startswith("Objects (AI-estimated): ") and "possible color chart" in t and "gray card" not in t for t in mc3)

    # 4) EDL carries `* KEYWORDS:` and sidecar JSON carries `keywords`
    r_edl = nle.run({"target": "edl", "scope": {"kind": "project", "id": pid}, "folder": out_dir})
    edl_txt = open(r_edl["files"][0], encoding="utf-8").read()
    assert "* KEYWORDS: " in edl_txt and "possible color chart" in edl_txt and "gray card" not in edl_txt
    sidecar = json.loads(open(r_edl["files"][1], encoding="utf-8").read())
    by_file = {c["file"]: c["keywords"] for c in sidecar["clips"]}
    assert "car" in by_file[os.path.basename(c1[1])] and "possible color chart" in by_file[os.path.basename(c1[1])]
    assert by_file[os.path.basename(c2[1])] == []


# ------------------------------------------------------------------ T27b: public leak gate and user-facing wording on LOCATE.md + AGENTS.md + locate files
def test_docs_and_locate_files_pass_public_leak_gate_and_wording_rules():
    ep = _load_export_public()
    rels = [
        "docs/LOCATE.md",
        "packaging/public-overlay/AGENTS.md",
        "dit/locate.py",
        "dit/locate_api.py",
        "dit/locate_frames.py",
        "dit/locate_report.py",
        "dit/locate_setup.py",
        "dit/locate_store.py",
        "dit/locate_sync.py",
        "dit/locate_vocab.py",
        "dit/locate_lock.py",
        "dit/locate_worker.py",
        "bin/dit-locate",
        "ui/locate.js",
        "ui/locate.css",
        "tests/test_locate_reports.py",
    ]
    leaks = {}
    for rel in rels:
        p = os.path.join(ROOT, rel)
        assert os.path.isfile(p), rel
        hits = ep.scan(p, rel)
        if hits:
            leaks[rel] = hits
    assert leaks == {}, leaks

    doc = open(os.path.join(ROOT, "docs", "LOCATE.md"), encoding="utf-8").read()
    for bad in ("colour", "licence", "bin/dit-locate", "run this command", "pip install", "python3 -m", "sudo "):
        assert bad not in doc.lower(), bad
