"""Headless, isolated UI smoke of the STANDBY page and the promote flow (Playwright chromium headless, private profile, closed afterwards).
Not collected by pytest. Two real server processes on loopback with private data; no Tailscale, no real drive, nobody's browser.
Run with a python that has playwright; DIT_VENV_PY = the project venv python that runs the servers."""
import json, os, signal, socket, subprocess, sys, tempfile, time, shutil, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.environ.get("DIT_VENV_PY", sys.executable)
TOKEN = "ui-" + "ab12cd34" * 6
def port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uirepl-", dir=SANDBOX)
pp, sp = port(), port()
def env(name, role, me, peer):
    return dict(os.environ, DIT_DATA=os.path.join(root, name, "data"), DIT_STATE_DIR=os.path.join(root, name, "state"), DIT_PORT=str(me), DIT_ROLE=role, DIT_PEER="http://127.0.0.1:%d" % peer,
                DIT_SELF_URL="http://127.0.0.1:%d" % me, DIT_VOLUMES=os.path.join(root, "novols"), DIT_BIND_TAILNET="0", DIT_REPL_TOKEN=TOKEN, DIT_SYNC_EVERY="1", DIT_POLL_EVERY="0.7",
                DIT_FENCE_EVERY="1", DIT_PEERWATCH_EVERY="2", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), HOME=os.path.join(root, name))
os.makedirs(os.path.join(root, "novols")); [os.makedirs(os.path.join(root, n)) for n in ("primary", "standby")]
def spawn(name, role, me, peer):
    return subprocess.Popen([PY, os.path.join(HERE, "server.py")], env=env(name, role, me, peer), stdout=open(os.path.join(root, name + ".log"), "ab"), stderr=subprocess.STDOUT, cwd=HERE)
def call(port_, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port_, path), method="POST" if body is not None else "GET", data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=10).read().decode())
P = spawn("primary", "primary", pp, sp); S = spawn("standby", "standby", sp, pp)
out = {"ok": False}
try:
    wait_for(lambda: call(pp, "/api/health").get("ok") and call(sp, "/api/health").get("ok"), 40, what="both up")
    call(pp, "/api/project", {"name": "2026-11-UIREPL-TEST", "client": "UI"})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1280, "height": 900}); pg = ctx.new_page()
        openp = lambda: pg.click("#stat button") if pg.evaluate("document.querySelector('#stp').hidden") else None      # a page redraw closes the link panel: open it again before each step
        pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.goto("http://127.0.0.1:%d/" % sp); pg.wait_for_selector("#stat button", timeout=15000)
        wait_for(lambda: pg.text_content("#ltext").startswith("Linked, standby up to date"), 30, what="linked")
        time.sleep(1.2); pg.click("#stat button"); pg.wait_for_selector("#stp:not([hidden])")      # the link panel opens from the header icon (it is no longer a bar); after the first page is drawn, which closes it
        out["role_chip"], out["link_text"] = pg.inner_text("#lrole"), pg.inner_text("#ltext")
        out["banner"] = pg.inner_text("#rob")
        out["project_shown"] = "UIREPL" in pg.inner_text("#proj")
        pg.screenshot(path=os.path.join(root, "standby.png"))
        # phone width: no horizontal scroll
        m = b.new_context(viewport={"width": 390, "height": 800}); mp_ = m.new_page(); mp_.goto("http://127.0.0.1:%d/" % sp); mp_.wait_for_selector("#ltext", state="attached", timeout=15000); time.sleep(1.5)
        out["phone_hscroll"] = mp_.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"); mp_.screenshot(path=os.path.join(root, "phone.png")); m.close()
        # primary alive: the sheet offers a take-over, inline, no dialog
        openp(); pg.click("#lbtn"); pg.wait_for_selector("#lgo", timeout=10000)
        out["sheet_alive"] = pg.inner_text("#lsheet")[:160]; pg.screenshot(path=os.path.join(root, "sheet-alive.png"))
        out["alive_button"] = pg.inner_text("#lgo")
        pg.click("#lcancel"); out["sheet_closed"] = pg.is_hidden("#lsheet")
        # primary lost
        P.send_signal(signal.SIGKILL); P.wait(10)
        wait_for(lambda: pg.inner_text("#ltext").startswith("Standby offline since"), 30, what="offline")
        out["offline_text"] = pg.inner_text("#ltext")
        openp(); pg.click("#lbtn"); pg.wait_for_selector("#lattest", timeout=15000); pg.screenshot(path=os.path.join(root, "sheet-lost.png"))
        out["lost_button"] = pg.inner_text("#lgo")
        pg.click("#lgo"); wait_for(lambda: pg.inner_text("#lerr"), 5, what="error text")
        out["untick_error"] = pg.inner_text("#lerr")
        pg.check("#lattest"); pg.click("#lgo")
        wait_for(lambda: pg.inner_text("#lrole") == "PRIMARY", 60, what="promoted page")
        time.sleep(2)
        out["after_role"], out["after_text"] = pg.inner_text("#lrole"), pg.inner_text("#ltext")
        out["after_read_only_banner_hidden"] = pg.is_hidden("#rob")
        out["after_state_read_only"] = call(sp, "/api/state")["read_only"]
        pg.screenshot(path=os.path.join(root, "promoted.png"))
        out["dialogs"], out["page_errors"] = dialogs, errs
        b.close()
    out["ok"] = (out["role_chip"] == "STANDBY" and out["link_text"].startswith("Linked, standby up to date") and "standby" in out["banner"].lower() and out["project_shown"] and not out["phone_hscroll"]
                 and out["sheet_closed"] and "Take over" in out["alive_button"] and out["offline_text"].startswith("Standby offline since") and "lost" in out["lost_button"] and out["untick_error"]
                 and out["after_role"] == "PRIMARY" and out["after_state_read_only"] is False and not dialogs and not errs)
finally:
    for p in (P, S):
        try: p.kill()
        except Exception: pass
    print(json.dumps(out, indent=1)); print("screens:", root)
sys.exit(0 if out["ok"] else 1)
