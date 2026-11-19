"""The report in the 2T5 house style (dit/reportdoc.py), from the maintainer's first real offload (2026-11-11: GoPro HERO8 Black card, three chapters, 4 camera WAVs, stills, a junk
file, no project camera). Checks: no empty rows, no fact twice, headings stay with their tables (PDF), GoPro identification, local times, the clips table, one brand element,
every file still in the CSV/JSON, and (PDF) no word wider than its column. The browser side (no word broken inside a cell, light/dark, three widths) is tests/ui_report_nobreak.py."""
import json, os, re, shutil, subprocess
import pytest
from helpers_lite import lite, seed, tech
from dit import db, reports, reportdoc

MAIN_LABELS = {"REPORT SUMMARY", "CAMERA AND CARD", "OFFLOAD", "DESTINATIONS", "CLIPS", "STILLS", "SOUND FILES", "CARD SAFETY", "SOUND SYNC (ADVISORY)", "OBJECTS", "PRODUCTION", "ERRORS AND WARNINGS"}
GP = "DCIM/100GOPRO/"
EV = [{"kind": "folder/naming", "field": "format", "value": "Canon EOS R5 (stills body, DCIM movies)", "source": "GH018953.MP4"},
      {"kind": "folder/naming", "field": "format", "value": "GoPro (HERO6 Black to HERO13 Black, MAX, MAX2, HERO, LIT HERO)", "source": "DCIM"},
      {"kind": "sidecar", "field": "model", "value": "HERO8 Black", "source": "MISC/version.txt"},
      {"kind": "clip-meta", "field": "camera", "value": "GoPro AVC encoder", "source": GP + "GH018953.MP4"}]


@pytest.fixture
def gopro_card(lite):
    return build_gopro_card(lite)


def build_gopro_card(lite):
    t50 = lambda dur, tc, tco: tech(dur=dur, fps=50, w=2704, h=1520, codec="h264", tc=tc, tc_out=tco, camera="GoPro AVC encoder", fps_flag=True, fps_expected=25.0)
    clips = [{"rel": GP + "GH018953.MP4", "size": 4010961571, "tech": t50(300.0, "13:56:25:05", "14:01:25:05")}, {"rel": GP + "GH028953.MP4", "size": 4010625859, "tech": t50(300.0, "14:01:25:05", "14:06:25:05")},
             {"rel": GP + "GH038953.MP4", "size": 234978638, "tech": t50(58.7, "14:06:25:05", "14:07:23:42")}, {"rel": GP + "GH018954.MP4", "size": 1151899432, "tech": t50(84.4, "15:06:02:29", "15:07:26:49")},
             {"rel": GP + "GOPR8951.JPG", "size": 5435055, "tech": tech(dur=0.0, fps=25, w=4000, h=3000, codec="mjpeg", tc="")}]
    side = [(GP + "GH018953.THM", 18200), (GP + "GH028953.THM", 14480), (GP + "GH038953.THM", 17850), (GP + "GH018954.THM", 15270), (GP + "GH018953.WAV", 245760000), (GP + "GH028953.WAV", 245760000),
            (GP + "GH038953.WAV", 14350000), (GP + "GH018954.WAV", 64770000), (GP + "GL018953.LRV", 110260000), (GP + "GL028953.LRV", 110210000), (GP + "GL038953.LRV", 6500000), (GP + "GL018954.LRV", 29010000),
            ("DCIM/leinfo.sav", 8), ("Get_started_with_GoPro.url", 139), ("MISC/version.txt", 161), ("mdb8.db", 12288)]
    jid = seed(lite, clips, pname="2026-11-TEST", cam="Cam A", day_date="2026-11-11", extra_files=side)
    db.run("UPDATE job SET camera_id=NULL, card_label=NULL, roll=NULL, identity='unresolved', identity_reason='no registered card and the files do not clearly name one camera', source_name='Untitled', "
           "source_uuid='00000000-0000-0000-0000-000000000007', started='2026-11-11T12:26:23', finished='2026-11-11T12:45:32', guess_json=? WHERE id=?",
           (json.dumps({"evidence": {"items": EV}, "decision": {"action": "ask", "level": "none", "reason": "no registered card"}}), jid))
    db.run("UPDATE job_dest SET mhl_path=root||'/'||rel_dir||'/ascmhl/0001_CARD_2026-11-11_093554Z.mhl', mhl_ok=1 WHERE job_id=?", (jid,))
    return jid


def split(htm):
    t = htm.decode()
    i = t.index("<div class=apx-t>")
    return t[:i], t[i:]


def text_of(frag):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", frag))


def test_gopro_identification_and_no_canon_guess_outside_the_appendix(gopro_card):
    doc = reports.card_doc(gopro_card)
    assert dict(next(x for x in doc["sections"] if x["h"] == "Camera and card")["kv"])["Camera"].startswith("GoPro HERO8 Black")
    main, apx = split(reports.render_html(doc))
    assert "GoPro HERO8 Black" in main and "camera not resolved" not in main and "Canon" not in main
    assert "Canon EOS R5" in apx and "overruled" in apx                       # the weaker guess is only in the evidence appendix, marked as overruled
    assert any("GoPro HERO8 Black" in f and "_UNRESOLVED" in f for f in doc["flags"]) and not any(f.startswith("Identity not resolved") for f in doc["flags"])


def test_no_empty_rows_and_no_zero_capacity(gopro_card):
    main, _ = split(reports.render_html(reports.card_doc(gopro_card)))
    for dt, dd in re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", main, re.S):
        assert text_of(dd).strip(), "empty row printed: %s" % dt
    assert not re.search(r"Capacity</dt><dd>\s*0 B", main)
    for gone in ("Camera body", "Camera asset", "Body serial", "Operator", "Card asset", "Roll"):
        assert "<dt>%s</dt>" % gone not in main


def test_each_fact_appears_once(gopro_card):
    main, _ = split(reports.render_html(reports.card_doc(gopro_card)))
    labels = re.findall(r"<dt>(.*?)</dt>", main)
    dup = {l for l in labels if labels.count(l) > 1}
    assert not dup, dup
    for once in ("Decode check", "Clip and reel gaps", "Cleared to format in the camera"):
        assert labels.count(once) <= 1
    uuid = "00000000-0000-0000-0000-000000000007"
    assert text_of(main).count(uuid) <= 1 and text_of(main).count("Volume name") <= 1


def test_clips_table_one_row_per_take_no_chapter_list_stills_apart(gopro_card):
    doc = reports.card_doc(gopro_card)
    main, apx = split(reports.render_html(doc))
    secs = {s["h"]: s for s in doc["sections"]}
    assert [c["name_disp"] for c in secs["Clips"]["clips"]] == ["GoPro 8953", "GoPro 8954"]
    assert [os.path.basename(c["name"]) for c in secs["Stills"]["clips"]] == ["GOPR8951.JPG"] and "Stills" in secs and secs["Stills"].get("group") == "still"
    assert "GH028953.MP4" not in main and "GH038953.MP4" not in main                          # the file list is in the appendix, not in a cell
    assert "leinfo.sav" not in main and "leinfo.sav" in apx and "version.txt" in apx
    still = main[main.index("<h2>Stills</h2>"):]
    assert "Duration" not in still.split("</table>")[0] and "Timecode" not in still.split("</table>")[0]
    c0 = secs["Clips"]["clips"][0]
    assert c0["fps_val"] == 50 and c0["fps_note"] == "not 25" and c0["fps"] == "50 (NOT 25.0)"   # the amber flag; the old string stays in CSV / JSON
    assert ">50<" in main.replace("</span>", "<") and "<span class=chip>not 25</span>" in main
    assert "2704×1520" in main and "2704x1520" not in text_of(main)                       # one unbreakable symbol, not a wrapped 'x'
    assert "3 chapters" in main and "RAW audio (WAV)" in main and "with low-res proxies and thumbnails" in main
    assert "LRV" not in main and "THM" not in main                                           # proxies and thumbnails are never named in the clip rows


def test_times_are_local_and_readable_and_the_zone_is_said_once(gopro_card):
    main, apx = split(reports.render_html(reports.card_doc(gopro_card)))
    assert not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", main)
    assert "11 Nov 2026, 12:26:23" in main and text_of(main).count("Times are local") == 1
    dest = main[main.index("<h2>Destinations</h2>"):main.index("</table>", main.index("<h2>Destinations</h2>"))]
    assert "Z.mhl" not in re.sub(r'(title|data-full|data-copy|aria-label)="[^"]*"', "", dest)  # the UTC stamp in the file NAME is shown as a local time; the real name is the tooltip / what Copy copies


def test_paths_are_short_with_a_copy_button_and_the_full_paths_are_in_the_appendix(gopro_card):
    doc = reports.card_doc(gopro_card)
    main, apx = split(reports.render_html(doc))
    dest = main[main.index("<h2>Destinations</h2>"):]
    assert dest.count("class=cp") >= 4 and "data-copy=" in dest                                # path + MHL, two copies
    shown = re.findall(r"<span class=ps>(.*?)</span>", dest)
    assert shown and all(len(x) <= 56 and "…" in x or len(x) <= 56 for x in shown)
    assert "Full paths and names" in apx and "ascmhl/0001_CARD_2026-11-11_093554Z.mhl" in apx
    assert reportdoc.short_path("/Volumes/STUDIO-ARCHIVE-A/_DIT-OFFLOADS/P/_UNRESOLVED/20261111-122622-Untitled-2A69/CARD").startswith("STUDIO-ARCHIVE-A › …/")


def test_data_rate_ceiling_for_gopro_hero8_is_found_in_the_library(gopro_card):
    sec = next(x for x in reports.card_doc(gopro_card)["sections"] if x["h"] == "Report Summary")
    pred = dict(sec["kv"])["Predicted GB per recorded minute"]
    assert pred.startswith("up to 0.750") and "ceiling" in pred and "none at 50" in pred and "no prediction" not in pred


def test_one_brand_element_and_the_website_once(gopro_card):
    htm = reports.render_html(reports.card_doc(gopro_card)).decode()
    vis = text_of(htm.split("<main>")[1].split("<script>")[0])
    assert htm.count('<a class="t5d-logo-link"') == 1 and "DIT+ report" in htm                # the ONE 2T5 document look: the kit header carries the logo, "DIT+ report" is its eyebrow
    for gone in ("by 2T5 Film", "Made with", "FILM", "2T5 DIT+ /"):
        assert gone not in vis, gone
    assert vis.count("2t5.co") == 1
    assert '<html lang="en" data-theme="dark">' in htm and 'data-t5d-theme="blue"' in htm and "border-radius" not in reportdoc.CSS and "overflow-wrap:anywhere" not in reportdoc.CSS and "hyphens:none" in reportdoc.CSS


def test_table_rule_nowrap_and_headings_kept_with_content_in_css():
    css = reportdoc.CSS
    assert re.search(r"table\.t td\{[^}]*white-space:nowrap", css) and re.search(r"table\.t th\{[^}]*white-space:nowrap", css)
    assert re.search(r"\.sec>h2[^{]*\{[^}]*break-after:avoid", css) and "table.t tr{break-inside:avoid" in css


def test_every_file_is_still_in_csv_and_json(gopro_card):
    doc = reports.card_doc(gopro_card)
    csv_ = reports.render_csv(doc).decode()
    rels = [r["rel"] for r in db.q("SELECT rel FROM job_file WHERE job_id=?", (gopro_card,))]
    for rel in rels:
        assert rel in csv_, rel
    js = json.loads(reports.render_json(doc))
    assert js["appendix"] and any(s["h"] == "All files and checksums" for s in js["appendix"])


def test_pdf_headings_never_alone_at_a_page_foot_and_no_word_wider_than_its_column(gopro_card):
    doc = reports.card_doc(gopro_card)
    reportdoc.AUDIT = []
    try:
        pdf = reports.render_pdf(doc)
        assert not reportdoc.AUDIT, reportdoc.AUDIT
    finally:
        reportdoc.AUDIT = None
    p = "/tmp/_house_style_test.pdf"
    open(p, "wb").write(pdf)
    try:
        n = int(re.search(r"Pages:\s+(\d+)", subprocess.run(["pdfinfo", p], capture_output=True, text=True).stdout).group(1))
        heads = MAIN_LABELS | {"APPENDIX"} | {"%s · %s" % (chr(65 + i), h.upper()) for i, h in enumerate(("Full paths and names", "All files and checksums", "How the camera was identified"))}
        for k in range(1, n + 1):
            lines = [x.strip() for x in subprocess.run(["pdftotext", "-f", str(k), "-l", str(k), "-layout", p, "-"], capture_output=True, text=True).stdout.splitlines() if x.strip()]
            body = [x for x in lines if not re.search(r"2t5\.co\s+Page \d+", x)]
            assert body and body[-1].upper() not in heads, "page %d ends with the heading %r" % (k, body[-1])
    finally:
        os.remove(p)


def test_the_other_reports_use_the_same_generator(gopro_card):
    from dit import reports2
    for doc in (reports.day_doc(db.one("SELECT day_id d FROM job WHERE id=?", (gopro_card,))["d"]), reports2.clips_doc(gopro_card), reports2.thumb_doc(gopro_card)):
        htm = reports2.render_html(doc).decode() if doc["level"] in ("clips", "thumbs") else reports.render_html(doc).decode()
        assert '<a class="t5d-logo-link"' in htm and "by 2T5 Film" not in htm and "Made with" not in htm and "hyphens:none" in htm
        assert reports.render_pdf(doc)[:4] == b"%PDF"
