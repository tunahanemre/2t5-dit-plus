"""The "Get this Mac ready" screen against the REAL first-run API (feature/first-run-api merged with this branch in a sandbox worktree). Nothing is mocked and NOTHING IS INSTALLED:
the screen only reads this Mac, Re-check and Continue run. One Playwright Chromium, temp profile, closed at the end. Not collected by pytest.
usage: DIT_VENV_PY=<venv with numpy> python3 tests/ui_first_run_real.py [REPO_DIR [SHOT_DIR]]     (REPO_DIR = the worktree whose server.py and ui/ are used; default: the checkout this file is in, which has the first-run API merged since the release line.
SHOT_DIR default: the sandbox, _tmp/ui-first-run-real-shots. No argument is needed any more.)"""
import json, os, subprocess, sys, tempfile, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from helpers import SANDBOX, wait_for
REPO = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.dirname(HERE); shots = sys.argv[2] if len(sys.argv) > 2 else os.path.join(SANDBOX, "_tmp", "ui-first-run-real-shots")
if shots:
    os.makedirs(shots, exist_ok=True)
PORT = int(__import__("os").environ.get("DIT_TEST_PORT", 2579))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uifrr-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0")
subprocess.run([py, os.path.join(REPO, "tests", "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uifrrvols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
srv = subprocess.Popen([py, os.path.join(REPO, "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=60).read().decode())


out = {"ok": False, "browser_instances": 1}
errs, dialogs = [], []
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 90, what="server")
    d = call("GET", "/setup/deps"); out["server_items"] = [(i["id"], i["status"], i["how"]["kind"]) for i in d["items"]]
    out["state_setup_needed"] = call("GET", "/state").get("setup_needed")
    out["gates"] = sorted(k for k, v in call("GET", "/setup/gates")["gates"].items() if v)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        for theme in ("dark", "light"):
            for w, h in ((1440, 1900), (390, 3700)):
                ctx = b.new_context(viewport={"width": w, "height": h}); ctx.add_init_script("try{localStorage.setItem('dit-theme','%s')}catch(e){}" % theme)
                pg = ctx.new_page()
                pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)[:200])); pg.on("dialog", lambda d_: (dialogs.append(d_.message), d_.dismiss()))
                pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab", timeout=30000); pg.wait_for_timeout(1500)
                tag = "%s-%d" % (theme, w)
                if theme == "dark" and w == 1440:
                    first = pg.inner_text("#main h1") == "Get this Mac ready" if d["setup_needed"] else None
                    out["opens_when_setup_needed"] = first if first is not None else True
                    ids = pg.evaluate("[...document.querySelectorAll('.rdy-row')].map(e=>e.dataset.id)")
                    out["every_server_item_has_a_row"] = sorted(ids) == sorted(i["id"] for i in d["items"])
                    out["required_rows_first"] = ids[:4] and all(x in ("python_runtime", "python_parts", "ffmpeg", "removable_volumes") for x in ids[:4])
                    out["each_row_has_an_action_or_is_ok"] = pg.evaluate("[...document.querySelectorAll('.rdy-row')].every(r => r.classList.contains('ok') || r.querySelector('a.btn, button.btn, .rdy-cmd, .rdy-prog'))")
                    out["permissions_never_red"] = pg.evaluate("[...document.querySelectorAll('.rdy-row.perm')].every(r => !r.querySelector('.chip.bad'))")
                    out["no_unsafe_href"] = pg.evaluate("[...document.querySelectorAll('#main a[href]')].every(a=>/^(https?:|x-apple\\.systempreferences:)/.test(a.getAttribute('href')))")
                    out["slate_ai_row_from_server"] = pg.locator("#rdy-slate_ai").count() == 1 and "pick yours" in pg.inner_text("#rdy-slate_ai").lower()
                    pg.click("[data-rdy-check]"); pg.wait_for_selector("#rdy-msg:not([hidden]), .rdy-row", timeout=20000); pg.wait_for_timeout(800)
                    out["recheck_works"] = pg.locator(".rdy-row").count() == len(d["items"])
                if w == 390:
                    out["phone_no_hscroll_%s" % theme] = pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                    out["_overflowing_%s" % theme] = pg.evaluate("[...document.querySelectorAll('body *')].filter(e=>e.getBoundingClientRect().right>innerWidth+1&&e.getBoundingClientRect().width>0).slice(0,8).map(e=>(e.className||e.tagName)+' | '+(e.textContent||'').trim().slice(0,50)+' | '+Math.round(e.getBoundingClientRect().right))"
                                                                  ) if not out["phone_no_hscroll_%s" % theme] else []
                if shots and pg.locator("#main h1", has_text="Get this Mac ready").count():
                    pg.screenshot(path=os.path.join(shots, "10-real-server-first-run-%s.png" % tag))
                ctx.close()
        # Continue (or Continue anyway) writes the marker for this Mac
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}); pg = ctx.new_page(); pg.on("console", lambda m: m.type == "error" and errs.append(m.text))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab", timeout=30000); pg.wait_for_timeout(1200)
        try: pg.wait_for_selector("[data-rdy-go]", timeout=20000)      # the checks take a few seconds on a real Mac before the screen is drawn
        except Exception: pass
        if pg.locator("[data-rdy-go]").count():
            pg.locator("[data-rdy-go]").first.click(); pg.wait_for_timeout(2500)
        d2 = call("GET", "/setup/deps")
        out["done_marks_this_mac"] = d2["first_run"] is False
        out["_debug"] = {"go_buttons": pg.locator("[data-rdy-go]").count(), "first_run": d2["first_run"], "setup_needed": d2["setup_needed"], "h1": pg.inner_text("#main h1") if pg.locator("#main h1").count() else None}
        out["setup_needed_follows_required"] = d2["setup_needed"] == any(i["required"] and i["status"] in ("missing", "broken", "outdated") for i in d2["items"])
        ctx.close()
        out["console_errors"] = errs; out["native_dialogs"] = dialogs
        b.close()
    checks = {k: v for k, v in out.items() if isinstance(v, bool) and k != "ok"}
    out["failed"] = [k for k, v in checks.items() if not v]
    out["ok"] = not out["failed"] and not out["console_errors"] and not out["native_dialogs"]
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
    print(json.dumps(out, indent=1))
    print("root:", root, "vols:", vols)
sys.exit(0 if out["ok"] else 1)
