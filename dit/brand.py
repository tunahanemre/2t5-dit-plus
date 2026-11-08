"""2T5 branding for the reports a production receives (card, day, clips, thumbnails, project; HTML and PDF): the 2T5 lockup (the mark, FILM under it, a smaller
muted 2t5.co, the same as 2T5 DECK+) beside "2T5 DIT+ / by 2T5 Film" in the header, "Made with 2T5 DIT+ · 2T5 Film · 2t5.co" in the footer. One place, so every report
kind carries the same mark. The mark is the official 2T5 Film logo in ink (#0a0908), for a white page. This is NOT the dailies / proxy burn-in watermark
(the user's own setting): that code is untouched."""
from __future__ import annotations
import base64, functools, html, os

MARK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "assets", "brand", "2t5-mark-ink-sm.png")
NAME = "2T5 DIT+"
COMPANY = "2T5 Film"
SITE = "2t5.co"
URL = "https://2t5.co"
FOOT = "Made with 2T5 DIT+ · 2T5 Film · 2t5.co"
INK = "#0a0908"

CSS = """
.bb{display:flex;align-items:center;gap:18px;margin:0 0 14px;padding:0 0 10px;border-bottom:1px solid #1c1e22}
.bb .lk{display:inline-flex;flex-direction:column;align-items:center;gap:4px}.bb .lk img{height:46px;width:auto;display:block}
.bb .lkf{font:700 10.5px/1 system-ui,-apple-system,sans-serif;letter-spacing:.55em;padding-left:.55em;color:#0a0908}
.bb .lku{font:500 9.5px/1.2 ui-monospace,Menlo,monospace;letter-spacing:.05em;color:#5f636c;text-decoration:none}
.bb .bt{display:flex;flex-direction:column;line-height:1.15}
.bb b{font:800 17px/1.1 system-ui,-apple-system,sans-serif;letter-spacing:.08em;color:#0a0908}.bb small{font:600 11px system-ui,-apple-system,sans-serif;letter-spacing:.06em;color:#5f636c;margin-top:3px}
.bf{display:flex;align-items:center;justify-content:center;gap:10px;margin:26px 0 4px;padding-top:12px;border-top:1px solid #d6d3cc;font:600 11.5px system-ui,-apple-system,sans-serif;letter-spacing:.05em;color:#3a3d44}
.bf img{height:18px;width:auto}.bf a{color:inherit;text-decoration:none}
@media print{.bb{break-after:avoid}.bf{break-inside:avoid}}
"""


@functools.lru_cache(maxsize=1)
def _data_uri():
    try:
        return "data:image/png;base64," + base64.b64encode(open(MARK, "rb").read()).decode()
    except OSError:                                      # a missing asset must never fail a report: the text brand still shows
        return ""


def style():
    return "<style>%s</style>" % CSS


def header_html():
    u = _data_uri()
    lock = "<span class=lk>%s<span class=lkf>FILM</span><a class=lku href='%s'>%s</a></span>" % (("<img alt='2T5 Film logo' src='%s'>" % u) if u else "", URL, SITE)
    return "<div class=bb>%s<span class=bt><b>%s</b><small>by %s</small></span></div>" % (lock, html.escape(NAME), html.escape(COMPANY))


def footer_html():
    u = _data_uri()
    return "<div class=bf>%s<span>Made with %s · %s · <a href='%s'>%s</a></span></div>" % (("<img alt='' src='%s'>" % u) if u else "", html.escape(NAME), html.escape(COMPANY), URL, SITE)


def pdf_header():
    """A reportlab flowable: the lockup (mark, FILM, 2t5.co), then '2T5 DIT+ / by 2T5 Film', then a rule."""
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, Table, TableStyle
    name = ParagraphStyle("bn", fontName="Helvetica-Bold", fontSize=14, leading=15, textColor=colors.HexColor(INK))
    by = ParagraphStyle("bby", fontName="Helvetica", fontSize=8, leading=10, textColor=colors.HexColor("#5f636c"))
    film = ParagraphStyle("bfilm", fontName="Helvetica-Bold", fontSize=6.5, leading=8, alignment=1, textColor=colors.HexColor(INK), charSpace=3.2)
    url = ParagraphStyle("burl", fontName="Helvetica", fontSize=6, leading=7.5, alignment=1, textColor=colors.HexColor("#5f636c"))
    lock = []
    if os.path.isfile(MARK):
        try:
            h = 11 * mm; lock.append([Image(MARK, width=h * 300 / 232.0, height=h)])   # the mark is 1.29:1
        except Exception:
            pass
    lock += [[Paragraph("FILM", film)], [Paragraph("<a href='%s' color='#5f636c'>%s</a>" % (URL, SITE), url)]]
    lt = Table(lock, colWidths=[24 * mm])
    lt.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
    t = Table([[lt, [Paragraph(html.escape(NAME), name), Paragraph("by " + html.escape(COMPANY), by)]]], colWidths=[30 * mm, 242 * mm], hAlign="LEFT")
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("LINEBELOW", (0, 0), (-1, 0), .6, colors.HexColor(INK))]))
    return t


def pdf_footer(canvas, doc):
    """onFirstPage / onLaterPages: 'Made with 2T5 DIT+ · 2T5 Film · 2t5.co' with the mark, centred in the bottom margin of every page."""
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    canvas.saveState()
    w = doc.pagesize[0]
    text = FOOT
    canvas.setFont("Helvetica", 7.5); canvas.setFillColor(colors.HexColor("#3a3d44"))
    tw = canvas.stringWidth(text, "Helvetica", 7.5)
    mh = 4 * mm; mw = mh * 300 / 232.0
    x0 = (w - (tw + mw + 3 * mm)) / 2.0
    if os.path.isfile(MARK):
        try: canvas.drawImage(MARK, x0, 4.2 * mm, width=mw, height=mh, mask="auto")
        except Exception: pass
    canvas.drawString(x0 + mw + 3 * mm, 5.4 * mm, text)
    canvas.linkURL(URL, (x0 + mw + 3 * mm + tw - canvas.stringWidth(SITE, "Helvetica", 7.5), 4 * mm, x0 + mw + 3 * mm + tw, 8 * mm), relative=0)
    canvas.setStrokeColor(colors.HexColor("#d6d3cc")); canvas.setLineWidth(.4)
    canvas.line(doc.leftMargin, 10 * mm, w - doc.rightMargin, 10 * mm)
    canvas.restoreState()
