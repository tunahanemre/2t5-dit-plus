"""WINDOW CREDENTIAL renewal in a real browser page (fix/sync-zoom-window-token, 2026-11-11): ui/window-token.js against a REAL server with the page token ON. The page does a guarded POST (settings), the server is RESTARTED (a new
token, like every deploy), the page does the same POST again and must get 200 by itself (one silent renewal, one retry), while an agent (no X-DIT-Window, or with Authorization) and a bare caller stay refused with the guard
intact. The native WKWebView path is tests/native_post_probe.py + tests/native_window_token_probe.py. ONE Playwright Chromium for the first run, then ONE WebKit (each closed before the next); counts printed.
usage: ~/.pyenv/versions/3.10.12/bin/python3 -I tests/ui_window_token.py      env SP_PORT (2820-2829, default 2824)"""
import json, os, subprocess, sys, tempfile, time, urllib.error, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from spenv import Checks, PY, WT, TMP

C = Checks(); ok = C.ok
PORT = int(os.environ.get("SP_PORT", 2824)); assert 2820 <= PORT <= 2829
os.makedirs(TMP, exist_ok=True)
root = tempfile.mkdtemp(prefix="wtok-", dir=TMP); vols = tempfile.mkdtemp(prefix="wvols-", dir=TMP)
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols,
           DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="primary")
env.pop("DIT_PAGE_TOKEN", None)
os.makedirs(env["DIT_STATE_DIR"], exist_ok=True)
srv = [None]


def start():
    srv[0] = subprocess.Popen([PY, os.path.join(WT, "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "a"), stderr=subprocess.STDOUT)
    t0 = time.time()
    while time.time() - t0 < 90:
        try:
            if json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=3).read().decode()).get("ok"): return
        except Exception: time.sleep(0.4)
    raise RuntimeError("server did not start")


def stop():
    if srv[0] and srv[0].poll() is None:
        srv[0].terminate()
        try: srv[0].wait(10)
        except Exception: srv[0].kill()


def raw(method, path, body=None, headers=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers=dict({"Content-Type": "application/json"}, **(headers or {})))
    try:
        resp = urllib.request.urlopen(r, timeout=30); return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


POST = "async (v) => { const r = await fetch('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({auto_open_day: v})}); let j = {}; try { j = await r.json(); } catch (e) {} return {status: r.status, code: j.code || '', renewed: window.DITWindow ? window.DITWindow.renewed() : -1}; }"


def run(eng, launch):
    pw, br = launch()
    try:
        ctx = br.new_context(viewport={"width": 900, "height": 700}); pg = ctx.new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (errs.append("DIALOG " + d.message), d.dismiss()))
        pg.goto("http://127.0.0.1:%d/standalone.html" % PORT); pg.wait_for_timeout(800)
        ok(eng + "-window-token-js-is-loaded-first", pg.evaluate("!!window.DITWindow && typeof DITWindow.renew === 'function'"))
        a = pg.evaluate(POST, False)
        ok(eng + "-guarded-post-works-from-the-page", a["status"] == 200, a)
        stop(); start()                                                              # a deploy: a new token
        # the cookie the page holds is now stale; whether it was ever kept is the engine's business
        b = pg.evaluate(POST, True)
        ok(eng + "-after-a-restart-the-same-action-works-with-no-reload", b["status"] == 200 and b["renewed"] >= 1, b)
        ok(eng + "-the-settings-change-landed", (raw("GET", "/api/state")[1].get("settings") or {}).get("auto_open_day") is True)
        c = pg.evaluate(POST, False); ok(eng + "-next-action-needs-no-second-renewal", c["status"] == 200 and c["renewed"] == b["renewed"], (b, c))
        ok(eng + "-no-page-error-no-dialog", not errs, errs)
        # outside callers stay refused
        s, j = raw("POST", "/api/settings", {"auto_open_day": False})
        ok(eng + "-a-bare-caller-stays-refused", s == 403 and j.get("code") == "window_token", (s, j))
        s, j = raw("GET", "/api/window", headers={"X-DIT-Window": "1", "Authorization": "Bearer door"}); ok(eng + "-an-agent-with-its-door-token-gets-no-credential", s == 403, (s, j))
        s, j = raw("GET", "/api/window"); ok(eng + "-no-window-header-no-credential", s == 403, (s, j))
        s, j = raw("POST", "/api/settings", {"auto_open_day": False}, headers={"Authorization": "Bearer door"}); ok(eng + "-the-door-token-alone-does-not-open-a-page-action", s == 403, (s, j))
        ctx.close()
    finally:
        br.close(); pw.stop()


start()
n = {}
try:
    from playwright.sync_api import sync_playwright
    def chromium():
        pw = sync_playwright().start(); n["chromium"] = 1; return pw, pw.chromium.launch(headless=True)
    def webkit():
        pw = sync_playwright().start(); n["webkit"] = 1; return pw, pw.webkit.launch()
    run("chromium", chromium); run("webkit", webkit)
finally:
    stop()
print("\nbrowser instances launched: %s (one at a time, each closed)" % n)
sys.exit(C.summary())
