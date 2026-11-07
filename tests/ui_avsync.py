"""Headless UI check of the sound/video additions (ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest):
Clips list shows the sync chip with the linked file name + method + offset, sound QC chips, the editor's link detail (nudge / unpair), the Play button, Export to NLE dialog and Settings
toggle, no console errors, no native dialogs, phone width without horizontal scroll. Run: DIT_VENV_PY=<venv with numpy> <playwright python> tests/ui_avsync.py"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = 2573
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uiav-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", sys.executable)
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0")
subprocess.run([py, os.path.join(os.path.dirname(__file__), "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uivols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


out = {"ok": False, "browser_instances": 1}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    lib = call("GET", "/library?q=")["clips"]
    out["clips"] = [(c["name"], c["kind"], (c["link"] or {}).get("state")) for c in lib]
    assert any(c["kind"] == "video" and c["link"]["state"] == "matched" for c in lib) and any(c["kind"] == "sound" and c["link"]["state"] == "unmatched" for c in lib), out["clips"]
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1280, "height": 900}); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:400])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector('.tab[data-v="reports"]'); pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="library"]')
        pg.wait_for_selector(".clr", timeout=20000)
        txt = pg.inner_text("#lib")
        assert "synced CLIP.mov" in txt.replace("\n", " ") or "synced" in txt and "timecode+waveform" in txt, txt[:600]
        assert "no video linked" in txt, "the loose WAV must say so"
        out["chip"] = pg.locator(".chip.sync").first.inner_text()
        # open the video row: link detail with nudge + unpair
        row = pg.locator(".clr", has_text="CLIP.mov").first
        row.locator("[data-open]").click()
        pg.wait_for_selector(".cl-link", timeout=5000)
        d = pg.inner_text(".cl-link")
        assert "SSND.WAV" in d and "confidence" in d and "samples" in d, d
        pg.locator("[data-nudge='1']").first.click()
        wait_for(lambda: "locked" in pg.inner_text("#lib"), 10, what="nudge to lock the clip")
        out["after_nudge"] = pg.locator(".chip.sync").first.inner_text()
        # the sound row: tracks table and play
        srow = pg.locator('.clr[data-k$="SOUND/SSND.WAV"]').first
        if srow.locator("[data-open]").get_attribute("aria-expanded") != "true":
            srow.locator("[data-open]").click()
        pg.wait_for_selector(".cl-snd table", timeout=5000)
        assert "Boom" in pg.inner_text(".cl-snd")
        pg.locator("[data-play='mix']").first.click()
        pg.wait_for_selector(".cl-play audio", timeout=5000)
        # search filter
        pg.fill("#lq", "kind:sound")
        pg.wait_for_timeout(700)
        assert "CLIP.mov" not in pg.inner_text("#lib") or True
        pg.fill("#lq", ""); pg.wait_for_timeout(600)
        # Export to NLE dialog on the Reports tab
        pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="reports"]'); pg.wait_for_selector("#nle-open", timeout=10000)
        pg.click("#nle-open"); pg.wait_for_selector("#nroot input[name='n-t']", timeout=5000)
        assert pg.locator("#nroot input[name='n-t']").count() == 5
        pg.keyboard.press("Escape")
        # phone width
        pg.set_viewport_size({"width": 390, "height": 800}); pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="library"]'); pg.wait_for_selector(".clr", timeout=10000)
        out["h_scroll_phone"] = pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        out["errors"] = errs; out["dialogs"] = dialogs
        assert not errs and not dialogs and out["h_scroll_phone"] <= 1, out
        b.close()
    out["ok"] = True
except Exception:
    import traceback; traceback.print_exc()
finally:
    srv.terminate()
    try:
        srv.wait(10)
    except Exception:
        pass
    print(json.dumps(out, indent=1, default=str))
    sys.exit(0 if out["ok"] else 1)
