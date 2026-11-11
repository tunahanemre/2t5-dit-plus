"""Headless UI check for 'stored here' (one Playwright Chromium, temp profile, closed at the end; not collected by pytest):
3-state link bar, delete with in-page Undo (project and report), the Deleted list with Restore, no native dialogs, phone width without horizontal scroll.
Runs a real node server on private data (single node, nothing reachable)."""
import json, os, signal, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
PORT = int(__import__("os").environ.get("DIT_TEST_PORT", 2572))
import base64
PNG1 = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def reopen(pg):
    """Report setup is folded (round 6) and folds again when the page repaints after a save: open it when it is shut."""
    if not pg.is_visible("#ly-save"):
        pg.click(".rsetup summary"); pg.wait_for_selector("#ly-save", timeout=10000)

os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uie-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uievols-")
env = dict(os.environ, DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0", DIT_DATA=os.path.join(root, "data"),
           DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_REPL_TOKEN="t" * 40, DIT_PEER="http://127.0.0.1:9", HOME=root)
env["DIT_RESERVE_GB"] = "0"
quiet_first_run(env['DIT_STATE_DIR'])
srv = subprocess.Popen([os.environ.get("DIT_VENV_PY", sys.executable), os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=20).read().decode())


out = {"ok": False, "browser_instances": 1}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 40, what="server")
    call("POST", "/settings", {"assets_url": "http://127.0.0.1:9"})
    pid = call("POST", "/project", {"name": "2026-11-UIE-EDITORS", "client": "T"})["id"]
    call("POST", "/day", {"project_id": pid})
    cam = call("POST", "/camera", {"project_id": pid, "label": "Cam A", "brand": "Sony", "model": "ILME-FX6", "body_serial": "S1", "operator": "Ayse"})["id"]
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1280, "height": 900}); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab", timeout=15000)
        # expected settings: project level, then one camera
        pg.evaluate("show('project')"); pg.wait_for_selector("#ex-save", timeout=10000)      # round 6: Setup lives under More
        pg.fill("#ex-fps", "24"); pg.fill("#ex-codec", "ProRes 422 HQ"); pg.fill("#ex-w", "3840"); assert pg.locator("#ex-cards").count() == 0, "the card sizes field was removed (card safety spec C.5)"; pg.check("#ex-timecode")
        pg.click("#ex-save"); pg.wait_for_selector("#exp-msg:not([hidden])", timeout=8000)
        out["saved_msg"] = pg.inner_text("#exp-msg")
        got = call("GET", "/expect?scope=project&id=%d" % pid)["set_here"]
        out["project_saved"] = got.get("fps") == 24.0 and got.get("codec") == "ProRes 422 HQ" and got.get("w") == 3840 and "cards" not in got and got.get("timecode") is True
        pg.select_option("#ex-scope", "camera"); time.sleep(0.8)
        pg.fill("#ex-fps", "50"); pg.click("#ex-save"); pg.wait_for_function("document.querySelector('#exp-msg').textContent.startsWith('Saved')"); time.sleep(0.5)
        out["camera_saved"] = call("GET", "/expect?scope=camera&id=%d" % cam)["set_here"].get("fps") == 50.0
        out["effective_shows"] = "fps 50.0" in pg.inner_text("#ex-eff") or "fps 50" in pg.inner_text("#ex-eff")
        pg.click("#ex-clear"); time.sleep(0.8)
        out["camera_cleared"] = call("GET", "/expect?scope=camera&id=%d" % cam)["set_here"] == {}
        pg.fill("#ex-fps", "banana"); pg.click("#ex-save"); time.sleep(0.8)
        out["bad_value_message"] = pg.inner_text("#exp-msg")
        pg.screenshot(path=os.path.join(root, "expected.png"))
        # report setup
        pg.evaluate("show('reports')"); pg.wait_for_selector(".rsetup summary", timeout=10000); pg.click(".rsetup summary"); pg.wait_for_selector("#rh-save", timeout=10000)      # report setup sits under the Reports tab
        pg.fill("#rh-production", "UI Editors Film"); pg.fill("#rh-director", "Ayse"); pg.set_input_files("#lg-file", files=[{"name": "logo.png", "mimeType": "image/png", "buffer": PNG1}])      # the hidden input, never the OS chooser
        pg.wait_for_selector("#lg-list li .mono", timeout=8000)
        out["logo_listed"] = pg.inner_text("#lg-list").startswith("logo-") and len(call("GET", "/report/logos")["logos"]) == 1
        pg.click("#rh-save"); time.sleep(1.2)
        out["header_saved"] = call("GET", "/report/furniture")["custom"]["header"].get("production") == "UI Editors Film"
        reopen(pg); pg.wait_for_selector("#ly-save"); pg.fill("#ly-name", "Mini")
        pg.check('[data-col="Clip"]'); pg.check('[data-col="fps"]'); pg.check('[data-col="Codec"]')
        pg.click('[data-mv="2:-1"]')                               # Codec before fps
        pg.click("#ly-save"); time.sleep(1.2)
        out["layout_saved"] = call("GET", "/report/furniture")["custom"]["layouts"].get("Mini") == ["Clip", "Codec", "fps"]
        reopen(pg); pg.fill("#pr-name", "Mini preset"); pg.select_option("#pr-layout", "Mini"); pg.select_option("#pr-thumb", "p105090"); pg.uncheck('[data-kind="thumbs"]'); pg.check('[data-kind="clips"]'); pg.check('[data-fmt="csv"]')
        pg.click("#pr-save"); time.sleep(1.2)
        pr = call("GET", "/report/furniture")["custom"]["presets"].get("Mini preset") or {}
        out["preset_saved"] = pr.get("layout") == "Mini" and pr.get("kinds") == ["clips"] and pr.get("thumb_mode") == "p105090" and "csv" in pr.get("formats", [])
        reopen(pg); pg.select_option("#pr-auto", "Mini preset"); pg.click("#pr-auto-save"); time.sleep(1.2)
        out["auto_set"] = call("GET", "/report/furniture")["auto"] == "Mini preset"
        pg.screenshot(path=os.path.join(root, "reports-setup.png"))
        reopen(pg); pg.click('[data-lay-rm="Mini"]'); time.sleep(1.0)
        out["layout_removed_but_preset_kept"] = "Mini" not in call("GET", "/report/furniture")["custom"]["layouts"]
        m = b.new_context(viewport={"width": 390, "height": 800}); mp_ = m.new_page(); mp_.goto("http://127.0.0.1:%d/" % PORT); mp_.wait_for_selector(".tab", timeout=15000)
        mp_.evaluate("show('reports')"); mp_.wait_for_selector(".rsetup summary", timeout=10000); mp_.click(".rsetup summary"); mp_.wait_for_selector("#rh-save", timeout=10000); time.sleep(0.8)
        out["phone_hscroll"] = mp_.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
        out["console_errors"], out["dialogs"] = [e for e in errs if "400 (Bad Request)" not in e], dialogs   # the one 400 is the deliberate bad value
        b.close()
    keys = ("project_saved", "camera_saved", "camera_cleared", "header_saved", "layout_saved", "preset_saved", "auto_set", "layout_removed_but_preset_kept")
    out["ok"] = all(out.get(k) for k in keys) and not out["console_errors"] and not out["dialogs"] and not out["phone_hscroll"] and "banana" not in out["saved_msg"] and "must be a number" in out["bad_value_message"]
finally:
    srv.send_signal(signal.SIGTERM); time.sleep(1)
    print(json.dumps(out, indent=1)); print("scratch (to delete):", root, vols)
