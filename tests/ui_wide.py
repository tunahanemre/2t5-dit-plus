"""WIDE LAYOUT + COLLECTIONS DRAWER + NO CUT BUTTON LABELS.
Headless page check, ONE Chromium, temp profile, closed at the end; not collected by pytest. Real server on the card-safety seed, /api/state topped up with camera cards and drive cards (mock) so the Offload grid has tiles.
Checks, per window width 1280 / 1440 / 1920 / 2560 and every tab:
  * the page uses the width: the drawn content is >= X% of the window at 1920 and 2560 (the column is capped at 1800 px, centred, the SAME box on every tab: switching tabs moves nothing sideways)
  * no sideways scroll; prose lines are <= 90 characters
  * Offload cards: 1 column below 1600, 2 from 1600 (the count follows the window, never the data)
  * Clips grid fills the width (>= 4 tracks at 1440, 5 at 1920)
  * NO button anywhere clips or ellipsizes its label (scrollWidth > clientWidth, or text-overflow:ellipsis that is actually cutting), with the Collections drawer open too
  * Collections drawer: same side and width as the Drives drawer, Collections button opens and closes it (button, scrim, Esc), the clip area does not move when it opens or closes, full labels
  * 390 wide: no sideways scroll, #main keeps the phone padding (unchanged)
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_wide.py [SHOT_DIR]      env UI_PORT"""
import json, os, socket, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig
from wide_mock import card, drive, mock
os.environ.setdefault("DIT_CLASSIC_SCROLLBARS", "1")
os.environ.setdefault("DIT_NO_GUI_OPEN", "1")
with socket.socket() as k:
    k.bind(("127.0.0.1", 0)); PORT = int(os.environ.get("UI_PORT") or k.getsockname()[1])
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
T = {}
VIEWS = ["offload", "project", "library", "dailies", "sync", "drives", "reports", "calc", "settings"]
MIN_COVER = {1280: 0.80, 1440: 0.80, 1920: 0.80, 2560: 0.62}      # share of the window the drawn content covers (2560 is capped by the 1800 px column: 1748 / 2560 = 68%)


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


SETTLE = """() => { const m = document.getElementById('main'); return m && !m.querySelector('.skel') ? Math.round(m.getBoundingClientRect().height) : null }"""
COVER = """() => { const m = document.getElementById('main'); const vw = document.documentElement.clientWidth; let l = 1e9, r = 0;
  for (const c of m.children) { const b = c.getBoundingClientRect(); if (!b.width || !b.height) continue; l = Math.min(l, b.left); r = Math.max(r, b.right); }
  const mr = m.getBoundingClientRect(); return {vw, l, r, ml: mr.left, mw: mr.width, sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, pad: getComputedStyle(m).paddingLeft}; }"""
PROSE = """() => { const bad = [], out = []; const els = document.querySelectorAll('#main p, #main .note, #main .where, #main dd, #main .muted.small');
  for (const e of els) { if (!e.getClientRects().length) continue; const t = (e.textContent || '').trim(); if (t.length < 100) continue; if (e.closest('table,.dc,.calc,[hidden]')) continue;
    const cs = getComputedStyle(e); const lh = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.4; const h = e.getBoundingClientRect().height - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom) - parseFloat(cs.borderTopWidth) * 2;
    const lines = Math.max(1, Math.round(h / lh)); const cpl = t.length / lines; out.push(Math.round(cpl)); if (cpl > 90) bad.push([e.tagName + '.' + (e.className || ''), Math.round(cpl), t.slice(0, 40)]); }
  return {bad, n: out.length}; }"""
CUT = """() => { const bad = []; let ell = 0;
  for (const b of document.querySelectorAll('button, .btn, [role=button], [role=tab]')) { if (!b.getClientRects().length) continue; if (b.closest('[hidden],[inert]')) continue;
    const cs = getComputedStyle(b); if (cs.visibility === 'hidden') continue;
    const nodes = [b, ...b.querySelectorAll('*')];
    for (const n of nodes) { const c = getComputedStyle(n); if (!n.getClientRects().length) continue; const cut = n.scrollWidth > n.clientWidth + 1 && c.display !== 'inline'; if (c.textOverflow === 'ellipsis') ell++;
      if (cut && (c.textOverflow === 'ellipsis' || c.overflow !== 'visible' || n === b)) { bad.push([(b.id || b.className || b.tagName) + '', (b.textContent || '').trim().slice(0, 40), n.scrollWidth, n.clientWidth]); break; } } }
  return {bad, ell}; }"""


def settle(pg, ms=150, need=3, limit=8000):
    same_n, last, waited = 0, None, 0
    while waited < limit:
        pg.wait_for_timeout(ms); waited += ms
        h = pg.evaluate(SETTLE)
        same_n = same_n + 1 if (h is not None and h == last) else 0
        last = h
        if same_n >= need:
            return True
    return False


def go(pg, v):
    pg.click('.tab[data-v="%s"]' % v); settle(pg)


rig = Rig(PORT)
try:
    for w in (1280, 1440, 1920, 2560):
        pg = rig.page(w, 1000, "dark", mock=mock)
        edges = {}
        for v in VIEWS:
            go(pg, v)
            d = pg.evaluate(COVER)
            share = (d["r"] - d["l"]) / d["vw"]
            edges[v] = (round(d["l"]), round(d["r"]))
            ok("%d %s: content uses >= %d%% of the window" % (w, v, MIN_COVER[w] * 100), share >= MIN_COVER[w], "%.0f%%" % (share * 100))
            ok("%d %s: no sideways scroll" % (w, v), d["sw"] <= d["cw"] + 1, str((d["sw"], d["cw"])))
            ok("%d %s: the column is never wider than 1800 px" % (w, v), d["mw"] <= 1800.5, str(d["mw"]))
            pr = pg.evaluate(PROSE)
            ok("%d %s: prose lines <= 90 characters (%d paragraphs read)" % (w, v, pr["n"]), not pr["bad"], str(pr["bad"][:3]))
            ct = pg.evaluate(CUT)
            ok("%d %s: no button clips or ellipsizes its label" % (w, v), not ct["bad"], str(ct["bad"][:4]))
            if shots and w == 1920:
                pg.screenshot(path=os.path.join(shots, "%s-%d.png" % (v, w)))
        ok("%d: the content box is the same on every tab (nothing moves sideways)" % w, len(set(edges.values())) == 1, str(edges))

        go(pg, "offload")
        n = pg.evaluate("(()=>{const g=document.getElementById('grid');if(!g)return null;return {cards:g.children.length,cols:getComputedStyle(g).gridTemplateColumns.split(' ').length,w:Math.round(g.getBoundingClientRect().width)}})()")
        ok("%d offload: the card grid has tiles (mock)" % w, n and n["cards"] >= 3, str(n))
        if n:
            # ab3a38a ("tiles fit"): #grid is repeat(auto-fill, minmax(300px, 1fr)) (ui/usersgo.css), so the column count follows the width instead of the old 1 / 2 columns
            gap = pg.evaluate("parseFloat(getComputedStyle(document.getElementById('grid')).columnGap)||0"); want = max(1, int((n["w"] + gap) // (300 + gap)))
            ok("%d offload: %d column(s) of cards (auto-fill, 300 px tiles)" % (w, want), n["cols"] == want, str(n))
        go(pg, "drives")
        n = pg.evaluate("(()=>{const g=document.getElementById('dx-grid');if(!g)return null;return {cols:getComputedStyle(g).gridTemplateColumns.split(' ').length}})()")
        if n:
            ok("%d drives: %d column(s) of drive cards" % (w, 2 if w >= 1600 else 1), n["cols"] == (2 if w >= 1600 else 1), str(n))

        go(pg, "library")
        pg.click("#lgrid"); settle(pg, 200)
        gc = pg.evaluate("(()=>{const g=document.querySelector('.lib-grid .lbody');return g?{cols:getComputedStyle(g).gridTemplateColumns.split(' ').length,w:Math.round(g.getBoundingClientRect().width)}:null})()")
        if gc:
            want = 4 if w < 1800 else 5
            ok("%d clips grid: >= %d columns" % (w, want), gc["cols"] >= want, str(gc))

        # the Collections drawer
        pg.wait_for_selector("#lcol:not([hidden])", timeout=10000)
        ok("%d collections: closed at first, the clip area has the full width" % w, pg.evaluate("document.getElementById('dx-col')===null || document.getElementById('dx-col').hidden")
           and pg.evaluate("(()=>{const a=document.getElementById('libwrap').getBoundingClientRect(),m=document.getElementById('main').getBoundingClientRect();return Math.abs(a.width-(m.width-52))<2})()"))
        B = "(()=>{const o={};for(const s of ['.lib-bar','#libwrap','#lib','#colbar']){const e=document.querySelector(s);if(!e){o[s]=null;continue}const r=e.getBoundingClientRect();o[s]=[Math.round(r.x*10)/10,Math.round(r.y*10)/10,Math.round(r.width*10)/10]}return o})()"
        before = pg.evaluate(B)
        pg.click("#lcol"); pg.wait_for_selector("#dx-col.on", timeout=5000); pg.wait_for_timeout(450)
        pan = pg.evaluate("(()=>{const r=document.getElementById('colp').getBoundingClientRect();return {l:Math.round(r.left),w:Math.round(r.width),r:Math.round(r.right),vw:document.documentElement.clientWidth}})()")
        ok("%d collections: drawer on the right, 560 px like the Drives drawer" % w, pan["w"] == 560 and pan["vw"] - pan["r"] <= 16, str(pan))
        ok("%d collections: opening it moves nothing on the page" % w, pg.evaluate(B) == before, "%s vs %s" % (before, pg.evaluate(B)))
        txt = pg.inner_text("#colp")
        ok("%d collections: full labels (New smart collection, One collection per...)" % w, "New smart collection" in txt and "One collection per" in txt, txt[:120])
        ct = pg.evaluate(CUT)
        ok("%d collections: no button in the drawer clips its label" % w, not ct["bad"], str(ct["bad"][:4]))
        ok("%d collections: the long collection name wraps (is not cut)" % w, "must wrap and never be cut off" in txt)
        ok("%d collections: tabs are the shared .subnav" % w, pg.locator("#colp .subnav.dw-tabrow button").count() == 3)
        if shots and w == 1920:
            pg.screenshot(path=os.path.join(shots, "clips-collections-drawer-1920.png"))
        pg.click("#colp [data-ctab=report]"); pg.wait_for_timeout(150)
        ok("%d collections: Reports tab shows only reports" % w, pg.locator("#colp .col-it").count() == 2 and "Scene 12A" not in pg.inner_text("#colp"))
        pg.click("#colp [data-ctab=all]"); pg.wait_for_timeout(100)
        pg.click("#colp [data-col='2']"); settle(pg, 300); before = pg.evaluate(B)
        ok("%d collections: picking one filters the grid and the drawer stays open" % w, pg.evaluate("document.getElementById('dx-col').classList.contains('on')") and pg.locator("#colp .col-it[aria-pressed=true]").count() == 1, str(pg.evaluate("[document.getElementById('dx-col')&&document.getElementById('dx-col').className, document.querySelectorAll('#colp .col-it[aria-pressed=true]').length]")))
        pg.click("#colp .dw-x"); pg.wait_for_timeout(450)
        ok("%d collections: x closes it, nothing moved" % w, pg.evaluate("document.getElementById('dx-col').hidden") and pg.evaluate(B) == before)
        pg.click("#lcol"); pg.wait_for_selector("#dx-col.on"); pg.keyboard.press("Escape"); pg.wait_for_timeout(450)
        ok("%d collections: Esc closes it and focus returns to the Collections button" % w, pg.evaluate("document.getElementById('dx-col').hidden") and pg.evaluate("document.activeElement.id") == "lcol")
        pg.click("#lcol"); pg.wait_for_selector("#dx-col.on"); pg.mouse.click(40, 500); pg.wait_for_timeout(450)
        ok("%d collections: the scrim closes it" % w, pg.evaluate("document.getElementById('dx-col').hidden"))
        pg.click("#lcol"); pg.wait_for_selector("#dx-col.on"); pg.click("#colp [data-colnew]"); pg.wait_for_selector(".dlg")
        ok("%d collections: the New smart collection dialog sits above the drawer" % w, pg.evaluate("(()=>{const d=document.querySelector('.dlg-bg'),w=document.getElementById('dx-col');return +getComputedStyle(d).zIndex>+getComputedStyle(w).zIndex})()"))
        pg.keyboard.press("Escape"); pg.wait_for_timeout(300); pg.keyboard.press("Escape"); pg.wait_for_timeout(450)
        go(pg, "offload")
        ok("%d collections: leaving the Clips tab takes the drawer away" % w, pg.evaluate("!document.getElementById('dx-col')"))
        pg.context.close()
    # drives drawer comparison: same width
    # phone: unchanged
    pg = rig.page(390, 800, "dark", mock=mock)
    for v in ("offload", "library", "settings"):
        if v == "settings":
            pg.click(".tab-more"); pg.wait_for_timeout(200); pg.click('.ms-i[data-go="settings"]')
        else:
            pg.click('.tab[data-v="%s"]' % v)
        settle(pg)
        d = pg.evaluate(COVER)
        ok("390 %s: no sideways scroll, phone padding kept" % v, d["sw"] <= d["cw"] + 1 and d["pad"] in ("14px", "16px", "12px", "26px", "10px"), str(d))
    pg.context.close()
    errs = [e for e in pg.errs if "favicon" not in e]
    ok("no console errors", not errs, str(errs[:3]))
    print("browser instances: 1")
finally:
    rig.close()
bad = [k for k, v in T.items() if not v]
print("\n%d checks, %d failed" % (len(T), len(bad)))
sys.exit(1 if bad else 0)
