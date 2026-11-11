"""Headless UI check for the Drives tab (UI round 2, feature/ui2-drives). ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest.
The REAL server and page run on a private data folder seeded by tests/ui_drives_tab_seed.py (plain folders stand in for drives; no disk image, no real volume, DIT_VOLUMES is an empty temp folder).
The API of feature/ui2-api is MOCKED in the page with Playwright routes, exactly as the contract at the top of ui/drives-tab.js says:
  GET /api/index/<drive>/archives · archive= on browse and search · include_archives=1 · media facts on file rows · POST /api/index/<drive>/reindex {mode, project} · GET/POST /api/drives/* (remembered list).
Checks: cards (left-aligned, Browse · History · Re-index · Remove, plain dates and words, "backup drive" for a remembered backup), the Re-index popover (exact texts, two equal boxed buttons, Esc / outside click / Cancel,
New project asks for the project, the right POST bodies), the file drawer (icons, codec / length / size, a thumbnail for an offloaded file, "On <drive>, not plugged in", History in words, archived indexes browsable and searchable),
search with and without archives, Remove + Undo, Forget, the system-drives line under the remembered list, NO JUMPS (box measurements before / after every state change), look A on every new element, no native dialog,
no console error, 390 px without sideways scroll. Screenshots (dark + light, 1440 and 390) go to SHOT_DIR.
usage: DIT_VENV_PY=<server python> python3 tests/ui_drives_tab.py SHOT_DIR      (the python that runs this needs Playwright)"""
import base64, json, os, struct, subprocess, sys, tempfile, urllib.request, zlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for, quiet_first_run
PORT = int(os.environ.get("DIT_TEST_PORT", 2731))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uidtab-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uidtabvols-", dir=SANDBOX)
scratch = os.path.join(root, "fake-mounts")
py = os.environ.get("DIT_VENV_PY", sys.executable)
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40, DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
quiet_first_run(env["DIT_STATE_DIR"])
here = os.path.dirname(os.path.abspath(__file__))
subprocess.run([py, os.path.join(here, "ui_drives_tab_seed.py"), scratch], env=env, check=True)
srv = subprocess.Popen([py, os.path.join(here, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def png(w, h):                                              # a small gradient picture standing in for the thumbnail of a file DIT+ offloaded
    raw = b"".join(b"\x00" + b"".join(bytes((40 + x * 150 // w, 90 + y * 100 // h, 160)) for x in range(w)) for y in range(h))
    ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")


KNOWN = [{"drive_key": "U-ARCH05", "name": "ARCH05", "size": 2_000_000_000_000, "fs": "HFS+", "role": "target", "chosen_at": "2026-11-05T09:02:00", "attached": False},
         {"drive_key": "k-old", "name": "SONY_A000_CARD", "size": 256_000_000_000, "fs": "exFAT", "role": "card", "chosen_at": "2026-11-05T09:00:00", "attached": False},
         {"drive_key": "k-studio_sys_01", "name": "STUDIO-SYS-01", "size": 2_000_000_000_000, "fs": "APFS", "role": "ignore", "chosen_at": "2026-11-05T09:05:00", "attached": True, "card_allowed": False,
          "card_blocked_why": "STUDIO-SYS-01 is an archive drive, so it can never be a camera card."}]
M = {"known": [dict(x) for x in KNOWN], "calls": [], "api": True}
THUMB = png(64, 36)


def facts(r):
    """What the real server sends for a file DIT+ offloaded (dit/mediafacts.known): facts {codec, duration, width, height, resolution, res_label, fps, audio} and a thumb url. The seed has no offload records, so this is laid over the REAL rows."""
    n = r.get("name") or str(r.get("path", "")).split("/")[-1]
    if n.lower().endswith(".mov"):
        r["facts"] = {"codec": "ProRes 422 HQ", "duration": 42, "width": 3840, "height": 2160, "resolution": "3840x2160", "res_label": "4K UHD", "fps": 23.976, "audio": None, "timecode": "01:02:03:04", "source": "offload"}
    elif n.lower().endswith(".wav"):
        r["facts"] = {"codec": "PCM 24-bit", "duration": 95, "width": None, "height": None, "resolution": None, "fps": None, "audio": "PCM 24-bit · 2 ch · 48 kHz", "source": "offload"}
    if n.startswith("A001C001_261108") or n == "CLIP1.mov":
        r["thumb"] = "/__mock/thumb.png"
    return r


HALF = """()=>{const bad=[];document.querySelectorAll('.dwr *').forEach(e=>{const cs=getComputedStyle(e);if(cs.display==='none')return;const K=['Top','Right','Bottom','Left'];const w=K.map(k=>cs['border'+k+'Style']==='none'?0:parseFloat(cs['border'+k+'Width']));const n=w.filter(x=>x>0).length;if(n&&n<4){const pc=getComputedStyle(e.parentElement);const full=K.every(k=>pc['border'+k+'Style']!=='none'&&parseFloat(pc['border'+k+'Width'])>0);if(!(full&&n===1&&w[2]>0)&&!e.matches('.dw-panel'))bad.push(e.tagName+'.'+e.className+' '+w)}});return bad.slice(0,8)}"""


def install(pg):
    def known(route):
        req = route.request; url = req.url.split("/api/drives/")[1]; M["calls"].append((req.method, url, req.post_data))
        if req.method == "GET":
            return route.fulfill(json=M["known"] if url in ("known", "all") else [])      # /all answers in the old shape here; the page maps it (the real all-drives shape has its own script, tests/ui_alldrives.py)
        key, act = url.split("/")
        if act == "forget":
            M["known"] = [x for x in M["known"] if x["drive_key"] != key]
        route.fulfill(json={"ok": True})

    def archives(route):                                    # the REAL route, except in the "older server" phase
        if M["api"]:
            return route.continue_()
        route.fulfill(json={"error": "not found"}, status=404)

    def browse(route):                                      # real browse, with the offload facts laid over its rows
        r = route.fetch(); j = r.json(); j["files"] = [facts(dict(f)) for f in j.get("files", [])]
        route.fulfill(json=j)

    def search(route):
        r = route.fetch(); j = r.json(); j["results"] = [facts(dict(x)) for x in j.get("results", [])]
        route.fulfill(json=j)

    def probe(route):                                       # a plugged-in file with no saved facts: the page asks the server to read that one file (mocked: no drive is read)
        M["calls"].append(("GET", route.request.url.split("/api/")[1], None))
        r = route.fetch(); j = r.json(); j["facts"] = {"codec": "H.264", "duration": 7, "width": 1920, "height": 1080, "resolution": "1920x1080", "fps": 25, "audio": None, "source": "probe"}
        j["probe"] = j["facts"]; route.fulfill(json=j)

    def reindex(route):
        M["calls"].append(("POST", route.request.url.split("/api/")[1], route.request.post_data)); route.fulfill(json={"ok": True})

    pg.route("**/api/drives/**", known); pg.route("**/api/index/*/archives", archives); pg.route("**/api/index/browse*", browse); pg.route("**/api/index/search*", search)
    pg.route("**/api/index/file*", probe)
    pg.route("**/api/index/*/reindex", reindex); pg.route("**/__mock/thumb.png", lambda r: r.fulfill(body=THUMB, content_type="image/png"))


AUDIT = """()=>{
  const bad=[], left=[]; const rad=(cs)=>['borderTopLeftRadius','borderTopRightRadius','borderBottomLeftRadius','borderBottomRightRadius'].some(k=>parseFloat(cs[k])>0);
  const mine=document.querySelectorAll('#dx-root *, #dx-pop *, #dx-pop, #dx-dr *, #dx-dr, #dx-sd *, #dx-sd, #dv-panel *');
  mine.forEach(e=>{ const cs=getComputedStyle(e); if(cs.display==='none')return;
    if(rad(cs)&&!e.matches('i.dot'))bad.push(e.tagName+'.'+e.className+' '+cs.borderTopLeftRadius);
    ['::before','::after'].forEach(p=>{const c2=getComputedStyle(e,p); if(c2.content&&c2.content!=='none'&&rad(c2))bad.push(e.tagName+'.'+e.className+p)});
    const lw=parseFloat(cs.borderLeftWidth), rw=parseFloat(cs.borderRightWidth);
    if(cs.borderLeftStyle!=='none'&&lw>=2&&lw>rw&&!e.matches('.dw-panel'))left.push(e.tagName+'.'+e.className+' left '+lw);
    if(/inset\\s+-?[1-9]\\d*px\\s+0(px)?\\s+0/.test(cs.boxShadow))left.push(e.tagName+'.'+e.className+' inset shadow');
  }); return {bad:[...new Set(bad)].slice(0,10), left:[...new Set(left)].slice(0,10)};}"""
# every structural box of the page, keyed by tag + class + data attrs; y includes the scroll of the page only
BOXES = """(sel)=>{const o={}; document.querySelectorAll(sel).forEach((e,i)=>{const r=e.getBoundingClientRect(); const k=e.tagName+'.'+String(e.className).split(' ')[0]+'|'+(e.dataset.key||e.id||e.dataset.dx||i); o[k]=[Math.round(r.x),Math.round(r.y+scrollY),Math.round(r.width),Math.round(r.height)];}); return o;}"""

out = {"ok": False, "browser_instances": 1, "checks": 0}
SEL = "#dx-root h2, #dx-root .dx-card, #dx-root .dx-card *, #dx-root .ixbar, #dx-root .dx-fd, #dx-root .dx-hint, #dx-root .dx-slot, #dx-root #dv-panel"


def ck(cond, msg):
    out["checks"] += 1
    assert cond, msg


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    call("POST", "/project", {"name": "2026-11-XYZ-DEMO", "client": "XYZ", "daily_gb": 200})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1440, "height": 900}); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:300]))
        pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        install(pg)

        def shot(name):
            if shots:
                for th in ("dark", "light"):
                    pg.evaluate("t=>DITTheme.set(t)", th); pg.wait_for_timeout(300)
                    pg.screenshot(path=os.path.join(shots, "%s-%s-%d.png" % (name, th, pg.viewport_size["width"])))
                pg.evaluate("t=>DITTheme.set(t)", "dark"); pg.wait_for_timeout(120)

        def audit(tag):
            r = pg.evaluate(AUDIT); ck(not r["bad"] and not r["left"], "look A " + tag + " " + str(r))
            h = pg.evaluate(HALF); ck(not h, "drawer borders are complete boxes or none, never half: " + tag + " " + str(h))

        def boxes(sel=SEL):
            return pg.evaluate(BOXES, sel)

        def same(a, c, tag, skip=()):
            moved = {k: (a[k], c.get(k)) for k in a if k in c and a[k] != c[k] and not any(k.startswith(s) for s in skip)}
            ck(not moved, "NO JUMPS " + tag + ": " + str(list(moved.items())[:4]))

        def card(name):
            return pg.locator(".dx-card", has_text=name).first

        def key(name):
            return "U-" + name

        def go():
            pg.evaluate("show('drives')"); pg.wait_for_selector(".dx-card"); pg.wait_for_selector("#dv-panel .dv-row, #dv-panel .muted", timeout=15000); pg.wait_for_timeout(700)

        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.wait_for_timeout(1500)
        pg.evaluate("sessionStorage.setItem('dit-ready-seen','1')")
        pg.evaluate("delete window.DITBrowser")          # feature/browser: "Browse" now opens the file browser (tests/ui_browser.py). This script keeps testing the file DRAWER, which stays as the fallback and for History / Archives.
        pg.click('.tab[data-v="drives"]'); pg.wait_for_selector(".dx-card"); ck(pg.get_attribute('.tab[data-v="drives"]', "aria-selected") == "true" and pg.locator("#dx-root").count() == 1, "the Drives rail tab opens the Drives page and stays lit")
        go()

        # ---- 1. the cards: left-aligned, four actions, plain words
        ck(pg.locator(".dx-card").count() == 5, pg.locator(".dx-card").count())
        sony = card("SONY-CARD-01")
        ck([x.strip() for x in sony.locator(".dx-act > .btn").all_inner_texts()] == ["Browse", "History", "Re-index", "Remove"], sony.locator(".dx-act > .btn").all_inner_texts())
        ck(pg.evaluate("el=>getComputedStyle(el).textAlign", sony.element_handle()) in ("left", "start"), "card text is left aligned")
        left = pg.evaluate("el=>{const c=el.getBoundingClientRect();const n=el.querySelector('.dx-nm').getBoundingClientRect();const k=n;const f=el.querySelector('.dx-fa').getBoundingClientRect();const l=el.querySelector('.dx-la').getBoundingClientRect();return [n.x-c.x,k.x-c.x,f.x-c.x,l.x-c.x]}", sony.element_handle())
        ck(abs(left[2] - left[3]) <= 1, "facts and last-indexed share one left edge " + str(left))
        w = pg.evaluate("el=>[...el.querySelectorAll('.dx-act > .btn')].map(b=>Math.round(b.getBoundingClientRect().width))", sony.element_handle())
        ck(max(w) - min(w) <= 1, "four equal action buttons in one row " + str(w))
        hh = pg.evaluate("[...document.querySelectorAll('.dx-card .dx-act > .btn')].map(b=>Math.round(b.getBoundingClientRect().height))"); ck(len(set(hh)) == 1, "card buttons: one height " + str(hh))
        txt = pg.inner_text("#dx-grid")
        ck("(+" not in txt and "/ -" not in txt and "~" not in txt, "no (+n / -n / ~n) left")
        ck("files added" in txt, "plain words for what changed")
        ck("Last indexed today" in sony.inner_text(), sony.inner_text())
        eagle = card("EAGLE-SSD").inner_text()
        ck("Not plugged in · 45 days" in eagle and "Last indexed " in eagle, eagle)
        kinds = {n: card(n).locator(".dx-kind").inner_text().strip().lower() for n in ("SONY-CARD-01", "EAGLE-SSD", "ARCH05", "STUDIO-ARCHIVE-A")}
        out["kinds"] = kinds
        ck(kinds["SONY-CARD-01"] == "card" and kinds["EAGLE-SSD"] == "backup drive", kinds)
        ck(kinds["ARCH05"] == "backup drive", "a remembered backup reads 'backup drive', not 'unknown': " + str(kinds))
        ck(kinds["STUDIO-ARCHIVE-A"] != "card", kinds)
        ck(pg.locator(".dx-card h3 .dxc").count() == 5, "tick boxes")
        audit("cards"); shot("drives-page")
        h = pg.evaluate("[...document.querySelectorAll('.dx-card')].map(c=>c.getBoundingClientRect().height)")
        ck(max(h) - min(h) <= 1, "all cards the same height " + str(h))

        # ---- 2. remembered choices + the system drives line moved with the content
        ck(pg.locator("#dv-panel .dv-row").count() == 3, "the remembered list is on the Drives tab (the old system-drives line is gone: no list decides a role any more)")
        ck("Forget" in pg.inner_text("#dv-panel") and "chosen Nov" in pg.inner_text("#dv-panel"), pg.inner_text("#dv-panel")[:300])
        ck(pg.locator("#dx-bk .dx-bk").count() >= 1 and "ARCH05" in pg.inner_text("#dx-bk"), pg.inner_text("#dx-bk"))        # the backup drives section
        ck("2026-10-OLD-SPOT" in pg.inner_text("#dx-arch") and pg.locator("#dx-arch .dx-ar").count() == 2, pg.inner_text("#dx-arch"))

        # ---- 3. the Re-index popover
        base = boxes()
        btn = sony.locator('[data-dx="reindex"]')
        btn.click(); pg.wait_for_selector("#dx-pop.on"); pg.wait_for_timeout(250)
        pop = pg.inner_text("#dx-pop")
        for t in ("Re-index SONY-CARD-01", "Refresh index", "Same project. Reads the drive again and updates its file list. History keeps what changed.", "New project",
                  "The drive starts a new project. Today's list is kept as an archive of 2026-11-XYZ-DEMO, still browsable and searchable, then a fresh list starts.",
                  "Both only read the drive. Nothing on it is changed.", "Cancel"):
            ck(t in pop, "popover text: " + t + " | " + pop)
        ob = pg.evaluate("[...document.querySelectorAll('#dx-pop .dx-ob')].map(b=>{const r=b.getBoundingClientRect();return [Math.round(r.width),Math.round(r.height)]})")
        ck(len(ob) == 2 and ob[0] == ob[1], "two equal boxed buttons " + str(ob))
        ck(pg.evaluate("document.activeElement.dataset.dx") == "pop-refresh", "focus goes to the first choice")
        r0 = pg.evaluate("(()=>{const r=document.querySelector('#dx-pop').getBoundingClientRect();return [r.x,r.y,r.right,r.bottom,innerWidth,innerHeight]})()")
        ck(r0[0] >= 0 and r0[2] <= r0[4] and r0[1] >= 0 and r0[3] <= r0[5], "popover inside the window " + str(r0))
        same(base, boxes(), "popover open moves nothing on the page")
        audit("popover"); shot("reindex-popover")
        pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
        ck(pg.locator("#dx-pop").count() == 0 and pg.evaluate("document.activeElement.dataset.dx") == "reindex", "Esc closes and returns focus")
        btn.click(); pg.wait_for_selector("#dx-pop.on"); pg.mouse.click(5, 880 if pg.viewport_size["width"] > 760 else 700); pg.wait_for_timeout(200)
        ck(pg.locator("#dx-pop").count() == 0, "click outside closes")
        btn.click(); pg.wait_for_selector("#dx-pop.on"); pg.click('[data-dx="pop-cancel"]'); ck(pg.locator("#dx-pop").count() == 0, "Cancel closes")
        # New project: asks which project (prefilled), same popover size
        btn.click(); pg.wait_for_selector("#dx-pop.on"); h1 = pg.evaluate("document.querySelector('#dx-pop').offsetHeight")
        pg.click('[data-dx="pop-new"]'); pg.wait_for_timeout(150)
        ck(pg.input_value("#dx-pop-p") == "2026-11-XYZ-DEMO", "project prefilled")
        ck(pg.evaluate("document.querySelector('#dx-pop').offsetHeight") == h1, "the popover does not change size between steps")
        shot("reindex-popover-new-project")
        pg.fill("#dx-pop-p", ""); pg.click('[data-dx="pop-go"]'); ck("Type the project" in pg.inner_text("#dx-pop-e"), "empty project is refused in the page")
        pg.fill("#dx-pop-p", "2026-11-XYZ-DEMO"); pg.click('[data-dx="pop-back"]'); pg.wait_for_timeout(100)
        ck(pg.evaluate("document.activeElement.dataset.dx") == "pop-new", "Back returns to step 1")
        pg.click('[data-dx="pop-new"]'); pg.fill("#dx-pop-p", "2026-11-XYZ-DEMO"); pg.press("#dx-pop-p", "Enter"); pg.wait_for_timeout(700)
        rc = [c for c in M["calls"] if c[1].endswith("/reindex")]
        ck(rc and json.loads(rc[-1][2]) == {"mode": "new_project", "project": "2026-11-XYZ-DEMO"} and rc[-1][1].startswith("index/U-SONY-CARD-01/"), rc)
        ck("kept as an archive of 2026-11-XYZ-DEMO" in pg.inner_text("#toast"), pg.inner_text("#toast"))
        btn = card("SONY-CARD-01").locator('[data-dx="reindex"]')
        btn.click(); pg.wait_for_selector("#dx-pop.on"); pg.click('[data-dx="pop-refresh"]'); pg.wait_for_timeout(600)
        rc = [c for c in M["calls"] if c[1].endswith("/reindex")]
        ck(json.loads(rc[-1][2])["mode"] == "refresh", rc[-1])
        ck(card("EAGLE-SSD").locator('[data-dx="reindex"]').is_disabled(), "Re-index waits for the drive to be plugged in")
        ck(pg.locator("#dx-pop").count() == 0, "popover closed after the choice")

        # ---- 4. the drawer: Browse
        base = boxes()
        for _ in range(20):                    # the repaint after the re-index above (a status line in the Backup drives panel) can land after this point: wait until the page stops changing, THEN measure
            pg.wait_for_timeout(400); nb = boxes()
            if nb == base: break
            base = nb
        card("SONY-CARD-01").locator('[data-dx="browse"]').click(); pg.wait_for_selector("#dx-dr.on .dx-row"); pg.wait_for_timeout(450)
        same(base, boxes(), "the drawer slides over the page, nothing under it moves")
        rows = pg.locator("#dx-list .dx-row"); ck(rows.count() == 2 + 0 or rows.count() >= 2, rows.count())
        ck("A001" in pg.inner_text("#dx-list") and "MEDIA" in pg.inner_text("#dx-list"), pg.inner_text("#dx-list"))
        ck("current list" in pg.inner_text("#dx-ban").lower(), pg.inner_text("#dx-ban"))
        pg.click('#dx-list [data-path="A001"]'); pg.wait_for_selector('#dx-list [data-dx="pick"]'); pg.wait_for_timeout(300)
        lt = pg.inner_text("#dx-list").replace("\n", " ")
        ck("ProRes 422 HQ · 0:42 · 3840×2160" in lt, lt[:400])
        ck(pg.locator("#dx-list .dx-th").count() >= 1, "a thumbnail for a file DIT+ offloaded")
        ck(pg.locator("#dx-list svg.dx-ic.video").count() >= 1 and pg.locator("#dx-list svg.dx-ic.doc").count() >= 1 and pg.locator("#dx-list svg.dx-ic.folder").count() >= 1, "kind icons")
        LEFT = "(()=>{const pn=document.querySelector('#dx-dr .dw-panel').getBoundingClientRect().left;const q=(s)=>{const e=document.querySelector(s);return e?Math.round(e.getBoundingClientRect().left-pn):null};return [q('#dx-dr-h'),q('#dx-dr .dw-tabrow'),q('#dx-ban .dx-bchip'),q('input#dx-ff'),q('#dx-cr button'),q('#dx-list'),q('#dx-list .dx-row svg, #dx-list .dx-row img'),q('#dx-list .dx-row .dx-nmc')]})()"
        le = pg.evaluate(LEFT); ck(all(x in (24, 25) for x in le[:6]) and le[6] in (37, 38) and le[7] in (77, 78), "one left edge (24 px) for every element of the list level: " + str(le))
        tb = pg.evaluate("[...document.querySelectorAll('#dx-dr .dw-tabrow button')].map(b=>{const r=b.getBoundingClientRect(),c=getComputedStyle(b);return [Math.round(r.width),Math.round(r.height),c.borderTopWidth+c.borderRightWidth+c.borderBottomWidth+c.borderLeftWidth,c.backgroundColor,c.textTransform,c.fontWeight]})")
        ck(len(tb) == 3 and max(t[0] for t in tb) - min(t[0] for t in tb) <= 1 and len({t[1] for t in tb}) == 1 and all(t[2] == '1px1px1px1px' for t in tb) and all(t[4] == 'uppercase' and t[5] in ('700', 'bold') for t in tb) and tb[0][3] != tb[1][3] and tb[1][3] == tb[2][3], 'tabs: equal boxes, complete 4-side borders, uppercase bold, only the selected one filled ' + str(tb))
        gap = pg.evaluate("(()=>{const r=document.querySelector('#dx-dr .dw-tabrow').getBoundingClientRect(), t=document.querySelector('#dx-dr .dw-tabs').getBoundingClientRect(); return Math.round(t.bottom-r.bottom)})()"); ck(gap >= 12, 'a gap under the tab row: ' + str(gap))
        pw = pg.evaluate("Math.round(document.querySelector('#dx-dr .dw-panel').getBoundingClientRect().width)")
        ck(pw == 560, "drawer width " + str(pw))
        ck(pg.evaluate("getComputedStyle(document.querySelector('#dx-dr .dw-scrim')).opacity") == "1" and pg.evaluate("getComputedStyle(document.querySelector('#dx-dr .dw-scrim')).backgroundColor") != "rgba(0, 0, 0, 0)", "the page behind is dimmed by a scrim")
        rh = pg.evaluate("[...document.querySelectorAll('#dx-list .dx-row')].map(r=>Math.round(r.getBoundingClientRect().height))"); ck(set(rh) == {52}, "fixed row height " + str(rh))
        ck(pg.evaluate("[...document.querySelectorAll('#dx-list .dx-sz')].filter(e=>e.textContent).every(e=>getComputedStyle(e).textAlign==='right')"), "sizes right aligned")
        ck("current list" in pg.inner_text("#dx-ban").lower() and pg.evaluate("document.querySelector('#dx-det').hidden"), "level 1 shows the list, not the detail")
        audit("drawer files"); shot("drawer-files-detail")
        # the list keeps its scroll position when a file is opened and closed again
        pg.evaluate("document.querySelector('#dx-list').style.paddingBottom='1800px'"); pg.evaluate("document.querySelector('#dx-body').scrollTop=240"); pg.wait_for_timeout(100)
        pg.evaluate("document.querySelector('#dx-list [data-dx=pick]').click()"); pg.wait_for_timeout(250)
        ck(pg.evaluate("document.querySelector('#dx-l1').hidden") and not pg.evaluate("document.querySelector('#dx-det').hidden") and "← Files" in pg.inner_text("#dx-det"), "a file replaces the list with its detail and a back button")
        dt = pg.inner_text("#dx-det")
        for t in ("Kind", "Video", "Codec", "ProRes 422 HQ", "Length", "0:42", "Picture size", "3840×2160", "Where is it now", "Timecode", "01:02:03:04", "4K UHD", "On SONY-CARD-01. Also on EAGLE-SSD (not plugged in)"):
            ck(t in dt, "detail: " + t + " | " + dt)
        xs = pg.evaluate("[...document.querySelectorAll('#dx-det dd')].map(e=>Math.round(e.getBoundingClientRect().left))"); ck(len(set(xs)) == 1, "all values share one column " + str(xs))
        pg.evaluate("document.querySelector('#dx-body').scrollTop=99999"); pg.wait_for_timeout(100)
        cut = pg.evaluate("(()=>{const b=document.querySelector('#dx-body').getBoundingClientRect(), w=document.querySelector('#dx-det .dx-wn').getBoundingClientRect(); return [Math.round(w.bottom), Math.round(b.bottom)]})()")
        ck(cut[0] <= cut[1] + 1, "nothing is cut off: the last block can be scrolled fully into view " + str(cut))
        pg.evaluate("document.querySelector('#dx-body').scrollTop=0"); shot("drawer-file-level2"); audit("drawer level 2")
        pg.click('[data-dx="back"]'); pg.wait_for_timeout(250)
        ck(pg.evaluate("document.querySelector('#dx-body').scrollTop") == pg.evaluate("DITDrivesTab.state.dr.scroll") > 100, "the list scroll position is kept: " + str(pg.evaluate("document.querySelector('#dx-body').scrollTop")))
        pg.evaluate("document.querySelector('#dx-list').style.paddingBottom=''")
        pg.locator('#dx-list [data-dx="pick"]', has_text="A001C004").click(); pg.wait_for_timeout(200)
        ck("Read details from the drive" in pg.inner_text("#dx-det") and "Reads this one file" in pg.inner_text("#dx-det"), pg.inner_text("#dx-det"))
        pg.click('[data-dx="probe"]'); pg.wait_for_timeout(500)
        ck("H.264" in pg.inner_text("#dx-det") and "1920×1080" in pg.inner_text("#dx-det") and any(c[1].startswith("index/file") and "probe=1" in c[1] for c in M["calls"]), pg.inner_text("#dx-det"))
        pg.click('[data-dx="back"]'); pg.wait_for_timeout(200)
        pg.click('#dx-list [data-path=""], #dx-cr [data-path=""]'); pg.wait_for_timeout(300)
        pg.fill("#dx-ff", "A001C002"); pg.wait_for_timeout(700)
        ck("A001C002" in pg.inner_text("#dx-list").replace("\n", "") and pg.locator("#dx-list .dx-row").count() == 1, pg.inner_text("#dx-list"))
        pg.fill("#dx-ff", ""); pg.wait_for_timeout(500)
        # History in words
        pg.click('[data-dx="dtab"][data-tab="history"]')
        try: pg.wait_for_selector("#dx-hist .dx-hr", timeout=45000)      # the real server answers the probe above first (ffprobe), which takes many seconds on a loaded machine
        except Exception: print("DBG hist:", pg.wait_for_timeout(2500) or pg.evaluate("performance.getEntriesByType('resource').filter(r=>/snapshots/.test(r.name)).map(r=>[r.name,Math.round(r.duration)])"), pg.evaluate("[document.querySelector('#dx-hist')&&document.querySelector('#dx-hist').outerHTML.slice(0,600), [...document.querySelectorAll('[data-dx=dtab]')].map(b=>b.dataset.tab+':'+b.getAttribute('aria-selected'))]"), M["calls"][-6:], file=sys.stderr); raise
        ht = pg.inner_text("#dx-hist")
        ck("files added" in ht and "Finished" in ht and "(+" not in ht, ht)
        shot("drawer-history")
        pg.keyboard.press("Escape"); pg.wait_for_timeout(450)
        ck(not pg.is_visible("#dx-dr") or not pg.evaluate("document.querySelector('#dx-dr').classList.contains('on')"), "Esc closes the drawer")
        ck(pg.evaluate("document.activeElement.dataset.dx") == "browse", "focus returns to the opener")

        # ---- 5. an offline drive: "on <drive>, not plugged in"; archived indexes browsable
        card("EAGLE-SSD").locator('[data-dx="browse"]').click(); pg.wait_for_selector("#dx-list .dx-row"); pg.click('#dx-list [data-path="A001"]'); pg.wait_for_selector('#dx-list [data-dx="pick"]')
        pg.locator('#dx-list [data-dx="pick"]').first.click(); pg.wait_for_timeout(200)
        ck("On EAGLE-SSD, not plugged in. Also on SONY-CARD-01" in pg.inner_text("#dx-det"), pg.inner_text("#dx-det"))
        ck("not plugged in" in pg.inner_text("#dx-ban").lower(), pg.inner_text("#dx-ban"))
        pg.click('[data-dx="back"]'); pg.wait_for_timeout(200)
        pg.locator('#dx-list [data-dx="pick"]', has_text="A001C004").click(); pg.wait_for_timeout(200)
        ck("Plug the drive in to read them" in pg.inner_text("#dx-det") and "Read details" not in pg.inner_text("#dx-det"), "an offline file with no saved facts: no read button, a plain reason: " + pg.inner_text("#dx-det"))
        pg.click('[data-dx="back"]'); pg.wait_for_timeout(200)
        pg.locator('#dx-list [data-dx="pick"]').first.click(); pg.wait_for_timeout(200)
        shot("drawer-offline-file")
        pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
        card("ARCH05").locator('[data-dx="browse"]').click(); pg.wait_for_selector("#dx-dr.on .dx-row")
        pg.click('[data-dx="dtab"][data-tab="archives"]'); pg.wait_for_selector("#dx-arl .dx-ar")
        ck(pg.locator("#dx-arl .dx-ar").count() == 2 and "2026-10-OLD-SPOT" in pg.inner_text("#dx-arl"), pg.inner_text("#dx-arl"))
        shot("drawer-archives")
        pg.locator('#dx-arl [data-dx="arch-open"]').first.click(); pg.wait_for_selector("#dx-ban .btn"); pg.wait_for_timeout(300)
        bt = pg.inner_text("#dx-ban")
        ck("archive · 2026-10-old-spot · as it was on" in bt.lower().replace("\n", " ") and "Back to the current list" in bt, bt)
        ch = pg.evaluate("[...document.querySelectorAll('#dx-ban .dx-bchip, #dx-ban .btn')].map(e=>Math.round(e.getBoundingClientRect().height))"); ck(ch == [26, 26], "the archive chip and its button are small boxes of chip height " + str(ch))
        ck(pg.evaluate("(()=>{const b=document.querySelector('#dx-ban').getBoundingClientRect(),c=document.querySelector('#dx-ban .dx-bchip').getBoundingClientRect();return Math.round(c.top-b.top)===Math.round(b.bottom-c.bottom)})()"), "equal space above and below the chip")
        pg.click('#dx-list [data-path="2026-10-OLD"]'); pg.wait_for_selector('#dx-list [data-path="2026-10-OLD/DAY01"]'); pg.click('#dx-list [data-path="2026-10-OLD/DAY01"]'); pg.wait_for_selector('#dx-list [data-dx="pick"]'); pg.locator('#dx-list [data-dx="pick"]').first.click(); pg.wait_for_timeout(200)
        ck("Archived. No longer on ARCH05, and not in any other list." in pg.inner_text("#dx-det"), pg.inner_text("#dx-det"))
        shot("drawer-archive-browse")
        pg.click('[data-dx="back"]'); pg.wait_for_timeout(200)
        pg.fill("#dx-ff", "A001C010"); pg.wait_for_timeout(800)
        ck(pg.locator("#dx-list .dx-row").count() == 1 and "A001C010_261101_R1AB.mov" in pg.inner_text("#dx-list").replace("\n", ""), "an archived index is searchable: " + pg.inner_text("#dx-list"))
        shot("drawer-archive-search")
        pg.click('#dx-ban [data-dx="live"]'); pg.wait_for_timeout(400)
        ck("current list" in pg.inner_text("#dx-ban").lower(), "back to the current list")
        pg.keyboard.press("Escape"); pg.wait_for_timeout(400)

        # ---- 6. find a file, with and without archives
        base = boxes()
        pg.evaluate("scrollTo(0,0)"); base = boxes()
        pg.fill("#dx-q", "a001c001"); pg.wait_for_selector("#dx-sr .dx-res"); pg.wait_for_timeout(500)
        st = pg.inner_text("#dx-sr").replace("\n", "")
        ck("A001C001_260915_F1ST.mov" in st and "archived, no longer on the drive" in st and "not plugged in" in st and "A001C001_261108_R1AB.mov" in st, st)
        ck("ProRes 422 HQ" in st, "media facts in results")
        same(base, boxes(), "results slide over the page, nothing under them moves")
        shot("search-results")
        pg.uncheck("#dx-inc"); pg.wait_for_timeout(700)
        ck("archived, no longer on the drive" not in pg.inner_text("#dx-sr") and "A001C001" in pg.inner_text("#dx-sr"), "archives skipped")
        pg.check("#dx-inc"); pg.wait_for_timeout(500)
        pg.locator('#dx-sr [data-dx="found"][data-arch]:not([data-arch=""])').first.click(); pg.wait_for_selector("#dx-dr.on"); pg.wait_for_timeout(500)
        ck("2026-09-first-film" in pg.inner_text("#dx-ban").lower(), "an archived result opens its archive: " + pg.inner_text("#dx-ban"))
        pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
        pg.fill("#dx-q", "")

        # ---- 7. Remove / Undo and Forget
        base = boxes()
        z = card("ZZZ-TEST-CARD-1"); z.locator('[data-dx="remove"]').click(); pg.wait_for_selector("#undo:not([hidden])"); pg.wait_for_timeout(500)
        ck(pg.locator(".dx-card").count() == 4 and "removed from the index" in pg.inner_text("#undo") and "Nothing on the drive was touched" in pg.inner_text("#undo"), pg.inner_text("#undo"))
        shot("removed-undo")
        pg.click("#undo-go"); pg.wait_for_timeout(900)
        ck(pg.locator(".dx-card").count() == 5, "Undo brings it back")
        pg.locator(".dx-card .dxc").nth(1).check(); pg.locator(".dx-card .dxc").nth(2).check(); pg.wait_for_timeout(200)
        ck("2 selected" in pg.inner_text("#dx-sel").lower() and pg.evaluate("getComputedStyle(document.querySelector('#dx-sel')).visibility") == "visible" and "Remove…" in pg.inner_text("#dx-sel") and "Clear" in pg.inner_text("#dx-sel"), "selection bar: " + pg.inner_text("#dx-sel"))
        same(base, boxes(), "ticking boxes (the selection bar appears in its reserved slot) moves nothing")
        pg.click('[data-dx="selclear"]'); pg.wait_for_timeout(150)
        ck(pg.locator(".dxc:checked").count() == 0 and pg.evaluate("getComputedStyle(document.querySelector('#dx-sel')).visibility") == "hidden", "Clear unticks everything")
        same(base, boxes(), "clearing moves nothing")
        pg.click('[data-dx="selall"]'); pg.wait_for_timeout(150); ck(pg.locator(".dxc:checked").count() == 5 and "5 selected" in pg.inner_text("#dx-sel").lower(), "Select all shown")
        pg.click('[data-dx="selclear"]'); pg.locator(".dx-card .dxc").nth(1).check(); pg.locator(".dx-card .dxc").nth(2).check(); pg.wait_for_timeout(150)
        pg.evaluate("scrollTo(0,0)"); base = boxes()
        shot("drives-selection-bar")
        pg.click('[data-dx="rmsel"]'); pg.wait_for_selector("#dx-sd.on"); pg.wait_for_timeout(450)
        sd = pg.inner_text("#dx-sd")
        for t in ("Remove 2 drives", "Removes these drives' saved lists from DIT+. Nothing on the drives is changed.", "files", "Cancel"):
            ck(t in sd, "remove drawer: " + t + " | " + sd)
        ck(pg.locator("#dx-sl .dx-slr").count() == 2 and pg.locator('#dx-sd [data-dx="rmgo"]').inner_text().strip() == "Remove 2 drives", "the selected drives are listed with the boxed primary button")
        same(base, boxes(), "the Remove drawer slides over the page")
        audit("selection drawer"); shot("drives-selected-drawer")
        pg.keyboard.press("Escape"); pg.wait_for_timeout(350); ck(pg.locator("#dx-sd.on").count() == 0 and pg.locator(".dxc:checked").count() == 2, "Esc closes it, the selection stays")
        pg.click('[data-dx="rmsel"]'); pg.wait_for_selector("#dx-sd.on"); pg.wait_for_timeout(300); pg.mouse.click(20, 400); pg.wait_for_timeout(350); ck(pg.locator("#dx-sd.on").count() == 0, "a click on the dimmed page closes it")
        pg.click('[data-dx="rmsel"]'); pg.wait_for_selector("#dx-sd.on"); pg.wait_for_timeout(300); pg.click('#dx-sd [data-dx="rmgo"]'); pg.wait_for_selector("#undo:not([hidden])"); pg.wait_for_timeout(600)
        ck(pg.locator(".dx-card").count() == 3, pg.locator(".dx-card").count()); pg.click("#undo-go"); pg.wait_for_timeout(900)
        for _ in range(150):                   # Undo is a real POST + reload of the lists: poll for the end result instead of a fixed wait (a loaded machine needs seconds)
            pg.select_option("#dx-show", "removed"); pg.wait_for_timeout(500)
            if pg.locator(".dx-card").count() == 0 and "Nothing removed" in pg.inner_text("#dx-grid"): break
            pg.select_option("#dx-show", "live"); pg.wait_for_timeout(300)
        ck(pg.locator(".dx-card").count() == 0 and "Nothing removed" in pg.inner_text("#dx-grid"), "removed view is empty after Undo: %s" % pg.inner_text("#dx-grid")[:200])
        pg.select_option("#dx-show", "live"); pg.wait_for_timeout(500)
        card("ZZZ-TEST-CARD-1").locator('[data-dx="remove"]').click(); pg.wait_for_selector("#undo:not([hidden])"); pg.wait_for_timeout(500)
        pg.select_option("#dx-show", "removed"); pg.wait_for_timeout(600)
        rv = card("ZZZ-TEST-CARD-1")
        ck(pg.locator(".dx-card").count() == 1 and rv.locator('[data-dx="restore"]').count() == 1 and rv.locator('[data-dx="browse"]').count() == 0 and "removed" in rv.inner_text().lower() and "Nothing on the drive was touched" in rv.inner_text(), rv.inner_text())
        shot("removed-view")
        rv.locator('[data-dx="restore"]').click(); pg.wait_for_timeout(900); ck(pg.locator(".dx-card").count() == 0, "Restore from the Removed view")
        pg.select_option("#dx-show", "live")
        for _ in range(30):                    # the list is asked from the server again: poll instead of a fixed wait (a loaded machine needs more than 500 ms)
            pg.wait_for_timeout(300)
            if pg.locator(".dx-card").count() == 5: break
        ck(pg.locator(".dx-card").count() == 5, "back to five: %d" % pg.locator(".dx-card").count())
        n = pg.locator("#dv-panel .dv-row").count(); pg.locator('#dv-panel [data-dv-forget]').first.click(); pg.wait_for_timeout(900)
        ck(pg.locator("#dv-panel .dv-row").count() == n - 1 and any(c[1].endswith("/forget") for c in M["calls"]), "Forget removes a remembered choice")
        ck(pg.locator("#dx-root").count() == 1 and pg.locator("#dv-panel").count() == 1, "still on the Drives tab")

        # ---- 7b. tick boxes and filters keep focus; the filters
        pg.evaluate("document.querySelector('#main').firstElementChild.__keep=1")
        pg.focus(".dxc"); pg.keyboard.press("Space"); pg.wait_for_timeout(300)
        ck(pg.evaluate("document.activeElement.classList.contains('dxc')") and pg.evaluate("document.querySelector('#main').firstElementChild.__keep===1"), "tick box keeps focus, page not redrawn")
        pg.keyboard.press("Space"); pg.wait_for_timeout(150)
        pg.focus("#dx-kind"); pg.select_option("#dx-kind", "card"); pg.wait_for_timeout(800)
        ck(pg.evaluate("document.activeElement.id") == "dx-kind" and pg.locator(".dx-card").count() == 2, "kind filter keeps focus: " + str(pg.locator(".dx-card").count()))
        pg.fill("#dx-away", "30"); pg.press("#dx-away", "Tab"); pg.wait_for_timeout(800)
        ck(pg.locator(".dx-card").count() == 1 and "ZZZ-TEST-CARD-1" in pg.inner_text("#dx-grid"), "card + away more than 30 days: only the 120-day card")
        pg.select_option("#dx-kind", ""); pg.wait_for_timeout(800)
        ck(pg.locator(".dx-card").count() == 2, "away more than 30 days, any kind: EAGLE-SSD and ZZZ")
        pg.fill("#dx-away", ""); pg.press("#dx-away", "Tab"); pg.wait_for_timeout(800)
        ck(pg.locator(".dx-card").count() == 5, "filters cleared")

        # ---- 8. no jumps: hover, polling and a fresh visit
        base = boxes()
        card("SONY-CARD-01").hover(); card("SONY-CARD-01").locator('[data-dx="history"]').hover(); pg.wait_for_timeout(300)
        same(base, boxes(), "hover moves nothing")
        pg.evaluate("DITDrivesTab.reload()"); pg.wait_for_timeout(1200)
        same(base, boxes(), "a reload of the data moves nothing")
        audit("page")

        # ---- 8b. one REAL refresh (the route is the server's own, not the mock)
        pg.unroute("**/api/index/*/reindex")
        card("SONY-CARD-01").locator('[data-dx="reindex"]').click(); pg.wait_for_selector("#dx-pop.on"); pg.click('[data-dx="pop-refresh"]'); pg.wait_for_timeout(1500)
        for _ in range(40):                    # a real re-index of the sandbox image: poll (a loaded machine needs more than 2.5 s)
            if pg.locator(".dx-run.on").count() == 0 and "Last indexed today" in card("SONY-CARD-01").inner_text(): break
            pg.wait_for_timeout(500)
        ck(pg.locator(".dx-run.on").count() == 0 and "Last indexed today" in card("SONY-CARD-01").inner_text() and "no changes" in card("SONY-CARD-01").inner_text().lower(), "real refresh: " + card("SONY-CARD-01").inner_text())

        # ---- 9. an older server (no archives route): the page still works
        pre = list(errs); M["api"] = False; go()
        ck(pg.locator(".dx-card").count() == 5 and "once the server supports" in pg.inner_text("#dx-arch"), pg.inner_text("#dx-arch"))
        M["api"] = True; pg.evaluate("DITDrivesTab.state.archOff=false"); extra = errs[len(pre):]; errs[:] = pre; ck(all("404" in e for e in extra), "only the mocked 404 of the older-server phase: " + str(extra)); go()

        # ---- 10. phone width
        pg.set_viewport_size({"width": 390, "height": 844}); pg.wait_for_timeout(500); go()
        ck(pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 1, "390 px: no sideways scroll")
        ck(pg.evaluate("[...document.querySelectorAll('.dx-card')].every(c=>c.scrollWidth<=c.clientWidth+1)"), "390 px: nothing wider than its card")
        shot("drives-page")
        sony = card("SONY-CARD-01"); sony.scroll_into_view_if_needed()
        sony.locator('[data-dx="reindex"]').click(); pg.wait_for_selector("#dx-pop.on"); pg.wait_for_timeout(300)
        r1 = pg.evaluate("(()=>{const r=document.querySelector('#dx-pop').getBoundingClientRect();return [r.x,r.right,r.bottom,innerWidth,innerHeight]})()")
        ck(r1[0] >= 0 and r1[1] <= r1[3] + 1 and r1[2] <= r1[4] + 1, "phone popover is a sheet inside the window " + str(r1))
        shot("reindex-popover")
        pg.click('[data-dx="pop-new"]'); pg.wait_for_timeout(200); shot("reindex-popover-new-project")
        pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
        card("SONY-CARD-01").locator('[data-dx="browse"]').click(); pg.wait_for_selector("#dx-dr.on .dx-row"); pg.wait_for_timeout(400)
        pg.click('#dx-list [data-path="A001"]'); pg.wait_for_selector('#dx-list [data-dx="pick"]'); pg.wait_for_timeout(300)
        ck(pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 1, "390 px drawer: no sideways scroll")
        le = pg.evaluate(LEFT); ck(all(x in (24, 25) for x in le[:6]), "390 px: one left edge " + str(le))
        ck(pg.evaluate("Math.round(document.querySelector('#dx-dr .dw-panel').getBoundingClientRect().width)") == 390, "the drawer is full width on a phone")
        shot("drawer-files-detail")
        pg.locator('#dx-list [data-dx="pick"]').first.click(); pg.wait_for_timeout(300)
        pg.evaluate("document.querySelector('#dx-body').scrollTop=99999"); cut = pg.evaluate("(()=>{const b=document.querySelector('#dx-body').getBoundingClientRect(), w=document.querySelector('#dx-det .dx-wn').getBoundingClientRect(); return [Math.round(w.bottom), Math.round(b.bottom)]})()")
        ck(cut[0] <= cut[1] + 1, "390 px: the detail can be scrolled fully into view " + str(cut)); pg.evaluate("document.querySelector('#dx-body').scrollTop=0")
        shot("drawer-file-level2")
        pg.click('[data-dx="dtab"][data-tab="history"]'); pg.wait_for_selector("#dx-hist .dx-hr"); shot("drawer-history")
        pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
        card("EAGLE-SSD").locator('[data-dx="browse"]').click(); pg.wait_for_selector("#dx-list .dx-row"); pg.click('#dx-list [data-path="A001"]'); pg.wait_for_selector('#dx-list [data-dx="pick"]'); pg.locator('#dx-list [data-dx="pick"]').first.click(); pg.wait_for_timeout(300); shot("drawer-offline-file")
        pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
        card("ARCH05").locator('[data-dx="browse"]').click(); pg.wait_for_selector("#dx-dr.on .dx-row"); pg.click('[data-dx="dtab"][data-tab="archives"]'); pg.wait_for_selector("#dx-arl .dx-ar"); shot("drawer-archives")
        pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
        pg.evaluate("scrollTo(0,0)"); ck(pg.evaluate("(()=>{const r=document.querySelector('.dx-tick').getBoundingClientRect();return r.width>=43.5&&r.height>=43.5})()"), "390 px: tick box target is 44 px")
        pg.fill("#dx-q", "a001c001"); pg.wait_for_selector("#dx-sr .dx-res"); pg.wait_for_timeout(500); shot("search-results"); pg.fill("#dx-q", "")
        pg.evaluate("scrollTo(0,0)"); pg.wait_for_timeout(100); base = boxes(); pg.locator(".dx-card .dxc").nth(1).check(); pg.wait_for_timeout(150); same(base, boxes(), "390 px: ticking a box moves nothing"); pg.locator(".dx-card .dxc").nth(1).uncheck()
        pg.evaluate("scrollTo(0,0)"); pg.locator(".dx-card .dxc").nth(1).check(); pg.locator(".dx-card .dxc").nth(2).check(); pg.wait_for_timeout(150)
        pg.click('[data-dx="rmsel"]'); pg.wait_for_selector("#dx-sd.on"); pg.wait_for_timeout(400); shot("drives-selected-drawer"); pg.keyboard.press("Escape"); pg.wait_for_timeout(350)
        pg.evaluate("scrollTo(0,0)"); pg.wait_for_timeout(100); shot("drives-selection-bar"); pg.click('[data-dx="selclear"]')
        audit("phone")
        out["errors"] = errs; out["dialogs"] = dialogs
        ck(not errs and not dialogs, out)
        b.close()
    out["ok"] = True
except Exception:
    import traceback; traceback.print_exc()
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: pass
    print(json.dumps(out, indent=1, default=str)); print("scratch (to delete):", root, vols)
    sys.exit(0 if out["ok"] else 1)
