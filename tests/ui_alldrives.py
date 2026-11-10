"""Headless UI check for feat/drive-roles-in-app: the Drives tab shows EVERY drive (ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest). MOCKS ONLY: the real server and
UI run on a private data folder, /api/drives/all, /api/drives/*/choose and /api/state's drive list are fulfilled in the page. No real drive, nothing opens on a screen.
Checks:
  * plugged in AND known-but-unplugged drives are listed, each with name, role, plugged/not plugged, free space (last known + its date when unplugged), format protection
  * ignored, off-limits and system drives sit in a COLLAPSED "Other drives" group: visible when opened, never offered as a backup target; an off-limits drive shows no mount, no capacity, no free space
  * the four roles are buttons on every row except the system disk; leaving Off limits needs a SECOND click and shows one plain warning line first; the choice is sent to /choose only after that
  * nothing changes by looking: no POST at all while browsing; one headless Chromium; no native dialog; the page does not jump (row positions are stable across repaints) at 1440 and 390 wide
usage: DIT_VENV_PY=<server python> python3 tests/ui_alldrives.py [SHOT_DIR]"""
import json, os, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = int(os.environ.get("DIT_TEST_PORT", "2596"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uiad-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uiadvols-")
py = os.environ.get("DIT_VENV_PY", sys.executable)
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40, DIT_NO_GUI_OPEN="1")
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def d(key, name, role, plugged, **kw):
    base = {"key": key, "name": name, "role": role, "plugged_in": plugged, "mount": "/Volumes/" + name if plugged else None, "capacity": 4_000_000_000_000, "free": 3_000_000_000_000, "free_at": "2026-11-10T13:00:00",
            "free_is_last_known": not plugged, "format_protected": True, "last_seen": "2026-11-10T13:00:00", "last_seen_mac": "this Mac", "selectable_as_target": role in ("backup", "choose"), "why": None, "uuid": "U-" + name,
            "assigned": [], "can_change_role": True, "group": "main" if role in ("backup", "choose", "card") else "other", "card_allowed": False, "card_blocked_why": "named drive " + name}
    base.update(kw)
    return base


ALL = [d("kw", "STUDIO-ARCHIVE-A", "backup", True), d("kb", "STUDIO-VAULT-B", "backup", False, free=1_800_000_000_000, free_at="2026-11-09T18:30:00", last_seen="2026-11-09T18:30:00"),
       d("kn", "NEWDISK", "choose", True, format_protected=False),
       d("k1", "STUDIO-SYS-01", "ignore", True, group="other", why="Ignored: the app does not use it. Change its role to use it."),
       d("ka", "A001", "off_limits", False, group="other", mount=None, capacity=None, free=None, free_at=None, uuid=None, free_is_last_known=False, why="Off limits: the app never reads, scans, copies to or writes this drive."),
       d("boot", "This Mac's system disk", "system", True, group="other", can_change_role=False, why="This Mac's system disk. It cannot be chosen.", mount="/")]
M = {"calls": [], "all": ALL}


def install(pg):
    def state(route):
        r = route.fetch(); j = r.json(); j["drives_pending"] = 0; j["pending_drives"] = []; j["drive_choice"] = True; j["setup_needed"] = False
        route.fulfill(json=j)

    def drives(route):
        req = route.request; u = req.url.split("/api/drives/")[1]
        if req.method == "GET":
            return route.fulfill(json={"drives": M["all"]} if u.startswith("all") else [])
        M["calls"].append((req.method, u, req.post_data))
        route.fulfill(json={"ok": True, "role": json.loads(req.post_data or "{}").get("role")})
    pg.route("**/api/state", state); pg.route("**/api/drives/**", drives)


out = {"ok": False, "browser_instances": 1}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        for width in (1440, 390):
            ctx = b.new_context(viewport={"width": width, "height": 900}, user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) 2T5-DIT-Plus/1.0")
            pg = ctx.new_page()
            pg.on("console", lambda m: m.type == "error" and "ERR_FAILED" not in m.text and "Failed to load resource" not in m.text and errs.append(m.text))
            pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:300]))
            pg.on("dialog", lambda dd: (dialogs.append(dd.message), dd.dismiss()))
            install(pg); M["calls"].clear()
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.wait_for_timeout(1500)
            pg.evaluate("show('drives')"); pg.wait_for_selector("#dv-panel .dv-row", timeout=15000); pg.wait_for_timeout(800)
            panel = pg.locator("#dv-panel"); txt = panel.inner_text()
            main = panel.locator(".dv-list").first
            assert main.locator(".dv-row").count() == 3, main.inner_text()
            assert "STUDIO-ARCHIVE-A" in txt and "Plugged in" in txt and "STUDIO-VAULT-B" in txt and "Not plugged in" in txt
            assert "free when last seen" in txt and "Nov 9, 2026" in txt, txt                              # an unplugged drive: last known free space, with its date
            assert "format-protected" in txt
            other = panel.locator("[data-dv-other]")
            assert other.count() == 1 and other.get_attribute("open") is None, "Other drives starts collapsed"
            assert "Other drives (3)" in other.locator("summary").inner_text()
            other.locator("summary").click(); pg.wait_for_timeout(300)
            ot = other.inner_text()
            assert "STUDIO-SYS-01" in ot and "A001" in ot and "This Mac's system disk" in ot, ot
            assert other.locator('.dv-row[data-role="off_limits"] [data-offlimits]').count() == 1
            a001 = other.locator('.dv-row[data-role="off_limits"]'); a001t = a001.inner_text()
            assert "/Volumes" not in a001t and "TB" not in a001t and "free" not in a001t.lower().replace("nothing about this drive is read", ""), "Off limits shows name and role only: " + a001t
            sysrow = other.locator('.dv-row[data-role="system"]')
            assert sysrow.locator("button[data-dv-set]").count() == 0, "the system disk has no role buttons"
            for r in ("card", "target", "ignore", "off_limits"):
                assert main.locator('.dv-row[data-key="kw"] [data-dv-set="%s"]' % r).count() == 1
            assert main.locator('.dv-row[data-key="kw"] [data-dv-set="card"]').is_disabled(), "a 2T5- drive is never a camera card"
            assert not M["calls"], "browsing must change nothing: " + str(M["calls"])
            # no jumps: positions are stable across repaints
            pos = lambda: pg.evaluate("[...document.querySelectorAll('#dv-panel .dv-row')].map((r)=>Math.round(r.getBoundingClientRect().top))")
            p0 = pos(); pg.evaluate("poll()"); pg.wait_for_timeout(1500); pg.evaluate("DITDrives.refresh()"); pg.wait_for_selector("#dv-panel .dv-row", timeout=8000); pg.wait_for_timeout(800)
            assert pos() == p0, (p0, pos())
            # leaving Off limits: a warning first, the choice only on the second click
            a001.locator('[data-dv-set="ignore"]').click(); pg.wait_for_timeout(300)
            assert not M["calls"], "the first click only warns"
            wtxt = a001.locator("[data-dv-warn]").inner_text()
            assert "Off limits" in wtxt and "Click" in wtxt, wtxt
            a001.locator('[data-dv-set="ignore"]').click(); pg.wait_for_timeout(600)
            assert [c for c in M["calls"] if c[1].endswith("/choose") and '"ignore"' in c[2]], M["calls"]
            # a plain role change on a normal drive is one click
            M["calls"].clear()
            main.locator('.dv-row[data-key="kn"] [data-dv-set="target"]').click(); pg.wait_for_timeout(600)
            assert [c for c in M["calls"] if c[1].startswith("kn/choose") and '"target"' in c[2]], M["calls"]
            if width == 390:
                assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "no horizontal scroll at phone width"
            if shots:
                pg.screenshot(path=os.path.join(shots, "alldrives-%d.png" % width), full_page=True)
            ctx.close()
        assert not errs, errs[:3]
        assert not dialogs, dialogs
        out["ok"] = True
        b.close()
except Exception as e:
    out["error"] = repr(e)[:700]
finally:
    srv.terminate()
    print(json.dumps(out))
    sys.exit(0 if out.get("ok") else 1)
