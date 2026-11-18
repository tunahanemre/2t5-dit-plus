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
    M.update(upd={"enabled": True, "current": "2.0.0", "tag": "v2.0.1", "url": "https://example.test/releases/v2.0.1", "available": True, "installable": True}, posts=[], fail=False, running=False, ro=False)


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
