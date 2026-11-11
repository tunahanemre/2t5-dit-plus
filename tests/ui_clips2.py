"""Headless page check for Clips UI round 2 (branch feature/ui2-clips): ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest.
The REAL server and UI run in a private data folder (sandbox port 2710); the library, the collections API and the NLE icons API are MOCKED on the page (tests/clips2_mock.py) until
feature/ui2-api lands. Checks (numbers are printed at the end): the short grid card (one-line middle-cut name, solid-accent Play/Details/Edit sharing the card width, one status line,
flag + stars on the picture, equal card heights), sound cards option A and option B (folded / open, no waveform in B, same size as a video card when open), the selection bar + right
drawer (no height change, nothing moves), Details / Edit in the drawer (neighbours never move), collections (report, smart, one per..., new smart, delete + Undo, filter, play/export
buttons), NLE icons with glyph fallback, NO JUMPS (element boxes before/after hover, focus, a poll, selection, drawer, expand), look A (radius 0, no one-sided edge), contrast,
no native dialog, no console error, 390 px without horizontal scroll. Screenshots (dark + light, 1440 + 390) go to SHOT_DIR.
usage: DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1 PATH=/opt/homebrew/bin:$PATH ~/.pyenv/shims/python3 tests/ui_clips2.py SHOT_DIR"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clips2_rig import Rig

SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
if SHOTS:
    os.makedirs(SHOTS, exist_ok=True)
R = {"pass": 0, "fail": []}
CUR = {"w": 1440, "t": "dark"}


def ck(name, cond, info=""):
    if cond:
        R["pass"] += 1
    else:
        R["fail"].append("%s %s" % (name, info)); print("FAIL", name, info)


def shot(pg, name, full=False):
    if SHOTS:
        pg.evaluate("(() => { const u = document.getElementById('undo'), t = document.getElementById('toast'); if (u) u.hidden = true; if (t) t.classList.remove('on'); })()")
        pg.screenshot(path=os.path.join(SHOTS, "%s-%s-%d.png" % (name, CUR["t"], CUR["w"])), full_page=full)


SNAP = """(sel) => { const out = {}; document.querySelectorAll(sel).forEach((e, i) => { if (e.matches('.ph, .pbar *')) return; const k = (e.closest('[data-k]') ? e.closest('[data-k]').dataset.k : '') + '|' + e.tagName + '.' + String(e.className).split(' ').slice(0, 2).join('.') + '|' + i;
  const r = e.getBoundingClientRect(); out[k] = [Math.round(r.left * 10) / 10, Math.round((r.top + window.scrollY) * 10) / 10, Math.round(r.width * 10) / 10, Math.round(r.height * 10) / 10]; }); return out; }"""


def snap(pg, sel):
    return pg.evaluate(SNAP, sel)


def moved(a, b, tol=0.6):
    """keys present in both whose box differs"""
    return [k for k in a if k in b and any(abs(a[k][i] - b[k][i]) > tol for i in range(4))]


def rect(pg, sel, i=0):
    return pg.evaluate("([s,i]) => { const e = document.querySelectorAll(s)[i]; if (!e) return null; const r = e.getBoundingClientRect(); return {l:r.left,t:r.top+scrollY,w:r.width,h:r.height,r:r.right,b:r.bottom+scrollY}; }", [sel, i])


def lum(rgb):
    c = [v / 255 for v in rgb]; c = [v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4 for v in c]; return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]


def contrast(a, b):
    la, lb = lum(a), lum(b); return (max(la, lb) + .05) / (min(la, lb) + .05)


def parse(c):
    import re
    m = re.findall(r"[\d.]+", c); return [float(x) for x in m[:3]]


def style(pg, sel, props, i=0):
    return pg.evaluate("([s,p,i]) => { const e = document.querySelectorAll(s)[i]; if (!e) return null; const cs = getComputedStyle(e); const o = {}; p.forEach(k => o[k] = cs[k]); return o; }", [sel, props, i])


def opencol(pg):
    """The Collections DRAWER: closed at first; the Collections button opens it. Opens it when it is not open."""
    if not pg.evaluate("!!document.querySelector('#dx-col.on')"):
        pg.click("#lcol"); pg.wait_for_selector("#dx-col.on"); pg.wait_for_timeout(350)


def closecol(pg):
    if pg.evaluate("!!document.querySelector('#dx-col.on')"):
        pg.click("#colp .dw-x"); pg.wait_for_timeout(450)


def colclick(pg, sel, **kw):
    opencol(pg); pg.click(sel, **kw)


def barclick(pg, sel):
    closecol(pg); pg.click(sel)


def ct(pg):
    opencol(pg); return pg.inner_text("#colp")


def ncol(pg):
    opencol(pg); return pg.locator("#colp .col-it").count()


def settle(pg, ms=450):
    pg.wait_for_timeout(ms)


def call_log(r, path):
    return [c for c in r.mock.calls if c[1] == path]


def open_clips(r, pg):
    closecol(pg); r.open_clips(pg); pg.wait_for_selector(".cc", timeout=10000); settle(pg, 900)


def look_a(pg, root_sel):
    return pg.evaluate("""(root) => { const bad = []; document.querySelectorAll(root + ', ' + root + ' *').forEach(e => { const cs = getComputedStyle(e);
      if (e.offsetParent === null && cs.position !== 'fixed') return;
      const rad = ['borderTopLeftRadius','borderTopRightRadius','borderBottomLeftRadius','borderBottomRightRadius'].some(k => parseFloat(cs[k]) > 0);
      if (rad && !e.matches('input[type=checkbox],input[type=radio],img.nle-ic')) bad.push('radius ' + e.tagName + '.' + e.className);
      const l = parseFloat(cs.borderLeftWidth), t = parseFloat(cs.borderTopWidth), rr = parseFloat(cs.borderRightWidth), b = parseFloat(cs.borderBottomWidth);
      if (l > 0 && t === 0 && rr === 0 && b === 0 && !e.matches('.sd,.colp')) bad.push('left edge ' + e.tagName + '.' + e.className); }); return bad.slice(0, 8); }""", root_sel)


def run_checks_desktop(r, pg):
    M = r.mock
    # ---------------------------------------------------------------- 1. the short card
    cards = pg.locator(".cc"); n = cards.count()
    ck("17 cards (12 video + 5 sound)", n == 17, str(n))
    hs = pg.evaluate("[...new Set([...document.querySelectorAll('.cc:not(.cs)')].map(e => Math.round(e.getBoundingClientRect().height * 10) / 10))]")
    ws = pg.evaluate("[...new Set([...document.querySelectorAll('.cc:not(.cs)')].map(e => Math.round(e.getBoundingClientRect().width * 10) / 10))]")
    ck("all video cards and unlinked sound cards the same height", len(hs) == 1, str(hs)); ck("all cards the same width", len(ws) == 1, str(ws))
    nm = style(pg, ".cc-nt", ["fontWeight", "whiteSpace", "fontFamily", "fontSize"])
    ck("name: regular weight, mono, no wrap", nm["fontWeight"] in ("400", "normal") and nm["whiteSpace"] == "nowrap" and "mono" in nm["fontFamily"].lower(), str(nm))
    ck("name font 12px or smaller", float(nm["fontSize"][:-2]) <= 12.0, nm["fontSize"])
    one = pg.evaluate("[...document.querySelectorAll('.cc .cc-nt')].every(e => e.getBoundingClientRect().height <= 18)")
    ck("every name on ONE line", one)
    long_i = pg.evaluate("[...document.querySelectorAll('.cc.vid')].findIndex(e => e.dataset.k.endsWith('proxy_v02_final.mxf'))")
    cut = pg.evaluate("(i) => { const c = document.querySelectorAll('.cc.vid')[i]; const a = c.querySelector('.cc-n1'), b = c.querySelector('.cc-n2'), btn = c.querySelector('.cc-nb'); const br = btn.getBoundingClientRect(), bb = b.getBoundingClientRect();"
                      " return {cut: a.scrollWidth > a.clientWidth + 1, tail: b.textContent, tailIn: bb.right <= br.right + 1 && bb.left >= br.left, head: a.textContent.slice(0, 10), ell: getComputedStyle(a).textOverflow}; }", long_i)
    ck("long name cut in the MIDDLE: start kept, extension visible", cut["cut"] and cut["tail"].endswith(".mxf") and cut["tailIn"] and cut["ell"] == "ellipsis" and cut["head"] == "DW0002C002", str(cut))
    short = pg.evaluate("() => { const c = [...document.querySelectorAll('.cc')].find(e => e.dataset.k.endsWith('C0184.MP4')); const a = c.querySelector('.cc-n1'); return a.scrollWidth <= a.clientWidth + 1 && c.querySelector('.cc-nt').textContent === 'C0184.MP4'; }")
    ck("a short name is not cut", short)
    full = pg.evaluate("() => { const b = document.querySelector('.cc-nb'); return [b.title, b.getAttribute('aria-label'), b.querySelector('.cc-nt').getAttribute('aria-hidden')]; }")
    ck("full name on hover and for a screen reader", full[0] == "DW0001C021_251020_132307_a1I7H.mxf" and full[1].startswith("DW0001C021_251020_132307_a1I7H.mxf") and full[2] == "true", str(full))
    # buttons: share the width, same look as the CLIPS subnav button
    bt = pg.evaluate("""() => { const out = []; document.querySelectorAll('.cc').forEach(c => { const b = [...c.querySelectorAll('.cbtn')], cr = c.getBoundingClientRect(), r = b.map(x => x.getBoundingClientRect());
      out.push({n: b.length, txt: b.map(x => x.textContent).join('/'), eq: Math.max(...r.map(x => x.width)) - Math.min(...r.map(x => x.width)) < 1.01, hs: new Set(r.map(x => Math.round(x.height))).size, span: (r[r.length-1].right - r[0].left), cw: cr.width}); }); return out; }""")
    ck("every card: Play / Details / Edit, three equal boxes, same height", all(x["n"] == 3 and x["txt"] == "Play/Details/Edit" and x["eq"] and x["hs"] == 1 for x in bt), str(bt[:2]))
    ck("the three boxes share the card width (edge to edge minus the card padding)", all(abs(x["cw"] - 2 - 16 - x["span"]) < 2.2 for x in bt), str([(x["cw"], x["span"]) for x in bt[:2]]))
    cb = style(pg, ".cbtn", ["backgroundColor", "color", "fontWeight", "textTransform", "borderRadius", "fontFamily"]); ref = style(pg, "#lkind [aria-pressed=true]", ["backgroundColor", "color", "fontWeight", "textTransform", "borderRadius"])
    ck("buttons = the selected CLIPS button look: solid accent fill, dark bold uppercase mono, square", cb["backgroundColor"] == ref["backgroundColor"] and cb["color"] == ref["color"] and int(cb["fontWeight"]) >= 700 and cb["textTransform"] == "uppercase" and cb["borderRadius"] == "0px" and "mono" in cb["fontFamily"].lower(), str((cb, ref)))
    ck("button text contrast >= 4.5", contrast(parse(cb["backgroundColor"]), parse(cb["color"])) >= 4.5, str(cb))
    b0 = rect(pg, ".cbtn", 1); pg.hover(".cc.vid >> nth=0 >> .cbtn >> nth=1"); settle(pg, 150); hv = style(pg, ".lbody .cc.vid .cbtn", ["backgroundColor"], 1); b1 = rect(pg, ".cbtn", 1)
    ck("hover: slightly lighter fill, same size", hv["backgroundColor"] != cb["backgroundColor"] and all(abs(b0[k] - b1[k]) < .1 for k in "lwh"), str((hv, b0, b1)))
    pg.mouse.move(5, 5)
    # status line
    st = pg.evaluate("() => Object.fromEntries([...document.querySelectorAll('.cc')].map(c => [c.dataset.k.split('/').pop(), c.querySelector('.cc-stt').textContent]))")
    ck("status: Synced · <sound> <confidence>", st["DW0001C021_251020_132307_a1I7H.mxf"] == "Synced · S01_T012.WAV 95%", st["DW0001C021_251020_132307_a1I7H.mxf"])
    ck("status: Camera audio only", st["DW0001C023_251020_133522_c5N2P.mxf"] == "Camera audio only"); ck("status: No sound", st["DW0001C024_251020_134107_d7Q4R.mxf"] == "No sound")
    ck("status: drift is said", st["DW0001C025_251020_140233_e9S6T.mxf"].startswith("Check drift"), st["DW0001C025_251020_140233_e9S6T.mxf"])
    ck("status line of a sound card names its video", st["S01_T012.WAV"].startswith("Synced · DW0001C021"), st["S01_T012.WAV"]); ck("unmatched sound", st["260226_0042.WAV"] == "Not linked to a video")
    lines = pg.evaluate("[...new Set([...document.querySelectorAll('.cc-st')].map(e => e.getBoundingClientRect().height))]"); ck("one status line: one height", lines == [26], str(lines))
    ab = pg.evaluate("() => { const c = document.querySelector('.cc'); return [...c.querySelectorAll('.cc-ab b')].map(b => b.textContent + (b.classList.contains('ok') ? '+' : '-')); }"); ck("A/B verified as small labels on the status line", ab == ["A+", "B+"], str(ab))
    ck("pending copy B shows as not verified", pg.evaluate("[...document.querySelectorAll('.cc')].find(c => c.dataset.k.endsWith('A007_C043_1108AB_002.mov')).querySelector('.cc-ab b:nth-child(2)').classList.contains('wr')"))
    # flag + stars ON the picture
    on = pg.evaluate("""() => { const c = document.querySelector('.cc'), th = c.querySelector('.cc-th').getBoundingClientRect(), f = c.querySelector('.cc-flag').getBoundingClientRect(), s = c.querySelector('.cc-stars').getBoundingClientRect(), x = c.querySelector('.cc-sel').getBoundingClientRect();
      const inside = (r) => r.left >= th.left - .5 && r.right <= th.right + .5 && r.top >= th.top - .5 && r.bottom <= th.bottom + .5; return {flag: inside(f), stars: inside(s), sel: inside(x), flagRight: th.right - f.right < 12, starsBottom: th.bottom - s.bottom < 6, boxed: getComputedStyle(c.querySelector('.cc-stars')).borderTopWidth}; }""")
    ck("flag (top right), stars (bottom) and the select box are ON the thumbnail", on["flag"] and on["stars"] and on["sel"] and on["flagRight"] and on["starsBottom"], str(on)); ck("stars have no outer box", on["boxed"] == "0px")
    ck("flagged clip: flag pressed + filled", pg.evaluate("document.querySelector('.cc .cc-flag').getAttribute('aria-pressed')") == "true" and style(pg, ".cc .cc-flag svg", ["fill"])["fill"] != "none")
    ck("4 filled stars on a 4-star clip", pg.evaluate("document.querySelectorAll('.cc.vid')[0].querySelectorAll('.cc-stars [aria-pressed=true]').length") == 4)
    k3 = "A001" ; c3 = ".cc[data-k$='DW0001C023_251020_133522_c5N2P.mxf']"
    pg.click(c3 + " [data-rate='5']"); settle(pg, 400)
    fc = [c for c in call_log(r, "/clip/fields") if "rating" in c[2]["fields"]]
    ck("star click saves the rating through /clip/fields", fc and fc[-1][2]["fields"]["rating"] == 5, str(fc[-1:] if fc else ""))
    ck("5 stars filled, focus stays on the pressed star", pg.evaluate("(s) => document.querySelectorAll(s + ' .cc-stars [aria-pressed=true]').length", c3) == 5 and pg.evaluate("document.activeElement.dataset.rate") == "5")
    pg.click(c3 + " [data-rate='5']"); settle(pg, 300); ck("same star again clears the rating", pg.evaluate("(s) => document.querySelectorAll(s + ' .cc-stars [aria-pressed=true]').length", c3) == 0)
    pg.click(c3 + " [data-rate='2']"); settle(pg, 300)
    pg.click(c3 + " .cc-flag"); settle(pg, 400); ck("flag click flags it", pg.evaluate("(s) => document.querySelector(s + ' .cc-flag').getAttribute('aria-pressed')", c3) == "true")
    pg.click(c3 + " .cc-flag"); settle(pg, 300)
    # sound A
    un = ".cc[data-k$='260226_0042.WAV']"
    sa = pg.evaluate("(s) => { const c = document.querySelector(s); return {wave: !!c.querySelector('.cc-th img'), inTh: c.querySelector('.cc-th').getBoundingClientRect().height, v: document.querySelector('.cc.vid .cc-th').getBoundingClientRect().height, h: c.getBoundingClientRect().height, vh: document.querySelector('.cc.vid').getBoundingClientRect().height, scn: c.querySelector('[data-scn]').textContent, st: c.querySelector('.cc-stt').textContent, tucked: !!c.closest('.cc-stack')}; }", un)
    ck("unlinked sound: own card, same size as a video card, waveform in the picture box, never tucked under a video", sa["wave"] and abs(sa["inTh"] - sa["v"]) < .6 and abs(sa["h"] - sa["vh"]) < .6 and not sa["tucked"], str(sa))
    ck("unlinked sound: own scene / take from the recorder file (iXML)", sa["scn"] == "Scene 12C · Take 2", sa["scn"]); ck("unlinked sound: status 'Not linked to a video'", sa["st"] == "Not linked to a video", sa["st"])
    pg.locator(un).screenshot(path=os.path.join(SHOTS, "sound-unlinked-dark-1440.png")) if SHOTS else None
    pg.click(un + " .cbtn[data-play='mix']"); settle(pg, 500); ck("sound card Play opens the player bar on the card", pg.locator(un + " .cl-play .pbar").count() == 1)
    (pg.click(un + " .cl-play [data-pp]", timeout=3000), settle(pg, 200)) if pg.locator(un + " .cl-play [data-pp]").count() else None
    r.mock.snds[4]["sound"]["ixml"] = {}; pg.fill("#lq", "x"); settle(pg, 700); pg.fill("#lq", ""); settle(pg, 900)
    ck("unlinked sound with no scene in the file says No scene", pg.inner_text(un + " [data-scn]").strip().lower() == "no scene", pg.inner_text(un + " [data-scn]"))
    r.mock.snds[4]["sound"]["ixml"] = {"scene": "12C", "take": "2"}; pg.fill("#lq", "x"); settle(pg, 700); pg.fill("#lq", ""); settle(pg, 900)

    # ---------------------------------------------------------------- 2. no jumps
    sel = ".cc, .cc *, .lib-bar, .lib-bar > *, #colbar, #lib"
    pg.evaluate("scrollTo(0, 0)"); a = snap(pg, sel)
    for i in (0, 3, 6):
        for b in range(3):
            pg.hover(".cc.vid >> nth=%d >> .cbtn >> nth=%d" % (i, b)); pg.wait_for_timeout(60)
        pg.hover(".cc.vid >> nth=%d >> .cc-stars button >> nth=2" % i); pg.wait_for_timeout(60)
        pg.hover(".cc.vid >> nth=%d >> .cc-nb" % i); pg.wait_for_timeout(60)
    pg.focus(".cc.vid >> nth=0 >> .cbtn >> nth=0"); pg.keyboard.press("Tab"); pg.keyboard.press("Tab"); pg.mouse.move(5, 5)
    pg.wait_for_timeout(3500)                                               # a state poll lands
    pg.evaluate("scrollTo(0, 0)"); mv = moved(a, snap(pg, sel)); ck("NO JUMPS: hover, focus and a poll move nothing", not mv, str(mv[:4]))

    # ---------------------------------------------------------------- 3. selection bar + drawer
    tb0 = rect(pg, ".lib-bar"); first0 = snap(pg, ".cc, #lib")
    pg.locator(".cc.vid >> nth=0 >> .cc-sel input").check(); pg.locator(".cc.vid >> nth=2 >> .cc-sel input").check(); pg.locator(".cc.vid >> nth=4 >> .cc-sel input").check(); settle(pg, 250)
    tb1 = rect(pg, ".lib-bar"); vis = pg.evaluate("(() => { const b = document.getElementById('selbar'); return !b.hidden && getComputedStyle(b).display !== 'none'; })()")
    ck("selecting shows the slim bar", vis); ck("selection bar text '3 selected'", pg.inner_text("#selcount").strip().lower() == "3 selected", pg.inner_text("#selcount"))
    ck("NO JUMPS: the toolbar row keeps its box when the bar appears", abs(tb0["h"] - tb1["h"]) < .1 and abs(tb0["t"] - tb1["t"]) < .1, str((tb0, tb1)))
    ck("NO JUMPS: no card moves when the bar appears", not moved(first0, snap(pg, ".cc, #lib")))
    bar_btns = pg.evaluate("[...document.querySelectorAll('#selbar button')].map(b => b.textContent.trim())"); ck("bar: 27 selected . Set fields... . Make proxies... . Find objects . Export... . Clear", bar_btns == ["3 selected", "Set fields...", "Make proxies...", "Find objects", "Export...", "Clear"], str(bar_btns))      # Find objects: a77e50f (Wave 4)
    ck("the toolbar under the bar is unreachable by keyboard (inert)", pg.evaluate("document.getElementById('lq').closest('[inert]') !== null"))
    ck("no inline set-fields form any more", pg.locator("#bulk, .bulk").count() == 0)
    shot(pg, "selection-bar")
    g0 = snap(pg, ".cc, #lib"); pg.click("#selbar >> text=Set fields..."); pg.wait_for_selector(".sd.on", timeout=3000); settle(pg, 450)
    ck("right drawer opens on 'Set fields...'", pg.locator("#seldrw").count() == 1 and pg.evaluate("document.getElementById('seldrw').getBoundingClientRect().right") <= 1441)
    ck("the drawer slides OVER the grid: nothing moves", not moved(g0, snap(pg, ".cc, #lib")))
    dr = rect(pg, "#seldrw"); ck("drawer sits on the right edge, full height", dr["r"] > 1438 and dr["h"] >= 890, str(dr))
    ck("title 3 selected + Apply to 3 clips", pg.inner_text("#sd-t") == "3 selected" and "Apply to 3 clips" in pg.inner_text("#seldrw"), pg.inner_text("#seldrw")[:80])
    shot(pg, "selection-drawer")
    sl0 = rect(pg, ".sd-slot")
    pg.fill("[data-b=scene]", "99"); pg.select_option("[data-b=rating]", "3"); pg.click("#seldrw [data-bapply]"); settle(pg, 600)
    bk = [c for c in r.mock.calls if c[1] == "/clip/fields/bulk"]
    ck("Apply sends the filled boxes only, for the 3 clips", bk and bk[-1][2]["fields"] == {"scene": "99", "rating": 3} and len(bk[-1][2]["clips"]) == 3, str(bk[-1:]))
    ck("message in the reserved line, which keeps its size", pg.locator("#bmsg:not([hidden])").count() == 1 and abs(rect(pg, ".sd-slot")["h"] - sl0["h"]) < .1)
    ck("rating applied to the 3 cards at once", pg.evaluate("[0,2,4].map(i => document.querySelectorAll('.cc.vid')[i].querySelectorAll('.cc-stars [aria-pressed=true]').length)") == [3, 3, 3])
    pg.keyboard.press("Escape"); settle(pg, 450); ck("Esc closes the drawer", pg.locator("#seldrw").count() == 0)
    ck("focus returns to the button that opened it", pg.evaluate("document.activeElement && document.activeElement.textContent.trim()") == "Set fields...")
    pg.click("#selcount"); pg.wait_for_selector(".sd.on", timeout=3000); settle(pg, 350); ck("'3 selected' reopens it", pg.locator("#seldrw").count() == 1)
    pg.evaluate("document.querySelectorAll('.cc.vid')[5].querySelector('.cc-sel input').click()"); settle(pg, 250); ck("selecting while it is open updates the count (4 selected)", pg.inner_text("#sd-t") == "4 selected" and "Apply to 4 clips" in pg.inner_text("#seldrw"))
    pg.fill("[data-b=scene]", "55"); pg.evaluate("document.querySelectorAll('.cc.vid')[6].querySelector('.cc-sel input').click()"); settle(pg, 250)
    ck("what was typed stays when the count changes (5 selected)", pg.input_value("[data-b=scene]") == "55" and pg.inner_text("#sd-t") == "5 selected")
    pg.click("#seldrw [data-sdx]"); settle(pg, 450); ck("the x closes it, selection stays", pg.locator("#seldrw").count() == 0 and pg.inner_text("#selcount").strip().lower() == "5 selected")
    pg.click("#selbar >> text=Clear"); settle(pg, 300); ck("Clear hides the bar", pg.evaluate("document.getElementById('selbar').hidden")); ck("NO JUMPS: toolbar and cards back where they were", not moved(first0, snap(pg, ".cc, #lib")) and abs(rect(pg, ".lib-bar")["h"] - tb0["h"]) < .1)
    pg.locator(".cc.vid >> nth=1 >> .cc-sel input").check(); pg.click("#selcount"); pg.wait_for_selector(".sd.on")
    pg.click("#seldrw [data-bnone]"); settle(pg, 500); ck("Clear selection in the drawer closes the drawer and the bar", pg.locator("#seldrw").count() == 0 and pg.evaluate("document.getElementById('selbar').hidden"))

    # ---------------------------------------------------------------- 4. Details / Edit = drawer, neighbours never move
    g1 = snap(pg, ".cc, .cc *, #lib"); c2 = ".cc[data-k$='DW0001C022_251020_132911_b3K9M.mxf']"
    pg.click(c2 + " >> text=Details"); pg.wait_for_selector(".drw.on", timeout=3000); settle(pg, 450)
    ck("UX-8: Details opens the drawer, no card stretches or moves", not moved(g1, snap(pg, ".cc, .cc *, #lib")))
    ck("drawer holds the fields and the details", pg.locator(".drw #dk-fields").count() == 1 and "details" in pg.inner_text(".drw").lower())
    shot(pg, "details-drawer")
    pg.keyboard.press("Escape"); settle(pg, 450); ck("Esc closes Details, focus back on the Details button", pg.locator(".drw").count() == 0 and pg.evaluate("document.activeElement.textContent.trim()") == "Details")
    pg.click(c2 + " >> text=Edit"); pg.wait_for_selector(".drw.on", timeout=3000); settle(pg, 450)
    ck("Edit opens the same drawer on the fields (first field focused)", pg.evaluate("document.activeElement && document.activeElement.dataset.f") == "scene")
    ck("UX-8: Edit moves nothing either", not moved(g1, snap(pg, ".cc, .cc *, #lib")))
    shot(pg, "edit-drawer")
    pg.fill(".drw [data-f=scene]", "77"); pg.press(".drw [data-f=scene]", "Tab"); settle(pg, 500)
    sv = [c for c in call_log(r, "/clip/fields") if c[2]["fields"].get("scene") == "77"]; ck("an edit in the drawer is saved at once", bool(sv))
    pg.keyboard.press("Escape"); settle(pg, 450)
    pg.focus(c2 + " >> text=Edit"); pg.keyboard.press("Enter"); pg.wait_for_selector(".drw.on"); ck("keyboard: Enter on Edit opens the drawer", True); pg.keyboard.press("Escape"); settle(pg, 400)
    ck("a click on the card body does nothing (no inline editor, no stretch)", (pg.click(c2 + " .cc-st"), settle(pg, 200), pg.locator(".cl-ed").count() == 0 and pg.locator(".drw").count() == 0)[2])

    # ---------------------------------------------------------------- 5. sound B
    shot(pg, "cards-grid")
    stacks = pg.locator(".cc-stack").count(); ck("option B: a stack per video, the sound card under it", stacks == 12 and pg.locator(".cc-stack .cs").count() == 4, "%d stacks %d under" % (stacks, pg.locator(".cc-stack .cs").count()))
    geo = pg.evaluate("""() => [...document.querySelectorAll('.cc-stack')].filter(s => s.querySelector('.cs')).map(s => { const v = s.querySelector('.vid').getBoundingClientRect(), c = s.querySelector('.cs').getBoundingClientRect(); return {dl: Math.abs(v.left - c.left), dw: Math.abs(v.width - c.width), gap: c.top - v.bottom, h: c.height}; })""")
    ck("B: same column, same width as the video card, directly under it", all(g["dl"] < .6 and g["dw"] < .6 and -2 <= g["gap"] <= 6 for g in geo), str(geo))
    ck("B: folded = compact (name, tracks, match %)", all(g["h"] < 70 for g in geo), str(geo))
    ck("B: folded card shows its tracks and the match %", "BOOM" in pg.inner_text(".cs >> nth=0") and "95%" in pg.inner_text(".cs >> nth=0"), pg.inner_text(".cs >> nth=0")[:60])
    ck("B: no waveform anywhere in the sound cards", pg.locator(".cs img, .cs .th.wave").count() == 0)
    own = pg.evaluate("() => { const c = [...document.querySelectorAll('.cc')].find(e => e.dataset.k.endsWith('260226_0042.WAV')); return {inStack: !!c.closest('.cc-stack'), folded: c.classList.contains('cs')}; }")
    ck("B: an unmatched sound keeps its own full card", not own["inStack"] and not own["folded"], str(own))
    vh = rect(pg, ".cc-stack .vid")["h"]; others = snap(pg, ".cc.vid"); shot(pg, "sound-optionB-folded")
    pg.click(".cs >> nth=0 >> [data-cstog]"); pg.wait_for_timeout(120); mid = rect(pg, ".cs", 0)["h"]; settle(pg, 500); eh = rect(pg, ".cs", 0)["h"]
    ck("B: unfolding animates (a height in between) and ends at exactly a video card's size", abs(eh - vh) < 1.1 and mid > 54 and mid < eh + 1, "%s %s %s" % (mid, eh, vh))
    ck("B: unfolded still no waveform; shows the sound facts", pg.locator(".cs.open img").count() == 0 and "48 kHz" in pg.inner_text(".cs.open"), pg.inner_text(".cs.open")[:80])
    ck("B: unfolded has the status line and Play/Details/Edit", pg.locator(".cs.open .cc-st").count() == 1 and pg.locator(".cs.open .cbtn").count() == 3 and pg.evaluate("document.querySelector('.cs.open [data-cstog]').getAttribute('aria-expanded')") == "true")
    oh = snap(pg, ".cc.vid"); mvd = moved(others, oh)
    sameRow = [k for k in mvd if abs(others[k][1] - rect(pg, ".cc-stack .vid", 0)["t"]) < 1]
    ck("B: the neighbours in the same row stay aligned when one unfolds", not sameRow, str(sameRow[:3]))
    pg.click(".cs.open >> [data-cstog]"); settle(pg, 500); ck("B: folds again", pg.locator(".cs.open").count() == 0)
    pg.click("[data-fold='0']"); settle(pg, 600); ck("B: Open switch unfolds every sound card (equal to video size)", pg.locator(".cs.open").count() == 4 and all(abs(h - vh) < 1.1 for h in pg.evaluate("[...document.querySelectorAll('.cs')].map(e => e.getBoundingClientRect().height)")))
    f3 = pg.evaluate("[...document.querySelectorAll('.cs .cs-f3')].map(e => [e.textContent, e.getBoundingClientRect().height])")
    ck("opened sound card shows scene / shot / take of its linked video on ONE line, same height in every card", f3[0][0].startswith("Scene ") and f3[0][0].endswith("Take 3") and f3[1][0] == "Scene 12A · Take 4" and len({h for _, h in f3}) == 1 and f3[0][1] <= 18, str(f3))
    shot(pg, "sound-optionB-open")
    pg.click("[data-fold='1']"); settle(pg, 600); ck("B: Folded switch folds them all", pg.locator(".cs.open").count() == 0)
    ck("B card: Details opens the drawer (sound facts)", (pg.click(".cs >> nth=0 >> .cc-nb"), pg.wait_for_selector(".drw.on", timeout=3000), pg.keyboard.press("Escape"), settle(pg, 400))[0] is None)
    pg.reload(); pg.wait_for_selector(".tab"); r.boot_done(pg); open_clips(r, pg); ck("A/B choice is remembered per viewer", pg.locator(".cc-stack").count() == 12)
    pg.click("#lgrid"); settle(pg, 500); ck("List view still renders the old rows", pg.locator(".clr:not(.cc)").count() == 17 and pg.locator(".cc").count() == 0)
    pg.click("#lgrid"); settle(pg, 500)

    # ---------------------------------------------------------------- 6. collections
    ck("collections: a DRAWER on the right (560 px, like the Drives drawer), closed at first so the grid has the full width", not pg.evaluate("!!document.querySelector('#dx-col.on')") and abs(rect(pg, "#libwrap")["w"] - (rect(pg, "#main")["w"] - 52)) < 2, str(rect(pg, "#libwrap")))
    opencol(pg); dp = rect(pg, "#colp"); ck("collections drawer: 560 wide, on the right edge, 8 rows", ncol(pg) == 8 and abs(dp["w"] - 560) < 1 and pg.evaluate("innerWidth") - dp["r"] <= 16, "%s %s" % (ncol(pg), dp))
    ck("grouped: Reports and Smart", "reports" in ct(pg).lower() and "smart" in ct(pg).lower())
    shot(pg, "collections-panel")
    lib_top_all = rect(pg, "#lib")["t"]; colclick(pg, "#colp >> text=Report: Card B001"); settle(pg, 700)
    ck("a report's collection filters the grid to its clips", pg.locator(".cc").count() == 7, str(pg.locator(".cc").count()))
    ck("collection bar names it, counts, offers Play / Export / Show all", all(x in pg.inner_text("#colbar") for x in ("Report: Card B001", "7 clips", "Play", "Export...", "Show all clips")), pg.inner_text("#colbar"))
    ck("NO JUMPS: the collection bar slot keeps its height (44) and the grid its top, in All clips and inside a collection", abs(rect(pg, "#colbar")["h"] - 44) < .1 and abs(rect(pg, "#lib")["t"] - lib_top_all) < .6, "%s %s" % (rect(pg, "#lib")["t"], lib_top_all))
    pg.evaluate("(() => { window.__p = []; DITPlayer.open = (c) => { window.__p.push(c.name); }; })()"); barclick(pg, "#colbar >> text=Play"); settle(pg, 200)
    ck("collection Play opens the first video clip in the player", pg.evaluate("window.__p") == ["DW0002C001_251020_142005_f2U8V.mxf"], str(pg.evaluate("window.__p")))
    shot(pg, "collection-open")
    pg.fill("#lq", "A007"); settle(pg, 900); ck("search filters inside the collection", pg.locator(".cc").count() == 2, str(pg.locator(".cc").count())); pg.fill("#lq", ""); settle(pg, 700)
    barclick(pg, "#colbar >> text=Export..."); pg.wait_for_selector(".dlg", timeout=8000); ck("Export... exports the collection as a group (opens the export dialog with its clips)", "clips chosen" in pg.inner_text(".dlg") and "7 clips" in pg.inner_text(".dlg"), pg.inner_text(".dlg")[:200]); pg.keyboard.press("Escape"); settle(pg, 300)
    barclick(pg, "#colbar >> text=Show all clips"); settle(pg, 700); ck("Show all clips returns to the library", pg.locator(".cc").count() == 17)
    colclick(pg, "#colp [data-colper]"); pg.wait_for_selector(".dlg"); shot(pg, "collection-per-dialog")
    pg.click(".dlg >> text=Make them"); settle(pg, 900)
    ck("'one per scene' posts /collections/per {by: scene}", any(c[1] == "/collections/per" and c[2] == {"by": "scene"} for c in r.mock.calls))
    ck("one new collection per scene value appears in the list", all(c["name"] in ct(pg) for c in M.cols if c["id"] > 100) and any(c["id"] > 100 for c in M.cols) and ncol(pg) == 1 + len(M.cols), "%s vs %d" % (ncol(pg), 1 + len(M.cols)))
    import re as _re
    ck("message with Undo", bool(_re.search(r"Made \d+ collections, one per scene", pg.inner_text("#undo"))), pg.inner_text("#undo"))
    pg.click("#undo button"); settle(pg, 900); ck("Undo removes what was just made", ncol(pg) == 8, str(ncol(pg)))
    colclick(pg, "#colp [data-colnew]"); pg.wait_for_selector(".dlg"); pg.fill("[data-cf=scene]", "15"); pg.select_option("[data-cf=rating]", "3"); shot(pg, "collection-new-dialog"); pg.click(".dlg >> text=Make collection"); settle(pg, 900)
    pc = [c for c in r.mock.calls if c[0] == "POST" and c[1] == "/collections" and c[2].get("filter")]
    ck("a smart collection posts name + filter {scene, rating}", pc and pc[-1][2]["filter"] == {"scene": "15", "rating": 3} and pc[-1][2]["name"], str(pc[-1:]))
    ck("the new collection opens by itself and filled itself (scene 15, 3+ stars = 1 clip)", pg.locator(".cc").count() == 1 and pg.locator("#colbar.on").count() == 1 and "1 clip" in pg.inner_text("#colbar"), "%d | %s" % (pg.locator(".cc").count(), pg.inner_text("#colbar")))
    barclick(pg, "#colbar >> text=Show all clips"); settle(pg, 600)
    cnt = ncol(pg); colclick(pg, "#colp [data-coldel='5']"); settle(pg, 700)
    ck("delete = soft, list shrinks, Undo offered", ncol(pg) == cnt - 1 and "Scene 14" not in ct(pg) and "deleted" in pg.inner_text("#undo"), pg.inner_text("#undo"))
    pg.click("#undo button"); settle(pg, 800); ck("Undo restores it (POST restore)", "Scene 14" in ct(pg) and any(c[1].endswith("/restore") for c in r.mock.calls))
    opencol(pg)
    pg.keyboard.press("Escape"); settle(pg, 450); ck("Esc closes the collections drawer", pg.evaluate("document.getElementById('dx-col').hidden") and pg.evaluate("document.activeElement.id") == "lcol")
    pg.click("#lcol"); settle(pg, 500); ck("the Collections button opens it again", pg.evaluate("!!document.querySelector('#dx-col.on')")); closecol(pg)
    ck("collection buttons: no native dialog used", not r.dialogs, str(r.dialogs))

    # ---------------------------------------------------------------- 7. NLE icons
    pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="reports"]') if pg.locator('#phead [data-go="reports"]').count() else None
    pg.wait_for_selector("#nle-open", timeout=8000); settle(pg, 400)
    ck("Export to NLE button carries the real icons that exist (2 of 4)", pg.locator("#nle-open .nle-bic img").count() == 2, str(pg.locator("#nle-open .nle-bic img").count()))
    shot(pg, "nle-button")
    pg.click("#nle-open"); pg.wait_for_selector(".nle-tiles", timeout=10000); settle(pg, 500)
    ck("NLE tiles: real icons for Resolve and Premiere", pg.locator(".nle.rsv img.nle-ic").count() == 1 and pg.locator(".nle.pr img.nle-ic").count() == 1)
    ck("NLE tiles: null icon keeps the glyph (Avid, FCP, EDL)", pg.locator(".nle.avid .mark").inner_text() == "Av" and pg.locator(".nle.fcp .mark").inner_text() == "FCP" and pg.locator(".nle.edl .mark").count() == 1)
    ok_img = pg.evaluate("[...document.querySelectorAll('.nle-ic')].every(i => i.complete && i.naturalWidth > 0)"); ck("the icon images load", ok_img)
    shot(pg, "nle-icons"); pg.keyboard.press("Escape"); settle(pg, 300)

    # ---------------------------------------------------------------- 8. look A, no native dialog, no console error
    open_clips(r, pg); pg.locator(".cc.vid >> nth=0 >> .cc-sel input").check(); pg.click("#selcount"); pg.wait_for_selector(".sd.on"); settle(pg, 400)
    bad = look_a(pg, "#libwrap") + look_a(pg, "#seldrw") + look_a(pg, "#selbar"); ck("look A: radius 0 and no one-sided colored edge on cards, panel, bar, drawer", not bad, str(bad))
    pg.keyboard.press("Escape"); settle(pg, 300); pg.click("#selbar >> text=Clear")
    colclick(pg, "#colp [data-colnew]"); pg.wait_for_selector(".dlg"); bad = look_a(pg, ".dlg"); ck("look A in the new-collection dialog", not bad, str(bad)); pg.keyboard.press("Escape"); settle(pg, 300)
    # ---------------------------------------------------------------- 9. link an unlinked sound to a video by hand; camera audio from has_audio
    open_clips(r, pg); un = ".cc[data-k$='260226_0042.WAV']"
    ck("has_audio: a video with camera audio and no link says 'Camera audio only', one without says 'No sound'", st["DW0001C023_251020_133522_c5N2P.mxf"] == "Camera audio only" and st["DW0001C024_251020_134107_d7Q4R.mxf"] == "No sound")
    pg.click(un + " >> text=Details"); pg.wait_for_selector(".drw.on"); settle(pg, 500)
    ck("the unlinked sound's Details drawer offers 'Link to a video...'", pg.locator("#dk-link [data-lkopen]").count() == 1)
    pg.click("#dk-link [data-lkopen]"); pg.wait_for_selector(".lk-it", timeout=5000); settle(pg, 300)
    names = pg.evaluate("[...document.querySelectorAll('.lk-it .lk-n')].map(e => e.textContent)")
    ck("picker lists the project's video clips (12), nearest timecode first", len(names) == 12 and names[0] == "DW0001C024_251020_134107_d7Q4R.mxf", str(names[:3]))
    lh = rect(pg, "#lk-list")["h"]; shot(pg, "sound-link-picker")
    pg.fill("#lk-q", "A007"); settle(pg, 300); ck("the picker is searchable", pg.locator(".lk-it").count() == 2 and abs(rect(pg, "#lk-list")["h"] - lh) < .1, str(pg.locator(".lk-it").count())); pg.fill("#lk-q", ""); settle(pg, 300)
    before = snap(pg, ".cc.vid")
    pg.click(".lk-it >> nth=0"); settle(pg, 900)
    pc = [c for c in r.mock.calls if c[1] == "/sync/pair"]
    ck("one click pairs through the existing POST /api/sync/pair {vjob, vrel, ajob, arel}", pc and set(pc[-1][2]) == {"vjob", "vrel", "ajob", "arel"} and pc[-1][2]["arel"] == "SOUND/260226_0042.WAV" and pc[-1][2]["vrel"].endswith("d7Q4R.mxf"), str(pc[-1:]))
    ck("the drawer closed and the card moved under its video, folded", pg.locator(".drw").count() == 0 and pg.evaluate("(() => { const c = document.querySelector(\"[data-k$='260226_0042.WAV']\"); return !!c.closest('.cc-stack') && c.classList.contains('cs') && !c.classList.contains('open') && !!c.closest('.cc-stack').querySelector(\".vid[data-k$='d7Q4R.mxf']\"); })()"))
    ck("in-page message with Undo (no native dialog)", "linked to" in pg.inner_text("#undo") and not r.dialogs, pg.inner_text("#undo"))
    ck("NO JUMPS: the other video cards did not move (the grid reflows only in the stack that took the sound)", len([k for k in moved(before, snap(pg, ".cc.vid")) if "d7Q4R" not in k and before[k][1] == snap(pg, ".cc.vid").get(k, before[k])[1] and abs(before[k][0] - snap(pg, ".cc.vid")[k][0]) > .6]) == 0)
    pg.click("#undo button"); settle(pg, 900)
    ck("Undo = POST /api/sync/unpair, the sound is its own card again", any(c[1] == "/sync/unpair" for c in r.mock.calls) and pg.evaluate("!document.querySelector(\"[data-k$='260226_0042.WAV']\").closest('.cc-stack')"))
    ck("no native dialog during the whole run", not r.dialogs, str(r.dialogs))


def run_light_contrast(pg):
    tok = pg.evaluate("""() => { const cs = getComputedStyle(document.querySelector('.cc-st')), bg = getComputedStyle(document.querySelector('.cc')).backgroundColor; return {fg: cs.color, bg: bg}; }""")
    ck("status text contrast >= 4.5 (%s)" % CUR["t"], contrast(parse(tok["fg"]), parse(tok["bg"])) >= 4.5, str(tok))
    cb = style(pg, ".cbtn", ["backgroundColor", "color"]); ck("button text contrast >= 4.5 (%s)" % CUR["t"], contrast(parse(cb["backgroundColor"]), parse(cb["color"])) >= 4.5, str(cb))
    nm = pg.evaluate("() => [getComputedStyle(document.querySelector('.cc-nt')).color, getComputedStyle(document.querySelector('.cc')).backgroundColor]"); ck("name contrast >= 7 (%s)" % CUR["t"], contrast(parse(nm[0]), parse(nm[1])) >= 7, str(nm))


def phone_checks(r, pg):
    ck("390: no horizontal scroll", pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
    ws = pg.evaluate("[...new Set([...document.querySelectorAll('.cc:not(.cs)')].map(e => Math.round(e.getBoundingClientRect().width)))]"); ck("390: two cards across, all the same width", len(ws) == 1 and 150 < ws[0] < 200, str(ws))
    hs = pg.evaluate("[...new Set([...document.querySelectorAll('.cc:not(.cs)')].map(e => Math.round(e.getBoundingClientRect().height)))]"); ck("390: all cards the same height", len(hs) == 1, str(hs))
    ck("390: buttons inside the card, three equal boxes", pg.evaluate("[...document.querySelectorAll('.cc:not(.cs)')].every(c => { const cr = c.getBoundingClientRect(), b = [...c.querySelectorAll('.cbtn')].map(x => x.getBoundingClientRect()); return b.length === 3 && b.every(x => x.left >= cr.left && x.right <= cr.right + .5) && Math.max(...b.map(x => x.width)) - Math.min(...b.map(x => x.width)) < 1.1; })"))
    ck("390: stars on the picture", pg.evaluate("(() => { const c = document.querySelector('.cc'), t = c.querySelector('.cc-th').getBoundingClientRect(), s = c.querySelector('.cc-stars').getBoundingClientRect(); return s.right <= t.right && s.left >= t.left && s.bottom <= t.bottom; })()"))
    ck("390: name cut in the middle, one line", pg.evaluate("(() => { const a = document.querySelector('.cc .cc-n1'); return a.scrollWidth > a.clientWidth && document.querySelector('.cc .cc-nt').getBoundingClientRect().height <= 18; })()"))
    ck("390: tap targets >= 36", pg.evaluate("[...document.querySelectorAll('.cc .cc-flag, .cc .cc-sel, .cc .cbtn')].every(e => { const r = e.getBoundingClientRect(); return r.width >= 36 && r.height >= 36; })"))
    pg.locator(".cc.vid >> nth=0 >> .cc-sel input").check(); pg.locator(".cc.vid >> nth=2 >> .cc-sel input").check(); settle(pg, 300)
    sb = rect(pg, "#selbar"); ck("390: the selection bar floats above the bottom bar, inside the screen", sb and sb["l"] >= 0 and sb["r"] <= 391 and sb["b"] - 0 > 0, str(sb))
    shot(pg, "selection-bar")
    pg.click("#selbar >> text=Set fields..."); pg.wait_for_selector(".sd.on"); settle(pg, 500)
    d = rect(pg, "#seldrw"); ck("390: the drawer is a bottom sheet", d["l"] <= 0.5 and d["r"] >= 389 and abs((d["b"] - pg.evaluate("scrollY")) - pg.evaluate("innerHeight")) < 2, str(d)); ck("390: sheet inside the screen", d["h"] <= 0.81 * pg.evaluate("innerHeight") + 2)
    shot(pg, "selection-drawer"); pg.keyboard.press("Escape"); settle(pg, 400); pg.click("#selbar >> text=Clear"); settle(pg, 300)
    a = snap(pg, ".cc"); pg.click("#lcol"); settle(pg, 500); cp = rect(pg, "#colp"); ck("390: collections open as a full-width drawer from the right, grid does not move", cp and cp["r"] >= 389 and cp["w"] >= 388 and not moved(a, snap(pg, ".cc")), str(cp)); shot(pg, "collections-panel")
    colclick(pg, "#colp >> text=Report: Card A001"); settle(pg, 800); ck("390: choosing a collection shows its clips and the drawer stays open", pg.locator(".cc").count() == 5 and pg.evaluate("!!document.querySelector('#dx-col.on')"), str(pg.locator(".cc").count())); closecol(pg)
    shot(pg, "collection-open"); barclick(pg, "#colbar >> text=Show all clips"); settle(pg, 600)
    c2 = ".cc[data-k$='DW0001C022_251020_132911_b3K9M.mxf']"; g1 = snap(pg, ".cc, #lib"); pg.click(c2 + " >> text=Details"); pg.wait_for_selector(".drw.on"); settle(pg, 500); ck("390: Details opens a sheet, cards stay put", not moved(g1, snap(pg, ".cc, #lib"))); shot(pg, "details-drawer"); pg.keyboard.press("Escape"); settle(pg, 400)
    ck("390: option B stacks keep the column width", pg.evaluate("[...document.querySelectorAll('.cc-stack')].filter(s => s.querySelector('.cs')).every(s => Math.abs(s.querySelector('.vid').getBoundingClientRect().width - s.querySelector('.cs').getBoundingClientRect().width) < .6)")); ck("390: B no horizontal scroll", pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))


def scene_shots(r, pg):
    """the same screens in every theme and width"""
    pg.evaluate("(() => { scrollTo(0, 0); document.getElementById('undo').hidden = true; document.getElementById('toast').classList.remove('on'); })()")
    pg.evaluate("scrollTo(0, 0)"); shot(pg, "cards-grid"); shot(pg, "sound-optionB-folded")
    pg.click("[data-fold='0']"); settle(pg, 700); shot(pg, "sound-optionB-open")
    un = ".cc[data-k$='260226_0042.WAV']"; pg.locator(un).scroll_into_view_if_needed(); settle(pg, 300); pg.locator(un).screenshot(path=os.path.join(SHOTS, "sound-unlinked-%s-%d.png" % (CUR["t"], CUR["w"]))) if SHOTS else None
    pg.click("[data-fold='1']"); settle(pg, 600)
    pg.click(un + " >> text=Details"); pg.wait_for_selector(".drw.on"); settle(pg, 500); pg.click("#dk-link [data-lkopen]"); pg.wait_for_selector(".lk-it"); settle(pg, 300)
    pg.locator("#dk-link").scroll_into_view_if_needed(); settle(pg, 300); shot(pg, "sound-link-picker"); pg.keyboard.press("Escape"); settle(pg, 500); pg.evaluate("scrollTo(0, 0)")


def side_by_side():
    """one picture with option A and option B next to each other, per theme and width"""
    if not SHOTS:
        return
    from PIL import Image, ImageDraw
    for t in ("dark", "light"):
        for w in (1440, 390):
            fa = os.path.join(SHOTS, "sound-optionA-%s-%d.png" % (t, w)); fb = os.path.join(SHOTS, "sound-optionB-folded-%s-%d.png" % (t, w)); fo = os.path.join(SHOTS, "sound-optionB-open-%s-%d.png" % (t, w))
            if not (os.path.exists(fa) and os.path.exists(fb) and os.path.exists(fo)):
                continue
            ims = [Image.open(p).convert("RGB") for p in (fa, fb, fo)]; labels = ["A: sound cards are cards", "B: under the video, folded", "B: under the video, open"]
            if w == 1440:
                ims = [im.crop((385, 110, 1420, 700)) for im in ims]
            gap, hh = 16, 34; W = sum(i.width for i in ims) + gap * (len(ims) - 1); H = max(i.height for i in ims) + hh
            out = Image.new("RGB", (W, H), (20, 22, 28) if t == "dark" else (225, 229, 236)); d = ImageDraw.Draw(out); x = 0
            for im, lb in zip(ims, labels):
                d.text((x + 6, 10), lb, fill=(240, 240, 240) if t == "dark" else (10, 12, 16)); out.paste(im, (x, hh)); x += im.width + gap
            out.save(os.path.join(SHOTS, "sound-A-vs-B-%s-%d.png" % (t, w)))


def main():
    r = Rig(); out = {"ok": False, "browser_instances": 1}
    try:
        r.browser()
        # 1440 dark: every check
        CUR.update(w=1440, t="dark"); pg = r.page(1440, 900, "dark"); open_clips(r, pg); run_checks_desktop(r, pg); run_light_contrast(pg); pg.context.close()
        # light 1440
        r.mock.reset(); CUR.update(w=1440, t="light"); pg = r.page(1440, 900, "light"); open_clips(r, pg); run_light_contrast(pg); scene_shots(r, pg)
        pg.locator(".cc.vid >> nth=0 >> .cc-sel input").check(); pg.locator(".cc.vid >> nth=2 >> .cc-sel input").check(); settle(pg, 300); shot(pg, "selection-bar")
        pg.click("#selbar >> text=Set fields..."); pg.wait_for_selector(".sd.on"); settle(pg, 500); shot(pg, "selection-drawer"); pg.keyboard.press("Escape"); settle(pg, 400); pg.click("#selbar >> text=Clear"); settle(pg, 300)
        pg.click(".cc.vid >> nth=1 >> text=Details"); pg.wait_for_selector(".drw.on"); settle(pg, 500); shot(pg, "details-drawer"); pg.keyboard.press("Escape"); settle(pg, 400)
        pg.click(".cc.vid >> nth=1 >> text=Edit"); pg.wait_for_selector(".drw.on"); settle(pg, 500); shot(pg, "edit-drawer"); pg.keyboard.press("Escape"); settle(pg, 400)
        shot(pg, "collections-panel"); colclick(pg, "#colp >> text=Report: Card B001"); settle(pg, 700); shot(pg, "collection-open")
        barclick(pg, "#colbar >> text=Show all clips"); settle(pg, 500)
        colclick(pg, "#colp [data-colper]"); pg.wait_for_selector(".dlg"); shot(pg, "collection-per-dialog"); pg.keyboard.press("Escape"); settle(pg, 300)
        colclick(pg, "#colp [data-colnew]"); pg.wait_for_selector(".dlg"); pg.fill("[data-cf=scene]", "15"); pg.select_option("[data-cf=rating]", "3"); shot(pg, "collection-new-dialog"); pg.keyboard.press("Escape"); settle(pg, 300)
        closecol(pg); pg.click('.tab[data-v="reports"]'); pg.wait_for_selector("#nle-open"); shot(pg, "nle-button"); pg.click("#nle-open"); pg.wait_for_selector(".nle-tiles"); settle(pg, 500); shot(pg, "nle-icons"); pg.keyboard.press("Escape"); pg.context.close()
        # phone, dark and light
        for th in ("dark", "light"):
            r.mock.reset(); CUR.update(w=390, t=th); pg = r.page(390, 844, th); open_clips(r, pg)
            if th == "dark":
                phone_checks(r, pg)
            else:
                run_light_contrast(pg); scene_shots(r, pg)
                pg.locator(".cc.vid >> nth=0 >> .cc-sel input").check(); pg.locator(".cc.vid >> nth=2 >> .cc-sel input").check(); settle(pg, 300); shot(pg, "selection-bar")
                pg.click("#selbar >> text=Set fields..."); pg.wait_for_selector(".sd.on"); settle(pg, 500); shot(pg, "selection-drawer"); pg.keyboard.press("Escape"); settle(pg, 400); pg.click("#selbar >> text=Clear"); settle(pg, 300)
                pg.click("#lcol"); settle(pg, 500); shot(pg, "collections-panel"); colclick(pg, "#colp >> text=Report: Card A001"); settle(pg, 800); shot(pg, "collection-open"); barclick(pg, "#colbar >> text=Show all clips"); settle(pg, 500)
                pg.click(".cc.vid >> nth=1 >> text=Details"); pg.wait_for_selector(".drw.on"); settle(pg, 500); shot(pg, "details-drawer"); pg.keyboard.press("Escape"); settle(pg, 400)
            if th == "dark":
                scene_shots(r, pg)
            pg.context.close()
        CUR.update(w=390, t="dark")
        ck("no console error in the whole run", not r.errs, str(r.errs[:5]))
        ck("no native dialog in the whole run", not r.dialogs, str(r.dialogs))
        pass
        out["ok"] = not R["fail"]
    finally:
        r.close()
    out.update(passed=R["pass"], failed=len(R["fail"]), fails=R["fail"])
    print(json.dumps(out, indent=1))
    sys.exit(0 if out["ok"] else 1)


if __name__ == "__main__":
    main()
