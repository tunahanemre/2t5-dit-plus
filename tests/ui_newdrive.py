"""Headless UI check for fix/newdrive-copy-flow (ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest). MOCKS ONLY: the real server and UI run on a private data
folder, and /api/state + /api/drives/** are fulfilled in the page. No real card, no live app, nothing opens on a screen.
Checks:
  * no project -> "Copy this card" closes the popup, lands on the Offload page with that card selected, says "No project is set" in place, lets the project be picked or created there, and has NO Start until then;
    nothing is started by the choice (no /start call)
  * project set -> the same page is ready with an enabled Start; Start calls /start once; a refused Start (400) is written in the panel
  * Enter picks the suggested choice; Backup and Ignore close the popup with an in-page result (Undo bar); a refused choice (409) keeps the popup and writes the reason inside it
  * a read-only listener (state.drive_choice false): buttons disabled and one plain line, no silent click
  * no native dialog; the popup keeps the size of the other popups; look A (radius 0, no left stripe) on the new panel
  * the banner band: with "1 drive is waiting" AND "Lost connection" showing, no banner box intersects any text or control of any page (all 8 tabs) at 1440 and 390
usage: DIT_VENV_PY=<server python> python3 tests/ui_newdrive.py [SHOT_DIR]"""
import json, os, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = int(os.environ.get("DIT_TEST_PORT", "2598"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uind-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uindvols-")
py = os.environ.get("DIT_VENV_PY", sys.executable)
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40, DIT_NO_GUI_OPEN="1")
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


D_UNTITLED = {"drive_key": "k-untitled", "name": "Untitled", "mount": "/Volumes/Untitled", "size": 63_800_000_000, "fs": "exFAT", "suggestion": "card",
              "why": "It has a camera card layout (DCIM).", "card_family": "dcim", "seen_at": "2026-11-10T10:00:00Z"}
PROJ = {"id": 7, "name": "2026-11-ACME-SPOT", "client": "ACME", "status": "open"}
M = {"pending": [], "cards": [], "project": None, "calls": [], "ro": False, "choice_ok": True, "choose_status": 200, "start_status": 200, "state_fail": False, "mock": True}


def card_row(d, project):
    return {"key": "c:U1", "type": "card", "name": d["name"], "capacity": d["size"], "family": "dcim", "drive_key": d["drive_key"], "awaiting_copy": True, "copy_chosen": True, "project_set": bool(project),
            "state": "waiting_copy", "label": "Ready: press Start to copy this card" if project else "No project is set: pick or create it on the Offload page, then press Start", "mount": d["mount"], "read_only": True}


def install(pg):
    def state(route):
        if M["state_fail"]:
            return route.abort()
        r = route.fetch(); j = r.json()
        j["project"] = M["project"]; j["pending_drives"] = list(M["pending"]); j["drives_pending"] = len(M["pending"]); j["drive_choice"] = not M["ro"]
        j["cards"] = [c for c in j.get("cards", []) if c.get("type") != "card"] + [dict(c) for c in M["cards"]]
        j.setdefault("settings", {})["card_start"] = "ask"
        if M["ro"]:
            j["read_only"] = True
        route.fulfill(json=j)

    def drives(route):
        req = route.request; url = req.url.split("/api/drives/")[1]; M["calls"].append((req.method, url, req.post_data))
        if req.method == "GET":
            return route.fulfill(json=M["pending"] if url == "pending" else [])
        key, act = url.split("/")
        if act == "choose":
            if M["choose_status"] != 200:
                return route.fulfill(status=M["choose_status"], json={"error": "This Mac is not the primary (role: standby), so it cannot do that."})
            role = json.loads(req.post_data)["role"]
            d = next((x for x in M["pending"] if x["drive_key"] == key), None)
            M["pending"] = [x for x in M["pending"] if x["drive_key"] != key]
            if role == "card" and d:
                M["cards"] = [card_row(d, M["project"])]
                return route.fulfill(json={"ok": True, "role": "card", "copying": False, "next": "offload", "card_key": key, "project": bool(M["project"])})
            return route.fulfill(json={"ok": True, "role": role})
        if act == "start":
            if M["start_status"] != 200:
                return route.fulfill(status=M["start_status"], json={"error": "No project is set. Pick or create the project on the Offload page first, then press Start. Nothing was copied."})
            M["cards"] = []
            return route.fulfill(json={"ok": True})
        route.fulfill(json={"ok": True})
    pg.route("**/api/state", state); pg.route("**/api/drives/**", drives)


def calls(a):
    return [c for c in M["calls"] if c[1].endswith("/" + a)]


OVERLAP = """()=>{
  const vis=(e)=>{const cs=getComputedStyle(e);if(cs.display==='none'||cs.visibility==='hidden'||parseFloat(cs.opacity)===0)return false;const r=e.getBoundingClientRect();return r.width>1&&r.height>1};
  const bars=[...document.querySelectorAll('#bars > *')].filter((b)=>!b.hidden&&vis(b)).map((b)=>({id:b.id,r:b.getBoundingClientRect()}));
  const boxes=[...document.querySelectorAll('#bars > *')].filter((b)=>!b.hidden&&vis(b)).flatMap((b)=>[...b.querySelectorAll('.ctext,button')].filter(vis).map((e)=>({id:b.id+'>'+(e.id||e.className),r:e.getBoundingClientRect()})));
  const hit=(a,b)=>a.left<b.right-0.5&&a.right>b.left+0.5&&a.top<b.bottom-0.5&&a.bottom>b.top+0.5;
  const bad=[];
  for(let i=0;i<boxes.length;i++)for(let j=i+1;j<boxes.length;j++){if(boxes[i].id.split('>')[0]!==boxes[j].id.split('>')[0]&&hit(boxes[i].r,boxes[j].r))bad.push(['bar-bar',boxes[i].id,boxes[j].id])}
  const sel='#phead *,#main *';
  document.querySelectorAll(sel).forEach((e)=>{
    if(e.closest('[hidden],.dlg-bg,.drw,.plyr,.sd')||!vis(e))return;
    if(!(e.matches('h1,h2,h3,button,input,select,textarea,a,label,.chip,.btn,summary')||[...e.childNodes].some((n)=>n.nodeType===3&&n.textContent.trim())))return;
    const r=e.getBoundingClientRect(); if(r.bottom<0||r.top>innerHeight)return;
    for(const b of bars){ if(hit(r,b.r))bad.push([b.id,(e.id||e.className||e.tagName)+':'+(e.textContent||'').trim().slice(0,30)]); }
  });
  return {bars:bars.map((b)=>[b.id,Math.round(b.r.top),Math.round(b.r.bottom)]),bad:bad.slice(0,8),n:boxes.length};}"""

out = {"ok": False, "browser_instances": 1}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) 2T5-DIT-Plus/1.0")
        pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and "ERR_FAILED" not in m.text and "Failed to load resource" not in m.text and errs.append(m.text))
        pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:300]))
        pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        install(pg)
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.wait_for_timeout(2500)

        def arrive():
            M["pending"] = [dict(D_UNTITLED)]; M["cards"] = []; M["calls"].clear()
            pg.evaluate("show('library')"); pg.wait_for_selector("#dv-scrim .dv", timeout=15000); pg.wait_for_timeout(1000)

        # ---- 1. NO PROJECT: Copy this card -> popup closed, Offload page, the card selected, project prompt, no Start, nothing started
        M["project"] = None; arrive()
        size_popup = pg.evaluate("(()=>{const r=document.querySelector('#dv-scrim .dv').getBoundingClientRect();return [Math.round(r.width),Math.round(r.height)]})()")
        pg.click('[data-dv-role="card"]')
        pg.wait_for_selector('#newcard [data-nc-key="k-untitled"]', timeout=10000)
        assert pg.locator("#dv-scrim").is_hidden(), "popup must be closed"
        assert pg.evaluate("S.view") == "offload"
        sec = pg.locator('[data-nc-key="k-untitled"]')
        assert "untitled" in sec.inner_text().lower() and "no project is set" in sec.inner_text().lower(), sec.inner_text()
        assert sec.locator("[data-nc-start]").is_disabled(), "no Start without a project"
        assert pg.locator("#nc-np").count() == 1 and pg.locator("[data-nc-create]").count() == 1
        assert not calls("start"), "the choice must never start the copy"
        assert sec.get_attribute("data-selected") == "1"
        out["no_project"] = {"popup": size_popup}

        # ---- 2. PROJECT SET: the same page, ready; Start is explicit
        M["project"] = PROJ; arrive(); pg.click('[data-dv-role="card"]'); pg.wait_for_selector('#newcard [data-nc-key="k-untitled"]')
        assert "Ready" in pg.locator('[data-nc-key="k-untitled"]').inner_text() or "Project:" in pg.locator('[data-nc-key="k-untitled"]').inner_text()
        assert pg.locator("[data-nc-start]").is_enabled() and not calls("start")
        M["start_status"] = 400; pg.click("[data-nc-start]"); pg.wait_for_selector("[data-nc-err]")
        assert "No project is set" in pg.locator("[data-nc-err]").inner_text(), "a refused Start is written in the panel"
        M["start_status"] = 200; pg.click("[data-nc-start]"); pg.wait_for_timeout(1500)
        assert len(calls("start")) == 2 and pg.locator("#newcard [data-nc-key]").count() == 0
        out["project_set"] = True

        # ---- 3. Enter = the suggested choice (after the keystroke guard)
        M["project"] = PROJ; arrive(); pg.wait_for_timeout(900); pg.keyboard.press("Enter")
        pg.wait_for_selector('#newcard [data-nc-key="k-untitled"]', timeout=10000); assert json.loads(calls("choose")[0][2]) == {"role": "card"}

        # ---- 4. Backup / Ignore: popup closes, an in-page result (Undo bar) says what happened
        for role, word in (("target", "backup drive"), ("ignore", "ignored")):
            arrive(); pg.click('[data-dv-role="%s"]' % role); pg.wait_for_timeout(700)
            assert pg.locator("#dv-scrim").is_hidden(), role
            assert word in pg.locator("#undo").inner_text().lower(), (role, pg.locator("#undo").inner_text())
        # Decide later closes the popup
        arrive(); pg.click("[data-dv-later]"); pg.wait_for_timeout(300); assert pg.locator("#dv-scrim").is_hidden() and pg.locator("#dvbar").is_visible()
        # a refused choice keeps the popup open and says why INSIDE it
        M["choose_status"] = 409; M["pending"] = [dict(D_UNTITLED, drive_key="k-two")]; M["calls"].clear(); pg.evaluate("show('library')"); pg.wait_for_selector("#dv-scrim .dv", timeout=15000)
        pg.wait_for_timeout(900); pg.click('[data-dv-role="ignore"]'); pg.wait_for_timeout(600)
        assert pg.locator("#dv-scrim .dv").is_visible() and "not the primary" in pg.locator("#dv-err").inner_text()
        assert pg.evaluate("(()=>{const r=document.querySelector('#dv-scrim .dv').getBoundingClientRect();return [Math.round(r.width),Math.round(r.height)]})()") == size_popup, "the popup never changes size"
        M["choose_status"] = 200

        # ---- 5. read-only listener: disabled + one plain line
        M["ro"] = True; M["pending"] = [dict(D_UNTITLED, drive_key="k-three")]; pg.evaluate("show('library')"); pg.wait_for_timeout(2500)
        pg.evaluate("document.querySelector('#dvmore') && document.querySelector('#dvmore').click()"); pg.wait_for_selector("#dv-scrim .dv", timeout=10000)
        assert all(x.is_disabled() for x in pg.locator(".dv-b").all()) and "Open DIT+ on the Mac" in pg.locator("[data-dv-ro]").inner_text()
        M["ro"] = False; M["pending"] = []; pg.wait_for_timeout(2500)

        # ---- 6. look A on the panel
        M["project"] = None; arrive(); pg.click('[data-dv-role="card"]'); pg.wait_for_selector("#newcard .nc")
        look = pg.evaluate("(()=>{const e=document.querySelector('#newcard .nc'),cs=getComputedStyle(e);return [cs.borderTopLeftRadius,cs.borderLeftWidth,cs.borderRightWidth]})()")
        assert look[0] == "0px" and look[1] == look[2], look
        if shots:
            pg.screenshot(path=os.path.join(shots, "offload-card-ready-1440.png"))

        # ---- 7. THE BANNER BAND: both banners, every tab, 1440 and 390
        M["cards"] = []; M["project"] = PROJ
        views = [v for v in ("offload", "library", "dailies", "sync", "drives", "reports", "calc", "settings") if pg.evaluate("v=>!!VIEWS[v]||document.querySelector('.tab[data-v=\"'+v+'\"]')!==null", v)]
        out["views"] = views
        for width in (1440, 390):
            pg.set_viewport_size({"width": width, "height": 900 if width > 400 else 844})
            M["pending"] = [dict(D_UNTITLED, drive_key="k-band-%d" % width)]; pg.evaluate("show('offload')"); pg.wait_for_selector("#dv-scrim .dv", timeout=15000); pg.wait_for_timeout(900)
            pg.click("[data-dv-later]"); pg.wait_for_timeout(300)
            M["state_fail"] = True; pg.wait_for_selector("#conn:not([hidden])", timeout=15000); pg.wait_for_timeout(500)
            assert pg.locator("#dvbar").is_visible() and pg.locator("#conn").is_visible(), "both banners must be showing"
            for v in views:
                pg.evaluate("v=>show(v)", v); pg.wait_for_timeout(900)
                r = pg.evaluate(OVERLAP)
                assert not r["bad"] and r["n"] >= 2, (width, v, r)
                if shots and v in ("offload", "library"):
                    pg.screenshot(path=os.path.join(shots, "band-%s-%d.png" % (v, width)))
            M["state_fail"] = False; pg.wait_for_timeout(2500)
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
