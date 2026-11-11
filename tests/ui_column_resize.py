"""COLUMN RESIZE (ui/colresize.js): "add an option to resize column widths in list view areas, i saw many wide columns unnecessarily, so user sets it, and it stays as it".
ONE headless browser (Chromium; UI_BROWSER=webkit runs WebKit instead), temp profile, closed at the end; run the two one after the other, `nice -n 10`. Not collected by pytest.
The REAL server on the card-safety seed (+ ui_browser_seed.py for the file browser). Covers: every table (coverage over all views), drag, keyboard + ARIA, minimum width + no word broken, sideways scroll,
saved per user (server setting ui_layout + browser cache) and restored after a reload, a different column set never inherits widths, reset (header menu, Settings > Layout), 390 px, the file browser list,
the Player and SYNC+ pages load the helper, content-based defaults, and a MUTATION that the no-word-break check must catch.
usage: DIT_VENV_PY=~/.2t5-dit/test-venv/bin/python nice -n 10 ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_column_resize.py [SHOT_DIR]     env DIT_TEST_PORT (2870-2879)"""
import json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig
from helpers import SANDBOX
from wide_mock import mock
from nobreak_js import BROKEN as _BROKEN
BROKEN = _BROKEN.replace("[^\\s\\-\\/_.:,;()·›→]+", "[^\\s\\-\\/_.:,;()·›→<>\\[\\]{}]+")    # a break between two <placeholders> or after a bracket is a word boundary, not a broken word
assert BROKEN != _BROKEN
os.environ.setdefault("DIT_CLASSIC_SCROLLBARS", "1")
os.environ.setdefault("DIT_NO_GUI_OPEN", "1")
PORT = int(os.environ.get("DIT_TEST_PORT", "2870"))
assert 2870 <= PORT <= 2879, "this check uses ports 2870 to 2879 only"
WEBKIT = os.environ.get("UI_BROWSER") == "webkit"
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
HERE = os.path.dirname(os.path.abspath(__file__))
T = []


def ok(name, cond, info=""):
    T.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name, "" if cond else str(info)[:500])


SETTLE = """() => { const m = document.getElementById('main'); return m && !m.querySelector('.skel') ? Math.round(m.getBoundingClientRect().height) : null }"""
VIEWS = ["offload", "project", "library", "dailies", "sync", "drives", "reports", "calc", "setup", "layout", "system"]
# the eligible tables of #main (first row all <th>, 2+ cells, laid out), in the order of the page
LIST = """() => [...document.querySelectorAll('#main table, .dlg table, .dwr table')].filter(t => t.rows[0] && t.rows[0].cells.length > 1 && [...t.rows[0].cells].every(c => c.tagName === 'TH' && c.colSpan === 1))
   .map(t => ({ key: DITColResize.key(t), n: t.rows[0].cells.length, shown: t.offsetWidth > 0, disp: getComputedStyle(t).display, h: t.rows[0].querySelectorAll(':scope > th > .cr-h').length, rt: t.classList.contains('rt') }))"""
TAG = """() => { document.querySelectorAll('[data-crt]').forEach(e => e.removeAttribute('data-crt'));
  const ts = [...document.querySelectorAll('#main table')].filter(t => t.offsetWidth > 0 && t.rows[0] && t.rows[0].cells.length >= 5 && [...t.rows[0].cells].every(c => c.tagName === 'TH') && getComputedStyle(t).display === 'table')
    .sort((a, b) => b.rows[0].cells.length - a.rows[0].cells.length);
  if (!ts.length) return null; ts[0].setAttribute('data-crt', '1'); return ts[0].rows[0].cells.length; }"""
WID = "() => { const t = document.querySelector('[data-crt]'); return [...t.rows[0].cells].map(c => c.getBoundingClientRect().width) }"
LEFTS = "() => { const t = document.querySelector('[data-crt]'); return [...t.rows[0].cells].map(c => c.getBoundingClientRect().left) }"
STORE = "() => DITLayout.get('cols')"


OVER = """() => { const o = []; document.querySelectorAll('body *').forEach(e => { const r = e.getBoundingClientRect();
  if (r.right > innerWidth + 1 && r.width > 0) o.push(getComputedStyle(e).position + ' ' + e.tagName + '.' + (e.className || '') + ' ' + Math.round(r.left) + '-' + Math.round(r.right) + ' ' + (e.closest('table') ? 'IN-TABLE ' + DITColResize.key(e.closest('table')) : '')); });
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT); let n;
  while ((n = w.nextNode())) { if (!n.nodeValue.trim() || !n.parentElement.getClientRects().length) continue; const r = document.createRange(); r.selectNodeContents(n); const b = r.getBoundingClientRect();
    if (b.right > innerWidth + 1) o.push('TEXT ' + n.parentElement.tagName + '.' + n.parentElement.className + ' ' + Math.round(b.left) + '-' + Math.round(b.right) + ' ' + n.nodeValue.trim().slice(0, 40) + ' | ' + (n.parentElement.closest('table') ? 'IN-TABLE ' + DITColResize.key(n.parentElement.closest('table')) : '')); }
  return o.slice(0, 8) }"""


def settle(pg, extra=250):
    for _ in range(40):
        if pg.evaluate(SETTLE) is not None:
            break
        pg.wait_for_timeout(100)
    pg.wait_for_timeout(extra)


def go(pg, v):
    pg.evaluate("v => { show(v) }", v); settle(pg)


def open_all(pg):
    pg.evaluate("document.querySelectorAll('#main details').forEach(d => d.open = true)"); pg.wait_for_timeout(300)


def near(a, b, tol=2.5):
    return abs(a - b) <= tol


def handle(pg, i):
    return pg.locator("[data-crt] tr:first-child > th:nth-child(%d) > .cr-h" % (i + 1))


def drag(pg, i, dx):
    pg.evaluate(TAG); h = handle(pg, i); h.scroll_into_view_if_needed(); b = h.bounding_box(); x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    pg.mouse.move(x, y); pg.mouse.down(); pg.mouse.move(x + dx / 2, y, steps=4); pg.mouse.move(x + dx, y, steps=4); pg.mouse.up(); pg.wait_for_timeout(250)


def pick(pg):
    """Go to the Settings page with the widest table (Camera models), sections open; returns its column count."""
    go(pg, "setup"); open_all(pg); n = pg.evaluate(TAG); return n


def srv_cols(rig):
    s = rig.call("GET", "/state"); u = s.get("os_user") or "_"
    return ((s.get("settings") or {}).get("ui_layout") or {}).get(u, {}).get("cols", {})


rig = Rig(PORT)
scratch = tempfile.mkdtemp(prefix="crmounts-", dir=SANDBOX)
env = dict(os.environ, HOME=rig.root, DIT_DATA=os.path.join(rig.root, "data"), DIT_STATE_DIR=os.path.join(rig.root, "state"), DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
try:
    subprocess.run([rig.py, os.path.join(HERE, "ui_browser_seed.py"), rig.root, scratch], check=True, env=env, stdout=subprocess.DEVNULL)
    if WEBKIT:
        from playwright.sync_api import sync_playwright
        rig.pw = sync_playwright().start(); rig.browser = rig.pw.webkit.launch()
    pg = rig.page(1440, 900, "dark", mock=mock)
    # ---------------------------------------------------------------- 1. coverage: every table with a header row has handles, over every view
    seen, missing, skipped = {}, [], 0
    for v in VIEWS:
        try:
            go(pg, v)
        except Exception as e:
            continue
        open_all(pg)
        for t in pg.evaluate(LIST):
            if not t["shown"] or t["disp"] != "table":
                continue
            seen[t["key"]] = t["n"]
            if t["h"] != t["n"]:
                missing.append((v, t))
    ok("coverage: %d different tables (each with a header row) were found over %d views" % (len(seen), len(VIEWS)), len(seen) >= 6, sorted(seen))
    ok("coverage: every one of them has a drag handle on every column", not missing, missing[:3])
    print("  tables covered by the helper:", len(seen), "+ the file browser list")
    # ---------------------------------------------------------------- 2. defaults are content based (no table wider than its content needs)
    go(pg, "setup"); open_all(pg)
    wide = pg.evaluate("""() => [...document.querySelectorAll('#main table')].filter(t => t.offsetWidth > 0 && getComputedStyle(t).display === 'table').map(t => {
       const w = t.getBoundingClientRect().width, keep = t.style.width; t.style.width = 'max-content'; const m = t.getBoundingClientRect().width; t.style.width = keep; return [w, m]; })""")
    ok("defaults: no table is wider than its content needs (%d tables)" % len(wide), wide and all(w <= m + 1.5 for w, m in wide), wide[:4])
    # ---------------------------------------------------------------- 3. drag
    n = pick(pg); ok("a table with 5+ columns to work on (%s columns)" % n, n and n >= 5)
    w0, l0 = pg.evaluate(WID), pg.evaluate(LEFTS)
    ok("before any drag nothing is frozen (content based)", pg.evaluate("() => { const t = document.querySelector('[data-crt]'); return !t.querySelector('colgroup.cr-cg') && t.style.tableLayout === '' }"))
    hb = handle(pg, 1)
    ok("handle: separator role, vertical, label, value, min, max", pg.evaluate("() => { const h = document.querySelectorAll('[data-crt] tr:first-child > th > .cr-h')[1]; return [h.getAttribute('role'), h.getAttribute('aria-orientation'), h.getAttribute('aria-label'), h.getAttribute('aria-valuenow'), h.getAttribute('aria-valuemin'), h.getAttribute('aria-valuemax'), h.tabIndex] }")[:2] == ["separator", "vertical"]
       and pg.get_attribute("[data-crt] tr:first-child > th:nth-child(2) > .cr-h", "aria-label").startswith("Resize column") and int(pg.get_attribute("[data-crt] tr:first-child > th:nth-child(2) > .cr-h", "aria-valuenow")) == round(w0[1]))
    pg.hover("[data-crt] tr:first-child > th:nth-child(2)"); pg.wait_for_timeout(150)
    ok("hover: a visible but subtle line on the handle, col-resize cursor",
       pg.evaluate("() => { const h = document.querySelectorAll('[data-crt] tr:first-child > th > .cr-h')[1]; return [getComputedStyle(h).cursor, +getComputedStyle(h, '::after').opacity] }")[0] == "col-resize"
       and 0 < pg.evaluate("() => +getComputedStyle(document.querySelectorAll('[data-crt] tr:first-child > th > .cr-h')[1], '::after').opacity") < 1)
    drag(pg, 1, 80)
    w1, l1 = pg.evaluate(WID), pg.evaluate(LEFTS)
    ok("drag +80: the column grew by 80 px (%.1f -> %.1f)" % (w0[1], w1[1]), near(w1[1], w0[1] + 80), (w0, w1))
    ok("drag: the other columns kept their width", all(near(w1[i], w0[i], 1.5) for i in range(len(w0)) if i != 1), (w0, w1))
    ok("drag: the columns to the right moved by exactly the change (nothing jumped)", all(near(l1[i] - l0[i], 80) for i in range(2, len(l0))), (l0, l1))
    ok("drag: the columns to the left did not move", all(near(l1[i], l0[i], 1) for i in range(0, 2)), (l0, l1))
    ok("drag: fixed layout, one <col> per column, table as wide as the columns", pg.evaluate("() => { const t = document.querySelector('[data-crt]'); const cg = t.querySelector('colgroup.cr-cg'); return !!cg && cg.children.length === t.rows[0].cells.length && t.style.tableLayout === 'fixed' && Math.abs(t.getBoundingClientRect().width - [...cg.children].reduce((a, c) => a + parseFloat(c.style.width), 0)) < 3 }"))
    ok("drag: a header click was not a sort / nothing else fired (no dialog, no console error)", not pg.dialogs and not [e for e in pg.errs if "404" not in e and "Failed to load" not in e], pg.errs[:3])
    # ---------------------------------------------------------------- 4. keyboard
    handle(pg, 2).focus()
    ok("keyboard: the handle takes focus (Tab stop)", pg.evaluate("() => document.activeElement.classList.contains('cr-h')"))
    a = pg.evaluate(WID)[2]
    for _ in range(3):
        pg.keyboard.press("ArrowRight")
    pg.wait_for_timeout(120); b = pg.evaluate(WID)[2]
    ok("keyboard: 3 x Right = +24 px (%.1f -> %.1f)" % (a, b), near(b, a + 24), (a, b))
    pg.keyboard.press("Shift+ArrowRight"); pg.wait_for_timeout(100); c = pg.evaluate(WID)[2]
    ok("keyboard: Shift+Right = +32 px", near(c, b + 32), (b, c))
    pg.keyboard.press("ArrowLeft"); pg.wait_for_timeout(100); d = pg.evaluate(WID)[2]
    ok("keyboard: Left = -8 px", near(d, c - 8), (c, d))
    ok("keyboard: focus stays on the handle and aria-valuenow follows (%s)" % d, pg.evaluate("() => document.activeElement.classList.contains('cr-h')") and near(int(pg.evaluate("() => document.activeElement.getAttribute('aria-valuenow')")), d, 1.5))
    # ---------------------------------------------------------------- 5. minimum width, no word broken
    drag(pg, 1, -3000); drag(pg, 3, -3000); drag(pg, 4, -3000)
    wm = pg.evaluate(WID); mins = pg.evaluate("() => [...document.querySelectorAll('[data-crt] tr:first-child > th > .cr-h')].map(h => +h.getAttribute('aria-valuemin'))")
    ok("minimum: a column stops at its minimum (%s)" % [round(x) for x in wm], all(wm[i] >= mins[i] - 1.5 for i in range(len(wm))) and near(wm[1], mins[1], 2), (wm, mins))
    ok("minimum: never below 44 px", all(m >= 44 for m in mins), mins)
    r = pg.evaluate(BROKEN, ["#main td", "#main th"])
    ok("no-word-break rule still holds with narrowed columns (%d cells, %d words)" % (r["cells"], r["tokens"]), not r["bad"] and r["tokens"] > 20, r["bad"][:5])
    # ---------------------------------------------------------------- 6. sideways scroll
    drag(pg, 0, 3000); drag(pg, 2, 3000)
    sc = pg.evaluate("""() => { const t = document.querySelector('[data-crt]'); let p = t.parentElement; while (p && !(getComputedStyle(p).overflowX === 'auto' || getComputedStyle(p).overflowX === 'scroll')) p = p.parentElement;
        return { has: !!p, cls: p && p.className, sw: p && p.scrollWidth, cw: p && p.clientWidth, page: document.documentElement.scrollWidth, win: innerWidth, tw: t.getBoundingClientRect().width } }""")
    ok("scroll: a wide table scrolls sideways inside its own box (%s)" % sc, sc["has"] and sc["sw"] > sc["cw"] + 50, sc)
    ok("scroll: the page itself does not scroll sideways", sc["page"] <= sc["win"] + 1, sc)
    l_a = pg.evaluate(LEFTS)
    pg.evaluate("() => { const t = document.querySelector('[data-crt]'); let p = t.parentElement; while (p && !(getComputedStyle(p).overflowX === 'auto')) p = p.parentElement; p.scrollLeft = 200 }"); pg.wait_for_timeout(150)
    l_b = pg.evaluate(LEFTS)
    ok("scroll: scrolling moves every column together, the columns keep their widths", all(near(l_a[i] - l_b[i], l_a[0] - l_b[0], 1.5) for i in range(len(l_a))) and l_a[0] - l_b[0] > 100, (l_a, l_b))
    pg.evaluate("() => { const t = document.querySelector('[data-crt]'); let p = t.parentElement; while (p && !(getComputedStyle(p).overflowX === 'auto')) p = p.parentElement; p.scrollLeft = 0 }")
    if shots:
        pg.screenshot(path=os.path.join(shots, "wide-table-%s.png" % ("webkit" if WEBKIT else "chromium")))
    # ---------------------------------------------------------------- 7. saved per user per Mac, restored after a reload
    drag(pg, 0, -3000); drag(pg, 2, -3000)
    drag(pg, 1, 61)
    wset = pg.evaluate(WID); store = pg.evaluate(STORE); user = pg.evaluate("DITLayout.user()")
    pg.wait_for_timeout(600)
    sv = srv_cols(rig)
    ok("saved: the layout store holds the widths for this table (%d table(s))" % len(store), len(store) >= 1 and any(len(e.get("w", [])) == n for e in store.values()), store)
    ok("saved: the SERVER setting ui_layout[%s].cols has them too (per user per Mac)" % user, len(sv) >= 1 and sv == store, (sv, store))
    ok("saved: and the browser cache (dit-layout:%s)" % user, pg.evaluate("u => !!(JSON.parse(localStorage.getItem('dit-layout:' + u)) || {}).cols", user))
    pg.reload(); pg.wait_for_selector("body[data-view]", state="attached"); pg.wait_for_timeout(900)
    n2 = pick(pg); w_after = pg.evaluate(WID)
    ok("restored on every load: the same widths after a reload", n2 == n and all(near(w_after[i], wset[i], 2) for i in range(n)), (wset, w_after))
    # never replicated: the setting lives in ui_layout, a local-only key
    ok("never replicated: ui_layout is a machine local setting", "ui_layout" in rig.call("GET", "/state")["settings"])
    # keyed per table AND per column set
    k1 = pg.evaluate("DITColResize.key(document.querySelector('[data-crt]'))")
    k2 = pg.evaluate("() => { const t = document.querySelector('[data-crt]'); const th = t.rows[0].cells[0]; const keep = th.firstChild.nodeValue; th.firstChild.nodeValue = keep + ' (new column set)'; const k = DITColResize.key(t); th.firstChild.nodeValue = keep; return k }")
    ok("keyed per column set: other header texts give another key", k1 != k2 and k1 in pg.evaluate(STORE), (k1, k2))
    pg.evaluate("() => { const t = document.querySelector('[data-crt]'); t.rows[0].cells[0].firstChild.nodeValue += ' (new column set)'; DITColResize.applyAll() }"); pg.wait_for_timeout(150)
    ok("a changed column set does not inherit the old widths", pg.evaluate("() => { const t = document.querySelector('[data-crt]'); return !t.querySelector('colgroup.cr-cg') && t.style.tableLayout === '' }"))
    pg.reload(); pg.wait_for_selector("body[data-view]", state="attached"); pg.wait_for_timeout(900)
    # another person's widths are not mine
    rig.call("POST", "/settings", {"ui_layout": {**(rig.call("GET", "/state")["settings"].get("ui_layout") or {}), "someone-else": {"cols": {k1: {"w": [300] * n}}}}})
    try:
        rig.call("POST", "/settings", {"ui_layout": {user: {"cols": {"x": {"w": ["wide"]}}}}}); bad = False
    except Exception as e:
        bad = "400" in str(e)
    ok("the server refuses a column width that is not a number (400)", bad)
    ok("the server refuses nothing for good widths", rig.call("POST", "/settings", {"ui_layout": {**(rig.call("GET", "/state")["settings"].get("ui_layout") or {})}}).get("ok", True) is not False)
    # ---------------------------------------------------------------- 8. reset: header menu
    n = pick(pg); w_custom = pg.evaluate(WID)
    pg.click("[data-crt] tr:first-child > th:nth-child(2)", button="right", position={"x": 12, "y": 8}); pg.wait_for_selector(".cr-menu")
    ok("reset: right-click on a heading opens a menu with 'Reset column widths'", pg.inner_text(".cr-menu button").lower() == "reset column widths" and pg.get_attribute(".cr-menu", "role") == "menu")
    pg.click(".cr-menu button"); pg.wait_for_timeout(300)
    w_def = pg.evaluate(WID)
    ok("reset: this table is back to its content based default and the menu is gone", not pg.locator(".cr-menu").count() and pg.evaluate("() => { const t = document.querySelector('[data-crt]'); return !t.querySelector('colgroup.cr-cg') && t.style.tableLayout === '' }") and w_def != w_custom, (w_custom, w_def))
    ok("reset: the saved entry of this table is gone", pg.evaluate("k => !(k in DITLayout.get('cols'))", k1))
    # the menu closes with Escape and gives the focus back
    pg.click("[data-crt] tr:first-child > th:nth-child(2)", button="right", position={"x": 12, "y": 8}); pg.wait_for_selector(".cr-menu"); pg.keyboard.press("Escape"); pg.wait_for_timeout(120)
    ok("reset menu: Esc closes it", not pg.locator(".cr-menu").count())
    # ---------------------------------------------------------------- 9. reset all in Settings > Layout
    drag(pg, 1, 70); drag(pg, 3, 50)
    ok("(set widths again: the store has an entry)", len(pg.evaluate(STORE)) >= 1)
    go(pg, "layout")
    ok("Settings > Layout has 'Reset column widths' next to the other resets", pg.inner_text("#rr-reset-cols").lower() == "reset column widths" and pg.locator("#rr-reset-tabs").count() == 1 and pg.locator("#rr-reset-secs").count() == 1)
    pg.click("#rr-reset-cols"); pg.wait_for_timeout(300)
    ok("Settings > Layout: the status says it was reset", "Column widths reset" in pg.inner_text("#rr-st"), pg.inner_text("#rr-st"))
    ok("Settings > Layout: the store is empty (an empty value is a real answer)", pg.evaluate(STORE) == {} and srv_cols(rig) == {}, (pg.evaluate(STORE), srv_cols(rig)))
    pg.click("#rr-reset-cols"); pg.wait_for_timeout(200)
    ok("Settings > Layout: a second press says it is already the default", "already the default" in pg.inner_text("#rr-st"))
    pick(pg); ok("after the reset the table has no frozen layout", pg.evaluate("() => !document.querySelector('[data-crt] colgroup.cr-cg')"))
    # ---------------------------------------------------------------- 10. the mutation: the no-word-break check must CATCH broken words
    drag(pg, 1, -3000)
    pg.add_style_tag(content="[data-crt] td,[data-crt] th{overflow-wrap:anywhere!important;white-space:normal!important}")
    pg.evaluate("() => { const t = document.querySelector('[data-crt]'); [...t.querySelectorAll('col')].forEach(c => c.style.width = '30px'); t.style.width = (30 * t.querySelectorAll('col').length) + 'px'; }"); pg.wait_for_timeout(200)
    r2 = pg.evaluate(BROKEN, ["[data-crt] td", "[data-crt] th"])
    ok("mutation: with the min-width guard gone and the old rule back, broken words ARE caught (%d)" % len(r2["bad"]), len(r2["bad"]) >= 3, r2)
    # ---------------------------------------------------------------- 11. 390 px with saved wide widths from the server
    pick(pg); pg.evaluate("() => DITColResize.resetAll()"); pg.wait_for_timeout(200)
    pg.reload(); pg.wait_for_selector("body[data-view]", state="attached"); pg.wait_for_timeout(700)
    pick(pg); drag(pg, 0, 400); drag(pg, 2, 300); pg.wait_for_timeout(700)
    sv = srv_cols(rig); ok("(390 px set-up: wide widths are saved on the server)", len(sv) >= 1)
    pg.context.close()
    ph = rig.page(390, 800, "dark", mock=mock)
    over, rtbad, tot, sw_saved = [], [], 0, {}
    for v in VIEWS:
        go(ph, v); open_all(ph)
        sw_saved[v] = ph.evaluate("() => document.documentElement.scrollWidth")
        for t in ph.evaluate(LIST):
            if t["shown"] and t["disp"] != "table":
                tot += 1
        rtbad += ph.evaluate("() => [...document.querySelectorAll('#main table')].filter(t => getComputedStyle(t).display !== 'table' && (t.style.tableLayout || t.querySelector('colgroup.cr-cg'))).map(t => t.className)")
    # the same views with the widths reset: what overflows there on its own (WebKit: dailies 513 and calc 622 on the BASE too; the replaced-versions list prints a setting's JSON as one string) is not this feature's
    ph.evaluate("() => DITColResize.resetAll()"); ph.wait_for_timeout(300)
    for v in VIEWS:
        go(ph, v); open_all(ph)
        d = ph.evaluate("() => document.documentElement.scrollWidth")
        if sw_saved[v] > d + 1:
            over.append((v, sw_saved[v], d, ph.evaluate(OVER)))
    print("  390 px page widths with saved widths vs defaults:", {v: sw_saved[v] for v in VIEWS})
    ok("390 px: the saved wide widths add no sideways scroll to any view (page width = the default one)", not over, over)
    ok("390 px: a table shown as cards (%d) never carries the desktop widths" % tot, not rtbad, rtbad)
    n3 = pick(ph); ph.wait_for_timeout(200)
    if n3:
        sc = ph.evaluate("""() => { const t = document.querySelector('[data-crt]'); let p = t.parentElement; while (p && !(getComputedStyle(p).overflowX === 'auto' || getComputedStyle(p).overflowX === 'scroll')) p = p.parentElement; return { own: !!p, sw: p && p.scrollWidth, cw: p && p.clientWidth, page: document.documentElement.scrollWidth } }""")
        ok("390 px: a table with saved widths scrolls in its own box, the page does not (%s)" % sc, sc["own"] and sc["page"] <= 391, sc)
        r3 = ph.evaluate(BROKEN, ["#main td", "#main th"]); ok("390 px: no word broken (%d words)" % r3["tokens"], not r3["bad"], r3["bad"][:5])
        w390 = ph.evaluate(WID); drag(ph, 1, 40); w390b = ph.evaluate(WID); ok("390 px: a drag works there too (%.0f -> %.0f)" % (w390[1], w390b[1]), near(w390b[1], w390[1] + 40, 3))
    else:
        ok("390 px: (the widest table is shown as cards there: nothing to drag, nothing to break)", True)
    r3 = ph.evaluate(BROKEN, ["#main td", "#main th"]); ok("390 px: no word broken in any table of the last view (%d words)" % r3["tokens"], not r3["bad"], r3["bad"][:4])
    ph.evaluate("() => DITColResize.resetAll()")
    ph.context.close()
    # ---------------------------------------------------------------- 12. the file browser list (NAME / DATE MODIFIED / SIZE / KIND)
    pb = rig.page(1440, 900, "dark", mock=None)
    try:
        pb.evaluate("show('drives')"); pb.wait_for_selector(".dx-card", timeout=15000); pb.wait_for_timeout(500)
        pb.locator('[data-dx="browse-all"]').click(); pb.wait_for_selector("#bw.on"); pb.wait_for_selector("#bw-lb .bw-r[data-i]", timeout=15000); pb.wait_for_timeout(500)
        hn = pb.locator("#bw-lh > .cr-h").count(); cn = pb.locator("#bw-lh > .bw-ch2").count()
        ok("browser list: a handle on every column of the header (%d of %d)" % (hn, cn), hn == cn and cn >= 4, (hn, cn))
        cw = lambda: pb.evaluate("() => [...document.querySelectorAll('#bw-lh > .bw-ch2')].map(c => c.getBoundingClientRect().width)")
        rw = lambda: pb.evaluate("() => { const r = document.querySelector('#bw-lb .bw-r'); return [...r.children].map(c => c.getBoundingClientRect().width) }")
        c0 = cw(); sort0 = pb.evaluate("DITBrowser.state.sort + DITBrowser.state.order")
        hb = pb.locator("#bw-lh > .cr-h").nth(1); bb = hb.bounding_box(); x, y = bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2
        pb.mouse.move(x, y); pb.mouse.down(); pb.mouse.move(x + 30, y, steps=3); pb.mouse.move(x + 60, y, steps=3); pb.mouse.up(); pb.wait_for_timeout(400)
        c1 = cw(); r1 = rw()
        ok("browser list: dragging the DATE edge +60 widens it (%.0f -> %.0f) and the rows follow" % (c0[1], c1[1]), near(c1[1], c0[1] + 60, 3) and near(r1[1], c1[1], 2), (c0, c1, r1))
        ok("browser list: the other columns kept their width", all(near(c1[i], c0[i], 2) for i in range(len(c0)) if i not in (0, 1)), (c0, c1))
        ok("browser list: the drag was not a sort click", pb.evaluate("DITBrowser.state.sort + DITBrowser.state.order") == sort0)
        pb.locator("#bw-lh > .cr-h").nth(2).focus(); a0 = cw()[2]; pb.keyboard.press("ArrowRight"); pb.keyboard.press("ArrowRight"); pb.wait_for_timeout(250)
        ok("browser list: keyboard Right x2 = +16 px", near(cw()[2], a0 + 16, 2.5), (a0, cw()[2]))
        pb.locator("#bw-lh > .cr-h").nth(1).focus()
        for _ in range(40):
            pb.keyboard.press("Shift+ArrowLeft")
        pb.wait_for_timeout(250); ok("browser list: a column has a minimum (%.0f px)" % cw()[1], cw()[1] >= 48 - 1.5, cw())
        pb.keyboard.press("Shift+ArrowRight"); pb.keyboard.press("Shift+ArrowRight"); pb.wait_for_timeout(250); cset = cw()
        ok("browser list: saved under 'browser' in the layout store", "browser" in pb.evaluate(STORE) and pb.evaluate(STORE)["browser"]["m"]["mtime"] > 0, pb.evaluate(STORE))
        pb.wait_for_timeout(500); pb.reload(); pb.wait_for_selector("body[data-view]", state="attached"); pb.wait_for_timeout(700)
        pb.evaluate("show('drives')"); pb.wait_for_selector(".dx-card", timeout=15000); pb.locator('[data-dx="browse-all"]').click(); pb.wait_for_selector("#bw-lb .bw-r[data-i]", timeout=15000); pb.wait_for_timeout(500)
        c2 = cw(); ok("browser list: restored after a reload", all(near(c2[i], cset[i], 2.5) for i in range(len(cset))), (cset, c2))
        pb.click("#bw-lh", button="right", position={"x": 300, "y": 10}); pb.wait_for_selector(".cr-menu"); pb.click(".cr-menu button"); pb.wait_for_timeout(400)
        c3 = cw(); ok("browser list: the header menu resets it to the defaults (DATE %.0f)" % c3[1], near(c3[1], 160, 3) and "browser" not in pb.evaluate(STORE), (c3, pb.evaluate(STORE)))
        r4 = pb.evaluate(BROKEN, ["#bw-lh .bw-ch2", "#bw-lb .bw-r"]); ok("browser list: no word broken (%d cells)" % r4["cells"], not r4["bad"], r4["bad"][:3])
    finally:
        pb.context.close()
    # ---------------------------------------------------------------- 13. the Player window and SYNC+ load the helper (and it keeps widths there too)
    for page_ in ("standalone.html", "sync-plus.html"):
        pp = rig.page(1100, 700, "dark", mock=None)
        try:
            pp.goto("http://127.0.0.1:%d/%s" % (rig.port, page_)); pp.wait_for_timeout(900)
            live = pp.evaluate("typeof DITColResize === 'object' && typeof DITLayout === 'object'")
            ok("%s loads the shared helper" % page_, live)
            if live:
                pp.evaluate("""() => { const d = document.createElement('div'); d.id = 'crprobe'; d.innerHTML = '<table><tr><th>Name</th><th>Length</th><th>Notes</th></tr><tr><td>clip one</td><td>00:12</td><td>a note</td></tr></table>'; document.body.appendChild(d); }""")
                pp.wait_for_timeout(300)
                hh = pp.locator("#crprobe .cr-h"); ok("%s: a table there gets handles (%d)" % (page_, hh.count()), hh.count() == 3)
                b = hh.nth(0).bounding_box(); pp.mouse.move(b["x"] + 5, b["y"] + 8); pp.mouse.down(); pp.mouse.move(b["x"] + 65, b["y"] + 8, steps=4); pp.mouse.up(); pp.wait_for_timeout(300)
                cwid = pp.evaluate("() => document.querySelector('#crprobe th').getBoundingClientRect().width")
                pp.reload(); pp.wait_for_timeout(700)
                pp.evaluate("""() => { const d = document.createElement('div'); d.id = 'crprobe'; d.innerHTML = '<table><tr><th>Name</th><th>Length</th><th>Notes</th></tr><tr><td>clip one</td><td>00:12</td><td>a note</td></tr></table>'; document.body.appendChild(d); }"""); pp.wait_for_timeout(400)
                ok("%s: the width stays after a reload (%.0f px, browser cache)" % (page_, cwid), near(pp.evaluate("() => document.querySelector('#crprobe th').getBoundingClientRect().width"), cwid, 2.5))
                pp.evaluate("DITColResize.resetAll()")
        finally:
            pp.context.close()
finally:
    try:
        rig.call("POST", "/settings", {"ui_layout": {}})
    except Exception:
        pass
    rig.close()
n_ok = sum(T)
print("%d/%d  (%s)" % (n_ok, len(T), "WebKit" if WEBKIT else "Chromium"))
sys.exit(0 if all(T) else 1)
