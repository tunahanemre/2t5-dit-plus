"""Round 6 page checks (not collected by pytest). ONE headless Playwright Chromium, private profile, closed at the end; a real server process on a private
data folder (sandbox, port 2580) seeded by ui_r5_seed.py. Run with a python that has playwright; DIT_VENV_PY is the python with the server's requirements.
usage: ui_round6.py SHOTS_DIR"""
import json, os, subprocess, sys, time, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from helpers import SANDBOX
shots = sys.argv[1] if len(sys.argv) > 1 else __import__("tempfile").mkdtemp(prefix="uir6-shots-"); os.makedirs(shots, exist_ok=True)
root = os.path.join(SANDBOX, "r6-ui", "run-%d" % int(time.time())); os.makedirs(root)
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
    t0 = time.time()                       # the page CSP forbids eval, so Playwright wait_for_function cannot be used: poll evaluate
    while time.time() - t0 < timeout / 1000:
        if pg.evaluate("() => !!(" + expr + ")"): return
        time.sleep(0.15)
    raise TimeoutError(expr)
def check(name, ok, info=""):
    res[name] = bool(ok)
    if not ok: bad.append("%s %s" % (name, info))
def more(pg, view):
    (pg.evaluate("show('drives')") if view == "disks" else (pg.evaluate("show('settings')"), pg.click('#phead [data-go="%s"]' % view))); time.sleep(.8)
def clips(pg):
    pg.click('.tab[data-v="library"]'); pg.wait_for_selector(".clr")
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
        def page(w, h=900, scheme="light"):
            ctx = b.new_context(viewport={"width": w, "height": h}, color_scheme=scheme); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}"); pg = ctx.new_page()      # the first-run screen must not cover the pages under test
            pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); return pg
        lib = lambda: {c["rel"]: c for c in call("GET", "/library")["clips"]}
        hscroll = lambda pg: pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
        shot = lambda pg, n, full=True: pg.screenshot(path=os.path.join(shots, n), full_page=full)
        pg = page(1440)
        # ---- shell ----
        tabs = [t.get_attribute("data-v") for t in pg.query_selector_all(".tab")]
        check("eight_tabs", [t for t in tabs if t] == ["offload", "project", "library", "dailies", "sync", "drives", "reports", "calc", "settings"], tabs)
        wf(pg, "document.querySelector('#proj').textContent.includes('D01')")      # the project chip is filled after the first poll
        check("header_quiet", pg.locator("#ver").count() == 0 and pg.locator("#tg").count() == 0 and "2026-11-DEMO-SPOT" in pg.inner_text("#proj").replace("\n", "") and "D01" in pg.inner_text("#proj"), (pg.locator("#ver").count(), pg.locator("#tg").count(), pg.inner_text("#proj")))
        # the link is ONE icon per Mac now (ui/macs.js): icons only, no words, every icon a button that names its Mac and its state
        pg.wait_for_selector("#stat button[data-mac]", timeout=15000)
        check("status_icon_only", pg.inner_text("#stat").strip() == "" and pg.get_attribute("#stat", "aria-label") == "Macs in this team" and all(pg.get_attribute("#stat button[data-mac] >> nth=%d" % i, "aria-label") for i in range(pg.locator("#stat button[data-mac]").count())), pg.get_attribute("#stat", "aria-label"))
        check("no_link_banner", pg.locator("#linkbar").count() == 0)
        pg.click("#theme"); pg.wait_for_selector("#thememenu"); check("theme_menu", pg.get_attribute("#theme", "aria-expanded") == "true" and pg.locator("#thememenu [data-theme-set]").count() == 3 and pg.locator("#thememenu [aria-checked=true]").count() == 1); pg.keyboard.press("Escape")      # Dark / Light / System menu (it was a pressed toggle)
        # ---- offload idle, then running ----
        pg.wait_for_selector("#livemain"); time.sleep(1.2)
        shot(pg, "offload-idle-1440.png")
        pg.evaluate(FEED); time.sleep(.4)
        check("live_tiles_4", len(pg.query_selector_all(".lv .tiles .fg")) == 8 // 2 * 2 // 2 * 1 or len(pg.query_selector_all(".lv .tiles .fg")) == 4)
        check("live_one_job_big", pg.locator(".lv[data-job='7']").count() == 1)
        check("no_dest_boxes", pg.locator(".lv .copies").count() == 0 and pg.locator(".lv .dk").count() >= 4)
        check("disk_folded", "free after" in pg.inner_text(".lv[data-job='7'] .dks"))
        check("clip_bitrate_label", "Clip bitrate" in pg.inner_text(".lv .muteline") and pg.locator(".lv .fg:has-text('Clips')").count() == 0)
        # ab3a38a / 2026-11-11: no banner row any more; the slowest drive is "Limited by Copy B (212 MB/s)" in the stats line (.muteline), and a tag on the slowest device
        check("slowest_drive_line", "limited by copy b (212 mb/s)" in pg.inner_text(".lv .muteline").lower(), pg.inner_text(".lv .muteline"))
        # a finished job is the same kind of panel as a running one (no "Just finished" line with a Details toggle): one panel per job, its verdict and Retry MHL inside it
        check("fin_one_panel", pg.locator(".fin1").count() == 0 and pg.locator(".lv[data-job='6'] [data-live-retry]").count() == 1 and "Not safe to clear this card yet" in pg.inner_text(".lv[data-job='6']"))
        check("progress_same_screen", pg.locator("#grid").count() == 1 and pg.locator("#livemain .lv[data-job]").count() == 2 and pg.locator(".lv[data-job='7'][data-mode=run]").count() == 1 and pg.locator(".lv[data-job='6'][data-mode=fin]").count() == 1)
        shot(pg, "offload-running-1440.png")
        wf(pg, "document.querySelector('#pulse-t').textContent.length>0")
        # ---- reports ----
        pg.evaluate("show('reports')"); pg.wait_for_selector("#mk-open")
        check("reports_buttons", pg.inner_text("#mk-open") == "Make report" and "Re-check day" in pg.inner_text("#main"))
        shot(pg, "reports-1440.png")
        pg.click("#mk-open"); pg.wait_for_selector("#m-go")
        check("make_default_clips3", pg.locator('input[name="m-look"][value="clips3"]').is_checked())
        pg.click("#m-opt summary"); pg.fill("#m-folder", exports)
        pg.screenshot(path=os.path.join(shots, "make-report-1440.png"))
        pg.click("#m-go"); wf(pg, "document.querySelectorAll('.mkrow').length===1", timeout=20000)
        files = sorted(os.listdir(exports)); check("make_wrote_file", len(files) == 1 and os.path.getsize(os.path.join(exports, files[0])) > 500, files)
        check("make_thumbs3", "A001_C001" in open(os.path.join(exports, files[0]), errors="ignore").read())
        shot(pg, "reports-made-1440.png")
        # ---- calculator ----
        pg.evaluate("show('calc')"); pg.wait_for_selector("#c-out .big", timeout=15000)
        check("calc_headline", "per card" in pg.inner_text("#c-out .big") and "per copy" in pg.inner_text("#c-out .big"), pg.inner_text("#c-out"))
        pg.fill("#c-hours", "3"); time.sleep(.8); pg.reload(); pg.wait_for_selector("#c-hours", timeout=15000) if pg.evaluate("location.hash") == "#calc" else None
        pg.evaluate("show('calc')"); pg.wait_for_selector("#c-hours"); check("calc_remembered", pg.input_value("#c-hours") == "3")
        shot(pg, "calculator-1440.png")
        pg.goto("http://127.0.0.1:%d/calc.html" % PORT); pg.wait_for_selector("#c-out", timeout=15000); check("calc_html_redirects", pg.evaluate("location.hash") == "#calc")
        # ---- library ----
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); clips(pg)
        check("lib_rows", len(pg.query_selector_all(".clr")) == 10)
        check("lib_no_empty_inputs", pg.locator(".clr [data-f]").count() == 0 and "No slate fields yet" not in pg.inner_text("#lib"))
        check("lib_chips", "Scene 12" in pg.inner_text('.clr[data-k^="1|CLIPS/A001_C001"]'))
        shot(pg, "library-1440.png")
        row = pg.locator('.clr[data-k^="1|CLIPS/A001_C003"]')
        row.locator("[data-open]").click(); row.locator('[data-f="scene"]').fill("44"); row.locator('[data-f="shot"]').click()
        wf(pg, "document.querySelector('.clr[data-k^=\"1|CLIPS/A001_C003\"]').textContent.includes('Scene 44')")
        def reopen():      # the row closes itself after a save now (it redraws closed): open it again, as a person would, to read the by-line / use its fields
            if not row.locator("[data-by]").count(): row.locator("[data-open]").click(); pg.wait_for_selector(".clr[data-k^=\"1|CLIPS/A001_C003\"] [data-by]")
        reopen()
        check("inline_saved", lib()["CLIPS/A001_C003.mov"]["user"]["scene"]["v"] == "44")
        check("undo_message_named", "Scene set to 44 on A001_C003" in pg.inner_text("#undo") and "null" not in pg.inner_text("#undo"), pg.inner_text("#undo"))
        check("by_line_this_mac", "MacBook (this Mac)" in row.locator("[data-by]").inner_text())
        pg.locator('.clr[data-k^="1|CLIPS/A001_C001"]').locator("[data-open]").click(); time.sleep(.3)
        check("by_line_other_mac", "Mac mini" in pg.locator('.clr[data-k^="1|CLIPS/A001_C001"] [data-by]').inner_text())
        row.locator('[data-rate="3"]').click(); time.sleep(.4); row.locator('[data-flag]').click(); time.sleep(.5)
        u = lib()["CLIPS/A001_C003.mov"]["user"]; check("rating_flag", u["rating"]["v"] == 3 and u["flag"]["v"] is True)
        check("one_message_at_a_time", pg.is_visible("#undo") and not pg.evaluate("document.querySelector('#toast').classList.contains('on')"))
        pg.click("#undo-go"); time.sleep(.6); check("inline_undo", lib()["CLIPS/A001_C003.mov"]["user"]["flag"]["v"] is False)
        reopen()
        row.locator('[data-f="label"]').select_option("Blue"); time.sleep(.5); check("label", lib()["CLIPS/A001_C003.mov"]["user"]["label"]["v"] == "Blue")
        pg.fill("#lq", "zzzz-nothing"); pg.wait_for_selector("[data-lclear]"); check("search_empty_state", "No clips match" in pg.inner_text("#lib")); pg.click("[data-lclear]"); pg.wait_for_selector(".clr")
        pg.click("#lgrid"); time.sleep(.3); check("grid_view", pg.locator("#lib.lib-grid").count() == 1); shot(pg, "library-grid-1440.png"); pg.click("#lgrid")
        pg.locator('.clr[data-k^="1|CLIPS/A001_C004"] [data-sel]').check(); pg.locator('.clr[data-k^="1|CLIPS/A001_C005"] [data-sel]').check(force=True)
        pg.wait_for_selector("#selbar:not([hidden])"); pg.click("#selbar .btn[data-seldrw]"); pg.wait_for_selector('[data-b="scene"]')      # the bulk form moved into the selection drawer (Set fields...)
        pg.fill('[data-b="scene"]', "99"); pg.select_option('[data-b="rating"]', "5")
        pg.click("[data-bapply]"); pg.wait_for_selector("#bmsg.ok"); L = lib()
        check("bulk_set", all(L["CLIPS/A001_C00%d.mov" % n]["user"]["scene"]["v"] == "99" for n in (4, 5)))
        pg.click("#undo-go"); time.sleep(1); check("bulk_undo", lib()["CLIPS/A001_C004.mov"]["user"]["scene"]["v"] == "")
        # ---- export full dialog: mixed fps auto-picked ----
        pg.keyboard.press("Escape"); time.sleep(.5)
        if pg.locator("#selbar [data-bnone]").is_visible(): pg.click("#selbar [data-bnone]")      # the selection drawer and bar of the bulk step above are closed first
        pg.click("#lexport"); pg.wait_for_selector(".dlg"); pg.fill("#x-folder", exports)
        pg.locator('input[name="x-report"][value="ale"]').check(force=True); pg.locator('input[name="x-scope"][value="card"]').check(force=True)
        pg.select_option("#x-card", str(seed["j1"])); time.sleep(.5)
        check("ale_most_common_picked", pg.locator('input[name="x-fps"][value="25"]').is_checked() and "1 clip at 24 fps" in pg.inner_text("#xroot") and "most common" in pg.inner_text("#xroot"))
        pg.click("#x-go"); pg.wait_for_selector("#xmsg.ok", timeout=15000)
        ale = [f for f in os.listdir(exports) if f.endswith(".ale")]; check("ale_written", len(ale) == 1 and "FPS\t25" in open(os.path.join(exports, ale[0])).read())
        pg.keyboard.press("Escape")
        # ---- more / setup ----
        pg.evaluate("show('settings')"); pg.wait_for_selector("#phead .subnav"); check("settings_pages", {"SETUP", "ALERTS", "GROUP", "AGENTS", "SYSTEM"} <= {t.strip().upper() for t in pg.locator("#phead .subnav button").all_inner_texts()}, pg.locator("#phead .subnav button").all_inner_texts())      # Objects and Layout pages were added (7 now)
        shot(pg, "settings-1440.png")
        pg.click('#phead [data-go="setup"]'); pg.wait_for_selector("#rules-host"); time.sleep(.6)
        check("models_folded", pg.locator("details:has(summary:has-text('models we know'))").count() == 1)
        check("rotate_switch_kept", pg.locator("#k-rot").count() == 1 and not pg.is_checked("#k-rot"))
        shot(pg, "setup-1440.png")
        pg.evaluate("DITRules.wizard()");      # the Setup panel now shows the folders summary card (ui/folders.js, tested in ui_folders.py); the wizard dialog stays for agents and this test
        pg.wait_for_selector(".pcard"); time.sleep(.8)
        check("wizard_presets_first", pg.locator(".pcard").count() == 4 and pg.locator("#w-own").get_attribute("open") is None)
        pg.click('.pcard >> nth=0'); wf(pg, "document.querySelector('#w-prev').textContent.includes('D01')")
        pg.click("#w-own summary"); pg.fill("#w-tpl", "{bogus}"); wf(pg, "document.querySelector('#w-why .note.bad')"); check("wizard_bad_token", "unknown token" in pg.inner_text("#w-why"))
        pg.fill("#w-tpl", "{project}/{day}_{date}/{camera}"); wf(pg, "document.querySelector('#w-prev').textContent.includes('D01')")
        pg.screenshot(path=os.path.join(shots, "wizard-1440.png")); pg.click("#w-save"); pg.wait_for_selector("#wmsg.ok"); time.sleep(.5)
        check("wizard_saved", call("GET", "/state")["settings"]["dest_template"] == "{project}/{day}_{date}/{camera}")
        if pg.query_selector(".dlg-bg"): pg.keyboard.press("Escape"); time.sleep(.4)      # the Undo bar sits under the dialog scrim
        pg.click("#undo-go"); time.sleep(.8); check("wizard_undo", call("GET", "/state")["settings"]["dest_template"] == "")
        pg.keyboard.press("Escape")
        pg.fill("#r-res", "2.5"); pg.click("#r-save-res"); pg.wait_for_selector("#r-msg.ok"); check("reserve_saved", call("GET", "/state")["settings"]["reserve_gb"] == 2.5)
        call("POST", "/settings", {"reserve_gb": 0}); more(pg, "system") if False else None
        pg.evaluate("show('alerts')"); time.sleep(.6); pg.click('#phead [data-go="system"]'); pg.wait_for_selector("#ver"); check("system_has_version", "v" in pg.inner_text("#ver"))
        # ---- dark ----
        d = page(1440, 900, "dark"); d.click("#theme"); d.click("#theme"); d.evaluate(FEED); time.sleep(.5); shot(d, "offload-running-dark-1440.png")
        # ---- phone 390 ----
        m = page(390, 844)
        check("bottom_bar", m.evaluate("getComputedStyle(document.querySelector('#tabs')).position") == "fixed")
        m.wait_for_selector("#livemain"); time.sleep(1.2); check("no_hscroll_offload_idle", not hscroll(m)); shot(m, "offload-idle-390.png")
        m.evaluate(FEED); time.sleep(.4); check("no_hscroll_offload_running", not hscroll(m)); shot(m, "offload-running-390.png")
        m.evaluate("show('reports')"); time.sleep(.8); check("no_hscroll_reports", not hscroll(m)); shot(m, "reports-390.png")
        m.click("#mk-open"); m.wait_for_selector("#m-go"); time.sleep(.3); check("no_hscroll_make", not hscroll(m)); shot(m, "make-report-390.png", False); m.keyboard.press("Escape")
        m.evaluate("show('calc')"); m.wait_for_selector("#c-out .big", timeout=15000); time.sleep(.5); check("no_hscroll_calc", not hscroll(m)); shot(m, "calculator-390.png")
        clips(m); time.sleep(.5); check("no_hscroll_library", not hscroll(m)); shot(m, "library-390.png")
        m.locator(".clr [data-open]").first.click(); time.sleep(.3); check("no_hscroll_library_open", not hscroll(m)); shot(m, "library-open-390.png", False)
        m.click("#tab-more"); m.wait_for_selector("#msheet .ms-i"); check("no_hscroll_more", not hscroll(m)); shot(m, "more-390.png")
        m.click('#msheet [data-go="settings"]'); m.wait_for_selector("#phead [data-go=setup]"); m.click('#phead [data-go="setup"]'); m.wait_for_selector("#rules-host"); time.sleep(1.0)
        h = m.evaluate("document.documentElement.scrollHeight"); check("setup_phone_not_huge", h < 9000, h); check("no_hscroll_setup", not hscroll(m)); shot(m, "setup-390.png")
        check("no_native_dialogs", not dialogs, dialogs); real = [e for e in errs if "400 (Bad Request)" not in e]
        check("no_console_errors", not real, real)
        b.close()
    res["chromium_browsers_launched"] = 1
except Exception:
    import traceback; traceback.print_exc(); bad.append('exception')
finally:
    srv.terminate(); time.sleep(1)
    print(json.dumps(res, indent=1)); print("FAILED:", bad); print("scratch (to delete):", root); print("screens:", shots)
    sys.exit(1 if bad else 0)
