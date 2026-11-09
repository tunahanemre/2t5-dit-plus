"""Rig for the Clips round 2 page checks: a private DIT server (sandbox port 2710-2719), ONE headless Playwright Chromium with a temp profile, the mock routes of clips2_mock.
Used by tests/ui_clips2.py and tests/clips2_dev.py. Nothing opens on a screen: DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1."""
import json, os, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
import clips2_mock

SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
PORT = int(os.environ.get("CLIPS2_PORT", "2710"))
ICONS = __import__("tempfile").gettempdir() + "/dit-sandbox/_tmp/ui-round2-shots/ui2-clips/_mock"


class Rig:
    def __init__(self, real=False):
        os.makedirs(SANDBOX, exist_ok=True)
        self.real = real
        self.root = tempfile.mkdtemp(prefix="uic2-", dir=SANDBOX)
        self.py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
        base_env = dict(os.environ, HOME=self.root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1", DIT_NLE_APP_DIRS="/Applications" + os.pathsep + "/Volumes/STUDIO-SYS-01/05-APPLICATIONs")
        if real:      # a REAL synced take + a loose WAV in the private data folder: no mock at all (ui_clips2_real.py)
            subprocess.run([self.py, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui_avsync_seed.py"), self.root], check=True, env=base_env, capture_output=True)
        vols = tempfile.mkdtemp(prefix="uic2vols-")
        env = dict(base_env, **({} if real else dict(DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_REPL_TOKEN="t" * 40, DIT_PEER="http://127.0.0.1:9")), DIT_STATE_DIR=os.path.join(self.root, "state"), DIT_DATA=os.path.join(self.root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
                   DIT_TELEGRAM_ENV=os.path.join(self.root, "none.env"))
        quiet_first_run(env["DIT_STATE_DIR"])
        self.srv = subprocess.Popen([self.py, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server.py")], env=env, stdout=open(os.path.join(self.root, "srv.log"), "w"), stderr=subprocess.STDOUT)
        wait_for(lambda: self.srv.poll() is None and self.get("/api/health"), 60, what="server")
        self.mock = clips2_mock.Mock()
        self.errs, self.dialogs = [], []
        self.pw = None

    def get(self, path):
        try:
            return json.loads(urllib.request.urlopen("http://127.0.0.1:%d%s" % (PORT, path), timeout=20).read().decode())
        except Exception:
            return None

    def browser(self):
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        self.b = self.pw.chromium.launch(headless=True)
        return self.b

    def page(self, width=1440, height=900, theme="dark"):
        ctx = self.b.new_context(viewport={"width": width, "height": height}, color_scheme=theme)
        pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and self.errs.append(m.text))
        pg.on("pageerror", lambda e: self.errs.append("pageerror: " + str(e)))
        pg.on("dialog", lambda d: (self.dialogs.append(d.message), d.dismiss()))
        if not self.real:
            self.mock.install(pg, ICONS)
        pg.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-libgrid','1');localStorage.setItem('dit-theme','%s')}catch(e){}" % theme)
        pg.goto("http://127.0.0.1:%d/" % PORT)
        pg.wait_for_selector(".tab", timeout=20000)
        self.boot_done(pg)
        return pg

    def boot_done(self, pg):
        """the app's first show() (boot.js) runs after a few fetches: wait until the first page has painted and stayed, or a click made before it is overwritten by it"""
        import time
        quiet, t0 = 0, time.time()
        while quiet < 4 and time.time() - t0 < 20:
            quiet = quiet + 1 if pg.evaluate("(() => { const m = document.getElementById('main'); return typeof navId !== 'undefined' && navId > 0 && !!m && m.children.length > 0 && !m.querySelector('.skel'); })()") else 0
            time.sleep(0.25)
        time.sleep(0.5)

    def open_clips(self, pg):
        pg.click(".tab[data-v=\"library\"]")
        pg.wait_for_selector(".clr", timeout=15000)

    def close(self):
        try:
            if self.pw:
                self.b.close(); self.pw.stop()
        finally:
            self.srv.terminate()
            try:
                self.srv.wait(15)
            except Exception:
                self.srv.kill()
