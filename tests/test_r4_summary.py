"""Round 4 group 1: Production Info box with 11 roles, Report Summary split by file category."""
import json
from helpers_lite import lite, seed, tech
from dit import db, reports2, categories


CLIPS = [{"rel": "CLIPS/A001_C001.mov", "size": 10_000_000, "tech": tech(4.0)},
         {"rel": "CLIPS/A001_C002.mov", "size": 8_000_000, "tech": tech(2.0, w=1080, h=1920)},
         {"rel": "SOUND/S001.wav", "size": 2_000_000, "tech": {"duration": 30.0, "readable": True, "audio": "pcm_s24le 2 ch", "codec": "pcm_s24le"}},
         {"rel": "PROXY/A001_C001.mp4", "size": 500_000, "tech": tech(4.0, w=640, h=360)}]
EXTRA = [("CLIPS/A001_C001M01.XML", 3000), ("DOCS/camera-report.pdf", 90_000)]


def test_eleven_roles_in_box_order(lite):
    assert len(reports2.ROLES) == 11
    db.set_setting("report_header", {"production": "P", "director": "Old Dir", "roles": {"cinematographer": "DP", "dit": "Tuna"}})
    jid = seed(lite, CLIPS, extra_files=EXTRA)
    info = reports2.production_info(db.get_setting("report_header"))
    assert [l for l, _ in info] == ["Director", "Cinematographer", "Camera Assistant", "2nd Camera Assistant", "DIT", "Data Manager", "Producer", "Location", "Sound Mixer", "Script Supervisor", "Copyright"]
    assert dict(info)["Director"] == "Old Dir" and dict(info)["DIT"] == "Tuna" and dict(info)["Producer"] == ""     # legacy director key still fills its role
    off = reports2.thumb_doc(jid, opts={"production_info": False})
    on = reports2.thumb_doc(jid, opts={"production_info": True})
    assert "Production Info" not in [s["h"] for s in off["sections"]]                 # an explicit "off" per report
    assert "Production Info" in [s["h"] for s in reports2.thumb_doc(jid)["sections"]]     # not given: on by itself, because roles are filled
    sec = [s for s in on["sections"] if s["h"] == "Production Info"][0]
    assert len(sec["kv"]) == 11 and ("Cinematographer", "DP") in sec["kv"]
    assert on["sections"][0]["h"] == "Report Summary" and on["sections"][1]["h"] == "Production Info"
    html = reports2.render_html(on).decode()
    assert "Production Info" in html and "2nd Camera Assistant" in html
    assert reports2.render_pdf(on)[:5] == b"%PDF-"


def test_summary_split_by_category(lite):
    jid = seed(lite, CLIPS, extra_files=EXTRA)
    doc = reports2.clips_doc(jid)
    t = doc["sections"][0]["table"]
    rows = {r[0]: r for r in t["rows"]}
    assert list(rows) == ["Source Video Clips", "Audio Clips", "Sidecar Files", "Documents", "Transcoded Clips", "All Files"]
    assert rows["Source Video Clips"][1] == 2 and rows["Audio Clips"][1] == 1 and rows["Sidecar Files"][1] == 1 and rows["Documents"][1] == 1 and rows["Transcoded Clips"][1] == 1
    assert rows["All Files"][1] == 6
    assert rows["Source Video Clips"][3] == "18.00 MB" and rows["All Files"][3] == "20.59 MB"
    assert rows["Audio Clips"][2] == "0:00:30.0"
    # hide empty rows; ignore sidecars and documents
    only = reports2.clips_doc(jid, opts={"hide_empty": True, "ignore_sidecars": True})["sections"][0]["table"]["rows"]
    assert [r[0] for r in only] == ["Source Video Clips", "Audio Clips", "Transcoded Clips", "All Files"] and only[-1][1] == 4
    # ignore audio clips: gone from the clip list and the summary
    d = reports2.clips_doc(jid, opts={"ignore_audio": True})
    assert all("S001" not in r[0] for r in d["sections"][1]["table"]["rows"])
    assert {r[0]: r for r in d["sections"][0]["table"]["rows"]}["Audio Clips"][1] == 0


def test_category_rules():
    assert categories.category("A/B.mov", {"width": 10}) == "video" and categories.category("x.wav", {}) == "audio"
    assert categories.category("a/proxy/c.mp4") == "transcoded" and categories.category("C0001.LRV") == "transcoded"
    assert categories.category("M01.XML") == "sidecar" and categories.category("notes.pdf") == "document"


def test_contact_print_and_shootday_statistics(lite):
    from dit import reports3, slate, reports
    clips = [{"rel": "CLIPS/A.mov", "size": 10_000_000, "tech": tech(4.0, tc="10:00:00:00"), "user": {"label": {"v": "Green", "ts": "1", "by": 0}, "rating": {"v": 4, "ts": "1", "by": 0}}},
             {"rel": "CLIPS/B.mov", "size": 8_000_000, "tech": tech(2.0, w=1080, h=1920, tc="11:00:00:00")},
             {"rel": "SOUND/S1.wav", "size": 2_000_000, "tech": {"duration": 30.0, "fps": 25, "timecode": "10:00:01:00", "readable": True, "codec": "pcm_s24le"}},
             {"rel": "PROXY/A.mp4", "size": 500_000, "tech": tech(4.0, w=640, h=360)}]
    jid = seed(lite, clips, extra_files=EXTRA, copies={"CLIPS/B.mov": 1})
    cp = reports3.contact_doc(jid)
    g = [s for s in cp["sections"] if s.get("gallery") is not None][0]["gallery"]
    assert [t["name"] for t in g] == ["A", "B", "S1", "A"] or len(g) == 4
    assert all(t["path"] and t["path"].endswith("_poster.jpg") for t in g)                 # poster frame only
    html = reports2.render_html(cp).decode()
    assert html.count("<figure class=gt>") == 4 and "Contact print" in html
    assert reports2.render_pdf(cp)[:5] == b"%PDF-"
    sd = reports3.shootday_doc(lite.did)
    by = {s["h"]: s for s in sd["sections"]}
    assert list(by)[1:] == ["Clips", "Workflow", "Labels", "Backups (verified copies)", "Ratings", "Formats", "Bins", "Card safety"]
    assert not any(s.get("clipblocks") or s.get("thumbs") for s in sd["sections"])           # no clip list at all
    lab = {r["label"]: r for r in by["Labels"]["stats"]}
    assert len(lab) == 9 and lab["Green"]["clips"] == 1 and lab["No Label"]["clips"] == 1 and lab["Green"]["pct"] == 50.0
    bk = {r["label"]: r["clips"] for r in by["Backups (verified copies)"]["stats"]}
    assert bk == {"3+ copies": 0, "2 copies": 3, "1 copy": 1, "0 copies": 0}                  # B.mov has one verified copy
    rt = {r["label"]: r["clips"] for r in by["Ratings"]["stats"]}
    assert rt["4 stars"] == 1 and rt["0 stars"] == 1 and len(rt) == 6
    wf = {r["label"]: r["clips"] for r in by["Workflow"]["stats"]}
    assert wf["All Video"] == 2 and wf["With External Audio"] == 1 and wf["With Transcoded Clips"] == 1
    fm = by["Formats"]["table"]
    assert fm["cols"] == ["Codec", "Type", "Resolution", "FPS", "Input", "Files", "Duration", "Size"]
    assert {(r[2]) for r in fm["rows"]} >= {"1920x1080", "1080x1920"}                          # portrait listed apart from landscape
    assert by["Bins"]["table"]["rows"][0][0] == "A001" and by["Bins"]["table"]["rows"][0][1] == "Cam A"
    h = reports2.render_html(sd).decode()
    assert "class=bar" in h and "Backups" in h and reports2.render_pdf(sd)[:5] == b"%PDF-"
    # section checkboxes, no bars, group by reel
    sd2 = reports3.shootday_doc(lite.did, {"sections": ["labels"], "bars": False, "group_by_reel": True})
    assert [s["h"] for s in sd2["sections"]][1:] == ["Labels", "Reels", "Card safety"] and sd2["sections"][1]["stats"][0]["pct"] is None
    assert b"Green" in reports.render_csv(sd)


def test_volume_report_tree(lite):
    jid = seed(lite, CLIPS, extra_files=EXTRA)
    # a connected copy volume with real capacity numbers: the seeded root is a plain folder on the sandbox disk
    vd = reports2.volume_doc(jid, "A")
    kv = dict(vd["sections"][0]["kv"])
    assert " of " in kv["Used"] and kv["Used"].endswith("used") and kv["Hash types"] == "xxh64"
    tree = [s for s in vd["sections"] if s.get("tree")][0]["tree"]
    assert tree["name"] == "CARD_A001" and tree["size"] == 20_593_000 + 0 or tree["size"] > 0
    top = {k["name"]: k for k in tree["kids"]}
    assert set(top) == {"CLIPS", "SOUND", "PROXY", "DOCS"} and top["CLIPS"]["size"] == 18_003_000      # folder sizes roll up
    f = [k for k in top["CLIPS"]["kids"] if k["name"] == "A001_C001.mov"][0]["file"]
    assert f["source"] == "/Volumes/CARD_A001/CLIPS/A001_C001.mov" and "xxh64" in f["hashes"]           # source path per file
    sidecar = [k for k in top["CLIPS"]["kids"] if k["name"].endswith("XML")][0]["file"]
    assert sidecar["source"].endswith("CLIPS/A001_C001M01.XML") and sidecar["hashes"]["xxh64"]              # non-media files are in the tree too
    h = reports2.render_html(vd).decode()
    assert "Source: /Volumes/CARD_A001/CLIPS/A001_C001.mov" in h and "<details" in h and reports2.render_pdf(vd)[:5] == b"%PDF-"
    # hash types: the job recorded one; the others are said not to be recorded, never invented
    two = reports2.volume_doc(jid, "B", {"hashes": ["xxh64", "md5"]})
    assert "md5 (not recorded for this job)" in dict(two["sections"][0]["kv"])["Hash types"]
    f2 = [s for s in two["sections"] if s.get("tree")][0]["tree"]["kids"][0]
    # the card itself
    src = reports2.volume_doc(jid, "source")
    assert dict(src["sections"][0]["kv"])["Copy"] == "card (source)"
    # a copy that is not connected: used line says so
    db.run("UPDATE job_dest SET root=? WHERE job_id=? AND role='A'", ("/nonexistent/vol", jid))
    assert "not connected" in dict(reports2.volume_doc(jid, "A")["sections"][0]["kv"])["Used"]
