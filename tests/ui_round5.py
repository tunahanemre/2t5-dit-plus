"""Round 5 page checks (not collected by pytest). ONE headless Playwright Chromium, private profile, closed at the end; a real server process on a private
data folder seeded by ui_r5_seed.py. Run with a python that has playwright; DIT_VENV_PY is the python with the server's requirements.
usage: ui_round5.py SHOTS_DIR"""
import json, os, shutil, subprocess, sys, time, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from helpers import SANDBOX
shots = sys.argv[1]; os.makedirs(shots, exist_ok=True)
root = os.path.join(SANDBOX, "r5-ui", "run-%d" % int(time.time())); os.makedirs(root)
PY = os.environ.get("DIT_VENV_PY", sys.executable); PORT = 2580
seed = json.loads(subprocess.check_output([PY, os.path.join(HERE, "ui_r5_seed.py"), root]).decode().strip().splitlines()[-1])
exports = os.path.join(root, "exports-out"); os.makedirs(exports)
env = dict(os.environ, DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="primary", DIT_BIND_TAILNET="0", DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=os.path.join(root, "vols"), DIT_PORT=str(PORT), DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_RESERVE_GB="0")
os.makedirs(env["DIT_VOLUMES"], exist_ok=True)
srv = subprocess.Popen([PY, os.path.join(HERE, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=20).read().decode())
res, bad = {}, []
def wf(pg, expr, timeout=10000):
    # the page's CSP forbids eval, which Playwright's wait_for_function uses: poll pg.evaluate (a CDP call) instead
    t0 = time.time()
    while time.time() - t0 < timeout / 1000:
        if pg.evaluate("() => !!(" + expr + ")"): return
        time.sleep(0.15)
    raise TimeoutError(expr)
def check(name, ok, info=""):
    res[name] = bool(ok)
    if not ok: bad.append("%s %s" % (name, info))
try:
    for _ in range(60):
        try:
            if srv.poll() is None and call("GET", "/health"): break
        except Exception: time.sleep(0.5)
    call("POST", "/project/active", {"id": seed["project1"]})
    from playwright.sync_api import sync_playwright
    FEED = open(os.path.join(HERE, "ui_r5_feed.js")).read()
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True); errs, dialogs = [], []
        def page(w, h=900):
            pg = b.new_context(viewport={"width": w, "height": h}).new_page()
            pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); return pg
        lib = lambda: {c["rel"]: c for c in call("GET", "/library")["clips"]}
        hscroll = lambda pg: pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
        pg = page(1440)
        # ---- 1 slate fields ----
        pg.click('.tab[data-v="library"]'); pg.wait_for_selector(".clr")
        check("lib_rows", len(pg.query_selector_all(".clr")) == 10)
        row = pg.locator('.clr[data-k^="1|CLIPS/A001_C003"]')
        row.locator('[data-f="scene"]').fill("44"); row.locator('[data-f="shot"]').click()
        wf(pg, "document.querySelector('.clr[data-k^=\"1|CLIPS/A001_C003\"] [data-by]').textContent.includes('changed on')")
        check("inline_saved", lib()["CLIPS/A001_C003.mov"]["user"]["scene"]["v"] == "44")
        check("by_line_this_mac", "MacBook (this Mac)" in row.locator("[data-by]").inner_text())
        check("by_line_other_mac", "Mac mini" in pg.locator('.clr[data-k^="1|CLIPS/A001_C001"] [data-by]').inner_text())
        row.locator('[data-rate="3"]').click(); wf(pg, "document.querySelector('.clr[data-k^=\"1|CLIPS/A001_C003\"] [data-rate=\"3\"]').getAttribute('aria-pressed')==='true'")
        row.locator('[data-flag]').click(); time.sleep(.5)
        u = lib()["CLIPS/A001_C003.mov"]["user"]; check("rating_flag", u["rating"]["v"] == 3 and u["flag"]["v"] is True)
        pg.click("#undo-go"); time.sleep(.6); check("inline_undo", lib()["CLIPS/A001_C003.mov"]["user"]["flag"]["v"] is False)
        row.locator('[data-f="label"]').select_option("Blue"); time.sleep(.5); check("label", lib()["CLIPS/A001_C003.mov"]["user"]["label"]["v"] == "Blue")
        pg.screenshot(path=os.path.join(shots, "library-1440.png"))
        # bulk
        pg.locator('.clr[data-k^="1|CLIPS/A001_C004"] [data-sel]').check(); pg.locator('.clr[data-k^="1|CLIPS/A001_C005"] [data-sel]').check(force=True)
        pg.wait_for_selector(".bulk"); pg.fill('[data-b="scene"]', "99"); pg.select_option('[data-b="rating"]', "5"); pg.fill('[data-b="caption"]', "Pick-up shots")
        pg.screenshot(path=os.path.join(shots, "library-bulk-1440.png"))
        pg.click("[data-bapply]"); pg.wait_for_selector("#bmsg.ok"); L = lib()
        check("bulk_set", all(L["CLIPS/A001_C00%d.mov" % n]["user"]["scene"]["v"] == "99" and L["CLIPS/A001_C00%d.mov" % n]["user"]["rating"]["v"] == 5 for n in (4, 5)) and "scene" not in L["CLIPS/A001_C006.mov"]["user"])
        pg.click("#undo-go"); time.sleep(1); L = lib(); check("bulk_undo", L["CLIPS/A001_C004.mov"]["user"]["scene"]["v"] == "" and L["CLIPS/A001_C004.mov"]["user"]["rating"]["v"] == 0)
        # ---- 2 export ----
        pg.click("#lexport"); pg.wait_for_selector(".dlg"); pg.fill("#x-folder", exports)
        check("export_scope_chosen", pg.locator('input[name="x-scope"][value="clip"]').is_checked())
        pg.locator('input[name="x-fmt"][value="csv"]').check(force=True); time.sleep(.3)
        pg.screenshot(path=os.path.join(shots, "export-csv-1440.png"))
        pg.click("#x-go"); pg.wait_for_selector("#xmsg.ok", timeout=15000); files = sorted(os.listdir(exports))
        txt = open(os.path.join(exports, files[0])).read(); check("export_csv", len(files) == 1 and "A001_C004" in txt and "A001_C005" in txt and "A001_C001" not in txt, files)
        pg.click("#x-go"); wf(pg, "document.querySelector('#xres') && document.querySelector('#xres').textContent.includes('-2')", timeout=15000)
        check("export_never_overwrites", len(os.listdir(exports)) == 2)
        pg.fill("#x-folder", os.path.join(exports, "nope")); pg.click("#x-go"); pg.wait_for_selector("#xmsg.bad"); check("export_bad_folder", "does not exist" in pg.inner_text("#xmsg"))
        pg.fill("#x-folder", exports)
        pg.locator('input[name="x-report"][value="ale"]').check(force=True); pg.locator('input[name="x-scope"][value="card"]').check(force=True)
        pg.select_option("#x-card", str(seed["j1"])); time.sleep(.4)
        check("ale_mixed_blocks", pg.is_disabled("#x-go") and "24 fps" in pg.inner_text("#xroot"))
        pg.screenshot(path=os.path.join(shots, "export-ale-mixed-1440.png"))
        pg.locator('input[name="x-fps"][value="25"]').check(force=True); time.sleep(.2); check("ale_pick_enables", not pg.is_disabled("#x-go"))
        pg.click("#x-go"); pg.wait_for_selector("#xmsg.ok", timeout=15000)
        ale = [f for f in os.listdir(exports) if f.endswith(".ale")]; check("ale_written", len(ale) == 1 and "FPS\t25" in open(os.path.join(exports, ale[0])).read() and "not 25 fps" in pg.inner_text("#xres"))
        pg.keyboard.press("Escape"); check("dialog_esc_closes", not pg.query_selector(".dlg"))
        # ---- 3 wizard + 4 guard rails ----
        pg.click('.tab[data-v="setup"]'); pg.wait_for_selector("#rules-host")
        pg.click("#r-wiz"); pg.wait_for_selector("#w-tpl"); pg.fill("#w-tpl", "{project}/{day}_{date}/{scene}"); wf(pg, "document.querySelector('#w-prev').textContent.includes('no-scene')")
        check("wizard_fallback_shown", "becomes no-scene" in pg.inner_text("#w-why"))
        pg.click('[data-ins="{camera}"]'); wf(pg, "document.querySelector('#w-tpl').value.endsWith('{camera}')")
        pg.fill("#w-tpl", "{bogus}"); wf(pg, "document.querySelector('#w-why .note.bad')"); check("wizard_bad_token", "unknown token" in pg.inner_text("#w-why"))
        pg.fill("#w-tpl", "{project}/{day}_{date}/{camera}"); wf(pg, "document.querySelector('#w-prev').textContent.includes('D01')")
        pg.screenshot(path=os.path.join(shots, "wizard-1440.png")); pg.click("#w-save"); pg.wait_for_selector("#wmsg.ok"); time.sleep(.5)
        check("wizard_saved", call("GET", "/state")["settings"]["dest_template"] == "{project}/{day}_{date}/{camera}")
        pg.click("#undo-go"); time.sleep(.8); check("wizard_undo", call("GET", "/state")["settings"]["dest_template"] == "")
        pg.keyboard.press("Escape"); pg.wait_for_selector("#r-save-res")
        pg.fill("#r-res", "2.5"); pg.fill('[data-rr="B"]', "5"); pg.click("#r-save-res"); pg.wait_for_selector("#r-msg.ok"); s = call("GET", "/state")["settings"]
        check("reserve_saved", s["reserve_gb"] == 2.5 and s["reserve_gb_by_role"] == {"B": 5})
        pg.fill("#r-res", "-1"); pg.click("#r-save-res"); check("reserve_refused_in_page", "number of GB" in pg.inner_text("#r-msg"))
        pg.uncheck("#r-dup"); pg.uncheck("#r-part"); time.sleep(.8); s = call("GET", "/state")["settings"]; check("switches_saved", s["allow_duplicates"] is False and s["allow_partial"] is False)
        call("POST", "/settings", {"reserve_gb": 0, "reserve_gb_by_role": {}, "allow_duplicates": True, "allow_partial": True})
        pg.locator("#rules-host").screenshot(path=os.path.join(shots, "rules-1440.png"))
        # ---- 5 live ----
        pg.click('.tab[data-v="live"]'); pg.wait_for_selector("[data-live-retry]")
        check("mhl_retry_button_real", pg.locator("[data-live-retry]").count() == 1)
        pg.evaluate(FEED); time.sleep(.4)
        check("live_dense", len(pg.query_selector_all(".lv .fg")) >= 14 and len(pg.query_selector_all(".lv .dk")) >= 6 and len(pg.query_selector_all(".lv .ph")) == 12 and pg.locator("[data-live-retry]").count() >= 1)
        pg.screenshot(path=os.path.join(shots, "live-1440.png"), full_page=True)
        # ---- mobile 390 ----
        m = page(390, 844)
        for tab, name in (("library", "library"), ("setup", "setup"), ("live", "live")):
            m.click('.tab[data-v="%s"]' % tab); time.sleep(1.0)
            if tab == "live": m.evaluate(FEED); time.sleep(.4)
            check("no_hscroll_" + name, not hscroll(m)); m.screenshot(path=os.path.join(shots, "%s-390.png" % name), full_page=True)
        m.click('.tab[data-v="library"]'); m.wait_for_selector(".clr"); m.locator("[data-sel]").first.check(); m.wait_for_selector(".bulk"); m.screenshot(path=os.path.join(shots, "library-bulk-390.png")); m.click("#lexport"); m.wait_for_selector(".dlg"); time.sleep(.3)
        check("no_hscroll_export_dialog", not hscroll(m)); m.screenshot(path=os.path.join(shots, "export-390.png"))
        m.keyboard.press("Escape"); m.click('.tab[data-v="setup"]'); m.wait_for_selector("#r-wiz"); m.click("#r-wiz"); m.wait_for_selector("#w-tpl"); time.sleep(.6)
        check("no_hscroll_wizard", not hscroll(m)); m.screenshot(path=os.path.join(shots, "wizard-390.png"))
        check("no_native_dialogs", not dialogs, dialogs); real = [e for e in errs if "400 (Bad Request)" not in e]          # the 400s are the refusals this script provokes on purpose (bad folder, bad token)
        check("no_console_errors", not real, real)
        n_chromium = subprocess.run("pgrep -f 'chrom.*headless' | wc -l", shell=True, capture_output=True, text=True).stdout.strip()
        b.close()
    res["chromium_browsers_launched"] = 1
except Exception:
    import traceback; traceback.print_exc(); bad.append('exception')
finally:
    srv.terminate(); time.sleep(1)
    print(json.dumps(res, indent=1)); print("FAILED:", bad); print("scratch (to delete):", root); print("screens:", shots)
    sys.exit(1 if bad else 0)
