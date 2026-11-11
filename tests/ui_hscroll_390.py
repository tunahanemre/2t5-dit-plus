"""No page of the app scrolls sideways at 390 px in WebKit (the app is a WKWebView) - part 2 (Dailies 513 px, Calculator 622 px, the replaced-versions list with a setting's JSON).
ONE headless WebKit, temp profile, ONE real server on private data (tests/ui2_rig.py), closed at the end. Not collected by pytest. Run: DIT_VENV_PY=<venv python> nice -n 10 python3 tests/ui_hscroll_390.py"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: F401
from ui2_rig import Rig
from playwright.sync_api import sync_playwright

PORT = int(os.environ.get("DIT_TEST_PORT", 2688))
T, out = {}, {"ok": False, "browsers": 0}


def ok(name, cond, info=""):
    T[name] = bool(cond); print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


LONG = json.dumps({"camera_rules": {"A": {"model": "ILCE-7SM3", "codec": "XAVC S-I 4K", "fps": 25, "note": "x" * 160}, "B": ["a" * 90, "b" * 90]}, "mbps": 600.25})      # no space: one unbreakable string
rig = Rig(PORT)
try:
    rig.pw = sync_playwright().start(); rig.browser = rig.pw.webkit.launch(); out["browsers"] = 1
    ctx = rig.browser.new_context(viewport={"width": 390, "height": 844})
    ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}")
    pg = ctx.new_page()

    def state(route):
        try:
            r = route.fetch(); j = r.json(); j["dual"] = True
        except Exception:
            return route.continue_()
        route.fulfill(status=200, content_type="application/json", body=json.dumps(j))
    pg.route("**/api/state", state); pg.route("**/api/state?*", state)
    pg.route("**/api/project/*/earlier", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps({"versions": [{"kept_at": "2026-11-10T10:00:00Z", "wslot": 2, "row": {"name": "2026-11-AVSYNC", "client": "ZZZ", "daily_gb": 250, "descr": LONG}}]})))
    pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector("body[data-view]", state="attached", timeout=60000); pg.wait_for_timeout(1500)
    sw = lambda: pg.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    for v in pg.evaluate("Object.keys(VIEWS)"):
        pg.evaluate("show(%s)" % json.dumps(v)); pg.wait_for_timeout(1800)
        a, b = sw(); ok("390 webkit %s: no sideways scroll" % v, a <= b + 1, (a, b))
    # the block as projdetails.js writes it (it only exists for a dual-Mac project): put it in the page, open it, and app.js fills it from the (mocked) /earlier route
    pg.evaluate("show('project')"); pg.wait_for_timeout(1500)
    pg.evaluate("document.getElementById('main').insertAdjacentHTML('beforeend', '<details class=\"sec2\" id=\"pj-earlier\" data-pid=\"1\"><summary>Earlier versions of this project</summary><div class=\"small muted\" id=\"pj-earlier-body\">Loading...</div></details>'); document.getElementById('pj-earlier').open = true")
    pg.wait_for_selector("#pj-earlier-body table", timeout=30000); pg.wait_for_timeout(500)
    a, b = sw(); ok("390 webkit: the replaced-versions list with a setting's JSON does not widen the page", a <= b + 1, (a, b))
    out["ok"] = all(T.values())
finally:
    rig.close()
    print(json.dumps(dict(out, checks=len(T), failed=[k for k, v in T.items() if not v])))
