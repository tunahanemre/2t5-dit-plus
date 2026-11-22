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
            pg.evaluate("show('project')"); pg.wait_for_selector("#np", timeout=20000); pg.wait_for_timeout(1200)
            ym = call("GET", "/project/name-check?name=x")["formatted"][:7]
            sfx = "" if BROWSERS == 1 else "-" + eng[:2].upper()          # the first engine uses his exact name, the second one a variant (same server, names are unique)
            TT, RD, RC, HS = "2026-11-TESTTEST" + sfx, "2026-11-REDRAWTEST" + sfx, "2026-11-RACETEST" + sfx, "2026-11-HEADERSW" + sfx
            fresh = not names()

            def setup_try(text):
                pg.fill("#np", text); pg.click('[data-a="newproject"]'); pg.wait_for_timeout(600)

            def overflow():
                return pg.evaluate("[document.documentElement.scrollHeight, document.documentElement.clientHeight, document.body.scrollHeight, document.body.clientHeight]")

            # 0. The maintainer's bug 2: the EMPTY Project tab has nothing to scroll, so no scrollbar (scrollHeight <= clientHeight), and the same on every short tab
            o = overflow(); ok(eng + ": empty Project tab has nothing to scroll", (o[0] <= o[1] and o[2] <= o[3]) if fresh else True, o)      # only the empty (No project) state is short
            for vw in ("offload", "library"):
                pg.evaluate("show('%s')" % vw); pg.wait_for_timeout(900); o = overflow()
                ok(eng + ": %s tab short content, no phantom scroll" % vw, o[0] <= o[1], o)
            pg.evaluate("show('project')"); pg.wait_for_selector("#np"); pg.wait_for_timeout(900)
            # 0b. his exact flow: 2026-11-TESTTEST + Create and use -> created AND selected
            n0 = len(names()); setup_try(TT); pg.wait_for_timeout(1200)
            ok(eng + ": 2026-11-TESTTEST is created and selected", TT in names() and len(names()) == n0 + 1 and call("GET", "/state")["project"]["name"] == TT and "Type a project name" not in pg.inner_text("#toast"), (names(), pg.inner_text("#toast")))
            # 0c. the cause: a redraw of the page between typing and the click must not empty the form
            pg.evaluate("show('project')"); pg.wait_for_selector("#np"); pg.wait_for_timeout(900)
            pg.fill("#np", RD); pg.evaluate("DITProject.view()"); pg.wait_for_timeout(2500)
            ok(eng + ": a redraw keeps the typed name", pg.input_value("#np") == RD, pg.input_value("#np"))
            pg.evaluate("(n)=>{const f=document.getElementById('np');f.value=n;window.__go=DITProject.view();}", RC)
            pg.click('[data-a="newproject"]'); pg.wait_for_timeout(2500)
            ok(eng + ": a redraw racing the click still creates the typed name", RC in names() and "Type a project name" not in pg.inner_text("#toast"), (names(), pg.inner_text("#toast")))
            pg.evaluate("show('project')"); pg.wait_for_selector("#np"); pg.wait_for_timeout(600)
            ok(eng + ": the form is empty again after a create", pg.input_value("#np") == "", pg.input_value("#np"))

            # 1. house style: straight through
            n0 = len(names()); setup_try("%s-ACME-SPOT-%s" % (ym, eng[:2].upper()))
            ok(eng + ": setup house-style name is created at once", len(names()) == n0 + 1 and not pg.query_selector(".pn-ask"))
            pg.evaluate("show('project')"); pg.wait_for_selector("#np")
            # 2. a free lowercase name: one line, two buttons, nothing created yet
            n0 = len(names()); setup_try("my %s film" % eng)
            line = pg.query_selector(".pn-ask")
            ok(eng + ": setup free name shows ONE line", line is not None and len(pg.query_selector_all(".pn-ask")) == 1)
            ok(eng + ": the line offers Use <formatted> and Keep my name", line is not None and pg.query_selector('.pn-ask [data-pn="use"]') and pg.query_selector('.pn-ask [data-pn="keep"]') and "-MY-" in pg.inner_text(".pn-ask"), pg.inner_text(".pn-ask") if line else "")
            ok(eng + ": nothing was created before a button", len(names()) == n0)
            pg.click('.pn-ask [data-pn="use"]'); pg.wait_for_timeout(700)
            ok(eng + ": Use creates the formatted name", len(names()) == n0 + 1 and any(n.startswith(ym) and "-MY-" in n for n in names()), names())
            pg.evaluate("show('project')"); pg.wait_for_selector("#np")
            # 3. Keep my name: exactly as typed
            n0 = len(names()); typed = "my %s own name" % eng
            setup_try(typed); pg.click('.pn-ask [data-pn="keep"]'); pg.wait_for_timeout(700)
            ok(eng + ": Keep my name creates exactly what he typed", typed in names() and len(names()) == n0 + 1, names())
            pg.evaluate("show('project')"); pg.wait_for_selector("#np")
            # 4. an unusable folder name: the reason and ONE fix button
            n0 = len(names()); setup_try("bad/name %s" % eng)
            fix = pg.query_selector_all('.pn-ask [data-pn]')
            ok(eng + ": an unusable name shows the reason and ONE fix button", len(fix) == 1 and "cannot contain" in pg.inner_text(".pn-ask") and len(names()) == n0, pg.inner_text(".pn-ask") if pg.query_selector(".pn-ask") else "")
            pg.click('.pn-ask [data-pn="use"]'); pg.wait_for_timeout(700)
            ok(eng + ": the fix button creates the fixed name", "bad-name %s" % eng in names(), names())
            pg.evaluate("show('project')"); pg.wait_for_selector("#np")
            # 5. empty
            n0 = len(names()); setup_try("")
            ok(eng + ": an empty name only asks for a name", len(names()) == n0 and not pg.query_selector(".pn-ask") and "Type a project name" in pg.inner_text("#toast"))
            # 6. the header switcher's New project... lands on this form
            pg.evaluate("show('offload')"); pg.wait_for_timeout(500)
            pg.click("#proj .pj-caret"); pg.wait_for_selector("[data-pj-new]"); pg.click("[data-pj-new]"); pg.wait_for_selector("#np", timeout=10000)
            ok(eng + ": New project... from the header opens the Project tab form", pg.evaluate("document.body.dataset.view") == "project")
            n0 = len(names()); pg.fill("#np", HS); pg.click('[data-a="newproject"]'); pg.wait_for_timeout(1500)
            ok(eng + ": a name typed in the form the header opened is created", HS in names() and len(names()) == n0 + 1, names())
            pg.click("#proj .pj-go"); pg.wait_for_timeout(600)
            ok(eng + ": the header project name opens the Project tab", pg.evaluate("document.body.dataset.view") == "project")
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
            # 8. no phantom scrollbar at 1920x1080 and at 390 (short tabs): the page is never taller than the window unless the content is
            for (vw, vh) in ((1920, 1080), (390, 800)):
                p2 = br.new_context(viewport={"width": vw, "height": vh}).new_page()
                p2.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}")
                p2.goto("http://127.0.0.1:%d/" % PORT); p2.wait_for_selector("body[data-view]", state="attached", timeout=30000)
                for vw_name in ("offload", "library"):
                    p2.evaluate("show('%s')" % vw_name); p2.wait_for_timeout(900)
                    o = p2.evaluate("[document.documentElement.scrollHeight, document.documentElement.clientHeight]")
                    # PHANTOM scroll = height the page has beyond its content and the bottom bar's reserve (main's padding-bottom). When the content itself is taller than a short phone (the new kit's Offload page is 701 px of
                    # content under the 56 px header at 390 wide), the page scrolls for real: that is not a phantom. extra <= 2 px means every pixel below the window belongs to content or to the reserve.
                    extra = p2.evaluate("() => { const m = document.getElementById('main'); const kids = [...m.children].filter(e => getComputedStyle(e).position !== 'fixed'); const last = Math.max(0, ...kids.map(e => e.getBoundingClientRect().bottom + scrollY)); return Math.round(document.documentElement.scrollHeight - last - parseFloat(getComputedStyle(m).paddingBottom)); }")
                    if o[0] > o[1] and extra <= 2: o = [o[1], o[1]]      # content-driven scroll: not phantom
                    bad = [] if o[0] <= o[1] else p2.evaluate("() => [...document.querySelectorAll('body *')].map(e => ({t: e.tagName + '.' + (typeof e.className === 'string' ? e.className : '') + '#' + e.id, b: Math.round(e.getBoundingClientRect().bottom), pos: getComputedStyle(e).position, pb: getComputedStyle(e).paddingBottom, mb: getComputedStyle(e).marginBottom})).filter(x => x.b > innerHeight && x.pos !== 'fixed').slice(-5)")
                    ok(eng + ": %dx%d %s has no phantom scroll" % (vw, vh, vw_name), o[0] <= o[1], (o, bad))
            br.close()
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
bad = [k for k, v in T.items() if not v]
print("\n%d checks, %d failed, %d browser instance(s) launched one at a time" % (len(T), len(bad), BROWSERS))
sys.exit(1 if bad else 0)
