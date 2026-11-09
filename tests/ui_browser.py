"""Headless UI check of the file browser (feature/browser). ONE Playwright Chromium (headless, temp profile), closed at the end. Never a visible window. Not collected by pytest.
The REAL server runs on a private data folder: ui_safety_seed.py (three copied cards A01 to A03, real job and clip rows) + ui_browser_seed.py (three fake drives built from plain folders: one plugged in with a 1,200 file folder,
one not plugged in, one with two REAL archived lists, and one real thumbnail per copied card). DIT_VOLUMES is an empty temp folder, so no real drive exists. Only the media FACTS and thumbnails of the index rows are laid over
the real answers (the seed has no offload records that match the fake file names), exactly as tests/ui_drives_tab.py does. NEVER run detach_test_images.py. NEVER touches :2560 or :2561 or a real drive.
Checks: open / close / focus, places (drives, archives, copied cards), navigation (crumbs, history, up, tree disclosure), List and Grid with thumbnails, the details pane (+ the one-file read), search with its three scopes,
filters (kind, extension, size, date) with chips you can remove, sort (menu + headers), keyboard, an unplugged drive, an archived list, a copied card, a 1,200 file folder (virtual rows, the 500 cap note),
pins, CSV, NO JUMPS (box measurements around every state change), look A, complete boxes only, no native dialog, no console error, 390 px without sideways scroll.
usage: DIT_VENV_PY=<server python> python3 tests/ui_browser.py [SHOT_DIR]      env DIT_TEST_PORT (default 2860, use 2860 to 2869)"""
import json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig, SB
from helpers import SANDBOX

PORT = int(os.environ.get("DIT_TEST_PORT", "2860"))
assert 2860 <= PORT <= 2869, "this check uses ports 2860 to 2869 only"
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
HERE = os.path.dirname(os.path.abspath(__file__))
FAILS, N = [], [0]


def ck(cond, msg):
    N[0] += 1
    if not cond:
        FAILS.append(str(msg)[:400]); print("FAIL", str(msg)[:400])


rig = Rig(PORT)
scratch = tempfile.mkdtemp(prefix="bwmounts-", dir=SANDBOX)
env = dict(os.environ, HOME=rig.root, DIT_DATA=os.path.join(rig.root, "data"), DIT_STATE_DIR=os.path.join(rig.root, "state"), DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
try:
    subprocess.run([rig.py, os.path.join(HERE, "ui_browser_seed.py"), rig.root, scratch], check=True, env=env, stdout=subprocess.DEVNULL)
except BaseException:
    rig.close(); raise

THUMB = None


def png(w, h):
    import struct, zlib
    raw = b"".join(b"\x00" + b"".join(bytes((40 + x * 150 // w, 90 + y * 100 // h, 160)) for x in range(w)) for y in range(h))
    ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")


THUMB = png(64, 36)
CALLS = []


def lay(r):
    n = r.get("name") or str(r.get("path", "")).split("/")[-1]
    if n.lower().endswith(".mov") and "BIG" not in str(r.get("path", "")):
        r["facts"] = {"codec": "ProRes 422 HQ", "duration": 42, "width": 3840, "height": 2160, "resolution": "3840x2160", "res_label": "4K UHD", "fps": 23.976, "audio": None, "timecode": "01:02:03:04", "source": "offload"}
    elif n.lower().endswith(".wav"):
        r["facts"] = {"codec": "PCM 24-bit", "duration": 95, "width": None, "height": None, "resolution": None, "fps": None, "audio": "PCM 24-bit · 2 ch · 48 kHz", "source": "offload"}
    if n.startswith("A001C001_261108") or n == "CLIP1.mov":
        r["thumb"] = "/__mock/thumb.png"
    return r


def install(pg):
    def browse(route):
        j = route.fetch().json(); j["files"] = [lay(dict(f)) for f in j.get("files", [])]; route.fulfill(json=j)

    def find(route):
        j = route.fetch().json(); j["rows"] = [lay(dict(f)) for f in j.get("rows", [])]; route.fulfill(json=j)

    def probe(route):
        CALLS.append(route.request.url.split("/api/")[1])
        j = route.fetch().json(); j["facts"] = {"codec": "H.264", "duration": 7, "width": 1920, "height": 1080, "resolution": "1920x1080", "fps": 25, "audio": None, "source": "probe"}; j["probe"] = j["facts"]; route.fulfill(json=j)
    pg.route("**/api/index/browse*", browse); pg.route("**/api/index/find*", find); pg.route("**/api/index/file*", probe)
    pg.route("**/__mock/thumb.png", lambda r: r.fulfill(body=THUMB, content_type="image/png"))


AUDIT = """()=>{
  const bad=[], left=[]; const rad=(cs)=>['borderTopLeftRadius','borderTopRightRadius','borderBottomLeftRadius','borderBottomRightRadius'].some(k=>parseFloat(cs[k])>0);
  document.querySelectorAll('#bw, #bw *').forEach(e=>{ const cs=getComputedStyle(e); if(cs.display==='none'||e.tagName==='STYLE')return;
    if(rad(cs)&&!(e.matches('i.dot')||e.matches('.bw-spin')))bad.push(e.tagName+'.'+e.className+' '+cs.borderTopLeftRadius);
    ['::before','::after'].forEach(p=>{const c2=getComputedStyle(e,p); if(c2.content&&c2.content!=='none'&&rad(c2))bad.push(e.tagName+'.'+e.className+p)});
    const lw=parseFloat(cs.borderLeftWidth), rw=parseFloat(cs.borderRightWidth);
    if(cs.borderLeftStyle!=='none'&&lw>=2&&lw>rw&&!e.matches('.dw-panel'))left.push(e.tagName+'.'+e.className+' left '+lw);
    if(/inset\\s+-?[1-9]\\d*px\\s+0(px)?\\s+0/.test(cs.boxShadow))left.push(e.tagName+'.'+e.className+' inset shadow');
  }); return {bad:[...new Set(bad)].slice(0,10), left:[...new Set(left)].slice(0,10)};}"""
HALF = """()=>{const bad=[];document.querySelectorAll('#bw *').forEach(e=>{const cs=getComputedStyle(e);if(cs.display==='none')return;const K=['Top','Right','Bottom','Left'];const w=K.map(k=>cs['border'+k+'Style']==='none'?0:parseFloat(cs['border'+k+'Width']));const n=w.filter(x=>x>0).length;if(n&&n<4){const pc=getComputedStyle(e.parentElement);const full=K.every(k=>pc['border'+k+'Style']!=='none'&&parseFloat(pc['border'+k+'Width'])>0);if(!(full&&n===1&&w[2]>0)&&!e.matches('.dw-panel'))bad.push(e.tagName+'.'+e.className+' '+w)}});return bad.slice(0,8)}"""
BOXES = """()=>{const o={}; ['.dw-head','.bw-tools','.bw-t1','.bw-t2','.bw-pathrow','.bw-side','.bw-body','.bw-pv','.bw-foot','.bw-lh','#bw-h','.bw-views','.bw-scopes'].forEach(s=>{const e=document.querySelector('#bw '+s); if(!e||e.hidden){o[s]=null;return;} const r=e.getBoundingClientRect(); o[s]=[Math.round(r.x),Math.round(r.y),Math.round(r.width),Math.round(r.height)]}); return o}"""
ROWS = "()=>[...document.querySelectorAll('#bw-lb [data-i]')].map(r=>r.innerText.replace(/\\s+/g,' ').trim())"
NAMES = "()=>[...document.querySelectorAll('#bw-lb .bw-r[data-i] .bw-nm')].map(n=>n.getAttribute('title'))"
st = lambda pg: pg.evaluate("()=>{const s=DITBrowser.state;return {src:s.src,path:s.path,q:s.q,view:s.view,total:s.total,rows:s.rows.filter(r=>r.e).length,sel:[...s.sel],cur:s.cur,flat:!!(s.q.trim()||s.flt.kind||s.flt.ext||s.flt.smin||s.flt.smax||s.flt.from||s.flt.to),fp:s.fp,pv:s.pv}}")


def rowp(name, p):
    """The row whose entry is called `name` (exact) on page p: the list is virtual, so it is scrolled into view first."""
    i = p.evaluate("n=>{const s=DITBrowser.state, sc=document.querySelector('#bw-ls');const i=s.rows.findIndex(r=>r.e&&r.e.name===n);if(i>=0&&!sc.classList.contains('grid'))sc.scrollTop=Math.max(0,i*(innerWidth<900?52:30)-150);return i}", name)
    assert i >= 0, "no row called " + name
    p.wait_for_timeout(150)
    return p.locator("#bw-r%d" % i)


def run():
    global pg
    pg = rig.page(1440, 900, "dark", mock=install)
    pg.evaluate("show('drives')"); pg.wait_for_selector(".dx-card"); pg.wait_for_timeout(500)

    def wait_rows(n=1):
        pg.wait_for_function if False else None
        for _ in range(60):
            if pg.locator("#bw-lb .bw-r[data-i], #bw-lb .bw-t[data-i]").count() >= n: return
            pg.wait_for_timeout(100)
        ck(False, "rows did not appear: " + str(pg.evaluate(ROWS)))

    def settle(ms=350):
        pg.wait_for_timeout(ms)

    def names():
        return pg.evaluate(NAMES)

    def row(name, page=None):
        """The row whose entry is called `name` (exact): the list is virtual, so it is scrolled into view first."""
        p = page or pg
        i = p.evaluate("n=>{const s=DITBrowser.state, sc=document.querySelector('#bw-ls');const i=s.rows.findIndex(r=>r.e&&r.e.name===n);if(i>=0&&!sc.classList.contains('grid'))sc.scrollTop=Math.max(0,i*(innerWidth<900?52:30)-150);return i}", name)
        assert i >= 0, "no row called " + name
        p.wait_for_timeout(150)
        return p.locator("#bw-r%d" % i)

    def shot(name):
        if not shots: return
        for th in ("dark", "light"):
            pg.evaluate("t=>DITTheme.set(t)", th); pg.wait_for_timeout(250)
            pg.screenshot(path=os.path.join(shots, "%s-%s-%d.png" % (name, th, pg.viewport_size["width"])))
        pg.evaluate("t=>DITTheme.set(t)", "dark"); pg.wait_for_timeout(120)

    def audit(tag):
        r = pg.evaluate(AUDIT); ck(not r["bad"] and not r["left"], "look A " + tag + " " + str(r))
        h = pg.evaluate(HALF); ck(not h, "complete boxes only " + tag + " " + str(h))

    def boxes():
        return pg.evaluate(BOXES)

    def same(a, b, tag, skip=()):
        moved = {k: (a[k], b.get(k)) for k in a if k in b and a[k] != b[k] and k not in skip}
        ck(not moved, "NO JUMPS " + tag + ": " + str(list(moved.items())[:4]))

    def key(k):
        pg.keyboard.press(k); settle(120)

    # ============ 1. open from the Drives tab; the drawer is a dialog, focus goes inside, Esc closes and gives focus back
    btn = pg.locator('[data-dx="browse-all"]')
    ck(btn.count() == 1, "the Drives tab has 'Browse all drives and cards'")
    btn.focus(); btn.click(); pg.wait_for_selector("#bw.on"); wait_rows(3); settle(500)
    ck(pg.get_attribute("#bw .dw-panel", "role") == "dialog" and pg.get_attribute("#bw .dw-panel", "aria-modal") == "true", "the browser is a modal dialog")
    ck(pg.evaluate("document.querySelector('#bw').contains(document.activeElement)"), "focus is inside the drawer")
    ck(pg.inner_text("#bw-h") == "Browse", pg.inner_text("#bw-h"))
    root_rows = pg.evaluate(ROWS)
    ck(len(root_rows) == 9, "root lists 3 drives + 6 copied cards: " + str(root_rows))
    ck(any("SONY-CARD-01" in r for r in root_rows) and any("EAGLE-SSD" in r for r in root_rows) and any("A01" in r for r in root_rows), root_rows)
    leds = pg.evaluate("[...document.querySelectorAll('#bw-lb .bw-r .dot')].map(d=>d.hasAttribute('data-on'))")
    ck(leds.count(True) == 1 and leds.count(False) >= 2, "one drive plugged in: " + str(leds))
    side = pg.inner_text("#bw-side").lower()
    ck("plugged in" in side and "not plugged in" in side and "archived list" in side and "copied cards" in side and "a01" in side, side)
    shot("root")
    audit("root")
    key("Escape"); settle(400)
    ck(pg.evaluate("document.querySelector('#bw').hidden") and pg.evaluate("document.activeElement.dataset.dx") == "browse-all", "Esc closes the drawer and gives focus back to its button")

    # ============ 2. open one plugged-in drive from its card
    pg.locator('.dx-card', has_text="SONY-CARD-01").locator('[data-dx="browse"]').click(); pg.wait_for_selector("#bw.on"); wait_rows(4); settle(600)
    s = st(pg); ck(s["src"] == {"t": "drive", "key": "U-SONY-CARD-01"} and s["path"] == "", s)
    n0 = names(); ck(n0[:4] == ["A001", "BIG", "DOCS", "MEDIA"], n0[:8])
    ck(pg.inner_text("#bw-note").strip().startswith("Plugged in"), pg.inner_text("#bw-note"))
    crumbs = pg.eval_on_selector_all("#bw-cr .bw-cb", "n=>n.map(x=>x.innerText)"); ck(crumbs == ["SONY-CARD-01"], crumbs)
    base = boxes()

    # ============ 3. tree: disclosure, keyboard, depth
    row("A001").locator('.bw-dc').click(); settle(500)
    nn = names(); ck("A001C001_261108_R1AB.mov" in nn and "SOUND" in nn, nn[:12])
    depth = pg.evaluate("()=>[...document.querySelectorAll('#bw-lb .bw-r[aria-level]')].slice(0,3).map(r=>r.getAttribute('aria-level'))"); ck(depth[0] == "1" and depth[1] == "2", depth)
    ck(row("A001").get_attribute("aria-expanded") == "true", "expanded state is exposed")
    same(base, boxes(), "expanding a folder")
    row("A001C001_261108_R1AB.mov").click(); settle(300)
    ck(pg.locator("#bw-pv .bw-pt").inner_text() == "A001C001_261108_R1AB.mov", pg.inner_text("#bw-pv"))

    # ============ 4. details pane
    pv = pg.inner_text("#bw-pv")
    for w in ("ProRes 422 HQ", "3840×2160 (4K UHD)", "23.98 fps", "0:42", "01:02:03:04", "Where is it now", "On SONY-CARD-01."):
        ck(w in pv, "pane shows " + w + " in " + pv[:300])
    ck(pg.locator("#bw-pv img.bw-big").count() == 1 and pg.evaluate("document.querySelector('#bw-pv img.bw-big').naturalWidth") > 0, "the offloaded clip shows its thumbnail")
    row("clip_without_facts.mp4").click(); settle(300)
    ck(pg.locator('[data-bw="probe"]').count() == 1 and "Reads this one file" in pg.inner_text("#bw-pv"), "a plugged-in file without facts offers the one-file read")
    pg.click('[data-bw="probe"]'); settle(500)
    ck("H.264" in pg.inner_text("#bw-pv") and pg.locator('[data-bw="probe"]').count() == 0 and any("probe=1" in c for c in CALLS), "probe fills the facts " + pg.inner_text("#bw-pv")[:200])
    row("SOUND").click(); settle(250)
    ck("Folder" in pg.inner_text("#bw-pv") and "5 files" in pg.inner_text("#bw-pv") and pg.locator('[data-bw="openfolder"]').count() == 1, pg.inner_text("#bw-pv"))
    shot("drive-list")

    # ============ 5. folders: dblclick enters, crumbs, history, up
    row("SOUND").dblclick(); settle(500)
    s = st(pg); ck(s["path"] == "A001/SOUND", s)
    crumbs = pg.eval_on_selector_all("#bw-cr .bw-cb", "n=>n.map(x=>x.innerText)"); ck(crumbs == ["SONY-CARD-01", "A001", "SOUND"], crumbs)
    ck(names() == ["S01T01.wav", "S01T02.wav", "S01T03.wav", "S01T04.wav", "S01T05.wav"], names())
    pg.click('[data-bw="up"]'); settle(400); ck(st(pg)["path"] == "A001", st(pg))
    pg.click('[data-bw="back"]'); settle(400); ck(st(pg)["path"] == "A001/SOUND", st(pg))
    pg.click('[data-bw="fwd"]'); settle(400); ck(st(pg)["path"] == "A001", st(pg))
    pg.click('#bw-cr .bw-cb >> nth=0'); settle(400); ck(st(pg)["path"] == "", st(pg))
    pg.keyboard.press("Meta+["); settle(400); ck(st(pg)["path"] == "A001", "Cmd+[ is Back " + str(st(pg)))
    pg.evaluate("document.querySelector('#bw-ls').focus()"); pg.keyboard.press("Meta+ArrowUp"); settle(400); ck(st(pg)["path"] == "", "Cmd+Up is Up " + str(st(pg)))

    # ============ 6. grid with thumbnails
    row("A001").dblclick(); settle(500)
    b_list = boxes()
    pg.click('[data-bw="view"][data-v="grid"]'); settle(500)
    ck(pg.get_attribute('[data-bw="view"][data-v="grid"]', "aria-pressed") == "true" and pg.get_attribute('[data-bw="view"][data-v="list"]', "aria-pressed") == "false", "view toggle state")
    ck(pg.locator("#bw-lb .bw-t[data-i]").count() >= 12, pg.locator("#bw-lb .bw-t").count())
    th = pg.evaluate("()=>[...document.querySelectorAll('#bw-lb .bw-t img.bw-big')].map(i=>[i.naturalWidth>0,i.closest('.bw-t').innerText.trim().split('\\n')[0]])")
    ck(th and th[0][0] and th[0][1].startswith("A001C001_26110"), "the grid shows the clip thumbnail " + str(th))
    ck(pg.locator("#bw-lb .bw-t svg.bw-bigic").count() >= 3, "files without a thumbnail show their type glyph")
    same(b_list, boxes(), "switching to Grid", skip=(".bw-lh",))
    pg.evaluate("document.querySelector('#bw-ls').focus()"); key("Home"); c0 = st(pg)["cur"]; key("ArrowRight"); c1 = st(pg)["cur"]; key("ArrowDown"); c2 = st(pg)["cur"]
    cols = pg.evaluate("DITBrowser.state.gcols"); ck(c0 != c1 and c1 != c2 and cols >= 2, (c0, c1, c2, cols))
    ix = lambda k: pg.evaluate("k=>DITBrowser.state.rows.findIndex(r=>r.e&&(DITBrowser.state.src.t+'')&&('d:'+DITBrowser.state.src.key+'|'+r.e.path)===k)", k)
    ck(ix(c2) - ix(c1) == cols, ("ArrowDown moves one grid row", ix(c0), ix(c1), ix(c2), cols))
    shot("drive-grid")
    pg.click('[data-bw="view"][data-v="list"]'); settle(400)
    ck(pg.evaluate("JSON.parse(localStorage.getItem('dit-bw')).view") == "list", "the view is remembered")

    # ============ 7. search: scopes, flat results, show in folder
    base = boxes()
    pg.fill("#bw-q", "A001C00"); settle(900)
    s = st(pg); ck(s["flat"] and s["total"] == 9, s)
    ck("in SONY-CARD-01 / A001" in pg.inner_text("#bw-cr") or "in SONY-CARD-01" in pg.inner_text("#bw-cr"), pg.inner_text("#bw-cr"))
    hdr = pg.eval_on_selector_all("#bw-lh [role=columnheader]", "n=>n.map(x=>x.innerText.trim())"); ck("drive" in [h.lower() for h in hdr] and "folder" in [h.lower() for h in hdr], hdr)
    same(base, boxes(), "typing a search", skip=(".bw-lh",))
    pg.click('[data-bw="scope"][data-s="all"]'); settle(700)
    s = st(pg); ck(s["total"] >= 9, s)
    pg.click('[data-bw="scope"][data-s="drive"]'); settle(700); ck(st(pg)["total"] == 9, st(pg))
    pg.locator('#bw-lb .bw-r').first.click(); settle(250)
    ck(pg.locator('[data-bw="reveal"]').count() == 1, "a search hit offers 'Show in its folder'")
    pg.click('[data-bw="reveal"]'); settle(700)
    s = st(pg); ck(not s["flat"] and s["path"] == "A001" and len(s["sel"]) == 1, s)
    pg.fill("#bw-q", "zzzznothing"); settle(900)
    ck("Nothing matches" in pg.inner_text("#bw-lb") and st(pg)["total"] == 0, pg.inner_text("#bw-lb"))
    pg.keyboard.press("Escape"); settle(400); ck(st(pg)["q"] == "" and not st(pg)["flat"] and not pg.evaluate("document.querySelector('#bw').hidden"), "Esc clears the search first, it does not close the drawer")

    # ============ 8. filters
    pg.click('[data-bw="scope"][data-s="drive"]'); pg.click('[data-bw="filter"]'); settle(800)
    ck(not pg.evaluate("document.querySelector('#bw-fp').hidden"), "filter panel opens")
    chips = pg.eval_on_selector_all("#bw-fp .bw-fc", "n=>n.map(x=>x.innerText.replace(/\\s+/g,' '))"); ck(any(c.startswith("Video") for c in chips) and any(c.startswith("Sound") for c in chips) and any(c.startswith("Pictures") for c in chips), chips)
    vid = [c for c in chips if c.startswith("Video")][0]
    base = boxes()
    pg.click('#bw-fp .bw-fc:has-text("Video")'); settle(900)
    s = st(pg); ck(s["flat"] and s["total"] == int(vid.split()[-1].replace(",", "")), (s, vid))
    ck(all(n.lower().endswith((".mov", ".mp4")) for n in names()), names()[:6])
    same(base, boxes(), "choosing a kind chip (the panel floats over the list)", skip=(".bw-lh",))
    chips = pg.eval_on_selector_all("#bw-fp .bw-fc", "n=>n.map(x=>x.innerText.replace(/\\s+/g,' '))"); ck(any(".mp4" in c for c in chips) and not any(".wav" in c for c in chips), "extension chips follow the kind: " + str(chips))
    pg.click('#bw-fp .bw-fc:has-text(".mp4")'); settle(800); ck(st(pg)["total"] == 1, st(pg))
    pg.click('#bw-fp .bw-fc:has-text(".mp4")'); settle(600)
    pg.fill("#bw-smin", "2"); settle(900); ck(st(pg)["total"] == 1 and names() == ["A001C001_261108_R1AB.mov"], (st(pg), names()))
    pg.fill("#bw-smin", ""); settle(700)
    pg.fill("#bw-dfrom", "2026-11-08"); settle(900); t8 = st(pg)["total"]; ck(0 < t8 < int(vid.split()[-1].replace(",", "")), ("date filter narrows", t8))
    chiptxt = pg.inner_text("#bw-cr"); ck("Video" in chiptxt and "2026-11-08" in chiptxt, chiptxt)
    pg.click('#bw-cr [data-k="date"]'); settle(800); ck(st(pg)["total"] == int(vid.split()[-1].replace(",", "")), "removing the date chip: " + str(st(pg)))
    shot("filters")
    audit("filter panel open")
    pg.keyboard.press("Escape"); settle(300); ck(pg.evaluate("document.querySelector('#bw-fp').hidden") and pg.evaluate("document.activeElement.dataset.bw") == "filter", "Esc closes the panel and returns focus to Filter")
    pg.click('#bw-cr [data-bw="clearflt"]'); settle(700); ck(not st(pg)["flat"], st(pg))

    # ============ 9. sort
    pg.click('[data-bw="sortmenu"]'); settle(200); ck(pg.locator("#bw-menu .bw-mi").count() >= 7, "sort menu")
    pg.click('#bw-menu .bw-mi:has-text("Size")'); settle(300); pg.click('[data-bw="sortmenu"]'); pg.click('#bw-menu .bw-mi:has-text("Descending")'); settle(400)
    nm = names(); ck(nm[0] == "SOUND" and "A001C001_261108_R1AB.mov" in nm, nm[:6])
    files_only = [n for n in nm if "." in n]; ck(files_only[0] == "A001C001_261108_R1AB.mov", ("largest file first", files_only[:3]))
    pg.click('#bw-lh [data-s="name"]'); settle(300); ck(pg.get_attribute('#bw-lh [data-s="name"]', "aria-sort") == "ascending", "header click sorts")
    pg.click('#bw-lh [data-s="name"]'); settle(300); ck(pg.get_attribute('#bw-lh [data-s="name"]', "aria-sort") == "descending", "second click reverses")
    pg.click('#bw-lh [data-s="name"]'); settle(300)

    # ============ 10. keyboard
    pg.click('#bw-cr .bw-cb >> nth=0'); settle(500)
    pg.evaluate("document.querySelector('#bw-ls').focus()")
    key("Home"); a = st(pg)["cur"]; key("End"); z = st(pg)["cur"]; ck(a != z, "Home / End")
    key("Home"); key("ArrowDown"); key("ArrowDown"); key("Shift+ArrowDown"); ck(len(st(pg)["sel"]) == 2, "Shift+Arrow extends the selection " + str(st(pg)["sel"]))
    pg.keyboard.press("Meta+a"); settle(150); ck(len(st(pg)["sel"]) == st(pg)["rows"], "Cmd+A selects all")
    ck("items selected" in pg.inner_text("#bw-pv") and "selected" in pg.inner_text("#bw-st"), pg.inner_text("#bw-st"))
    key("Home"); pg.keyboard.type("me"); settle(200); ck(st(pg)["cur"].endswith("|MEDIA") or "MEDIA" in st(pg)["cur"], "type to select: " + str(st(pg)["cur"]))
    key("ArrowRight"); settle(500); ck("LUT.cube" in names(), "Right arrow opens a folder inline " + str(names()[:8]))
    key("ArrowLeft"); settle(300); ck("LUT.cube" not in names(), "Left arrow closes it")
    key("Enter"); settle(600); ck(st(pg)["path"] == "MEDIA", "Enter opens the folder " + str(st(pg)))
    pv_before = pg.evaluate("DITBrowser.state.pv"); key("Space"); ck(pg.evaluate("DITBrowser.state.pv") != pv_before, "Space shows or hides the details pane"); key("Space")
    pg.keyboard.press("Meta+f"); ck(pg.evaluate("document.activeElement.id") == "bw-q", "Cmd+F focuses the search")
    pg.keyboard.press("Escape"); pg.evaluate("document.querySelector('#bw-ls').focus()"); pg.keyboard.press("/"); ck(pg.evaluate("document.activeElement.id") == "bw-q", "/ focuses the search")
    pg.keyboard.press("Escape")
    # tab stays inside
    for _ in range(60):
        pg.keyboard.press("Tab")
        if not pg.evaluate("document.querySelector('#bw').contains(document.activeElement)"): break
    ck(pg.evaluate("document.querySelector('#bw').contains(document.activeElement)"), "Tab never leaves the drawer")

    # ============ 11. right-click menu, copy, pin, CSV
    pg.click('[data-bw="up"]'); settle(500)
    row("MEDIA").click(button="right"); settle(250)
    items = pg.eval_on_selector_all("#bw-menu .bw-mi", "n=>n.map(x=>x.innerText.trim())"); ck("Open" in items and "Pin folder" in items and "Copy path" in items, items)
    pg.click('#bw-menu .bw-mi:has-text("Pin folder")'); settle(300)
    ck(pg.locator("#bw-side .bw-fv").count() == 1 and "MEDIA" in pg.inner_text("#bw-side"), "pinned folder is in the sidebar")
    ck(pg.evaluate("JSON.parse(localStorage.getItem('dit-bw')).favs.length") == 1, "pins are remembered")
    pg.locator("#bw-side .bw-fv .bw-si").click(); settle(500); ck(st(pg)["path"] == "MEDIA", "a pin opens its folder")
    pg.click('[data-bw="viewmenu"]'); settle(200)
    with pg.expect_download() as dl:
        pg.click('#bw-menu .bw-mi:has-text("CSV")')
    ck(dl.value.suggested_filename == "dit-file-list.csv", dl.value.suggested_filename)
    csv = open(dl.value.path()).read(); ck(csv.splitlines()[0].startswith('"Name"') and "LUT.cube" in csv, csv[:200])
    pg.click("#bw-side .bw-fv .bw-x"); settle(250); ck(pg.locator("#bw-side .bw-fv").count() == 0, "unpin")

    # ============ 12. a big folder: virtual rows and the 500 cap
    pg.locator("#bw-side").get_by_role("button", name="SONY-CARD-01").first.click(); settle(500)
    row("BIG").dblclick(); settle(900)
    n_dom = pg.locator("#bw-lb .bw-r").count(); ck(n_dom < 80, "only the rows in view exist: " + str(n_dom))
    ck(st(pg)["rows"] == 500, "500 files shown in a level: " + str(st(pg)["rows"]))
    pg.evaluate("document.querySelector('#bw-ls').scrollTop=1e9"); settle(400)
    ck("first 500" in pg.inner_text("#bw-lb"), "the cap is explained: " + pg.inner_text("#bw-lb")[-200:])
    pg.fill("#bw-q", "f01"); settle(1000); s = st(pg); ck(s["flat"] and 100 <= s["total"] <= 400, ("search reaches past the 500 shown", s))
    pg.fill("#bw-q", ""); settle(500)

    # ============ 13. an unplugged drive is browsed from its saved list
    pg.locator("#bw-side").get_by_role("button", name="EAGLE-SSD").first.click(); settle(700)
    note = pg.inner_text("#bw-note"); ck("Not plugged in" in note and "saved list" in note, note)
    ck(pg.evaluate("!document.querySelector('#bw-note .dot').hasAttribute('data-on')"), "LED is off")
    row("2026-09-FIRST").dblclick(); settle(500); row("DAY01").dblclick(); settle(500)
    row("A001C001_260915_F1ST.mov").click(); settle(300)
    pv = pg.inner_text("#bw-pv"); ck("On EAGLE-SSD, not plugged in" in pv and pg.locator('[data-bw="probe"]').count() == 0, pv[:300])
    pg.click('#bw-cr .bw-cb >> nth=0'); settle(400); row("2026-10-OLD").dblclick(); settle(400); row("graphics").dblclick(); settle(400); row("logo.png").click(); settle(300)
    ck("Plug the drive in" in pg.inner_text("#bw-pv"), "a picture without saved details says to plug the drive in: " + pg.inner_text("#bw-pv")[-200:])
    shot("offline-drive")
    audit("offline")

    # ============ 14. an archived list is read-only and says so; search can include it
    pg.locator("#bw-side").get_by_role("button", name="2026-10-OLD-SPOT").click(); settle(700)
    note = pg.inner_text("#bw-note"); ck("Archived list" in note and "read only" in note, note)
    ck(any("2026-10-OLD" in n for n in names()), names())
    row("2026-10-OLD").dblclick(); settle(500); row("notes.txt").click(); settle(300)
    ck("Only in the archived list" in pg.inner_text("#bw-pv") or "archived" in pg.inner_text("#bw-pv").lower(), pg.inner_text("#bw-pv")[:300])
    pg.locator("#bw-side").get_by_role("button", name="All drives and cards").click(); settle(500)
    pg.fill("#bw-q", "A001C01"); settle(900); live_total = st(pg)["total"]
    pg.click('[data-bw="filter"]'); settle(300); ck(pg.is_checked("#bw-inc"), "archived lists are included by default")
    pg.uncheck("#bw-inc"); settle(900); ck(st(pg)["total"] < live_total, ("archives off drops the archived hits", live_total, st(pg)["total"]))
    pg.check("#bw-inc"); settle(900); ck(st(pg)["total"] == live_total, "archives on again")
    ck(any("archived" in r.lower() for r in pg.evaluate(ROWS)) or pg.locator("#bw-lb .bw-r").count() > 0, "rows")
    pg.keyboard.press("Escape"); pg.fill("#bw-q", ""); settle(400)

    # ============ 15. a copied card (real route, real thumbnail)
    pg.locator("#bw-side").get_by_role("button", name="A01").first.click(); settle(900)
    ck(st(pg)["src"]["t"] == "card", st(pg)["src"])
    ck("Copied card" in pg.inner_text("#bw-note"), pg.inner_text("#bw-note"))
    nm = names(); ck("PRIVATE" in nm, nm)
    row("PRIVATE").locator(".bw-dc").click(); settle(500)
    pg.keyboard.press("ArrowDown"); pg.evaluate("document.querySelector('#bw-ls').focus()")
    pg.fill("#bw-q", "C0001"); settle(900); ck(st(pg)["total"] == 1, "search inside a card is local: " + str(st(pg)))
    pg.locator('#bw-lb .bw-r').first.click(); settle(300)
    pv = pg.inner_text("#bw-pv"); ck("3840×2160" in pv and "XAVC" in pv and "Copy A" in pv and "Copy B" in pv and "Copied from the card A01" in pv, pv[:400])
    ck(pg.evaluate("document.querySelector('#bw-pv img.bw-big') && document.querySelector('#bw-pv img.bw-big').naturalWidth>0"), "the copied card clip shows its real thumbnail")
    pg.fill("#bw-q", ""); settle(500)
    row("PRIVATE").dblclick(); settle(400); row("M4ROOT").dblclick(); settle(400); row("CLIP").dblclick(); settle(500)
    ck(st(pg)["path"] == "PRIVATE/M4ROOT/CLIP" and st(pg)["rows"] == 3, st(pg))
    pg.click('[data-bw="view"][data-v="grid"]'); settle(600)
    th = pg.evaluate("()=>[...document.querySelectorAll('#bw-lb .bw-t')].map(t=>[!!t.querySelector('img.bw-big'),t.querySelector('img.bw-big')?t.querySelector('img.bw-big').naturalWidth>0:false])")
    ck(len(th) == 3 and th[0] == [True, True] and th[1][0] is False, "the first clip of the copied card has its real thumbnail, the others a glyph: " + str(th))
    fill = pg.evaluate("()=>{const sc=document.querySelector('#bw-ls'),t=[...document.querySelectorAll('#bw-lb .bw-t')];const r=t[t.length-1].getBoundingClientRect(),s=sc.getBoundingClientRect();return [Math.round(r.right),Math.round(s.right),DITBrowser.state.gcols]}")
    shot("card-grid")
    pg.click('[data-bw="view"][data-v="list"]'); settle(300)
    pg.click('#bw-cr .bw-cb >> nth=0'); settle(400)
    pg.click('[data-bw="view"][data-v="grid"]'); settle(500)
    pg.fill("#bw-q", "A001C0"); pg.click('[data-bw="scope"][data-s="all"]'); settle(900)
    ck(pg.evaluate("()=>{const sc=document.querySelector('#bw-ls'),t=[...document.querySelectorAll('#bw-lb .bw-t')].filter(x=>x.dataset.i!==undefined);if(t.length<4)return false;const cols=DITBrowser.state.gcols;const row1=t.slice(0,cols);const last=row1[row1.length-1].getBoundingClientRect(),s=sc.getBoundingClientRect();return (s.left+sc.clientWidth)-last.right<=14}"), "grid tiles share the full width (no empty strip): " + str(fill))
    pg.fill("#bw-q", ""); settle(500); pg.click('[data-bw="view"][data-v="list"]'); settle(300)

    # ============ 16. no jumps across a series of actions
    pg.locator("#bw-side").get_by_role("button", name="SONY-CARD-01").first.click(); settle(500)
    base = boxes()
    for step in ("click row", "arrow", "dbl", "back", "sort", "pane", "search", "clear", "filter", "chip", "close filter", "grid", "list"):
        if step == "click row": pg.locator('#bw-lb .bw-r').nth(1).click()
        elif step == "arrow": pg.evaluate("document.querySelector('#bw-ls').focus()"); pg.keyboard.press("ArrowDown")
        elif step == "dbl": row("DOCS").dblclick()
        elif step == "back": pg.click('[data-bw="back"]')
        elif step == "sort": pg.click('#bw-lh [data-s="size"]')
        elif step == "pane": pg.click('[data-bw="info"]'); pg.click('[data-bw="info"]')
        elif step == "search": pg.fill("#bw-q", "A001")
        elif step == "clear": pg.fill("#bw-q", "")
        elif step == "filter": pg.click('[data-bw="filter"]')
        elif step == "chip": pg.click('#bw-fp .bw-fc:has-text("Sound")')
        elif step == "close filter": pg.click('[data-bw="fdone"]'); pg.click('#bw-cr [data-bw="clearflt"]')
        elif step == "grid": pg.click('[data-bw="view"][data-v="grid"]')
        elif step == "list": pg.click('[data-bw="view"][data-v="list"]')
        settle(550)
        same(base, boxes(), "after '" + step + "'", skip=(".bw-lh",))

    # ============ 17. look A, complete boxes, no dialogs
    audit("final")
    ck(not pg.dialogs, "no native dialog " + str(pg.dialogs))
    for t in ("dark", "light"):
        pg.evaluate("t=>DITTheme.set(t)", t); pg.wait_for_timeout(200)
        c = pg.evaluate("()=>{const g=(s,p)=>getComputedStyle(document.querySelector(s))[p];return [g('#bw .dw-panel','backgroundColor'),g('.bw-r','color')]}")
        ck(c[0] != "rgba(0, 0, 0, 0)", ("themed", t, c))
    pg.evaluate("t=>DITTheme.set(t)", "dark")
    # selected tabs are solid cyan, complete boxes
    sel = pg.evaluate("()=>{const b=document.querySelector('.bw-views button[aria-pressed=true]');const c=getComputedStyle(b);return [c.backgroundColor,c.borderTopWidth,c.borderRightWidth,c.borderBottomWidth,c.borderLeftWidth,getComputedStyle(document.documentElement).getPropertyValue('--accent').trim()]}")
    ck(sel[1:5] == ["1px"] * 4 and sel[0] != "rgba(0, 0, 0, 0)", sel)

    # ============ 18. close and the console
    pg.keyboard.press("Escape"); settle(500)
    ck(pg.evaluate("document.querySelector('#bw').hidden") or pg.evaluate("!document.querySelector('#bw').classList.contains('on')"), "closed")
    ck(not pg.errs, "console errors: " + str(pg.errs[:4]))
    return pg


try:
    pg = run()
    # ============ 19. phone: 390 px
    ph = rig.page(390, 844, "dark", mock=install)
    pg = ph
    ph.evaluate("show('drives')"); ph.wait_for_selector(".dx-card"); ph.wait_for_timeout(400)
    ph.locator('.dx-card', has_text="SONY-CARD-01").locator('[data-dx="browse"]').click(); ph.wait_for_selector("#bw.on"); ph.wait_for_timeout(900)
    ck(ph.evaluate("document.documentElement.scrollWidth<=innerWidth+1 && document.querySelector('#bw .dw-panel').scrollWidth<=innerWidth+1"), "no sideways scroll at 390")
    ck(ph.is_visible('[data-bw="places"].bw-places'), "Places button on a phone")
    ck(ph.evaluate("getComputedStyle(document.querySelector('#bw-lb .bw-nm')).flexDirection") == "column" and ph.evaluate("document.querySelector('#bw-lb .bw-nm small')!==null"), "a phone row is two lines: the name, then kind, size and date")
    tb = ph.evaluate("document.querySelector('.bw-tools').getBoundingClientRect().height"); ck(tb <= 230, "the toolbar takes at most 230 px on a phone: " + str(tb))
    ck(not ph.is_visible("#bw-side") or ph.evaluate("document.querySelector('#bw-side').getBoundingClientRect().right<=0"), "places are tucked away until asked")
    ph.click('.bw-places'); ph.wait_for_timeout(400); ck(ph.evaluate("document.querySelector('#bw-side').getBoundingClientRect().left>=0"), "Places slide over the list")
    ph.screenshot(path=os.path.join(shots, "places-dark-390.png")) if shots else None
    ph.locator("#bw-side").get_by_role("button", name="EAGLE-SSD").first.click(); ph.wait_for_timeout(700)
    ck(not ph.evaluate("document.querySelector('.bw-main').classList.contains('side-open')"), "picking a place closes the sheet")
    rowp("_exports", ph).click(); ph.wait_for_timeout(600)
    ck(ph.evaluate("DITBrowser.state.path") == "_exports", "one tap opens a folder on a phone")
    rowp("final-v1.mov", ph).click(); ph.wait_for_timeout(500)
    ck(ph.is_visible("#bw-pv") and "final-v1.mov" in ph.inner_text("#bw-pv"), "one tap on a file shows its details over the list")
    ck(ph.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), "no sideways scroll with the details")
    if shots:
        for th in ("dark", "light"):
            ph.evaluate("t=>DITTheme.set(t)", th); ph.wait_for_timeout(250); ph.screenshot(path=os.path.join(shots, "details-%s-390.png" % th))
    ph.click('[data-bw="pvx"]'); ph.wait_for_timeout(300); ck(not ph.is_visible("#bw-pv"), "'← Files' goes back to the list")
    if shots:
        for th in ("dark", "light"):
            ph.evaluate("t=>DITTheme.set(t)", th); ph.wait_for_timeout(250); ph.screenshot(path=os.path.join(shots, "list-%s-390.png" % th))
    ph.click('[data-bw="view"][data-v="grid"]'); ph.wait_for_timeout(500)
    if shots:
        ph.evaluate("t=>DITTheme.set(t)", "light"); ph.wait_for_timeout(250); ph.screenshot(path=os.path.join(shots, "grid-light-390.png")); ph.evaluate("t=>DITTheme.set(t)", "dark")
    ph.click('[data-bw="filter"]'); ph.wait_for_timeout(500)
    ck(ph.evaluate("(()=>{const r=document.querySelector('#bw-fp').getBoundingClientRect();return r.left>=0&&r.right<=innerWidth+1})()"), "filter panel fits 390")
    if shots:
        ph.screenshot(path=os.path.join(shots, "filters-dark-390.png"))
    ck(ph.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), "no sideways scroll with filters")
    a = ph.evaluate(AUDIT); ck(not a["bad"] and not a["left"], "look A at 390 " + str(a))
    ck(not ph.errs, "console errors at 390: " + str(ph.errs[:4]))
finally:
    rig.close()
print("checks:", N[0], "failures:", len(FAILS), "browser instances: 1")
for f in FAILS:
    print(" -", f)
sys.exit(1 if FAILS else 0)
