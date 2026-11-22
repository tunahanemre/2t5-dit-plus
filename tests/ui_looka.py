"""Headless UI check of look A "MONITOR" (round 7), ONE Playwright Chromium with a temp profile, closed at the end. Not collected by pytest.
Proves the maintainer's three changes on every screen, in Dark and in Light:
  1. no roundness: every element and ::before / ::after has border-radius 0, except true circles (LED dots, play button, label dots, circled ring, SVG connector ends);
  2. no left line accent: no element draws a left border thicker than its right border or an inset left shadow (the drawer panel edge is the one allowed hairline);
  3. theme: the header menu offers Dark / Light / System, the choice is remembered across a reload and System follows the OS.
Also: sections reorder by keyboard and the order survives a repaint and a reload, Reset order clears it, the clip drawer opens, traps Esc and returns focus, a bottom sheet on a phone,
keyboard pairing on the Match view, no native dialog, no console error, no horizontal scroll at 390.
Run: DIT_VENV_PY=<venv with numpy> python3 tests/ui_looka.py   (needs Playwright in the python that runs it)"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = int(__import__("os").environ.get("DIT_TEST_PORT", 2594))
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uila-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", sys.executable)
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0")
subprocess.run([py, os.path.join(os.path.dirname(__file__), "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uilavols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


AUDIT = """()=>{
  const bad=[], left=[]; const circle=(e)=>{const c=(e.className&&e.className.baseVal!==undefined)?e.className.baseVal:String(e.className||'');return /(^|\\s)(sdot|dot|pl|ring|ph-dot)(\\s|$)/.test(c)||e.tagName==='circle'||(e.closest&&e.closest('.live,.pulse,.brand,.circ,.sgrip'))&&e.tagName==='I'};
  const rad=(cs)=>['borderTopLeftRadius','borderTopRightRadius','borderBottomLeftRadius','borderBottomRightRadius'].some(k=>parseFloat(cs[k])>0);
  document.querySelectorAll('body *').forEach(e=>{
    if(e.tagName==='SCRIPT'||e.tagName==='STYLE')return; const cs=getComputedStyle(e);
    if(cs.display==='none')return;
    if(rad(cs)&&!circle(e))bad.push(e.tagName+'.'+String(e.className&&e.className.baseVal!==undefined?e.className.baseVal:e.className)+' '+cs.borderTopLeftRadius);
    ['::before','::after'].forEach(p=>{const c2=getComputedStyle(e,p); if(c2.content&&c2.content!=='none'&&rad(c2)&&!circle(e)&&!e.matches('.brand,.ph.cur'))bad.push(e.tagName+'.'+e.className+p+' '+c2.borderTopLeftRadius)});
    const lw=parseFloat(cs.borderLeftWidth), rw=parseFloat(cs.borderRightWidth);
    if(cs.borderLeftStyle!=='none'&&lw>=2&&lw>rw&&!e.matches('.drw-panel'))left.push(e.tagName+'.'+e.className+' left '+lw+'px');
    if(/inset\\s+-?[1-9]\\d*px\\s+0(px)?\\s+0/.test(cs.boxShadow))left.push(e.tagName+'.'+e.className+' inset shadow '+cs.boxShadow);
  });
  return {bad:[...new Set(bad)].slice(0,15), left:[...new Set(left)].slice(0,15)};}"""

out = {"ok": False, "browser_instances": 1}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("GET", "/projects")["projects"][0]["id"]; call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}"); pg = ctx.new_page()   # a fresh Mac opens "Get this Mac ready" by itself: this check is about the other screens
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:300])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab")

        # ---- theme: menu with three choices, remembered, System follows the OS
        pg.click("#theme"); pg.wait_for_selector("#thememenu")
        out["theme_items"] = pg.eval_on_selector_all("#thememenu [data-theme-set]", "n=>n.map(x=>x.innerText.trim())")      # the shared theme menu: Dark, Light, Blue, System (the menu also holds a close button with no text)
        assert out["theme_items"] == ["Dark", "Light", "Blue", "System"], out["theme_items"]
        pg.click('[data-theme-set="light"]'); assert pg.evaluate("document.documentElement.dataset.theme") == "light"
        pg.reload(); pg.wait_for_selector(".tab"); assert pg.evaluate("document.documentElement.dataset.theme") == "light" and pg.evaluate("localStorage.getItem('dit-theme')") == "light"
        pg.click("#theme"); pg.keyboard.press("Escape"); assert pg.locator("#thememenu").count() == 0 and pg.evaluate("document.activeElement.id") == "theme"
        pg.emulate_media(color_scheme="dark"); pg.evaluate("DITTheme.set('system')"); assert pg.evaluate("document.documentElement.dataset.theme") == "dark"
        pg.emulate_media(color_scheme="light"); time.sleep(0.2); assert pg.evaluate("document.documentElement.dataset.theme") == "light"
        pg.emulate_media(color_scheme="no-preference")

        audits = {}

        def audit(tag):
            r = pg.evaluate(AUDIT); audits[tag] = r
            assert not r["bad"] and not r["left"], (tag, r)

        def go_view(name):
            if name == "offload": pg.click('.tab[data-v="offload"]')
            elif name == "reports": pg.evaluate("show('reports')"); pg.wait_for_selector("#mk-open")      # show(): the tabs behind More are not on screen at phone width
            elif name == "clips": pg.click('.tab[data-v="library"]'); pg.wait_for_selector("#lkind"); pg.click('[data-kind="all"]'); pg.wait_for_selector(".clr", timeout=20000)
            elif name == "match": pg.evaluate("show('match')"); pg.wait_for_selector(".mgrid, .tray")
            elif name == "setup": pg.evaluate("show('setup')"); pg.wait_for_selector("h2.sec")
            elif name == "calc": pg.evaluate("show('calc')")
            elif name in ("system", "alerts", "disks", "group", "agents"): pg.evaluate("show('%s')" % ("drives" if name == "disks" else name))
            time.sleep(1.2)

        for theme in ("dark", "light"):
            pg.evaluate("t=>DITTheme.set(t)", theme)
            for v in ("offload", "reports", "clips", "match", "setup", "calc", "system", "alerts", "disks", "group", "agents"):
                go_view(v); audit(theme + ":" + v)
            go_view("clips")
            pg.locator(".clr .nmb").first.click(); pg.wait_for_selector(".drw.on"); time.sleep(0.5); audit(theme + ":drawer")
            pg.keyboard.press("Escape"); time.sleep(0.5); assert pg.locator(".drw").count() == 0
            assert pg.evaluate("document.activeElement.className").find("nmb") >= 0, "focus must return to what opened the drawer"
            go_view("reports"); pg.click("#mk-open"); pg.wait_for_selector("#mroot"); audit(theme + ":make-report"); pg.keyboard.press("Escape"); time.sleep(0.3)
            pg.click("#nle-open"); pg.wait_for_selector("#nroot .nle"); audit(theme + ":nle"); pg.keyboard.press("Escape"); time.sleep(0.3)
            pg.click("#theme"); pg.wait_for_selector("#thememenu"); audit(theme + ":theme-menu"); pg.keyboard.press("Escape")
        out["audited_screens"] = len(audits)

        # ---- sections: keyboard reorder, survives a repaint and a reload, Reset order
        pg.evaluate("DITTheme.set('dark')"); go_view("setup")
        ids0 = pg.eval_on_selector_all("#main [data-sec]", "n=>n.map(x=>x.dataset.sec)"); assert len(ids0) >= 4, ids0
        g = pg.locator('#main [data-sec] [data-sgrip]').nth(0); g.focus(); pg.keyboard.press("ArrowDown"); time.sleep(0.4)
        vis = lambda: pg.evaluate("[...document.querySelectorAll('#main [data-sec]')].sort((a,b)=>(+a.style.order||0)-(+b.style.order||0)).map(x=>x.dataset.sec)")
        ids1 = vis(); assert ids1 != ids0 and ids1[1] == ids0[0], (ids0, ids1)
        go_view("offload"); go_view("setup"); assert vis() == ids1, "order must survive a repaint"
        pg.reload(); pg.wait_for_selector(".tab"); go_view("setup"); assert vis() == ids1, ("order must survive a reload", ids1, vis(), pg.evaluate("[S.view, JSON.stringify(S.st.settings.ui_order), localStorage.getItem('dit-sec-order')]"))
        assert pg.locator("[data-sreset], .secbar:not([hidden])").count() == 0, "no sticky reset strip on the page any more"
        pg.evaluate("show('layout')"); pg.wait_for_selector("#rr-reset-secs"); pg.click("#rr-reset-secs"); time.sleep(0.4)       # Reset section order now lives in Settings > Layout
        go_view("setup"); assert vis() == ids0
        out["sections_reorder"] = True

        # ---- Match view: keyboard pairing picks up, moves, cancels
        go_view("match"); card = pg.locator("[data-mk]").first; card.focus(); pg.keyboard.press("Enter"); assert pg.locator(".held").count() == 1
        pg.keyboard.press("Escape"); assert pg.locator(".held").count() == 0
        out["match_cards"] = pg.locator("[data-mk]").count()

        # ---- phone: no horizontal scroll, bottom sheet for the drawer
        pg.set_viewport_size({"width": 390, "height": 844})
        for v in ("offload", "reports", "clips", "match", "setup"):
            go_view(v); assert pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 1, v
        go_view("clips"); pg.locator(".clr .nmb").first.click(); pg.wait_for_selector(".drw.on"); time.sleep(0.5)
        box = pg.locator(".drw-panel").bounding_box(); assert box["y"] > 100 and box["width"] >= 389, box
        pg.keyboard.press("Escape")
        out["errors"] = errs; out["dialogs"] = dialogs
        assert not errs and not dialogs, out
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
