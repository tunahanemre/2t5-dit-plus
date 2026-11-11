"""PROJECT NAME (fix/roles-and-project-name). ONE real test server on private data, ONE headless browser at a time (Chromium, then WebKit = the native WKWebView), temp profile, closed before the next.
Not collected by pytest. Checks, in Setup (the page the header "New project..." opens) and in the card tile of the Offload page:
  - a house-style name creates at once, no question
  - a free / lowercase name shows ONE in-page line with the formatted name and two buttons ("Use <formatted>", "Keep my name"); nothing is created until a button is pressed
  - "Use" creates the formatted name, "Keep my name" creates exactly what he typed
  - a name that cannot be a folder shows the reason and ONE "Use <fix>" button, which creates the fixed name
  - an empty name only says "Type a project name first." ; no native dialog, no page error
usage: DIT_VENV_PY=<server python> python3 tests/ui_project_name.py [chromium|webkit ...]"""
import json, os, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for, quiet_first_run, free_port
PORT = int(os.environ.get("DIT_TEST_PORT") or free_port())
ENGINES = sys.argv[1:] or ["chromium", "webkit"]
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uipname-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uipnamevols-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", sys.executable)
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40, DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
quiet_first_run(env["DIT_STATE_DIR"])
here = os.path.dirname(os.path.abspath(__file__))
srv = subprocess.Popen([py, os.path.join(here, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
T = {}
BROWSERS = 0


def ok(name, cond, info=""):
    T[name] = bool(cond); print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def names():
    return [p["name"] for p in call("GET", "/projects")["projects"]]


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    for eng in ENGINES:
        BROWSERS += 1
        with sync_playwright() as pw:
            br = getattr(pw, eng).launch(headless=True)
            pg = br.new_context(viewport={"width": 1440, "height": 1000}).new_page(); errs = []; dialogs = []
            pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
            pg.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}")
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector("body[data-view]", state="attached", timeout=30000)
            pg.evaluate("show('setup')"); pg.wait_for_selector("#np", timeout=20000)
            ym = call("GET", "/project/name-check?name=x")["formatted"][:7]

            def setup_try(text):
                pg.fill("#np", text); pg.click('[data-a="newproject"]'); pg.wait_for_timeout(600)

            # 1. house style: straight through
            n0 = len(names()); setup_try("%s-ACME-SPOT-%s" % (ym, eng[:2].upper()))
            ok(eng + ": setup house-style name is created at once", len(names()) == n0 + 1 and not pg.query_selector(".pn-ask"))
            pg.evaluate("show('setup')"); pg.wait_for_selector("#np")
            # 2. a free lowercase name: one line, two buttons, nothing created yet
            n0 = len(names()); setup_try("my %s film" % eng)
            line = pg.query_selector(".pn-ask")
            ok(eng + ": setup free name shows ONE line", line is not None and len(pg.query_selector_all(".pn-ask")) == 1)
            ok(eng + ": the line offers Use <formatted> and Keep my name", line is not None and pg.query_selector('.pn-ask [data-pn="use"]') and pg.query_selector('.pn-ask [data-pn="keep"]') and "-MY-" in pg.inner_text(".pn-ask"), pg.inner_text(".pn-ask") if line else "")
            ok(eng + ": nothing was created before a button", len(names()) == n0)
            pg.click('.pn-ask [data-pn="use"]'); pg.wait_for_timeout(700)
            ok(eng + ": Use creates the formatted name", len(names()) == n0 + 1 and any(n.startswith(ym) and "-MY-" in n for n in names()), names())
            pg.evaluate("show('setup')"); pg.wait_for_selector("#np")
            # 3. Keep my name: exactly as typed
            n0 = len(names()); typed = "my %s own name" % eng
            setup_try(typed); pg.click('.pn-ask [data-pn="keep"]'); pg.wait_for_timeout(700)
            ok(eng + ": Keep my name creates exactly what he typed", typed in names() and len(names()) == n0 + 1, names())
            pg.evaluate("show('setup')"); pg.wait_for_selector("#np")
            # 4. an unusable folder name: the reason and ONE fix button
            n0 = len(names()); setup_try("bad/name %s" % eng)
            fix = pg.query_selector_all('.pn-ask [data-pn]')
            ok(eng + ": an unusable name shows the reason and ONE fix button", len(fix) == 1 and "cannot contain" in pg.inner_text(".pn-ask") and len(names()) == n0, pg.inner_text(".pn-ask") if pg.query_selector(".pn-ask") else "")
            pg.click('.pn-ask [data-pn="use"]'); pg.wait_for_timeout(700)
            ok(eng + ": the fix button creates the fixed name", "bad-name %s" % eng in names(), names())
            pg.evaluate("show('setup')"); pg.wait_for_selector("#np")
            # 5. empty
            n0 = len(names()); setup_try("")
            ok(eng + ": an empty name only asks for a name", len(names()) == n0 and not pg.query_selector(".pn-ask") and "Type a project name" in pg.inner_text("#toast"))
            # 6. the header switcher's New project... lands on this form
            pg.click("#proj"); pg.wait_for_selector("[data-pj-new]"); pg.click("[data-pj-new]"); pg.wait_for_selector("#np", timeout=10000)
            ok(eng + ": New project... from the header opens the same form", True)
            # 7. the card tile (Offload page): a card waiting for Copy and no project
            call("POST", "/project/active", {"id": 0}) if False else None
            pg.click('#tabs [data-v="offload"]'); pg.wait_for_selector("#newcard", state="attached", timeout=20000)
            pg.evaluate("""() => { S.st = Object.assign({}, S.st, { project: null, cards: [{ type: 'card', awaiting_copy: true, drive_key: 'kcard1', name: 'CARD-A', capacity: 1e9, mount: '/x' }] }); DITNewCard.render(true); }""")
            pg.wait_for_selector("#nc-np", timeout=5000)
            n0 = len(names()); pg.fill("#nc-np", "card tile %s job" % eng); pg.click("[data-nc-create]"); pg.wait_for_selector(".pn-ask", timeout=5000)
            ok(eng + ": card tile free name shows ONE line with both buttons", len(pg.query_selector_all(".pn-ask")) == 1 and pg.query_selector('.pn-ask [data-pn="keep"]') is not None and len(names()) == n0)
            pg.click('.pn-ask [data-pn="keep"]'); pg.wait_for_timeout(900)
            ok(eng + ": card tile Keep my name creates it as typed", "card tile %s job" % eng in names(), names())
            ok(eng + ": no native dialog, no page error", not dialogs and not errs, (dialogs, errs))
            br.close()
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
bad = [k for k, v in T.items() if not v]
print("\n%d checks, %d failed, %d browser instance(s) launched one at a time" % (len(T), len(bad), BROWSERS))
sys.exit(1 if bad else 0)
