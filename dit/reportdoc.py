"""THE report generator: every report (card, clips, thumbnails, volume, day, project, clip, contact print, shooting day) is a document model (dict of sections) and is
drawn here, as ONE self-contained HTML file and as a PDF, in the 2T5 house document style (agent-hub/reference/visual-style.md: Montserrat + JetBrains Mono, the warm
cream page and white card surfaces, wide-tracked uppercase labels, the red kept for warnings, base64 images, print rules). Our own CSS and flowables; nothing copied.

House rules enforced here (the maintainer, 2026-11-11, after his first real offload):
  * ONE grid: every block (flags, key/value lists, tables, galleries) spans the same left and right edge.
  * A value is never broken inside a word: table cells do not wrap (white-space:nowrap, hyphens:none) and every column is at least as wide as its content; a table that
    cannot fit scrolls sideways (HTML) or drops its least important columns to a second line (clips). Long paths and file names are shown short on one line with a Copy
    button (the full text is the tooltip, what a copy gives you, and the appendix "Full paths and names").
  * Empty rows are not printed; a fact is shown once; times are local, one format, the zone said once in the title block.
  * A heading stays with the content that follows; a table row never splits across pages.
Section kinds drawn: paras, links, kv, table (+fmt/hide), clips (groups), thumbs, tree, gallery, stats, clipblocks.  doc["appendix"] = more sections after a divider."""
from __future__ import annotations
import base64, calendar, hashlib, html, io, os, re, time
from . import brand, VERSION

MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
THUMB_CAP_HTML = 150
THUMB_CAP_PDF = 80
OFFLINE_SVG = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 160 90' role='img' aria-label='media offline'><rect width='160' height='90' fill='#d9d7d2'/>"
               "<text x='80' y='50' font-size='11' text-anchor='middle' fill='#5c5650' font-family='sans-serif'>media offline</text></svg>")


# ---------------------------------------------------------------- text helpers (shared by HTML, PDF and the tests)
_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(Z)?(?![\d:])")


def _ts(m):
    y, mo, d, h, mi, s, z = m.groups()
    y, mo, d, h, mi = int(y), int(mo), int(d), int(h), int(mi)
    sec = int(s) if s else 0
    if z:                                                         # a UTC stamp is shown as local time
        t = time.localtime(calendar.timegm((y, mo, d, h, mi, sec)))
        y, mo, d, h, mi, sec = t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec
    return "%d %s %d, %02d:%02d%s" % (d, MON[mo - 1], y, h, mi, (":%02d" % sec) if s else "")


def local_text(text):
    """Every ISO date-time in a text becomes '11 Nov 2026, 12:26:23' (UTC 'Z' stamps converted to local time)."""
    return _ISO.sub(_ts, str(text if text is not None else ""))


def tz_note():
    z = time.strftime("%z") or "+0000"
    return "Times are local to the Mac that made this report (UTC%s:%s)." % (z[:3], z[3:])


def mid(s, n):
    """Cut the MIDDLE of a long text to n characters with an ellipsis."""
    s = str(s)
    if len(s) <= n:
        return s
    k = max(4, (n - 1) // 2)
    return s[:n - 1 - k] + "…" + s[-k:]


def short_path(p, n=52):
    """'/Volumes/STUDIO-ARCHIVE-A/_DIT-OFFLOADS/P/_UNRESOLVED/2026-CARD/A' -> 'STUDIO-ARCHIVE-A › …/_UNRESOLVED/2026-CARD'-style: the drive and the last two folders, the middle an ellipsis."""
    p = str(p or "").rstrip("/")
    m = re.match(r"^/Volumes/([^/]+)(?:/(.*))?$", p)
    drive, rest = (m.group(1), [x for x in (m.group(2) or "").split("/") if x]) if m else (None, [x for x in p.split("/") if x])
    s = (drive + " › " if drive else "") + ("…/" if len(rest) > 2 else "") + "/".join(rest[-2:])
    return mid(s, n)


_MHL_T = re.compile(r"^(\d{4})_(.*?)_(\d{4})-(\d{2})-(\d{2})_(\d{2})(\d{2})(\d{2})Z\.mhl$", re.I)


def short_mhl(name):
    """'0001_CARD_2026-11-11_093554Z.mhl' (UTC in the NAME) -> '0001 · 11 Nov 2026, 12:35' (local)."""
    m = _MHL_T.match(os.path.basename(str(name or "")))
    if not m:
        return mid(name, 30)
    t = time.localtime(calendar.timegm((int(m.group(3)), int(m.group(4)), int(m.group(5)), int(m.group(6)), int(m.group(7)), int(m.group(8)))))
    return "%s · %d %s %d, %02d:%02d" % (m.group(1), t.tm_mday, MON[t.tm_mon - 1], t.tm_year, t.tm_hour, t.tm_min)


def short_hash(h, n=8):
    h = str(h or "")
    return h if len(h) <= n else h[:n] + "…"


def fmt_b(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or u == "TB":
            return ("%.0f %s" % (n, u)) if u == "B" else ("%.2f %s" % (n, u))
        n /= 1000


_NUM = re.compile(r"^[\d.,:]+( ?(B|KB|MB|GB|TB|%|s|min))?$|^\d+/\d+$")


def _is_num(v):
    return bool(_NUM.match(str(v).strip())) if str(v).strip() else None


# ---------------------------------------------------------------- the house stylesheet
CSS = """
:root{color-scheme:light dark;--bg:#f5f1ec;--card:#fff;--alt:#eae5dd;--ink:#1a1815;--dim:#5c5650;--mut:#6b665f;--line:rgba(10,9,8,.12);--line2:rgba(10,9,8,.22);
--red:#b85450;--bad:#a8433e;--bad-bg:rgba(184,84,80,.10);--amber:#8a5200;--amber-bg:rgba(183,121,31,.14);--ok:#256b45;--ok-bg:rgba(44,122,79,.10);
--sans:Montserrat,system-ui,-apple-system,"Segoe UI",sans-serif;--mono:"JetBrains Mono",ui-monospace,Menlo,monospace;--ease:cubic-bezier(.23,1,.32,1)}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#141311;--card:#1d1b19;--alt:#262320;--ink:#ece8e1;--dim:#bdb7ae;--mut:#a29c93;--line:rgba(255,255,255,.12);--line2:rgba(255,255,255,.24);
--red:#d9807c;--bad:#e8918d;--bad-bg:rgba(217,128,124,.14);--amber:#e3b25a;--amber-bg:rgba(227,178,90,.14);--ok:#6fcf9b;--ok-bg:rgba(111,207,155,.12)}}
:root[data-theme=dark]{--bg:#141311;--card:#1d1b19;--alt:#262320;--ink:#ece8e1;--dim:#bdb7ae;--mut:#a29c93;--line:rgba(255,255,255,.12);--line2:rgba(255,255,255,.24);
--red:#d9807c;--bad:#e8918d;--bad-bg:rgba(217,128,124,.14);--amber:#e3b25a;--amber-bg:rgba(227,178,90,.14);--ok:#6fcf9b;--ok-bg:rgba(111,207,155,.12)}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:400 13px/1.55 var(--sans);hyphens:none;-webkit-hyphens:none;font-variant-numeric:tabular-nums;overflow-wrap:normal;word-break:normal}
main{max-width:1180px;margin:0 auto;padding:28px 24px 36px}
a{color:inherit}
.rh{display:flex;align-items:center;margin:0 0 26px;padding:0 0 12px;border-bottom:1px solid var(--ink)}
.rb{display:inline-flex;align-items:center;gap:14px;text-decoration:none}
.lg{height:34px;width:auto;display:block}.lg-white{display:none}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]) .lg-ink{display:none}:root:not([data-theme=light]) .lg-white{display:block}}
:root[data-theme=dark] .lg-ink{display:none}:root[data-theme=dark] .lg-white{display:block}
.rk{font:600 11px/1 var(--sans);letter-spacing:.18em;text-transform:uppercase;color:var(--dim);white-space:nowrap}
.tb{margin:0 0 22px}
.eyebrow{margin:0 0 6px;font:600 11px/1.2 var(--sans);letter-spacing:.16em;text-transform:uppercase;color:var(--red);white-space:nowrap}
h1{margin:0 0 14px;font:700 30px/1.1 var(--sans);letter-spacing:-.02em}
.meta{display:flex;flex-wrap:wrap;gap:6px 30px;margin:0;padding:12px 0 0;border-top:1px solid var(--line)}
.meta div{display:flex;flex-direction:column;gap:2px}
.meta dt{font:600 10px/1.2 var(--sans);letter-spacing:.14em;text-transform:uppercase;color:var(--mut);white-space:nowrap}
.meta dd{margin:0;font-weight:500;white-space:nowrap}
.tzn{margin:10px 0 0;color:var(--mut);font-size:11.5px}
.flags{display:grid;gap:8px;margin:0 0 6px}
.flag{border:1px solid var(--amber);background:var(--amber-bg);color:var(--ink);padding:9px 14px;border-radius:3px}
.flag.bad{border-color:var(--bad);background:var(--bad-bg)}
.sec{margin:28px 0 0}
.sec>h2,.apx>h2{margin:0 0 10px;font:600 11px/1.3 var(--sans);letter-spacing:.16em;text-transform:uppercase;color:var(--mut);break-after:avoid;page-break-after:avoid}
.apx-t{margin:44px 0 0;padding:12px 0 0;border-top:1px solid var(--ink);font:600 11px/1 var(--sans);letter-spacing:.18em;text-transform:uppercase;color:var(--dim);break-after:avoid}
.sec p{margin:0 0 8px;color:var(--dim);max-width:92ch}
.note{color:var(--mut);font-size:12px;margin:8px 0 0}
dl.kv{display:grid;grid-template-columns:minmax(200px,24%) 1fr;margin:0;background:var(--card);border:1px solid var(--line);border-radius:3px}
dl.kv dt,dl.kv dd{margin:0;padding:7px 14px;border-top:1px solid var(--line)}
dl.kv dt:first-of-type,dl.kv dt:first-of-type+dd{border-top:0}
dl.kv dt{color:var(--mut);white-space:nowrap}
dl.kv dd{min-width:0;overflow-wrap:break-word}
.tw{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:3px;container-type:inline-size}
table.t{width:100%;border-collapse:collapse;font-size:12.5px}
table.t th{padding:8px 11px;text-align:left;font:600 10px/1.3 var(--sans);letter-spacing:.12em;text-transform:uppercase;color:var(--mut);background:var(--alt);white-space:nowrap;border-bottom:1px solid var(--line2)}
table.t td{padding:8px 11px;border-top:1px solid var(--line);vertical-align:middle;white-space:nowrap;hyphens:none}
table.t tr:first-child td{border-top:0}
table.t tr{break-inside:avoid;page-break-inside:avoid}
table.t thead{display:table-header-group}
table.t .n{text-align:right}
table.t td.w{white-space:normal;min-width:18em}
.mono{font-family:var(--mono);font-size:11.5px}
.mut{color:var(--mut)}
.nb{white-space:nowrap}
.ok{color:var(--ok)}.badt{color:var(--bad);font-weight:600}.warn{color:var(--amber)}
.chip{display:inline-block;margin-left:6px;padding:1px 7px;border:1px solid var(--amber);background:var(--amber-bg);color:var(--amber);border-radius:99px;font:600 10px/1.5 var(--sans);letter-spacing:.06em;text-transform:uppercase;white-space:nowrap}
.pth{display:inline-flex;align-items:center;gap:8px;white-space:nowrap}
.cp{display:none;min-width:58px;padding:1px 8px;border:1px solid var(--line2);background:transparent;color:var(--dim);border-radius:3px;font:500 10.5px/1.6 var(--sans);cursor:pointer;white-space:nowrap}
html.js .cp{display:inline-block}.cp:hover{color:var(--ink);border-color:var(--ink)}.cp.done{color:var(--ok);border-color:var(--ok)}
.cl{white-space:normal!important}.cl .nm{font-weight:700;white-space:nowrap}.cl .sb{display:block;max-width:46ch;margin-top:2px;color:var(--mut);font-size:11.5px;font-weight:400}
.cl .sb .nb+.nb:before{content:"\\00b7\\00a0";color:var(--mut)}
.cl .sb .nb:before{white-space:pre}
.lo-s,.lo2-s{display:none}
@container (max-width:1000px){.lo{display:none}.lo-s{display:inline}}
@container (max-width:760px){.lo2{display:none}.lo2-s{display:inline}}
td.ic,th.ic{width:1%;padding:6px 0 6px 14px}td.ic img,td.ic svg{width:88px;display:block;border-radius:2px}
.same{margin:8px 0 0;color:var(--mut);font-size:12px}
.hd2{display:flex;gap:14px;align-items:center}.logo{height:40px}
.tg{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:14px}
.tc{margin:0;border:1px solid var(--line);background:var(--card);padding:10px;break-inside:avoid;border-radius:3px}
.fr{display:flex;gap:4px}.fr span{flex:1;min-width:0}.fr img{width:100%;display:block;border-radius:2px}.fr small{display:block;color:var(--mut);font-size:10.5px;white-space:nowrap}
figcaption{font-size:12px;margin-top:6px}figcaption b{white-space:nowrap}
.cb{break-inside:avoid;margin:12px 0}.cb h3{margin:0 0 6px;font-size:14px}.none{color:var(--mut)}
dl.card{grid-template-columns:42% 1fr;font-size:11.5px;margin-top:6px}dl.card dt,dl.card dd{padding:3px 8px}
ul.tree{list-style:none;padding-left:14px;font-size:12.5px}ul.tree ul{list-style:none;padding-left:16px;border-left:1px solid var(--line)}.src{color:var(--mut);font-size:11px}
.gal{display:flex;flex-wrap:wrap;gap:10px}.gt{margin:0;width:200px;break-inside:avoid}.gt img,.gt svg{width:100%;display:block;border-radius:2px}.gt figcaption{font-size:11px;text-align:center}
.bar{display:inline-block;width:70%;height:9px;background:var(--line);border-radius:2px;vertical-align:middle}.bar i{display:block;height:100%;background:var(--ink);border-radius:2px}
.foot{display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap;margin:40px 0 0;padding:12px 0 0;border-top:1px solid var(--line);color:var(--mut);font-size:11.5px}
.bs a{text-decoration:none;font-weight:600;letter-spacing:.06em;color:var(--dim)}
@media (max-width:768px){main{padding:18px 14px 28px}h1{font-size:24px}dl.kv{grid-template-columns:1fr}dl.kv dd{border-top:0;padding-top:0}.tg{grid-template-columns:1fr}}
@media print{body{background:#fff;color:#111;font-size:10.5px}main{max-width:none;padding:0}.cp{display:none!important}.lg-ink{display:block!important}.lg-white{display:none!important}
.tw{overflow:visible;border-color:#ddd}dl.kv,.tc{box-shadow:none}.sec>h2,.apx>h2{break-after:avoid}.sec{break-inside:auto}table.t tr,.flag,dl.kv dt,dl.kv dd{break-inside:avoid}}
"""

SCRIPT = ("(function(){document.documentElement.classList.add('js');"
          "function put(t){if(navigator.clipboard&&navigator.clipboard.writeText){return navigator.clipboard.writeText(t)}"
          "return new Promise(function(ok,no){var a=document.createElement('textarea');a.value=t;a.style.cssText='position:fixed;opacity:0';document.body.appendChild(a);a.select();"
          "try{document.execCommand('copy')?ok():no()}catch(e){no()}document.body.removeChild(a)})}"
          "document.addEventListener('click',function(e){var b=e.target.closest&&e.target.closest('.cp');if(!b)return;var t=b.getAttribute('data-copy')||'';"
          "put(t).then(function(){var o=b.getAttribute('data-l')||b.textContent;b.setAttribute('data-l',o);b.textContent='Copied';b.classList.add('done');"
          "setTimeout(function(){b.textContent=o;b.classList.remove('done')},1400)})});"
          "document.addEventListener('copy',function(e){var s=window.getSelection();if(!s||s.isCollapsed||!s.anchorNode)return;var n=s.anchorNode.parentElement,p=n&&n.closest('.pth');"
          "if(p&&p.contains(s.focusNode)&&e.clipboardData){e.clipboardData.setData('text/plain',p.getAttribute('data-full')||'');e.preventDefault()}})})();")
SCRIPT_HASH = "sha256-" + base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()
FONT_LINK = "https://fonts.googleapis.com/css2?family=Montserrat:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap"


def _esc(x):
    return html.escape(str(x if x is not None else ""))


def _lt(x):
    return _esc(local_text(x))


# ---------------------------------------------------------------- HTML pieces
def copy_btn(full, label="Copy"):
    return "<button type=button class=cp data-copy=\"%s\" aria-label=\"Copy %s\">%s</button>" % (html.escape(str(full), quote=True), html.escape(str(full), quote=True)[:80], label)


def path_cell(full):
    s = str(full or "")
    if not s:
        return ""
    return "<span class=pth data-full=\"%s\" title=\"%s\"><span class=ps>%s</span>%s</span>" % (html.escape(s, quote=True), html.escape(s, quote=True), _esc(short_path(s)), copy_btn(s))


def mhl_cell(name):
    s = str(name or "")
    if not s or s == "-":
        return "-"
    return "<span class=pth data-full=\"%s\" title=\"%s\"><span class=ps>%s</span>%s</span>" % (html.escape(s, quote=True), html.escape(s, quote=True), _esc(short_mhl(s)), copy_btn(s))


def hash_cell(h, n=8):
    s = str(h or "")
    if not s:
        return ""
    return "<span class=pth data-full=\"%s\" title=\"%s\"><span class='ps mono'>%s</span>%s</span>" % (html.escape(s, quote=True), html.escape(s, quote=True), _esc(short_hash(s, n)), copy_btn(s))


def ver_html(states):
    """states: [(role, state)] -> 'A ✓ B ✓' (green) or 'B ✗ failed' (red)."""
    out = []
    for r, st in states:
        if st == "verified":
            out.append("<span class='nb ok'>%s ✓</span>" % _esc(r))
        else:
            out.append("<span class='nb badt'>%s ✗ %s</span>" % (_esc(r), _esc(st or "not verified")))
    return " ".join(out)


def _tone(v):
    t = str(v).strip().lower()
    if t.startswith(("passed", "complete", "verified", "yes")):
        return "ok"
    if t.startswith(("failed", "error", "differs", "lost")):
        return "badt"
    if t.startswith(("not run", "not yet", "waiting")):
        return "warn"
    return ""


def table_html(t):
    cols, hide, fmt = t["cols"], set(t.get("hide") or []), t.get("fmt") or {}
    imgc = t.get("imgcols") or 0
    rows = t["rows"]
    num = {}
    for i in range(len(cols)):
        vals = [r[i] for r in rows if i < len(r) and not isinstance(r[i], dict) and str(r[i]).strip()]
        num[i] = bool(vals) and all(_is_num(v) for v in vals) and i >= imgc
    head = "".join("<th%s>%s</th>" % (" class=n" if num[i] else (" class=ic" if i < imgc else ""), _esc(c)) for i, c in enumerate(cols) if i not in hide)
    body = []
    for r in rows:
        tds = []
        for i, x in enumerate(r):
            if i in hide:
                continue
            if isinstance(x, dict):                              # an image cell: the frame, or the placeholder when the file is gone
                p = x.get("img")
                tds.append("<td class=ic>%s</td>" % (("<img alt='' src='%s'>" % _img(p)) if p and os.path.isfile(p) else OFFLINE_SVG))
                continue
            f = fmt.get(i) or fmt.get(str(i))
            if f == "path":
                c = path_cell(x)
            elif f == "mhl":
                c = mhl_cell(x)
            elif f == "hash":
                c = hash_cell(x, 8)
            elif f in ("hashfull", "mono"):
                c = "<span class=mono>%s</span>" % _esc(x)
            elif f == "state":
                c = "<span class='%s'>%s</span>" % (_tone(x), _lt(x))
            elif f == "wrap":
                tds.append("<td class=w>%s</td>" % _lt(x)); continue
            else:
                c = _lt(x)
            tds.append("<td%s>%s</td>" % (" class=n" if num.get(i) else "", c))
        body.append("<tr>%s</tr>" % "".join(tds))
    return "<div class=tw><table class=t><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>" % (head, "".join(body))


def _img(path):
    try:
        return "data:image/jpeg;base64,%s" % base64.b64encode(open(path, "rb").read()).decode()
    except OSError:
        return "data:image/svg+xml;base64,%s" % base64.b64encode(OFFLINE_SVG.encode()).decode()


# ---- the clips tables (video, sound, stills)
def uniform_cols(rows, keys):
    """The columns whose value is the same on every row of a group of 2 or more: shown ONCE under the table, not in every row."""
    out = {}
    if len(rows) < 2:
        return out
    for k in keys:
        vals = {str(r.get(k) or "") for r in rows}
        if len(vals) == 1 and next(iter(vals)):
            out[k] = next(iter(vals))
    return out


GROUPS = {"video": {"cols": ["size", "duration", "tc", "fps", "codec", "res", "camera", "lens"], "uni": ["codec", "res", "camera", "lens"], "name": "Clip"},
          "sound": {"cols": ["size", "duration", "tc", "codec"], "uni": ["codec"], "name": "File"},
          "still": {"cols": ["size", "res", "codec"], "uni": ["codec"], "name": "Still"}}
LABEL = {"size": "Size", "duration": "Duration", "tc": "Timecode", "fps": "fps", "codec": "Codec", "res": "Resolution", "camera": "Camera", "lens": "Lens"}


def _kv_clean(kv, keep_empty=False):
    """Key/value rows for printing: an empty value is not printed; a value that repeats its own row name loses the repeat ('Decode check' / 'Decode check: 6 of 6 ...')."""
    out = []
    for k, v in kv:
        if v in (None, "") and not keep_empty:
            continue
        s = str(v if v is not None else "")
        if s.lower().startswith(str(k).lower() + ": "):
            s = s[len(str(k)) + 2:]
        s = re.sub(r"([^.\s]) (Sound files:)", r"\1. \2", s)
        out.append((k, s))
    return out


def _v(c, k):
    v = str(c.get(k) or "")
    return re.sub(r"(\d)x(\d)", "\\1\u00d7\\2", v) if k == "res" else v


def _fps_html(c):
    v = c.get("fps_val") if c.get("fps_val") is not None else c.get("fps")
    if v in (None, ""):
        return ""
    s = ("%g" % float(v)) if str(v).replace(".", "", 1).isdigit() else str(v)
    return "<span class=nb>%s</span>%s" % (_esc(s), ("<span class=chip>%s</span>" % _esc(c["fps_note"])) if c.get("fps_note") else "")


def clips_html(sec):
    g = GROUPS.get(sec.get("group") or "video", GROUPS["video"])
    rows, roles = sec["clips"], sec["roles"]
    uni = uniform_cols(rows, g["uni"])
    cols = [k for k in g["cols"] if k not in uni and (k not in ("lens", "camera", "codec", "res") or any(r.get(k) for r in rows))]
    has_img = any(r.get("thumb") for r in rows)
    lo = {"codec", "res", "camera", "lens"}; lo2 = {"tc", "fps"}
    th = ["<th class=ic></th>" if has_img else "", "<th>%s</th>" % g["name"]]
    for k in cols:
        th.append("<th class='%s%s'>%s</th>" % ("n " if k in ("size", "duration") else "", "lo" if k in lo else ("lo2" if k in lo2 else ""), LABEL[k]))
    th.append("<th>Verified</th>")
    out = []
    for i, c in enumerate(rows):
        img = ""
        if has_img:
            if c.get("thumb") and i < THUMB_CAP_HTML and os.path.isfile(c["thumb"]):
                img = "<img class=th alt='' src='%s'>" % _img(c["thumb"])
            td_img = "<td class=ic>%s</td>" % img
        else:
            td_img = ""
        sub = ["<span class=nb>%s</span>" % _esc(x) for x in c.get("sub") or []]
        hs = c.get("checksum")
        if hs:
            sub.append("<span class=nb>%s <span class='pth mono' data-full=\"%s\" title=\"%s\"><span class=ps>%s</span>%s</span></span>" % (_esc(sec.get("algo") or "checksum"), html.escape(hs, quote=True), html.escape(hs, quote=True), _esc(short_hash(hs)), copy_btn(hs)))
        spill = []
        for k in cols:
            if k in lo and c.get(k):
                spill.append("<span class='nb lo-s'>%s</span>" % _esc(_v(c, k)))
        if "tc" in cols and (c.get("tc_in") or c.get("tc_out")):
            spill.append("<span class='nb lo2-s'>TC %s → %s</span>" % (_esc(c.get("tc_in")), _esc(c.get("tc_out"))))
        if "fps" in cols and (c.get("fps_val") or c.get("fps")):
            spill.append("<span class='nb lo2-s'>%s fps</span>" % _esc(c.get("fps_val") or c.get("fps")))
        name = "<span class=nm title=\"%s\">%s</span>" % (html.escape(str(c.get("name") or ""), quote=True), _esc(c.get("name_disp") or c.get("name")))
        tds = [td_img, "<td class=cl>%s<span class=sb>%s</span></td>" % (name, " ".join(sub + spill))]
        for k in cols:
            if k == "size":
                v = "<td class=n>%s</td>" % _esc(fmt_b(c.get("size")))
            elif k == "duration":
                v = "<td class=n>%s</td>" % _esc(c.get("duration") or "")
            elif k == "tc":
                v = "<td class=lo2>%s</td>" % (("<span class=nb>%s → %s</span>" % (_esc(c.get("tc_in")), _esc(c.get("tc_out")))) if (c.get("tc_in") or c.get("tc_out")) else "")
            elif k == "fps":
                v = "<td class=lo2>%s</td>" % _fps_html(c)
            else:
                v = "<td class=%s>%s</td>" % ("lo", _esc(_v(c, k)))
            tds.append(v)
        tds.append("<td>%s</td>" % ver_html([(r, c.get("v_" + r, "")) for r in roles]))
        out.append("<tr>%s</tr>" % "".join(tds))
    same = ""
    if uni:
        same = "<p class=same>Same on every %s: %s.</p>" % ((g["name"].lower()), " · ".join("%s %s" % (LABEL[k].lower(), _esc(_v({k: v}, k))) for k, v in uni.items()))
    return "<div class=tw><table class=t><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>%s" % ("".join(th), "".join(out), same)


# ---- the page
def doc_meta(doc):
    m = doc.get("meta")
    if m:
        return [(k, v) for k, v in m if v not in (None, "")]
    return [("Project", doc.get("project")), ("Subject", doc.get("subtitle"))]


def _title_parts(doc):
    kind = doc.get("kind")
    name = doc.get("name")
    if not kind:
        t = str(doc.get("title") or "")
        kind, _, name2 = t.partition(" - ")
        name = name or name2 or doc.get("subtitle") or ""
    return kind, name


def _section_html(s, out, rev_label=None):
    e = _esc
    out.append("<section class=sec><h2>%s</h2>" % e(s["h"]))
    for p in s.get("paras") or []:
        if p:
            out.append("<p%s>%s</p>" % (" class=warn" if str(p).startswith("Unexplained:") else "", _lt(p)))      # an unexplained camera sequence break is amber
    if s.get("links"):
        lks = [("<a href='%s'>%s %s</a>" % (html.escape(str(lk["href"]), quote=True), e(lk["label"]), e(lk["count"]))) if lk.get("href") else ("%s %s" % (e(lk["label"]), e(lk["count"]))) for lk in s["links"]]
        out.append("<p class=obj-idx><b>Clips with:</b> " + " · ".join(lks) + "</p>")
    kv = _kv_clean(s.get("kv") or [], s.get("keep_empty"))            # an empty row is never printed
    if kv:
        fm = s.get("kvfmt") or {}
        rows = []
        for k, v in kv:
            f = fm.get(k)
            cell = path_cell(v) if f == "path" else (hash_cell(v) if f == "hash" else _lt(v))
            rows.append("<dt>%s</dt><dd>%s</dd>" % (e(k), cell))
        out.append("<dl class=kv>%s</dl>" % "".join(rows))
    if s.get("table"):
        out.append(table_html(s["table"]))
    if s.get("clips") is not None:
        out.append(clips_html(s))
        nth = sum(1 for c in s["clips"] if c.get("thumb"))
        if nth > THUMB_CAP_HTML:
            out.append("<p class=note>Pictures are shown for the first %d of %d clips in this report. The Thumbnails report is not limited this way.</p>" % (THUMB_CAP_HTML, len(s["clips"])))
    if s.get("thumbs") is not None:
        out.append("<div class=tg>" + "".join("<figure class=tc><div class=fr>%s</div><figcaption><b>%s</b><br>%s<br><span class='%s'>%s</span></figcaption>%s</figure>" % (
            "".join("<span><img alt='%s' src='%s'><small>%s</small></span>" % (e(f["kind"]), _img(f["path"]), e(f["kind"])) for f in t["frames"]) or "<span class=none>no frames</span>",
            e(t["name"]), e(t["line"]), "ok" if t["verified"] == "verified" else "badt", e(t["verified"]),
            ("<dl class='kv card'>%s</dl>" % "".join("<dt>%s</dt><dd>%s</dd>" % (e(k), e(v)) for k, v in t["kv"] if v not in (None, ""))) if t.get("kv") else "") for t in s["thumbs"]) + "</div>")
    if s.get("tree") is not None:
        def _t(n):
            f = n["file"]
            if f:
                hs = "".join("<span class=mono> %s %s</span>" % (e(k), e(v or "-")) for k, v in f["hashes"].items())
                return "<li><b>%s</b> <small>%s</small><div class=src>Source: %s%s</div></li>" % (e(n["name"]), e(fmt_b(n["size"])), e(f["source"]), hs)
            return "<li><details open><summary><b>%s</b> <small>%s</small></summary><ul>%s</ul></details></li>" % (e(n["name"]), e(fmt_b(n["size"])), "".join(_t(k) for k in n["kids"]))
        out.append("<ul class=tree>%s</ul>" % _t(s["tree"]))
    if s.get("gallery") is not None:
        out.append("<div class=gal>" + "".join("<figure class=gt>%s<figcaption>%s</figcaption></figure>" % (
            ("<img alt='' src='%s'>" % _img(t["path"])) if t.get("path") and os.path.isfile(t["path"]) else OFFLINE_SVG, e(t["name"])) for t in s["gallery"]) + "</div>")
    if s.get("stats") is not None:
        out.append("<div class=tw><table class=t><thead><tr><th></th><th class=n>Clips</th><th class=n>Duration</th><th class=n>Size</th><th></th></tr></thead><tbody>%s</tbody></table></div>" % "".join(
            "<tr><td>%s</td><td class=n>%s</td><td class=n>%s</td><td class=n>%s</td><td>%s</td></tr>" % (e(r["label"]), r["clips"], e(_dur(r["sec"]) if r["sec"] else ""), e(fmt_b(r["bytes"])),
                ("<div class=bar><i style='width:%s%%'></i></div> <small class=mut>%s%%</small>" % (r["pct"], r["pct"])) if r.get("pct") is not None else "") for r in s["stats"]))
    if s.get("clipblocks") is not None:
        for b in s["clipblocks"]:
            out.append("<div class=cb><h3>%s</h3><div class=fr>%s</div><dl class=kv>%s</dl></div>" % (e(b["name"]), "".join("<span><img alt='%s' src='%s'><small>%s · frame %s</small></span>" % (
                e(f["kind"]), _img(f["path"]), e(f["kind"]), f["frame"]) for f in b["frames"]), "".join("<dt>%s</dt><dd>%s</dd>" % (e(k), e(v)) for k, v in b["kv"] if v not in (None, ""))))
    if s.get("note"):
        out.append("<p class=note>%s</p>" % _lt(s["note"]))
    out.append("</section>")


def _dur(sec):
    if sec in (None, ""):
        return ""
    sec = float(sec)
    return "%d:%02d:%04.1f" % (sec // 3600, (sec // 60) % 60, sec % 60)


def render_html(doc):
    e = _esc
    kind, name = _title_parts(doc)
    meta = doc_meta(doc)
    hd = doc.get("header") or {}
    out = ["<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>%s</title>"
           "<link rel=stylesheet href='%s'><style>%s</style></head><body><main>" % (e(doc["title"]), FONT_LINK, CSS), brand.header_html()]
    logos = "".join("<img class=logo alt='' src='%s'>" % html.escape(l, quote=True) for l in hd.get("logos") or [])
    prod = hd.get("production") or ""
    out.append("<div class=tb>%s<p class=eyebrow>%s</p><h1>%s</h1>" % ("<div class=hd2>%s<span class=mut>%s</span></div>" % (logos, e(prod)) if logos else "", e(kind or ""), e(name or doc.get("subtitle") or "")))
    out.append("<dl class=meta>%s</dl><p class=tzn>%s</p></div>" % ("".join("<div><dt>%s</dt><dd>%s</dd></div>" % (e(k), _lt(v)) for k, v in meta), e(tz_note())))
    if doc.get("flags"):
        out.append("<div class=flags>%s</div>" % "".join("<div class='flag%s'>%s</div>" % (" bad" if re.search(r"NOT safe|ONE COPY|FAILED|differed|did not decode", f) else "", _lt(f)) for f in doc["flags"]))
    for s in doc["sections"]:
        _section_html(s, out)
    if doc.get("thumb") and os.path.isfile(doc["thumb"]):
        out.append("<section class=sec><h2>Frame</h2><img style='max-width:480px;display:block' alt='' src='%s'></section>" % _img(doc["thumb"]))
    apx = doc.get("appendix") or []
    for n, s in enumerate(apx):
        if n == 0:
            out.append("<div class=apx-t>Appendix</div>")
        s2 = dict(s); s2["h"] = "%s · %s" % (chr(65 + n), s["h"])
        _section_html(s2, out)
    out.append("<footer class=foot><span>Issued %s · revision %s · DIT+ %s · a correction is a new revision, this file is not edited</span>%s</footer>" % (
        e(time.strftime("%d %b %Y, %H:%M")), e(doc.get("rev", 1)), e(VERSION), brand.footer_html()))
    out.append("</main><script>%s</script></body></html>" % SCRIPT)
    return "".join(out).encode()


# ---------------------------------------------------------------- PDF
def _pdf_kit():
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase.pdfmetrics import stringWidth
    return colors, ParagraphStyle, stringWidth


INK_, DIM_, MUT_, LINE_, ALT_, RED_, AMB_, OK_, BAD_ = "#1a1815", "#5c5650", "#6b665f", "#d9d4cc", "#eae5dd", "#b85450", "#8a5200", "#256b45", "#a8433e"
AUDIT = None         # tests set a list here: render_pdf then appends every cell whose longest word is wider than its column
PAD = 3.2
KEYW = 128.0        # points: the key column of every key/value list (45 mm)


def _words_min(text, font, size, sw):
    return max([sw(w, font, size) for w in str(text).split()] or [0])


def fit_widths(nat, mins, total, flex):
    """Column widths (points): never below `mins` (the widest unbreakable word of the column); otherwise natural, the slack going to the flex columns."""
    n = len(nat)
    w = list(mins)
    if sum(nat) <= total:
        w = list(nat)
        slack = total - sum(w)
        fl = [i for i in range(n) if flex[i]] or [i for i in range(n)]
        for i in fl:
            w[i] += slack / len(fl)
        return w
    if sum(mins) >= total:
        return w
    room = total - sum(mins)
    want = [max(0, nat[i] - mins[i]) for i in range(n)]
    tw = sum(want) or 1
    return [mins[i] + room * want[i] / tw for i in range(n)]


def render_pdf(doc):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase.pdfmetrics import stringWidth as sw
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, KeepTogether, CondPageBreak
    C = colors.HexColor
    buf = io.BytesIO()
    d = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=16 * mm, title=doc["title"], author="2T5 DIT+")
    W = landscape(A4)[0] - 24 * mm
    esc = html.escape
    base = ParagraphStyle("b", fontName="Helvetica", fontSize=8, leading=10.4, textColor=C(INK_), splitLongWords=0)
    FS = [7.4, 7.0, 6.6, 6.2, 5.8]
    def st(size, **k):
        return ParagraphStyle("c%s%s" % (size, sorted(k.items())), parent=base, fontSize=size, leading=size * 1.32, splitLongWords=0, **k)
    h2 = ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=7.6, leading=10, textColor=C(MUT_), spaceBefore=15, spaceAfter=5, charSpace=1.3)
    eyebrow = ParagraphStyle("ey", parent=base, fontName="Helvetica-Bold", fontSize=7.8, textColor=C(RED_), charSpace=1.4, spaceAfter=3)
    title = ParagraphStyle("t", parent=base, fontName="Helvetica-Bold", fontSize=22, leading=25, spaceAfter=7)
    OKF, XF = "<font color='%s'><b>OK</b></font>" % OK_, "<font color='%s'><b>FAILED</b></font>" % BAD_      # Helvetica has no check mark: plain words that print everywhere
    ARR = "\u2013"

    def P(t, size=7.4, **k):
        return Paragraph(esc(local_text(t)), st(size, **k))

    def PR(markup, size=7.4, **k):
        return Paragraph(markup, st(size, **k))

    def plain(markup):
        return re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", markup)).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&#x27;", "'")

    def grid(cols_, rows_, flex=None, aligns=None, header=True, size=None):
        """cols_: header texts; rows_: lists of markup strings (already escaped). Picks the largest font at which every word fits its column."""
        n = len(cols_)
        flex = flex or [False] * n
        for fs in ([size] if size else FS):
            hdr_f, cell_f = "Helvetica-Bold", "Helvetica"
            nat, mn = [], []
            for i in range(n):
                fixed = max([getattr(r[i], "drawWidth", 0) for r in rows_ if i < len(r) and not isinstance(r[i], str)] or [0])      # a picture cell has a fixed width
                cells = [plain(r[i]).replace("\u0000", " ") for r in rows_ if i < len(r) and isinstance(r[i], str)]
                ht = plain(cols_[i]).upper()                                  # the header is drawn upper-case, bold, one size down, with letter spacing: measure THAT
                hw = sw(ht, hdr_f, fs - 1) + .5 * len(ht)
                f = [(cell_f, ln) for c in cells for ln in c.split("\n")]
                nat.append(max([sw(t, fn, fs) for fn, t in f] + [hw, fixed]) + 2 * PAD + 2)
                mn.append(max([_words_min(t, fn, fs, sw) for fn, t in f] + [max([sw(w_, hdr_f, fs - 1) + .5 * len(w_) for w_ in ht.split()] or [0]), fixed]) + 2 * PAD + 2)
            if sum(mn) <= W or fs == (size or FS[-1]):
                break
        numcol = []
        for i in range(n):
            vals = [plain(r[i]).strip() for r in rows_ if i < len(r) and isinstance(r[i], str) and plain(r[i]).strip()]
            numcol.append(bool(vals) and all(_is_num(v) for v in vals))
        if not any(flex):                                          # the slack goes to the first text column, never to a number column
            flex = [False] * n
            cand = [i for i in range(n) if not numcol[i]] or list(range(n))
            flex[max(cand, key=lambda i: nat[i])] = True            # the widest text column (the path, the file name, the message)
        ws = fit_widths(nat, mn, W, flex)
        data = ([[P(c.upper(), fs - 1, fontName="Helvetica-Bold", textColor=C(MUT_), charSpace=.5, alignment=2 if numcol[i] else 0) for i, c in enumerate(cols_)]] if header else []) + [
            [(PR(c, fs, alignment=2 if numcol[i] else 0) if isinstance(c, str) else c) for i, c in enumerate(r)] for r in rows_]
        t = Table(data, colWidths=ws, repeatRows=1 if header else 0)
        if AUDIT is not None:                                          # the test hook: a word wider than its column is a word that would be broken (or run into the next column)
            for ri, row in enumerate(data):
                for ci, cell in enumerate(row):
                    if isinstance(cell, Paragraph):
                        cell.wrap(ws[ci] - 2 * PAD, 10000)
                        for ln in getattr(cell.blPara, "lines", []):
                            es = getattr(ln, "extraSpace", None) if not isinstance(ln, (tuple, list)) else ln[0]
                            if es is not None and es < -0.6:
                                AUDIT.append((cols_[ci], plain(rows_[ri - (1 if header else 0)][ci] if ri or not header else cols_[ci])[:60], round(es, 1)))
        sty = [("GRID", (0, 0), (-1, -1), .25, C(LINE_)), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), PAD), ("RIGHTPADDING", (0, 0), (-1, -1), PAD),
               ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.4)]
        if header:
            sty.append(("BACKGROUND", (0, 0), (-1, 0), C(ALT_)))
        t.setStyle(TableStyle(sty))
        return t

    def kvtab(kv, fm=None):
        rows_ = [[esc(local_text(k)), esc(local_text(short_path(v) if (fm or {}).get(k) == "path" else v))] for k, v in kv]
        fs = 7.4
        w0 = max(KEYW, max(sw(plain(r[0]), "Helvetica", fs) for r in rows_) + 2 * PAD + 2)      # ONE key column width for every list: the same grid down the page
        t = Table([[PR(r[0], fs, textColor=C(MUT_)), PR(r[1], fs)] for r in rows_], colWidths=[w0, W - w0])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .25, C(LINE_)), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), PAD), ("RIGHTPADDING", (0, 0), (-1, -1), PAD),
                               ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.4)]))
        return t

    def cellfmt(v, f):
        if f == "path":
            return esc(short_path(v))
        if f == "mhl":
            return esc(short_mhl(v))
        if f == "hash":
            return esc(short_hash(v))
        if f in ("hashfull", "mono"):
            return "<font name='Courier'>%s</font>" % esc(str(v))
        if f == "state":
            col = {"ok": OK_, "badt": BAD_, "warn": AMB_}.get(_tone(v))
            return ("<font color='%s'>%s</font>" % (col, esc(local_text(v)))) if col else esc(local_text(v))
        return esc(local_text(v))

    def table_flow(t):
        cols_, hide, fmt = t["cols"], set(t.get("hide") or []), t.get("fmt") or {}
        imgc = t.get("imgcols") or 0
        keep = [i for i in range(len(cols_)) if i not in hide]
        rows_ = []
        for r in t["rows"]:
            row = []
            for i in keep:
                x = r[i] if i < len(r) else ""
                if isinstance(x, dict):
                    try:
                        row.append(Image(x["img"], width=24 * mm, height=13.5 * mm) if x.get("img") and os.path.isfile(x["img"]) else P("media offline"))
                    except Exception:
                        row.append(P("media offline"))
                else:
                    row.append(cellfmt(x, fmt.get(i) or fmt.get(str(i))))
            rows_.append(row)
        flex = [str(cols_[i]).lower() in ("message", "issue", "text", "value", "file", "name") for i in keep]
        if imgc:                                                   # picture columns keep a fixed width; the text columns share the rest
            data = [[P(str(cols_[i]).upper(), 6.4, fontName="Helvetica-Bold", textColor=C(MUT_), charSpace=.5) for i in keep]] + [[c if not isinstance(c, str) else PR(c, 7) for c in row] for row in rows_]
            left = W - 26 * mm * imgc
            ws = [26 * mm] * imgc + [left / max(1, len(keep) - imgc)] * (len(keep) - imgc)
            tt = Table(data, colWidths=ws, repeatRows=1)
            tt.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .25, C(LINE_)), ("BACKGROUND", (0, 0), (-1, 0), C(ALT_)), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            return tt
        return grid([cols_[i] for i in keep], rows_, flex)

    def clips_flow(sec):
        g = GROUPS.get(sec.get("group") or "video", GROUPS["video"])
        rows, roles = sec["clips"], sec["roles"]
        uni = uniform_cols(rows, g["uni"])
        cols = [k for k in g["cols"] if k not in uni and (k not in ("lens", "camera", "codec", "res") or any(r.get(k) for r in rows))]
        has_img = any(r.get("thumb") for r in rows)
        heads = ([""] if has_img else []) + [g["name"]] + [LABEL[k] for k in cols] + ["Verified"]
        body = []
        for i, c in enumerate(rows):
            img = ""
            if has_img and c.get("thumb") and i < THUMB_CAP_PDF and os.path.isfile(c["thumb"]):
                try:
                    img = Image(c["thumb"], width=20 * mm, height=11.5 * mm)
                except Exception:
                    img = ""
            sub = list(c.get("sub") or [])
            if c.get("checksum"):
                sub.append("%s %s" % (sec.get("algo") or "checksum", short_hash(c["checksum"])))
            nm = "<b>%s</b>" % esc(c.get("name_disp") or c.get("name") or "")
            if sub:
                nm += "<br/><font color='%s' size='%s'>%s</font>" % (MUT_, 6.2, esc("  ·  ".join(sub)))
            row = ([img] if has_img else []) + [nm]
            for k in cols:
                if k == "size":
                    row.append(esc(fmt_b(c.get("size"))))
                elif k == "duration":
                    row.append(esc(c.get("duration") or ""))
                elif k == "tc":
                    row.append(("%s %s %s" % (esc(c.get("tc_in") or ""), ARR, esc(c.get("tc_out") or ""))) if (c.get("tc_in") or c.get("tc_out")) else "")
                elif k == "fps":
                    v = c.get("fps_val") if c.get("fps_val") is not None else c.get("fps")
                    s_ = ("%g" % float(v)) if v not in (None, "") and str(v).replace(".", "", 1).isdigit() else str(v or "")
                    row.append(esc(s_) + (("  <font color='%s'><b>%s</b></font>" % (AMB_, esc(c["fps_note"].upper()))) if c.get("fps_note") else ""))
                else:
                    row.append(esc(_v(c, k)))
            row.append("  ".join(("%s %s" % (esc(r), OKF)) if c.get("v_" + r) == "verified" else ("%s %s %s" % (esc(r), XF, esc(c.get("v_" + r) or "not verified"))) for r in roles))
            body.append(row)
        flow = []
        t = grid(heads, body, flex=[False] * (1 if has_img else 0) + [True] + [False] * (len(heads) - (2 if has_img else 1)))
        flow.append(t)
        if uni:
            flow.append(Spacer(1, 3)); flow.append(P("Same on every %s: %s." % (g["name"].lower(), " · ".join("%s %s" % (LABEL[k].lower(), _v({k: v}, k)) for k, v in uni.items())), 6.8, textColor=C(MUT_)))
        return flow

    kind, name = _title_parts(doc)
    meta = doc_meta(doc)
    fl = [brand.pdf_header(), Spacer(1, 8), Paragraph(esc((kind or "").upper()), eyebrow), Paragraph(esc(name or doc.get("subtitle") or ""), title)]
    mc = [[PR("<font color='%s'><b>%s</b></font><br/>%s" % (MUT_, esc(k.upper()), esc(local_text(v))), 7.6) for k, v in meta]]
    if mc[0]:
        mt = Table(mc, colWidths=[W / max(1, len(mc[0]))] * len(mc[0]))
        mt.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), .4, C(LINE_)), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 5), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        fl.append(mt)
    fl.append(Spacer(1, 3)); fl.append(P(tz_note(), 6.6, textColor=C(MUT_)))
    for f in doc.get("flags") or []:
        bad = bool(re.search(r"NOT safe|ONE COPY|FAILED|differed|did not decode", f))
        t = Table([[PR(esc(local_text(f)), 7.6)]], colWidths=[W])
        t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), .6, C(BAD_ if bad else AMB_)), ("BACKGROUND", (0, 0), (-1, -1), C("#f6e3e1" if bad else "#f7ecd6")), ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
        fl += [Spacer(1, 4), t]

    def section(s, label):
        start = len(fl)
        fl.append(Paragraph(esc(label).upper(), h2))
        for p in s.get("paras") or []:
            if p:
                fl.append(P(p, 7.6))
        if s.get("links"):
            fl.append(P("Clips with: " + " · ".join("%s %s" % (lk["label"], lk["count"]) for lk in s["links"])))
        kv = _kv_clean(s.get("kv") or [], s.get("keep_empty"))
        if kv:
            fl.append(kvtab(kv, s.get("kvfmt")))
        if s.get("table"):
            fl.append(table_flow(s["table"]))
        if s.get("clips") is not None:
            fl.extend(clips_flow(s))
            if sum(1 for c in s["clips"] if c.get("thumb")) > THUMB_CAP_PDF:
                fl.append(P("Pictures are shown for the first %d of %d clips in this PDF. The Thumbnails report is not limited this way." % (THUMB_CAP_PDF, len(s["clips"]))))
        if s.get("tree") is not None:
            def _flat(n, depth, out):
                f = n["file"]
                out.append(Paragraph("&nbsp;" * 4 * depth + "<b>%s</b> %s%s" % (esc(n["name"]), fmt_b(n["size"]), ("  Source: " + esc(f["source"]) + "".join("  %s %s" % (k, esc(v or "-")) for k, v in f["hashes"].items())) if f else ""), st(7)))
                for k in n["kids"]:
                    _flat(k, depth + 1, out)
            _flat(s["tree"], 0, fl)
        if s.get("gallery") is not None:
            cells = []
            for t in s["gallery"]:
                try:
                    im = Image(t["path"], width=44 * mm, height=44 * mm * 9 / 16) if t.get("path") and os.path.isfile(t["path"]) else P("media offline")
                except Exception:
                    im = P("media offline")
                cells.append([im, P(t["name"], 6.6)])
            rows = [[Table([[c[0]], [c[1]]], colWidths=[46 * mm]) for c in cells[i:i + 6]] for i in range(0, len(cells), 6)]
            if rows:
                fl.append(Table(rows, hAlign="LEFT"))
        if s.get("stats") is not None:
            from reportlab.graphics.shapes import Drawing, Rect
            data = [[P("", 7), P("CLIPS", 6.4, fontName="Helvetica-Bold"), P("DURATION", 6.4, fontName="Helvetica-Bold"), P("SIZE", 6.4, fontName="Helvetica-Bold"), P("", 7)]]
            for r in s["stats"]:
                bar = ""
                if r.get("pct") is not None:
                    bar = Drawing(60 * mm, 3 * mm); bar.add(Rect(0, 0, 40 * mm, 3 * mm, fillColor=C("#e5e3de"), strokeColor=None)); bar.add(Rect(0, 0, 40 * mm * r["pct"] / 100.0, 3 * mm, fillColor=C(INK_), strokeColor=None))
                data.append([P(r["label"]), P(r["clips"]), P(_dur(r["sec"]) if r["sec"] else ""), P(fmt_b(r["bytes"])), bar])
            t = Table(data, colWidths=[60 * mm, 20 * mm, 30 * mm, 30 * mm, 60 * mm])
            t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .25, C(LINE_)), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            fl.append(t)

        def frames(fr, w=62 * mm):
            cells = []
            for f in fr:
                try:
                    cells.append(Image(f["path"], width=w, height=w * 9 / 16))
                except Exception:
                    cells.append(P("no frame"))
            return Table([cells], hAlign="LEFT") if cells else P("no frames")
        for t in s.get("thumbs") or []:
            body = [Paragraph("<b>%s</b> &nbsp; %s &nbsp; [%s]" % (esc(t["name"]), esc(t["line"]), esc(t["verified"])), st(7.6)), frames(t["frames"], 56 * mm)]
            if t.get("kv"):
                body.append(kvtab([(k, v) for k, v in t["kv"] if v not in (None, "")]))
            fl.append(KeepTogether(body + [Spacer(1, 4)]))
        for b in s.get("clipblocks") or []:
            fl.append(KeepTogether([Paragraph("<b>%s</b>" % esc(b["name"]), st(8.4)), frames(b["frames"], 56 * mm), kvtab([(k, v) for k, v in b["kv"] if v not in (None, "")]), Spacer(1, 6)]))
        if s.get("note"):
            fl.append(P(s["note"], 6.8, textColor=C(MUT_)))
        small = (not any(s.get(k) is not None for k in ("clips", "thumbs", "tree", "gallery", "stats", "clipblocks"))
                 and len(s.get("kv") or []) + len((s.get("table") or {}).get("rows") or []) <= 14)
        if small:                                                           # a small section moves to the next page as a whole: its heading never stays alone at the foot of a page
            items = fl[start:]
            del fl[start:]
            fl.append(KeepTogether(items))
        else:                                                               # a large one starts where there is room for its heading and the first rows
            fl.insert(start, CondPageBreak(38 * mm))

    for s in doc["sections"]:
        section(s, s["h"])
    for n, s in enumerate(doc.get("appendix") or []):
        if n == 0:
            fl.append(CondPageBreak(60 * mm)); fl.append(Spacer(1, 12)); fl.append(Paragraph("APPENDIX", ParagraphStyle("ap", parent=h2, textColor=C(INK_), fontName="Helvetica-Bold", fontSize=8.4)))
        section(s, "%s · %s" % (chr(65 + n), s["h"]))
    fl += [Spacer(1, 10), P("Issued %s · revision %s · DIT+ %s · a correction is a new revision, this file is not edited." % (time.strftime("%d %b %Y, %H:%M"), doc.get("rev", 1), VERSION), 6.6, textColor=C(MUT_))]
    d.build(fl, onFirstPage=brand.pdf_footer, onLaterPages=brand.pdf_footer)
    return buf.getvalue()
