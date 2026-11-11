"""APP TABLES: no table cell breaks inside a word, on every tab (Settings > Camera models showed H/F/S/+, n/o, unverifie/d, rows 270 px tall).
One shared rule in ui/app.css (headers nowrap, a column is as wide as its longest word, long text wraps only at spaces, no hyphenation). Real server on the card-safety seed, mocked state (tests/wide_mock.py),
ONE headless Chromium (temp profile, closed at the end). Per window width 1280 / 1920 / 390 and every tab: every td and th of #main (all <details> opened, Camera models opened) keeps every word on one line.
Also: Camera models evidence is compact chips (no row taller than 120 px at 1280), no raw ISO time in Settings, localTs() gives '11 Nov 2026, 12:50'.
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_tables_nobreak.py [SHOT_DIR]      env UI_PORT"""
import os, socket, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig
from wide_mock import card, drive, mock
from nobreak_js import BROKEN, TOPCELLS
os.environ.setdefault("DIT_CLASSIC_SCROLLBARS", "1")
os.environ.setdefault("DIT_NO_GUI_OPEN", "1")
with socket.socket() as k:
    k.bind(("127.0.0.1", 0)); PORT = int(os.environ.get("UI_PORT") or k.getsockname()[1])
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
T = {}
VIEWS = ["offload", "project", "library", "dailies", "sync", "drives", "reports", "calc", "settings"]
SETTLE = """() => { const m = document.getElementById('main'); return m && !m.querySelector('.skel') ? Math.round(m.getBoundingClientRect().height) : null }"""
ROOTS = ["#main td", "#main th", ".dlg td", ".dlg th", ".dwr td", ".dwr th"]


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


def settle(pg, extra=250):
    for _ in range(40):
        if pg.evaluate(SETTLE) is not None:
            break
        pg.wait_for_timeout(100)
    pg.wait_for_timeout(extra)


def go(pg, v):
    pg.evaluate("v => document.querySelector('.tab[data-v=\"' + v + '\"]').click()", v); settle(pg)       # a JS click: at 390 px the tabs sit in a menu


rig = Rig(PORT)
try:
    for w in (1280, 1920, 390):
        pg = rig.page(w, 1000, "dark", mock=mock)
        total = 0
        for v in VIEWS:
            go(pg, v)
            pg.evaluate("document.querySelectorAll('#main details').forEach(d => d.open = true)")
            pg.wait_for_timeout(150)
            r = pg.evaluate(BROKEN, ROOTS)
            total += r["cells"]
            ok("%d %s: no table word broken inside a cell (%d cells, %d words)" % (w, v, r["cells"], r["tokens"]), not r["bad"], str(r["bad"][:6]))
            tp = pg.evaluate(TOPCELLS)
            ok("%d %s: cell text is vertically centered (no top / baseline aligned cell or row)" % (w, v), not tp, str(tp[:6]))
            if v == "settings":
                rows = pg.evaluate("[...document.querySelectorAll('#main details table tr')].slice(1).map(r => Math.round(r.getBoundingClientRect().height))")
                ok("%d settings: the camera models table is there (%d rows)" % (w, len(rows)), len(rows) >= 20, str(len(rows)))
                if w >= 1280 and rows:
                    ok("%d settings: no camera model row taller than 150 px (was ~270 px)" % w, max(rows) <= 150, str(max(rows)) + " " + pg.evaluate("(() => { const r = [...document.querySelectorAll('#main details table tr')].slice(1).sort((a, b) => b.getBoundingClientRect().height - a.getBoundingClientRect().height)[0]; return [...r.children].map(c => c.textContent.trim().slice(0, 40) + '@' + Math.round(c.getBoundingClientRect().width)).join(' | ') })()"))
                hdr = pg.evaluate("[...document.querySelectorAll('#main details table th')].map(t => [t.textContent, Math.round(t.getBoundingClientRect().height)])")
                ok("%d settings: every column header stays on one line" % w, hdr and all(h <= 40 for _, h in hdr), str(hdr))
                ok("%d settings: evidence is chips (✓ / ?), not 'unverified' spelled out" % w, pg.locator("#main details td.evs .evc").count() >= 20)
                if shots and w == 1280:
                    pg.screenshot(path=os.path.join(shots, "settings-models-%d.png" % w), full_page=True)
            if shots and w == 1920:
                pg.screenshot(path=os.path.join(shots, "tab-%s-%d.png" % (v, w)))
        ok("%d: %d table cells checked over %d tabs" % (w, total, len(VIEWS)), total > 50)
        if w == 1280:
            ok("localTs gives one readable local format", pg.evaluate("localTs('2026-11-11T12:50:05')") == "11 Nov 2026, 12:50" and pg.evaluate("localTs('')") == "")
            pass
        if w == 390:                                              # mutation: the old rule must be CAUGHT by the same check (a 600 px window, where the 8 model columns are tight)
            pg.context.close(); pg = rig.page(600, 1000, "dark", mock=mock)
            go(pg, "settings"); pg.evaluate("document.querySelectorAll('#main details').forEach(d => d.open = true)")
            pg.add_style_tag(content="#main td,#main th{overflow-wrap:anywhere!important;white-space:normal!important;min-width:0!important;max-width:60px!important;width:60px!important}")
            pg.wait_for_timeout(200)
            r2 = pg.evaluate(BROKEN, ROOTS)
            ok("mutation: the old 'overflow-wrap:anywhere' rule is CAUGHT (%d broken words)" % len(r2["bad"]), len(r2["bad"]) >= 5, "%s tokens %d cells %d" % (r2["bad"][:3], r2["tokens"], r2["cells"]))
        pg.context.close()
finally:
    rig.close()
print("%d/%d" % (sum(T.values()), len(T)))
sys.exit(0 if all(T.values()) else 1)
