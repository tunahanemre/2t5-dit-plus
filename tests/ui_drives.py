"""Headless UI check for "every drive asks once" (ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest).
The REAL server and UI run on a private data folder. The drive API of feature/drive-ask-once is MOCKED in the page with Playwright routes, exactly as the contract in ui/drives.js says:
  /api/state gets drives_pending + settings.card_start; GET /api/drives/pending | known; POST /api/drives/{key}/choose | start | forget; POST /api/settings {card_start}.
Checks: nothing is asked of an older server (no drives_pending in state -> zero calls), the prompt shows on any screen with name/size/fs/suggestion/why, three buttons, the suggested one has focus
and Enter picks it, queue of two, archive drive without "Copy this card" and its reason, Decide later / Esc -> bar -> Choose, Tab stays inside, Undo = Forget, read-only, the waiting remembered card
(Copy this card -> /start), Setup -> Drives (setting, role change, Forget), look A on every new element (radius 0, no left stripe), no native dialog, no console error, 390 px without horizontal scroll.
usage: DIT_VENV_PY=<server python> python3 tests/ui_drives.py SHOT_DIR      (the python that runs this needs Playwright)"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = int(os.environ.get("DIT_TEST_PORT", "2597"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uidrv-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uidrvvols-")
py = os.environ.get("DIT_VENV_PY", sys.executable)
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40)
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


AUDIT = """()=>{
  const bad=[], left=[]; const circle=(e)=>{const c=(e.className&&e.className.baseVal!==undefined)?e.className.baseVal:String(e.className||'');return /(^|\\s)(sdot|dot|pl|ring|ph-dot)(\\s|$)/.test(c)||e.tagName==='circle'||(e.closest&&e.closest('.live,.pulse,.brand,.circ,.sgrip'))&&e.tagName==='I'};
  const rad=(cs)=>['borderTopLeftRadius','borderTopRightRadius','borderBottomLeftRadius','borderBottomRightRadius'].some(k=>parseFloat(cs[k])>0);
  document.querySelectorAll('body *').forEach(e=>{
    if(e.tagName==='SCRIPT'||e.tagName==='STYLE')return; const cs=getComputedStyle(e); if(cs.display==='none')return;
    if(rad(cs)&&!circle(e))bad.push(e.tagName+'.'+String(e.className&&e.className.baseVal!==undefined?e.className.baseVal:e.className)+' '+cs.borderTopLeftRadius);
    ['::before','::after'].forEach(p=>{const c2=getComputedStyle(e,p); if(c2.content&&c2.content!=='none'&&rad(c2)&&!circle(e)&&!e.matches('.brand,.ph.cur'))bad.push(e.tagName+'.'+e.className+p)});
    const lw=parseFloat(cs.borderLeftWidth), rw=parseFloat(cs.borderRightWidth);
    if(cs.borderLeftStyle!=='none'&&lw>=2&&lw>rw&&!e.matches('.drw-panel'))left.push(e.tagName+'.'+e.className+' left '+lw+'px');
    if(/inset\\s+-?[1-9]\\d*px\\s+0(px)?\\s+0/.test(cs.boxShadow))left.push(e.tagName+'.'+e.className+' inset shadow');
  });
  return {bad:[...new Set(bad)].slice(0,15), left:[...new Set(left)].slice(0,15)};}"""

D_CARD = {"drive_key": "k-sony", "name": "SONY_A001_CARD", "mount": "/Volumes/SONY_A001_CARD", "size": 256_000_000_000, "fs": "exFAT", "suggestion": "card",
          "why": "Looks like a Sony card: PRIVATE/M4ROOT at the top.", "card_family": "sony-xavc", "seen_at": "2026-11-08T10:00:00Z"}
D_TARGET = {"drive_key": "k-eagle", "name": "EAGLE-SSD-2TB", "mount": "/Volumes/EAGLE-SSD-2TB", "size": 2_000_000_000_000, "fs": "APFS", "suggestion": "target",
            "why": "Looks like a backup drive: 1.1 TB free, nothing camera-like on it.", "seen_at": "2026-11-08T10:01:00Z"}
D_ARCH = {"drive_key": "k-arch", "name": "STUDIO-SYS-04", "mount": "/Volumes/STUDIO-SYS-04", "size": 2_000_000_000_000, "fs": "HFS+", "suggestion": "ignore",
          "why": "This is one of your archive drives: 2T5 system folders are at the top.", "card_allowed": False, "card_blocked_why": "STUDIO-SYS-04 is an archive drive, so it can never be a camera card.", "seen_at": "2026-11-08T10:02:00Z"}
D_START = {"drive_key": "k-b002", "name": "A_B002", "mount": "/Volumes/A_B002", "size": 512_000_000_000, "fs": "exFAT", "suggestion": "card", "kind": "start", "camera": "Cam A · Sony FX6",
           "why": "Remembered camera card. Nothing is copied until you click.", "seen_at": "2026-11-08T10:03:00Z"}
KNOWN = [
    {"drive_key": "k-old", "name": "SONY_A000_CARD", "size": 256_000_000_000, "fs": "exFAT", "role": "card", "chosen_at": "2026-11-05T09:00:00Z", "attached": False},
    {"drive_key": "k-bk", "name": "BACKUP-A", "size": 4_000_000_000_000, "fs": "APFS", "role": "target", "chosen_at": "2026-11-05T09:02:00Z", "attached": True},
    {"drive_key": "k-studio_sys_01", "name": "STUDIO-SYS-01", "size": 2_000_000_000_000, "fs": "APFS", "role": "ignore", "chosen_at": "2026-11-05T09:05:00Z", "attached": True, "card_allowed": False,
     "card_blocked_why": "STUDIO-SYS-01 is an archive drive, so it can never be a camera card."}]

M = {"pending": [], "known": [], "calls": [], "card_start": "ask", "ro": False, "mock": False}


def install(pg):
    def state(route):
        r = route.fetch(); j = r.json()
        if M["mock"]:
            j["drives_pending"] = len(M["pending"]); j.setdefault("settings", {})["card_start"] = M["card_start"]
        else:                                                   # "older server" phase: the merged server has the feature, so take it out of the answer the page sees
            j.pop("drives_pending", None); j.pop("pending_drives", None); j.get("settings", {}).pop("card_start", None)
        if M["ro"]:
            j["read_only"] = True; j["drive_choice"] = False
        route.fulfill(json=j)

    def drives(route):
        req = route.request; url = req.url.split("/api/drives/")[1]; M["calls"].append((req.method, url, req.post_data))
        if req.method == "GET":
            return route.fulfill(json=M["pending"] if url == "pending" else M["known"])
        key, act = url.split("/")
        if act == "choose":
            role = json.loads(req.post_data)["role"]
            d = next((x for x in M["pending"] if x["drive_key"] == key), None)
            M["pending"] = [x for x in M["pending"] if x["drive_key"] != key]
            k = next((x for x in M["known"] if x["drive_key"] == key), None)
            if k: k["role"] = role
            elif d: M["known"].append({"drive_key": key, "name": d["name"], "size": d["size"], "fs": d["fs"], "role": role, "chosen_at": "2026-11-08T10:05:00Z", "attached": True, "card_allowed": d.get("card_allowed", True)})
        elif act == "forget":
            M["known"] = [x for x in M["known"] if x["drive_key"] != key]
        elif act == "start":
            M["pending"] = [x for x in M["pending"] if x["drive_key"] != key]
        route.fulfill(json={"ok": True})

    def settings(route):
        b = json.loads(route.request.post_data or "{}")
        if "card_start" in b:
            M["card_start"] = b["card_start"]; M["calls"].append(("POST", "settings", route.request.post_data)); return route.fulfill(json={"ok": True})
        route.continue_()
    pg.route("**/api/state", state); pg.route("**/api/drives/**", drives); pg.route("**/api/settings", settings)


def calls(kind):
    return [c for c in M["calls"] if c[1].endswith(kind) or c[1] == kind]


out = {"ok": False, "browser_instances": 1}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    try:
        pid = call("GET", "/projects")["projects"][0]["id"]
    except Exception:
        pid = None
    if pid is None:
        call("POST", "/project", {"name": "2026-11-ACME-SPOT", "client": "ACME", "daily_gb": 200})
        pid = call("GET", "/projects")["projects"][0]["id"]
    call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs, reqs = [], [], []
        ctx = b.new_context(viewport={"width": 1440, "height": 900}); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:300]))
        pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss())); pg.on("request", lambda r: reqs.append(r.url))
        install(pg)
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.wait_for_timeout(3500)
        out["asked_older_server"] = len([u for u in reqs if "/api/drives/" in u]); assert out["asked_older_server"] == 0, "an older server must never be asked for the drive routes"
        assert pg.locator("#dv-scrim").count() == 0 or pg.locator("#dv-scrim").is_hidden()

        def shot(name):
            if shots:
                for th in ("dark", "light"):
                    pg.evaluate("t=>DITTheme.set(t)", th); pg.wait_for_timeout(250)
                    w = pg.viewport_size["width"]
                    pg.screenshot(path=os.path.join(shots, "%s-%s-%d.png" % (name, th, w)))

        def element_shot(name, sel):
            if shots:
                for th in ("dark", "light"):
                    pg.evaluate("t=>DITTheme.set(t)", th); pg.wait_for_timeout(250)
                    pg.locator(sel).first.scroll_into_view_if_needed()
                    pg.locator(sel).first.screenshot(path=os.path.join(shots, "%s-%s-%d.png" % (name, th, pg.viewport_size["width"])))

        def audit(tag):
            for th in ("dark", "light"):
                pg.evaluate("t=>DITTheme.set(t)", th); r = pg.evaluate(AUDIT); assert not r["bad"] and not r["left"], (tag, th, r)

        def arrive(*items, view="reports"):
            M["mock"] = True; M["pending"] = [dict(x) for x in items]; M["calls"].clear()
            pg.evaluate("window.DITDrives && 0"); pg.evaluate("show('%s')" % view) if view in ("reports", "offload") else None      # the phone bar of UI2 keeps Reports under More: navigate by name
            pg.wait_for_selector("#dv-scrim:not([hidden]) .dv", timeout=8000)

        def clear():
            M["pending"] = []; pg.wait_for_timeout(3400)

        # ---- 1. a Sony card, seen from the Reports tab (any screen)
        arrive(D_CARD)
        txt = pg.inner_text("#dv-scrim")
        for s in ("SONY_A001_CARD", "256", "exFAT", "Looks like a Sony card: PRIVATE/M4ROOT at the top.", "Copy this card", "Use as a backup drive", "Ignore this drive", "Suggested"):
            assert s.lower() in txt.lower(), (s, txt)
        assert pg.locator(".dv-b").count() == 4          # card, backup, ignore, off limits
        # B1 (stranger-drives-player-04): when the suggestion is "Camera card" the dialog itself takes focus, never the Copy button, so a stray Enter cannot copy a whole drive
        assert pg.evaluate("document.activeElement.classList.contains('dv') && document.activeElement.closest('#dv-scrim') !== null"), "the dialog must have focus, not the Copy button"
        assert pg.evaluate("document.querySelector('#dv-scrim [data-def]').dataset.dvRole") == "card", "the suggested button must be the Camera card one"
        assert pg.evaluate("document.querySelector('#dv-scrim [role=alertdialog]') !== null")
        out["card_text"] = txt[:120]
        shot("card-suggestion"); audit("prompt-card")
        for _ in range(12):                                             # Tab never leaves the prompt
            pg.keyboard.press("Tab"); assert pg.evaluate("!!document.activeElement.closest('#dv-scrim')"), "focus escaped"
        pg.evaluate("document.querySelector('#dv-scrim [data-def]').focus()")
        pg.wait_for_timeout(900)                                        # an Enter in the first 800 ms after the prompt opens is ignored on purpose (a keystroke already in flight)
        pg.keyboard.press("Enter"); pg.wait_for_selector("#undo:not([hidden])", timeout=5000)
        c = calls("choose"); assert c and json.loads(c[0][2]) == {"role": "card"}, M["calls"]
        assert "will be copied as a camera card" in pg.inner_text("#undo") and pg.locator("#dv-scrim:not([hidden])").count() == 0
        shot("after-choice-undo")
        pg.click("#undo-go"); pg.wait_for_timeout(500)
        assert calls("forget") and "k-sony" in calls("forget")[0][1], "Undo must be Forget"
        out["undo_is_forget"] = True
        clear()

        # ---- 2. a backup drive; click, not Enter
        arrive(D_TARGET); assert pg.evaluate("document.activeElement.dataset.dvRole") == "target"
        shot("backup-suggestion"); audit("prompt-target")
        pg.click('[data-dv-role="ignore"]'); pg.wait_for_timeout(400)
        assert json.loads(calls("choose")[0][2]) == {"role": "ignore"}
        clear()

        # ---- 3. archive drive: no "Copy this card", the reason, ignore is the default
        arrive(D_ARCH)
        assert pg.locator('[data-dv-role="card"]').count() == 0 and pg.locator(".dv-b").count() == 3
        assert "can never be a camera card" in pg.inner_text(".dv-block") and pg.evaluate("document.activeElement.dataset.dvRole") == "ignore"
        shot("archive-card-hidden"); audit("prompt-archive")
        clear()

        # ---- 4. two queued: one prompt, 1 of 2, then the next
        arrive(D_CARD, D_TARGET)
        assert "1 of 2" in pg.inner_text(".dv-count").lower() and "EAGLE-SSD-2TB" in pg.inner_text(".dv-next")
        shot("two-queued"); audit("prompt-queue")
        pg.wait_for_timeout(900)                                        # Enter is ignored in the first 800 ms after a prompt opens
        pg.keyboard.press("Enter"); pg.locator(".dv-name", has_text="EAGLE-SSD-2TB").wait_for(timeout=5000)
        assert "1 of" not in pg.inner_text(".dv-count").lower() and pg.evaluate("document.activeElement.dataset.dvRole") == "target"
        # ---- Decide later / Esc -> bar -> Choose
        pg.keyboard.press("Escape"); pg.wait_for_selector("#dvbar:not([hidden])"); assert pg.locator("#dv-scrim:not([hidden])").count() == 0
        assert "waiting for your choice" in pg.inner_text("#dvbar")
        pg.wait_for_timeout(2500); assert pg.locator("#dv-scrim:not([hidden])").count() == 0, "a polled repaint must not reopen a prompt the user put off"
        pg.click("#dvmore"); pg.wait_for_selector("#dv-scrim:not([hidden]) .dv")
        pg.click('[data-dv-role="target"]'); pg.wait_for_timeout(500); clear()

        # ---- 5. the waiting remembered card (card_start = ask)
        arrive(D_START)
        assert pg.locator(".dv-b").count() == 1 and "Copy this card" in pg.inner_text(".dv-b")
        t = pg.inner_text("#dv-scrim")
        for s in ("A_B002", "512", "Cam A · Sony FX6", "Nothing is copied until you click"):
            assert s in t, (s, t)
        shot("copy-this-card-waiting"); audit("prompt-start")
        pg.click('[data-dv-role="card"]'); pg.wait_for_timeout(400)
        assert calls("start") and "k-b002" in calls("start")[0][1] and not calls("choose")
        clear()

        # ---- 6. read-only page: buttons disabled and say so
        M["ro"] = True; arrive(D_TARGET); pg.wait_for_timeout(1800)
        assert pg.locator(".dv-b[disabled]").count() == 4 and "read-only" in pg.inner_text("#dv-scrim")
        M["ro"] = False; clear(); pg.wait_for_timeout(1800)

        # ---- 7. Setup -> Drives
        M["known"] = [dict(x) for x in KNOWN]
        pg.evaluate("show('drives')"); pg.wait_for_selector("#dv-panel .dv-row")
        assert pg.locator("#dv-panel .dv-row").count() == 3 and pg.locator('input[name="dv-cs"][value="ask"]').is_checked()
        assert pg.locator('[data-dv-set="card"][data-key="k-studio_sys_01"]').is_disabled(), "an archive drive cannot be made a card"
        element_shot("setup-drives", "#dv-panel"); audit("setup-drives")
        M["calls"].clear()
        pg.click('input[name="dv-cs"][value="auto"]'); pg.wait_for_timeout(700)
        assert any(c[1] == "settings" and json.loads(c[2]) == {"card_start": "auto"} for c in M["calls"]), M["calls"]
        pg.click('input[name="dv-cs"][value="ask"]'); pg.wait_for_timeout(500)
        pg.click('[data-dv-set="target"][data-key="k-old"]'); pg.wait_for_timeout(700)
        assert json.loads(calls("choose")[0][2]) == {"role": "target"} and pg.locator('[data-dv-set="target"][data-key="k-old"]').get_attribute("aria-pressed") == "true"
        pg.click('[data-dv-forget="k-bk"]'); pg.wait_for_timeout(900)
        assert calls("forget") and pg.locator("#dv-panel .dv-row").count() == 2
        out["setup_drives"] = True
        M["known"] = [dict(x) for x in KNOWN]; pg.evaluate("show('drives')"); pg.wait_for_selector("#dv-panel .dv-row")

        # ---- phone
        pg.set_viewport_size({"width": 390, "height": 844})
        for name, items in (("card-suggestion", [D_CARD]), ("backup-suggestion", [D_TARGET]), ("archive-card-hidden", [D_ARCH]), ("two-queued", [D_CARD, D_TARGET]), ("copy-this-card-waiting", [D_START])):
            arrive(*items); pg.wait_for_timeout(300)
            assert pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 1, name
            box = pg.evaluate("(()=>{const r=document.querySelector('#dv-scrim .dv').getBoundingClientRect();return [r.x,r.width,r.bottom,innerHeight]})()")
            assert box[0] >= 0 and box[1] <= 390 and box[2] <= box[3] + 1, (name, box)
            assert all(pg.evaluate("e=>e.getBoundingClientRect().height", h) >= 44 for h in pg.locator(".dv-b").element_handles()), "touch targets"
            shot(name); audit("phone-" + name); clear()
        pg.evaluate("show('drives')"); pg.wait_for_selector("#dv-panel .dv-row"); pg.wait_for_timeout(500)
        assert pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 1, "setup 390"
        element_shot("setup-drives", "#dv-panel"); audit("phone-setup-drives")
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
