"""Headless UI check for batch R2 (not collected by pytest). ONE headless Playwright Chromium, temp profile, closed at the end; no OS file chooser is ever opened
(the logo is set straight on the hidden input). A real node server on private data; /api/day/close is answered by the page route so no real day is closed.
Checks at 390 and 1440 px, dark and light: placeholder fits, earlier versions, close-day refusal + 'Close the day anyway', logo drop zone, bars have a role, pulse is infinite
(and still under reduced motion), and that no click moves anything that sits above it."""
import base64, json, os, signal, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
PORT = int(__import__("os").environ.get("DIT_TEST_PORT", 2581))
PNG1 = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uir2-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uir2vols-")
env = dict(os.environ, DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0", DIT_DATA=os.path.join(root, "data"),
           DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_REPL_TOKEN="t" * 40, DIT_PEER="http://127.0.0.1:9", HOME=root,
           DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1", DIT_RESERVE_GB="0")
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([os.environ.get("DIT_VENV_PY", sys.executable), os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=20).read().decode())


out = {"ok": False, "browser_instances": 1, "combos": {}}
combos = [(390, 800, "dark"), (390, 800, "light"), (1440, 900, "dark"), (1440, 900, "light")]
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 40, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []

        def page(w, h, theme):
            ctx = b.new_context(viewport={"width": w, "height": h})
            ctx.add_init_script("try{localStorage.setItem('dit-theme','%s')}catch(e){}" % theme)
            pg = ctx.new_page()
            pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
            return ctx, pg

        # A. no project yet: the header chip placeholder fits
        for w, h, theme in combos:
            ctx, pg = page(w, h, theme); pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab", timeout=15000); time.sleep(1.0)
            r = pg.evaluate("(()=>{const p=document.querySelector('#proj');return {t:p.textContent,fits:p.scrollWidth<=p.clientWidth}})()")
            out["combos"]["%dx%s-chip" % (w, theme)] = r; ctx.close()
        pid = call("POST", "/project", {"name": "2026-11-UIR2-CHECK", "client": "T"})["id"]
        call("POST", "/day", {"project_id": pid})
        # B. with a project
        for w, h, theme in combos:
            k = "%d-%s" % (w, theme); res = out["combos"][k] = {}
            ctx, pg = page(w, h, theme)
            seen = []

            def day_close(route):
                body = route.request.post_data_json; seen.append(body)
                if body.get("force"): route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "handover": []}))
                else: route.fulfill(status=400, content_type="application/json", body=json.dumps({"error": "1 card(s) of this day are not finished and safe yet (copying). Finish or cancel them first, or close the day anyway.", "can_force": True}))
            pg.route("**/api/day/close", day_close)
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab", timeout=15000); time.sleep(1.0)
            res["chip"] = pg.evaluate("document.querySelector('#proj').textContent")
            res["hscroll"] = pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
            # pulse: infinite on the Offload page, still declared infinite on the .live label, off under reduced motion and Power saver
            res["pulse_iter"] = pg.evaluate("(()=>{const i=document.querySelector('#pulse i');return i?getComputedStyle(i).animationIterationCount:'none'})()")
            pg.emulate_media(reduced_motion="reduce"); res["pulse_reduced"] = pg.evaluate("(()=>{const i=document.querySelector('#pulse i');return i?getComputedStyle(i).animationName:'none'})()"); pg.emulate_media(reduced_motion="no-preference")
            pg.evaluate("document.documentElement.classList.add('powersaver')"); res["pulse_powersaver"] = pg.evaluate("getComputedStyle(document.querySelector('#pulse i')).animationName"); pg.evaluate("document.documentElement.classList.remove('powersaver')")
            # setup: earlier versions (opens in place, nothing above moves)
            pg.evaluate("show('project')"); pg.wait_for_selector("#pj-earlier", timeout=10000)
            top0 = pg.evaluate("document.querySelector('h2.sec').getBoundingClientRect().top + document.querySelector('#pj-earlier summary').getBoundingClientRect().top")
            pg.click("#pj-earlier summary"); pg.wait_for_function("() => !document.querySelector('#pj-earlier-body').textContent.startsWith('Loading')", timeout=8000)
            top1 = pg.evaluate("document.querySelector('h2.sec').getBoundingClientRect().top + document.querySelector('#pj-earlier summary').getBoundingClientRect().top")
            res["earlier_text"] = pg.inner_text("#pj-earlier-body")[:80]; res["earlier_no_jump"] = abs(top1 - top0) < 0.5
            # reports: close day refusal -> in-page dialog -> Close the day anyway
            pg.evaluate("show('reports')"); pg.wait_for_selector('[data-a="closeday"]', timeout=10000)
            r0 = pg.evaluate("(()=>{const r=document.querySelector('[data-a=closeday]').getBoundingClientRect();return [r.x,r.y,r.width,r.height]})()")
            pg.click('[data-a="closeday"]'); pg.wait_for_selector('[data-cd="force"]', timeout=8000)
            res["refusal_text"] = pg.inner_text("#cd-why")[:60]; res["first_request_had_no_force"] = seen[0] == {"id": seen[0]["id"]}
            r1 = pg.evaluate("(()=>{const r=document.querySelector('[data-a=closeday]').getBoundingClientRect();return [r.x,r.y,r.width,r.height]})()")
            res["close_no_jump"] = r0 == r1
            pg.click('[data-cd="force"]'); wait_for(lambda: len(seen) >= 2, 8, what="forced request"); res["force_sent"] = seen[-1].get("force") is True
            pg.wait_for_function("() => !document.querySelector('[data-cd]')", timeout=8000)
            # report setup: logo drop zone
            pg.evaluate("show('reports')"); pg.wait_for_selector(".rsetup summary", timeout=10000); pg.click(".rsetup summary"); pg.wait_for_selector("#lg-drop", timeout=10000)
            d0 = pg.evaluate("(()=>{const r=document.querySelector('#lg-drop').getBoundingClientRect();return [r.x,r.width,r.height]})()")
            pg.evaluate("document.querySelector('#lg-drop').dispatchEvent(new DragEvent('dragenter',{bubbles:true,cancelable:true}))")
            d1 = pg.evaluate("(()=>{const r=document.querySelector('#lg-drop').getBoundingClientRect();return [r.x,r.width,r.height]})()")
            res["drag_over_class"] = pg.evaluate("document.querySelector('#lg-drop').classList.contains('over')"); res["drag_no_resize"] = d0 == d1
            pg.evaluate("document.querySelector('#lg-drop').dispatchEvent(new DragEvent('dragleave',{bubbles:true,cancelable:true}))")
            res["textarea_gone"] = pg.locator("#rh-logos").count() == 0 and pg.locator("#lg-pick").count() == 1
            pg.set_input_files("#lg-file", files=[{"name": "client logo.png", "mimeType": "image/png", "buffer": PNG1}]); pg.wait_for_selector("#lg-list [data-lg-off]", timeout=8000)
            res["logo_listed"] = pg.locator("#lg-list li").count() == 1 and "client-logo-" in pg.inner_text("#lg-list")
            d2 = pg.evaluate("(()=>{const r=document.querySelector('#lg-drop').getBoundingClientRect();return [r.x,r.y,r.width,r.height]})()")
            pg.set_input_files("#lg-file", files=[{"name": "notes.txt", "mimeType": "text/plain", "buffer": b"hello"}]); pg.wait_for_selector("#lg-note:not([hidden])", timeout=5000)
            res["bad_type_message"] = pg.inner_text("#lg-note")
            res["bad_type_not_listed"] = pg.locator("#lg-list li").count() == 1
            res["server_logos"] = len(call("GET", "/report/logos")["logos"])
            pg.click("[data-lg-off]"); pg.wait_for_function("() => document.querySelectorAll('#lg-list [data-lg-off]').length===0", timeout=8000)
            res["removed"] = len(call("GET", "/report/logos")["logos"]) == 0
            # bars: every .bar in the DOM has a role and a name
            res["bars_without_role"] = pg.evaluate("[...document.querySelectorAll('.bar')].filter(e=>e.getAttribute('role')!=='progressbar'||!e.getAttribute('aria-label')).length")
            res["hscroll_after"] = pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
            pg.screenshot(path=os.path.join(root, "r2-%s.png" % k)); ctx.close()
        out["console_errors"] = [e for e in errs if "400 (Bad Request)" not in e]; out["dialogs"] = dialogs
        b.close()
    cs = out["combos"]; good = True
    for k, r in cs.items():
        if k.endswith("-chip"): good &= r["t"] == "No project" and r["fits"]
        else:
            good &= (r["pulse_iter"] == "infinite" and r["pulse_reduced"] == "none" and r["pulse_powersaver"] == "none" and r["earlier_no_jump"] and "closeday" not in r
                     and r["first_request_had_no_force"] and r["close_no_jump"] and r["force_sent"] and r["drag_over_class"] and r["drag_no_resize"] and r["textarea_gone"] and r["logo_listed"]
                     and r["bad_type_not_listed"] and r["server_logos"] == 1 and r["removed"] and r["bars_without_role"] == 0 and not r["hscroll"] and not r["hscroll_after"])
    out["ok"] = bool(good and not out["console_errors"] and not out["dialogs"])
finally:
    srv.send_signal(signal.SIGTERM); time.sleep(1)
    print(json.dumps(out, indent=1)); print("scratch (to delete):", root, vols)
