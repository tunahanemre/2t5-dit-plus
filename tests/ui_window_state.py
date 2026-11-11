"""(feat/window-state): the page reopens on the tab he was on, per Mac and per macOS user. Headless Chromium, ONE browser at a time, nothing visible. Not collected by pytest.
Covers: leaving a tab saves it on the server (ui_layout[user].view) and in the browser; a reload reopens on it; a FRESH browser store (what a new native window can have) reopens on it
from the server copy alone; another macOS user starts on Offload and does not see it; a second Mac (second server) has none; a deep link (#calc) wins; the first-run help page ('ready')
is never the remembered page; a page id that no longer exists falls back to Offload; the server refuses a view that is not a page id; no console error.
Run: DIT_VENV_PY=<python with numpy> python3 tests/ui_window_state.py"""
import json, os, subprocess, sys, tempfile, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for, free_port

os.makedirs(SANDBOX, exist_ok=True)
HERE = os.path.dirname(os.path.abspath(__file__))
py = os.environ.get("DIT_VENV_PY") or sys.executable
root = tempfile.mkdtemp(prefix="winstate-", dir=SANDBOX)
CHECKS, SERVERS = [], []


def ok(cond, what, extra=None):
    CHECKS.append((bool(cond), what))
    if not cond:
        raise AssertionError("%s %s" % (what, extra if extra is not None else ""))


def api(port, method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def serve(name, user, d=None):
    port = free_port(); d = d or os.path.join(root, name); os.makedirs(d, exist_ok=True)
    vols = os.path.join(d, "vols"); os.makedirs(vols, exist_ok=True)
    env = dict(os.environ, DIT_ROLE="primary", HOME=d, USER=user, LOGNAME=user, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(d, "state"), DIT_DATA=os.path.join(d, "data"), DIT_VOLUMES=vols,
               DIT_PORT=str(port), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(d, "none.env"))
    p = subprocess.Popen([py, os.path.join(HERE, "..", "server.py")], env=env, stdout=open(os.path.join(d, "srv-%s.log" % user), "w"), stderr=subprocess.STDOUT)
    SERVERS.append(p)
    wait_for(lambda: p.poll() is None and api(port, "GET", "/health").get("ok"), 60, what="server " + name)
    return p, port


def stop(p):
    p.terminate()
    try: p.wait(15)
    except Exception: p.kill()


def main():
    from playwright.sync_api import sync_playwright
    errs = []
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(headless=True)              # ONE browser, closed at the end
            try:
                srv, port = serve("mac1", "alice")
                base = "http://127.0.0.1:%d/" % port

                def page():
                    ctx = b.new_context(viewport={"width": 1440, "height": 900})
                    ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}")
                    pg = ctx.new_page()
                    pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
                    return ctx, pg

                def open_(pg, url=None):
                    pg.goto(url or base); pg.wait_for_selector(".tab")
                    wait_for(lambda: pg.evaluate("!!(S.st && S.st.os_user)"), 20, what="state"); pg.wait_for_timeout(600)

                ctx, pg = page(); open_(pg)
                ok(pg.evaluate("S.view") == "offload", "first launch: Offload")
                ok(api(port, "GET", "/state")["settings"]["ui_layout"] == {}, "nothing saved yet")
                # ---- leaving a tab saves it
                pg.click('#tabs > .tab[data-v="reports"]'); pg.wait_for_timeout(900)
                ok(pg.evaluate("S.view") == "reports", "on Reports")
                lay = api(port, "GET", "/state")["settings"]["ui_layout"]
                ok(lay.get("alice", {}).get("view") == "reports", "saved on the server under the macOS user", lay)
                pg.reload(); pg.wait_for_selector(".tab"); pg.wait_for_timeout(800)
                wait_for(lambda: pg.evaluate("(document.querySelector('.tab[aria-selected=true]')||{dataset:{}}).dataset.v") == 'reports', 10, what='Reports lit'); ok(pg.evaluate('S.view') == 'reports', 'a reload reopens on Reports')
                # ---- a sub page (Settings > Alerts) is remembered as that page
                pg.evaluate("show('alerts')"); pg.wait_for_timeout(900)
                ok(api(port, "GET", "/state")["settings"]["ui_layout"]["alice"]["view"] == "alerts", "a Settings page is kept as that page")
                pg.evaluate("show('reports')"); pg.wait_for_timeout(900)
                # ---- a FRESH browser store (a new native window store): the server copy alone is enough
                pg.evaluate("localStorage.clear()"); pg.reload(); pg.wait_for_selector(".tab"); pg.wait_for_timeout(900)
                ok(pg.evaluate("S.view") == "reports", "fresh browser store: reopens on Reports from the server copy", pg.evaluate("[S.view, DITLayout.get('view'), DITLayout.user()]"))
                # the layout of the rail / sections is untouched by the view
                ok(pg.evaluate("DITLayout.get('rail')") == [] and pg.evaluate("DITLayout.get('sections')") == {}, "the tab order and section order are not disturbed")
                # ---- a deep link wins and does not erase what was kept
                pg.evaluate("localStorage.clear()")
                pg.goto("about:blank"); open_(pg, base + "#calc")
                ok(pg.evaluate("S.view") == "calc", "#calc deep link wins")
                # ---- first-run help is never remembered
                pg.evaluate("S.view='ready'; rememberView('ready')"); pg.wait_for_timeout(800)
                ok(api(port, "GET", "/state")["settings"]["ui_layout"]["alice"]["view"] != "ready", "the first-run help page is never the remembered page")
                # ---- a page id that no longer exists falls back to Offload
                api(port, "POST", "/settings", {"ui_layout": {"alice": {"view": "gone-page"}}})
                pg.evaluate("localStorage.clear()"); open_(pg)
                ok(pg.evaluate("S.view") == "offload", "an unknown remembered page opens Offload", pg.evaluate("S.view"))
                # ---- the server refuses a view that is not a page id
                for bad in ("../etc", "a b", "x" * 41, 5):
                    try:
                        api(port, "POST", "/settings", {"ui_layout": {"alice": {"view": bad}}}); ok(False, "bad view accepted: %r" % (bad,))
                    except urllib.error.HTTPError as e:
                        ok(e.code == 400, "the server refuses view %r" % (bad,), e.code)
                ctx.close()
                # ---- per user and per Mac
                pg_view = api(port, "GET", "/state")["settings"]["ui_layout"]
                stop(srv)
                srv2, port2 = serve("mac1", "bob")        # same Mac state, another macOS account
                try:
                    ctx2, pg2 = page(); open_(pg2, "http://127.0.0.1:%d/" % port2)
                    ok(pg2.evaluate("DITLayout.user()") == "bob" and pg2.evaluate("S.view") == "offload", "another macOS user starts on Offload, not on alice's page", pg2.evaluate("[DITLayout.user(), S.view]"))
                    pg2.click('#tabs > .tab[data-v="drives"]'); pg2.wait_for_timeout(900)
                    lay = api(port2, "GET", "/state")["settings"]["ui_layout"]
                    ok(lay["bob"]["view"] == "drives" and lay["alice"] == pg_view["alice"], "bob's page is saved without touching alice's entry", lay)
                    ctx2.close()
                finally:
                    stop(srv2)
                srv3, port3 = serve("mac2", "alice")      # a second Mac
                try:
                    ok(api(port3, "GET", "/state")["settings"]["ui_layout"] == {}, "per Mac: a second Mac has none of it")
                finally:
                    stop(srv3)
            finally:
                b.close()
        ok(not errs, "no console error", errs[:3])
        print(json.dumps({"ok": True, "checks": len(CHECKS), "browsers": ["chromium"], "max_browsers_at_once": 1}))
    except AssertionError as e:
        print("FAIL:", e); print(json.dumps({"ok": False, "passed": sum(1 for c in CHECKS if c[0]), "failed": [c[1] for c in CHECKS if not c[0]]})); sys.exit(1)
    finally:
        for s in SERVERS:
            if s.poll() is None:
                stop(s)


main()
