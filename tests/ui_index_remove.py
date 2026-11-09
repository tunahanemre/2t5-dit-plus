"""Headless UI check for "Remove from index" on the Drives tab (it was the retired Disks page) (ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest).
The REAL server and page run on a private data folder seeded by tests/ui_index_seed.py (plain folders stand in for drives; DIT_VOLUMES is an empty temp folder, so the
watcher watches nothing; no disk image, no real volume, no role of the live machine). Checks: labels (STUDIO-ARCHIVE-A / ARCH05 never 'card'), the "..." menu -> Remove -> in-page Undo
(no native dialog) -> Undo, the kind filter and the "not attached for more than N days" filter, Select all shown -> Remove selected (N) -> Removed view -> Restore, 390 px.
usage: DIT_VENV_PY=<server python> python3 tests/ui_index_remove.py SHOT_DIR      (the python that runs this needs Playwright)"""
import json, os, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for, quiet_first_run
PORT = int(os.environ.get("DIT_TEST_PORT", "2612"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uiidx-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uiidxvols-", dir=SANDBOX)
scratch = os.path.join(root, "fake-mounts")
py = os.environ.get("DIT_VENV_PY", sys.executable)
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40, DIT_NO_GUI_OPEN="1")
quiet_first_run(env["DIT_STATE_DIR"])        # the 'Get this Mac ready' screen must not open over the Disks page
here = os.path.dirname(os.path.abspath(__file__))
subprocess.run([py, os.path.join(here, "ui_index_seed.py"), scratch], env=env, check=True)
srv = subprocess.Popen([py, os.path.join(here, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


out = {"ok": False, "browser_instances": 1}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1440, "height": 900}); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}"); pg = ctx.new_page()      # the first-run screen must not open over the Drives tab
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:300]))
        pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))

        def shot(name):
            if shots:
                for th in ("dark", "light"):
                    pg.evaluate("t=>DITTheme.set(t)", th); pg.wait_for_timeout(250)
                    pg.screenshot(path=os.path.join(shots, "%s-%s-%d.png" % (name, th, pg.viewport_size["width"])))

        def cards():
            return pg.locator("#dx-grid .dc").count()

        def chip(name):
            return pg.locator("#dx-grid .dc", has_text=name).first.locator(".dx-kind").first.inner_text().strip().lower()

        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.wait_for_timeout(1500)
        pg.evaluate("show('drives')"); pg.wait_for_selector("#dx-grid .dc"); pg.wait_for_timeout(800)
        for _ in range(60):
            if cards() == 8: break
            pg.wait_for_timeout(250)                                  # the Drives tab draws its cards a moment after the page
        assert cards() == 8, cards()
        labels = {n: chip(n) for n in ("STUDIO-ARCHIVE-A", "ARCH05", "SONY-CARD-01", "EAGLE-SSD", "ZZZ-TEST-CARD-1")}
        out["labels"] = labels
        assert labels["STUDIO-ARCHIVE-A"] != "card" and labels["ARCH05"] != "card" and labels["SONY-CARD-01"] == "card" and labels["EAGLE-SSD"] == "backup drive", labels
        assert pg.locator("#dx-grid .dc", has_text="EAGLE-SSD").first.inner_text().lower().count("not plugged in") == 1
        shot("disks")

        # 1. one card: Remove (Drives tab) -> in-page Undo -> in-page Undo (no native dialog) -> Undo
        z1 = pg.locator("#dx-grid .dc", has_text="ZZZ-TEST-CARD-1").first
        z1.locator('[data-dx="remove"]').click(); pg.wait_for_selector("#undo:not([hidden])"); pg.wait_for_timeout(500)
        assert cards() == 7 and "removed from the index" in pg.inner_text("#undo") and "Nothing on the drive was touched" in pg.inner_text("#undo"), pg.inner_text("#undo")
        shot("removed-one-undo")
        pg.click("#undo-go"); pg.wait_for_timeout(900)
        assert cards() == 8, "Undo brings the card back"

        # 2. filters: kind and "not attached for more than N days"
        pg.select_option("#dx-kind", "card"); pg.wait_for_timeout(600)
        assert cards() == 5, cards()                                                           # 4 ZZZ + SONY; the two archive drives are 'unknown', EAGLE a backup drive
        pg.fill("#dx-away", "30"); pg.press("#dx-away", "Tab"); pg.wait_for_timeout(700)
        assert cards() == 4 and pg.locator("#dx-grid .dc", has_text="SONY-CARD-01").count() == 0, cards()      # attached never counts; 120 days away does
        shot("filters")
        pg.click('[data-dx="selall"]'); pg.wait_for_timeout(600)
        assert pg.locator(".dxc:checked").count() == 4 and "4 selected" in pg.inner_text("#dx-seln").lower(), (pg.locator(".dxc:checked").count(), pg.inner_text("#dx-seln"))
        pg.click('[data-dx="rmsel"]'); pg.wait_for_selector("#dx-sd:not([hidden]) [data-dx=rmgo]"); assert "Remove 4 drives" in pg.inner_text("#dx-sd [data-dx=rmgo]"); pg.click("#dx-sd [data-dx=rmgo]"); pg.wait_for_selector("#undo:not([hidden])"); pg.wait_for_timeout(600)
        assert "4 drives and cards removed" in pg.inner_text("#undo") and cards() == 0, pg.inner_text("#undo")
        shot("removed-four-undo")
        pg.select_option("#dx-kind", ""); pg.locator("#dx-grid .dc").first.wait_for(timeout=8000)      # the list redraws (and rebuilds the days field) before the next field is touched
        pg.fill("#dx-away", ""); pg.press("#dx-away", "Tab"); pg.wait_for_timeout(600)
        assert cards() == 4, cards()                                                           # active list: STUDIO-ARCHIVE-A, ARCH05, SONY, EAGLE
        pg.select_option("#dx-show", "removed"); pg.wait_for_timeout(700)
        assert cards() == 4 and pg.locator('#dx-grid .dc [data-dx="restore"]').count() == 4 and pg.locator('#dx-grid .dc [data-dx="browse"]').count() == 0
        shot("removed-view")
        pg.locator('#dx-grid .dc [data-dx="restore"]').first.click(); pg.wait_for_timeout(900)
        assert cards() == 3, cards()
        pg.select_option("#dx-show", "live"); pg.wait_for_timeout(700)
        assert cards() == 5, cards()
        # 3. phone width: no sideways scroll, the card buttons reachable
        pg.set_viewport_size({"width": 390, "height": 844}); pg.wait_for_timeout(500)
        assert pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 1, "390 px scroll"
        pg.locator("#dx-grid .dc").first.locator(".dx-act .btn").first.focus(); pg.wait_for_timeout(300)
        r = pg.evaluate("(()=>{const r=document.querySelector('#dx-grid .dc .dx-act').getBoundingClientRect();return [r.x,r.right,innerWidth]})()")      # the card's Remove / Browse buttons are reachable on a phone
        assert r[0] >= 0 and r[1] <= r[2] + 1, r
        shot("phone-actions")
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
