"""Headless UI check for feat/project-tab (ONE browser at a time: Playwright Chromium first, then WebKit, each with a temp profile and closed before the next; not collected by pytest).
The REAL server runs on a private data folder; only the "first run" screen is switched off in the page. No real drive or card, nothing opens on a screen.
Checks, at 1440 and at 390:
  * the rail has a Project tab right after Offload; on a phone it is on the bottom bar
  * Project tab: no project yet -> "No project"; a name that is not in the studio style is accepted, the formatted version is offered ("Use it"); Create and use makes it current
  * every section is there and editable with no modal: Details (saved, read back from the API), Cameras (add one), Shooting days (add), Backup drives (Copy A / Copy B chooser), Destination folders,
    Objects, Reports defaults (saved, read back), Rename (the name changes), the Deleted list with Restore after Delete
  * a second project is picked from the picker (it becomes current); the header project name opens the Project tab, the arrow still opens the switcher menu
  * Settings > Setup no longer holds project setup (no New project row, Shooting days, Backup drives, Cameras, Details) and shows the one-line link to the Project tab
  * sections collapse, nothing jumps when one is opened, no horizontal scroll, no native dialog, no console error
usage: DIT_VENV_PY=<server python> python3 tests/ui_project_tab.py [SHOT_DIR]"""
import json, os, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = int(os.environ.get("DIT_TEST_PORT", "2597"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uipt-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uiptvols-")
py = os.environ.get("DIT_VENV_PY", sys.executable)
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40, DIT_NO_GUI_OPEN="1")
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) 2T5-DIT-Plus/1.0"


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def projects():
    return call("GET", "/projects")["projects"]


def run_engine(p, name, width, first, errs, dialogs):
    """One browser, one context; returns nothing, asserts."""
    b = getattr(p, name).launch(headless=True)
    try:
        ctx = b.new_context(viewport={"width": width, "height": 1000}, user_agent=UA)
        pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and "ERR_FAILED" not in m.text and "Failed to load resource" not in m.text and errs.append(name + ": " + m.text))
        pg.on("pageerror", lambda e: errs.append(name + ": " + str(getattr(e, "stack", e))[:300]))
        pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.route("**/api/state", lambda r: (lambda j: (j.update(setup_needed=False), r.fulfill(json=j)))(r.fetch().json()))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.wait_for_timeout(1500)
        tag = "%s-%d" % (name, width)
        # ---- the rail: Project is right after Offload
        tabs = pg.evaluate("[...document.querySelectorAll('#tabs .tab')].map(t=>t.dataset.v)")
        assert tabs[:2] == ["offload", "project"], tabs
        if width < 600:
            vis = pg.evaluate("(()=>{const t=document.querySelector('#tabs .tab[data-v=project]');const r=t.getBoundingClientRect();return r.width>0&&r.bottom>innerHeight-120})()")
            assert vis, "the Project tab sits on the phone bottom bar"
        pg.evaluate("show('project')"); pg.wait_for_selector("#pj-top", timeout=15000); pg.wait_for_timeout(1500)
        if first:
            assert pg.inner_text("#pj-cur").strip() == "No project"
            assert pg.locator("#pj-sec-none, #pj-details").count() == 0, "no project: no per-project sections"
        # ---- create: any name is accepted, the formatted version is offered
        nm = "my %s test %d" % (name, width)
        pg.fill("#np", nm); pg.click("[data-a=newproject]"); pg.locator(".pn-ask [data-pn=use]").wait_for(timeout=10000)
        sug = pg.locator(".pn-ask [data-pn=use]").get_attribute("data-v")
        assert sug and sug != nm and sug[:4].isdigit() and sug == sug.upper(), sug
        pg.click(".pn-ask [data-pn=keep]"); pg.wait_for_selector("#pj-details", timeout=15000); pg.wait_for_timeout(600)       # he keeps his own name: accepted as typed
        assert pg.inner_text("#pj-cur").strip() == nm, pg.inner_text("#pj-cur")
        pid = [r for r in projects() if r["name"] == nm][0]["id"]
        assert not pg.locator(".dlg-bg:visible, [role=dialog]:visible").count(), "no modal"
        # ---- every section is on the page
        heads = [h.strip() for h in pg.evaluate("[...document.querySelectorAll('#main h2.sec')].map(h=>h.textContent)")]
        for want in ("Project", "New project", "Details", "Cameras", "Shooting days", "Backup drives", "folders", "Objects", "Reports defaults", "Rename and delete"):
            assert any(h.endswith(want) or want in h for h in heads), (want, heads)
        # ---- Details
        vals = {"company": "Moto Films", "producer": "Ayse Producer", "director": "Deniz Director", "dop": "Cem DOP", "dit": "Sam Operator", "first_ac": "Ali AC", "location": "Istanbul"}
        for k, v in vals.items():
            pg.fill("#pe-" + k, v)
        pg.fill("#pe-notes", "Night shoot")
        pg.click("[data-pd-save]"); pg.locator("[data-pd-msg]").filter(has_text="Saved").wait_for(timeout=15000)
        got = call("GET", "/project/%d" % pid)["details"]
        assert all(got[k] == v for k, v in vals.items()) and got["notes"] == "Night shoot", got
        # ---- Cameras (name + typed model, stored as typed)
        pg.fill("#cm-l", "Cam A"); pg.fill("#cm-mp", "Test Model 9"); pg.click("[data-a=addcam]")
        wait_for(lambda: any(c["label"] == "Cam A" for c in call("GET", "/project/%d" % pid)["cameras"]), 15, what="camera")
        pg.wait_for_selector("#main td:has-text('Cam A')", timeout=15000)
        # ---- Shooting days
        pg.click("[data-a=addday]"); wait_for(lambda: len(call("GET", "/project/%d" % pid)["days"]) == 1, 15, what="day")
        pg.wait_for_selector("#main .chip:has-text('D01')", timeout=15000)
        # ---- Backup drives chooser (no drive known on the test Mac: the chooser still renders its two boxes)
        assert pg.locator("#pj-drives [data-ch-role=A]").count() == 1 and pg.locator("#pj-drives [data-ch-role=B]").count() == 1
        # ---- Destination folders, Objects present
        assert pg.locator("#fo-sum, #r-wiz").count() >= 1, "destination folders section"
        pg.wait_for_selector("#pj-objects, #loc-trade", timeout=15000)
        # ---- Reports defaults
        pg.wait_for_selector("#rd-preset", timeout=15000)
        pg.fill("#rd-contact", "user@example.com"); pg.click("#rd-save"); pg.locator("#rd-msg").filter(has_text="Saved").wait_for(timeout=15000)
        assert call("GET", "/project/%d/report-defaults" % pid)["defaults"]["contact"] == "user@example.com"
        # ---- sections collapse and expand without moving the section above
        h = pg.locator("#main h2.sec").filter(has_text="Shooting days").first
        top0 = pg.evaluate("document.querySelector('#pj-top').getBoundingClientRect().top + scrollY")
        h.click(); pg.wait_for_timeout(250); h.click(); pg.wait_for_timeout(250)
        assert pg.evaluate("document.querySelector('#pj-top').getBoundingClientRect().top + scrollY") == top0, "collapsing a section moved the top"
        # ---- Rename
        new_nm = nm + " renamed"
        pg.fill("#pj-rn", new_nm); pg.click("#pj-rngo"); wait_for(lambda: any(r["name"] == new_nm for r in projects()), 15, what="rename")
        wait_for(lambda: pg.inner_text('#pj-cur').strip() == new_nm, 15, what='renamed name shown')
        # ---- a second project, switch with the picker, switch back
        pg.fill("#np", "second %s %d" % (name, width)); pg.click("[data-a=newproject]"); pg.click(".pn-ask [data-pn=keep]")
        wait_for(lambda: 'second' in pg.inner_text('#pj-cur'), 15, what='second project current'); pg.wait_for_selector('#pj-pick', timeout=15000)
        pg.select_option('#pj-pick', str(pid)); wait_for(lambda: pg.inner_text('#pj-cur').strip() == new_nm, 15, what='picked project current')
        # ---- header: the name opens the Project tab, the arrow the switcher
        pg.evaluate("show('offload')"); pg.wait_for_timeout(500)
        pg.click("#proj .pj-go"); pg.wait_for_selector("#pj-top", timeout=15000)
        assert pg.evaluate("S.view") == "project"
        pg.evaluate("show('offload')"); pg.wait_for_timeout(300)
        pg.click("#proj .pj-caret"); pg.wait_for_selector("#pjmenu", timeout=5000); pg.keyboard.press("Escape")
        pg.evaluate("show('project')"); pg.wait_for_selector("#pj-top", timeout=15000)
        # ---- Delete, then Restore from the Deleted list
        pg.click("#pj-ren [data-a=delproject]"); wait_for(lambda: all(r["name"] != new_nm for r in projects()), 15, what="delete")
        pg.wait_for_selector("[data-a=undoproject]", timeout=15000)
        pg.click("[data-a=undoproject]"); wait_for(lambda: any(r["name"] == new_nm for r in projects()), 15, what="restore")
        # ---- Settings keeps only app-wide settings
        pg.wait_for_timeout(1500); pg.evaluate("show('setup')")
        try:
            pg.wait_for_selector("#pj-moved", timeout=15000)
        except Exception:
            raise AssertionError("Settings did not draw: " + pg.inner_text("#main")[:300])
        pg.wait_for_selector("#pj-moved", timeout=1000); pg.wait_for_timeout(500)
        st = pg.inner_text("#main")
        for gone in ("Shooting days", "Backup drives", "New project name", "Production company", "Deleted (can be restored)"):
            assert gone not in st, "Settings still holds: " + gone
        assert pg.locator("#np, #pj-details, #cm-l, #as-d").count() == 0
        pg.click("#pj-moved [data-go=project]"); pg.wait_for_selector("#pj-top", timeout=15000)
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "no horizontal scroll"
        if shots:
            pg.screenshot(path=os.path.join(shots, "project-%s.png" % tag), full_page=True)
        ctx.close()
    finally:
        b.close()


out = {"ok": False, "browser_instances": 0}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    errs, dialogs = [], []
    first = True
    with sync_playwright() as p:
        for name in ("chromium", "webkit"):
            if os.environ.get("DIT_ONLY") and os.environ["DIT_ONLY"] != name:
                continue
            for width in (1440, 390):
                run_engine(p, name, width, first, errs, dialogs); out["browser_instances"] += 1
                first = False
    assert not errs, errs[:3]
    assert not dialogs, dialogs
    out["ok"] = True
except Exception as e:
    out["error"] = repr(e)[:900]
finally:
    srv.terminate()
    print(json.dumps(out))
    sys.exit(0 if out.get("ok") else 1)
