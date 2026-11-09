"""Headless, isolated UI smoke test (Playwright chromium headless, private profile, closed afterwards). Not collected by pytest.
Runs a real server process against private data and fake images, plugs a fake card, and checks the page."""
import json, os, subprocess, sys, time, tempfile, shutil, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, Imgs, fill_sony_card, SANDBOX, wait_for
PORT = int(__import__("os").environ.get("DIT_TEST_PORT", 2569))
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
    imgs.make("CAMA_A001", 64, "ExFAT"); imgs.prefill("CAMA_A001", lambda mp: fill_sony_card(mp, "4201234", 3, 300))
    imgs.attach("CAMA_A001")
    wait_for(lambda: [c for c in call("GET", "/state")["cards"] if c.get("state") == "done"], 120, what="done")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1280, "height": 900}); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".dc", timeout=15000); time.sleep(1.5)
        pg.screenshot(path=os.path.join(root, "offload.png"))
        out["cards"] = pg.eval_on_selector_all(".dc h3", "n=>n.map(x=>x.innerText.replace(/\\n/g,' '))")
        out["safe_text"] = "Verified: safe to eject" in pg.inner_text("#grid")
        # drag the first card's grip below the second
        keys0 = pg.eval_on_selector_all(".dc", "n=>n.map(x=>x.dataset.key)")
        g0 = pg.query_selector(".dc .grip").bounding_box(); tgt = pg.query_selector_all(".dc")[-1].bounding_box()
        pg.mouse.move(g0["x"] + 8, g0["y"] + 8); pg.mouse.down(); pg.mouse.move(tgt["x"] + 60, tgt["y"] + 60, steps=8); pg.mouse.up(); time.sleep(0.5)
        out["reordered"] = pg.eval_on_selector_all(".dc", "n=>n.map(x=>x.dataset.key)") != keys0
        for v in ("reports", "calc"):                                  # round 6: four tabs (Offload, Reports, Calculator, More)
            pg.click('.tab[data-v="%s"]' % v); time.sleep(1.0); pg.screenshot(path=os.path.join(root, v + ".png"))
        pg.click('.tab[data-v="library"]'); time.sleep(1.0); pg.screenshot(path=os.path.join(root, "library.png"))
        out["library_rows"] = len(pg.query_selector_all("#main .clr"))
        for v in ("setup", "disks", "alerts", "system"):
            (pg.evaluate("show('drives')") if v == "disks" else (pg.evaluate("show('settings')"), pg.click('#phead [data-go="%s"]' % v))); time.sleep(1.0); pg.screenshot(path=os.path.join(root, v + ".png"))
        pg.click('.tab[data-v="offload"]')
        m = b.new_context(viewport={"width": 390, "height": 800}); mp_ = m.new_page(); mp_.goto("http://127.0.0.1:%d/" % PORT); mp_.wait_for_selector(".dc", timeout=15000); time.sleep(1)
        out["phone_hscroll"] = mp_.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"); mp_.screenshot(path=os.path.join(root, "phone.png"))
        out["console_errors"], out["dialogs"] = errs, dialogs
        b.close()
    out["ok"] = not out["console_errors"] and not out["dialogs"] and out["safe_text"] and not out["phone_hscroll"]
finally:
    srv.terminate(); time.sleep(1)
    print(json.dumps(out, indent=1)); print("screens:", root)
    imgs.cleanup() if False else None
    for n in list(imgs.attached): imgs.detach(n)
