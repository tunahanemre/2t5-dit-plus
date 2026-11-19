"""wave 2: every DIT+ report renders in the ONE 2T5 document look (kit page, dark first, Dark/Light/Blue/System, logo, square) and the PDFs are paper.
Fixtures only. Set DOCLOOK_OUT=<dir> to keep the 11 kinds as .html / .pdf files for screenshots."""
import os, re
from helpers_lite import lite, seed, tech
from dit import db, reports, reports2, reports3, syncstatus, doclook

CLIPS = [{"rel": "CLIPS/A001_C001.mov", "size": 10_000_000, "tech": tech(4.0)},
         {"rel": "CLIPS/A001_C002.mov", "size": 8_000_000, "tech": tech(2.0, w=1080, h=1920)},
         {"rel": "SOUND/S001.wav", "size": 2_000_000, "tech": {"duration": 30.0, "readable": True, "audio": "pcm_s24le 2 ch", "codec": "pcm_s24le"}}]


def _docs(lite):
    jid = seed(lite, CLIPS, extra_files=[("CLIPS/A001_C001M01.XML", 3000)])
    db.set_setting("report_header", {"production": "Fixture Production", "client": "Fixture Client", "roles": {"dit": "Fixture DIT"}})
    return jid, [
        ("card", reports.render_html, reports.render_pdf, reports.card_doc(jid)),
        ("day", reports.render_html, reports.render_pdf, reports.day_doc(lite.did)),
        ("project", reports.render_html, reports.render_pdf, reports.project_doc(lite.pid)),
        ("clip", reports.render_html, reports.render_pdf, reports.clip_doc(jid, "CLIPS/A001_C001.mov")),
        ("thumbnails", reports2.render_html, reports2.render_pdf, reports2.thumb_doc(jid)),
        ("clips", reports2.render_html, reports2.render_pdf, reports2.clips_doc(jid, "Standard")),
        ("volume", reports2.render_html, reports2.render_pdf, reports2.volume_doc(jid, "A")),
        ("shootday", reports2.render_html, reports2.render_pdf, reports3.shootday_doc(lite.did)),
        ("contact", reports2.render_html, reports2.render_pdf, reports3.contact_doc(jid)),
        ("handover-day", reports.render_html, reports.render_pdf, reports.day_doc(lite.did)),     # reports.handover() renders exactly these two for day_report.html / .pdf
    ]


def test_every_report_kind_has_the_one_look(lite):
    out = os.environ.get("DOCLOOK_OUT")
    if out: os.makedirs(out, exist_ok=True)
    jid, docs = _docs(lite)
    for name, rh, rp, doc in docs:
        h = rh(doc).decode()
        assert '<html lang="en" data-theme="dark">' in h, name                       # starts dark, no-JS fallback is dark too
        assert 'data-t5d-theme="blue"' in h and 'data-t5d-theme="system"' in h, name       # Dark / Light / Blue / System toggle
        assert "© 2T5 Film — Berlin · Istanbul" in h.replace("&copy;", "©").replace("&mdash;", "—").replace("&middot;", "·"), name
        assert h.count(">2t5.co<") == 1 and "Revision" in h and "this file is not edited" in h, name           # one brand element (the logo) and the website once
        assert "#2a56d4" not in h and "border-radius:3px" not in h and "border-radius:4px" not in h and "border-radius:2px" not in h, name
        assert "border-left:3px" not in h, name
        pdf = rp(doc)
        assert pdf[:5] == b"%PDF-", name
        if out:
            open(os.path.join(out, name + ".html"), "wb").write(h.encode()); open(os.path.join(out, name + ".pdf"), "wb").write(pdf)


def test_sound_report_has_the_one_look(lite):
    jid, _ = _docs(lite)
    rep = syncstatus.report(job_id=jid)
    h, ct = syncstatus.render(rep, "html")
    h = h.decode()
    assert ct.startswith("text/html") and '<html lang="en" data-theme="dark">' in h and 'data-t5d-theme="blue"' in h and ">2t5.co<" in h
    assert "Sound report" in h
    out = os.environ.get("DOCLOOK_OUT")
    if out:
        os.makedirs(out, exist_ok=True); open(os.path.join(out, "sound.html"), "wb").write(h.encode())


def test_vendored_assets_load_and_paper_palette_is_the_light_theme():
    css = open(os.path.join(doclook.ASSETS, "tokens.css"), encoding="utf-8").read()
    light = css.split(':root[data-theme="light"]')[1].split("}")[0]
    for v in (doclook.CREAM, doclook.INK, doclook.RED, doclook.RED_TEXT):
        assert v.upper() in light.upper()
    assert doclook.DEFAULT_THEME == "dark"
