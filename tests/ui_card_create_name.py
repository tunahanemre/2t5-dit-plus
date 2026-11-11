"""CARD TILE create-project regression (fix/project-create-name, 2026-11-11; in the card tile with 2026-11-TESTTEST typed, "again?").
REAL server on private data + REAL disk images (hdiutil -nobrowse): one camera card and two backup drives, NO project, so the Offload page shows the waiting card tile (cardsetup.js).
Chromium, then WebKit (the native app is a WKWebView), ONE headless browser at a time, temp profile, closed at the end; not collected by pytest. Never touches the live servers.
Cause found: Enter in the field and the Create and use click (or a double click) are two gestures for ONE create. The first one made the project and emptied the form, the second one then found
an empty field and wrote "Type a project name first" under a project that WAS created (the Offload new-card panel had the same shape and also lost its text on every redraw).
Checks, per engine, with the exact name 2026-11-TESTTEST typed with real key presses:
  1 type + Create and use: ONE request to create, project created and selected, no red box
  2 type + Enter, then Create and use: ONE create, no red box (the echo of the same gesture is not "no name")
  3 type + double click: ONE create, no red box
  4 an empty field + Create and use still says "Type a project name first"; typing clears that message at once
  5 the "Use <formatted>" button of a free name creates in the tile it belongs to
  6 the Offload "Card ready" panel (newcard.js): the same name, typed, then a redraw, then a double click: ONE create, text kept across the redraw
usage: DIT_VENV_PY=<server python> python3 tests/ui_card_create_name.py"""
import json, os, socket, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, Imgs, fill_sony_card, quiet_first_run, wait_for

HERE = os.path.dirname(os.path.abspath(__file__))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
with socket.socket() as _k:
    _k.bind(("127.0.0.1", 0)); PORT = _k.getsockname()[1]
T = {}
BROWSERS = 0


def ok(name, cond, info=""):
    T[name] = bool(cond); print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())
    except urllib.error.HTTPError as e:
        return {"_status": e.code, **json.loads(e.read().decode() or "{}")}


def names():
    return [p["name"] for p in call("GET", "/projects").get("projects", [])]


os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uicc-", dir=SANDBOX)
imgs = Imgs(os.path.join(root, "img"))
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1", DIT_ROLE="primary", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"),
           DIT_VOLUMES=imgs.vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = None
try:
    srv = subprocess.Popen([py, os.path.join(HERE, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    for n in ["STUDIO-VAULT-A", "STUDIO-ARCHIVE-A"]:
        imgs.make(n, 96, "Journaled HFS+"); mp = imgs.attach(n); time.sleep(0.3)
        wait_for(lambda: not call("POST", "/drive/prepare", {"mount": mp}).get("error"), 30, what="drive %s prepared" % n)
    imgs.make("Untitled", 64, "ExFAT"); imgs.prefill("Untitled", lambda mp: fill_sony_card(mp, "4201234", 3, 300, 1)); imgs.attach("Untitled")
    AUDIT = os.path.join(root, "data", "logs", "audit.jsonl")
    wait_for(lambda: "remount_readonly" in open(AUDIT).read() and "no_project" in json.dumps(call("GET", "/alerts")), 40, what="the card is parked for a project")
    time.sleep(1)
    from playwright.sync_api import sync_playwright
    for eng in ("chromium", "webkit"):
        BROWSERS += 1
        with sync_playwright() as p:
            br = getattr(p, eng).launch(headless=True)
            pg = br.new_context(viewport={"width": 1280, "height": 900}).new_page(); errs = []; reqs = []
            pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
            pg.on("request", lambda r: r.method == "POST" and r.url.endswith("/api/project") and reqs.append(r.post_data))
            pg.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}")
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector("body[data-view]", state="attached", timeout=30000)
            pg.evaluate("show('offload')"); pg.wait_for_selector("[data-cs]", timeout=40000); pg.wait_for_timeout(1500)
            sfx = "" if eng == "chromium" else "-WK"
            err_box = lambda: pg.locator("[data-cs-err], .pn-ask").all_inner_texts()
            tag = eng + ": "

            def type_name(t):
                pg.click("[data-cs-np]"); pg.keyboard.press("ControlOrMeta+A"); pg.keyboard.press("Backspace"); pg.keyboard.type(t, delay=40)

            # 1 plain type + click, his exact name
            n0, r0 = len(names()), len(reqs); nm = "2026-11-TESTTEST" + sfx
            type_name(nm); pg.click("[data-cs-create]"); pg.wait_for_timeout(2500)
            ok(tag + "typed 2026-11-TESTTEST + Create and use: created once, selected, no red box", names().count(nm) == 1 and len(reqs) == r0 + 1 and call("GET", "/state")["project"]["name"] == nm and not err_box(), (names(), len(reqs) - r0, err_box()))
            # 2 Enter then click
            n0, r0 = len(names()), len(reqs); nm = "2026-11-ENTERTEST" + sfx
            type_name(nm); pg.keyboard.press("Enter"); pg.wait_for_timeout(100); pg.click("[data-cs-create]"); pg.wait_for_timeout(2500)
            ok(tag + "Enter then click is ONE create and no red box", names().count(nm) == 1 and len(reqs) == r0 + 1 and not err_box(), (names(), len(reqs) - r0, err_box()))
            # 3 double click
            n0, r0 = len(names()), len(reqs); nm = "2026-11-DOUBLETEST" + sfx
            type_name(nm); pg.dblclick("[data-cs-create]"); pg.wait_for_timeout(2500)
            ok(tag + "a double click is ONE create and no red box", names().count(nm) == 1 and len(reqs) == r0 + 1 and not err_box(), (names(), len(reqs) - r0, err_box()))
            # 4 empty field: the message, and typing clears it
            pg.wait_for_timeout(5200)
            pg.click("[data-cs-np]"); pg.keyboard.press("ControlOrMeta+A"); pg.keyboard.press("Backspace")
            pg.click("[data-cs-create]"); pg.wait_for_timeout(600)
            ok(tag + "an empty field says Type a project name first", any("Type a project name first" in t for t in err_box()), err_box())
            pg.click("[data-cs-np]"); pg.keyboard.type("x", delay=30); pg.wait_for_timeout(200)
            ok(tag + "typing clears that message", not pg.locator("[data-cs-err]").count(), err_box())
            # 5 free name: Keep my name creates it in the tile
            n0 = len(names()); nm = "my tile film " + eng
            type_name(nm); pg.click("[data-cs-create]"); pg.wait_for_selector(".pn-ask [data-pn=keep]", timeout=8000)
            pg.click(".pn-ask [data-pn=keep]"); pg.wait_for_timeout(2000)
            ok(tag + "Keep my name creates exactly what he typed, in the tile", nm in names() and len(names()) == n0 + 1, names())
            ok(tag + "no page error", not errs, errs)
            # 6 the Offload Card ready panel (newcard.js), same shape: a state with no project and a card that is awaiting copy
            call("POST", "/project/active", {"id": 0}) if False else None
            pg.evaluate("""() => { window.poll = async () => {}; S.st = Object.assign({}, S.st, { project: null, cards: [{ type: 'card', awaiting_copy: true, drive_key: 'kcard1', name: 'CARD-A', capacity: 1e9, mount: '/x' }] }); DITNewCard.render(true); }""")
            pg.wait_for_selector("#nc-np", timeout=5000)
            nm = "2026-11-PANELTEST" + sfx; r0 = len(reqs)
            pg.click("#nc-np"); pg.keyboard.type(nm, delay=40)
            pg.evaluate("DITNewCard.render(true)"); pg.wait_for_timeout(300)
            ok(tag + "panel: the typed name survives a redraw", pg.input_value("#nc-np") == nm, pg.input_value("#nc-np"))
            pg.dblclick("[data-nc-create]"); pg.wait_for_timeout(2500)
            ok(tag + "panel: double click on Create and use is ONE create", names().count(nm) == 1 and len(reqs) == r0 + 1 and "Type a project name" not in pg.inner_text("#newcard"), (names(), len(reqs) - r0))
            br.close()
finally:
    if srv:
        srv.terminate()
        try: srv.wait(10)
        except Exception: srv.kill()
    try: imgs.cleanup()
    except Exception as e: print("cleanup:", e)
bad = [k for k, v in T.items() if not v]
print("\n%d checks, %d failed, %d browser instance(s) launched one at a time" % (len(T), len(bad), BROWSERS))
sys.exit(1 if bad else 0)
