"""Headless UI check of the update alert: bar under the header, release-notes link, ONE "Update to vX" button, confirm with Cancel focused, progress lines, failure text,
disabled reasons. ONE Playwright Chromium with a temp profile, closed at the end. Not collected by pytest.
A sandbox server only (port 2632, temp HOME / state / data / volumes); /api/update, /api/update/install and /api/state are answered by MOCK data through page.route,
so no real update is downloaded or installed and nothing of the real app is read or changed.
Run: DIT_VENV_PY=<python with the server's deps> python3 tests/ui_update.py   (the python that runs it needs Playwright)
Shots: /Volumes/STUDIO-SYS-01/02-AI-PROJECTS/00-SANDBOX/dit-server/update-ui/shots/ (update-alert|confirm|progress|failed, 1440 and 430)."""
import json, os, re, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = int(os.environ.get("DIT_TEST_PORT", 2632))
SHOTS = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/update-ui/shots"
os.makedirs(SANDBOX, exist_ok=True); os.makedirs(SHOTS, exist_ok=True)
root = tempfile.mkdtemp(prefix="uiupd-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", sys.executable)
vols = tempfile.mkdtemp(prefix="uiupdvols-")
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
srv = subprocess.Popen([py, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
M = {"upd": {}, "posts": [], "fail": False, "running": False, "ro": False}


def reset():
    M.update(upd={"enabled": True, "current": "2.0.0", "tag": "v2.0.1", "url": "https://example.test/releases/v2.0.1", "available": True, "installable": True, "size": 38000000, "last_result": None}, posts=[], fail=False, running=False, ro=False)


out = {"ok": False, "browser_instances": 1, "checks": 0}
def check(cond, what):
    out["checks"] += 1
    assert cond, what


try:
    import urllib.request
    wait_for(lambda: srv.poll() is None and json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=5).read()).get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1440, "height": 900}); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}")
        ctx.add_init_script("delete window.EventSource")
        pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append("PAGEERROR " + str(e)[:300])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))

        def h_state(route):
            r = route.fetch(); j = r.json(); j["read_only"] = M["ro"]
            j["cards"] = [{"key": "c:x01", "type": "card", "name": "X01", "job_id": 1, "state": "running", "label": "Copying", "safe": False}] if M["running"] else []
            route.fulfill(status=200, content_type="application/json", body=json.dumps(j))

        def h_update(route):
            if route.request.method == "GET":
                return route.fulfill(status=200, content_type="application/json", body=json.dumps(M["upd"]))
            M["posts"].append(route.request.url.split("/api")[1])
            if "install" in route.request.url:
                if M["fail"]:
                    return route.fulfill(status=409, content_type="application/json", body=json.dumps({"ok": False, "code": "bad_hash", "error": "the download did not match its checksum"}))
                M["upd"].update(_going=True, _n=0)
                return route.fulfill(status=200, content_type="application/json", body='{"ok":true}')
            route.fulfill(status=200, content_type="application/json", body='{"ok":true}')
        pg.route("**/api/state", h_state); pg.route("**/api/update", h_update); pg.route("**/api/update/*", h_update)

        def until(expr, timeout=8000, what=""):
            import time
            end = time.time() + timeout / 1000
            while time.time() < end:
                if pg.evaluate("!!(%s)" % expr): return
                pg.wait_for_timeout(100)
            raise AssertionError("timeout: %s errs=%s" % (what or expr, errs[:4]))

        def fresh(w):
            reset(); pg.set_viewport_size({"width": w, "height": 900 if w > 600 else 932})
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab")
            until("document.getElementById('updbar') && !document.getElementById('updbar').hidden", what="update bar")

        for w in (1440, 430):
            fresh(w)
            t = pg.locator("#updbar").inner_text()
            check("Update available: v2.0.1" in t and "Release notes" in t, t)
            check(pg.locator("#updbar button").count() == 1 and pg.locator("#updbar button").inner_text() == "Update to v2.0.1", "one button")
            check("noopener" in pg.locator("#updbar a").get_attribute("rel") and pg.locator("#updbar a").get_attribute("href").startswith("https://"), "link")
            check(pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "no horizontal scroll")
            if w < 600:
                check(pg.evaluate("document.getElementById('upd-go').getBoundingClientRect().height") >= 43, "44 px button on a phone")
            pg.wait_for_timeout(300); pg.screenshot(path=os.path.join(SHOTS, "update-alert-%d.png" % w))
            pg.click("#upd-go")
            pg.wait_for_selector(".dlg")
            d = pg.locator(".dlg").inner_text()
            check("Size 38.0 MB. Your data is kept." in d, d)
            check("Update to v2.0.1?" in d and "Your data is kept." in d and "checks the download" in d and "restarts" in d, d)
            check(pg.evaluate("document.activeElement.textContent") == "Cancel", "Cancel focused")
            pg.wait_for_timeout(350); pg.screenshot(path=os.path.join(SHOTS, "update-confirm-%d.png" % w))
            pg.click("#upd-cancel"); pg.wait_for_selector(".dlg", state="detached")
            check(not M["posts"], "Cancel posts nothing")
            # install: progress, then the new version answers
            pg.click("#upd-go"); pg.wait_for_selector(".dlg"); pg.click("#upd-yes")
            until("document.querySelector('#updbar .updmsg') && /Updating to v2.0.1: Downloading/.test(document.querySelector('#updbar .updmsg').textContent)", what="progress line")
            check(M["posts"] == ["/update/install"], M["posts"])
            pg.screenshot(path=os.path.join(SHOTS, "update-progress-%d.png" % w))
            M["upd"].update(current="2.0.1", available=False, tag="v2.0.1")
            until("document.getElementById('updbar').hidden", 12000, "bar closes after the new version answers")
            check("Updated to v2.0.1" in pg.evaluate("document.getElementById('toast').textContent"), "toast")
            # failure with the real server text
            fresh(w); M["fail"] = True
            pg.click("#upd-go"); pg.wait_for_selector(".dlg"); pg.click("#upd-yes")
            until("document.querySelector('#updbar [role=alert]')", what="failure line")
            t = pg.locator("#updbar").inner_text()
            check("The update to v2.0.1 did not install: the download did not match its checksum. The previous version is back and running." in t, t)
            pg.screenshot(path=os.path.join(SHOTS, "update-failed-%d.png" % w))
        # last_result: the server's own words, promptly after a failed attempt (no 3 minute wait), and a standing one that can be dismissed for good
        LR = {"ok": False, "text": "The download did not match its checksum. The previous version is running again.", "at": "2026-11-18T12:00:00", "from": "2.0.0", "to": "2.0.1"}
        fresh(430); pg.evaluate("try{localStorage.removeItem('dit-upd-seen')}catch(e){}")
        pg.click("#upd-go"); pg.wait_for_selector(".dlg"); pg.click("#upd-yes")
        until("/Updating to v2.0.1/.test(document.getElementById('updbar').textContent)", what="progress")
        M["upd"]["last_result"] = dict(LR)
        until("document.querySelector('#updbar [role=alert]')", 8000, "server words appear")
        t = pg.locator("#updbar").inner_text()
        check("The download did not match its checksum. The previous version is running again." in t and "null" not in t, t)
        pg.screenshot(path=os.path.join(SHOTS, "update-lastresult-430.png"))
        pg.click("#upd-x"); pg.wait_for_timeout(300)
        pg.reload(); pg.wait_for_selector(".tab"); pg.wait_for_timeout(800)
        check(not pg.evaluate("!!document.querySelector('#updbar [role=alert]')"), "a dismissed result does not come back after a reload")
        pg.evaluate("try{localStorage.removeItem('dit-upd-seen')}catch(e){}"); pg.reload(); pg.wait_for_selector(".tab")
        until("document.querySelector('#updbar [role=alert]')", 8000, "a standing failed result shows on load")
        M["upd"]["last_result"] = None

        # disabled reasons
        fresh(1440); M["running"] = True; pg.evaluate("poll && poll()")
        until("document.getElementById('upd-go').disabled", 8000, "disabled while an offload runs")
        check("offload is running" in pg.get_attribute("#upd-go", "title"), "reason")
        fresh(1440); M["ro"] = True; M["upd"]["installable"] = True; pg.evaluate("S.ro = true"); pg.wait_for_timeout(3500)
        check(pg.evaluate("document.getElementById('upd-go').disabled") and "Mac itself" in pg.get_attribute("#upd-go", "title"), "read-only reason")
        fresh(1440); M["upd"]["enabled"] = False; pg.evaluate("DITUpdate.reload()"); pg.wait_for_timeout(500)
        check(pg.evaluate("document.getElementById('updbar').hidden"), "opt-out: no bar")
        fresh(1440); M["upd"]["available"] = False; pg.evaluate("DITUpdate.reload()"); pg.wait_for_timeout(500)
        check(pg.evaluate("document.getElementById('updbar').hidden"), "nothing to offer: no bar")
        # ---- Uninstall card on Setup (mock routes): plan in words, confirm with Cancel focused, separate Bin choice, done line
        PLAN = {"ok": True, "removes": ["The background service of 2T5 DIT+ is stopped, and its launch file is moved to a removed folder (not deleted)."], "stays": ["Your data stays where it is. It holds the database, reports and history.", "Your footage, your drives and your other apps are never touched.", "After this, drag the 2T5 DIT+ app to the Bin yourself."],
                "also_option": "Also move my data to the Bin: the data folder goes to the Bin, and with it every report and the history. You can still bring it back from the Bin until you empty it.", "possible": True, "why_not": None}
        UN = []
        def h_un(route):
            u = route.request.url
            if u.endswith("/uninstall/plan"):
                return route.fulfill(status=200, content_type="application/json", body=json.dumps(PLAN))
            UN.append(json.loads(route.request.post_data or "{}"))
            route.fulfill(status=200, content_type="application/json", body='{"ok":true,"next":"Drag the 2T5 DIT+ app to the Bin to finish."}')
        pg.route("**/api/uninstall", h_un); pg.route("**/api/uninstall/plan", h_un)

        def dlgbtn(label):
            pg.click(".dlg [data-un=%s]" % label); pg.wait_for_selector(".dlg", state="detached")
        for w in (1440, 430):
            fresh(w); UN.clear()
            pg.evaluate("show('setup')"); pg.wait_for_selector("#uninstall-card", timeout=8000)
            ct = pg.locator("#uninstall-card").inner_text()
            check("Show what will happen" in ct and "Also move my data to the Bin" in ct and not re.search(r"launchctl|sudo|\$ ", ct), ct)
            pg.locator("#uninstall-card").scroll_into_view_if_needed(); pg.screenshot(path=os.path.join(SHOTS, "uninstall-card-%d.png" % w))
            pg.click("#un-plan"); pg.wait_for_selector(".dlg")
            d = pg.locator(".dlg").inner_text()
            check("stopped" in d and "not deleted" in d and "Your footage" in d and "drag the 2T5 DIT+ app to the Bin" in d, d)
            check(pg.evaluate("document.activeElement.textContent") == "Cancel", "plan: Cancel focused")
            pg.wait_for_timeout(350); pg.screenshot(path=os.path.join(SHOTS, "uninstall-plan-%d.png" % w))
            dlgbtn("no"); check(not UN, "Cancel posts nothing")
            pg.click("#un-plan"); pg.wait_for_selector(".dlg"); pg.click(".dlg [data-un=yes]")
            pg.wait_for_function("document.querySelector('.dlg h2') && /Uninstall 2T5 DIT\\+\\?/.test(document.querySelector('.dlg h2').textContent)")
            check(pg.evaluate("document.activeElement.textContent") == "Cancel" and "Your data is kept" in pg.locator(".dlg").inner_text(), "confirm: Cancel focused, data kept")
            pg.wait_for_timeout(350); pg.screenshot(path=os.path.join(SHOTS, "uninstall-confirm-%d.png" % w))
            pg.click(".dlg [data-un=yes]"); pg.wait_for_selector("#un-done", timeout=6000)
            check(UN == [{"confirm": True, "data": "keep"}] and pg.locator("#un-done").inner_text() == "Done. Drag the app to the Bin.", UN)
            pg.screenshot(path=os.path.join(SHOTS, "uninstall-done-%d.png" % w))
            fresh(w); UN.clear(); pg.evaluate("show('setup')"); pg.wait_for_selector("#un-bin")
            pg.click("#un-bin"); pg.wait_for_selector(".dlg")
            d = pg.locator(".dlg").inner_text()
            check("move my data to the Bin" in d and "report" in d and "history" in d and pg.evaluate("document.activeElement.textContent") == "Cancel", d)
            pg.wait_for_timeout(350); pg.screenshot(path=os.path.join(SHOTS, "uninstall-bin-confirm-%d.png" % w))
            dlgbtn("no"); check(not UN, "Bin cancel posts nothing")
            pg.click("#un-bin"); pg.wait_for_selector(".dlg"); pg.click(".dlg [data-un=yes]"); pg.wait_for_selector("#un-done", timeout=6000)
            check(UN == [{"confirm": True, "data": "bin", "confirm_data": True}], UN)
        # read-only: both buttons disabled with a reason
        fresh(1440); pg.evaluate("S.ro = true; show('setup')"); pg.wait_for_selector("#un-plan")
        check(pg.evaluate("document.getElementById('un-plan').disabled && document.getElementById('un-bin').disabled"), "read-only: disabled")

        # ---- brand red, light and dark at 430 (brand-after-dit-430-*.png): selected tab, buttons, focus ring, chips
        for theme in ("light", "dark"):
            fresh(430); pg.evaluate("(t)=>{try{localStorage.setItem('dit-theme',t)}catch(e){}}", theme); pg.reload(); pg.wait_for_selector(".tab")
            until("document.getElementById('updbar') && !document.getElementById('updbar').hidden", what="update bar")
            until("S && S.st && document.querySelector('.tab[aria-selected=true]')", what="app painted")
            pg.wait_for_timeout(600)
            tok = pg.evaluate("""() => { const r = getComputedStyle(document.documentElement), t = (n) => { const e = document.createElement('i'); e.style.color = 'var(' + n + ')'; document.body.append(e); const c = getComputedStyle(e).color; e.remove(); return c; };
                return {accent: t('--accent'), ink: t('--accent-text'), btn: getComputedStyle(document.getElementById('upd-go')).backgroundColor, link: getComputedStyle(document.querySelector('#updbar a')).color}; }""")
            if theme == "light":
                check(tok["accent"] == "rgb(184, 84, 80)" and tok["ink"] == "rgb(158, 68, 63)" and tok["btn"] == "rgb(184, 84, 80)" and tok["link"] == "rgb(158, 68, 63)", tok)
            else:
                check(tok["accent"] == "rgb(53, 208, 255)" and tok["btn"] == "rgb(53, 208, 255)", tok)
            pg.screenshot(path=os.path.join(SHOTS, "brand-after-dit-430-%s.png" % theme))
            pg.evaluate("show('setup')"); pg.wait_for_timeout(500); pg.screenshot(path=os.path.join(SHOTS, "brand-after-dit-430-setup-%s.png" % theme))
        check(not dialogs, dialogs)
        check(not [e for e in errs if "PAGEERROR" in e], errs[:5])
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
