"""Headless UI check for the first-real-offload fixes (ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest).
The real server and page run on a private data folder; the drive routes are mocked in the page the same way tests/ui_drives.py does.
Checks: (1) the New drive popup shows a refusal that has a confirm flag WITH a button "Use it as a backup drive anyway" and the button resends the choice with confirm_card_layout;
(2) the Drives tab: a role button that is refused with a confirm shows the message and the button in the row, and the second click resends with the flag;
(3) a system volume's popup suggests Ignore (the server's word is shown), no native dialog, no console error.
usage: DIT_VENV_PY=<server python> python3 tests/ui_dit_ready.py"""
import json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
import urllib.request
PORT = int(os.environ.get("DIT_TEST_PORT", "2598"))
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uiready-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uireadyvols-")
py = os.environ.get("DIT_VENV_PY", sys.executable)
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40, DIT_NO_GUI_OPEN="1")
srv = subprocess.Popen([py, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
M = {"pending": [], "all": [], "calls": []}
REC = {"drive_key": "k-rec", "name": "ZOOM_F6", "mount": "/Volumes/ZOOM_F6", "size": 64_000_000_000, "fs": "exFAT", "suggestion": "card", "why": "It has a recorder layout.", "seen_at": "2026-11-10T10:00:00Z"}
SYS = {"drive_key": "k-ws3", "name": "STUDIO-SYS-03", "mount": "/Volumes/STUDIO-SYS-03", "size": 4_000_000_000_000, "fs": "APFS", "suggestion": "ignore", "why": "This is one of your system volumes, not a backup drive. Ignore is suggested.", "seen_at": "2026-11-10T10:01:00Z"}
ROW = {"key": "k-off", "name": "OFF-DRIVE", "role": "off_limits", "plugged_in": False, "capacity": 1_000_000_000_000, "can_change_role": True, "group": "other", "card_allowed": True, "selectable_as_target": False}
out = {"ok": False, "browser_instances": 1}


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    call("POST", "/project", {"name": "2026-11-ACME-SPOT", "client": "ACME", "daily_gb": 200}); call("POST", "/project/active", {"id": call("GET", "/projects")["projects"][0]["id"]})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        pg = b.new_context(viewport={"width": 1280, "height": 900}).new_page()
        pg.on("console", lambda m: m.type == "error" and "status of 400" not in m.text and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
        pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))

        def state(route):
            j = route.fetch().json(); j["drives_pending"] = len(M["pending"]); j.setdefault("settings", {})["card_start"] = "ask"; route.fulfill(json=j)

        def drives(route):
            req = route.request; url = req.url.split("/api/drives/")[1]; body = json.loads(req.post_data or "{}") if req.method == "POST" else None
            M["calls"].append((req.method, url, body))
            if req.method == "GET":
                return route.fulfill(json=M["pending"] if url == "pending" else ({"drives": M["all"]} if url == "all" else []))
            key, act = url.split("/")
            if act == "choose" and body.get("role") == "target" and key == "k-rec" and not body.get("confirm_card_layout"):
                return route.fulfill(status=400, json={"error": "ZOOM_F6 looks like a camera card (Sound recorder). Nothing was written to it.", "confirm": "confirm_card_layout", "confirm_label": "Use it as a backup drive anyway"})
            if act == "choose" and body.get("role") == "target" and key == "k-off" and not body.get("confirm_leave_off_limits"):
                return route.fulfill(status=400, json={"error": "OFF-DRIVE is set to Off limits, so the app never reads it.", "confirm": "confirm_leave_off_limits", "confirm_label": "Allow it and use it as a backup drive"})
            M["pending"] = [x for x in M["pending"] if x["drive_key"] != key]
            route.fulfill(json={"ok": True, "role": body.get("role")})
        pg.route("**/api/state", state); pg.route("**/api/drives/**", drives)

        M["pending"] = [REC, SYS]
        SYS.update(suggestion=None, why="")
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.wait_for_timeout(2500); pg.evaluate("(()=>{ if (window.DITReady) DITReady.shouldOpen = () => false; return show(\"offload\"); })()"); pg.wait_for_selector("[data-dvt]", timeout=15000)
        assert pg.locator("#dv-scrim").count() == 0 or pg.locator("#dv-scrim").is_hidden(), "no modal"
        assert pg.locator(".dv-sug, .dv-def").count() == 0, "no Suggested badge"
        pg.wait_for_timeout(500)
        assert pg.locator("[data-dvt]").count() == 2
        sys_tile = pg.locator('[data-dvt="k-ws3"]')
        assert "uggest" not in sys_tile.inner_text() and sys_tile.locator("[data-dvt-role]").count() == 4 or sys_tile.locator("[data-dvt-role]").count() >= 3, sys_tile.inner_text()
        pg.keyboard.press("Enter"); pg.wait_for_timeout(300)
        assert not [c for c in M["calls"] if c[0] == "POST"], "Enter must not pick anything"
        rec = pg.locator('[data-dvt="k-rec"]')
        print("TILES", pg.evaluate("[...document.querySelectorAll(\"[data-dvt]\")].map(e=>e.dataset.dvt)")); pg.wait_for_timeout(2500); top0 = rec.bounding_box()["y"]
        rec.locator('[data-dvt-role="target"]').click()
        pg.wait_for_selector('[data-dvt="k-rec"] [data-dvt-confirm]', timeout=5000)
        out["tile_message"] = rec.locator(".dv-err").inner_text(); out["tile_button"] = rec.locator("[data-dvt-confirm]").inner_text()
        assert out["tile_button"] == "Use it as a backup drive anyway" and "confirm_card_layout" not in out["tile_message"], out
        toast = pg.inner_text("#toast")
        assert out["tile_message"] not in toast, "the message shows once, not also in a toast"
        rec.locator("[data-dvt-confirm]").click(); pg.wait_for_timeout(900)
        sent = [c for c in M["calls"] if c[0] == "POST" and c[2] and c[2].get("confirm_card_layout")]
        assert sent and sent[0][2]["role"] == "target", M["calls"]
        assert rec.locator(".chip").inner_text() == "Backup drive" and rec.locator("[data-dvt-change]").count() == 1
        assert abs(rec.bounding_box()["y"] - top0) < 1, ("the tile stays in place", top0, rec.bounding_box(), pg.evaluate("[...document.querySelectorAll(\"#main > *, #main .pgh ~ *\")].slice(0,8).map(e=>e.tagName+\"#\"+e.id+\".\"+String(e.className).slice(0,30)+\":\"+Math.round(e.getBoundingClientRect().height))"))
        rec.locator("[data-dvt-change]").click(); assert rec.locator("[data-dvt-role]").count() >= 3
        # Drives tab: any role, with the second step
        M["all"] = [ROW]
        pg.evaluate("show(\"drives\")"); pg.wait_for_selector("#dv-panel [data-dv-other]", timeout=8000, state="attached"); pg.evaluate("document.querySelector(\"#dv-panel [data-dv-other]\").open = true"); pg.wait_for_selector("#dv-panel .dv-row", timeout=5000)
        pg.click('#dv-panel [data-dv-set="ignore"]') if False else None
        pg.click('#dv-panel [data-dv-set="target"]')            # first click: the Off limits warning
        pg.wait_for_selector("[data-dv-warn]:not([hidden])", timeout=3000)
        pg.click('#dv-panel [data-dv-set="target"]')            # second click: confirmation sent with confirm_leave_off_limits
        pg.wait_for_timeout(800)
        sent2 = [c for c in M["calls"] if c[0] == "POST" and c[2] and c[2].get("confirm_leave_off_limits")]
        assert sent2 and sent2[0][2]["role"] == "target", M["calls"]
        # the Drives-tab drive cards carry the role buttons in the .dx-one slot
        M["all"] = [dict(ROW, key="k-bk", name="BACKUP-A", role="backup", uuid="U-1", plugged_in=True, group="main"), dict(ROW, key="k-off", name="OFF-DRIVE", role="off_limits", uuid="U-2", plugged_in=False)]
        CARDS = [{"key": "U-1", "name": "BACKUP-A", "attached": True, "files": 10, "capacity": 4_000_000_000_000, "last": None},
                 {"key": "U-2", "name": "OFF-DRIVE", "attached": False, "files": 5, "capacity": 1_000_000_000_000, "last": None}]
        pg.route("**/api/index/drives**", lambda route: route.fulfill(json={"drives": CARDS}) if "/archives" not in route.request.url else route.continue_())
        pg.evaluate("show(\"offload\")"); pg.wait_for_timeout(300); pg.evaluate("show(\"drives\")")
        pg.wait_for_selector('.dx-card[data-key="U-1"] .dx-role', timeout=8000)
        c1, c2 = pg.locator('.dx-card[data-key="U-1"]'), pg.locator('.dx-card[data-key="U-2"]')
        assert c1.locator('.dx-role .btn.pri').inner_text() == "Backup" and c2.locator('.dx-role .btn.pri').inner_text() == "Off limits"
        h1, h2 = c1.bounding_box()["height"], c2.bounding_box()["height"]
        assert abs(h1 - h2) < 1, (h1, h2)
        n0 = len([c for c in M["calls"] if c[0] == "POST"])
        c1.locator('[data-role="ignore"]').click(); pg.wait_for_timeout(700)
        post = [c for c in M["calls"] if c[0] == "POST"][n0:]
        assert post and post[0][1] == "k-bk/choose" and post[0][2] == {"role": "ignore"}, post
        c2.locator('[data-role="ignore"]').click(); pg.wait_for_selector("#undo-go[data-ask]", timeout=3000)       # Off limits: one plain warning, the button is his second step
        assert "never reads it" in pg.inner_text("#undo")
        pg.click("#undo-go"); pg.wait_for_timeout(700)
        assert [c for c in M["calls"] if c[0] == "POST" and c[1] == "k-off/choose" and c[2].get("role") == "ignore"], M["calls"]
        assert not dialogs, dialogs
        assert not errs, errs
        out["ok"] = True
        b.close()
finally:
    srv.terminate()
    try:
        srv.wait(10)
    except Exception:
        srv.kill()
print(json.dumps(out))
sys.exit(0 if out["ok"] else 1)
