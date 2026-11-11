"""Headless UI check for 'stored here' (one Playwright Chromium, temp profile, closed at the end; not collected by pytest):
3-state link bar, delete with in-page Undo (project and report), the Deleted list with Restore, no native dialogs, phone width without horizontal scroll.
Runs a real node server on private data (single node, nothing reachable)."""
import json, os, signal, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = int(__import__("os").environ.get("DIT_TEST_PORT", 2571))
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uis-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uivols-")
env = dict(os.environ, DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0", DIT_DATA=os.path.join(root, "data"),
           DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_REPL_TOKEN="t" * 40, DIT_PEER="http://127.0.0.1:9", HOME=root)
env["DIT_RESERVE_GB"] = "0"
srv = subprocess.Popen([os.environ.get("DIT_VENV_PY", sys.executable), os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=20).read().decode())


out = {"ok": False, "browser_instances": 1}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 40, what="server")
    call("POST", "/settings", {"assets_url": "http://127.0.0.1:9"})
    pa = call("POST", "/project", {"name": "2026-11-UIA-KEEP", "client": "T"})["id"]
    pb = call("POST", "/project", {"name": "2026-11-UIB-DELETE", "client": "T"})["id"]
    call("POST", "/report/build", {"level": "project", "id": pb})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1280, "height": 900}); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        # three link states, stubbed at the API so each wording/colour is checked
        state = {"v": {"mode": "node", "role": "node", "tone": "ok", "state": "synced", "text": "Synced with MacBook (3 s ago)", "home": {"last_at": time.time()}}}
        pg.route("**/api/node/link", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(state["v"])))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector("#lrole", state="attached", timeout=15000)
        seen = {}
        for tone, label, txt in (("ok", "SYNCED", "Synced with MacBook"), ("warn", "CATCHING UP", "Catching up with MacBook: 40 changes left"), ("bad", "NOT SYNCING", "Not syncing: the other Mac is not reachable")):
            state["v"] = {"mode": "node", "role": "node", "tone": tone, "state": "x", "text": txt, "home": {"last_at": time.time()}}
            pg.wait_for_function("l => document.querySelector('#lrole').textContent === l", arg=label, timeout=8000)
            seen[tone] = [pg.inner_text("#lrole"), pg.get_attribute("#stat", "class"), "Spare copy of the database" in pg.inner_text("#ltext")]
            pg.screenshot(path=os.path.join(root, "link-%s.png" % tone))
        out["link_states"] = seen
        pg.unroute("**/api/node/link")
        # delete with Undo (project)
        pg.evaluate("show('project')"); pg.wait_for_selector('button[data-a="delproject"]', timeout=10000)      # round 6: Setup lives under More
        n0 = len(pg.query_selector_all('button[data-a="delproject"]'))
        pg.click('button[data-a="delproject"][data-id="%d"]' % pb)
        pg.wait_for_selector("#undo:not([hidden])", timeout=8000)
        out["undo_text"] = pg.inner_text("#undo")
        out["project_hidden"] = len(pg.query_selector_all('button[data-a="delproject"]')) == n0 - 1
        pg.wait_for_selector('button[data-a="undoproject"]', timeout=8000)
        out["deleted_list"] = "deleted (can be restored)" in pg.inner_text("#main").lower()
        pg.click("#undo-go"); time.sleep(1.2)
        out["project_back"] = len(pg.query_selector_all('button[data-a="delproject"]')) == n0
        # delete again, then restore from the list
        pg.click('button[data-a="delproject"][data-id="%d"]' % pb); pg.wait_for_selector("#undo:not([hidden])"); time.sleep(0.8)
        pg.wait_for_selector('button[data-a="undoproject"]', timeout=8000); pg.click('button[data-a="undoproject"]'); time.sleep(1.2)
        out["restored_from_list"] = len(pg.query_selector_all('button[data-a="delproject"]')) == n0
        # report delete / undo
        pg.evaluate("show('reports')"); pg.wait_for_selector('button[data-a="delreport"]', timeout=10000)
        pg.click('button[data-a="delreport"]'); pg.wait_for_selector("#undo:not([hidden])", timeout=8000); time.sleep(0.8)
        out["report_gone"] = not pg.query_selector('button[data-a="delreport"]')
        pg.click("#undo-go"); time.sleep(1.2)
        out["report_back"] = bool(pg.query_selector('button[data-a="delreport"]'))
        pg.screenshot(path=os.path.join(root, "reports.png"))
        m = b.new_context(viewport={"width": 390, "height": 800}); mp_ = m.new_page(); mp_.goto("http://127.0.0.1:%d/" % PORT); mp_.wait_for_selector("#lrole", state="attached", timeout=15000); time.sleep(1)
        out["phone_hscroll"] = mp_.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
        out["console_errors"], out["dialogs"] = errs, dialogs
        b.close()
    ok = all(out.get(k) for k in ("project_hidden", "deleted_list", "project_back", "restored_from_list", "report_gone", "report_back"))
    ok = ok and not out["console_errors"] and not out["dialogs"] and not out["phone_hscroll"]
    ok = ok and "ok" in out["link_states"]["ok"][1].split() and "warn" in out["link_states"]["warn"][1].split() and "bad" in out["link_states"]["bad"][1].split() and all(v[2] for v in out["link_states"].values())      # round 6 classes: "cbar linkbar node ok", "... warn calm"
    out["ok"] = bool(ok)
finally:
    srv.send_signal(signal.SIGTERM); time.sleep(1)
    print(json.dumps(out, indent=1)); print("scratch (to delete):", root, vols)
