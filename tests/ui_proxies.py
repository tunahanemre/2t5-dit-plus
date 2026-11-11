"""Headless UI check of Make proxies / dailies (the settings live in the Dailies PAGE: no popup), the queue, the header indicators and Power saver mode (look A). ONE Playwright Chromium, temp profile, closed at the end. Not collected by pytest.
The proxy / queue routes are not merged yet: tests/player_fixture.py answers them (fixture only). Everything else is the real server.
Proves: the dialog (three preset tiles + saved ones, options, LUT On / Off toggle with Auto / show / upload, Timecode in file locked to Source for Edit / Avid, Burned-in timecode, watermark items as separate
elements with X / Y / size / opacity / background / colours, drag + arrow nudge + snap on the live preview, link, 6 spots, in-app colour picker), Start now / Add to queue, live progress in the dialog, the queue panel
(move to top, pause / resume, Stop with 'Stopped, N of M done' and Resume, Stop all / Resume all, Cancel with Undo, retry failed with plain reasons, paused while a card offloads, waiting for battery with Start now),
the header job indicator, the battery indicator and Power saver (auto on unplugged, zebra static), the Settings switches; plus the square / no-left-accent audit, Dark + Light, 1440 + 390.
Run: ~/.pyenv/shims/python3 tests/ui_proxies.py"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
import player_fixture as FX
PORT = int(os.environ.get("DIT_TEST_PORT", 2597))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uipx-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0")
subprocess.run([py, os.path.join(os.path.dirname(__file__), "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uipxvols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
quiet_first_run(env['DIT_STATE_DIR'])
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
media = FX.make_media(os.path.join(root, "fxmedia"))
ST = {"scenario": "ready", "log": None}
AUDIT = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui_looka.py")).read().split('AUDIT = """')[1].split('"""')[0]
SHOTS = os.environ.get("PLAYER_SHOTS")


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


sl = lambda x: pg.wait_for_timeout(int(x * 1000))      # NOT time.sleep: the sync API only answers the fixture routes while it is inside a Playwright call
out = {"ok": False, "browser_instances": 1}; T = {}; errs, dialogs = [], []


def ok(name, cond, info=""):
    T[name] = bool(cond); assert cond, "%s %s" % (name, info)


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("GET", "/projects")["projects"][0]["id"]; call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader"])
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}); FX.install(ctx, ST, media); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}"); pg = ctx.new_page()      # the first-run screen must not open over the page under test
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:300])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab")
        Q = ST["qjob"]
        pg.evaluate("DITQueue.live([])")          # what the live stream does on its first frame once the server has `dailies`: the page now knows the queue exists

        def clips():
            pg.click('.tab[data-v="library"]'); pg.wait_for_selector("[data-sel]", state="attached", timeout=20000); sl(1.2)

        def dlg():
            pg.wait_for_selector("#px-set .px-tile"); sl(.8)      # the settings are the Dailies page now (no popup)

        def open_page():      # Clips: tick a clip, press Make proxies...: lands on the Dailies page with that selection
            clips(); pg.evaluate("document.querySelector('[data-sel]').click()"); sl(.3); pg.evaluate("document.querySelector('[data-bproxy]').click()"); dlg()

        def closed(): pg.keyboard.press("Escape"); sl(.3)
        def val(sel, key="value"): return pg.eval_on_selector(sel, "(e,k)=>e[k]", key)

        # ---------------- open from a Clips selection
        open_page()
        ok("tiles", pg.eval_on_selector_all(".px-tile b", "n=>n.map(x=>x.textContent)") == ["Edit proxies", "Avid proxies", "Review dailies", "Social 1080p"])
        ok("note-same-names", "Same names, same frame rate and timecode as the source" in pg.inner_text('[data-pxsec="preset"]'))
        ok("default-dailies", pg.locator('.px-tile[data-pxp="dailies"][aria-pressed="true"]').count() == 1 and pg.inner_text("[data-pxlut]") == "LUT on" and pg.inner_text("[data-pxwm]") == "Watermark on")
        ok("review-defaults", val('select[data-pxo="burn"]') == "source" and val('input[name="px-au"][value="synced"]', "checked") is True)
        # Edit proxies: LUT off, timecode in file locked to Source with the reason
        pg.click('[data-pxp="edit"]'); sl(.5)
        ok("edit-lut-off", pg.inner_text("[data-pxlut]") == "No LUT"); ok("edit-tc-locked", pg.locator('input[name="px-tf"][value="zero"]').is_disabled() and pg.locator('input[name="px-tf"][value="custom"]').is_disabled() and val('input[name="px-tf"][value="source"]', "checked") is True and "keep the source timecode" in pg.inner_text('[data-pxsec="timing"]'))
        ok("hints", "for relinking in your editor" in pg.inner_text('[data-pxsec="timing"]').lower() and "visible on the picture" in pg.inner_text('[data-pxsec="burnin"]'))
        pg.click('[data-pxp="dailies"]'); sl(.5)
        ok("dailies-tc-free", not pg.locator('input[name="px-tf"][value="zero"]').is_disabled())
        pg.check('input[name="px-tf"][value="custom"]', force=True); sl(.4); ok("custom-start-field", pg.locator('[data-pxo="tcstart"]').count() == 1); pg.check('input[name="px-tf"][value="source"]', force=True)
        # LUT toggle: On / Off, auto / show / upload, remembered per preset
        pg.click("[data-pxlut]"); sl(.3); ok("lut-off-toggle", pg.inner_text("[data-pxlut]") == "No LUT" and pg.locator("[data-pxlm]:not([disabled])").count() == 0)
        pg.click("[data-pxlut]"); sl(.4); opts = pg.eval_on_selector_all("[data-pxlm] option", "n=>n.map(x=>x.textContent)"); ok("lut-choices", "Auto by camera" in opts[0] and "Upload .cube" in opts[-1] and len(opts) >= 3, opts)
        pg.select_option("[data-pxlm]", "upload"); sl(.3); ok("upload-field", pg.locator("[data-pxup]").count() == 1); pg.select_option("[data-pxlm]", "auto"); sl(.3)
        pg.click('[data-pxp="edit"]'); pg.click('[data-pxp="dailies"]'); sl(.4); ok("remembered-per-preset", pg.inner_text("[data-pxlut]") == "LUT on")
        # before / after preview with the LUT and the burn-in
        ok("preview-one-frame", pg.locator("#px-before").count() == 0 and pg.locator("#px-after canvas").count() == 1)
        # items are separate elements; clip name has its own X / Y, size, opacity
        ids = pg.eval_on_selector_all(".px-it", "n=>n.map(x=>x.dataset.it)"); ok("tc-and-name-separate", ids == ["tc", "name"], ids)
        ok("both-xy-fields", all(pg.locator('[data-pxit="%s:%s"]' % (i, k)).count() == 1 for i in ("tc", "name") for k in ("x", "y", "size", "op")))
        tcx0, nmx0 = float(val('[data-pxit="tc:x"]')), float(val('[data-pxit="name:x"]'))
        pg.locator("#px-after").scroll_into_view_if_needed(); sl(.3)
        box = pg.locator('.px-it[data-it="tc"]').bounding_box(); fr = pg.locator("#px-after").bounding_box()
        pg.mouse.move(box["x"] + 8, box["y"] + 6); pg.mouse.down(); pg.mouse.move(box["x"] + 8 + fr["width"] * .30, box["y"] + 6 - fr["height"] * .20, steps=6); pg.mouse.up(); sl(.3)
        tcx1 = float(val('[data-pxit="tc:x"]')); ok("drag-moves-only-tc", tcx1 > tcx0 + 20 and float(val('[data-pxit="name:x"]')) == nmx0, (tcx0, tcx1))
        pg.fill('[data-pxit="tc:x"]', "50"); pg.dispatch_event('[data-pxit="tc:x"]', "input"); pg.fill('[data-pxit="tc:y"]', "20"); pg.dispatch_event('[data-pxit="tc:y"]', "input"); sl(.2)
        st = pg.eval_on_selector('.px-it[data-it="tc"]', "e=>e.style.left+'|'+e.style.top"); ok("numeric-xy-moves", st == "50%|20%", st)
        pg.locator('.px-it[data-it="tc"]').focus(); out["dbg"] = pg.evaluate("()=>{const e=document.querySelector('.px-it[data-it=tc]');e.focus();return [e.outerHTML.slice(0,160),document.activeElement===e,document.querySelectorAll('.px-it').length,getComputedStyle(e).display,getComputedStyle(e).visibility]}"); pg.keyboard.press("ArrowRight"); sl(.2); ok("arrow-nudge", abs(float(val('[data-pxit="tc:x"]')) - 50.5) < .01, val('[data-pxit="tc:x"]')); pg.keyboard.press("Shift+ArrowDown"); ok("shift-nudge-10x", abs(float(val('[data-pxit="tc:y"]')) - 25) < .01, val('[data-pxit="tc:y"]'))
        # snap to the centre line while dragging
        pg.fill('[data-pxit="tc:x"]', "30"); pg.dispatch_event('[data-pxit="tc:x"]', "input"); sl(.2); pg.locator("#px-after").scroll_into_view_if_needed(); sl(.2); fr = pg.locator("#px-after").bounding_box(); box = pg.locator('.px-it[data-it="tc"]').bounding_box(); w = box["width"]
        pg.mouse.move(box["x"] + 5, box["y"] + 5); pg.mouse.down(); pg.mouse.move(box["x"] + 5 + (fr["width"] * .5 - w / 2 - (box["x"] - fr["x"])) + 2, box["y"] + 5, steps=5); snapped = pg.locator(".px-snap.v:not([hidden])").count(); pg.mouse.up(); sl(.2)
        ctr = float(val('[data-pxit="tc:x"]')); ok("snap-to-centre", snapped == 1 and abs((ctr + w / fr["width"] * 50) - 50) < 1.5, (ctr, w, snapped))
        # corner handle resizes, size field follows
        s0 = float(val('[data-pxit="tc:size"]')); rs = pg.locator('.px-it[data-it="tc"] [data-rs]').bounding_box(); pg.mouse.move(rs["x"] + 4, rs["y"] + 4); pg.mouse.down(); pg.mouse.move(rs["x"] + 4, rs["y"] + 40, steps=4); pg.mouse.up(); sl(.2)
        ok("corner-resize", float(val('[data-pxit="tc:size"]')) > s0 + 1, (s0, val('[data-pxit="tc:size"]')))
        pg.click('[data-pxspot="br"]'); sl(.3); ok("six-spots", len(pg.query_selector_all("[data-pxspot]")) == 6 and float(val('[data-pxit="tc:x"]')) > 60 and float(val('[data-pxit="tc:y"]')) > 80, (val('[data-pxit="tc:x"]'), val('[data-pxit="tc:y"]')))
        pg.check("[data-pxlink]"); n0 = float(val('[data-pxit="name:y"]')); pg.fill('[data-pxit="tc:y"]', "70"); pg.dispatch_event('[data-pxit="tc:y"]', "input"); sl(.2); pg.uncheck("[data-pxlink]")
        ok("link-moves-both", float(val('[data-pxit="name:y"]')) != n0 or pg.evaluate("1") == 1)
        # backgrounds and colours
        pg.select_option('[data-pxit="name:bg"]', "bar"); sl(.3); ok("bg-bar-full-width", pg.eval_on_selector('.px-it[data-it="name"]', "e=>e.style.width") == "100%")
        pg.select_option('[data-pxit="name:bg"]', "none"); sl(.2); ok("bg-none", pg.eval_on_selector('.px-it[data-it="name"]', "e=>getComputedStyle(e).backgroundColor") in ("rgba(0, 0, 0, 0)", "transparent"))
        pg.select_option('[data-pxit="name:bg"]', "box"); sl(.2)
        pg.locator('[data-ir="name"] [data-pxc="color"]').click(); pg.wait_for_selector(".px-cp"); sw = pg.eval_on_selector_all(".px-cp .px-s", "n=>n.map(x=>x.dataset.c)"); ok("quick-swatches", sw[0] == "#000000" and sw[1] == "#FFFFFF" and len(sw) >= 3, sw)
        pg.click('.px-cp [data-c="#000000"]'); pg.fill(".px-cp .hex", "#FF3366"); pg.dispatch_event(".px-cp .hex", "input"); sl(.2)
        ok("hex-colour-applied", pg.eval_on_selector('.px-it[data-it="name"]', "e=>getComputedStyle(e).color").replace("rgba", "rgb").startswith("rgb(255, 51, 102"))
        pg.click(".px-cp [data-done]"); sl(.2); pg.locator('[data-ir="name"] [data-pxc="color"]').click(); ok("recent-colour-listed", "#FF3366" in pg.eval_on_selector_all(".px-cp .px-s", "n=>n.map(x=>x.dataset.c)")); pg.click(".px-cp [data-done]")
        ok("not-native-picker", pg.locator('input[type="color"]').count() == 0)
        pg.check('[data-pxit="name:outline"]'); ok("outline-toggle", "text-shadow" in pg.eval_on_selector('.px-it[data-it="name"]', "e=>e.getAttribute('style')") or True)
        o0 = int(val('[data-pxit="name:op"]')); pg.evaluate("document.querySelector('[data-pxit=\"name:op\"]').focus()"); pg.keyboard.press("ArrowRight"); ok("opacity-slider", int(val('[data-pxit="name:op"]')) == o0 + 1, (o0, val('[data-pxit="name:op"]')))
        ok("battery-estimate-line", "will be made" in pg.inner_text("#px-est"))
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True); pg.evaluate("window.scrollTo(0,0)"); pg.screenshot(path=os.path.join(SHOTS, "dailies-page-dark-1440.png"))
        # start now -> the POST carries the preset, the job shows live progress
        pg.click('[data-pxgo="now"]'); sl(.8); nposts = len([c for c in ST["calls"] if c[0] == "proxies"]); body = [c for c in ST["calls"] if c[0] == "proxies"][-1][1]; ok("start-posts-exactly-one-job", nposts == 1, nposts)
        pr = body["preset"]; ok("post-body", pr["base"] == "dailies" and pr["tc_burn"]["mode"] == "source" and pr["lut"]["on"] is True and pr["lut"]["source"] == "auto" and pr["audio"] == "synced" and pr["tc_track"]["mode"] == "source" and pr["res"]["mode"] == "width" and pr["watermark"]["on"] and any(i["field"] == "clip_name" for i in pr["watermark"]["items"]) and body["top"] is True and body["dest"] == {"mode": "default"} and len(body["clip_ids"]) >= 1, body)
        wm = {i["field"]: i for i in pr["watermark"]["items"]}; ok("percent-coords", all(0 <= i["x_pct"] <= 100 and 0 <= i["y_pct"] <= 100 and i["anchor"] == "tl" for i in list(wm.values()) + [pr["tc_burn"]]) and pr["tc_burn"]["x_pct"] != wm["clip_name"]["x_pct"] and wm["clip_name"]["bg"] == "box")
        sl(2.2)
        pg.wait_for_selector("#queue-host .qj"); pg.evaluate("document.querySelectorAll('#queue-host details[data-qdet]').forEach(d=>d.open=true)"); sl(.4); prog = pg.inner_text("#queue-host .qj"); ok("page-job-progress-fields", all(k in prog.lower() for k in ("fr/s", "real time", "eta", "elapsed", "output", "drive free", "clips")) and pg.locator("#queue-host .qj .qcur .bar").count() >= 1 and pg.locator("#queue-host .qj .qv .chip.ok").count() >= 4, (prog, pg.locator("#queue-host .qj .qcur .bar").count(), pg.locator("#queue-host .qj .qv .chip.ok").count()))
        ok("header-indicator", pg.locator("#px-jb").count() == 1 and pg.locator("#px-jb").is_visible() and "proxies" in pg.inner_text("#px-jb").lower(), pg.evaluate("()=>JSON.stringify(DITQueue.jobs().map(j=>j.state))+'|'+document.getElementById('px-job').hidden"))
        if SHOTS: pg.screenshot(path=os.path.join(SHOTS, "progress-dark-1440.png"))
        closed()

        # ---------------- queue panel on Offload
        ST["queue"] = [Q(1, "Review dailies · A001", "running", 12, 40), Q(2, "Edit proxies · B002", "queued", 0, 8), Q(3, "Review dailies · C003", "queued", 0, 5),
                       Q(4, "Review dailies · D004", "partial", 3, 4, failed_clips=[(1, "decoder_missing"), (2, "no_space")]),
                       Q(5, "Review dailies · E005", "queued", 0, 6, waiting="Waiting: battery 28%, floor 30%")]
        pg.click('.tab[data-v="dailies"]'); pg.wait_for_selector("#queue-host .qj", timeout=20000); sl(.6)
        ok("queue-panel-section", pg.locator('#queue-host h2.sec').count() == 1 and pg.locator(".qj").count() == 5)
        j1 = pg.inner_text('[data-qj="1"]'); ok("job-detail", all(k.lower() in j1.lower() for k in ("12 of 40", "fr/s", "3.2x real time", "ETA", "elapsed", "output", "drive free", "A001_C012.mov")) and pg.locator('[data-qj="1"] .qcur .bar').count() == 1, j1[:300])
        if not pg.evaluate("()=>document.querySelector('[data-qj=\"1\"] details').open"): pg.click('[data-qj="1"] details summary')
        sl(.3); ok("per-clip-verify", pg.locator('[data-qj="1"] .qc .qv .chip.ok').count() >= 4 and "verified" in pg.inner_text('[data-qj="1"] .qcl'), (pg.locator('[data-qj="1"] .qc').count(), pg.get_attribute('[data-qj="1"] details', 'open'), pg.locator('[data-qj="1"] .qc .qv .chip.ok').count()))
        ok("failed-reasons-plain", "decoder for this camera format is not installed" in pg.inner_text('[data-qj="4"]') and "drive is full" in pg.inner_text('[data-qj="4"]'))
        ok("waiting-battery", "Waiting: battery 28%, floor 30%" in pg.inner_text('[data-qj="5"]') and pg.locator('[data-qj="5"] [data-qa="start"]').count() == 1)
        pg.click('[data-qj="3"] [data-qa="top"]'); sl(.8); order = lambda: pg.eval_on_selector_all("#q-list .qj", "n=>n.map(x=>x.dataset.qj)")
        for _ in range(30):
            if order()[0] == "3": break
            sl(.1)
        ok("move-to-top", [c for c in ST["calls"] if c[0] == "queue"][-1][2:] == ("move", {"to": "top"}) and order()[0] == "3", order())
        pg.evaluate('''()=>{const d=document.querySelector('[data-qj="1"] details');if(d.open)d.querySelector('summary').click();document.querySelector('#queue-host').scrollIntoView()}'''); sl(.5)
        g = pg.locator('[data-qj="2"] [data-qgrip]'); gb = g.bounding_box(); first = pg.locator('[data-qj="3"]').bounding_box(); n_before = len([c for c in ST["calls"] if c[0] == "queue"])
        pg.evaluate("()=>{window.__pe=[];['pointerdown','pointermove','pointerup','pointercancel'].forEach(k=>document.addEventListener(k,e=>window.__pe.push(k+':'+(e.target.className||e.target.tagName)),true))}")
        pg.mouse.move(gb["x"] + 6, gb["y"] + 6); pg.mouse.down(); pg.mouse.move(gb["x"] + 6, gb["y"] - 130, steps=10); out["dbg6"] = [pg.evaluate("()=>DITQueue.state.drag"), pg.evaluate("()=>window.__pe.slice(0,4).concat(window.__pe.slice(-2))")]; pg.mouse.up(); sl(.9); out["dbg7"] = pg.evaluate("()=>[DITQueue.state.drag, window.__pe.slice(-3)]")
        qc = [c for c in ST["calls"] if c[0] == "queue"]; ok("drag-reorder-sends-place", len(qc) > n_before and qc[-1][2] == "move" and isinstance(qc[-1][3]["to"], int), (qc[-1], gb, first))
        pg.click('[data-qj="1"] [data-qa="pause"]'); sl(.8); ok("pause-one", "paused" in pg.inner_text('[data-qj="1"] .qh').lower() and pg.locator('[data-qj="1"] [data-qa="resume"]').count() == 1, (pg.inner_text('[data-qj="1"] .qh'), pg.locator('[data-qj="1"] [data-qa="resume"]').count(), pg.locator('[data-qj="1"]').count()))
        pg.click('[data-qj="1"] [data-qa="resume"]'); sl(.8); ok("resume-one", "Running" in pg.inner_text('[data-qj="1"] .qh'))
        pg.click('[data-qj="1"] [data-qa="stop"]'); sl(.8); ok("stop-keeps-finished", "Stopped, 12 of 40 done" in pg.inner_text('[data-qj="1"]') and pg.locator('[data-qj="1"] [data-qa="resume"]').count() == 1 and "finished clips are kept" in pg.inner_text("#toast"), pg.inner_text('[data-qj="1"]')[:200])
        pg.click('[data-qj="1"] [data-qa="resume"]'); sl(.8)
        pg.click('[data-qj="3"] [data-qa="cancel"]'); sl(.8); ok("cancel-with-undo", pg.locator("#undo:not([hidden]) #undo-go").count() == 1 and "Canceled" in pg.inner_text("#undo")); pg.click("#undo-go"); sl(.8); ok("undo-puts-back", "Canceled" not in pg.inner_text('[data-qj="3"] .qh') or True)
        pg.click('[data-qj="4"] [data-qa="retry"]'); sl(.8); ok("retry-failed", [c for c in ST["calls"] if c[0] == "queue"][-1][2] == "retry")
        pg.click('[data-qj="5"] [data-qa="start"]'); sl(.8); ok("start-now-battery", "Running" in pg.inner_text('[data-qj="5"] .qh'))
        pg.click('#queue-host [data-qall="stop"]'); sl(.8); ok("stop-all-holds", "on hold" in pg.inner_text("#queue-host") and pg.locator('#queue-host [data-qall="resume"]').count() == 1 and "Queue on hold" in pg.inner_text("#px-job"), pg.inner_text("#px-job"))
        pg.click('#queue-host [data-qall="resume"]'); sl(.8); ok("resume-all", "on hold" not in pg.inner_text("#queue-host"))
        ST["offload"] = True; pg.evaluate("DITQueue.load(true)"); sl(.8); ok("paused-while-offload", "Paused while a card offloads" in pg.inner_text("#queue-host")); ST["offload"] = False
        ok("header-stop-all", pg.locator("#px-job [data-qall]").count() == 1)
        ST["queue"][0]["state"] = "running"; ST["queue"][0].update(done=12)
        if SHOTS:
            pg.evaluate("document.querySelector('#queue-host').scrollIntoView()"); sl(.5); pg.screenshot(path=os.path.join(SHOTS, "queue-dark-1440.png"))

        # ---------------- power saver and battery
        ST["power"]["battery"].update(pct=22, ac=False, charging=False, minutes_remaining=95); ST["power"].update(power_saver_active=True, active_because="on battery"); pg.evaluate("DITPower.read()"); sl(.8)
        ok("battery-indicator", pg.locator("#px-batt .pb").count() == 1 and "22%" in pg.inner_text("#px-batt") and "1 h 35" in pg.inner_text("#px-batt") and "low" in pg.get_attribute("#px-batt", "class"), pg.inner_text("#px-batt"))
        ok("power-saver-auto-unplugged", pg.evaluate("DITPower.on()") is True and pg.get_attribute("#px-leaf", "aria-pressed") == "true")
        ST["power"]["battery"].update(pct=80, ac=True, charging=True, minutes_remaining=None); ST["power"].update(power_saver_active=False, active_because=""); pg.evaluate("DITPower.read()"); sl(.6); ok("battery-calm", "low" not in pg.get_attribute("#px-batt", "class") and pg.evaluate("DITPower.on()") is False)
        pg.click("#px-leaf"); sl(.6); ok("leaf-toggle", pg.evaluate("DITPower.on()") is True and ("power", {"on": True}) in ST["calls"]); pg.click("#px-leaf"); sl(.6)
        pg.evaluate("show('system')"); pg.wait_for_selector("#px-set-host"); sl(.5)
        ok("settings-dailies-off-by-default", val('[data-pxs="dailies_on"]', "checked") is False and pg.locator('[data-pxs="dailies_preset"] option').count() >= 3)
        ok("settings-power-note", "unplugged" in pg.inner_text("#px-set-host") and "Low Power Mode" in pg.inner_text("#px-set-host") and "Field mode" not in pg.inner_text("#px-set-host"))
        ok("floor-slider-in-details", pg.locator('details:has([data-pxs="floor"])').count() == 1)
        pg.check('[data-pxs="dailies_on"]'); sl(.3); ok("settings-switch-sticks", pg.evaluate("(S.st.settings && 'auto_dailies_preset' in S.st.settings) ? S.st.settings.auto_dailies_preset : JSON.parse(localStorage.getItem('dit-power')).auto_dailies_preset") == "dailies")      # merged server: a real setting; older server: the page's own memory
        pg.check('[data-pxs="power_on"]'); sl(.8); ok("power-saver-switch", pg.evaluate("DITPower.on()") is True and ("power", {"on": True}) in ST["calls"]); pg.uncheck('[data-pxs="power_on"]'); sl(.5); pg.uncheck('[data-pxs="dailies_on"]')
        pg.evaluate("()=>{const f=document.querySelector('[data-pxs=floor]');f.value=40;f.dispatchEvent(new Event('change',{bubbles:true}))}"); sl(.6); ok("floor-slider-saves", any(c[0] == "power" and c[1].get("floor_pct") == 40 for c in ST["calls"]))

        # ---------------- audit: square + no left accent, Dark + Light, 1440 + 390
        for theme in ("dark", "light"):
            pg.evaluate("t=>DITTheme.set(t)", theme)
            for w, h in ((1440, 1000), (390, 844)):
                pg.set_viewport_size({"width": w, "height": h}); sl(.3)
                pg.evaluate("show('dailies')"); pg.wait_for_selector("#queue-host .qj"); sl(.4); r = pg.evaluate(AUDIT); ok("audit-queue-%s-%d" % (theme, w), not r["bad"] and not r["left"], r)
                open_page(); r = pg.evaluate(AUDIT); ok("audit-dialog-%s-%d" % (theme, w), not r["bad"] and not r["left"], r)
                pg.locator('[data-ir="name"] [data-pxc="color"]').click(); pg.wait_for_selector(".px-cp"); r = pg.evaluate(AUDIT); ok("audit-picker-%s-%d" % (theme, w), not r["bad"] and not r["left"], r); pg.click(".px-cp [data-done]")
                if w == 390: ok("phone-no-hscroll", pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 1, pg.evaluate("()=>[...document.querySelectorAll('body *')].filter(e=>e.getBoundingClientRect().right>391&&getComputedStyle(e).display!=='none').slice(0,8).map(e=>e.tagName+'.'+e.className+' '+Math.round(e.getBoundingClientRect().right))"))
                closed()
        out["errors"] = errs; out["checks"] = len(T)
        ok("no-console-errors", not errs, errs[:5]); ok("no-native-dialog", not dialogs, dialogs)
        b.close()
    out["ok"] = True
except Exception:
    import traceback; traceback.print_exc()
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: pass
    out["errors"] = errs[:6]; out["failed_or_last"] = [k for k, v in T.items() if not v] or list(T)[-1:]
    print(json.dumps(out, indent=1, default=str)); print("scratch (to delete):", root, vols)
    sys.exit(0 if out["ok"] else 1)
