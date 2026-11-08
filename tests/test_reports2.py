"""Part B: thumbnails (first / poster / last), Thumbnail + Clip + Volume reports, summary, header, layouts, presets, day statistics."""
import hashlib, json, os
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import db, projects, thumbs, reports, reports2, clipmeta, meta


def test_frame_plan_follows_the_rule():
    tech = {"duration": 1.0, "fps": 25}                                              # 25 frames: 0..24
    assert thumbs.plan(tech) == [("first", 0), ("poster", 12), ("last", 24)]         # poster = trunc(0.5 * (25 - 1)) = 12
    assert thumbs.plan({"duration": 1.04, "fps": 25}) == [("first", 0), ("poster", 12), ("last", 25)]      # 26 frames: trunc(12.5) = 12
    assert thumbs.plan(tech, mark_in=5, mark_out=14) == [("first", 5), ("poster", 9), ("last", 14)]        # in/out: 10 frames, 5 + trunc(4.5)
    assert thumbs.plan(tech, poster_override=3)[1] == ("poster", 3)
    assert thumbs.plan(tech, poster_override=999)[1] == ("poster", 12)               # out of range: ignored
    assert thumbs.plan(tech, "p105090") == [("p10", 2), ("p50", 12), ("p90", 21)]
    assert thumbs.plan({}) == [("poster", 0)]


def test_thumbs_reports_summary_header_layouts_and_poster_override(w):
    pid = new_project(w)
    db.set_setting("report_header", {"production": "Test Production", "company": "2T5 Film", "director": "Dir", "contact": "x@y"})
    drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    name = card(w, "CAMA_A001")
    projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name="CAMA_A001")
    plug(w, name)
    wait_for(lambda: db.one("SELECT 1 FROM job WHERE state='done'"), 240, what="job")
    wait_for(lambda: {r["level"] for r in db.q("SELECT level FROM report WHERE fmt='pdf'")} >= {"thumbs", "clips", "volume", "card"} or
             {r["level"] for r in db.q("SELECT level FROM report WHERE fmt='pdf'")} >= {"thumbs", "clips", "card"}, 120, what="preset reports")
    jid = db.one("SELECT id FROM job")["id"]
    rows = db.q("SELECT rel, meta_json, thumb FROM clip WHERE job_id=?", (jid,))
    mp4 = [r for r in rows if r["rel"].upper().endswith(".MP4")]
    assert mp4
    m = json.loads(mp4[0]["meta_json"])
    assert [t["kind"] for t in m["thumbs"]] == ["first", "poster", "last"] and m["thumb_mode"] == "fpl"
    d = os.path.dirname(mp4[0]["thumb"])
    for t in m["thumbs"]:
        pth = os.path.join(d, t["file"])
        assert hashlib.sha256(open(pth, "rb").read()).hexdigest() == t["sha256"]           # a sha per thumb
        assert meta.probe(pth)["width"] == 440                                              # 440 px JPEG
    assert [t["frame"] for t in m["thumbs"]] == [0, 12, 24]
    # reports: HTML + PDF of each kind, our own template
    for lvl in ("thumbs", "clips"):
        h = db.one("SELECT path FROM report WHERE level=? AND fmt='html'", (lvl,))["path"]
        txt = open(h, encoding="utf8").read()
        assert "data:image/jpeg;base64" in txt and "Report Summary" in txt and "Test Production" in txt and "all verified" in txt
        assert "pomfort" not in txt.lower() and "silverstack" not in txt.lower()
        assert open(db.one("SELECT path FROM report WHERE level=? AND fmt='pdf'", (lvl,))["path"], "rb").read(5) == b"%PDF-"
    assert "Layout: Standard" in open(db.one("SELECT path FROM report WHERE level='clips' AND fmt='html'")["path"], encoding="utf8").read()
    # the card report now opens with the summary; the day report carries the day statistics
    assert "Report Summary" in open(db.one("SELECT path FROM report WHERE level='card' AND fmt='html'")["path"], encoding="utf8").read()
    reports.build_day_reports(db.one("SELECT day_id FROM job")["day_id"])
    assert "Shooting-day statistics" in open(db.one("SELECT path FROM report WHERE level='day' AND fmt='html' ORDER BY rev DESC")["path"], encoding="utf8").read()
    # named layout + volume report
    doc = reports2.clips_doc(jid, "Camera", {"production_info": False})                # the header names a director, so the Production Info box is on by itself; this checks the table
    assert doc["sections"][1]["table"]["cols"] == reports2.LAYOUTS["Camera"]
    vd = reports2.volume_doc(jid, "A", {"production_info": False})
    assert vd["sections"][0]["kv"][0][1] and vd["sections"][1]["table"]["rows"]
    # per-clip poster override: new frame, new sha, kept through a second probe
    before = {t["kind"]: t for t in m["thumbs"]}
    r = clipmeta.set_poster(jid, mp4[0]["rel"], frame=3)
    new = {t["kind"]: t for t in r["thumbs"]}
    assert new["poster"]["frame"] == 3 and new["poster"]["sha256"] != before["poster"]["sha256"] and new["first"]["sha256"] == before["first"]["sha256"]
    first = db.one("SELECT root, rel_dir FROM job_dest WHERE job_id=? AND state='complete' ORDER BY role", (jid,))
    clipmeta.build(jid, os.path.join(first["root"], first["rel_dir"]))
    m2 = json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (jid, mp4[0]["rel"]))["meta_json"])
    assert m2.get("poster_override") == 3 and {t["kind"]: t for t in m2["thumbs"]}["poster"]["frame"] == 3
    # 10/50/90 mode
    db.set_setting("thumb_mode", "p105090")
    clipmeta.build(jid, os.path.join(first["root"], first["rel_dir"]))
    m3 = json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (jid, mp4[0]["rel"]))["meta_json"])
    assert [t["kind"] for t in m3["thumbs"]] == ["p10", "p50", "p90"]
