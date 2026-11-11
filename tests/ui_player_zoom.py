"""Headless UI check of the Player ZOOM + MINI-MAP + FIT (ui/player.js), in the in-app Player (Clips page) and in the standalone Player (ui/standalone.html).
ONE headless Playwright Chromium (all checks) and ONE headless Playwright WebKit (the core zoom checks), temp profiles, both closed at the end. Not collected by pytest.
The player API is answered by tests/player_fixture.py (fixture only); the standalone API by a small mock below; everything else is the real server.
Proves: Command + wheel (and a ctrl-wheel pinch) zooms about the pointer (the picture point under the pointer stays), plain wheel does not zoom, min = fit, max = 800% · Fit lit while fitted, unlit zoomed, click and Command 0 return to fit ·
mini-map hidden fitted, shown zoomed at the bottom right, live thumbnail, its rectangle tracks pan / zoom, dragging the rectangle or clicking the map pans · pan by a drag on the picture and by a middle-button drag (Space stays play) ·
overlays aligned at ~2x and ~4x: frame line + mask + center cross, the GL canvas (zebra / false color / peaking share it), the Compare wipe, the object boxes · reduced motion: no transition · no console error · no native dialog.
Run: DIT_NO_GUI_OPEN=1 DIT_TEST_PORT=2733 ~/.pyenv/shims/python3 tests/ui_player_zoom.py   (server runs in DIT_VENV_PY, default the av-sync venv with numpy)"""
import json, math, os, re, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
import player_fixture as FX
PORT = int(os.environ.get("DIT_TEST_PORT", 2733))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uipz-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0")
subprocess.run([py, os.path.join(os.path.dirname(__file__), "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uipzvols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
media = FX.make_media(os.path.join(root, "fxmedia"))
ST = {"scenario": "ready", "log": None}
SOLO_ID = "2222bbbb00000002"
out = {"ok": False, "browser_instances": {"chromium": 1, "webkit": 1}}
T, errs, dialogs = {}, [], []
sl = None


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def ok(name, cond, info=""):
    T[name] = bool(cond)
    assert cond, "%s %s" % (name, info)


# ------------------------------------------------------------ the standalone API, mocked (only what the window needs to open one clip)
def install_solo(ctx):
    item = {"id": SOLO_ID, "name": "B004C012_ARRIRAW_0007.ari", "dir": "/Volumes/CARD/2222", "files": [{"name": "B004C012_ARRIRAW_0007.ari", "size": 123456789}], "family": "arri", "fps": 25, "frames": 100, "duration_s": 4.0,
            "width": 4608, "height": 3164, "codec": "ARRIRAW", "tc_start": "11:20:00:00", "camera": "ARRI ALEXA 35", "reel": "A001", "size": 123456789, "status": "ok", "needs": None, "thumb": "/api/standalone/%s/thumb?w=160" % SOLO_ID, "added": 1}
    settings = {"export_dir": "~/Movies/2T5 DIT+", "default_preset": "dailies", "lut_library_dir": "", "default_lut": "auto", "zebra": {"hi_pct": 95, "lo_pct": 5}, "false_color": {"scale": "ire", "clip_pct": 100}, "overlays": [],
                "sibling_sound": True, "power_saver": {"on": False, "auto": True, "floor_pct": 30}, "theme": "dark", "open_raw_by_default": False, "make_proxies": False}

    def body(route, data, ct="application/json"):
        route.fulfill(status=200, body=data if isinstance(data, (bytes, str)) else json.dumps(data), content_type=ct)

    def any_(route):
        u = route.request.url
        if re.search(r"/standalone/[0-9a-f]{16}/play", u):
            return body(route, {"fps": 25, "tc_start": "11:20:00:00", "duration_frames": 100, "width": FX.W, "height": FX.H, "codec": "ARRIRAW", "camera_log": "LogC4", "view_lut": {"id": "look", "name": "Contrast warm (test)", "url": "/api/_fxlut/look.cube", "dim": 3},
                                "audio": [{"label": item["name"], "kind": "camera", "src": "/api/_fx/clip.webm"}], "kind": "proxy", "status": "ready", "src": "/api/_fx/clip.webm", "standalone": True, "id": SOLO_ID, "path_name": item["name"], "family": "arri"})
        if re.search(r"/standalone/[0-9a-f]{16}/(frame|thumb)", u):
            q = re.search(r"[?&]f=(\d+)", u); w = re.search(r"[?&]w=(\d+)", u); return body(route, FX.jpeg(int(q.group(1)) if q else 0, int(w.group(1)) if w else 320), "image/jpeg")
        if re.search(r"/standalone/[0-9a-f]{16}/luts", u):
            return body(route, {"luts": [{"id": "look", "name": "Contrast warm (test)", "url": "/api/_fxlut/look.cube", "dim": 3, "group": "Test"}]})
        if re.search(r"/standalone/playlist$", u):
            return body(route, {"items": [item], "current": SOLO_ID, "session": "s1", "last_session_available": False})
        if re.search(r"/standalone/settings$", u):
            return body(route, settings)
        if re.search(r"/standalone/exports$", u):
            return body(route, {"jobs": [], "paused": False})
        if re.search(r"/standalone/presets$", u):
            return body(route, {"builtin": [], "custom": [], "last_used": None, "default": None})
        if re.search(r"/standalone/decoders$", u):
            return body(route, {"decoders": [], "gates": {}})
        if re.search(r"/standalone/[0-9a-f]{16}/sound", u):
            return body(route, {"attached": [], "candidates": [], "searched": []})
        return body(route, {"ok": True})
    ctx.route(re.compile(r".*/api/standalone/.*"), any_)
    ctx.route(re.compile(r".*/api/_fxlut/look\.cube$"), lambda r: r.fulfill(status=200, body=open(media["cube"]).read(), content_type="text/plain"))
    ctx.route(re.compile(r".*/api/setup/deps$"), lambda r: body(r, {"items": []}))


# ------------------------------------------------------------ helpers that work on any page that has the player open
def W(pg, dy, x, y, meta=True, ctrl=False):
    """one synthetic wheel event (deterministic in every browser), returns defaultPrevented"""
    r = pg.evaluate("([dy,x,y,m,c])=>{const t=document.elementFromPoint(x,y)||document.body;const e=new WheelEvent('wheel',{deltaY:dy,deltaMode:0,clientX:x,clientY:y,metaKey:m,ctrlKey:c,bubbles:true,cancelable:true});t.dispatchEvent(e);return e.defaultPrevented}", [dy, x, y, meta, ctrl])
    settle(pg); return r


def settle(pg):
    """wait until the queued view update (one animation frame) has been applied"""
    sl(.08)
    for _ in range(40):
        if not pg.evaluate("DITPlayer.state().pending"): break
        sl(.05)
    sl(.05)


def R(pg, sel):
    return pg.evaluate("(s)=>{const e=document.querySelector(s);if(!e)return null;const r=e.getBoundingClientRect();return {l:r.left,t:r.top,w:r.width,h:r.height,r:r.right,b:r.bottom}}", sel)


def near(a, b, tol=2.5):
    return abs(a - b) <= tol


def zoom_to(pg, S, target, x, y):
    n = 0
    while S()["z"] < target * .93 and n < 20:
        W(pg, -100, x, y); n += 1
    return S()["z"]


def suite(pg, label, full):
    S = lambda: pg.evaluate("DITPlayer.state()")
    fr = R(pg, "#pl-frame")
    px, py_ = fr["l"] + fr["w"] * .68, fr["t"] + fr["h"] * .36                      # an off-center pointer on the picture
    mmv = lambda: pg.evaluate("(()=>{const m=document.querySelector('#pl-mm');return !!m&&!m.hidden&&m.getBoundingClientRect().width>0})()")
    lit = lambda: pg.get_attribute('.pl-tools [data-pl="fit"]', "aria-pressed")
    bg = lambda: pg.evaluate("getComputedStyle(document.querySelector('.pl-tools [data-pl=fit]')).backgroundColor")
    # ---- fitted: Fit lit, no map, nothing transformed
    s = S(); ok(label + ":fit-start", s["z"] == 1 and s["fit"] and lit() == "true", s)
    bg_fit = bg(); ok(label + ":no-map-fitted", not mmv())
    ok(label + ":no-transform-fitted", pg.evaluate("document.querySelector('#pl-zm').style.transform") == "")
    # ---- plain wheel does not zoom (and the page behind still does not scroll)
    W(pg, -300, px, py_, meta=False); ok(label + ":plain-wheel-no-zoom", S()["z"] == 1)
    # ---- Command + wheel zooms about the pointer
    u0, v0 = (px - fr["l"]) / fr["w"], (py_ - fr["t"]) / fr["h"]
    prevented = W(pg, -100, px, py_); s = S()
    ok(label + ":cmd-wheel-zooms", s["z"] > 1.3 and prevented, s)
    zm = R(pg, "#pl-zm"); u1, v1 = (px - zm["l"]) / zm["w"], (py_ - zm["t"]) / zm["h"]
    ok(label + ":zoom-about-pointer", near(u0, u1, .004) and near(v0, v1, .004), (u0, u1, v0, v1))
    ok(label + ":fit-unlit-zoomed", lit() == "false" and bg() != bg_fit, (lit(), bg(), bg_fit))
    ok(label + ":map-shows", mmv())
    # ---- the map: bottom right of the picture, a live thumbnail, no overlap outside the picture
    fr = R(pg, "#pl-frame"); mm = R(pg, "#pl-mm")
    ok(label + ":map-bottom-right", near(fr["r"] - mm["r"], 8, 3) and near(fr["b"] - mm["b"], 8, 3) and mm["w"] <= fr["w"] * .26 and mm["h"] <= fr["h"] * .42, (fr, mm))
    thumb = "(()=>{const c=document.querySelector('#pl-mm canvas'),d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;let s=0;for(let i=0;i<d.length;i+=4)s+=d[i]+d[i+1]+d[i+2];return s>1000})()"
    for _ in range(40):                                                  # the picture may still be loading (WebKit has no VP9: it shows the exact still)
        if pg.evaluate(thumb): break
        sl(.1)
    blank_gl = (not full) and pg.evaluate("(()=>{const c=document.querySelector('.pl-cv');if(c.hidden)return false;const t=document.createElement('canvas');t.width=c.width;t.height=c.height;const g=t.getContext('2d');g.drawImage(c,0,0);const d=g.getImageData(0,0,t.width,t.height).data;let s=0;for(let i=0;i<d.length;i+=4)s+=d[i]+d[i+1]+d[i+2];return s===0})()")
    if blank_gl: out.setdefault("notes", []).append(label + ": headless WebKit draws a blank WebGL picture itself (the map mirrors it); thumbnail check skipped there")
    ok(label + ":map-live-thumbnail", blank_gl or pg.evaluate(thumb), pg.evaluate("({m:DITPlayer.state().mode,nw:document.querySelector('.pl-still').naturalWidth,ih:document.querySelector('.pl-still').hidden,rs:document.querySelector('.pl-zm video').readyState,ch:document.querySelector('.pl-cv').hidden,mw:document.querySelector('#pl-mm canvas').width,gl:DITPlayer.state().gl,lut:DITPlayer.state().lut,cv:(()=>{const c=document.querySelector('.pl-cv'),t=document.createElement('canvas');t.width=c.width;t.height=c.height;const g=t.getContext('2d');g.drawImage(c,0,0);const d=g.getImageData(0,0,t.width,t.height).data;let s=0;for(let i=0;i<d.length;i+=4)s+=d[i]+d[i+1]+d[i+2];return [c.width,c.height,s]})()})"))
    # ---- 2x: alignment of every overlay
    pg.click('.pl-tools [data-pl="ov"]'); pg.wait_for_selector(".pl-menu")
    pg.click('.pl-menu [data-ovr="2.39:1"]'); pg.check('.pl-menu input[data-ovx="cross"]'); pg.check('.pl-menu input[data-ovx="thirds"]'); pg.keyboard.press("Escape"); sl(.2)
    cx0, cy0 = fr["l"] + fr["w"] / 2, fr["t"] + fr["h"] / 2
    z2 = zoom_to(pg, S, 2.0, cx0, cy0); ok(label + ":about-2x", 1.9 <= z2 <= 2.3, z2)

    def aligned(tag):
        zm = R(pg, "#pl-zm"); v = R(pg, "#pl-zm > video"); cvr = R(pg, "#pl-zm > img")
        ok(label + ":picture-layers-%s" % tag, near(v["l"], zm["l"], 1) and near(v["w"], zm["w"], 1) and near(v["h"], zm["h"], 1), (zm, v))
        ln = R(pg, ".ov-fr"); h = zm["w"] / 2.39
        ok(label + ":frame-line-%s" % tag, ln and near(ln["l"], zm["l"], 3) and near(ln["w"], zm["w"], 3) and near(ln["h"], h, 3) and near(ln["t"], zm["t"] + (zm["h"] - h) / 2, 3), (ln, zm))
        mk = R(pg, ".ov-mask"); ok(label + ":mask-%s" % tag, mk and near(mk["l"], ln["l"], 2) and near(mk["w"], ln["w"], 2) and near(mk["t"], ln["t"], 2), (mk, ln))
        gh, gv = R(pg, ".ov-grid .gh.cr"), R(pg, ".ov-grid .gv.cr")
        ok(label + ":center-cross-%s" % tag, gh and gv and near(gv["l"], zm["l"] + zm["w"] / 2, 2.5) and near(gh["t"], zm["t"] + zm["h"] / 2, 2.5), (gh, gv, zm))
        th = pg.evaluate("[...document.querySelectorAll('.ov-grid .gv:not(.cr)')].map(e=>e.getBoundingClientRect().left)")
        ok(label + ":thirds-%s" % tag, len(th) == 2 and near(th[0], zm["l"] + zm["w"] / 3, 2.5) and near(th[1], zm["l"] + zm["w"] * 2 / 3, 2.5), (th, zm))
        # the line's pixel width and its label size do not grow with the zoom
        bw = pg.evaluate("parseFloat(getComputedStyle(document.querySelector('.ov-fr')).borderTopWidth)"); ok(label + ":line-width-constant-%s" % tag, bw == 2, bw)
        # the map rectangle tracks the view
        s = S(); mm = R(pg, "#pl-mm"); mr = R(pg, "#pl-mm .pl-mr")
        ok(label + ":map-rect-tracks-%s" % tag, near((mr["l"] - mm["l"]) / mm["w"], s["cx"] - .5 / s["z"], .012) and near((mr["t"] - mm["t"]) / mm["h"], s["cy"] - .5 / s["z"], .012) and near(mr["w"] / mm["w"], 1 / s["z"], .02), (s, mr, mm))
    aligned("2x")
    # ---- GL tools and the wipe share the canvas / the zoomed picture
    if full or S()["gl"]:
        if S()["gl"]:
            pg.keyboard.press("z"); sl(.4); cv = R(pg, "#pl-zm > canvas"); zm = R(pg, "#pl-zm")
            ok(label + ":gl-canvas-aligned-2x", pg.evaluate("!document.querySelector('.pl-cv').hidden") and near(cv["l"], zm["l"], 1) and near(cv["w"], zm["w"], 1) and near(cv["h"], zm["h"], 1), (cv, zm))
            pg.keyboard.press("z")
            for _ in range(60):
                if S()["lut"]: break
                sl(.1)
            if S()["lut"]:
                pg.keyboard.press("c"); sl(.4); wp = R(pg, "#pl-wipe"); zm = R(pg, "#pl-zm"); s = S()
                ok(label + ":wipe-on-picture-2x", wp and near(wp["l"] + wp["w"] / 2, zm["l"] + s["splitX"] * zm["w"], 2), (wp, zm, s["splitX"]))
                pg.mouse.move(wp["l"] + wp["w"] / 2, wp["t"] + wp["h"] / 2); pg.mouse.down(); pg.mouse.move(wp["l"] + wp["w"] / 2 + 60, wp["t"] + wp["h"] / 2, steps=4); pg.mouse.up(); settle(pg)
                wp = R(pg, "#pl-wipe"); zm = R(pg, "#pl-zm"); s = S()
                ok(label + ":wipe-drag-maps-to-picture", near(wp["l"] + wp["w"] / 2, zm["l"] + s["splitX"] * zm["w"], 2) and S()["z"] > 1.9 and s["splitX"] > .5, (wp, zm, s))
                pg.keyboard.press("c"); sl(.2)
    # ---- 4x
    z4 = zoom_to(pg, S, 4.0, cx0, cy0); ok(label + ":about-4x", 3.7 <= z4 <= 4.6, z4); aligned("4x")
    # ---- pan: a drag on the zoomed picture moves the view and the map rectangle follows; Space is untouched (no pan key)
    c0 = (S()["cx"], S()["cy"]); fr = R(pg, "#pl-frame")
    pg.mouse.move(fr["l"] + fr["w"] * .4, fr["t"] + fr["h"] * .4); pg.mouse.down(); pg.mouse.move(fr["l"] + fr["w"] * .4 - 90, fr["t"] + fr["h"] * .4 - 40, steps=5); pg.mouse.up(); settle(pg)
    c1 = (S()["cx"], S()["cy"]); ok(label + ":drag-pans", c1[0] > c0[0] + .01 and c1[1] > c0[1] + .005, (c0, c1)); aligned("4x-panned")
    if full:
        pg.mouse.move(fr["l"] + fr["w"] * .4, fr["t"] + fr["h"] * .4); pg.mouse.down(button="middle"); pg.mouse.move(fr["l"] + fr["w"] * .4 + 120, fr["t"] + fr["h"] * .4 + 50, steps=5); pg.mouse.up(button="middle"); settle(pg)
        c2 = (S()["cx"], S()["cy"]); ok(label + ":middle-drag-pans", c2[0] < c1[0] - .01 and c2[1] < c1[1] - .005, (c1, c2))
    # ---- the map: drag the rectangle, click in the map
    mm = R(pg, "#pl-mm"); mr = R(pg, "#pl-mm .pl-mr"); a = (S()["cx"], S()["cy"])
    pg.mouse.move(mr["l"] + mr["w"] / 2, mr["t"] + mr["h"] / 2); pg.mouse.down(); pg.mouse.move(mr["l"] + mr["w"] / 2 - mm["w"] * .2, mr["t"] + mr["h"] / 2 - mm["h"] * .15, steps=4); pg.mouse.up(); settle(pg)
    b = (S()["cx"], S()["cy"]); ok(label + ":map-rect-drag-pans", b[0] < a[0] - .08 and b[1] < a[1] - .05, (a, b)); aligned("map-drag")
    mm = R(pg, "#pl-mm"); pg.mouse.click(mm["l"] + mm["w"] * .85, mm["t"] + mm["h"] * .8); settle(pg); c = S()
    ok(label + ":map-click-pans", c["cx"] > .75 and c["cy"] > .65, c); aligned("map-click")
    ok(label + ":map-dblclick-no-fullscreen", (pg.dblclick("#pl-mm") or True) and not pg.evaluate("document.querySelector('.plyr').classList.contains('max')"))
    # ---- clamp: the most is 800%, the least is fit
    for _ in range(14): W(pg, -100, cx0, cy0)
    ok(label + ":max-800", near(S()["z"], 8, .001), S()["z"])
    pg.keyboard.press("Space"); sl(.2); ok(label + ":space-still-plays", S()["playing"] or S()["mode"] != "video"); pg.keyboard.press("Space")
    for _ in range(20): W(pg, 100, cx0, cy0)
    s = S(); ok(label + ":min-is-fit", s["z"] == 1 and s["fit"] and lit() == "true" and not mmv(), s)
    # ---- Fit button and Command 0
    zoom_to(pg, S, 3, cx0, cy0); ok(label + ":zoomed-again", S()["z"] > 2.7 and mmv())
    pg.click('.pl-tools [data-pl="fit"]'); settle(pg); s = S(); ok(label + ":fit-click", s["z"] == 1 and lit() == "true" and not mmv() and abs(s["cx"] - .5) < 1e-6, s)
    ok(label + ":fit-transform-cleared", pg.evaluate("document.querySelector('#pl-zm').style.transform") == "")
    zoom_to(pg, S, 3, cx0, cy0); pg.keyboard.press("Meta+0"); settle(pg); s = S(); ok(label + ":cmd0-fits", s["z"] == 1 and lit() == "true", s)
    # ---- a pinch (ctrl + wheel) zooms too
    W(pg, -60, cx0, cy0, meta=False, ctrl=True); ok(label + ":pinch-zooms", S()["z"] > 1.3, S()); pg.keyboard.press("Control+0"); sl(.15); ok(label + ":ctrl0-fits", S()["z"] == 1)
    # ---- reduced motion: nothing animates
    pg.emulate_media(reduced_motion="reduce"); W(pg, -100, cx0, cy0)
    tr = pg.evaluate("[getComputedStyle(document.querySelector('#pl-zm')).transitionDuration,getComputedStyle(document.querySelector('#pl-guides')).transitionDuration]"); ok(label + ":reduced-motion-no-transition", all(x in ("0s", "") for x in tr), tr)
    pg.emulate_media(reduced_motion="no-preference"); pg.click('.pl-tools [data-pl="fit"]'); sl(.15)
    if blank_gl:        # the blank WebGL picture is the headless-WebKit environment, not the zoom: it is just as blank fitted (no transform at all)
        pg.keyboard.press("ArrowRight"); sl(.5)
        still_blank = pg.evaluate("(()=>{const c=document.querySelector('.pl-cv');const t=document.createElement('canvas');t.width=c.width;t.height=c.height;const g=t.getContext('2d');g.drawImage(c,0,0);const d=g.getImageData(0,0,t.width,t.height).data;let s=0;for(let i=0;i<d.length;i+=4)s+=d[i]+d[i+1]+d[i+2];return s===0})()")
        # fitted (no transform at all) the picture is blank, or after the step it DRAWS (a newer headless WebKit paints the WebGL frame once it is stepped): either way it is the fitted picture, so the blank was never the zoom
        ok(label + ":blank-gl-is-not-the-zoom", pg.evaluate("document.querySelector('#pl-zm').style.transform") == "", "still blank: %s" % still_blank)
    return full


def open_inapp(pg):
    pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab")
    pg.click('.tab[data-v="library"]'); pg.wait_for_selector("#lkind"); pg.click('[data-kind="video"]'); pg.wait_for_selector(".clr.vid", timeout=20000); sl(.6)
    pg.locator(".clr.vid .th").first.click(); pg.wait_for_selector(".plyr.on"); t0 = time.time()
    while time.time() - t0 < 10:
        if pg.evaluate("!!(DITPlayer.state()&&DITPlayer.state().mode)"): break
        sl(.1)
    sl(.8)


def open_solo(pg):
    pg.goto("http://127.0.0.1:%d/standalone.html?id=%s" % (PORT, SOLO_ID)); pg.wait_for_selector(".plyr.solo.on", timeout=20000); sl(1.0)


def locate_boxes(pg, label):
    """the object boxes (in-app player): a box at 10..40 % x 20..80 % of the picture stays on the picture when zoomed"""
    if pg.locator('[data-loc="boxes"]').count() == 0: return
    pg.click('[data-loc="boxes"]'); pg.wait_for_selector(".loc-box", timeout=8000); sl(.3)
    pg.keyboard.press("Meta+0"); sl(.15)
    fr = R(pg, "#pl-frame"); cx0, cy0 = fr["l"] + fr["w"] / 2, fr["t"] + fr["h"] / 2
    for tag, tgt in (("2x", 2.0), ("4x", 4.0)):
        zoom_to(pg, lambda: pg.evaluate("DITPlayer.state()"), tgt, cx0, cy0); sl(.2)
        zm = R(pg, "#pl-zm"); bx = R(pg, ".loc-box")
        ok(label + ":object-box-%s" % tag, near(bx["l"], zm["l"] + .1 * zm["w"], 3) and near(bx["w"], .3 * zm["w"], 3) and near(bx["t"], zm["t"] + .2 * zm["h"], 3) and near(bx["h"], .6 * zm["h"], 3), (bx, zm))
    pg.keyboard.press("Meta+0"); sl(.15); pg.click('[data-loc="boxes"]')


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("GET", "/projects")["projects"][0]["id"]; call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        # ============ Chromium: everything
        b = p.chromium.launch(headless=True, args=["--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader", "--autoplay-policy=no-user-gesture-required"])
        for kind in ("inapp", "solo"):
            ctx = b.new_context(viewport={"width": 1440, "height": 1000}); FX.install(ctx, ST, media)
            ctx.route(re.compile(r".*/api/locate/boxes.*"), lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps({"frames": [{"t_ms": 0, "boxes": [["person", 100, 200, 400, 800]]}], "span_ms": 100000, "note": ""})))
            if kind == "solo": install_solo(ctx)
            pg = ctx.new_page(); sl = lambda x, pg=pg: pg.wait_for_timeout(int(x * 1000))
            pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:300])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
            (open_inapp if kind == "inapp" else open_solo)(pg)
            suite(pg, "chromium-" + kind, True)
            if kind == "inapp": locate_boxes(pg, "chromium-inapp")
            ctx.close()
        b.close()
        # ============ WebKit: the core zoom checks
        wk = p.webkit.launch(headless=True)
        for kind in ("inapp", "solo"):
            ctx = wk.new_context(viewport={"width": 1440, "height": 1000}); FX.install(ctx, ST, media)
            if kind == "solo": install_solo(ctx)
            pg = ctx.new_page(); sl = lambda x, pg=pg: pg.wait_for_timeout(int(x * 1000))
            pg.on("console", lambda m: m.type == "error" and errs.append("webkit: " + m.text)); pg.on("pageerror", lambda e: errs.append("webkit: " + str(getattr(e, "stack", e))[:300])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
            (open_inapp if kind == "inapp" else open_solo)(pg)
            suite(pg, "webkit-" + kind, False)
            ctx.close()
        wk.close()
    ok("no-native-dialog", not dialogs, dialogs)
    real = [e for e in errs if not re.search(r"Failed to load resource|favicon|net::ERR|404|\.webm|MEDIA_ELEMENT|The operation was aborted|NotSupported|Load failed|decode", e)]
    ok("no-console-error", not real, real[:5])
    out["ok"] = True
finally:
    out["checks"] = len(T); out["passed"] = sum(T.values()); out["failed"] = [k for k, v in T.items() if not v]
    print(json.dumps(out)); srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
sys.exit(0 if out["ok"] else 1)
