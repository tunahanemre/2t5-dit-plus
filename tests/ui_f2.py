"""Headless UI check for review batch F2 (not collected by pytest). ONE headless Playwright Chromium, private profile, closed at the end.
No disk image: a real server runs on an empty volumes folder and /api/state is replaced in the page with a crafted one."""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
PORT = int(__import__("os").environ.get("DIT_TEST_PORT", 2571))
root = tempfile.mkdtemp(prefix="uif2-", dir=SANDBOX)
vols = os.path.join(root, "vols"); os.makedirs(vols)
env = dict(os.environ, DIT_DRIVE_ASK="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0", DIT_DATA=os.path.join(root, "data"),
           DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([os.environ.get("DIT_VENV_PY", sys.executable), os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
def call(path):
    return json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api%s" % (PORT, path), timeout=20).read().decode())
res = {}
try:
    wait_for(lambda: srv.poll() is None and call("/health").get("ok"), 40, what="server")
    real = call("/state")
    card = {"key": "c:U1", "type": "card", "name": "CAMA_A001", "mount": "/Volumes/CAMA_A001", "state": "done", "safe": True, "label": "Verified: safe to eject", "job_id": 7, "camera": "Cam A", "card_label": "A001",
            "copies": [], "files": 3, "bytes": 3000, "alerts": [], "evidence": [], "identity": "resolved", "progress": None, "family": "Sony"}
    run = dict(card, key="c:U2", name="CAMB_B001", mount="/Volumes/CAMB_B001", state="running", safe=False, label="Copy", job_id=8, camera="Cam B", card_label="B001",
               progress={"phase": "Copy", "frac": 0.4, "speed": 1e8, "eta": 30, "files_done": 1, "files_total": 3})
    drv = {"key": "d:5", "type": "drive", "drive_id": 5, "name": "DRV-A", "serial": "S", "uuid": "U", "capacity": 1e12, "free": 5e11, "attached": True, "role": None, "state": "Unassigned", "used_by": [], "days_left": None, "mount": "/Volumes/DRV-A", "other_projects": []}
    al = [{"id": i, "kind": "unresolved_identity", "level": "warn", "text": "Copying anyway into _UNRESOLVED: x.", "card_key": "job9", "created": "t"} for i in (1, 2)]
    state = dict(real, project={"id": 1, "name": "P"}, cards=[card, run, drv], alerts=al, drives_pending=0, recent_jobs=[])
    with __import__("playwright.sync_api", fromlist=["x"]).sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        pg = b.new_context(viewport={"width": 1280, "height": 900}).new_page()
        pg.add_init_script("try{localStorage.setItem('dit-sse','0')}catch(e){}")      # this script fakes /api/state in the page: it keeps polling (test-only switch of ui/instant.js)
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.route("**/api/state", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(state)))
        lib = [{"job_id": 7, "rel": "A/C0001.MP4", "kind": "video", "name": "C0001.MP4", "camera": "Cam A", "thumb": 0}]
        pg.route("**/api/library*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps({"clips": lib})))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".dc", timeout=15000); time.sleep(1.2)
        res["eject_on_verified_card"] = pg.locator('.dc[data-key="c:U1"] [data-a="ejectask"]').count() == 1
        res["no_eject_on_running_card"] = pg.locator('.dc[data-key="c:U2"] [data-a="ejectask"]').count() == 0
        if not res["eject_on_verified_card"]:
            print("DEBUG ro=", pg.evaluate("S.ro"), pg.inner_text("#grid")[:600], errs); print(json.dumps(real)[:300])
        pg.click('.dc[data-key="c:U1"] [data-a="ejectask"]', timeout=3000); time.sleep(0.3)
        res["eject_asks_first"] = pg.locator('.dc[data-key="c:U1"] [data-a="ejectgo"]').count() == 1
        pg.click('.dc[data-key="c:U1"] [data-a="ejectno"]'); time.sleep(0.3)
        res["eject_cancel_restores"] = pg.locator('.dc[data-key="c:U1"] [data-a="ejectask"]').count() == 1
        res["assign_buttons"] = pg.locator('.dc[data-key="d:5"] [data-a="assigntile"]').all_inner_texts()
        print("DEBUG cards", pg.evaluate("[...document.querySelectorAll('.dc')].map(n=>n.dataset.key+' '+n.innerText.slice(0,80).replace(/\\n/g,' '))"), errs)
        res["progressbar_role"] = pg.locator('.dc[data-key="c:U2"] [role="progressbar"]').first.get_attribute("aria-valuenow", timeout=3000)
        # the alerts drawer (feature/alerts-drawer) replaced the stacked banners of the Offload page: no #banner, the bell is in the header, progress has the page to itself
        res["banner_replaced_by_alerts_bell"] = pg.locator("#banner").count() == 0 and pg.locator("#alerts-btn").count() == 1
        assert res["banner_replaced_by_alerts_bell"], res
        pg.click('.dc[data-key="c:U1"] [data-a="mkproxy"]'); pg.wait_for_selector(".px-tgt", timeout=8000); time.sleep(0.5)
        res["proxy_target_text"] = pg.inner_text(".px-tgt")
        res["proxy_opens_dailies_page"] = pg.evaluate("S.view") == "dailies" and pg.locator(".dlg-bg").count() == 0
        res["proxy_start_enabled"] = pg.locator('[data-pxgo="now"]').is_enabled()
        res["console_errors"] = errs
        res["native_dialogs"] = dialogs
        pg.screenshot(path=os.path.join(root, "f2.png"))
        b.close()
    print(json.dumps(res, indent=1)); print("screenshot", os.path.join(root, "f2.png"))
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
