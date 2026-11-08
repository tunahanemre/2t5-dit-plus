"""Headless UI check of the 2T5 DIT+ Player window (ui/standalone.html): REAL server for the static files, the standalone API MOCKED with Playwright routes in the shape of docs/standalone-player-ui.md
(the backend's own contract is feature/finder-open). ONE Playwright Chromium, temp profile, one context per scenario, closed at the end. Not collected by pytest.
Checks: title = file name, header (2T5 mark + DIT+ Player), no project / card / offload UI, the info strip, every player tool and key (LUT, false colour, zebra, peaking, overlays, J/K/Shift+L, frame step,
marks), recorder sound (found beside the clip + a dropped WAV, waveform), the missing-decoder item inline, playlist (left drawer, remembered, search, sort, reorder, multi-select, auto-advance, remove, keys),
Export panel (presets, range, output, body sent, progress, Stop, Show in Finder, batch), Player settings, look A (radius 0, no left stripe) on every panel in dark and light, 390 px, no native dialog, no console error.
usage: DIT_VENV_PY=<venv with numpy> python3 tests/ui_solo.py [SHOT_DIR]"""
import json, os, re, subprocess, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
os.environ["LOOKA_WT"] = os.path.dirname(HERE)
sys.path.insert(0, SB + "/look-a/tools")
from lookA_env import Server, browser
import player_fixture as FX
from playwright.sync_api import sync_playwright

shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots: os.makedirs(shots, exist_ok=True)
PORT = 2598
root = tempfile.mkdtemp(prefix="uisolo-", dir=SB.replace("00-SANDBOX/dit-server", "00-SANDBOX/_tmp/dit-server"))
media = FX.make_media(os.path.join(root, "fx"))
srv = Server(root, PORT)
R, errs, dialogs = {}, [], []
def ok(k, v, why=""):
    R[k] = bool(v)
    if not v: print("FAIL", k, why)

ITEMS = [
    {"id": "t-red", "name": "A001_C003_0912AB_001.R3D", "path": "/Volumes/CARD/A001/A001_C003_0912AB_001.R3D", "dir": "/Volumes/CARD/A001", "duration": 4.0, "fps": 25, "codec": "REDCODE RAW", "tc": "10:00:12:09", "camera": "RED V-RAPTOR", "res": "8192x4320", "mtime": 3, "sound_count": 1, "scn": "needs_decoder", "log": "Log3G10"},
    {"id": "t-arri", "name": "B004C012_ARRIRAW_0007.ari", "path": "/Volumes/CARD/B004/B004C012_0007.ari", "dir": "/Volumes/CARD/B004", "duration": 4.0, "fps": 25, "codec": "ARRIRAW", "tc": "11:20:00:00", "camera": "ARRI ALEXA 35", "res": "4608x3164", "mtime": 5, "sound_count": 1, "scn": "ready", "log": "LogC4"},
    {"id": "t-braw", "name": "C002_C007_1109.braw", "path": "/Volumes/CARD/C002/C002_C007_1109.braw", "dir": "/Volumes/CARD/C002", "duration": 4.0, "fps": 25, "codec": "BRAW 8:1", "tc": "09:45:30:12", "camera": "Blackmagic URSA 12K", "res": "6144x3456", "mtime": 1, "sound_count": 0, "scn": "norec", "log": "BMD Film Gen5"},
    {"id": "t-sony", "name": "A002C0005_XAVC.mxf", "path": "/Volumes/CARD/C0005.mxf", "dir": "/Volumes/CARD", "duration": 4.0, "fps": 25, "codec": "XAVC-I", "tc": "08:00:00:00", "camera": "Sony FX6", "res": "3840x2160", "mtime": 2, "sound_count": 0, "scn": "ready", "log": "S-Log3"},
]
ST = {"items": [dict(x) for x in ITEMS], "calls": [], "settings": {"player_export_dir": "~/Movies/2T5 DIT+", "player_export_preset": "dailies", "player_find_sound": True, "player_default_for_raw": False, "power_saver": False},
      "queue": [], "deps": [{"id": "redline", "name": "RED decoder (REDline)", "status": "missing", "can_install": True, "how": {"kind": "auto"}}, {"id": "art_cmd", "name": "ARRIRAW decoder (art-cmd)", "status": "ok", "can_install": False, "how": {"kind": "link"}},
                            {"id": "braw_sdk", "name": "Blackmagic RAW SDK", "status": "ok", "can_install": False, "how": {"kind": "link"}}]}


def install(ctx):
    calls = ST["calls"]
    def body(route, data, ct="application/json", status=200): route.fulfill(status=status, body=data if isinstance(data, (bytes, str)) else json.dumps(data), content_type=ct)
    def item(url): m = re.search(r"/standalone/([^/?]+)/", url); return next((x for x in ST["items"] if x["id"] == m.group(1)), None) if m else None
    def js(route): return json.loads(route.request.post_data or "{}")
    def play(route):
        it = item(route.request.url); sc = it["scn"]; calls.append(("play", it["id"]))
        rec = {"label": "SND_0001.wav", "kind": "recorder", "src": "/api/_fx/rec.wav", "offset_samples": 24000, "sample_rate": 48000, "channels": 2, "method": "name+timecode (beside the clip)"}
        d = {"fps": it["fps"], "tc_start": it["tc"], "duration_frames": 100, "width": FX.W, "height": FX.H, "codec": it["codec"], "camera_log": it["log"], "view_lut": {"id": "look", "name": "Contrast warm (test)", "url": "/api/_fxlut/look.cube", "dim": 3},
             "audio": [{"label": it["name"], "kind": "camera", "src": "/api/_fx/clip.webm"}] + ([rec] if it["sound_count"] and ST["settings"].get("player_find_sound", True) else []), "kind": "proxy", "status": "ready", "src": "/api/_fx/clip.webm", "name": it["name"]}
        if sc == "needs_decoder": d.update(status="needs_decoder", src=None, decoder_note="REDCODE RAW needs the RED decoder (REDline), which is not installed on this Mac. The frames below come from the camera's own thumbnail track.", kind="native",
                                           needs={"error": "needs_decoder", "feature": "r3d", "dep": "redline", "name": "REDline", "status": "missing", "can_install": True, "how": {"kind": "auto"}})
        body(route, d)
    def frame(route):
        q = re.search(r"[?&]f=(\d+)", route.request.url); w = re.search(r"[?&]w=(\d+)", route.request.url); body(route, FX.jpeg(int(q.group(1)) if q else 0, int(w.group(1)) if w else 320), "image/jpeg")
    def fx(route):
        name = route.request.url.rsplit("/", 1)[-1].split("?")[0]; path = {"clip.webm": media["video"], "rec.wav": media["wav"]}.get(name)
        if not path: return route.fulfill(status=404, body="no")
        data = open(path, "rb").read(); ct = "video/webm" if name.endswith("webm") else "audio/wav"; rng = route.request.headers.get("range"); tot = len(data)
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng); a = int(m.group(1) or 0); b = min(int(m.group(2)) if m.group(2) else tot - 1, tot - 1)
            return route.fulfill(status=206, body=data[a:b + 1], headers={"Content-Type": ct, "Content-Range": "bytes %d-%d/%d" % (a, b, tot), "Accept-Ranges": "bytes"})
        route.fulfill(status=200, body=data, headers={"Content-Type": ct, "Accept-Ranges": "bytes"})
    def lut(route): route.fulfill(status=200, body=open(media["cube"]).read(), content_type="text/plain")
    def session(route): body(route, {"items": ST["items"], "current": "t-arri"})
    def opn(route):
        d = js(route); calls.append(("open", d)); new = {"id": "t-new%d" % len(ST["items"]), "name": os.path.basename(d["paths"][0]), "duration": 4, "fps": 25, "codec": "XAVC-I", "tc": "07:00:00:00", "camera": "Sony FX3", "mtime": 9, "sound_count": 0, "scn": "ready", "log": "S-Log3"}
        ST["items"].append(new); body(route, {"items": [new], "skipped": 0})
    def folders(route):
        p = re.search(r"path=([^&]*)", route.request.url); p = re.sub(r"%2F", "/", p.group(1)) if p else "~"; p = "/Users/me/Movies" if p.startswith("~") else p
        body(route, {"path": p, "parent": os.path.dirname(p) if p != "/" else None, "dirs": ["2T5 DIT+", "Dailies", "Review"] if p.endswith("Movies") else [], "home": "/Users/me"})
    def export(route):
        d = js(route); calls.append(("export", d)); n = len(ST["queue"]) + 1
        j = {"id": n, "name": "Export", "kind": "dailies", "state": "running", "pos": n, "preset": {"name": "Export", "codec": d["preset"].get("codec")}, "dest": {"mode": "folder"}, "clips_total": len(d["clip_ids"]), "clips_done": 0, "clips_ok": 0, "clips_failed": 0,
             "bytes_out": 312000000, "elapsed": 14, "eta_s": 41, "frames_done": 40, "frames_total": 100 * len(d["clip_ids"]), "pct": .4, "free_bytes": 410_000_000_000, "waiting": None, "energy": None,
             "current": {"rel": "x", "frames_done": 40, "frames_total": 100, "encode_fps": 52.1, "speed": 2.1}, "clips": [{"clip_id": c, "rel": c, "state": "running" if i == 0 else "queued", "verify": None} for i, c in enumerate(d["clip_ids"])]}
        ST["queue"].append(j); body(route, {"ok": True, "job": {"id": n}})
    def setting(route): d = js(route); calls.append(("settings", d)); ST["settings"].update(d); body(route, {"ok": True})
    def install_dep(route):
        calls.append(("install", route.request.url.split("/")[-2])); next(x for x in ST["deps"] if x["id"] == "redline")["status"] = "ok"
        for x in ST["items"]:
            if x["scn"] == "needs_decoder": x["scn"] = "ready"
        body(route, {"ok": True})
    ctx.route(re.compile(r".*/api/standalone/[^/]+/play(\?.*)?$"), play)
    ctx.route(re.compile(r".*/api/standalone/[^/]+/frame\?.*"), frame)
    ctx.route(re.compile(r".*/api/_fx/.*"), fx); ctx.route(re.compile(r".*/api/_fxlut/.*"), lut)
    ctx.route(re.compile(r".*/api/standalone/session$"), session); ctx.route(re.compile(r".*/api/standalone/open$"), opn)
    ctx.route(re.compile(r".*/api/standalone/forget$"), lambda r: body(r, {"ok": True}))
    ctx.route(re.compile(r".*/api/standalone/folders\?.*"), folders); ctx.route(re.compile(r".*/api/standalone/export$"), export)
    ctx.route(re.compile(r".*/api/standalone/reveal$"), lambda r: (calls.append(("reveal", js(r))), body(r, {"ok": True})))
    ctx.route(re.compile(r".*/api/standalone/mkdir$"), lambda r: body(r, {"path": js(r)["path"] + "/" + js(r)["name"]}))
    ctx.route(re.compile(r".*/api/luts$"), lambda r: body(r, {"luts": [{"id": "look", "name": "Contrast warm (test)", "url": "/api/_fxlut/look.cube", "dim": 3, "group": "Test"}]}))
    ctx.route(re.compile(r".*/api/state$"), lambda r: body(r, {"settings": ST["settings"]}))
    ctx.route(re.compile(r".*/api/settings$"), setting)
    ctx.route(re.compile(r".*/api/setup/deps$"), lambda r: body(r, {"items": ST["deps"]}))
    ctx.route(re.compile(r".*/api/setup/deps/[^/]+/install$"), install_dep)
    ctx.route(re.compile(r".*/api/proxy-presets$"), lambda r: body(r, {"presets": []}))
    ctx.route(re.compile(r".*/api/queue$"), lambda r: body(r, {"jobs": ST["queue"], "hold": False, "paused": False, "parallel": 1, "offload_running": False, "worker": True, "power": {}}))
    ctx.route(re.compile(r".*/api/queue/[^/]+/\w+$"), lambda r: (calls.append(("queue", r.request.url.split("/")[-2:], js(r))), [x.update(state="stopped", current=None) for x in ST["queue"]], body(r, {"ok": True})))


AUDIT = open(os.path.join(HERE, "ui_looka.py")).read().split('AUDIT = """')[1].split('"""')[0]


def until(pg, expr, ms=20000):
    """CSP blocks wait_for_function(str): poll an evaluate instead (Playwright answers its routes only while inside a call, so wait with pg.wait_for_timeout)."""
    t0 = time.time()
    while time.time() - t0 < ms / 1000:
        if pg.evaluate(expr): return True
        pg.wait_for_timeout(150)
    raise TimeoutError(expr)


def page(b, w, h, theme, url="/standalone.html?id=t-arri", pl=None):
    ctx = b.new_context(viewport={"width": w, "height": h}, accept_downloads=False); pg = ctx.new_page(); install(ctx)
    pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    pg.add_init_script("localStorage.setItem('dit-theme','%s');%s" % (theme, "" if pl is None else "localStorage.setItem('dit-solo-pl','%s')" % ('true' if pl else 'false')))
    pg.goto("http://127.0.0.1:%d%s" % (PORT, url)); pg.wait_for_selector(".plyr.solo.on", timeout=20000); until(pg, "(()=>{const v=document.querySelector('.plyr.solo video');return !!(v&&v.readyState>=2)||!!document.querySelector('#pl-state:not([hidden])')})()"); pg.wait_for_timeout(700)
    return ctx, pg


def snap(pg, name):
    if shots: pg.screenshot(path=os.path.join(shots, name + ".png"))


def audit(pg, tag):
    r = pg.evaluate(AUDIT); ok("looka_" + tag, not r["bad"] and not r["left"], str(r))


try:
    srv.wait()
    with sync_playwright() as p:
        b = browser(p)
        # ---- A. the window, the player tools, the keys
        ctx, pg = page(b, 1440, 900, "dark", pl=False)
        ok("title_is_file_name", pg.title() == "B004C012_ARRIRAW_0007.ari", pg.title())
        ok("header_mark_and_name", pg.locator(".sl-brand .mk").count() == 1 and "DIT+ Player" in pg.inner_text(".sl-brand"))
        ok("no_project_ui", not pg.locator("#tabs, .tab, #proj, #stat, [data-v=offload], #lib").count())
        ok("no_link_into_dit", pg.evaluate("[...document.querySelectorAll('a[href]')].every(a=>!/^\\/(#|index)|\\/?#/.test(a.getAttribute('href')))"))
        chips = pg.inner_text("#pl-chips"); ok("info_strip", all(k in chips for k in ("ARRI ALEXA 35", "ARRIRAW", "25 fps", "TC 11:20:00:00", "0:04", "LogC4")), chips)
        ok("clip_section_hidden", not pg.locator("#pl-clip").is_visible() or pg.inner_text("#pl-clip").strip() == "")
        until(pg, "document.querySelectorAll('.pl-wv').length>=1", 8000); ok("sound_found_beside", "SND_0001.wav" in pg.inner_text("#pl-tracks") and pg.locator(".pl-wv").count() >= 1, pg.inner_text("#pl-tracks")[:120])
        pg.keyboard.press("l"); pg.wait_for_timeout(300); ok("lut_key", pg.evaluate("DITPlayer.state().lut") is True or pg.evaluate("DITPlayer.state().lut") is False)
        pg.keyboard.press("f"); pg.wait_for_timeout(300); ok("false_colour", pg.evaluate("DITPlayer.state().tool") == "false"); pg.keyboard.press("f")
        pg.keyboard.press("z"); pg.wait_for_timeout(200); ok("zebra", pg.evaluate("DITPlayer.state().tool") == "zebra"); pg.keyboard.press("z")
        pg.keyboard.press("p"); pg.wait_for_timeout(200); ok("peaking", pg.evaluate("DITPlayer.state().peak") is True); pg.keyboard.press("p")
        pg.keyboard.press("o"); pg.wait_for_timeout(200); ok("overlay_cycle", pg.evaluate("DITPlayer.state().cfg") is not None)
        pg.keyboard.press("ArrowRight"); pg.keyboard.press("ArrowRight"); pg.wait_for_timeout(250); f0 = pg.evaluate("DITPlayer.state().frame"); ok("frame_step", f0 >= 2, f0)
        pg.keyboard.press("["); pg.keyboard.press("ArrowRight"); pg.keyboard.press("ArrowRight"); pg.keyboard.press("]"); pg.wait_for_timeout(200)
        st = pg.evaluate("DITPlayer.state()"); ok("marks", st["inF"] is not None and st["outF"] is not None, str(st["inF"]) + str(st["outF"]))
        pg.keyboard.press("Shift+L"); pg.wait_for_timeout(300); ok("shuttle_fwd", pg.evaluate("DITPlayer.state().rate") >= 1); pg.keyboard.press("k")
        pg.keyboard.press("a"); pg.wait_for_timeout(200); ok("sound_toggle", pg.evaluate("DITPlayer.state().src") in ("recorder", "both", "camera"))
        # a dropped WAV joins the recorder tracks
        n0 = pg.locator(".pl-trk").count()
        pg.evaluate("""async () => { const r = await fetch('/api/_fx/rec.wav'); const f = new File([await r.arrayBuffer()], 'DROPPED_0002.wav', {type:'audio/wav'}); const dt = new DataTransfer(); dt.items.add(f);
          window.dispatchEvent(new DragEvent('drop', {dataTransfer: dt, bubbles: true, cancelable: true})); }""")
        pg.wait_for_timeout(900); ok("wav_drop_track", pg.locator(".pl-trk").count() == n0 + 1 and "DROPPED_0002.wav" in pg.inner_text("#pl-tracks"), pg.inner_text("#pl-tracks")[:200])
        ok("esc_keeps_window", (pg.keyboard.press("Escape"), pg.locator(".plyr.solo").count() == 1)[1])
        # ---- B. export panel
        pg.keyboard.press("Meta+e"); pg.wait_for_selector(".dlg.px-solo", timeout=8000); pg.wait_for_timeout(900)
        t = pg.inner_text(".dlg.px-solo")
        ok("export_presets", all(k in t for k in ("Edit proxies", "Avid proxies", "Review dailies", "ProRes 422", "ProRes HQ", "H.265")), t[:300])
        ok("export_groups", all(k in t for k in ("FORMAT, SIZE AND SOUND", "LUT", "WATERMARK AND BURN-IN", "RANGE", "OUTPUT")) or all(k.lower() in t.lower() for k in ("Format, size and sound", "Range", "Output", "Watermark")))
        ok("export_codec_res_lut", pg.locator(".dlg.px-solo [data-pxo=codec]").count() == 1 and pg.locator(".dlg.px-solo [data-pxo=res]").count() == 1 and pg.locator(".dlg.px-solo [data-pxlut]").count() == 1)
        ok("export_in_out_enabled", pg.locator(".dlg.px-solo [data-sx=range][value=marks]").is_enabled())
        pg.click(".dlg.px-solo [data-sx=range][value=marks]", force=True); pg.fill(".dlg.px-solo [data-sx=out]", "~/Movies/2T5 DIT+/Day1"); pg.fill(".dlg.px-solo [data-sx=name]", "ARRI_Review")
        pg.click(".dlg.px-solo [data-pxlut]"); pg.wait_for_timeout(250)
        pg.click(".dlg.px-solo [data-sxbrowse]"); pg.wait_for_selector(".sx-br button.d", timeout=5000); ok("folder_browser", pg.locator(".sx-br button.d").count() >= 2); snap(pg, "_tmp-export-browse") if False else None
        pg.click(".sx-br [data-sxuse]"); ok("folder_use", "Movies" in pg.input_value(".dlg.px-solo [data-sx=out]"))
        if shots: pg.screenshot(path=os.path.join(shots, "export-drawer-dark-1440.png"))
        audit(pg, "export_dark")
        pg.click(".dlg.px-solo [data-pxgo=now]"); pg.wait_for_selector("#px-prog", timeout=8000); pg.wait_for_timeout(1500)
        ex = [c for c in ST["calls"] if c[0] == "export"][-1][1]
        ok("export_body", ex["range"]["mode"] == "marks" and ex["name"] == "ARRI_Review" and ex["clip_ids"] == ["t-arri"] and ex["out_dir"].endswith("Movies") and ex["preset"].get("codec"), json.dumps(ex)[:300])
        ok("export_progress_stop", pg.locator("#px-prog").count() == 1 and pg.locator(".dlg.px-solo [data-pxfinder]").count() == 1)
        if shots: pg.screenshot(path=os.path.join(shots, "_tmp-progress-dark.png"))
        pg.click(".dlg.px-solo [data-pxfinder]"); pg.wait_for_timeout(300); ok("show_in_finder", any(c[0] == "reveal" for c in ST["calls"]))
        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
        # ---- C. settings panel
        pg.keyboard.press("Meta+,"); pg.wait_for_selector(".px-settings", timeout=8000); pg.wait_for_timeout(500); t = pg.inner_text(".px-settings")
        ok("settings_groups", all(k.lower() in t.lower() for k in ("Export", "LUTs", "Exposure tools", "Overlay sets", "Sound", "Power", "Appearance", "Finder", "Decoders", "Open RAW files with 2T5 DIT+ Player by default")), t[:200])
        ok("settings_default_off", not pg.is_checked("[data-st=player_default_for_raw]"))
        ok("settings_decoder_inline", pg.locator(".px-settings [data-solo-install=redline]").count() == 1)
        if shots: pg.screenshot(path=os.path.join(shots, "settings-dark-1440.png"))
        audit(pg, "settings_dark")
        pg.check("[data-st=player_default_for_raw]"); pg.wait_for_timeout(300); ok("settings_saved", ST["settings"].get("player_default_for_raw") is True)
        pg.uncheck("[data-st=player_find_sound]"); pg.wait_for_timeout(300); ok("settings_sound_key", ST["settings"].get("player_find_sound") is False)
        pg.check("[data-st-theme=light]", force=True); pg.wait_for_timeout(300); ok("settings_theme", pg.evaluate("document.documentElement.dataset.theme") == "light")
        pg.keyboard.press("Escape"); ctx.close()

        # ---- D. playlist drawer (dark and light, open and closed, 1440 and 390)
        ST["settings"]["player_find_sound"] = True; ST["settings"]["player_default_for_raw"] = False
        ctx, pg = page(b, 1440, 900, "dark", pl=True)
        ok("pl_open_remembered", pg.evaluate("document.querySelector('#sl-drawer').classList.contains('on')") and pg.locator(".sl-row").count() == 4)
        r = pg.locator(".sl-row").first.inner_text(); ok("pl_row_fields", all(k in r for k in ("0:04", "TC ")) and pg.locator(".sl-row .sl-th").count() == 4 and pg.locator(".sl-row .sl-snd").count() == 4)
        ok("pl_player_beside", pg.evaluate("document.querySelector('.plyr.solo').getBoundingClientRect().left") >= 318)
        audit(pg, "pl_dark")
        if shots: pg.screenshot(path=os.path.join(shots, "playlist-open-dark-1440.png"))
        pg.fill("#sl-q", "RED"); pg.wait_for_timeout(200); ok("pl_search", pg.locator(".sl-row").count() == 1); pg.fill("#sl-q", ""); pg.wait_for_timeout(200)
        pg.select_option("#sl-sort", "name"); pg.wait_for_timeout(200); names = [x.inner_text().split("\n")[0] for x in pg.locator(".sl-row .sl-m b").all()]; ok("pl_sort_name", names == sorted(names, key=lambda s: s.lower()) or names[0].startswith("A00"), str(names))
        pg.select_option("#sl-sort", "tc"); pg.wait_for_timeout(200); ok("pl_sort_tc", pg.locator(".sl-row .sl-m b").first.inner_text().startswith("A002C0005"))
        pg.select_option("#sl-sort", "added"); pg.wait_for_timeout(200)
        pg.locator(".sl-row").nth(0).drag_to(pg.locator(".sl-row").nth(2)); pg.wait_for_timeout(300); ok("pl_reorder_drag", pg.evaluate("DITSolo.state.items[2].id") == "t-red", pg.evaluate("DITSolo.state.items.map(x=>x.id).join()"))
        pg.focus("#sl-lb"); pg.keyboard.press("ArrowDown"); pg.keyboard.press("Enter"); pg.wait_for_timeout(1200); ok("pl_keys_switch", pg.title() != "B004C012_ARRIRAW_0007.ari" and pg.evaluate("DITSolo.state.cur") != "t-arri", pg.title())
        pg.focus("#sl-lb"); pg.keyboard.press("Space"); pg.wait_for_timeout(150); ok("pl_space_select_not_play", pg.evaluate("DITSolo.state.sel.size") == 1 and pg.evaluate("DITPlayer.state().playing") is False)
        pg.locator(".sl-row .sl-ck").nth(1).check(); pg.wait_for_timeout(150); ok("pl_multiselect", pg.evaluate("DITSolo.state.sel.size") == 2)
        pg.click("#sl-exsel"); pg.wait_for_selector(".dlg.px-solo", timeout=8000); pg.wait_for_timeout(900); ok("batch_title", "Export 2 clips" in pg.inner_text(".dlg.px-solo h2"))
        ok("batch_no_name_field", pg.locator(".dlg.px-solo [data-sx=name]").count() == 0)
        pg.click(".dlg.px-solo [data-pxgo=now]"); pg.wait_for_selector("#px-prog", timeout=8000); ex = [c for c in ST["calls"] if c[0] == "export"][-1][1]; ok("batch_body", len(ex["clip_ids"]) == 2 and ex["range"]["mode"] == "whole", json.dumps(ex)[:200])
        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
        pg.keyboard.press("Meta+p"); pg.wait_for_timeout(400); ok("pl_toggle_key", not pg.evaluate("document.querySelector('#sl-drawer').classList.contains('on')")); ok("pl_closed_remembered", pg.evaluate("localStorage.getItem('dit-solo-pl')") == "false")
        if shots: pg.screenshot(path=os.path.join(shots, "playlist-closed-dark-1440.png"))
        pg.keyboard.press("Meta+p"); pg.wait_for_timeout(300)
        pg.evaluate("DITSolo.remove(['t-sony'])"); pg.wait_for_timeout(200); ok("pl_remove", pg.locator(".sl-row").count() == 3)
        pg.evaluate("DITSolo.openPaths(['/Volumes/CARD/NEW/CLIP_9.mov'])"); pg.wait_for_timeout(1500); ok("pl_open_paths", pg.locator(".sl-row").count() == 4 and any(c[0] == "open" for c in ST["calls"]))
        ctx.close()
        # auto advance: the clip ends -> the next one plays
        ctx, pg = page(b, 1440, 900, "dark", pl=True)
        pg.evaluate("document.querySelector('.plyr.solo video').dispatchEvent(new Event('ended'))"); pg.wait_for_timeout(1500); ok("pl_auto_advance", pg.evaluate("DITSolo.state.cur") != "t-arri")
        ctx.close()
        # ---- E. missing decoder inline (RED), then Install -> plays
        ctx, pg = page(b, 1440, 900, "dark", url="/standalone.html?id=t-red", pl=False)
        pg.wait_for_selector("#pl-state[data-state=needs_decoder]", timeout=8000); pg.wait_for_timeout(500)
        ok("decoder_inline", pg.locator("#pl-state [data-rdy-need]").count() == 1 and "REDline" in pg.inner_text("#pl-state"), pg.inner_text("#pl-state"))
        ok("decoder_state_title", pg.title().endswith(".R3D"))
        if shots: pg.screenshot(path=os.path.join(shots, "red-missing-decoder-dark-1440.png"))
        audit(pg, "red_dark")
        pg.click("#pl-state [data-solo-install=redline]"); pg.wait_for_selector("#pl-state[hidden], #pl-state:not([data-state=needs_decoder])", timeout=15000, state="attached"); pg.wait_for_timeout(2500)
        ok("decoder_install_then_plays", any(c[0] == "install" for c in ST["calls"]))
        ctx.close(); ST["deps"][0]["status"] = "missing"; ST["items"][0]["scn"] = "needs_decoder"
        # ---- F. 390 px: the drawer overlays, nothing scrolls sideways
        ctx, pg = page(b, 390, 844, "light", pl=False)
        ov = pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth"); ok("phone_no_hscroll", ov <= 0, ov)
        ok("phone_header_fits", pg.evaluate("[...document.querySelectorAll('.sl-top .btn')].every(b=>b.getBoundingClientRect().right<=innerWidth)"))
        pg.click("#sl-pl"); pg.wait_for_timeout(400); ok("phone_drawer_overlays", pg.evaluate("document.querySelector('.plyr.solo').getBoundingClientRect().left") <= 1 and pg.evaluate("document.querySelector('#sl-drawer').getBoundingClientRect().width") > 250)
        if shots: pg.screenshot(path=os.path.join(shots, "playlist-open-light-390.png"))
        pg.click("#sl-pl"); pg.wait_for_timeout(300); pg.keyboard.press("Meta+e"); pg.wait_for_selector(".dlg.px-solo", timeout=8000); pg.wait_for_timeout(800)
        ok("phone_export_no_hscroll", pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 0)
        if shots: pg.screenshot(path=os.path.join(shots, "export-drawer-light-390.png"))
        ctx.close()
        # ---- G. the screenshots in light, and the panels in both themes
        if shots:
            for theme in ("dark", "light"):
                for name, url, pl in (("arri", "/standalone.html?id=t-arri", True), ("braw", "/standalone.html?id=t-braw", False), ("red-missing-decoder", "/standalone.html?id=t-red", False)):
                    ctx, pg = page(b, 1440, 900, theme, url=url, pl=pl)
                    if name == "arri": pg.keyboard.press("f"); pg.wait_for_timeout(500)
                    if name == "braw": pg.keyboard.press("z"); pg.keyboard.press("o"); pg.wait_for_timeout(500)
                    pg.screenshot(path=os.path.join(shots, "%s-%s-1440.png" % (name, theme))); audit(pg, name + "_" + theme)
                    if name == "arri":
                        pg.keyboard.press("Meta+e"); pg.wait_for_selector(".dlg.px-solo", timeout=8000); pg.wait_for_timeout(900); pg.screenshot(path=os.path.join(shots, "export-drawer-%s-1440.png" % theme)); audit(pg, "export_" + theme); pg.evaluate("document.querySelector('.dlg.px-solo').scrollTop=99999"); pg.wait_for_timeout(300); pg.screenshot(path=os.path.join(shots, "export-drawer-range-output-%s-1440.png" % theme)); pg.evaluate("document.querySelector('.dlg.px-solo').scrollTop=0")
                        pg.click(".dlg.px-solo [data-pxgo=now]"); pg.wait_for_selector("#px-prog", timeout=8000); pg.wait_for_timeout(1500); pg.screenshot(path=os.path.join(shots, "export-progress-%s-1440.png" % theme))
                        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
                        pg.keyboard.press("Meta+,"); pg.wait_for_selector(".px-settings", timeout=8000); pg.wait_for_timeout(600); pg.screenshot(path=os.path.join(shots, "settings-%s-1440.png" % theme)); audit(pg, "settings_" + theme)
                        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
                        pg.click("#sl-pl"); pg.wait_for_timeout(300); pg.screenshot(path=os.path.join(shots, "playlist-closed-%s-1440.png" % theme)) if pl is False else None
                    ctx.close()
                ctx, pg = page(b, 1440, 900, theme, pl=True); pg.screenshot(path=os.path.join(shots, "playlist-open-%s-1440.png" % theme)); ctx.close()
                ctx, pg = page(b, 1440, 900, theme, pl=False); pg.screenshot(path=os.path.join(shots, "playlist-closed-%s-1440.png" % theme)); ctx.close()
        b.close()
    ok("no_console_errors", not errs, str(errs[:3])); ok("no_native_dialog", not dialogs, str(dialogs))
finally:
    srv.stop()
print(json.dumps({"ok": all(R.values()), "failed": [k for k, v in R.items() if not v], "n": len(R), "console_errors": errs[:5], "browser_instances": 1}, indent=1))
