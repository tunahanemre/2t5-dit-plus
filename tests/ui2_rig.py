"""Shared rig for the UI2 page scripts (tests/ui_no_jumps.py, tests/ui2_shots.py; not collected by pytest).
start(port) boots ONE real server on private data (the card-safety seed: a project, three Cam A offloads with clips, a synced take), with the first-run screen
already seen, and returns a Rig. page(...) opens ONE headless Chromium page (temp profile); close() ends the server, the browser and removes nothing it did not create.
The API fields the UI2 branches wait for (/api/fs/*) are mocked on the page by the caller until feature/ui2-api is merged."""
import json, os, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for

SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
HERE = os.path.dirname(os.path.abspath(__file__))


class Rig:
    def __init__(self, port):
        self.port = port
        os.makedirs(SANDBOX, exist_ok=True)
        self.root = tempfile.mkdtemp(prefix="ui2-", dir=SANDBOX)
        self.py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
        base = dict(os.environ, HOME=self.root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
        subprocess.run([self.py, os.path.join(HERE, "ui_safety_seed.py"), self.root], check=True, env=base, stdout=subprocess.DEVNULL)
        self.vols = tempfile.mkdtemp(prefix="ui2vols-")
        env = dict(base, DIT_STATE_DIR=os.path.join(self.root, "state"), DIT_DATA=os.path.join(self.root, "data"), DIT_VOLUMES=self.vols, DIT_PORT=str(port),
                   DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(self.root, "none.env"))
        quiet_first_run(env["DIT_STATE_DIR"])
        self.srv = subprocess.Popen([self.py, os.path.join(HERE, "..", "server.py")], env=env, stdout=open(os.path.join(self.root, "srv.log"), "w"), stderr=subprocess.STDOUT)
        wait_for(lambda: self.srv.poll() is None and self.call("GET", "/health").get("ok"), 60, what="server")
        self.pw = self.browser = self.ctx = None

    @staticmethod
    def launch_kw():
        """DIT_CLASSIC_SCROLLBARS=1: the browser keeps its ordinary 15 px scrollbar (headless hides it by default). A page whose height crosses the window then gains or
        loses a 15 px bar, which moves everything: the real cause of 'buttons and content jump' on a Mac with a mouse or 'always show scrollbars'."""
        return {"ignore_default_args": ["--hide-scrollbars"], "args": ["--disable-features=OverlayScrollbar"]} if os.environ.get("DIT_CLASSIC_SCROLLBARS") else {}

    def call(self, method, path, body=None):
        r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (self.port, path), method=method, data=json.dumps(body).encode() if body is not None else None,
                                   headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())

    def page(self, width=1440, height=900, theme="dark", mock=None):
        """A new page in the one browser. mock(page) may add page.route handlers before the first load."""
        from playwright.sync_api import sync_playwright
        if self.pw is None:
            self.pw = sync_playwright().start(); self.browser = self.pw.chromium.launch(headless=True, **self.launch_kw())
        ctx = self.browser.new_context(viewport={"width": width, "height": height}, color_scheme=theme, reduced_motion="reduce")
        pg = ctx.new_page(); pg.errs = []; pg.dialogs = []
        pg.on("console", lambda m: m.type == "error" and pg.errs.append(m.text))
        pg.on("pageerror", lambda e: pg.errs.append(str(e)))
        pg.on("dialog", lambda d: (pg.dialogs.append(d.message), d.dismiss()))
        pg.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-theme','%s')}catch(e){}" % theme)
        if mock:
            mock(pg)
        pg.goto("http://127.0.0.1:%d/" % self.port)
        pg.wait_for_selector("body[data-view]", state="attached", timeout=30000)      # the first page is drawn (boot.js)
        pg.wait_for_timeout(900)
        return pg

    def close(self):
        try:
            if self.browser: self.browser.close()
            if self.pw: self.pw.stop()
        finally:
            self.srv.terminate()
            try: self.srv.wait(10)
            except Exception: self.srv.kill()
