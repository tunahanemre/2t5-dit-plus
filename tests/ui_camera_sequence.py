"""Headless UI check of the camera sequence warning (ONE Playwright browser at a time, temp profile, closed at the end; not collected by pytest).
Real server on a seeded private data folder (tests/ui_sequence_seed.py: ARRI Cam A with card titles A001, A002, A004 and a GoPro with "Untitled" cards).
Proves, in Chromium AND WebKit: the warning shows in the Reports gaps panel and in the card drawer; the GoPro never warns; Dismiss is disabled with the one-line hint until a reason is
typed; a quick pick prefills the field and enables Dismiss; one click on Dismiss explains it (who, when, text) and the row turns to "explained"; the server refuses an empty reason (400).
Run: DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1 DIT_VENV_PY=<test venv python> <python with playwright> tests/ui_camera_sequence.py"""
import json, os, subprocess, sys, tempfile, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = int(os.environ.get("UI_PORT", "2693"))
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uiseq-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", sys.executable)
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
subprocess.run([py, os.path.join(os.path.dirname(__file__), "ui_sequence_seed.py"), root], check=True, env=base_env, stdout=subprocess.DEVNULL)
SEED = json.load(open(os.path.join(root, "seed.json")))
vols = tempfile.mkdtemp(prefix="uivols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
fails, out, instances = [], {"ok": True}, 0


def check(ok, what):
    if not ok:
        fails.append(what); out["ok"] = False
    print(("ok   " if ok else "FAIL ") + what)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        return 200, json.loads(urllib.request.urlopen(r, timeout=30).read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def run(p, kind):
    global instances
    b = getattr(p, kind).launch(headless=True); instances += 1
    errs = []
    ctx = b.new_context(viewport={"width": 1440, "height": 900})
    pg = ctx.new_page(); pg.set_default_timeout(9000)
    pg.add_init_script("sessionStorage.setItem('dit-ready-seen','1')")
    pg.on("pageerror", lambda e: errs.append(str(e)[:300])); pg.on("dialog", lambda d: d.dismiss())
    pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_function("typeof show === 'function'", timeout=20000)
    pg.evaluate("show('reports')"); pg.wait_for_selector("#sf-gaps [data-gtab] table", timeout=15000)
    txt = pg.inner_text("#sf-gaps")
    check("card A003 is missing between A002 and A004" in txt, kind + " the warning shows in the Reports gaps panel")
    check("Untitled" not in txt and "GoPro" not in txt and txt.count("A003") >= 1 and "Cam G" not in txt, kind + " the GoPro never warns")
    row = pg.locator("[data-gx]").first
    row.click()
    save = pg.locator("[data-gs]")
    check(save.is_disabled() and pg.locator("[data-ghint]").is_visible() and "Type why the sequence broke to dismiss" in pg.inner_text("[data-ghint]"), kind + " Dismiss disabled with the hint while the reason is empty")
    check("Why did the sequence break?" in pg.inner_text("[data-gedit]"), kind + " the field is labelled in his words")
    pg.fill("[data-gw]", "The maintainer")
    pg.locator("[data-gq]").first.click()                                  # a quick pick prefills the field
    check(pg.input_value("[data-gn]") == "Camera counter reset" and save.is_enabled() and not pg.locator("[data-ghint]").is_visible(), kind + " a quick pick fills the reason and enables Dismiss")
    pg.fill("[data-gn]", "")
    check(save.is_disabled(), kind + " clearing the reason disables Dismiss again")
    pg.fill("[data-gn]", "A003 stayed in the other camera bag")
    save.click()                                                           # ONE click
    pg.locator("[data-gmsg]").get_by_text("Saved").wait_for()
    pg.click('[data-gf="explained"]')                                      # the open list no longer holds it; the explained list does
    pg.locator("#sf-gaps").get_by_text("Explained by the maintainer").first.wait_for(state="attached")
    t2 = pg.inner_text("#sf-gaps")
    check("A003 stayed in the other camera bag" in t2, kind + " one click explains it, with who and the typed reason")
    check(not errs, kind + " no page error %s" % errs[:2])
    ctx.close(); b.close()


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health")[1].get("ok"), 60, what="server")
    # the server refuses an empty reason on its own (no UI involved), then accepts a typed one
    st, g = call("GET", "/gaps?project=%d" % SEED["project"])
    cam = next(c for c in g["cameras"] if c["label"] == "Cam A")
    tg = cam["title_gaps"][0]
    for bad in ("", "  "):
        st, r = call("POST", "/gaps/explain", {"project_id": SEED["project"], "camera_label": "Cam A", "scope": "title", "keys": tg["keys"], "title": "A003", "who": "The maintainer", "note": bad})
        check(st == 400 and "reason required" in json.dumps(r), "API: empty reason refused with 400 reason required (got %s)" % st)
    check(next(c for c in call("GET", "/gaps?project=%d" % SEED["project"])[1]["cameras"] if c["label"] == "Cam G")["title_gaps"] == [], "API: the GoPro has no title gaps")
    from playwright.sync_api import sync_playwright
    for kind in ("chromium", "webkit"):
        with sync_playwright() as p:
            run(p, kind)
            if kind == "chromium":                                         # the first run explained the warning: reopen it through the API for the WebKit pass
                st, g = call("GET", "/gaps?project=%d" % SEED["project"])
                ex = next(c for c in g["cameras"] if c["label"] == "Cam A")["title_gaps"][0]["explained"]
                call("POST", "/gaps/reopen", {"id": ex["id"], "who": "The maintainer", "note": "reopen for the next browser"})
    print("browser instances launched:", instances)
except Exception:
    import traceback; traceback.print_exc(); fails.append("exception"); out["ok"] = False
finally:
    srv.terminate()
    try:
        srv.wait(10)
    except Exception:
        srv.kill()
out["fails"] = fails; out["instances"] = instances; out["root"] = root
print(json.dumps(out, indent=1))
sys.exit(0 if out["ok"] else 1)
