"""Headless UI check of the 2T5 DIT+ Player window (ui/standalone.html): REAL server for the static files, the standalone API MOCKED with Playwright routes in the shape of docs/standalone-player.md of
feature/finder-open (read at commit 0e27124). ONE Playwright Chromium, temp profile, one context per scenario, closed at the end. Not collected by pytest.
Checks: title = file name, header (2T5 mark + DIT+ Player), no project / card / offload UI, the info strip, every player tool and key (LUT, false colour, zebra, peaking, overlays, J/K/Shift+L, frame step,
marks), recorder sound (found beside the clip, a candidate attached, a dropped WAV, waveform), the missing-decoder item inline, playlist (left drawer, remembered, search, sort, reorder saved to the service,
multi-select, auto-advance, remove, keys), Export panel (presets, range, output, the body sent per route, progress, Stop, Show in Finder, batch, the shell's folder dialog), Player settings (the contract's keys,
Finder default), look A (radius 0, no left stripe) on every panel in dark and light, 390 px, no native dialog, no console error.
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
PORT = int(os.environ.get("DIT_TEST_PORT", 2598))
root = tempfile.mkdtemp(prefix="uisolo-", dir=SB.replace("00-SANDBOX/dit-server", "00-SANDBOX/_tmp/dit-server"))
media = FX.make_media(os.path.join(root, "fx"))
srv = Server(root, PORT)
R, errs, dialogs = {}, [], []
RED, ARRI, BRAW, SONY = "1111aaaa00000001", "2222bbbb00000002", "3333cccc00000003", "4444dddd00000004"
def ok(k, v, why=""):
    R[k] = bool(v)
    if not v: print("FAIL", k, why)

def mk(i, name, fam, codec, tc, cam, w, h, status="ok", needs=None, added=0, log="LogC4", snd=0):
    return {"id": i, "name": name, "dir": "/Volumes/CARD/" + i[:4], "files": [{"name": name, "size": 123456789}], "family": fam, "fps": 25, "frames": 100, "duration_s": 4.0, "width": w, "height": h, "codec": codec, "tc_start": tc, "camera": cam, "reel": "A001",
            "size": 123456789, "status": status, "needs": needs, "thumb": "/api/standalone/%s/thumb?w=160" % i, "added": added, "_log": log, "_snd": snd}
GATE = {"error": "needs_decoder", "feature": "r3d", "dep": "redline", "name": "REDline", "status": "missing", "required": False, "message": "REDCODE needs REDline", "how": {"kind": "auto", "label": "Install"}, "can_install": True}
ITEMS = [mk(RED, "A001_C003_0912AB_001.R3D", "r3d", "REDCODE RAW", "10:00:12:09", "RED V-RAPTOR", 8192, 4320, "needs_decoder", GATE, 3, "Log3G10", 1),
         mk(ARRI, "B004C012_ARRIRAW_0007.ari", "arri", "ARRIRAW", "11:20:00:00", "ARRI ALEXA 35", 4608, 3164, added=5, snd=1),
         mk(BRAW, "C002_C007_1109.braw", "braw", "BRAW 8:1", "09:45:30:12", "Blackmagic URSA 12K", 6144, 3456, added=1, log="BMD Film Gen5"),
         mk(SONY, "A002C0005_XAVC.mxf", "ffmpeg", "XAVC-I", "08:00:00:00", "Sony FX6", 3840, 2160, added=2, log="S-Log3")]
BUILTIN = [{"id": "edit", "name": "Edit proxies", "codec": "prores_proxy", "res": {"mode": "half"}, "audio": "camera", "lut": {"on": False}, "tc_track": {"mode": "source"}, "tc_burn": {"mode": "off"}, "watermark": {"on": False, "items": []}},
           {"id": "avid", "name": "Avid proxies", "codec": "dnxhr_lb", "res": {"mode": "half"}, "audio": "camera", "lut": {"on": False}, "tc_track": {"mode": "source"}, "tc_burn": {"mode": "off"}, "watermark": {"on": False, "items": []}, "avid": True},
           {"id": "dailies", "name": "Review dailies", "codec": "h264", "res": {"mode": "width", "value": 1920}, "audio": "synced", "lut": {"on": True, "source": "auto"}, "tc_track": {"mode": "source"}, "tc_burn": {"mode": "off"}, "watermark": {"on": False, "items": []}}]
ST = {"items": [dict(x) for x in ITEMS], "calls": [], "current": ARRI, "queue": [],
      "settings": {"export_dir": "~/Movies/2T5 DIT+", "default_preset": "dailies", "lut_library_dir": "", "default_lut": "auto", "zebra": {"hi_pct": 95, "lo_pct": 5}, "false_color": {"scale": "ire", "clip_pct": 100}, "overlays": [], "sibling_sound": True,
                   "power_saver": {"on": False, "auto": True, "floor_pct": 30}, "theme": "dark", "open_raw_by_default": False, "make_proxies": False},
      "finder": {"enabled": False, "types": [{"uti": "com.red.r3d", "label": "RED", "handler": "-", "previous": None}], "player_installed": True, "player_bundle_id": "com.2t5.dit-plus-player"},
      "gates": {"r3d": GATE, "arri": None, "braw": None, "video_tools": None}, "attached": {}, "last_used": "dailies"}


def install(ctx):
    calls = ST["calls"]
    def body(route, data, ct="application/json", status=200): route.fulfill(status=status, body=data if isinstance(data, (bytes, str)) else json.dumps(data), content_type=ct)
    def item(url): m = re.search(r"/standalone/([0-9a-f]{16})/", url); return next((x for x in ST["items"] if x["id"] == m.group(1)), None) if m else None
    def js(route): return json.loads(route.request.post_data or "{}")
    def pub(x): return {k: v for k, v in x.items() if not k.startswith("_")}
    def play(route):
        it = item(route.request.url); calls.append(("play", it["id"]))
        rec = {"aid": "a1", "label": "SND_0001.wav", "kind": "recorder", "src": "/api/_fx/rec.wav", "offset_samples": 24000, "sample_rate": 48000, "channels": 2, "method": "name+timecode (beside the clip)"}
        aud = [{"label": it["name"], "kind": "camera", "src": "/api/_fx/clip.webm"}] + ([rec] if it["_snd"] and ST["settings"]["sibling_sound"] else []) + ST["attached"].get(it["id"], [])
        d = {"fps": 25, "tc_start": it["tc_start"], "duration_frames": 100, "width": FX.W, "height": FX.H, "codec": it["codec"], "camera_log": it["_log"], "view_lut": {"id": "look", "name": "Contrast warm (test)", "url": "/api/_fxlut/look.cube", "dim": 3},
             "audio": aud, "kind": "proxy", "status": "ready", "src": "/api/_fx/clip.webm", "standalone": True, "id": it["id"], "path_name": it["name"], "family": it["family"]}
        if it["status"] == "needs_decoder": d.update(status="needs_decoder", src=None, kind="native", decoder_note="REDCODE RAW needs the RED decoder (REDline), which is not installed on this Mac. The frames below come from the camera's own thumbnail track.", needs=GATE)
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
    def playlist(route):
        if route.request.method == "POST":
            d = js(route); calls.append(("playlist", d))
            if d.get("order"): ST["items"].sort(key=lambda x: d["order"].index(x["id"]) if x["id"] in d["order"] else 99)
            if d.get("current"): ST["current"] = d["current"]
            return body(route, {"ok": True})
        body(route, {"items": [pub(x) for x in ST["items"]], "current": ST["current"], "session": "s1", "last_session_available": False})
    def opn(route):
        d = js(route); calls.append(("open", d)); n = "5555eeee%08x" % len(ST["items"]); new = mk(n, os.path.basename(d["paths"][0]), "ffmpeg", "XAVC-I", "07:00:00:00", "Sony FX3", 3840, 2160, added=9, log="S-Log3")
        ST["items"].append(new); ST["current"] = n; body(route, {"ok": True, "added": [pub(new)], "existing": [], "skipped": [], "current": n})
    def remove(route): d = js(route); calls.append(("remove", d)); ST["items"] = [x for x in ST["items"] if x["id"] not in d["ids"]]; body(route, {"ok": True})
    def sound(route):
        it = item(route.request.url)
        if route.request.method == "POST":
            d = js(route); calls.append(("sound", d)); rec = {"aid": "a2", "label": "CAND_0002.wav", "kind": "recorder", "src": "/api/_fx/rec.wav", "offset_samples": 0, "sample_rate": 48000, "channels": 2, "method": "manual"}
            ST["attached"].setdefault(it["id"], []).append(rec); return body(route, {"ok": True, "attached": [rec]})
        att = [{"aid": "a1", "label": "SND_0001.wav", "kind": "recorder", "src": "/api/_fx/rec.wav", "offset_samples": 24000, "sample_rate": 48000, "method": "name+timecode"}] if it["_snd"] and ST["settings"]["sibling_sound"] else []
        cand = [] if it["_snd"] == 0 or any(a["aid"] == "a2" for a in ST["attached"].get(it["id"], [])) else [{"aid": "a2", "name": "CAND_0002.wav", "kind": "recorder", "method": "timecode overlap", "offset_samples": 0, "confidence": .82, "why": "same take time"}]
        body(route, {"attached": att + ST["attached"].get(it["id"], []), "candidates": cand, "searched": ["/Volumes/CARD/x"]})
    def presets(route):
        if route.request.method == "POST": d = js(route); calls.append(("presets", d)); return body(route, {"ok": True, "preset": dict(d["preset"], id="u-" + d["name"].lower(), name=d["name"])})
        body(route, {"builtin": BUILTIN, "custom": [], "last_used": ST["last_used"], "default": "dailies"})
    def export(route):
        d = js(route); url = route.request.url; calls.append(("export", url.split("/api")[1], d)); ids = d.get("ids") or [re.search(r"standalone/([0-9a-f]{16})/export", url).group(1)]
        for i in ids: ST["queue"].append({"id": "j%d" % (len(ST["queue"]) + 1), "clip_id": i, "name": next(x["name"] for x in ST["items"] if x["id"] == i), "state": "running", "pct": .4, "eta_s": 41, "out": "/Users/me/Movies/2T5 DIT+/x.mov", "bytes": 312000000, "waiting": None, "verify": None, "reason": None, "started": time.time() - 14, "finished": None})
        body(route, {"ok": True, "job": {"id": ST["queue"][-len(ids)]["id"]}, "jobs": [{"id": q["id"]} for q in ST["queue"][-len(ids):]]})
    def exports(route): body(route, {"jobs": ST["queue"], "paused": False})
    def expact(route):
        m = re.search(r"/exports/([^/]+)/(\w+)$", route.request.url); calls.append(("exportact", m.group(1), m.group(2)))
        if m.group(2) == "stop": [q.update(state="stopped") for q in ST["queue"]]
        body(route, {"ok": True})
    def settings(route):
        if route.request.method == "POST":
            d = js(route); bad = [k for k in d if k not in ST["settings"]]
            if bad: return body(route, {"error": "unknown key " + bad[0]}, status=400)
            calls.append(("settings", d)); ST["settings"].update(d)
        body(route, ST["settings"])
    def finder(route):
        if route.request.method == "POST": d = js(route); calls.append(("finder", d)); ST["finder"]["enabled"] = d["enabled"]; ST["settings"]["open_raw_by_default"] = d["enabled"]
        body(route, ST["finder"])
    def install_dep(route):
        calls.append(("install", route.request.url.split("/")[-2])); ST["gates"]["r3d"] = None
        for x in ST["items"]:
            if x["status"] == "needs_decoder": x.update(status="ok", needs=None)
        body(route, {"ok": True})
    ctx.route(re.compile(r".*/api/standalone/[0-9a-f]{16}/play(\?.*)?$"), play)
    ctx.route(re.compile(r".*/api/standalone/[0-9a-f]{16}/(frame|thumb)\?.*"), frame)
    ctx.route(re.compile(r".*/api/_fx/.*"), fx); ctx.route(re.compile(r".*/api/_fxlut/.*"), lambda r: r.fulfill(status=200, body=open(media["cube"]).read(), content_type="text/plain"))
    ctx.route(re.compile(r".*/api/standalone/playlist$"), playlist); ctx.route(re.compile(r".*/api/standalone/open$"), opn); ctx.route(re.compile(r".*/api/standalone/playlist/remove$"), remove)
    ctx.route(re.compile(r".*/api/standalone/playlist/restore$"), lambda r: body(r, {"ok": True}))
    ctx.route(re.compile(r".*/api/standalone/[0-9a-f]{16}/sound(/\w+)?$"), sound)
    ctx.route(re.compile(r".*/api/standalone/[0-9a-f]{16}/luts$"), lambda r: body(r, {"luts": [{"id": "look", "name": "Contrast warm (test)", "url": "/api/_fxlut/look.cube", "dim": 3, "group": "Test"}]}))
    ctx.route(re.compile(r".*/api/standalone/presets$"), presets); ctx.route(re.compile(r".*/api/standalone/presets/last$"), lambda r: (ST.update(last_used=js(r)["id"]), body(r, {"ok": True})))
    ctx.route(re.compile(r".*/api/standalone/([0-9a-f]{16}/)?export$"), export); ctx.route(re.compile(r".*/api/standalone/exports$"), exports); ctx.route(re.compile(r".*/api/standalone/exports/[^/]+/\w+$"), expact)
    ctx.route(re.compile(r".*/api/standalone/settings$"), settings); ctx.route(re.compile(r".*/api/standalone/finder-open$"), finder)
    ctx.route(re.compile(r".*/api/standalone/decoders$"), lambda r: body(r, {"decoders": [], "gates": ST["gates"]}))
    ctx.route(re.compile(r".*/api/standalone/folders\?.*"), lambda r: body(r, {"path": "/Users/me/Movies", "parent": "/Users/me", "dirs": ["2T5 DIT+", "Dailies", "Review"], "home": "/Users/me"}))
    ctx.route(re.compile(r".*/api/setup/deps$"), lambda r: body(r, {"items": [{"id": "redline", "name": "RED decoder (REDline)", "status": "ok" if ST["gates"]["r3d"] is None else "missing"}]}))
    ctx.route(re.compile(r".*/api/setup/deps/[^/]+/install$"), install_dep)


AUDIT = open(os.path.join(HERE, "ui_looka.py")).read().split('AUDIT = """')[1].split('"""')[0]
SHELL = """window.go={main:{Shell:{PickFolder:async(d)=>{window.__picked=(window.__picked||0)+1;return '/Users/me/Movies/Day2'},PickFiles:async()=>['/Volumes/CARD/NEW/CLIP_9.mov'],PickSounds:async()=>['/Volumes/CARD/x/PICK.wav'],PickLutFolder:async()=>'/Users/me/LUTs',Reveal:async()=>{},Quit:async()=>{}}}};"""


def until(pg, expr, ms=20000):
    """CSP blocks wait_for_function(str): poll an evaluate instead (Playwright answers its routes only while inside a call, so wait with pg.wait_for_timeout)."""
    t0 = time.time()
    while time.time() - t0 < ms / 1000:
        if pg.evaluate(expr): return True
        pg.wait_for_timeout(150)
    raise TimeoutError(expr)


def page(b, w, h, theme, url="/standalone.html?id=" + ARRI, pl=None, shell=False):
    ctx = b.new_context(viewport={"width": w, "height": h}, accept_downloads=False); pg = ctx.new_page(); install(ctx)
    pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    pg.add_init_script("localStorage.setItem('dit-theme','%s');localStorage.setItem('dit-solo-theme-local','true');%s%s" % (theme, "" if pl is None else "localStorage.setItem('dit-solo-pl','%s');" % ('true' if pl else 'false'), SHELL if shell else ""))
    pg.goto("http://127.0.0.1:%d%s" % (PORT, url)); pg.wait_for_selector(".plyr.solo.on", timeout=20000)
    until(pg, "(()=>{const v=document.querySelector('.plyr.solo video');return !!(v&&v.readyState>=2)||!!document.querySelector('#pl-state:not([hidden])')})()"); pg.wait_for_timeout(700)
    return ctx, pg


def audit(pg, tag):
    r = pg.evaluate(AUDIT); ok("looka_" + tag, not r["bad"] and not r["left"], str(r))


def last(kind): return [c for c in ST["calls"] if c[0] == kind][-1]


def reset():
    """the mock service back to its first state (a scenario must not leak into the next one or into a screenshot)"""
    ST["items"] = [dict(x) for x in ITEMS]; ST["current"] = ARRI; ST["queue"] = []; ST["attached"] = {}; ST["gates"]["r3d"] = GATE; ST["last_used"] = "dailies"
    ST["settings"].update(export_dir="~/Movies/2T5 DIT+", default_preset="dailies", sibling_sound=True, open_raw_by_default=False, theme="dark", zebra={"hi_pct": 95, "lo_pct": 5}, lut_library_dir="")
    ST["settings"]["power_saver"] = {"on": False, "auto": True, "floor_pct": 30}; ST["finder"]["enabled"] = False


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
        ok("sound_candidate_offered", pg.locator("[data-sfa=a2]").count() == 1, pg.inner_text("#pl-tracks")[-200:])
        pg.click("[data-sfa=a2]"); pg.wait_for_timeout(1500); ok("sound_candidate_attached", any(c[0] == "sound" and c[1].get("aid") == "a2" for c in ST["calls"]) and "CAND_0002.wav" in pg.inner_text("#pl-tracks"), pg.inner_text("#pl-tracks")[:300])
        ok("sound_nudge_for_manual", pg.locator("[data-sfo]").count() == 1)
        pg.keyboard.press("l"); pg.wait_for_timeout(300); ok("lut_key", pg.evaluate("DITPlayer.state().lut") in (True, False))
        # L now opens the LUT chooser and puts the focus in it (a select takes typed letters, so F / Z / P are not tool keys while it has the focus): leave it first
        until(pg, "document.activeElement && document.activeElement.id === 'pl-lutsel'", 3000)
        ok("lut_key_opens_chooser", pg.evaluate("document.activeElement.id") == "pl-lutsel", pg.evaluate("document.activeElement.outerHTML.slice(0,120)")); pg.evaluate("document.activeElement.blur()")
        pg.keyboard.press("f"); pg.wait_for_timeout(300); ok("false_colour", pg.evaluate("DITPlayer.state().tool") == "false"); pg.keyboard.press("f")
        pg.keyboard.press("z"); pg.wait_for_timeout(200); ok("zebra", pg.evaluate("DITPlayer.state().tool") == "zebra"); pg.keyboard.press("z")
        pg.keyboard.press("p"); pg.wait_for_timeout(200); ok("peaking", pg.evaluate("DITPlayer.state().peak") is True); pg.keyboard.press("p")
        pg.click('.pl-tools [data-pl="sq"]'); pg.wait_for_selector(".pl-sqm"); sq_opts = pg.eval_on_selector_all(".pl-sqm [data-sqopt]", "n=>n.map(x=>x.dataset.sqopt)")
        ok("standalone_squeeze_menu_options", sq_opts == ["auto", "1", "1.25", "1.33", "1.5", "1.66", "1.8", "2"], sq_opts)
        pg.click('.pl-sqm [data-sqopt="1.66"]'); pg.wait_for_timeout(250); fr_ = pg.eval_on_selector("#pl-frame", "e=>e.getBoundingClientRect().toJSON()")
        ok("standalone_squeeze_166_shape", abs(fr_["width"] / fr_["height"] - 640 * 1.66 / 360) < .06 and pg.locator(".pl-sqm").count() == 0, fr_)
        pg.click('.pl-tools [data-pl="sq"]'); pg.click('.pl-sqm [data-sqopt="auto"]'); pg.wait_for_timeout(200)
        pg.keyboard.press("o"); pg.wait_for_timeout(200); ok("overlay_cycle", pg.evaluate("DITPlayer.state().cfg") is not None)
        pg.keyboard.press("ArrowRight"); pg.keyboard.press("ArrowRight"); pg.wait_for_timeout(250); f0 = pg.evaluate("DITPlayer.state().frame"); ok("frame_step", f0 >= 2, f0)
        pg.keyboard.press("["); pg.keyboard.press("ArrowRight"); pg.keyboard.press("ArrowRight"); pg.keyboard.press("]"); pg.wait_for_timeout(200)
        st = pg.evaluate("DITPlayer.state()"); ok("marks", st["inF"] is not None and st["outF"] is not None, str(st["inF"]) + str(st["outF"]))
        pg.keyboard.press("Shift+L"); pg.wait_for_timeout(300); ok("shuttle_fwd", pg.evaluate("DITPlayer.state().rate") >= 1); pg.keyboard.press("k")
        pg.keyboard.press("a"); pg.wait_for_timeout(200); ok("sound_toggle", pg.evaluate("DITPlayer.state().src") in ("recorder", "both", "camera"))
        n0 = pg.locator(".pl-trk").count()      # a dropped WAV (no shell: the page decodes it)
        pg.evaluate("""async () => { const r = await fetch('/api/_fx/rec.wav'); const f = new File([await r.arrayBuffer()], 'DROPPED_0002.wav', {type:'audio/wav'}); const dt = new DataTransfer(); dt.items.add(f);
          window.dispatchEvent(new DragEvent('drop', {dataTransfer: dt, bubbles: true, cancelable: true})); }""")
        pg.wait_for_timeout(900); ok("wav_drop_track", pg.locator(".pl-trk").count() == n0 + 1 and "DROPPED_0002.wav" in pg.inner_text("#pl-tracks"), pg.inner_text("#pl-tracks")[:200])
        ok("esc_keeps_window", (pg.keyboard.press("Escape"), pg.locator(".plyr.solo").count() == 1)[1])
        # ---- B. export panel (the shell's folder dialog is present here)
        ctx.close(); ctx, pg = page(b, 1440, 900, "dark", pl=False, shell=True)
        ST["calls"].clear(); pg.keyboard.press("["); pg.keyboard.press("ArrowRight"); pg.keyboard.press("ArrowRight"); pg.keyboard.press("]"); pg.wait_for_timeout(200)
        pg.keyboard.press("Meta+e"); pg.wait_for_selector(".dlg.px-solo", timeout=8000); pg.wait_for_timeout(900)
        t = pg.inner_text(".dlg.px-solo")
        ok("export_presets", all(k in t for k in ("Edit proxies", "Avid proxies", "Review dailies", "ProRes 422", "ProRes HQ", "H.265")), t[:300])
        ok("export_groups", all(k.lower() in t.lower() for k in ("Format, size and sound", "Range", "Output", "Watermark", "LUT")))
        ok("export_codec_res_lut", pg.locator(".dlg.px-solo [data-pxo=codec]").count() == 1 and pg.locator(".dlg.px-solo [data-pxo=res]").count() == 1 and pg.locator(".dlg.px-solo [data-pxlut]").count() == 1)
        ok("export_default_folder", pg.input_value(".dlg.px-solo [data-sx=out]") == "~/Movies/2T5 DIT+", pg.input_value(".dlg.px-solo [data-sx=out]"))
        ok("export_in_out_enabled", pg.locator(".dlg.px-solo [data-sx=range][value=marks]").is_enabled())
        pg.click(".dlg.px-solo [data-sx=range][value=marks]", force=True); pg.fill(".dlg.px-solo [data-sx=name]", "ARRI_Review")
        pg.click(".dlg.px-solo [data-pxlut]"); pg.wait_for_timeout(250)
        pg.click(".dlg.px-solo [data-sxbrowse]"); pg.wait_for_timeout(400); ok("shell_folder_dialog_used", pg.evaluate("window.__picked") == 1 and pg.input_value(".dlg.px-solo [data-sx=out]") == "/Users/me/Movies/Day2")
        audit(pg, "export_dark")
        pg.click(".dlg.px-solo [data-pxgo=now]"); pg.wait_for_selector("#px-prog", timeout=8000); pg.wait_for_timeout(1800)
        c = last("export"); ex = c[2]
        ok("export_route_single", c[1] == "/standalone/%s/export" % ARRI, c[1])
        ok("export_body", ex["in_frame"] is not None and ex["out_frame"] is not None and ex["name"] == "ARRI_Review" and ex["out_dir"] == "/Users/me/Movies/Day2" and ex["preset"].get("codec") and ex["audio"] in ("camera", "recorder", "both", "none") and "clip_ids" not in ex, json.dumps(ex)[:300])
        ok("export_progress_stop", pg.locator("#px-prog").count() == 1 and pg.locator(".dlg.px-solo [data-pxfinder]").count() == 1 and pg.locator("#px-prog [data-qa=stop]").count() >= 1, pg.inner_text("#px-prog")[:200])
        pg.click("#px-prog [data-qa=stop]"); pg.wait_for_timeout(500); ok("export_stop_route", any(x[0] == "exportact" and x[2] == "stop" for x in ST["calls"]))
        pg.click(".dlg.px-solo [data-pxfinder]"); pg.wait_for_timeout(300); ok("show_in_finder", any(x[0] == "exportact" and x[2] == "reveal" for x in ST["calls"]), str(ST["calls"][-3:]))
        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
        # ---- C. settings panel
        pg.keyboard.press("Meta+,"); pg.wait_for_selector(".px-settings", timeout=8000); pg.wait_for_timeout(600); t = pg.inner_text(".px-settings")
        ok("settings_groups", all(k.lower() in t.lower() for k in ("Export", "LUTs", "Exposure tools", "Overlay sets", "Sound", "Power", "Appearance", "Finder", "Decoders", "Open RAW files with 2T5 DIT+ Player by default")), t[:200])
        ok("settings_default_off", not pg.is_checked("#st-fo"))
        ok("settings_decoder_inline", pg.locator(".px-settings [data-solo-install=redline]").count() == 1)
        audit(pg, "settings_dark")
        pg.check("#st-fo"); pg.wait_for_timeout(400); ok("settings_finder_default_route", any(x[0] == "finder" and x[1]["enabled"] is True for x in ST["calls"]) and ST["settings"]["open_raw_by_default"] is True)
        pg.uncheck("[data-st=sibling_sound]"); pg.wait_for_timeout(300); ok("settings_sound_key", ST["settings"].get("sibling_sound") is False)
        pg.fill("[data-stz=hi_pct]", "90"); pg.dispatch_event("[data-stz=hi_pct]", "change"); pg.wait_for_timeout(300); ok("settings_zebra_key", ST["settings"]["zebra"]["hi_pct"] == 90 and pg.evaluate("JSON.parse(localStorage.getItem('dit-pl-view')).z1") == 0.9)
        pg.select_option("[data-st=default_preset]", "prores_hq"); pg.wait_for_timeout(300); ok("settings_default_preset_key", ST["settings"]["default_preset"] == "prores_hq")
        pg.click("[data-stlut]"); pg.wait_for_timeout(300); ok("settings_lut_folder_shell", ST["settings"]["lut_library_dir"] == "/Users/me/LUTs")
        pg.check("#st-ps"); pg.wait_for_timeout(400); ok("settings_power_saver", ST["settings"]["power_saver"]["on"] is True, str(ST["settings"]["power_saver"]))
        pg.check("[data-st-theme=light]", force=True); pg.wait_for_timeout(300); ok("settings_theme", pg.evaluate("document.documentElement.dataset.theme") == "light" and ST["settings"]["theme"] == "light")
        pg.keyboard.press("Escape"); ctx.close()
        reset()

        # ---- D. playlist drawer
        ctx, pg = page(b, 1440, 900, "dark", pl=True, shell=True)
        ok("pl_open_remembered", pg.evaluate("document.querySelector('#sl-drawer').classList.contains('on')") and pg.locator(".sl-row").count() == 4)
        r = pg.locator(".sl-row").first.inner_text(); ok("pl_row_fields", all(k in r for k in ("0:04", "TC in ")) and pg.locator(".sl-row .sl-th").count() == 4 and pg.locator(".sl-row .sl-snd").count() == 4)
        pg.wait_for_timeout(800); ok("pl_sound_indicator", pg.evaluate("document.querySelectorAll('.sl-row .sl-snd:not(.none)').length") == 2, pg.evaluate("document.querySelectorAll('.sl-row .sl-snd:not(.none)').length"))
        ok("pl_player_beside", pg.evaluate("document.querySelector('.plyr.solo').getBoundingClientRect().left") >= 338)
        ok("pl_decoder_row_flagged", "needs a decoder" in pg.locator(".sl-row").first.inner_text())
        audit(pg, "pl_dark")
        pg.fill("#sl-q", "RED"); pg.wait_for_timeout(200); ok("pl_search", pg.locator(".sl-row").count() == 1); pg.fill("#sl-q", ""); pg.wait_for_timeout(200)
        pg.select_option("#sl-sort", "name"); pg.wait_for_timeout(200); names = [x.inner_text() for x in pg.locator(".sl-row .sl-m b").all()]; ok("pl_sort_name", names[0].startswith("A00"), str(names))
        pg.select_option("#sl-sort", "tc"); pg.wait_for_timeout(200); ok("pl_sort_tc", pg.locator(".sl-row .sl-m b").first.inner_text().startswith("A002C0005"))
        pg.select_option("#sl-sort", "added"); pg.wait_for_timeout(200); ST["calls"].clear()
        pg.locator(".sl-row").nth(0).drag_to(pg.locator(".sl-row").nth(2)); pg.wait_for_timeout(500); ok("pl_reorder_drag", pg.evaluate("DITSolo.state.items[2].id") == RED, pg.evaluate("DITSolo.state.items.map(x=>x.id).join()"))
        ok("pl_reorder_saved", any(c[0] == "playlist" and c[1].get("order") and c[1]["order"][2] == RED for c in ST["calls"]), str(ST["calls"][-2:]))
        pg.focus("#sl-lb"); pg.keyboard.press("ArrowDown"); pg.keyboard.press("Enter"); pg.wait_for_timeout(1200); ok("pl_keys_switch", pg.evaluate("DITSolo.state.cur") != ARRI, pg.title())
        pg.focus("#sl-lb"); pg.keyboard.press("Space"); pg.wait_for_timeout(150); ok("pl_space_select_not_play", pg.evaluate("DITSolo.state.sel.size") == 1 and pg.evaluate("DITPlayer.state().playing") is False)
        pg.locator(".sl-row .sl-ck").nth(1).check(); pg.wait_for_timeout(150); ok("pl_multiselect", pg.evaluate("DITSolo.state.sel.size") == 2)
        pg.click("#sl-exsel"); pg.wait_for_selector(".dlg.px-solo", timeout=8000); pg.wait_for_timeout(900); ok("batch_title", "Export 2 clips" in pg.inner_text(".dlg.px-solo h2"))
        ok("batch_no_name_field", pg.locator(".dlg.px-solo [data-sx=name]").count() == 0)
        pg.click(".dlg.px-solo [data-pxgo=now]"); pg.wait_for_selector("#px-prog", timeout=8000); c = last("export"); ex = c[2]; ok("batch_body", c[1] == "/standalone/export" and len(ex["ids"]) == 2 and "in_frame" not in ex, json.dumps(c)[:240])
        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
        pg.keyboard.press("Meta+p"); pg.wait_for_timeout(400); ok("pl_toggle_key", not pg.evaluate("document.querySelector('#sl-drawer').classList.contains('on')")); ok("pl_closed_remembered", pg.evaluate("localStorage.getItem('dit-solo-pl')") == "false")
        pg.keyboard.press("Meta+p"); pg.wait_for_timeout(300)
        pg.click("#sl-add"); pg.wait_for_timeout(1500); ok("pl_add_files_shell", any(c[0] == "open" and c[1]["paths"] == ["/Volumes/CARD/NEW/CLIP_9.mov"] for c in ST["calls"]) and pg.locator(".sl-row").count() == 5)
        pg.evaluate("DITSolo.remove(['%s'])" % SONY); pg.wait_for_timeout(300); ok("pl_remove", pg.locator(".sl-row").count() == 4 and any(c[0] == "remove" and SONY in c[1]["ids"] for c in ST["calls"]))
        ctx.close()
        ctx, pg = page(b, 1440, 900, "dark", pl=True)        # auto advance: the clip ends -> the next one plays
        pg.evaluate("document.querySelector('.plyr.solo video').dispatchEvent(new Event('ended'))"); pg.wait_for_timeout(1500); ok("pl_auto_advance", pg.evaluate("DITSolo.state.cur") != ARRI)
        ctx.close()
        # ---- E. missing decoder inline (RED), then Install -> plays
        ctx, pg = page(b, 1440, 900, "dark", url="/standalone.html?id=" + RED, pl=False)
        pg.wait_for_selector("#pl-state[data-state=needs_decoder]", timeout=8000); pg.wait_for_timeout(500)
        ok("decoder_inline", pg.locator("#pl-state [data-rdy-need]").count() == 1 and "REDline" in pg.inner_text("#pl-state"), pg.inner_text("#pl-state"))
        ok("decoder_state_title", pg.title().endswith(".R3D"))
        audit(pg, "red_dark")
        pg.click("#pl-state [data-solo-install=redline]"); pg.wait_for_timeout(5500); ok("decoder_install_then_plays", any(c[0] == "install" for c in ST["calls"]) and pg.locator("#pl-state[data-state=needs_decoder]").count() == 0)
        ctx.close(); reset()
        # ---- F. 390 px
        ctx, pg = page(b, 390, 844, "light", pl=False)
        ov = pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth"); ok("phone_no_hscroll", ov <= 0, ov)
        ok("phone_header_fits", pg.evaluate("[...document.querySelectorAll('.sl-top .btn')].every(b=>b.getBoundingClientRect().right<=innerWidth)"))
        pg.click("#sl-pl"); pg.wait_for_timeout(400); ok("phone_drawer_overlays", pg.evaluate("document.querySelector('.plyr.solo').getBoundingClientRect().left") <= 1 and pg.evaluate("document.querySelector('#sl-drawer').getBoundingClientRect().width") > 250)
        if shots: pg.screenshot(path=os.path.join(shots, "playlist-open-light-390.png"))
        pg.click("#sl-pl"); pg.wait_for_timeout(300); pg.keyboard.press("Meta+e"); pg.wait_for_selector(".dlg.px-solo", timeout=8000); pg.wait_for_timeout(800)
        ok("phone_export_no_hscroll", pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 0)
        if shots: pg.screenshot(path=os.path.join(shots, "export-drawer-light-390.png"))
        ctx.close()
        # ---- G. the screenshots, both themes
        if shots:
            for theme in ("dark", "light"):
                for name, cid, pl in (("arri", ARRI, True), ("braw", BRAW, False), ("red-missing-decoder", RED, False)):
                    reset(); ctx, pg = page(b, 1440, 900, theme, url="/standalone.html?id=" + cid, pl=pl)
                    if name == "arri": pg.keyboard.press("f"); pg.wait_for_timeout(500)
                    if name == "braw": pg.keyboard.press("z"); pg.keyboard.press("o"); pg.wait_for_timeout(500)
                    pg.screenshot(path=os.path.join(shots, "%s-%s-1440.png" % (name, theme))); audit(pg, name + "_" + theme)
                    if name == "arri":
                        pg.keyboard.press("Meta+e"); pg.wait_for_selector(".dlg.px-solo", timeout=8000); pg.wait_for_timeout(900); pg.screenshot(path=os.path.join(shots, "export-drawer-%s-1440.png" % theme)); audit(pg, "export_" + theme)
                        pg.evaluate("document.querySelector('.dlg.px-solo').scrollTop=99999"); pg.wait_for_timeout(300); pg.screenshot(path=os.path.join(shots, "export-drawer-range-output-%s-1440.png" % theme)); pg.evaluate("document.querySelector('.dlg.px-solo').scrollTop=0")
                        pg.click(".dlg.px-solo [data-pxgo=now]"); pg.wait_for_selector("#px-prog", timeout=8000); pg.wait_for_timeout(1800); pg.screenshot(path=os.path.join(shots, "export-progress-%s-1440.png" % theme))
                        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
                        pg.keyboard.press("Meta+,"); pg.wait_for_selector(".px-settings", timeout=8000); pg.wait_for_timeout(600); pg.screenshot(path=os.path.join(shots, "settings-%s-1440.png" % theme)); audit(pg, "settings_" + theme)
                        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
                    ctx.close()
                reset(); ctx, pg = page(b, 1440, 900, theme, pl=True); pg.screenshot(path=os.path.join(shots, "playlist-open-%s-1440.png" % theme)); ctx.close()
                reset(); ctx, pg = page(b, 1440, 900, theme, pl=False); pg.screenshot(path=os.path.join(shots, "playlist-closed-%s-1440.png" % theme)); ctx.close()
        b.close()
    ok("no_console_errors", not errs, str(errs[:3])); ok("no_native_dialog", not dialogs, str(dialogs))
finally:
    srv.stop()
print(json.dumps({"ok": all(R.values()), "failed": [k for k, v in R.items() if not v], "n": len(R), "console_errors": errs[:5], "browser_instances": 1}, indent=1))
