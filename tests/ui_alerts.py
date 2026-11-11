"""Headless UI check of the alerts drawer (bell in the header, drawer, toast, rail fix). ONE Playwright Chromium with a temp profile, closed at the end. Not collected by pytest.
A sandbox server only (port 2631, temp HOME / state / data / volumes, no role seeded, no card watcher), its /api/state and the dismiss / restore routes answered by MOCK data
through page.route, so no alert row, drive or card of the real app is read or changed.
Run: DIT_VENV_PY=<python with the server's deps> python3 tests/ui_alerts.py   (the python that runs it needs Playwright)
Shots: /Volumes/STUDIO-SYS-01/02-AI-PROJECTS/00-SANDBOX/dit-server/alerts-drawer/shots/ (dark + light, 1440 + 390, each under 20:1)."""
import json, os, re, struct, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = int(__import__("os").environ.get("DIT_TEST_PORT", 2631))
SHOTS = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/alerts-drawer/shots"
os.makedirs(SANDBOX, exist_ok=True); os.makedirs(SHOTS, exist_ok=True)
root = tempfile.mkdtemp(prefix="uial-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", sys.executable)
vols = tempfile.mkdtemp(prefix="uialvols-")
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
srv = subprocess.Popen([py, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ui")
NOW = time.time()
iso = lambda ago_s: time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(NOW - ago_s))
CARD = {"key": "c:x01", "type": "card", "name": "X01", "job_id": 1, "state": "running", "label": "Copying", "safe": False, "identity": "resolved", "camera": "Cam X", "card_label": "X01", "roll": "X001",
        "copies": [], "files": 120, "bytes": 3e10, "evidence": [], "alerts": [], "progress": None, "serial": "70253", "capacity": 5e11, "source_name": "X01", "can_resolve": False}
DRIVE = {"key": "d:7", "type": "drive", "name": "ZZZ-AUTO-DELETE-MINI-B", "drive_id": 7, "state": "Assigned", "role": "A", "attached": True, "free": 3e9, "capacity": 5e11, "mount": "/Volumes/ZZZ", "used_by": [], "serial": "s", "uuid": "u"}
def A(i, kind, level, text, card_key=None, ago=180, job_id=None): return {"id": i, "kind": kind, "level": level, "text": text, "card_key": card_key, "created": iso(ago), "tg_state": "off", "job_id": job_id}
LOW = A(5, "disk_nearly_full", "warn", "ZZZ-AUTO-DELETE-MINI-B has only 3 GB free.", "ZZZ-AUTO-DELETE-MINI-B", 240)
MIS = A(6, "camera_mismatch", "warn", "The clips on this card seem to come from a different camera than assigned: clips carry serial 70253 but Cam X is ZZZ-MINC-X1", "Cam X · X01 · roll X001", 150, 1)
INF = A(4, "settings_check", "info", "Settings check (info only): 2 difference(s). frame rate 25 vs 24.", "Cam X · X01 · roll X001", 3000, 1)
WRN = A(3, "report_failed", "warn", "Report could not be built: disk is full.", None, 7200)
M = {"alerts": [], "cards": [CARD, DRIVE], "ro": False, "gone": {}, "posts": []}
def reset(alerts=None): M.update(alerts=[dict(a) for a in (alerts if alerts is not None else [LOW, MIS, INF, WRN])], gone={}, posts=[], ro=False)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def png_ratio(path):
    with open(path, "rb") as f: h = f.read(24)
    w, hh = struct.unpack(">II", h[16:24]); return w / hh, w, hh


out = {"ok": False, "browser_instances": 1, "checks": 0}
def check(cond, what):
    out["checks"] += 1
    assert cond, what


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1440, "height": 900}); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}")
        # The state here is a MOCK (route handler), so the server's push stream never says "changed". Since INSTANT (0977c6f) the page polls only every 30 s while that stream is alive; without
        # EventSource it polls every 1.5 s as before, which is what these checks (a new alert shows within a few seconds) are written for.
        ctx.add_init_script("delete window.EventSource")
        pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append("PAGEERROR " + str(getattr(e, "stack", e))[:300])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))

        def h_state(route):
            r = route.fetch(); j = r.json(); j["alerts"] = [dict(a) for a in M["alerts"]]; j["cards"] = M["cards"]; j["read_only"] = M["ro"]
            route.fulfill(status=200, content_type="application/json", body=json.dumps(j))
        def h_dismiss(route):
            i = int(re.search(r"/alert/(\d+)/dismiss", route.request.url).group(1)); M["posts"].append(("dismiss", i))
            for a in list(M["alerts"]):
                if a["id"] == i: M["alerts"].remove(a); M["gone"][i] = a
            route.fulfill(status=200, content_type="application/json", body='{"ok":true}')
        def h_restore(route):
            i = int(re.search(r"/alert/(\d+)/restore", route.request.url).group(1)); M["posts"].append(("restore", i)); a = M["gone"].pop(i, None)
            if a: M["alerts"].append(a)
            route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "restored": bool(a)}))
        LINK = json.dumps({"role": "primary", "text": "Primary only", "tone": "", "state": "ok"})
        pg.route("**/api/repl/link", lambda r: r.fulfill(status=200, content_type="application/json", body=LINK))      # a normal primary in the shots (the sandbox server has no role set)
        pg.route("**/api/state", h_state); pg.route("**/api/alert/*/dismiss", h_dismiss); pg.route("**/api/alert/*/restore", h_restore)

        def until(expr, timeout=8000, what=""):
            end = time.time() + timeout / 1000
            while time.time() < end:
                if pg.evaluate("!!(%s)" % expr): return
                pg.wait_for_timeout(100)
            diag = pg.evaluate("({view:S.view,active:document.activeElement&&(document.activeElement.tagName+'#'+document.activeElement.id+'.'+document.activeElement.className),toast:(document.getElementById('toast')||{}).textContent,drw:!!document.getElementById('al-drw'),flash:document.querySelectorAll('.al-flash').length,ti:document.querySelectorAll('.dc[tabindex]').length,inert:document.querySelector('.app').hasAttribute('inert'),keys:[...document.querySelectorAll('.dc')].map(n=>n.dataset.key)})")
            raise AssertionError("timeout: %s %s errs=%s" % (what or expr, diag, errs[:4]))

        def fresh(theme="dark", w=1440, h=900, alerts=None, keep_read=False):
            reset(alerts); pg.set_viewport_size({"width": w, "height": h})
            pg.goto("http://127.0.0.1:%d/" % PORT)
            pg.evaluate("(t)=>{try{localStorage.setItem('dit-theme',t);%slocalStorage.setItem('dit-view','offload')}catch(e){}}" % ("" if keep_read else "localStorage.removeItem('dit-alerts-read');sessionStorage.removeItem('dit-alerts-gone');"), theme)
            pg.reload(); pg.wait_for_selector(".tab"); until("S && S.st && S.st.cards.length >= 2 && document.querySelector('.dc')", what="offload cards")
            pg.wait_for_timeout(300)

        def shot(name):
            pg.wait_for_timeout(450); f = os.path.join(SHOTS, name + ".png"); pg.screenshot(path=f); r, w, h = png_ratio(f); assert r < 20 and 1 / r < 20, (name, w, h); return f

        def badge(): return pg.evaluate("(()=>{const n=document.getElementById('al-badge');return {t:n.textContent,hidden:n.hidden,hot:n.classList.contains('hot'),label:document.getElementById('alerts-btn').getAttribute('aria-label')}})()")
        def rect(sel): return pg.evaluate("(s)=>{const r=document.querySelector(s).getBoundingClientRect();return {l:r.left,t:r.top,r:r.right,b:r.bottom,w:r.width,h:r.height}}", sel)

        # ---------- 1. no stacked banners; the bell sits next to the theme button, with the unread count ----------
        fresh()
        check(pg.locator("#banner").count() == 0, "inline banner host removed")
        check(pg.locator("#main .note", has_text="Dismiss").count() == 0 and pg.locator("#main [data-a=dismiss]").count() == 0, "no Dismiss banner in the page body")
        check(pg.evaluate("document.getElementById('alerts-btn').nextElementSibling.id") == "theme", "bell is right before the theme button")
        rb, rt = rect("#alerts-btn"), rect("#theme")
        check(0 <= rt["l"] - rb["r"] <= 24 and abs(rb["t"] - rt["t"]) < 1 and rb["w"] >= 44 and rb["h"] >= 44, ("bell next to theme, 44 px", rb, rt))
        bd = badge(); check(bd["t"] == "4" and not bd["hidden"] and not bd["hot"] and bd["label"] == "Alerts, 4 unread", bd)
        check(pg.evaluate("document.getElementById('nal')") is None and pg.evaluate("document.querySelector('.tab[data-v=settings]').getBoundingClientRect().height") > 0, "no alert count on the rail (it is on the bell only)")
        check(pg.locator(".al-toast").count() == 0, "alerts already there at load are not toasts")
        shot("dark-1440-bell-badge")

        # ---------- 2. the drawer: groups, rows, actions, focus trap, Esc ----------
        pg.click("#alerts-btn"); pg.wait_for_selector(".al-panel")
        check(pg.get_attribute(".al-panel", "role") == "dialog" and pg.get_attribute(".al-panel", "aria-modal") == "true" and pg.get_attribute("#alerts-btn", "aria-expanded") == "true", "dialog semantics")
        check(pg.evaluate("document.activeElement.id") == "al-title", "focus moves into the drawer")
        heads = pg.eval_on_selector_all(".al-sec h3", "n=>n.map(x=>x.childNodes[0].textContent.trim())")
        check(heads == ["Warnings", "Info"], heads)
        rows = pg.eval_on_selector_all(".al-row[data-id]", "n=>n.map(r=>({id:r.dataset.id,src:r.querySelector('.al-src').textContent,msg:r.querySelector('.al-msg').textContent,t:r.querySelector('.al-t').textContent,show:!!r.querySelector('[data-al=show]'),dis:!!r.querySelector('[data-al=dismiss]')}))")
        byid = {r["id"]: r for r in rows}
        check(len(rows) == 4 and byid["5"]["show"] and byid["6"]["show"] and byid["5"]["dis"] and "3 GB free" in byid["5"]["msg"] and "different camera" in byid["6"]["msg"] and "min ago" in byid["5"]["t"], rows)
        small = pg.evaluate("[...document.querySelectorAll('.al-panel button, .al-panel summary')].filter(b=>b.offsetParent&&(b.getBoundingClientRect().height<43.5||b.getBoundingClientRect().width<43.5)).map(b=>b.className+':'+Math.round(b.getBoundingClientRect().width)+'x'+Math.round(b.getBoundingClientRect().height))")
        check(not small, ("44 px targets", small))
        shot("dark-1440-drawer-open")
        inside = []
        for _ in range(24):
            pg.keyboard.press("Tab"); inside.append(pg.evaluate("!!document.activeElement.closest('.al-panel')"))
        for _ in range(8):
            pg.keyboard.press("Shift+Tab"); inside.append(pg.evaluate("!!document.activeElement.closest('.al-panel')"))
        check(all(inside), "Tab and Shift+Tab never leave the drawer")
        check(pg.evaluate("document.querySelector('.app').hasAttribute('inert')"), "page behind is inert")
        pg.keyboard.press("Escape"); until("!document.getElementById('al-drw')", what="drawer closed by Esc")
        check(pg.evaluate("document.activeElement.id") == "alerts-btn" and not pg.evaluate("document.querySelector('.app').hasAttribute('inert')"), "Esc closes, focus returns to the bell")

        # ---------- 3. keyboard shortcut A ----------
        pg.focus("body"); pg.keyboard.press("a"); pg.wait_for_selector(".al-panel"); pg.keyboard.press("Escape"); until("!document.getElementById('al-drw')")
        pg.click("#proj"); until("S.view === 'project'", what="setup page"); pg.focus("body"); pg.keyboard.press("a"); pg.wait_for_selector(".al-panel"); pg.keyboard.press("Escape"); until("!document.getElementById('al-drw')")
        pg.click('.tab[data-v="offload"]'); until("S.view === 'offload' && document.querySelector('.dc')")

        # ---------- 4. Show jumps to the card / the drive ----------
        pg.click("#alerts-btn"); pg.wait_for_selector(".al-panel")
        pg.click('.al-row[data-id="6"] [data-al=show]'); until("!document.getElementById('al-drw')")
        until("document.activeElement && document.activeElement.dataset && document.activeElement.dataset.key === 'c:x01'", what="Show focuses the camera card")
        check(pg.evaluate("document.querySelector('.dc[data-key=\"c:x01\"]').classList.contains('al-flash')"), "card flashes")
        pg.click("#alerts-btn"); pg.wait_for_selector(".al-panel"); pg.click('.al-row[data-id="5"] [data-al=show]'); until("!document.getElementById('al-drw')")
        until("document.activeElement && document.activeElement.dataset && document.activeElement.dataset.key === 'd:7'", what="Show focuses the drive card")
        pg.evaluate("show('reports')"); pg.wait_for_timeout(300)
        pg.click("#alerts-btn"); pg.wait_for_selector(".al-panel"); pg.click('.al-row[data-id="6"] [data-al=show]')
        until("S.view === 'offload' && document.activeElement && document.activeElement.dataset.key === 'c:x01'", what="Show from another page goes to Offload first")

        # ---------- 5. read state: Mark all read; survives a reload ----------
        pg.click("#alerts-btn"); pg.wait_for_selector(".al-panel")
        until("document.querySelectorAll('.al-row.unread').length === 2", what="Show marked the rows it opened as read")
        pg.click("[data-al=markall]"); until("document.getElementById('al-badge').hidden")
        check(badge()["label"] == "Alerts, none unread, 4 open" and pg.locator(".al-row.unread").count() == 0 and pg.is_disabled("[data-al=markall]"), badge())
        pg.keyboard.press("Escape"); pg.reload(); pg.wait_for_selector(".tab"); until("S && S.st"); pg.wait_for_timeout(400)
        check(badge()["hidden"] and pg.locator(".al-toast").count() == 0, "read state kept across a reload")

        # ---------- 6. dismiss, Undo, recently dismissed, Dismiss all ----------
        pg.click("#alerts-btn"); pg.wait_for_selector(".al-panel")
        pg.click('.al-row[data-id="5"] [data-al=dismiss]'); until("!document.querySelector('.al-row[data-id=\"5\"][data-lv]')", what="row gone")
        check(("dismiss", 5) in M["posts"] and pg.locator(".al-undo").count() == 1 and pg.locator(".al-gone summary").inner_text().lower().startswith("recently dismissed (1)"), M["posts"])
        pg.click(".al-undo [data-al=undo]"); until("document.querySelector('.al-row[data-id=\"5\"][data-lv]')", what="Undo brings it back")
        check(("restore", 5) in M["posts"] and pg.locator(".al-gone").count() == 0, M["posts"])
        pg.click("[data-al=dismissall]"); until("document.querySelector('.al-empty')", what="empty state")
        check(pg.locator(".al-undo [data-al=undo]").inner_text() == "Undo all" and pg.locator(".al-gone summary").inner_text().lower().startswith("recently dismissed (4)") and badge()["hidden"], badge())
        check(pg.inner_text("[data-al-sub]") == "All clear" and pg.is_disabled("[data-al=dismissall]"), "sub line + disabled")
        shot("dark-1440-empty")
        pg.click(".al-gone summary"); check(pg.locator(".al-gone .al-row").count() == 4, "dismissed alerts can be viewed")
        pg.click(".al-undo [data-al=undo]"); until("document.querySelectorAll('.al-row[data-lv]').length === 4", what="Undo all")
        pg.keyboard.press("Escape")

        # ---------- 7. a NEW alert that needs action: one toast, then the drawer; the badge turns to the warning color ----------
        fresh(); pg.evaluate("(()=>{try{localStorage.setItem('dit-alerts-read',JSON.stringify([3,4,5,6]))}catch(e){}})()"); pg.reload(); pg.wait_for_selector(".tab"); until("S && S.st"); pg.wait_for_timeout(400)
        check(badge()["hidden"], "all read")
        M["alerts"].insert(0, A(21, "report_failed", "warn", "Report could not be built: disk is full.", None, 5))
        pg.wait_for_timeout(2600); check(pg.locator(".al-toast").count() == 0 and badge()["t"] == "1" and not badge()["hot"], "a warning goes quietly to the drawer (badge, no toast)")
        M["alerts"].insert(0, A(22, "copy_error", "bad", "Copy error: the target ZZZ-MINI-B is full (No space left on device).", "Cam X · X01 · roll X001", 2, 1))
        M["alerts"].insert(0, A(23, "drive_missing", "warn", "Copy B drive ZZZ-MINI-B is not connected.", "ZZZ-MINI-B", 1))
        pg.wait_for_selector(".al-toast", timeout=6000)
        check(pg.locator(".al-toast").count() == 1 and pg.get_attribute(".al-toast", "role") == "alert", "ONE toast")
        tx = pg.inner_text(".al-toast"); check("Copy error" in tx and "(+1 more)" in tx, tx)
        bd = badge(); check(bd["hot"] and bd["t"] == "3" and "some need action" in bd["label"], bd)
        hot_bg = pg.evaluate("[getComputedStyle(document.getElementById('al-badge')).backgroundColor, getComputedStyle(document.documentElement).getPropertyValue('--warn')]")
        check(hot_bg[0] != pg.evaluate("getComputedStyle(document.querySelector('.tab')).backgroundColor"), hot_bg)
        pg.wait_for_timeout(500); shot("dark-1440-toast")
        until("!document.querySelector('.al-toast')", 12000, "toast leaves after a few seconds")
        pg.click("#alerts-btn"); pg.wait_for_selector(".al-panel")
        heads = pg.eval_on_selector_all(".al-sec h3", "n=>n.map(x=>x.childNodes[0].textContent.trim())")
        check(heads[0] == "Needs action" and pg.locator('.al-sec:first-of-type .al-row').count() == 2, heads)
        shot("dark-1440-drawer-needs-action")
        # toast View opens the drawer
        pg.keyboard.press("Escape"); M["alerts"].insert(0, A(24, "verification_failed", "bad", "Verification failed on Copy A.", "Cam X · X01 · roll X001", 1, 1))
        pg.wait_for_selector(".al-toast"); pg.click(".al-toast [data-t=view]"); pg.wait_for_selector(".al-panel"); until("!document.querySelector('.al-toast')", 2000, "View hides the toast")
        pg.keyboard.press("Escape")

        # ---------- 8. read-only page: no Dismiss ----------
        M["ro"] = True; pg.wait_for_timeout(2200); pg.click("#alerts-btn"); pg.wait_for_selector(".al-panel")
        check(pg.locator("[data-al=dismiss]").count() == 0 and pg.locator("[data-al=dismissall]").is_hidden(), "read-only: nothing to dismiss"); pg.keyboard.press("Escape"); M["ro"] = False

        # ---------- 9. Look A on the new parts (radius 0, no left-edge accent), both themes ----------
        AUD = """()=>{const bad=[],left=[];const sel='.al-drw *,.al-toast,.al-toast *,#alerts-btn,#alerts-btn *';
          document.querySelectorAll(sel).forEach(e=>{const cs=getComputedStyle(e);if(cs.display==='none')return;
            if(['borderTopLeftRadius','borderTopRightRadius','borderBottomLeftRadius','borderBottomRightRadius'].some(k=>parseFloat(cs[k])>0))bad.push(e.tagName+'.'+e.className);
            const lw=parseFloat(cs.borderLeftWidth),rw=parseFloat(cs.borderRightWidth);if(cs.borderLeftStyle!=='none'&&lw>=2&&lw>rw)left.push(e.tagName+'.'+e.className);
            if(/inset\\s+-?[1-9]\\d*px\\s+0(px)?\\s+0/.test(cs.boxShadow))left.push(e.tagName+'.'+e.className+' inset');});return {bad,left}}"""
        for th in ("dark", "light"):
            fresh(th); pg.click("#alerts-btn"); pg.wait_for_selector(".al-panel"); pg.wait_for_timeout(350)
            r = pg.evaluate(AUD); check(not r["bad"] and not r["left"], (th, r))
            if th == "light": shot("light-1440-drawer-open")
            pg.keyboard.press("Escape")

        # ---------- 10. phone, 390: bell reachable, drawer full width, no horizontal scroll ----------
        for th in ("dark", "light"):
            fresh(th, 390, 844)
            check(pg.evaluate("document.documentElement.scrollWidth <= 390"), "no horizontal scroll at 390")
            rb, rt = rect("#alerts-btn"), rect("#theme")
            check(rb["r"] <= rt["l"] + 1 and rt["r"] <= 390 and rb["w"] >= 44 and rb["h"] >= 44 and rb["l"] > 0, ("header fits at 390", rb, rt))
            check(badge()["label"] == "Alerts, 4 unread", badge()); shot(th + "-390-bell-badge")
            pg.click("#alerts-btn"); pg.wait_for_selector(".al-panel"); pg.wait_for_timeout(350)
            rp = rect(".al-panel"); check(rp["w"] == 390 and pg.evaluate("document.documentElement.scrollWidth <= 390"), rp)
            small = pg.evaluate("[...document.querySelectorAll('.al-panel button, .al-panel summary')].filter(b=>b.offsetParent&&(b.getBoundingClientRect().height<43.5||b.getBoundingClientRect().width<43.5)).length")
            check(small == 0, "44 px at 390"); shot(th + "-390-drawer-open")
            r = pg.evaluate(AUD); check(not r["bad"] and not r["left"], (th, r))
            pg.keyboard.press("Escape")
            M["alerts"].insert(0, A(30, "card_halted", "bad", "Copy halted: the target ZZZ-MINI-B was unplugged.", "Cam X · X01 · roll X001", 1, 1)); pg.wait_for_selector(".al-toast", timeout=6000)
            check(rect(".al-toast")["l"] >= 0 and rect(".al-toast")["r"] <= 390 and badge()["hot"], "toast fits at 390"); pg.wait_for_timeout(400); shot(th + "-390-toast")
            until("!document.querySelector('.al-toast')", 12000)
            reset([]); pg.wait_for_timeout(2300); pg.click("#alerts-btn"); pg.wait_for_selector(".al-empty"); pg.wait_for_timeout(350); shot(th + "-390-empty"); pg.keyboard.press("Escape")
        fresh("light", 1440, 900, []); pg.click("#alerts-btn"); pg.wait_for_selector(".al-empty"); pg.wait_for_timeout(350); shot("light-1440-empty"); pg.keyboard.press("Escape")
        fresh("light"); M["alerts"].insert(0, A(31, "copy_error", "bad", "Copy error: the target ZZZ-MINI-B is full (No space left on device).", "Cam X · X01 · roll X001", 1, 1)); pg.wait_for_selector(".al-toast", timeout=6000); pg.wait_for_timeout(400); shot("light-1440-toast")

        # ---------- 11. RAIL FIX: a count on a rail item sits at the icon's top-right corner, "99+", labels fit ----------
        RAILJS = """()=>{const res=[];document.querySelectorAll('.tab').forEach(t=>{if(!t.offsetParent)return;const cs=getComputedStyle(t),tr=t.getBoundingClientRect();
            const txt=t.querySelector('.tl');const rg=document.createRange();rg.selectNodeContents(txt);const lr=rg.getBoundingClientRect();
            res.push({label:txt.textContent.trim(),padL:lr.left-tr.left,padR:tr.right-lr.right,tileW:tr.width})});return res}"""
        BADGEJS = """()=>{const t=document.querySelector('.tab[data-v=offload]');let b=t.querySelector('.badge.tst');if(!b){b=document.createElement('small');b.className='badge tst';b.textContent='99+';t.appendChild(b)}
            const ic=t.querySelector('.ic').getBoundingClientRect(),br=b.getBoundingClientRect(),tr=t.getBoundingClientRect();
            return {overlap:!(br.left>=ic.right-0.5||br.right<=ic.left||br.top>=ic.bottom||br.bottom<=ic.top),inTile:br.left>=tr.left&&br.right<=tr.right+0.5&&br.top>=tr.top-0.5,gapX:br.left-ic.right,topDiff:br.top-ic.top,bw:br.width,tw:tr.width}}"""
        for th in ("dark", "light"):
            for (w, h) in ((1440, 900), (390, 844)):
                fresh(th, w, h); labs = pg.evaluate(RAILJS)
                need = 6 if w > 760 else 3
                check(all(x["padL"] >= need and x["padR"] >= need for x in labs), (th, w, "tab labels fit with padding", labs))
                # (UI2: the alert count lives on the bell only; no rail item carries a count any more, so the old badge-corner check is gone)
                # BEFORE (the base build): the same page without alerts.css / alerts.js, with the alert count on More
                rail = {"x": 0, "y": 0, "width": 150, "height": 520} if w > 760 else {"x": 0, "y": h - 90, "width": 390, "height": 90}
                if True:
                    pg.screenshot(path=os.path.join(SHOTS, "rail-after-%s-%d.png" % (th, w)), clip=rail)
                fresh_before = pg.context.new_page()
                fresh_before.route("**/api/state", h_state); fresh_before.route("**/api/repl/link", lambda r: r.fulfill(status=200, content_type="application/json", body=LINK)); fresh_before.route("**/alerts.css", lambda r: r.fulfill(status=200, content_type="text/css", body="")); fresh_before.route("**/alerts.js", lambda r: r.fulfill(status=200, content_type="application/javascript", body=""))
                fresh_before.set_viewport_size({"width": w, "height": h}); fresh_before.goto("http://127.0.0.1:%d/" % PORT)
                M["alerts"] = [dict(A(100 + i, "report_failed", "warn", "x", None, 60)) for i in range(40)]
                fresh_before.evaluate("(t)=>{try{localStorage.setItem('dit-theme',t)}catch(e){}}", th); fresh_before.reload(); fresh_before.wait_for_selector(".tab"); fresh_before.wait_for_timeout(2200)
                fresh_before.screenshot(path=os.path.join(SHOTS, "rail-before-%s-%d.png" % (th, w)), clip=rail); fresh_before.close()
                reset()
        for f in sorted(os.listdir(SHOTS)):
            if f.endswith(".png"): r, w, h = png_ratio(os.path.join(SHOTS, f)); assert r < 20 and 1 / r < 20, (f, w, h)

        # ---------- 12. nothing native, no console error from this feature ----------
        out["console_errors"] = errs[:8]
        check(not dialogs, dialogs)
        check(not [e for e in errs if "PAGEERROR" in e or "alert" in e.lower()], errs[:5])
        b.close()
    out["ok"] = True
except BaseException:
    import traceback; traceback.print_exc(); raise
finally:
    srv.terminate()
    try: srv.wait(timeout=10)
    except Exception: pass
    print(json.dumps(out, indent=1))
    if not out["ok"]: sys.exit(1)
