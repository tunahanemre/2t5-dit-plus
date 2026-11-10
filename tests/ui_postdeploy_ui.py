"""Headless page check for the post-deploy UI fixes (ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest).
1. Setup -> Drives system line: one 20px element, always rendered, same height and same panel size with 0 and 5 ignored drives; full list in the DOM text; wording; "Drive copy (off)".
2. Offload "N offloads from deleted projects are hidden" line: 20px at count 0 and N (never adds or removes height, nothing below it moves), Show/Hide button of one width, tabular-nums,
   Show inserts the read-only rows BELOW the line with a "Deleted project" chip and their Report/Clearance buttons, the "x of N cards cleared" counter is unchanged, a poll never collapses an open reveal.
3. The same fixed-size chip on visible rows with project_deleted (Offload table, card tile, alert row); dailies + clearance wiring is checked in the served source.
4. Setup -> Deleted row: the "hidden until you restore it" sentence, the unfinished count, a readable local date.
5. US spelling in the served page text.
The API fields are MOCKED on the page (Playwright routes), so this passes with or without the backend branch merged.
usage: ~/.pyenv/shims/python3 tests/ui_postdeploy_ui.py [SHOT_DIR]     (server runs in DIT_VENV_PY, default the av-sync venv)"""
import json, os, re, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
PORT = int(os.environ.get("POSTUI_PORT", "2681"))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uipui-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
subprocess.run([py, os.path.join(os.path.dirname(__file__), "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uipuivols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
print("server pid", srv.pid, "port", PORT)
out = {"ok": False, "browser_instances": 1}
T = {}
errs, dialogs = [], []


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def get(path):
    return urllib.request.urlopen("http://127.0.0.1:%d%s" % (PORT, path), timeout=30).read().decode()


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


def job(i, **kw):
    d = {"job_id": i, "camera": "Cam A", "card_label": "A%03d" % i, "source_name": "A%03d" % i, "roll": "A%03d" % i, "files": 12, "bytes": 3_000_000_000, "state": "done", "label": "Done, verified",
         "identity": "ok", "clearance": {"state": "cleared", "text": "Cleared to format", "level": "ok"}, "day_id": 1}
    d.update(kw); return d


M = {"count": 0, "hidden": [], "sys": [], "extra_recent": [], "alerts": [], "cards": [], "trash": {"projects": [], "reports": []}}
SYS5 = ["STUDIO-SYS-02", "STUDIO-SYS-03", "STUDIO-SYS-04", "STUDIO-ARCHIVE-A", "Drive copy (off)"]
RAW_ISO = "2026-11-08T10:00:00.000Z"


def install(pg):
    def state(route):
        hd = {k: v for k, v in route.request.headers.items() if k.lower() != "if-none-match"}
        j = route.fetch(headers=hd).json()
        j["hidden_offloads"] = {"count": M["count"]}; j["system_ignored"] = list(M["sys"]); j["dual"] = True
        j["recent_jobs"] = list(j.get("recent_jobs", [])) + [dict(x) for x in M["extra_recent"]]
        j["alerts"] = list(j.get("alerts", [])) + [dict(x) for x in M["alerts"]]
        j["cards"] = list(j.get("cards", [])) + [dict(x) for x in M["cards"]]
        route.fulfill(json=j)
    pg.route("**/api/state", state)
    pg.route("**/api/hidden_offloads", lambda r: r.fulfill(json={"jobs": [dict(x) for x in M["hidden"]]}))
    pg.route("**/api/trash", lambda r: r.fulfill(json=M["trash"]))
    pg.route("**/api/drives/known", lambda r: r.fulfill(json=[]))
    pg.route("**/api/drives/pending", lambda r: r.fulfill(json=[]))


def hid_jobs(n):
    return [job(9100 + i, project_name="ZZZ-GONE", deleted_at=RAW_ISO) for i in range(n)]


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("GET", "/projects")["projects"][0]["id"]; call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:300])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        install(pg)
        pg.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-sse','0')}catch(e){}")      # this script fakes /api/state in the page: it keeps polling (test-only switch of ui/instant.js)
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab")
        sl = lambda x: pg.wait_for_timeout(int(x * 1000))
        rect = lambda sel: pg.eval_on_selector(sel, "e=>{const r=e.getBoundingClientRect();return {t:Math.round(r.top*10)/10,h:Math.round(r.height*10)/10,w:Math.round(r.width*10)/10}}")

        def shot(name):
            if shots:
                pg.screenshot(path=os.path.join(shots, name + ".png"))

        def go_offload():
            pg.click('.tab[data-v="offload"]'); pg.wait_for_selector("#hid-line", state="attached"); sl(1.8)

        # ======================= 5. spelling in the served page text (display strings only; the stored 'cancelled' key stays)
        px, rd, rl, mt = get("/proxies.js"), get("/ready.js"), get("/rules.js"), get("/match.js")
        ok("spell-proxies-state", "cancelled: 'Canceled'" in px and "Cancelled" not in px and "Canceled ${nm}" in px)
        ok("spell-ready", "'cancel', 'Canceled'" in rd and "Cancelled" not in rd)
        ok("spell-rules", "behavior" in rl and "behaviour" not in rl)
        ok("spell-match", "Cancelled" not in mt)
        ok("stored-key-kept", "st === 'cancelled'" in px)
        ok("dailies-chip-wired", "delChip" in px)
        ok("clearance-chip-wired", "delChip" in get("/safety.js"))

        for theme in ("dark", "light"):
            pg.evaluate("t=>DITTheme.set(t)", theme); sl(.3)
            # ======================= 2. the hidden-offloads line
            M.update(count=0, hidden=[], sys=[], extra_recent=[], alerts=[], cards=[])
            pg.reload(); pg.wait_for_selector(".tab"); go_offload()
            ok("line-always-rendered-" + theme, pg.locator("#hid-line").count() == 1)
            r0 = rect("#hid-line"); rec0 = rect("#recent")
            ok("line-20px-at-0-" + theme, r0["h"] == 20, r0)
            ok("line-invisible-at-0-" + theme, pg.eval_on_selector("#hid-line", "e=>getComputedStyle(e).visibility") == "hidden" and pg.inner_text("#hid-t").strip() == "")
            M["count"] = 5; sl(2.0)
            r5 = rect("#hid-line"); rec5 = rect("#recent")
            ok("line-20px-at-5-" + theme, r5["h"] == 20 and r5["t"] == r0["t"], (r0, r5))
            ok("nothing-moves-0-to-5-" + theme, rec5["t"] == rec0["t"], (rec0, rec5))
            ok("text-at-5-" + theme, pg.inner_text("#hid-t") == "5 offloads from deleted projects are hidden", pg.inner_text("#hid-t"))
            ok("button-link-class-" + theme, pg.eval_on_selector("#hid-b", "e=>e.className.includes('link')") and pg.inner_text("#hid-b") == "Show")
            ok("tabular-nums-" + theme, "tabular-nums" in pg.eval_on_selector("#hid-line", "e=>getComputedStyle(e).fontVariantNumeric"))
            ok("radius-0-" + theme, pg.eval_on_selector("#hid-b", "e=>getComputedStyle(e).borderRadius") in ("0px", "0"))
            w_show = rect("#hid-b")["w"]
            shot("offload-hidden-line-closed-%s-1440" % theme)
            M["extra_recent"] = [job(9001), job(9002)]; sl(2.0)
            cnt0 = pg.inner_text("#sf-day")
            M["hidden"] = hid_jobs(5)
            pg.click("#hid-b"); pg.wait_for_selector("#hid-rows tr[data-hidden-row]"); sl(.3)
            ok("button-says-hide-" + theme, pg.inner_text("#hid-b") == "Hide")
            ok("button-same-width-" + theme, abs(rect("#hid-b")["w"] - w_show) < .5, (w_show, rect("#hid-b")))
            ok("line-still-20px-open-" + theme, rect("#hid-line")["h"] == 20)
            ok("five-rows-revealed-" + theme, pg.locator("#hid-rows tr[data-hidden-row]").count() == 5, pg.locator("#hid-rows tr[data-hidden-row]").count())
            lb = rect("#hid-line"); line_bottom = lb["t"] + lb["h"]
            ok("rows-below-the-line-" + theme, rect("#hid-rows tr[data-hidden-row] >> nth=0")["t"] >= line_bottom and rect("#recent")["t"] > rect("#hid-rows")["t"])
            chips = pg.eval_on_selector_all("#hid-rows [data-del-chip]", "n=>n.map(e=>e.textContent)")
            ok("each-row-has-chip-" + theme, len(chips) == 5 and set(chips) == {"Deleted project"}, chips)
            ok("rows-have-report-clearance-" + theme, pg.locator('#hid-rows [data-a="jobreport"]').count() == 5 and pg.locator('#hid-rows [data-a="clearance"]').count() == 5)
            ok("rows-read-only-" + theme, pg.locator('#hid-rows [data-a="resolve"], #hid-rows [data-a="retry"], #hid-rows [data-a^="del"]').count() == 0)
            ok("counter-unchanged-by-reveal-" + theme, pg.inner_text("#sf-day") == cnt0, (cnt0, pg.inner_text("#sf-day")))
            ok("reveal-not-in-state-" + theme, pg.evaluate("S.st.recent_jobs.every(j=>j.job_id<9100)"))
            shot("offload-hidden-line-open-%s-1440" % theme)
            # a poll with a new count: the text changes, the reveal stays open and follows the count, the button node is the same
            pg.evaluate("window.__hb=document.getElementById('hid-b')")
            M["count"] = 6; M["hidden"] = hid_jobs(6); sl(4.0)
            ok("poll-keeps-open-" + theme, pg.evaluate("S.showHidden === true") and pg.inner_text("#hid-b") == "Hide" and pg.inner_text("#hid-t") == "6 offloads from deleted projects are hidden", pg.inner_text("#hid-t"))
            ok("poll-reveal-follows-count-" + theme, pg.locator("#hid-rows tr[data-hidden-row]").count() == 6, pg.locator("#hid-rows tr[data-hidden-row]").count())
            ok("poll-same-button-node-" + theme, pg.evaluate("window.__hb===document.getElementById('hid-b')"))
            pg.click("#hid-b"); sl(.3)
            ok("hide-removes-rows-" + theme, pg.locator("#hid-rows tr").count() == 0 and pg.inner_text("#hid-b") == "Show" and rect("#hid-line")["h"] == 20)
            M["count"] = 0; sl(2.0)
            ok("back-to-0-keeps-height-" + theme, rect("#hid-line")["h"] == 20 and pg.eval_on_selector("#hid-line", "e=>getComputedStyle(e).visibility") == "hidden")

            # ======================= 3. chips on visible rows of deleted projects
            M["extra_recent"] = [job(9201, state="failed", label="Needs attention", project_deleted=True, clearance={"state": "not_ready", "text": "Not ready", "level": ""}), job(9202)]
            M["alerts"] = [{"id": 9301, "kind": "verify_failed", "level": "bad", "text": "A deleted project copy failed.", "card_key": "A201", "created": "2026-11-09T09:00:00", "project_deleted": True}]
            M["cards"] = [{"type": "card", "key": "tile-del", "name": "A201", "job_id": 9201, "state": "failed", "label": "Needs attention", "camera": "Cam A", "project_deleted": True, "files": 3, "bytes": 1000,
                           "copies": [], "safe": False, "clearance": {"state": "not_ready", "text": "Not ready", "level": ""}}]
            sl(3.2)
            ok("table-chip-only-on-deleted-row-" + theme, pg.locator("#recent [data-del-chip]").count() == 1, pg.locator("#recent [data-del-chip]").count())
            ok("tile-chip-" + theme, pg.locator('article[data-key="tile-del"] [data-del-chip]').count() == 1)
            cr = rect("#recent [data-del-chip]"); ct = rect('article[data-key="tile-del"] [data-del-chip]')
            ok("chip-fixed-size-" + theme, cr["h"] == 22 and ct["h"] == 22 and cr["w"] >= 112 and ct["w"] >= 112, (cr, ct))
            ok("chip-square-no-stripe-" + theme, pg.eval_on_selector("#recent [data-del-chip]", "e=>{const s=getComputedStyle(e);return s.borderRadius==='0px'&&s.borderLeftWidth===s.borderRightWidth&&s.boxShadow==='none'}"))
            shot("offload-deleted-chips-%s-1440" % theme)
            pg.click("#alerts-btn"); pg.wait_for_selector(".al-row"); sl(.4)
            ok("alert-chip-" + theme, pg.locator('.al-row[data-id="9301"] [data-del-chip]').count() == 1)
            pg.keyboard.press("Escape"); sl(.4)
            M.update(extra_recent=[], alerts=[], cards=[])

            # ======================= 1. the Setup -> Drives system line
            geom = {}
            for label, names in (("0", []), ("5", SYS5)):
                M["sys"] = names
                pg.click('.tab[data-v="offload"]'); sl(2.2); pg.evaluate("show('drives')"); pg.wait_for_selector("#dv-panel [data-dv-sysnote]", timeout=15000); sl(.5)
                note = pg.inner_text("[data-dv-sysnote]"); g = rect("[data-dv-sysnote]"); pnl = rect("#dv-panel")
                geom[label] = (g["h"], pnl["h"], pnl["t"])
                ok("sys-one-element-" + label + "-" + theme, pg.locator("[data-dv-sysnote]").count() == 1 and pg.eval_on_selector("[data-dv-sysnote]", "e=>e.classList.contains('dv-sys')"))
                ok("sys-20px-" + label + "-" + theme, g["h"] == 20, g)
                ok("sys-nowrap-ellipsis-" + label + "-" + theme, pg.eval_on_selector("[data-dv-sysnote]", "e=>{const s=getComputedStyle(e);return s.whiteSpace==='nowrap'&&s.textOverflow==='ellipsis'&&s.overflow==='hidden'}"))
                if label == "0":
                    ok("sys-wording-0-" + theme, note == "System drives are never a card or a backup drive. None plugged in.", note)
                else:
                    ok("sys-wording-5-" + theme, note == "System drives are never a card or a backup drive. Ignored now: STUDIO-SYS-02, STUDIO-SYS-03, STUDIO-SYS-04, STUDIO-ARCHIVE-A, Drive copy (off).", note)
                    ok("sys-full-list-in-dom-" + theme, all(n in pg.eval_on_selector("[data-dv-sysnote]", "e=>e.textContent") for n in SYS5))
                    if shots:
                        pg.locator("#dv-panel").screenshot(path=os.path.join(shots, "setup-drives-mock5-%s-1440.png" % theme))
            ok("sys-panel-height-same-" + theme, geom["0"] == geom["5"], geom)

            # ======================= 4. Setup -> Deleted row
            M["trash"] = {"projects": [{"id": 77, "name": "ZZZ-GONE", "client": "ZZZ", "deleted_at": RAW_ISO, "hidden_offloads": 3, "unfinished_visible": 2},
                                       {"id": 78, "name": "ZZZ-CLEAN", "client": "ZZZ", "deleted_at": "2026-11-07T08:30:00.000Z", "hidden_offloads": 1, "unfinished_visible": 0}], "reports": []}
            pg.click('.tab[data-v="offload"]'); sl(.4); pg.evaluate("show('setup')"); pg.wait_for_selector("[data-del-note]", timeout=15000); sl(.4)
            rowtxt = pg.eval_on_selector_all("[data-del-note]", "n=>n.map(e=>e.parentElement.textContent)")
            ok("deleted-row-sentence-" + theme, len(rowtxt) == 2 and all("Its offloads are hidden until you restore it." in t for t in rowtxt), rowtxt)
            ok("deleted-row-unfinished-" + theme, "2 unfinished offloads are still shown." in rowtxt[0] and "unfinished" not in rowtxt[1], rowtxt)
            ok("deleted-row-date-readable-" + theme, re.search(r"deleted \d{1,2} \w{3} 2026, \d\d:\d\d", rowtxt[0]) and "T10:00" not in rowtxt[0] and ".000Z" not in rowtxt[0], rowtxt[0])
            if shots:
                pg.locator("[data-del-note]").first.locator("xpath=ancestor::div[contains(@class,'panel')]").screenshot(path=os.path.join(shots, "setup-deleted-row-%s-1440.png" % theme))
            M["trash"] = {"projects": [], "reports": []}

        ok("no-hscroll", pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 1)
        real = [e for e in errs if "400 (Bad Request)" not in e]
        ok("no-console-errors", not real, real[:5]); ok("no-native-dialog", not dialogs)
        b.close()
    out["ok"] = all(T.values())
except Exception:
    import traceback; traceback.print_exc()
    try: pg.screenshot(path=os.path.join(root, "fail.png")); print("fail shot:", os.path.join(root, "fail.png"))
    except Exception: pass
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: pass
    out["checks"] = len(T); out["failed"] = [k for k, v in T.items() if not v]
    print(json.dumps(out, indent=1, default=str)); print("scratch (to delete):", root, vols)
    sys.exit(0 if out["ok"] else 1)
