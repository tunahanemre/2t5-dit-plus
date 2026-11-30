"""The ONE 2T5 document look for every DIT+ generated report (wave 2). HTML: the shared kit page (tokens.css + doc.css, Dark/Light/Blue/System
toggle, starts Dark, logo, footer "© 2T5 Film — Berlin · Istanbul"). PDF: always the cream paper look (reportlab). Square corners everywhere.

The kit files live in dit/docassets/ (copied from the shared 2T5 UI kit: tokens.css, doc.css, tools/doc-skeleton.src.html and the two logo PNGs).
DIT+ never reads the kit folder at run time, so the copies ship with the app; `UI_KIT_DIR=<kit folder> python3 tools/check_docassets.py` compares them with the kit.
Only the LOOK lives here: no report data is touched. Data files (ALE, CSV, MHL, JSON) never come through this module.
"""
from __future__ import annotations
import base64, functools, html, os, re, time

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docassets")
DEFAULT_THEME = "dark"                                   # his 2026-11-19 rule: on-screen documents start dark until the viewer picks

# Paper palette: the [data-theme="light"] values of tokens.css. PDFs use these only (no Blue PDF).
CREAM, SURFACE, RAISED = "#F5F1EC", "#FFFFFF", "#ECE8E1"
INK, MUTED = "#0A0908", "#4A443E"
RED, RED_TEXT = "#B85450", "#9E443F"
GRID = "#D5D0C9"                                          # rgba(10,9,8,.20) flattened over the cream
WARN, OK = "#8A5A00", "#1C5F3A"
FOOT2 = "© 2T5 Film — Berlin · Istanbul"

# What the report pages need on top of doc.css. Every color is a kit token; no radius; no one-sided stripes.
EXTRA_CSS = """
:root{--t5d-measure:1320px}                              /* report tables are wide (15 columns on a card report): a wider page than the 880px prose measure */
.t5d main img{border-radius:0}
.t5d main table.t5d-table{font-size:13px;overflow-wrap:normal}                   /* the kit table (page() adds the class, thead and data-l); words never break inside a cell */
.t5d main table.t5d-table th{white-space:nowrap}
.t5d main table.t5d-table td{overflow-wrap:normal}
.t5d main td.ic{width:96px;padding:2px}.t5d main td.ic img,.t5d main td.ic svg{width:96px;display:block}
.t5d main dl{display:grid;grid-template-columns:minmax(140px,28%) 1fr;background:var(--color-background-surface);border:1px solid var(--color-border-strong);margin:0 0 16px;font-size:13px}
.t5d main dt,.t5d main dd{margin:0;padding:7px 10px;border-bottom:1px solid var(--color-border)}.t5d main dt{color:var(--color-text-secondary);font-weight:600}
.t5d main dd{overflow-wrap:anywhere}
.t5d main h2{font:600 11px/1.4 var(--t5d-font);letter-spacing:.18em;text-transform:uppercase;color:var(--color-text-secondary);margin:32px 0 8px}
.t5d main h3{margin:0 0 6px;font-size:15px}
.t5d main .flag{border:1px solid var(--color-warning);background:var(--color-background-surface);color:var(--color-warning);font-weight:600;padding:10px 14px;margin:8px 0;max-width:none}
.t5d main img.t{width:96px;display:block}
.t5d main .mono{font-family:var(--t5d-mono);font-size:11px}
.t5d main .note,.t5d main .none,.t5d main .src,.t5d main small{color:var(--color-text-secondary)}
.t5d main .foot{color:var(--color-text-secondary);font-size:12px;margin-top:30px;max-width:none}
.t5d main .hd{display:flex;gap:16px;align-items:center;border:1px solid var(--color-border-strong);background:var(--color-background-surface);padding:12px 16px;margin:0 0 16px}
.t5d main .hd .logo{height:42px;width:auto;background:#fff;padding:2px}.t5d main .hd .brand{font-weight:700;letter-spacing:.04em;color:var(--color-text-accent)}.t5d main .hd .prod{font-size:18px;font-weight:700}
.t5d main .hd .sub{color:var(--color-text-secondary)}
.t5d main .tg{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:14px}
.t5d main .tc{margin:0;border:1px solid var(--color-border-strong);background:var(--color-background-surface);padding:8px;break-inside:avoid}
.t5d main .fr{display:flex;gap:4px}.t5d main .fr span{flex:1;min-width:0}.t5d main .fr img{width:100%;display:block}.t5d main .fr small{display:block;font-size:10.5px}
.t5d main figcaption{font-size:12px;margin-top:6px}.t5d main .ok{color:var(--color-text-success)}.t5d main .bad{color:var(--color-text-error);font-weight:700}
.t5d main .cb{break-inside:avoid;margin:12px 0}
.t5d main ul.tree{list-style:none;padding-left:14px;font-size:12.5px;max-width:none}.t5d main ul.tree ul{list-style:none;padding-left:16px;border-left:1px solid var(--color-border-strong)}
.t5d main .src{font-size:11px;overflow-wrap:anywhere}
.t5d main dl.card{grid-template-columns:42% 1fr;font-size:11.5px;margin:6px 0 0}.t5d main dl.card dt,.t5d main dl.card dd{padding:2px 6px}
.t5d main .gal{display:flex;flex-wrap:wrap;gap:10px}.t5d main .gt{margin:0;width:200px;break-inside:avoid}.t5d main .gt img,.t5d main .gt svg{width:100%;display:block}.t5d main .gt figcaption{font-size:11px;text-align:center;overflow-wrap:anywhere}
.t5d main .barc{width:34%}.t5d main .bar{display:inline-block;width:70%;height:9px;background:var(--color-track);vertical-align:middle}.t5d main .bar i{display:block;height:100%;background:var(--color-accent)}.t5d main .barc small{margin-left:6px}
.t5d main .bf{margin:24px 0 0;text-align:center;font:600 11.5px/1.6 var(--t5d-font);letter-spacing:.05em;color:var(--color-text-secondary)}.t5d main .bf a{color:inherit;text-decoration:none}
@media print{.t5d main .tg{grid-template-columns:repeat(2,1fr)}.t5d main .hd .logo{background:none}}
"""


def _read(name, mode="r"):
    with open(os.path.join(ASSETS, name), mode, **({} if "b" in mode else {"encoding": "utf-8"})) as f:
        return f.read()


@functools.lru_cache(maxsize=4)
def _template(extra=None):
    """The kit skeleton with CSS, Montserrat and the logo built in, exactly as the kit's tools/build_doc_inline.py does it; every other {{X}} is filled per document.
    `extra` = the page's own CSS after the kit (None: EXTRA_CSS, the generic report body rules)."""
    css = _read("tokens.css") + "\n" + _read("doc.css")
    for name in ("montserrat-latin", "montserrat-latin-ext"):       # the two relative woff2 urls of doc.css become base64: works offline, from file://
        b = base64.b64encode(_read("fonts/%s.woff2" % name, "rb")).decode("ascii")
        css = css.replace('url("doc-assets/fonts/%s.woff2")' % name, 'url("data:font/woff2;base64,%s")' % b)
    css += '\n:root { --t5d-logo-url: url("data:image/png;base64,%s"); }' % base64.b64encode(_read("2t5-logo-mask.png", "rb")).decode("ascii")
    css += "\n" + (EXTRA_CSS if extra is None else extra)
    return _read("doc-skeleton.src.html").replace("{{INLINE_CSS}}", css.strip())


_TABLE = re.compile(r"<table([^>]*)><tr>(<th.*?)</tr>(.*?)</table>", re.S)


def _kit_tables(body):
    """Give every report table the kit shape: class t5d-table, the header row in <thead>, the rest in <tbody>. The kit script then adds the table roles and a
    data-l label to every cell, and a phone stacks the rows. Cells, text and numbers are not touched."""
    def one(m):
        cls = m.group(1).strip()
        cls = ("t5d-table " + re.sub(r"^class=['\"]?([^'\" >]*)['\"]?$", r"\1", cls)).strip() if cls.startswith("class=") else "t5d-table"
        return "<table class='%s'><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (cls, m.group(2), m.group(3))
    return _TABLE.sub(one, body)


def latin(text, bold=False):
    """True when every character is in Montserrat's embedded-for-PDF latin subset (U+0020..U+00FF): the fixed chrome may use it, a name with a Turkish or other letter stays Helvetica."""
    return all(0x20 <= ord(c) <= 0xFF for c in str(text))


def safe_href(h):
    """A link target a report may carry: this server's own path ('/...' but not '//host'), an in-page anchor ('#...') or an http(s) address. Anything else (javascript:, data:, file: ...) -> '' (no link)."""
    s = str(h or "").strip()
    if not s or any(ord(c) < 32 for c in s) or "\\" in s:          # a browser reads "/\evil.com" as "//evil.com"
        return ""
    if (s.startswith("/") and not s.startswith("//")) or s.startswith("#") or s.lower().startswith(("http://", "https://")):
        return s
    return ""


def page(title, body, eyebrow="2T5 DIT+", lede="", doc_id="", date=None, head_title=None, extra_css=None, kit_tables=True, script=""):
    """A complete self-contained HTML page (bytes). `body` is trusted HTML the caller already escaped; every other argument is escaped here.
    extra_css: the page's own CSS after the kit (default: the generic report body rules); kit_tables: give every <table> the kit shape;
    script: ONE extra inline script (its text), placed after the kit's own scripts (the server allows inline scripts by hash)."""
    head, tail = _template(extra_css).split("{{BODY}}")
    e = html.escape
    vals = {"LANG": "en", "DEFAULT_THEME": DEFAULT_THEME, "TITLE": e(title), "EYEBROW": e(eyebrow), "LEDE": e(lede), "DOC_ID": e(doc_id),
            "DATE": e(date if date is not None else time.strftime("%Y-%m-%d %H:%M")),
            "T_THEME": "Theme", "T_DARK": "Dark", "T_LIGHT": "Light", "T_BLUE": "Blue", "T_SYSTEM": "System"}
    def fill(t):
        for k, v in vals.items():
            t = t.replace("{{%s}}" % k, v)
        return t
    head, tail = fill(head), fill(tail)
    if head_title:                                       # the browser tab says more than the big heading
        head = head.replace("<title>%s</title>" % e(title), "<title>%s</title>" % e(head_title), 1)
    if script:
        tail = tail.replace("</body>", "<script>%s</script>\n</body>" % script, 1)
    return (head + (_kit_tables(body) if kit_tables else body) + tail).encode()


# ---------- PDF: always paper ---------------------------------------------------------------------------------------------------------------
@functools.lru_cache(maxsize=1)
def _fonts():
    """Montserrat Regular / Bold TTFs (static instances of the kit's latin subset, OFL) for the fixed PDF chrome: logo line, section labels, footer.
    Report DATA (names, paths, cells) stays Helvetica: the subset has no Turkish or other latin-extended letters, and a name must never turn into a box."""
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        pdfmetrics.registerFont(TTFont("Montserrat", os.path.join(ASSETS, "fonts", "Montserrat-Regular.ttf")))
        pdfmetrics.registerFont(TTFont("Montserrat-Bold", os.path.join(ASSETS, "fonts", "Montserrat-Bold.ttf")))
        return ("Montserrat", "Montserrat-Bold")
    except Exception:                                    # a missing font must never fail a report
        return ("Helvetica", "Helvetica-Bold")


def pdf_font(bold=False):
    return _fonts()[1 if bold else 0]


def pdf_table_style():
    from reportlab.lib import colors
    from reportlab.platypus import TableStyle
    return TableStyle([("GRID", (0, 0), (-1, -1), .4, colors.HexColor(GRID)), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(RAISED)), ("VALIGN", (0, 0), (-1, -1), "TOP")])


def pdf_styles(st):
    """Retint the sample stylesheet to the paper look (ink text, red section labels, left-aligned title). Square by nature: a PDF table has no radius."""
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    st["BodyText"].textColor = colors.HexColor(INK)
    st["Title"].alignment = 0; st["Title"].textColor = colors.HexColor(INK); st["Title"].fontSize = 19; st["Title"].leading = 22
    h2 = ParagraphStyle("h2", parent=st["Heading4"], fontName=pdf_font(True), textColor=colors.HexColor(RED_TEXT), spaceBefore=10, fontSize=9, charSpace=1.2)
    return h2


def pdf_background(canvas, doc):
    """Cream paper under every page (called first from brand.pdf_footer)."""
    from reportlab.lib import colors
    canvas.saveState()
    canvas.setFillColor(colors.HexColor(CREAM)); canvas.rect(0, 0, doc.pagesize[0], doc.pagesize[1], stroke=0, fill=1)
    canvas.restoreState()


def pdf_logo(height_mm=11):
    """The official 2T5 logo in ink, linked to 2t5.co (a reportlab Image, or None when the file is missing: a report never fails for a logo)."""
    from reportlab.lib.units import mm
    from reportlab.platypus import Image
    try:
        from reportlab.lib.utils import ImageReader
        w, h = ImageReader(os.path.join(ASSETS, "2t5-logo-ink.png")).getSize()
        return Image(os.path.join(ASSETS, "2t5-logo-ink.png"), width=height_mm * mm * w / float(h), height=height_mm * mm)
    except Exception:
        return None
