"""Headless, isolated UI smoke test (Playwright chromium headless, private profile, closed afterwards). Not collected by pytest.
Runs a real server process against private data and fake images, plugs a fake card, and checks the page."""
import json, os, subprocess, sys, time, tempfile, shutil, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, Imgs, fill_sony_card, SANDBOX, wait_for
PORT = int(__import__("os").environ.get("DIT_TEST_PORT", 2568))
root = tempfile.mkdtemp(prefix="ui-", dir=SANDBOX)
imgs = Imgs(os.path.join(root, "img"))
env = dict(os.environ, DIT_DRIVE_ASK="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0", DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=imgs.vols, DIT_PORT=str(PORT), DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
env["DIT_RESERVE_GB"] = "0"          # tiny test images: the 1 GB free-space reserve (round 4) would stop every copy
quiet_first_run(env['DIT_STATE_DIR'])
srv = subprocess.Popen([os.environ.get("DIT_VENV_PY", sys.executable), os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=20).read().decode())
out = {"ok": False}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 40, what="server")
    pid = call("POST", "/project", {"name": "2026-11-UISMOKE-TEST", "client": "UI"})["id"]
    cam = call("POST", "/camera", {"project_id": pid, "label": "Cam A", "brand": "Sony", "model": "ILME-FX6", "body_serial": "4201234", "operator": "Ayse", "formats": "XAVC-I S-Log3"})["id"]
    for n, role in (("DRVA", "A"), ("DRVB", "B")):
        imgs.make(n, 96, "Journaled HFS+"); mp = imgs.attach(n)
        st = wait_for(lambda: [c for c in call("GET", "/state")["cards"] if c["name"] == n], 20, what="drive seen")[0]
        call("POST", "/drive/prepare", {"mount": mp}); time.sleep(1)
        did = [c for c in call("GET", "/state")["cards"] if c["name"] == n][0]["drive_id"]
        call("POST", "/drive/assign", {"drive_id": did, "project_id": pid, "role": role})
    call("POST", "/settings", {"write_limits": {"DRVB": 4}})            # Copy B is a slow disk
    imgs.make("CAMA_A001", 96, "ExFAT"); imgs.prefill("CAMA_A001", lambda mp: fill_sony_card(mp, "4201234", 3, 6000))
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1280, "height": 1000}); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab")
        time.sleep(0.5)                                      # round 6: Offload and Live are one screen (no Live tab)
        imgs.attach("CAMA_A001")
        pg.wait_for_selector(".lv .tiles", timeout=60000); time.sleep(3)
        pg.screenshot(path=os.path.join(root, "live-running.png"))
        out["bars"] = len(pg.query_selector_all(".lv .bar")); out["phases"] = len(pg.query_selector_all(".lv .ph")); out["disks"] = len(pg.query_selector_all(".lv .dk"))
        out["sparks"] = len(pg.query_selector_all(".lv svg.spark"))
        out["bottleneck"] = (pg.inner_text(".lv .muteline") + " " + " ".join(x.inner_text() for x in pg.query_selector_all(".lv .dk.lim .tag-lim")))      # 2026-11-11: no banner row; "Limited by" in the stats line and a tag on the slowest device
        out["figs"] = pg.inner_text(".lv .muteline")
        f0 = pg.evaluate("window.__live.frames()"); time.sleep(2); f1 = pg.evaluate("window.__live.frames()"); out["frames_per_s"] = (f1 - f0) / 2
        wait_for(lambda: [c for c in call("GET", "/state")["cards"] if c.get("state") == "done"], 180, what="done")
        time.sleep(1.5); pg.screenshot(path=os.path.join(root, "live-done.png"))
        out["verdict"] = "safe to eject" in pg.inner_text("#main").lower()
        m = b.new_context(viewport={"width": 390, "height": 800}); mp_ = m.new_page(); mp_.goto("http://127.0.0.1:%d/" % PORT); time.sleep(1.5)
        out["phone_hscroll"] = mp_.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"); mp_.screenshot(path=os.path.join(root, "live-phone.png"))
        out["console_errors"], out["dialogs"] = errs, dialogs
        no_bn = not pg.query_selector(".lv .bn")        # asked here: the page is gone once the browser is closed ("Event loop is closed")
        b.close()
    out["ok"] = not errs and not dialogs and out["verdict"] and out["phases"] >= 6 and out["frames_per_s"] >= 4 and not out["phone_hscroll"] and "limited by" in out["bottleneck"].lower() and no_bn    # look A shows the line in capitals (CSS text-transform)
finally:
    srv.terminate(); time.sleep(1)
    print(json.dumps(out, indent=1)); print("screens:", root)
    for n in list(imgs.attached): imgs.detach(n)
