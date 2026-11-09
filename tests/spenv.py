"""Shared rig for tests/ui_syncplus.py, tests/ui_sync_tab.py and tests/shots_syncplus.py (not collected by pytest).
ONE real DIT+ server serves the static ui/ files (private temp data; ports 2820-2829 only, never 2560 or 2561); ONE headless Playwright Chromium (temp profile) opens one context per scenario and is closed by close().
The SYNC+ service and the Go shell are page-level mocks (tests/spmock.py). DIT_NO_GUI_OPEN=1 and DIT_NO_MACOS_NOTIFY=1: nothing opens on a screen. Sandbox only."""
import json, os, subprocess, sys, tempfile, time, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
TMP = __import__("tempfile").gettempdir() + "/dit-sandbox/_tmp/dit-server"
WT = os.path.dirname(HERE)
PY = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
from spmock import Service, SHELL_JS

INIT_COMMON = """
window.__dialogs = []; window.__opened = [];
window.alert = (m) => { window.__dialogs.push(['alert', String(m)]); }; window.confirm = (m) => { window.__dialogs.push(['confirm', String(m)]); return false; }; window.prompt = (m) => { window.__dialogs.push(['prompt', String(m)]); return null; };
window.open = (u) => { window.__opened.push(String(u)); return null; };
try { sessionStorage.setItem('dit-ready-seen', '1'); localStorage.setItem('dit-theme', '%s'); } catch (e) {}
"""


class Env:
    def __init__(self, port=None):
        self.port = int(port or os.environ.get("SP_PORT", 2820))
        assert 2820 <= self.port <= 2829, "sandbox ports are 2820-2829"
        os.makedirs(TMP, exist_ok=True)
        self.root = tempfile.mkdtemp(prefix="sp-ui-", dir=TMP)
        self.vols = tempfile.mkdtemp(prefix="spvols-", dir=TMP)
        env = dict(os.environ, HOME=self.root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1", DIT_STATE_DIR=os.path.join(self.root, "state"), DIT_DATA=os.path.join(self.root, "data"),
                   DIT_VOLUMES=self.vols, DIT_PORT=str(self.port), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(self.root, "none.env"), DIT_ROLE="primary")
        os.makedirs(env["DIT_STATE_DIR"], exist_ok=True)
        self.srv = subprocess.Popen([PY, os.path.join(WT, "server.py")], env=env, stdout=open(os.path.join(self.root, "srv.log"), "w"), stderr=subprocess.STDOUT)
        t0 = time.time()
        while time.time() - t0 < 90:
            if self.srv.poll() is not None: raise RuntimeError("server exited: see %s/srv.log" % self.root)
            try:
                if json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/health" % self.port, timeout=3).read().decode()).get("ok"): break
            except Exception:
                time.sleep(0.4)
        else:
            raise RuntimeError("server did not start")
        self.pw = self.browser = None
        self.browsers = 0
        self.pages = []

    def ctx(self, w=1440, h=900, theme="dark", reduced=True):
        from playwright.sync_api import sync_playwright
        if self.pw is None:
            self.pw = sync_playwright().start(); self.browser = self.pw.chromium.launch(headless=True); self.browsers += 1
        return self.browser.new_context(viewport={"width": w, "height": h}, color_scheme=theme, reduced_motion="reduce" if reduced else "no-preference")

    def sp(self, svc=None, w=1440, h=900, theme="dark", shell=True, reduced=True, wait=True):
        """A SYNC+ page on the mock service. Returns the page (pg.svc, pg.errs, pg.ctx)."""
        svc = svc or Service()
        ctx = self.ctx(w, h, theme, reduced); pg = ctx.new_page(); pg.svc = svc; pg.errs = []; pg.ctx = ctx
        pg.on("console", lambda m: m.type == "error" and pg.errs.append(m.text)); pg.on("pageerror", lambda e: pg.errs.append("pageerror: " + str(e)))
        pg.on("dialog", lambda d: (pg.errs.append("NATIVE DIALOG " + d.message), d.dismiss()))
        pg.add_init_script(INIT_COMMON % theme + (SHELL_JS if shell else ""))
        pg.route("**/api/sp/**", svc.handler)
        pg.goto("http://127.0.0.1:%d/sync-plus.html" % self.port)
        if wait: pg.wait_for_selector(".ln-tb", timeout=20000); pg.wait_for_timeout(500)
        self.pages.append(pg)
        return pg

    def close(self):
        try:
            for p in self.pages:
                try: p.ctx.close()
                except Exception: pass
            if self.browser: self.browser.close()
            if self.pw: self.pw.stop()
        finally:
            self.srv.terminate()
            try: self.srv.wait(10)
            except Exception: self.srv.kill()


BOXES = """(sels) => Object.fromEntries(sels.map(s => { const e = document.querySelector(s); if (!e) return [s, null]; const r = e.getBoundingClientRect(); return [s, [Math.round(r.x*10)/10, Math.round(r.y*10)/10, Math.round(r.width*10)/10, Math.round(r.height*10)/10]]; }))"""
ALLBOXES = """(sel) => [...document.querySelectorAll(sel)].map(e => { const r = e.getBoundingClientRect(); return [e.getAttribute('data-key')||e.getAttribute('data-rv')||e.className, Math.round(r.x*10)/10, Math.round(r.y*10)/10, Math.round(r.width*10)/10, Math.round(r.height*10)/10]; })"""


def boxes(pg, sels): return pg.evaluate(BOXES, sels)


def same(a, b, tol=0.6):
    bad = []
    for k in a:
        x, y = a[k], b.get(k)
        if x is None and y is None: continue
        if x is None or y is None or any(abs(p - q) > tol for p, q in zip(x, y)): bad.append((k, x, y))
    return bad


def same_list(a, b, tol=0.6):
    da = {r[0]: r[1:] for r in a}; db = {r[0]: r[1:] for r in b}
    return [(k, da[k], db.get(k)) for k in da if k in db and any(abs(p - q) > tol for p, q in zip(da[k], db[k]))] + [("missing", k) for k in da if k not in db]


class Checks:
    def __init__(self):
        self.R = {}

    def ok(self, name, cond, info=""):
        self.R[name] = bool(cond)
        print(("PASS " if cond else "FAIL ") + name, "" if cond else str(info)[:400])

    def summary(self):
        n = len(self.R); f = [k for k, v in self.R.items() if not v]
        print("\n%d checks, %d failed" % (n, len(f)))
        for k in f: print("  FAILED:", k)
        return 0 if not f else 1
