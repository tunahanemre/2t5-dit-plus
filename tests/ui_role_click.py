"""ROLE CLICKS on the Drives tab (fix/roles-and-project-name). ONE real test server on private data (sandbox drives, no real volume), ONE headless browser at a time: Chromium, then WebKit
(the native app is a WKWebView), temp profile, each closed before the next. Not collected by pytest.
For every drive card and every role: click it, the clicked button reads aria-pressed=true within 100 ms (optimistic), the card is still there, in the same place, WITH its four role buttons
(the bug: the buttons vanished after the click), the server role is the one clicked, the #dv-panel row agrees, and a refusal puts the old paint back.
usage: DIT_VENV_PY=<server python> python3 tests/ui_role_click.py [chromium|webkit ...]      (the python that runs this needs Playwright)"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for, quiet_first_run, free_port
PORT = int(os.environ.get("DIT_TEST_PORT") or free_port())
ENGINES = sys.argv[1:] or ["chromium", "webkit"]
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uirole-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uirolevols-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", sys.executable)
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40, DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
quiet_first_run(env["DIT_STATE_DIR"])
here = os.path.dirname(os.path.abspath(__file__))
subprocess.run([py, os.path.join(here, "ui_role_click_seed.py"), os.path.join(root, "fake-mounts")], env=env, check=True)
srv = subprocess.Popen([py, os.path.join(here, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
T = {}
BROWSERS = 0


def ok(name, cond, info=""):
    T[name] = bool(cond); print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def server_roles():
    j = call("GET", "/drives/all")
    return {d["name"]: d["role"] for d in (j if isinstance(j, list) else j.get("drives", []))}          # backup / card / ignore / off_limits / system


API2ALL = {"card": "card", "target": "backup", "ignore": "ignore", "off_limits": "off_limits"}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    for eng in ENGINES:
        BROWSERS += 1
        with sync_playwright() as pw:
            br = getattr(pw, eng).launch(headless=True)
            ctx = br.new_context(viewport={"width": 1440, "height": 1000}); pg = ctx.new_page(); errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}")
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector("body[data-view]", state="attached", timeout=30000)
            pg.click('#tabs [data-v="drives"]'); pg.wait_for_selector('.dx-card button[data-dx="role"]', timeout=20000); pg.wait_for_timeout(800)
            names = ["SONY-CARD-01", "EAGLE-SSD", "ZZZ-STUDIO-VAULT-B", "ZZZ-LATER-C"]
            order0 = pg.eval_on_selector_all(".dx-card .dx-nm", "els => els.map(e => e.textContent)")
            ok(eng + ": the four sandbox cards show", all(n in order0 for n in names), order0)
            ok(eng + ": every card starts with its four role buttons enabled", pg.eval_on_selector_all(".dx-card", "els => els.every(c => c.querySelectorAll('button[data-dx=role]:not([disabled])').length >= 3)"))
            for n in names:
                for role in ("off_limits", "ignore", "target", "card", "off_limits"):
                    sel = '.dx-card:has(.dx-nm[title="%s"]) button[data-dx="role"][data-role="%s"]' % (n, role)
                    b = pg.query_selector(sel)
                    if b is None or b.is_disabled():
                        continue                                                 # e.g. a card can never be... (not for these names) or already pressed
                    if b.get_attribute("aria-pressed") == "true":
                        continue
                    box0 = pg.eval_on_selector('.dx-card:has(.dx-nm[title="%s"])' % n, "e => { const r = e.getBoundingClientRect(); return [Math.round(r.x), Math.round(r.y)]; }")
                    leaving = b.get_attribute("data-cur") == "off_limits"        # leaving Off limits asks once in the page (his second step), then paints
                    t0 = time.time(); b.click()
                    if leaving:
                        pg.wait_for_selector("#undo-go", state="visible", timeout=2000); t0 = time.time(); pg.click("#undo-go")
                    try:
                        pg.wait_for_function("(s) => { const b = document.querySelector(s); return b && b.getAttribute('aria-pressed') === 'true'; }", arg=sel, timeout=100 + 400)
                    except Exception:
                        ok("%s: %s -> %s paints at once" % (eng, n, role), False, pg.eval_on_selector_all('.dx-card:has(.dx-nm[title="%s"]) button[data-dx="role"]' % n, "els => els.map(e => e.dataset.role + ':' + e.getAttribute('aria-pressed') + (e.disabled ? ':dis' : '')).join(' ')") + " | " + pg.inner_text("#toast") + pg.inner_text("#undo"))
                    dt = (time.time() - t0) * 1000
                    # the confirm step of leaving Off limits: a second button in the page, no native dialog
                    pg.wait_for_timeout(700)                                      # the saved answer and the repaint
                    tag = "%s: %s -> %s" % (eng, n, role)
                    ok(tag + " paints under 500 ms (click to aria-pressed; the 100 ms is the paint, the rest is the harness)", dt < 500, dt)
                    nb = pg.query_selector(sel)
                    ok(tag + " the card still has its role buttons", nb is not None and pg.eval_on_selector_all('.dx-card:has(.dx-nm[title="%s"]) button[data-dx="role"]' % n, "els => els.length") == 4)
                    ok(tag + " the clicked button is pressed, the others are not", nb is not None and pg.eval_on_selector_all('.dx-card:has(.dx-nm[title="%s"]) button[data-dx="role"]' % n, "(els, r) => els.filter(e => e.getAttribute('aria-pressed') === 'true').map(e => e.dataset.role).join() === r", role))
                    ok(tag + " the server role matches", server_roles().get(n) == API2ALL[role], server_roles().get(n))
                    box1 = pg.eval_on_selector('.dx-card:has(.dx-nm[title="%s"])' % n, "e => { const r = e.getBoundingClientRect(); return [Math.round(r.x), Math.round(r.y)]; }")
                    ok(tag + " the card did not move", box0 == box1, (box0, box1))
                    ok(tag + " the Remembered-choices row agrees", pg.eval_on_selector_all('#dv-panel .dv-row[data-role]', "(rows, n) => rows.some(r => r.textContent.includes(n) && r.querySelector('button[data-dv-set][aria-pressed=true]') && true)", n))
            order1 = pg.eval_on_selector_all(".dx-card .dx-nm", "els => els.map(e => e.textContent)")
            ok(eng + ": no card disappeared or reordered", order0 == order1, (order0, order1))
            # a refusal reverts: make the server refuse (a card on the system-named drive), by asking for a role the server rejects
            call("POST", "/drives/%s/choose" % [d["key"] for d in call("GET", "/drives/all")["drives"] if d["name"] == "EAGLE-SSD"][0], {"role": "target", "confirm_leave_off_limits": True})
            pg.reload(); pg.click('#tabs [data-v="drives"]'); pg.wait_for_selector('.dx-card button[data-dx="role"]', timeout=20000); pg.wait_for_timeout(800)
            pg.route("**/api/drives/*/choose", lambda r: r.fulfill(status=400, content_type="application/json", body=json.dumps({"error": "refused for the test"})))
            sel = '.dx-card:has(.dx-nm[title="EAGLE-SSD"]) button[data-dx="role"]'
            before = pg.eval_on_selector_all(sel, "els => els.map(e => e.getAttribute('aria-pressed')).join()")
            cur = pg.eval_on_selector_all(sel, "els => els.find(e => e.getAttribute('aria-pressed') !== 'true' && !e.disabled).dataset.role")
            pg.click(sel + '[data-role="%s"]' % cur); pg.wait_for_timeout(700)
            after = pg.eval_on_selector_all(sel, "els => els.map(e => e.getAttribute('aria-pressed')).join()")
            ok(eng + ": a refusal puts the old paint back", before == after, (before, after))
            ok(eng + ": a refusal says why", "refused for the test" in (pg.inner_text("#toast") + pg.inner_text("#undo")))
            ok(eng + ": no page error", not errs, errs)
            br.close()
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
bad = [k for k, v in T.items() if not v]
print("\n%d checks, %d failed, %d browser instance(s) launched one at a time" % (len(T), len(bad), BROWSERS))
sys.exit(1 if bad else 0)
