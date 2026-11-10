"""Headless UI check for feat/project-details (ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest). The REAL server runs on a private data folder; only the
"first run" screen is switched off in the page. No real drive or card, nothing opens on a screen.
Checks:
  * the new-project row stays short (name · client · GB · Create and use) and has a "More details" area that is closed at first and expands IN PLACE: nothing above it moves, no modal
  * the existing project has "Edit details": a 3-column grid at 1440 (2 at tablet, 1 on a phone), labels above the fields, the fields are the same height as the other fields on the page
  * filling the details of the active project and pressing Save stores them (GET /api/project/<id>)
  * creating a project from "More details" stores them; the last company / DIT / DOP are already in the fields of the next new project as plain values (no popup)
  * no horizontal scroll at phone width, no native dialog, no console error
usage: DIT_VENV_PY=<server python> python3 tests/ui_projdetails.py [SHOT_DIR]"""
import json, os, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = int(os.environ.get("DIT_TEST_PORT", "2595"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uipd-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uipdvols-")
py = os.environ.get("DIT_VENV_PY", sys.executable)
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40, DIT_NO_GUI_OPEN="1")
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


out = {"ok": False, "browser_instances": 1}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("POST", "/project", {"name": "2026-11-MOTOCYLE-DIARIES-V2", "client": "", "daily_gb": 200})["id"]
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        for width, ncols in ((1440, 3), (390, 1)):
            ctx = b.new_context(viewport={"width": width, "height": 1000}, user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) 2T5-DIT-Plus/1.0")
            pg = ctx.new_page()
            pg.on("console", lambda m: m.type == "error" and "ERR_FAILED" not in m.text and "Failed to load resource" not in m.text and errs.append(m.text))
            pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:300]))
            pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
            pg.route("**/api/state", lambda r: (lambda j: (j.update(setup_needed=False), r.fulfill(json=j)))(r.fetch().json()))
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.wait_for_timeout(1500)
            pg.evaluate("show('setup')"); pg.wait_for_selector("#np-more", timeout=15000); pg.wait_for_selector("#pj-details", timeout=15000); pg.wait_for_timeout(400)
            # ---- the new-project row stays short; More details is closed and expands in place
            assert pg.locator("#np-more").get_attribute("open") is None, "More details starts closed"
            before = pg.evaluate("[document.querySelector('#np').getBoundingClientRect().top + window.scrollY, document.querySelector('#pj-details').getBoundingClientRect().top + window.scrollY]")
            pg.locator("#np-more > summary").click(); pg.wait_for_timeout(300)
            after = pg.evaluate("[document.querySelector('#np').getBoundingClientRect().top + window.scrollY, document.querySelector('#pj-details').getBoundingClientRect().top + window.scrollY]")
            assert before == after, "expanding More details moved what is above it: %s -> %s" % (before, after)
            assert pg.locator("[data-pd-grid=pn] input").count() == 7 and pg.locator("#pn-company").count() == 1 and pg.locator("#pn-client").count() == 0, "seven fields (the client is already in the row)"
            assert not pg.locator(".dlg-bg:visible, [role=dialog]:visible").count(), "no modal"
            # ---- Edit details of the active project: grid columns, labels above, same field height
            pg.locator("#pj-details > summary").click(); pg.wait_for_timeout(300)
            cols = pg.evaluate("getComputedStyle(document.querySelector('[data-pd-grid=pe]')).gridTemplateColumns.split(' ').length")
            assert cols == ncols, "columns at %d wide: %s" % (width, cols)
            geo = pg.evaluate("""(()=>{const lab=document.querySelector('[data-pd-grid=pe] label'),inp=lab.querySelector('input'),np=document.querySelector('#npc');
              return {labelAbove: lab.getBoundingClientRect().top < inp.getBoundingClientRect().top, h: Math.round(inp.getBoundingClientRect().height), hRef: Math.round(np.getBoundingClientRect().height)}})()""")
            assert geo["labelAbove"] and geo["h"] == geo["hRef"], geo
            vals = {"company": "Moto Films", "client": "Acme", "producer": "Ayse Producer", "director": "Deniz Director", "dop": "Cem DOP", "dit": "Sam Operator", "first_ac": "Ali AC", "location": "Istanbul"}
            for k, v in vals.items():
                pg.fill("#pe-" + k, v)
            pg.fill("#pe-notes", "Night shoot")
            pg.click("[data-pd-save]"); pg.locator("[data-pd-msg]").filter(has_text="Saved").wait_for(timeout=15000)
            got = call("GET", "/project/%d" % pid)["details"]
            assert all(got[k] == v for k, v in vals.items()) and got["notes"] == "Night shoot", got
            assert "Moto Films" in pg.locator("#pj-details .pd-sum").inner_text(), "the summary line shows what is filled in"
            # ---- create from More details; the last company / DIT / DOP come pre-filled in the NEXT new project
            pg.fill("#np", "2026-11-ZZZ-CREATED%d" % width); pg.fill("#pn-producer", "Created Producer"); pg.fill("#pn-dit", "Created DIT")
            pg.click("[data-a=newproject]"); pg.wait_for_selector("#np-more", timeout=15000); pg.wait_for_timeout(800)
            made = [r for r in call("GET", "/projects")["projects"] if r["name"] == "2026-11-ZZZ-CREATED%d" % width][0]
            md = call("GET", "/project/%d" % made["id"])["details"]
            assert md["producer"] == "Created Producer" and md["dit"] == "Created DIT" and md["company"] == "Moto Films", md      # the company was pre-filled as a value
            pg.locator("#np-more > summary").click(); pg.wait_for_timeout(300)
            assert pg.input_value("#pn-company") == "Moto Films" and pg.input_value("#pn-dit") == "Created DIT", "last-used values are pre-filled"
            assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "no horizontal scroll"
            if shots:
                pg.locator("#pj-details > summary").scroll_into_view_if_needed()
                pg.screenshot(path=os.path.join(shots, "project-details-%d.png" % width), full_page=True)
            ctx.close()
        assert not errs, errs[:3]
        assert not dialogs, dialogs
        out["ok"] = True
        b.close()
except Exception as e:
    out["error"] = repr(e)[:700]
finally:
    srv.terminate()
    print(json.dumps(out))
    sys.exit(0 if out.get("ok") else 1)
