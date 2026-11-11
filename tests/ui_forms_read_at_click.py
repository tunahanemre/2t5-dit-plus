"""EVERY FORM READS WHAT HE TYPED AT THE CLICK, AND TYPED TEXT SURVIVES A REDRAW (fix/form-read-at-click, 2026-11-11).
Camera name = Cam A and Model = GoPro HERO8 Black typed, "Add camera" said "Type a camera name first, for example Cam A".
Cause (found): the form lives in a card tile / a page that is DRAWN AGAIN by itself (a poll that changed the tile, a tab revalidation, an optimistic paint). A redraw makes NEW, empty fields: the tile
patch (patchCards) and the page paint threw the typed text away (only the New project fields were kept, since 2601585), so the click found an empty #rf-new / #cm-l. The grey placeholder "Cam A" also
looks typed (opacity 1), so an empty name is now the suggestion the field shows. The handlers themselves already read before the await; the lint below keeps it that way for every handler.
Stages, per engine (Chromium, then WebKit = the native app's engine; ONE headless browser at a time, temp profile, closed at the end; never the live servers; not collected by pytest):
  0 lint (static, no browser): no ui/*.js handler reads a form field after an await (tests/lint_form_reads.py) + the lint's own self-test
  1 his exact flow in the Offload card tile (Choose camera -> Camera name + Model): Cam A + GoPro HERO8 Black typed, the tile redrawn, Add camera, the POST delayed and the tile redrawn AGAIN
    while it is in flight: ONE request with both values, the camera exists, no "Type a camera name" toast; an empty name takes the placeholder suggestion
  2 his exact flow in the Project tab Cameras section (same words, same redraws, plus a second show('project')): the camera row appears, the fields are empty afterwards
  3 Shooting days: Add today's day (one day), Details save, Reports defaults save, Rename, New project: each typed, redrawn, kept, then saved/created with exactly the typed values
  4 sweep: every visible text field of every page is filled, the page is drawn again, no field lost its text (names the field that did)
usage: DIT_VENV_PY=<server python> python3 tests/ui_forms_read_at_click.py"""
import json, os, subprocess, sys, tempfile, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from helpers import SANDBOX, wait_for
import lint_form_reads as LINT

PORT = int(os.environ.get("DIT_TEST_PORT", "2611"))
T = {}
BROWSERS = 0


def ok(name, cond, info=""):
    T[name] = bool(cond); print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


# ---------------------------------------------------------------- stage 0: lint
ok("lint self-test: catches a read after an await, ignores the good shapes", all(LINT.self_test()), LINT.self_test())
viol = LINT.scan_files(sorted(__import__("glob").glob(os.path.join(HERE, "..", "ui", "*.js"))))
ok("lint: no ui/*.js handler reads a form field after an await", not viol, "\n".join("%s:%d %s" % v for v in viol))

os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uifrc-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uifrcvols-")
py = os.environ.get("DIT_VENV_PY", sys.executable)
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40, DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
srv = subprocess.Popen([py, os.path.join(HERE, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) 2T5-DIT-Plus/1.0"


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())
    except urllib.error.HTTPError as e:
        return {"_status": e.code, **json.loads(e.read().decode() or "{}")}


def cams(pid):
    return call("GET", "/project/%d" % pid)["cameras"]


# fetch wrapper: a POST to /api/camera takes 700 ms, so a redraw can land while it is in flight; every camera POST body is recorded
SLOW = """() => { if (window.__slow) return; window.__slow = true; window.__posts = []; const f = window.fetch.bind(window);
  window.fetch = (u, o) => { const url = String(u && u.url || u); if (o && /post/i.test(o.method || '') && /\\/api\\/camera$/.test(url)) { window.__posts.push(String(o.body)); return new Promise((res) => setTimeout(res, 700)).then(() => f(u, o)); } return f(u, o); }; }"""
FAKE_CARD = """async (pid) => { window.poll = async () => {}; S.proj = await api('/project/' + pid);
  S.st = Object.assign({}, S.st, { project: Object.assign({}, S.st.project, { id: pid }), cards: [{ type: 'card', key: 'kjob7', job_id: 7, state: 'attention', can_resolve: true, name: 'A001', label: 'Needs a camera', reason: 'x', capacity: 1e9, files: 3, bytes: 3e6 }] });
  S.form = { key: 'kjob7' }; S.sig.clear(); patchCards(S.st.cards); }"""
REDRAW_TILE = "() => { S.sig.clear(); patchCards(S.st.cards); }"


def toasts(pg):
    return pg.evaluate("[...document.querySelectorAll('#toast, .toast, [role=status]')].map(x => x.textContent).join(' | ')")


def run_engine(p, eng):
    global BROWSERS
    BROWSERS += 1
    tag = eng + ": "; sfx = "-" + eng.upper()
    b = getattr(p, eng).launch(headless=True)
    try:
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}, user_agent=UA); pg = ctx.new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
        pg.on("dialog", lambda d: d.dismiss())
        def state_route(r):                                                        # first-run screen off; a POST or an empty answer goes through untouched
            try:
                if r.request.method != "GET": return r.continue_()
                resp = r.fetch(); j = resp.json(); j.update(setup_needed=False); r.fulfill(response=resp, json=j)
            except Exception:
                try: r.continue_()
                except Exception: pass
        pg.route("**/api/state", state_route)
        pg.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-sse','0')}catch(e){}")
        # two projects: P0 has no camera (the tile flow), P1 is for the Project tab flow
        p0 = call("POST", "/project", {"name": "2026-11-FRC-TILE" + sfx, "client": "", "daily_gb": 200}); p0 = p0.get("id") or p0["project"]["id"]
        call("POST", "/project/active", {"id": p0})
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.wait_for_timeout(1200)

        # ---------------- 1. the Offload card tile
        pg.evaluate("show('offload')"); pg.wait_for_selector("#grid", state="attached", timeout=15000)
        pg.evaluate(SLOW); pg.evaluate(FAKE_CARD, p0); pg.wait_for_selector("#rf-new", timeout=8000)
        ph = pg.get_attribute("#rf-new", "placeholder")
        pg.click("#rf-new"); pg.keyboard.type("Cam A", delay=30); pg.click("#rf-newm"); pg.keyboard.type("GoPro HERO8 Black", delay=20); pg.keyboard.press("Escape")
        pg.evaluate(REDRAW_TILE); pg.wait_for_timeout(200)
        ok(tag + "tile: Cam A + GoPro HERO8 Black survive a redraw of the tile", pg.input_value("#rf-new") == "Cam A" and pg.input_value("#rf-newm") == "GoPro HERO8 Black", (pg.input_value("#rf-new"), pg.input_value("#rf-newm")))
        pg.click("[data-a=rfaddcam]"); pg.wait_for_timeout(250); pg.evaluate(REDRAW_TILE)                  # a redraw while the POST is in flight
        wait_for(lambda: len(cams(p0)) == 1, 15, what="tile camera")
        pg.wait_for_timeout(500)
        c = cams(p0)
        body = json.loads(pg.evaluate("__posts")[0]) if pg.evaluate("__posts.length") else {}
        ok(tag + "tile: Add camera sends ONE request with Cam A + GoPro HERO8 Black, in the click", pg.evaluate("__posts.length") == 1 and body.get("label") == "Cam A" and "HERO8" in (body.get("model") or ""), (pg.evaluate("__posts"), c))
        ok(tag + "tile: the camera exists once, named Cam A, model GoPro HERO8 Black", len(c) == 1 and c[0]["label"] == "Cam A" and "HERO8" in (c[0].get("model") or ""), c)
        ok(tag + "tile: no 'Type a camera name first' toast", "Type a camera name" not in toasts(pg), toasts(pg))
        # empty name: the placeholder suggestion is used (the grey text looks typed)
        p1 = call("POST", "/project", {"name": "2026-11-FRC-TILE2" + sfx, "client": "", "daily_gb": 200}); p1 = p1.get("id") or p1["project"]["id"]
        call("POST", "/project/active", {"id": p1}); pg.evaluate(FAKE_CARD, p1); pg.wait_for_selector("#rf-new", timeout=8000)
        ph = pg.get_attribute("#rf-new", "placeholder"); pg.click("#rf-newm"); pg.keyboard.type("Sony FX3", delay=20); pg.keyboard.press("Escape")
        pg.evaluate(REDRAW_TILE); pg.click("[data-a=rfaddcam]")
        wait_for(lambda: len(cams(p1)) == 1, 15, what="placeholder camera")
        ok(tag + "tile: an empty name takes the suggestion shown in the field (%s)" % ph, cams(p1)[0]["label"] == ph and "Type a camera name" not in toasts(pg), (ph, cams(p1)))
        pg.evaluate("S.form = null; S.sig.clear(); patchCards([])")

        # ---------------- 2. the Project tab (same words, same redraws)
        pid = call("POST", "/project", {"name": "2026-11-FRC-TAB" + sfx, "client": "", "daily_gb": 200}); pid = pid.get("id") or pid["project"]["id"]
        call("POST", "/project/active", {"id": pid}); pg.reload(); pg.wait_for_selector(".tab"); pg.wait_for_timeout(1000)
        pg.evaluate("show('project')"); pg.wait_for_selector("#cm-l", timeout=20000); pg.wait_for_timeout(1200); pg.evaluate(SLOW)
        pg.click("#cm-l"); pg.keyboard.type("Cam A", delay=30); pg.click("#cm-mp"); pg.keyboard.type("GoPro HERO8 Black", delay=20); pg.keyboard.press("Escape")
        pg.evaluate("show('project')"); pg.wait_for_selector("#cm-l", timeout=20000); pg.wait_for_timeout(1200)
        ok(tag + "Project tab: typed camera fields survive show('project')", pg.input_value("#cm-l") == "Cam A" and pg.input_value("#cm-mp") == "GoPro HERO8 Black", (pg.input_value("#cm-l"), pg.input_value("#cm-mp")))
        pg.evaluate("DITProject.view()"); pg.wait_for_timeout(1500)
        ok(tag + "Project tab: ...and a direct redraw of the page", pg.input_value("#cm-l") == "Cam A" and pg.input_value("#cm-mp") == "GoPro HERO8 Black", (pg.input_value("#cm-l"), pg.input_value("#cm-mp")))
        pg.click("[data-a=addcam]"); pg.wait_for_timeout(200); pg.evaluate("show('project')")                # redraw racing the click
        wait_for(lambda: len(cams(pid)) == 1, 15, what="tab camera"); pg.wait_for_selector("#main td:has-text('Cam A')", timeout=15000); pg.wait_for_timeout(800)
        c = cams(pid); body = json.loads(pg.evaluate("__posts")[0]) if pg.evaluate("__posts.length") else {}
        ok(tag + "Project tab: ONE request with Cam A + GoPro HERO8 Black; the camera appears in the table", pg.evaluate("__posts.length") == 1 and body.get("label") == "Cam A" and "HERO8" in (body.get("model") or "") and len(c) == 1 and "HERO8" in (c[0].get("model") or ""), (pg.evaluate("__posts"), c))
        ok(tag + "Project tab: the camera fields are empty again, no 'Type a camera name' toast", pg.input_value("#cm-l") == "" and pg.input_value("#cm-mp") == "" and "Type a camera name" not in toasts(pg), (pg.input_value("#cm-l"), pg.input_value("#cm-mp"), toasts(pg)))
        ph = pg.get_attribute("#cm-l", "placeholder"); pg.click("#cm-mp"); pg.keyboard.type("Sony FX3", delay=20); pg.keyboard.press("Escape"); pg.click("[data-a=addcam]")
        wait_for(lambda: len(cams(pid)) == 2, 15, what="second camera")
        ok(tag + "Project tab: an empty name takes the suggestion (%s)" % ph, ph in [x["label"] for x in cams(pid)], (ph, cams(pid)))

        # ---------------- 3. shooting day, details, report defaults, rename, new project: typed -> redraw -> kept -> saved exactly
        pg.wait_for_selector("[data-a=addday]", timeout=15000); pg.click("[data-a=addday]")
        wait_for(lambda: len(call("GET", "/project/%d" % pid)["days"]) == 1, 15, what="day"); pg.wait_for_selector("#main .chip:has-text('D01')", timeout=15000)
        ok(tag + "Shooting days: Add today's day makes ONE day", len(call("GET", "/project/%d" % pid)["days"]) == 1)
        pg.fill("#pe-company", "Moto Films"); pg.fill("#pe-dit", "Sam Operator"); pg.fill("#pe-notes", "Night shoot")
        pg.fill("#rd-contact", "user@example.com"); pg.fill("#pj-rn", "2026-11-FRC-RENAMED" + sfx)
        pg.fill("#np", "2026-11-FRC-NEW" + sfx); pg.fill("#npc", "Client X"); pg.fill("#npg", "350")
        pg.evaluate("show('project')"); pg.wait_for_selector("#rd-contact", timeout=20000); pg.wait_for_timeout(1500)
        got = {k: pg.input_value(k) for k in ("#pe-company", "#pe-dit", "#pe-notes", "#rd-contact", "#pj-rn", "#np", "#npc", "#npg")}
        want = {"#pe-company": "Moto Films", "#pe-dit": "Sam Operator", "#pe-notes": "Night shoot", "#rd-contact": "user@example.com", "#pj-rn": "2026-11-FRC-RENAMED" + sfx, "#np": "2026-11-FRC-NEW" + sfx, "#npc": "Client X", "#npg": "350"}
        ok(tag + "Details, Reports defaults, Rename and New project: every typed value survives a redraw", got == want, {k: (got[k], want[k]) for k in got if got[k] != want[k]})
        pg.click("[data-pd-save]"); pg.locator("[data-pd-msg]").filter(has_text="Saved").wait_for(timeout=15000)
        d = call("GET", "/project/%d" % pid)["details"]
        ok(tag + "Details: Save stores exactly what was typed", d.get("company") == "Moto Films" and d.get("dit") == "Sam Operator" and d.get("notes") == "Night shoot", d)
        pg.click("#rd-save"); pg.locator("#rd-msg").filter(has_text="Saved").wait_for(timeout=15000)
        ok(tag + "Reports defaults: Save stores the typed contact", call("GET", "/project/%d/report-defaults" % pid)["defaults"]["contact"] == "user@example.com")
        pg.click("[data-a=newproject]"); wait_for(lambda: any(x["name"] == "2026-11-FRC-NEW" + sfx for x in call("GET", "/projects")["projects"]), 20, what="new project")
        newp = [x for x in call("GET", "/projects")["projects"] if x["name"] == "2026-11-FRC-NEW" + sfx][0]
        ok(tag + "New project: created with the typed client and GB per day", newp.get("client") == "Client X" and float(newp.get("daily_gb") or 0) == 350, newp)
        call("POST", "/project/active", {"id": pid}); pg.evaluate("show('project')"); pg.wait_for_selector("#pj-rn", timeout=20000); pg.wait_for_timeout(1000)
        pg.fill("#pj-rn", "2026-11-FRC-RENAMED" + sfx); pg.evaluate("show('project')"); pg.wait_for_selector("#pj-rn", timeout=20000); pg.wait_for_timeout(1200)
        pg.click("#pj-rngo"); wait_for(lambda: call("GET", "/project/%d" % pid)["project"]["name"] == "2026-11-FRC-RENAMED" + sfx if "project" in call("GET", "/project/%d" % pid) else any(x["name"] == "2026-11-FRC-RENAMED" + sfx for x in call("GET", "/projects")["projects"]), 20, what="rename")
        ok(tag + "Rename: the typed name is the new name", any(x["id"] == pid and x["name"] == "2026-11-FRC-RENAMED" + sfx for x in call("GET", "/projects")["projects"]))

        # ---------------- 4. sweep: every text field of every page keeps its text across a redraw of that page
        lost = []
        for view in ("offload", "project", "drives", "sync", "setup", "reports", "alerts", "system", "library"):
            if not pg.evaluate("typeof VIEWS !== 'undefined' && !!VIEWS['%s']" % view): continue
            pg.evaluate("show('%s')" % view); pg.wait_for_timeout(1800)
            ids = pg.evaluate("""() => { const out = []; let n = 0; for (const f of document.querySelectorAll('#main input, #main textarea')) {
              if (!f.id || f.disabled || f.readOnly || !/^(text|search|number|email|url|tel|password|)$/.test(f.type) || f.offsetParent === null || f.closest('[hidden]')) continue;
              f.value = f.type === 'number' ? '7' : 'kz-' + (n++) + '-' + f.id.slice(0, 6); f.dispatchEvent(new Event('input', { bubbles: true })); out.push([f.id, f.value]); } return out; }""")
            if not ids: continue
            pg.evaluate("show('%s')" % view); pg.wait_for_timeout(2200)
            after = pg.evaluate("(ids) => ids.map(([id, v]) => [id, v, (document.getElementById(id) || {}).value])", ids)
            bad = [(view, i, v, a) for i, v, a in after if a != v and a is not None]
            lost += bad
            print("   sweep %-8s %d field(s) %s" % (view, len(ids), "ok" if not bad else "LOST " + str(bad)))
        ok(tag + "sweep: no text field of any page lost its text when the page was drawn again", not lost, lost)
        ok(tag + "no page error", not errs, errs)
    finally:
        b.close()


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    for eng in ("chromium", "webkit"):
        with sync_playwright() as p:
            run_engine(p, eng)
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
bad = [k for k, v in T.items() if not v]
print("\n%d checks, %d failed, %d browser instance(s) launched one at a time (headless, temp profile)" % (len(T), len(bad), BROWSERS))
sys.exit(1 if bad else 0)
