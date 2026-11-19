"""REPORT: no cell breaks inside a word (HTML, light and dark, four widths), and the Copy button + short path pattern works.
Builds the maintainer's GoPro card in a throwaway database (tests/test_report_house_style.py builder), renders the HTML, opens it in ONE headless Chromium (temp profile, closed at the end), fonts blocked (offline look).
Checks per width 1280 / 1180 / 900 / 700 / 390 and scheme: no token broken across lines in td, th, dt, dd, .nm, .sb, .meta, .flag, h1, h2, .foot; no sideways PAGE scroll; the Clips table keeps all its columns
or drops the least important ones to the second line (never narrower than its content); the Copy button copies the FULL path and says Copied; selecting the short path copies the full one.
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_report_nobreak.py [SHOT_DIR]"""
import os, sys, tempfile, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nobreak_js import BROKEN, CUTCELLS, TOPCELLS
from playwright.sync_api import sync_playwright
from dit import config, db, role, node, reports

T = {}
shots = sys.argv[1] if len(sys.argv) > 1 else None


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


def build():
    import test_report_house_style as H
    root = tempfile.mkdtemp(prefix="rn-", dir=__import__("tempfile").gettempdir() + "/dit-sandbox/_tmp")
    config.DATA = os.path.join(root, "data"); config.STATE_DIR = os.path.join(root, "state")
    role.reset_cache(); node.reset_cache(); role.seed("primary"); config.ensure_dirs()
    db._path = None; db._local = threading.local(); db.init(os.path.join(config.DATA, "dit.db"))
    class L: pass
    l = L(); l.root = root
    jid = H.build_gopro_card(l)
    return root, reports.render_html(reports.card_doc(jid))


root, page = build()
f = os.path.join(root, "card.html")
open(f, "wb").write(page)
CELLS = ["td", "th", "dt", "dd", ".nm", ".sb", ".meta dd", ".meta dt", ".flag", "h1", ".sec>h2", ".foot", ".eyebrow", ".chip"]
with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    try:
        for scheme in ("light", "dark"):
            for w in (1280, 1180, 900, 700, 390):
                ctx = b.new_context(viewport={"width": w, "height": 900}, color_scheme=scheme, permissions=["clipboard-read", "clipboard-write"])
                pg = ctx.new_page()
                pg.route("**/fonts.googleapis.com/**", lambda r: r.abort())
                pg.goto("file://" + f)
                r = pg.evaluate(BROKEN, CELLS)
                ok("%s %d: no word broken inside any cell (%d tokens in %d cells)" % (scheme, w, r["tokens"], r["cells"]), not r["bad"] and r["tokens"] > 200, str(r["bad"][:6]))
                ok("%s %d: no sideways page scroll" % (scheme, w), pg.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"), str(pg.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")))
                ok("%s %d: no cell is cut" % (scheme, w), not pg.evaluate(CUTCELLS, ["td", "th", ".nm"]))
                tp = pg.evaluate(TOPCELLS); ok("%s %d: cell text is vertically centered (no top / baseline aligned cell)" % (scheme, w), not tp, str(tp[:6]))
                lg = pg.evaluate("(()=>{const v=[...document.querySelectorAll('.t5d-top .t5d-logo')].filter(e=>getComputedStyle(e).display!=='none');return v.map(e=>e.className)})()")      # ONE 2T5 document look: the kit's one masked logo, its color follows the theme
                ok("%s %d: the kit logo is shown once" % (scheme, w), lg == ["t5d-logo"], str(lg))
                if w >= 1180:
                    cols = pg.evaluate("[...document.querySelectorAll('h2')].filter(h=>h.textContent==='Clips').map(h=>[...h.parentElement.querySelectorAll('th')].filter(t=>t.getClientRects().length).map(t=>t.textContent))[0]")
                    ok("%s %d: Clips table keeps Size, Duration, Timecode, fps, Verified" % (scheme, w), cols and all(x in cols for x in ("Size", "Duration", "Timecode", "fps", "Verified")), str(cols))
                if w == 700:
                    cols = pg.evaluate("[...document.querySelectorAll('h2')].filter(h=>h.textContent==='Clips').map(h=>[...h.parentElement.querySelectorAll('th')].filter(t=>t.getClientRects().length).map(t=>t.textContent))[0]")
                    ok("%s 700: the narrow Clips table moves Timecode and fps to the second line (not squeezed)" % scheme, cols and "Timecode" not in cols and "fps" not in cols and "Size" in cols, str(cols))
                if shots:
                    pg.screenshot(path=os.path.join(shots, "report-%s-%d.png" % (scheme, w)), full_page=True)
                if scheme == "light" and w == 700:                      # mutation: the old rule (anywhere, wrapping cells) must be CAUGHT by the same check
                    pg.add_style_tag(content="table.t td,table.t th{overflow-wrap:anywhere!important;white-space:normal!important;min-width:0!important} table.t{table-layout:fixed!important}")
                    r2 = pg.evaluate(BROKEN, CELLS)
                    ok("mutation: with 'overflow-wrap:anywhere' the check finds broken words (%d)" % len(r2["bad"]), len(r2["bad"]) >= 3, str(r2["bad"][:3]))
                if scheme == "light" and w == 1280:
                    btn =pg.locator("table.t .cp").first
                    full = btn.get_attribute("data-copy")
                    btn.click(); pg.wait_for_timeout(200)
                    ok("Copy: the button says Copied", btn.inner_text().strip() == "Copied", btn.inner_text())
                    got = pg.evaluate("navigator.clipboard.readText()")
                    ok("Copy: the clipboard holds the FULL path", got == full and got.startswith("/Volumes/") and len(got) > 60, got)
                    pg.wait_for_timeout(1600)
                    ok("Copy: the label returns to Copy (no jump)", btn.inner_text().strip() == "Copy")
                    pg.evaluate("(()=>{const s=document.querySelector('table.t .pth .ps');const r=document.createRange();r.selectNodeContents(s);const g=getSelection();g.removeAllRanges();g.addRange(r)})()")
                    pg.keyboard.press("Meta+c"); pg.wait_for_timeout(150)
                    got2 = pg.evaluate("navigator.clipboard.readText()")
                    ok("Copy: selecting the short path and copying gives the full one", got2 == full, got2)
                ctx.close()
    finally:
        b.close()
print("%d/%d" % (sum(T.values()), len(T)))
sys.exit(0 if all(T.values()) else 1)
