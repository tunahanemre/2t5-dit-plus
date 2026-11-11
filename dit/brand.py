"""2T5 branding of the reports a production receives (card, day, clips, thumbnails, project; HTML and PDF), in the house document style (reference/visual-style.md).
ONE brand element, nothing else: the 2T5 mark in the header followed by the words "DIT+ report", and the website once in the
footer. No "FILM", no "by 2T5 Film", no "Made with ...". The mark is the official 2T5 logo: ink on a light page, white on a dark page (two images, the stylesheet picks one).
This is NOT the dailies / proxy burn-in watermark (the user's own setting): that code is untouched."""
from __future__ import annotations
import base64, functools, html, os

_BRAND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "assets", "brand")
MARK = os.path.join(_BRAND, "2t5-mark-ink-sm.png")          # ink (#0a0908), 300 x 232, for a white page and for the PDF
MARK_WHITE = os.path.join(_BRAND, "2t5-mark-white.png")      # white, 1524 x 1180, for a dark page
NAME = "DIT+ report"
SITE = "2t5.co"
URL = "https://2t5.co"
INK = "#0a0908"


@functools.lru_cache(maxsize=2)
def _uri(path):
    try:
        return "data:image/png;base64," + base64.b64encode(open(path, "rb").read()).decode()
    except OSError:                                      # a missing asset must never fail a report: the words still show
        return ""


def _data_uri():
    return _uri(MARK)


def mark_html():
    ink, wh = _uri(MARK), _uri(MARK_WHITE)
    return ("<img class='lg lg-ink' alt='2T5' src='%s'><img class='lg lg-white' alt='' aria-hidden='true' src='%s'>" % (ink, wh)) if ink else "<b class=lg-t>2T5</b>"


def header_html(kind=None):
    """The ONE brand element: logo, then 'DIT+ report'."""
    return "<header class=rh><a class=rb href='%s' aria-label='2T5'>%s<span class=rk>%s</span></a></header>" % (URL, mark_html(), html.escape(NAME))


def footer_html():
    """Short: the website, once."""
    return "<span class=bs><a href='%s'>%s</a></span>" % (URL, SITE)


def pdf_header(kind=None):
    """A reportlab flowable: the mark and 'DIT+ report', then a hairline."""
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, Table, TableStyle
    name = ParagraphStyle("bn", fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=colors.HexColor("#5c5650"), charSpace=1.6)
    cells = []
    if os.path.isfile(MARK):
        try:
            h = 8 * mm; cells.append(Image(MARK, width=h * 300 / 232.0, height=h))
        except Exception:
            cells.append("")
    else:
        cells.append("")
    cells.append(Paragraph(html.escape(NAME.upper()), name))
    t = Table([cells], colWidths=[14 * mm, 259 * mm], hAlign="LEFT")        # spans the page width (A4 landscape less 12 mm margins)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("LINEBELOW", (0, 0), (-1, 0), .6, colors.HexColor(INK))]))
    return t


def pdf_footer(canvas, doc):
    """onFirstPage / onLaterPages: the website once, centred, and the page number at the right."""
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    canvas.saveState()
    w = doc.pagesize[0]
    canvas.setStrokeColor(colors.HexColor("#d6d3cc")); canvas.setLineWidth(.4)
    canvas.line(doc.leftMargin, 10 * mm, w - doc.rightMargin, 10 * mm)
    canvas.setFont("Helvetica", 7.5); canvas.setFillColor(colors.HexColor("#5c5650"))
    tw = canvas.stringWidth(SITE, "Helvetica", 7.5)
    canvas.drawString((w - tw) / 2.0, 5.6 * mm, SITE)
    canvas.linkURL(URL, ((w - tw) / 2.0, 4.6 * mm, (w + tw) / 2.0, 8.6 * mm), relative=0)
    canvas.drawRightString(w - doc.rightMargin, 5.6 * mm, "Page %d" % canvas.getPageNumber())
    canvas.restoreState()
