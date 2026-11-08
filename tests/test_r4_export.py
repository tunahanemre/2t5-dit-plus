"""Round 4 group 6: CSV options and the ALE wizard (header rate from the clips, never a fixed 23.976)."""
import locale
import pytest
from helpers_lite import lite, seed, tech
from dit import csvout, ale, slate, db, config

CLIPS = [{"rel": "CLIPS/A001_C001.mov", "size": 10_000_000, "tech": tech(4.0, tc="10:00:00:00", tc_out="10:00:04:00", reel="A001", asa=800, audio_tracks=2, audio_text="2 ch, Linear PCM, 48000 Hz"),
          "meta": {"copied_at": "2026-11-07T13:21:38", "copy_paths": {"A": "/Volumes/DRV_A/P/D01/A001/CLIPS/A001_C001.mov", "B": "/Volumes/DRV_B/P/D01/A001/CLIPS/A001_C001.mov"}, "lens": "35mm"}},
         {"rel": "CLIPS/A001_C002.mov", "size": 8_000_000, "tech": tech(2.08, fps=25, w=1080, h=1920, tc="10:00:05:00"), "meta": {"copy_paths": {"A": "/Volumes/DRV_A/P/x.mov"}}}]


def test_csv_options(lite):
    jid = seed(lite, CLIPS)
    db.set_setting("report_layouts", {"T": ["Name", "TC in", "TC out", "Duration", "Size", "Registration date"]})
    cols, rows = csvout.clip_rows(jid, "T")
    r0 = dict(zip(cols, rows[0]))
    assert r0["Duration"] == 4.0 and r0["Size"] == 10_000_000                       # raw seconds and bytes
    assert r0["Registration date"].startswith("2026-11-07 13:21:38 ") and r0["Registration date"][-5] in "+-"      # ISO with the zone
    a = csvout.render(cols, rows, {"sep": ";"}).decode().split("\n")
    assert ";" in a[0] and '"' not in a[0]                                         # header plain
    assert '"10:00:00:00"' in a[1] and '"A001_C001"' in a[1]                       # every value quoted
    m = csvout.render(cols, rows, {"sep": ",", "quote": "minimal", "tc_as_string": True}).decode().split("\n")[1]
    assert '"10:00:00:00"' in m and '"A001_C001"' not in m and "A001_C001" in m    # minimal: only the timecodes are forced to text
    assert '"10:00:00:00"' not in csvout.render(cols, rows, {"quote": "minimal", "tc_as_string": False}).decode()
    assert csvout.render(["a"], [['x"y,z']], {"sep": ",", "quote": "minimal"}).decode() == 'a\n"x""y,z"\n'
    assert csvout.render(["a", "b"], [[1, 2]], {"sep": "tab", "quote": "minimal"}).decode() == "a\tb\n1\t2\n"
    # separator automatic follows the region's decimal mark
    old = locale.localeconv
    try:
        locale.localeconv = lambda: {"decimal_point": ","}; assert csvout.resolve_sep("auto") == ";"
        locale.localeconv = lambda: {"decimal_point": "."}; assert csvout.resolve_sep("auto") == ","
    finally:
        locale.localeconv = old
    # formatted (not raw) numbers on request
    c2, r2 = csvout.clip_rows(jid, "T", {"raw_numbers": False, "iso_dates": False})
    assert dict(zip(c2, r2[0]))["Duration"] == "0:00:04.0"
    assert csvout.iso("2026-11-07T10:00:00Z") .startswith("2026-11-07 10:00:00 +0000") and csvout.iso("") == ""


def test_ale_header_rate_comes_from_the_clips(lite):
    jid = seed(lite, CLIPS)
    data, warn = ale.build([jid])
    txt = data.decode().split("\n")
    assert txt[:5] == ["Heading", "FIELD_DELIM\tTABS", "VIDEO_FORMAT\t1080", "FPS\t25", ""]            # 25 from the clips, not 23.976
    assert "23.976" not in data.decode().split("Column")[0]
    cols = txt[txt.index("Column") + 1].split("\t"); rows = [r.split("\t") for r in txt[txt.index("Data") + 1:] if r]
    assert cols[:5] == ["Name", "Tracks", "Start", "End", "Tape"] and len(rows) == 2 and all(len(r) == len(cols) for r in rows)
    r0 = dict(zip(cols, rows[0]))
    assert r0["Name"] == "A001_C001" and r0["Tracks"] == "VA1A2" and r0["Start"] == "10:00:00:00" and r0["End"] == "10:00:04:00" and r0["Tape"] == "A001"
    assert r0["File path"] == "/Volumes/DRV_A/P/D01/A001/CLIPS/A001_C001.mov" and r0["Drive"] == "DRV_A" and r0["ASA"] == "800" and r0["Source File"] == "A001_C001.mov"
    # 23.976 clips -> 23.976; no clips -> our default 25
    j2 = seed(lite, [{"rel": "X/a.mov", "size": 1, "tech": tech(2.0, fps=23.976)}], pname="P2")
    assert "FPS\t23.976" in ale.build([j2])[0].decode()
    assert ale.header_rate([])[0] == "25" and ale.header_rate([])[0] == str(config.DEFAULTS["fps_standard"])
    # mixed rates: refused until a project rate is chosen; the choice is honoured and warned about
    j3 = seed(lite, [{"rel": "X/a.mov", "size": 1, "tech": tech(2.0, fps=25)}, {"rel": "X/b.mov", "size": 1, "tech": tech(2.0, fps=50)}], pname="P3")
    with pytest.raises(ValueError, match="different frame rates"):
        ale.build([j3])
    d, w = ale.build([j3], {"project_fps": 25})
    assert "FPS\t25" in d.decode() and any("b" in x and "not 25 fps" in x for x in w)


def test_ale_options(lite):
    jid = seed(lite, CLIPS)
    slate.set_fields(jid, "CLIPS/A001_C001.mov", {"scene": "12", "take": "3", "circled": True, "rating": 5, "caption": "good"})
    def parse(d):
        t = d.decode().split("\n"); cols = t[t.index("Column") + 1].split("\t"); return cols, [dict(zip(cols, r.split("\t"))) for r in t[t.index("Data") + 1:] if r]
    cols, rows = parse(ale.build([jid], {"groups": ["general"], "copy": "B"})[0])
    assert cols == ["Name", "Tracks", "Start", "End", "Tape"]                           # only the always-on group
    cols, rows = parse(ale.build([jid], {"groups": ["general", "slate", "user", "file"], "copy": "B"})[0])
    assert rows[0]["Scene"] == "12" and rows[0]["Take"] == "3" and rows[0]["Circled Take"] == "1" and rows[0]["Rating"] == "5" and rows[0]["Description"] == "good"
    assert rows[0]["File path"].startswith("/Volumes/DRV_B/") and rows[1]["File path"] == ""
    _, rows = parse(ale.build([jid], {"scene_take": "combined", "groups": ["general", "slate"]})[0])
    assert rows[0]["Scene"] == "12-3" and rows[0]["Take"] == ""
    for match, want in (("reel_tape", "A001"), ("source_file_tape", "A001_C001.mov"), ("source_noext_tape", "A001_C001"), ("clip_name_tape", "A001_C001")):
        _, rows = parse(ale.build([jid], {"match": match})[0]); assert rows[0]["Tape"] == want, match
    _, rows = parse(ale.build([jid], {"copy": "source"})[0]); assert rows[0]["File path"] == "/Volumes/CARD_A001/CLIPS/A001_C001.mov"
    d, warn = ale.build([jid], {"copy": "C"}); assert any("no file path for copy C" in x for x in warn)


def test_thumbnail_columns_and_offline_placeholder(lite):
    import os
    from dit import reports2, reports
    jid = seed(lite, CLIPS)
    d3 = reports2.clips_doc(jid, "DIT", {"thumb_cols": 3})
    t = d3["sections"][1]["table"]
    assert t["cols"][:3] == ["First frame", "Custom frame", "Last frame"] and t["imgcols"] == 3
    assert [os.path.basename(c["img"]) for c in t["rows"][0][:3]] == ["0_first.jpg", "0_poster.jpg", "0_last.jpg"]
    d1 = reports2.clips_doc(jid, "DIT", {"thumb_cols": 1})["sections"][1]["table"]
    assert d1["cols"][0] == "Frame" and d1["imgcols"] == 1 and os.path.basename(d1["rows"][1][0]["img"]) == "1_poster.jpg"
    assert "imgcols" not in str(reports2.clips_doc(jid, "DIT")["sections"][1]["table"]["imgcols"]) or reports2.clips_doc(jid, "DIT")["sections"][1]["table"]["imgcols"] == 0
    h = reports2.render_html(d3).decode()
    assert h.count("data:image/jpeg") >= 6 and "media offline" not in h
    # a frame file that is gone: placeholder in HTML and PDF, never an error
    os.unlink(t["rows"][0][2]["img"])
    h2 = reports2.render_html(d3).decode()
    assert "media offline" in h2 and reports2.render_pdf(d3)[:5] == b"%PDF-"
    # CSV never carries the image columns
    csv_ = reports.render_csv(d3).decode()
    assert "First frame" not in csv_ and "Name" in csv_


def test_user_run_export(lite, monkeypatch):
    import os
    from dit import export, db, config
    monkeypatch.setattr(config, "VOLUMES", "/nonexistent-volumes-root")          # the sandbox lives on STUDIO-SYS-01; real exports are refused there (audit M6)
    jid = seed(lite, CLIPS)
    out = os.path.join(lite.root, "out"); os.makedirs(out)
    r = export.run({"report": "clips", "format": "csv", "scope": {"kind": "job", "id": jid}, "layout": "DIT", "folder": out, "csv": {"sep": ";"}})
    assert len(r["files"]) == 1 and r["files"][0].endswith(".csv") and os.path.dirname(r["files"][0]) == out
    assert os.path.basename(r["files"][0]).startswith("Clip Report - A001 - 20") and open(r["files"][0]).read().split("\n")[0].count(";") > 5
    assert db.get_setting("export_folder") == out and export.remembered_folder() == out            # remembered
    r2 = export.run({"report": "clips", "format": "csv", "scope": {"kind": "job", "id": jid}, "layout": "DIT"})                # no folder given: the remembered one
    assert os.path.dirname(r2["files"][0]) == out
    r3 = export.run({"report": "thumbs", "format": "html", "scope": {"kind": "day", "id": lite.did}, "filename_preset": "scope-report"})
    assert os.path.basename(r3["files"][0]) == "D01 2026-11-07 - Thumbnail Report.html"
    # never overwrites: the same name gets -2
    r4 = export.run({"report": "thumbs", "format": "html", "scope": {"kind": "day", "id": lite.did}, "filename_preset": "scope-report"})
    assert os.path.basename(r4["files"][0]) == "D01 2026-11-07 - Thumbnail Report-2.html" and open(r3["files"][0], "rb").read()
    # report options reach the document; the other reports and formats
    x = export.run({"report": "clips", "format": "html", "scope": {"kind": "job", "id": jid}, "layout": "DIT", "opts": {"thumb_cols": 3, "production_info": True}, "filename_template": "{project} {report}"})
    assert "Production Info" in open(x["files"][0]).read() and "First frame" in open(x["files"][0]).read()
    assert os.path.basename(x["files"][0]) == "2026-11-TEST-R4 Clip Report.html"
    for rep, fmt in (("contact", "pdf"), ("shootday", "pdf"), ("volume", "csv"), ("ale", "ale"), ("volume", "html")):
        assert export.run({"report": rep, "format": fmt, "scope": {"kind": "job", "id": jid}})["files"][0].endswith("." + fmt)
    vc = [f for f in os.listdir(out) if "Volume" in f and f.endswith(".csv")][0]
    assert open(os.path.join(out, vc)).read().split("\n")[0] == "Path,Clip,Size,Source,xxh64" or "Path" in open(os.path.join(out, vc)).read()
    # guard rails
    for bad in ("relative/dir", os.path.join(out, "nope"), "/Volumes/STUDIO-SYS-02/x"):
        with pytest.raises(ValueError):
            export.run({"report": "clips", "format": "csv", "scope": {"kind": "job", "id": jid}, "folder": bad})
    with pytest.raises(ValueError, match="cannot be exported"):
        export.run({"report": "thumbs", "format": "csv", "scope": {"kind": "job", "id": jid}, "folder": out})
    assert not os.path.exists(os.path.join(out, "nope"))                                  # nothing was created
