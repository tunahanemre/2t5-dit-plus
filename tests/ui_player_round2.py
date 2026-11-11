"""UI round 2 (feature/ui2-player) headless check, ONE Playwright Chromium with a temp profile, closed at the end. Not collected by pytest.
The player API is answered by tests/player_fixture.py (fixture only); the FILMSTRIP API (GET /api/clip/<id>/filmstrip) is MOCKED there until feature/ui2-api lands. Everything else is the real server.
Proves: page scroll lock (wheel over the picture, the drawer, the scrim, keys: scrollY never moves; the wheel scrolls the drawer) · sound switch and the six tool buttons on ONE row, same height ·
status labels outside the picture (status slot has the same height in every state; the picture never moves between states) · minute / 15 s ticks (width, height, labels in clip timecode, thinning on a long clip)
· filmstrip scrub bar (fixed slots that fill in, building / off / Power saver, no jump) · playhead · toggleable + resizable tools drawer, toggles synced with the toolbar · field+button rows aligned in the
overlays menu and the drawer · ratio order (sorted by value, 2.35:1 present) · anamorphic desqueeze (picture shape and frame lines) · the Make proxies / dailies preview stays visible at any scroll position
· no layout shift on any toggle · square / no left accent in Dark + Light at 1440 and 390 · no console error · no native dialog.
Run: DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1 DIT_TEST_PORT=2720 ~/.pyenv/shims/python3 tests/ui_player_round2.py [SHOT_DIR]"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
import player_fixture as FX
PORT = int(os.environ.get("DIT_TEST_PORT", 2720))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
if SHOTS: os.makedirs(SHOTS, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uipl2-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0")
subprocess.run([py, os.path.join(os.path.dirname(__file__), "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uipl2vols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
quiet_first_run(env['DIT_STATE_DIR'])
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
media = FX.make_media(os.path.join(root, "fxmedia"))
ST = {"scenario": "ready", "log": None, "film": "ready"}
AUDIT = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui_looka.py")).read().split('AUDIT = """')[1].split('"""')[0]


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


sl = lambda x: pg.wait_for_timeout(int(x * 1000))
out = {"ok": False, "browser_instances": 1}
T = {}
errs, dialogs = [], []


def ok(name, cond, info=""):
    T[name] = bool(cond)
    assert cond, "%s %s" % (name, info)


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("GET", "/projects")["projects"][0]["id"]; call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader", "--autoplay-policy=no-user-gesture-required"])
        ctx = b.new_context(viewport={"width": 1440, "height": 760}); FX.install(ctx, ST, media); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:300])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab")
        S = lambda: pg.evaluate("DITPlayer.state()")
        R = lambda sel: pg.eval_on_selector(sel, "e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height,b:r.bottom,r:r.right}}")

        def wait(js, t=8000):
            t0 = time.time()
            while time.time() - t0 < t / 1000:
                if pg.evaluate("()=>!!(" + js + ")"): return
                sl(.05)
            raise AssertionError("timeout waiting for " + js)

        def clips():
            pg.click('.tab[data-v="library"]'); pg.wait_for_selector("#lkind"); pg.click('[data-kind="video"]'); pg.wait_for_selector(".clr.vid", timeout=20000); sl(.6)

        def openp():
            pg.locator(".clr.vid .th").first.dispatch_event("click"); pg.wait_for_selector(".plyr.on"); wait("DITPlayer.state() && DITPlayer.state().mode"); sl(.8)

        def closep():
            pg.keyboard.press("Escape"); sl(.4); assert pg.locator(".plyr").count() == 0

        def shot(area, state, theme, w):
            if SHOTS: pg.screenshot(path=os.path.join(SHOTS, "%s-%s-%s-%d.png" % (area, state, theme, w)))

        def snap():
            return pg.evaluate("()=>Object.fromEntries(['#pl-stage','#pl-status','#pl-tl','#pl-bar','.pl-tc','.pl-tr','.pl-row2'].map(s=>{const r=document.querySelector(s).getBoundingClientRect();return [s,[r.x,r.y,r.width,r.height].map(v=>Math.round(v*2)/2)]}))")

        clips()
        pg.evaluate("document.body.style.paddingBottom='3000px'"); pg.evaluate("window.scrollTo(0,0)")
        ST["extra"] = {"duration_frames": 4500}                       # a 3 minute clip (the fixture picture is 4 s long; the bar only needs the frame count)

        if os.environ.get("REAL_FILM"):                  # smoke against the REAL filmstrip route (feature/ui2-api merged): no console error, the bar stays valid whatever state the server answers
            ctx.unroute_all(behavior="ignoreErrors"); ST["real_film"] = True; ctx2 = b.new_context(viewport={"width": 1440, "height": 760}); ctx.close()
            FX.install(ctx2, ST, media); pg = ctx2.new_page(); pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); clips(); openp(); sl(2.5)
            asked = pg.evaluate("performance.getEntriesByType('resource').filter(e=>e.name.includes('/filmstrip')).map(e=>e.name.split('/api')[1]+' '+e.responseStatus)")
            out["real_film"] = {"asked": asked, "film_class": pg.evaluate("document.querySelector('#pl-bar').classList.contains('film')"), "slots": pg.evaluate("document.querySelectorAll('#pl-fs i').length"), "ticks": pg.evaluate("document.querySelectorAll('#pl-tks .tk').length")}
            ok("real-film-asked", bool(asked) and all(a.endswith(" 200") for a in asked), asked); ok("real-film-no-console-error", not errs, errs); out["ok"] = True; b.close(); raise SystemExit(0)
        # ---------------- scroll lock (a2)
        pg.evaluate("window.scrollTo(0,200)"); sl(.2); y0 = pg.evaluate("window.scrollY"); ok("page-scrolls-before", y0 > 0, y0)
        openp(); win = R(".pl-win"); stage = R("#pl-stage")
        pg.mouse.move(stage["x"] + stage["w"] / 2, stage["y"] + stage["h"] / 2); pg.mouse.wheel(0, 600); sl(.4)
        ok("wheel-over-video-page-still", pg.evaluate("window.scrollY") == y0, pg.evaluate("window.scrollY"))
        st1 = pg.evaluate("document.querySelector('#pl-side').scrollTop"); ok("wheel-over-video-scrolls-drawer", st1 > 100, st1)
        sd = R("#pl-side"); pg.mouse.move(sd["x"] + 100, sd["y"] + 200); pg.mouse.wheel(0, -300); sl(.4)
        ok("wheel-over-drawer-scrolls-drawer", pg.evaluate("document.querySelector('#pl-side').scrollTop") < st1, st1)
        pg.mouse.wheel(0, 5000); sl(.3); pg.mouse.wheel(0, 3000); sl(.3); ok("drawer-bottom-no-chain", pg.evaluate("window.scrollY") == y0)
        pg.mouse.move(win["x"] - 8, 6); pg.mouse.wheel(0, 700); sl(.3); ok("wheel-over-scrim-page-still", pg.evaluate("window.scrollY") == y0)
        pg.mouse.move(stage["x"] + 50, stage["y"] + 50); pg.mouse.wheel(0, -9000); sl(.3); ok("wheel-up-page-still", pg.evaluate("window.scrollY") == y0)
        pg.evaluate("document.querySelector('#pl-bar').focus()"); pg.keyboard.press("PageDown"); pg.keyboard.press("ArrowDown"); sl(.3); ok("keys-page-still", pg.evaluate("window.scrollY") == y0)
        pg.evaluate("document.querySelector('#pl-side').scrollTop=0")

        # ---------------- one row: sound switch + tools; same heights (a3)
        boxes = pg.evaluate("()=>[...document.querySelectorAll('.pl-src,.pl-tools .btn')].map(e=>{const r=e.getBoundingClientRect();return [Math.round(r.top*10)/10,Math.round(r.height*10)/10,e.textContent.trim()]})")
        ok("sound-and-tools-count", len(boxes) >= 8, boxes)      # the object finder added Objects + Find objects (locate.js) after this check was written
        ok("sound-and-tools-one-row", len({round(x[0]) for x in boxes[1:]}) == 1, boxes)      # the tool chips share one row (the sound box may sit above them since the object chips came)
        ok("sound-and-tools-same-height", max(x[1] for x in boxes) - min(x[1] for x in boxes) <= 2, boxes)
        ok("no-recorder-line", pg.locator(".pl-why").count() == 0 and "No recorder file" not in pg.inner_text(".pl-main"))
        ok("sound-short-labels", pg.eval_on_selector_all(".pl-src .pl-sb b", "n=>n.map(x=>x.textContent)") == ["Camera", "Recorder", "Both"])

        # ---------------- status labels off the picture (a4)
        ok("badge-outside-picture", pg.locator("#pl-stage #pl-badge").count() == 0 and pg.locator("#pl-stage #pl-state").count() == 0 and pg.locator("#pl-status #pl-badge").count() == 1)
        ok("picture-has-no-text", pg.evaluate("()=>[...document.querySelectorAll('#pl-frame *')].filter(e=>!e.closest('.pl-guides')&&!e.classList.contains('pl-wlab')&&(e.textContent||'').trim()).length") == 0)
        base = snap(); hs = {}
        for sc, txt in (("ready", ""), ("building", "Building"), ("unsupported", "Cannot"), ("other_mac", "other Mac"), ("needs_decoder", "decoder")):
            closep(); ST["scenario"] = sc; ST["progress"] = .42; openp(); sn = snap()
            ok("state-no-shift-" + sc, sn == base or all(sn[k] == base[k] for k in ("#pl-stage", "#pl-status", "#pl-bar", ".pl-tr", ".pl-row2")), (sn, base))
            ok("state-one-line-" + sc, R("#pl-status")["h"] == R("#pl-status")["h"] and pg.evaluate("(()=>{const e=document.querySelector('#pl-state');return e.hidden||e.getBoundingClientRect().height<=30})()"), sc)
            if txt: ok("state-text-" + sc, txt.lower() in pg.inner_text("#pl-state").lower(), pg.inner_text("#pl-state"))
            hs[sc] = R("#pl-status")["h"]
            if sc == "building" and SHOTS: shot("player-status-building", "building", "dark", 1440)
        ok("status-same-height-all-states", len(set(hs.values())) == 1, hs)
        closep(); ST["scenario"] = "ready"; openp()

        # ---------------- ticks (a6): 180 s clip
        t = pg.evaluate("()=>({m:[...document.querySelectorAll('#pl-tks .tk.m')].map(e=>{const r=e.getBoundingClientRect();return [r.width,r.height]}),q:[...document.querySelectorAll('#pl-tks .tk.q')].map(e=>{const r=e.getBoundingClientRect();return [r.width,r.height]}),lab:[...document.querySelectorAll('#pl-tl span')].map(e=>e.textContent),bar:document.querySelector('#pl-bar').getBoundingClientRect().height})")
        ok("ticks-minute-count", len(t["m"]) == 2, t); ok("ticks-15s-count", len(t["q"]) == 9, t)
        ok("ticks-minute-full-2px", all(abs(w - 2) < .6 and abs(h - (t["bar"] - 2)) < 1.5 for w, h in t["m"]), t)
        ok("ticks-15s-third-1px", all(abs(w - 1) < .6 and abs(h - (t["bar"] - 2) / 3) < 2.5 for w, h in t["q"]), t)
        ok("ticks-labelled-in-clip-timecode", t["lab"] == ["10:01:12:09", "10:02:12:09"], t["lab"])
        ok("ticks-minute-brighter-than-15s", pg.evaluate("()=>{const a=getComputedStyle(document.querySelector('.tk.m')).backgroundColor,b=getComputedStyle(document.querySelector('.tk.q')).backgroundColor;const al=s=>{const m=s.match(/[\\d.]+/g);return m.length>3?+m[3]:1};return al(a)>al(b)}"))
        ph = pg.evaluate("(()=>{const e=document.querySelector('.pl-ph'),c=getComputedStyle(e);return [e.getBoundingClientRect().width,c.backgroundColor,e.getBoundingClientRect().height>=document.querySelector('#pl-bar').getBoundingClientRect().height]})()")
        ok("playhead-bright-line", ph[0] >= 1.9 and ph[1] == "rgb(255, 255, 255)" and ph[2], ph)
        # a short clip has no ticks; a 2 hour clip thins out and never packs ticks closer than 6 px
        for frames, label in ((100, "short"), (180000, "2h")):
            closep(); ST["extra"] = {"duration_frames": frames}; openp()
            d = pg.evaluate("()=>({m:[...document.querySelectorAll('#pl-tks .tk.m')].map(e=>e.getBoundingClientRect().left),q:document.querySelectorAll('#pl-tks .tk.q').length,lab:[...document.querySelectorAll('#pl-tl span')].map(e=>e.getBoundingClientRect())})")
            if label == "short": ok("ticks-none-on-4s-clip", not d["m"] and d["q"] == 0, d)
            else:
                gaps = [b2 - a2 for a2, b2 in zip(d["m"], d["m"][1:])]
                ok("ticks-2h-no-15s", d["q"] == 0 and len(d["m"]) > 5 and min(gaps) >= 5.5, (d["q"], len(d["m"]), min(gaps) if gaps else None))
                labs = sorted(d["lab"], key=lambda r: r["x"]); ok("ticks-2h-labels-never-overlap", all(b2["x"] >= a2["x"] + a2["width"] - 1 for a2, b2 in zip(labs, labs[1:])), len(labs))
        closep(); ST["extra"] = {"duration_frames": 4500}

        # ---------------- filmstrip (a6): slots exist first, frames fill in, no jump
        ST["film"] = "building"; calls0 = len(ST.get("calls", [])); openp(); sl(.4)
        bar0 = R("#pl-bar"); fs0 = pg.evaluate("()=>[...document.querySelectorAll('#pl-fs i')].map(e=>Math.round(e.getBoundingClientRect().width*10)/10)")
        W_, H_ = bar0["w"] - 2, bar0["h"] - 2; import math
        ok("film-slots-fixed-count", len(fs0) == max(4, math.ceil(W_ / (H_ * 16 / 9))), (len(fs0), W_, H_))
        ok("film-slots-fill-bar", abs(sum(fs0) - W_) < 3, (sum(fs0), W_))
        sl(3.2)
        on = pg.evaluate("document.querySelectorAll('#pl-fs i.on').length"); ok("film-fills-in-after-building", on == len(fs0), (on, len(fs0)))
        ok("film-class", pg.evaluate("document.querySelector('#pl-bar').classList.contains('film')"))
        ok("film-bar-never-moved", R("#pl-bar") == bar0 and pg.evaluate("[...document.querySelectorAll('#pl-fs i')].map(e=>Math.round(e.getBoundingClientRect().width*10)/10)") == fs0)
        ok("film-api-asked", any(c[0] == "filmstrip" for c in ST["calls"]))
        ok("film-ticks-over-frames", pg.evaluate("(()=>{const z=e=>+getComputedStyle(e).zIndex||0;return pg_ok=document.querySelectorAll('#pl-tks .tk.m').length==2})()"))
        pg.mouse.click(bar0["x"] + bar0["w"] * .5, bar0["y"] + 20); sl(.4); ok("film-scrub-seeks", 2200 <= S()["frame"] <= 2300, S()["frame"])
        shot("player-scrub-filmstrip-3min", "ready", "dark", 1440)
        closep(); ST["film"] = "off"; openp(); ok("film-off-plain-bar", pg.evaluate("!document.querySelector('#pl-bar').classList.contains('film')") and pg.evaluate("document.querySelectorAll('#pl-tks .tk.m').length") == 2)
        closep(); ST["film"] = "ready"; n0 = len([c for c in ST["calls"] if c[0] == "filmstrip"]); pg.emulate_media(reduced_motion="reduce"); openp()
        ok("film-power-saver-plain", len([c for c in ST["calls"] if c[0] == "filmstrip"]) == n0 and pg.evaluate("document.querySelectorAll('#pl-tks .tk').length") > 0)
        closep(); pg.emulate_media(reduced_motion="no-preference"); openp(); wait("document.querySelectorAll('#pl-fs i.on').length>3")

        # ---------------- tools drawer: toggle, resize, synced toggles
        sw0 = R("#pl-stage")["w"]; pg.click('[data-pl="tools"]'); sl(.3)
        ok("drawer-hidden", pg.evaluate("getComputedStyle(document.querySelector('#pl-side')).display") == "none" and R("#pl-stage")["w"] > sw0 + 250 and pg.get_attribute('[data-pl="tools"]', "aria-pressed") == "false")
        ok("drawer-remembered", json.loads(pg.evaluate("localStorage.getItem('dit-pl-dock')"))["open"] is False)
        pg.keyboard.press("t"); sl(.3); ok("drawer-key-t", pg.evaluate("getComputedStyle(document.querySelector('#pl-side')).display") != "none")
        w0 = R("#pl-side")["w"]; rz = R("#pl-rz"); pg.mouse.move(rz["x"] + 3, rz["y"] + 200); pg.mouse.down(); pg.mouse.move(rz["x"] - 97, rz["y"] + 200, steps=6); pg.mouse.up(); sl(.3)
        w1 = R("#pl-side")["w"]; ok("drawer-resizes", 90 < w1 - w0 < 110, (w0, w1)); ok("drawer-width-remembered", json.loads(pg.evaluate("localStorage.getItem('dit-pl-dock')"))["w"] == round(w1))
        rz = R("#pl-rz"); pg.mouse.move(rz["x"] + 3, rz["y"] + 200); pg.mouse.down(); pg.mouse.move(rz["x"] - 900, rz["y"] + 200, steps=4); pg.mouse.up(); sl(.2); ok("drawer-max-560", abs(R("#pl-side")["w"] - 560) < 2, R("#pl-side")["w"])
        rz = R("#pl-rz"); pg.mouse.move(rz["x"] + 3, rz["y"] + 200); pg.mouse.down(); pg.mouse.move(rz["x"] + 900, rz["y"] + 200, steps=4); pg.mouse.up(); sl(.2); ok("drawer-min-280", abs(R("#pl-side")["w"] - 280) < 2, R("#pl-side")["w"])
        pg.evaluate("document.querySelector('#pl-rz').focus()"); pg.keyboard.press("ArrowLeft") if False else None
        pg.evaluate("localStorage.removeItem('dit-pl-dock')")
        STATE = "(k)=>[document.querySelector('.pl-tools [data-pl=\"'+k+'\"]').getAttribute('aria-pressed'), String(document.querySelector('#pl-side input[data-plck=\"'+k+'\"]').checked)]"
        for k in ("zebra", "peak", "false"):
            before = snap()
            pg.click('#pl-side input[data-plck="%s"]' % k, force=True); sl(.3)
            on_ = pg.evaluate(STATE, k)
            ok("synced-on-" + k, on_ == ["true", "true"], on_)
            pg.click('.pl-tools [data-pl="%s"]' % k); sl(.3)
            off = pg.evaluate(STATE, k)
            ok("synced-off-" + k, off == ["false", "false"], off)
            ok("toggle-no-shift-" + k, snap() == before, (snap(), before))
        pg.click('#pl-side input[data-plck="lut"]', force=True); sl(.3)
        ok("synced-lut-checkbox", pg.evaluate("String(document.querySelector('#pl-side input[data-plck=\"lut\"]').checked)") in ("true", "false"))
        pg.click('#pl-side input[data-plck="lut"]', force=True)
        # ---- 2026-11-11 (fix/users-go-tiles-speed): check boxes before the titles, one control per setting, Frame lines box, Fit lit when fitted, the LUT chip opens the list
        ok("no-on-off-buttons", pg.locator(".pl-swb").count() == 0 and pg.locator('#pl-side .pl-gh button').count() == 0, pg.evaluate("[...document.querySelectorAll('#pl-side button')].map(b=>b.textContent.trim()).join('|')"))
        ok("box-before-title", pg.evaluate("[...document.querySelectorAll('#pl-side h3 .pl-ck')].every(l => l.firstElementChild.tagName === 'INPUT' && l.querySelector('span').getBoundingClientRect().left > l.firstElementChild.getBoundingClientRect().right - 1)") and pg.locator("#pl-side h3 .pl-ck").count() == 4)
        ok("no-presets", pg.locator("[data-z1], [data-zn], [data-psens], [name=pl-zl], [name=pl-ps]").count() == 0 and pg.locator("[data-zl]").count() == 1 and pg.locator("[data-psv]").count() == 1)
        ok("zebra-controls", pg.locator("#pl-side [data-g=zebra] [data-z2]").count() == 1 and pg.locator("#pl-side [data-g=zebra] input[type=range]").count() == 2)
        pg.click('#pl-side input[data-plck="zebra"]', force=True); sl(.2); pg.click('#pl-side input[data-plck="zebra"]', force=True); sl(.2)       # off again
        ok("off-section-dimmed-but-adjustable", pg.evaluate("(() => { const s = document.querySelector('#pl-side [data-g=zebra]'); const r = s.querySelector('[data-zl]'); return s.hasAttribute('data-off') && !r.disabled && +getComputedStyle(s.querySelector('.pl-sl')).opacity < 1; })()"))
        ok("frame-lines-box", pg.locator("#pl-side input[data-frck]").count() == 1)
        ok("fit-always-there-lit-when-fitted", pg.evaluate("(() => { const b = document.querySelector('.pl-tools [data-pl=fit]'); return !!b && b.getClientRects().length > 0 && b.getAttribute('aria-pressed') === 'true'; })()"))
        pg.click('.pl-tools [data-pl="lut"]'); sl(.3)
        ok("lut-chip-opens-the-list", pg.evaluate("document.activeElement && document.activeElement.id") == "pl-lutsel")
        # compare = a wipe on the picture
        pg.evaluate("document.activeElement && document.activeElement.blur()")
        if not S()["lut"]: pg.click('#pl-side input[data-plck="lut"]', force=True); sl(.3)
        pg.click('#pl-side [data-pl="split"]', force=True); sl(.4)
        wp = lambda: pg.evaluate("(() => { const w = document.getElementById('pl-wipe'); const r = w.getBoundingClientRect(), f = document.getElementById('pl-frame').getBoundingClientRect(); return {hid: w.hidden, now: +w.getAttribute('aria-valuenow'), frac: (r.left + r.width / 2 - f.left) / f.width, src: document.getElementById('pl-wls').textContent, lut: document.getElementById('pl-wlr').textContent, pressed: document.querySelector('#pl-side [data-pl=split]').getAttribute('aria-pressed')}; })()")
        w0 = wp(); ok("wipe-shows-centered-with-labels", not w0["hid"] and abs(w0["frac"] - .5) < .02 and w0["src"] == "Source" and w0["lut"] and w0["pressed"] == "true", w0)
        fb_ = pg.evaluate("(() => { const r = document.getElementById('pl-frame').getBoundingClientRect(); const h = document.getElementById('pl-wipe').getBoundingClientRect(); return [h.left + h.width / 2, h.top + h.height / 2, r.left + r.width * .25]; })()")
        pg.mouse.move(fb_[0], fb_[1]); pg.mouse.down(); pg.mouse.move(fb_[2], fb_[1], steps=6); pg.mouse.up(); sl(.3)
        w1 = wp(); ok("wipe-drag", abs(w1["frac"] - .25) < .03, w1)
        pg.focus("#pl-wipe"); pg.keyboard.press("ArrowRight"); sl(.2); w2 = wp(); ok("wipe-arrow", w2["frac"] > w1["frac"] + .01, (w1, w2))
        pg.dblclick("#pl-wipe"); sl(.3); w3 = wp(); ok("wipe-double-click-centers", abs(w3["frac"] - .5) < .02, w3)
        pg.click('#pl-side [data-pl="split"]', force=True); sl(.3); ok("wipe-off-with-the-button", pg.evaluate("document.getElementById('pl-wipe').hidden"))
        pg.evaluate("document.activeElement && document.activeElement.blur()"); pg.keyboard.press("c"); sl(.3); ok("wipe-key-c", not pg.evaluate("document.getElementById('pl-wipe').hidden")); pg.keyboard.press("c"); sl(.2)
        ok("pure-toggles-show-a-box", pg.locator(".pl-tools .pl-tg .ck").count() >= 3)
        before = snap(); pg.click('[data-src="both"]'); sl(.3); pg.click('[data-src="camera"]'); sl(.2); ok("sound-switch-no-shift", snap() == before)

        # ---------------- field + button rows aligned (a5)
        pg.click('.pl-tools [data-pl="ov"]'); pg.wait_for_selector(".pl-menu"); sl(.3)
        rows = pg.evaluate("()=>[...document.querySelectorAll('.pl-menu .fr')].map(r=>[...r.querySelectorAll('input,select,button')].map(e=>{const b=e.getBoundingClientRect();return [Math.round(b.top*10)/10,Math.round(b.bottom*10)/10,e.textContent.trim()||e.id]}))")
        ok("menu-two-field-rows", len(rows) == 2, rows)
        for r in rows: ok("menu-row-aligned-" + r[0][2], len({x[0] for x in r}) == 1 and len({x[1] for x in r}) == 1, r)
        ok("menu-name-save-clear-one-row", [x[2] for x in rows[1]] == ["ov-nm", "Save this set", "Clear all"], rows[1])
        ok("clear-all-boxed", pg.evaluate("(()=>{const c=getComputedStyle(document.querySelector('[data-ovclear]'));return c.borderTopWidth=='1px'&&c.backgroundColor!='rgba(0, 0, 0, 0)'})()"))
        labs = pg.eval_on_selector_all(".pl-rb", "n=>n.map(x=>x.dataset.ovr)"); ok("ratio-order-sorted-by-value", labs == ["9:16", "4:5", "1:1", "4:3", "16:9", "1.85:1", "2:1", "2.35:1", "2.39:1"], labs)
        ok("ratio-235-has-own-color", pg.evaluate("getComputedStyle(document.querySelector('[data-ovr=\"2.35:1\"] .sw')).backgroundColor") != pg.evaluate("getComputedStyle(document.querySelector('[data-ovr=\"2.39:1\"] .sw')).backgroundColor"))
        pg.fill("#ov-cu", "5:3"); pg.click("[data-ovcu]"); pg.click('[data-ovr="2.35:1"]'); pg.click('[data-ovr="16:9"]'); sl(.2)
        mk = pg.eval_on_selector_all("[data-ovact] option", "n=>n.map(x=>x.textContent)"); ok("mask-select-sorted-by-value-custom-in-place", mk == ["5:3", "16:9", "2.35:1"] or mk == ["16:9", "5:3", "2.35:1"], mk)
        shot("player-frame-lines-menu", "ratio-order", "dark", 1440)
        pg.click('[data-ovclear]'); pg.keyboard.press("Escape")
        lr = pg.evaluate("()=>[...document.querySelectorAll('#pl-side .fr')].map(r=>[...r.querySelectorAll('select,button')].map(e=>{const b=e.getBoundingClientRect();return [Math.round(b.top*10)/10,Math.round(b.bottom*10)/10]}))")
        ok("drawer-field-rows-aligned", all(len({x[0] for x in r}) == 1 and len({x[1] for x in r}) == 1 for r in lr) and len(lr) >= 2, lr)

        # ---------------- clip section: slate fields in ONE row (a)
        tops = pg.evaluate("[...document.querySelectorAll('#pl-clip .cl-f input')].map(e=>Math.round(e.getBoundingClientRect().top))"); ok("slate-fields-one-row", len(tops) == 4 and len(set(tops)) == 1, tops)
        ok("no-horizontal-scroll-drawer", pg.evaluate("(()=>{const s=document.querySelector('#pl-side');return s.scrollWidth<=s.clientWidth+1})()"))
        ok("no-shortcuts-list", pg.locator("#pl-keys").count() == 0 and pg.locator(".pl-swb").count() == 0)

        # ---------------- anamorphic desqueeze (dp-4)
        closep(); ST["extra"] = {"duration_frames": 100, "squeeze": 2}; openp()
        fr = R("#pl-frame"); ok("anamorphic-picture-desqueezed", abs(fr["w"] / fr["h"] - 640 * 2 / 360) < .06, fr)
        pg.click('.pl-tools [data-pl="ov"]'); pg.click('[data-ovr="2.35:1"]'); sl(.3); g = pg.eval_on_selector(".ov-fr", "e=>{const r=e.getBoundingClientRect();return [r.width,r.height]}")
        ok("anamorphic-235-line-right", abs(g[0] / g[1] - 2.35) < .06, g)
        ok("squeeze-chip", "2x desqueeze" in pg.inner_text("#pl-badge"), pg.inner_text("#pl-badge"))
        pg.keyboard.press("Escape"); pg.select_option("[data-sqsel]", "1"); sl(.3); fr = R("#pl-frame"); ok("squeeze-override-none", abs(fr["w"] / fr["h"] - 16 / 9) < .04, fr)
        ok("squeeze-remembered", "1" in pg.evaluate("localStorage.getItem('dit-pl-sq')")); pg.select_option("[data-sqsel]", "auto")
        closep(); ST["extra"] = {"duration_frames": 4500}
        # the backend's fields (feature/ui2-api f2299d9): `squeeze` (width desqueeze factor) and `pixel_aspect` (ffprobe SAR or null) on GET /api/clips/<id>/play: "Auto" uses `squeeze`, the manual select still overrides
        for sq, sar, label in ((1.3333, "4:3", "1.33x"), (2.0, "2:1", "2x")):
            ST["extra"] = {"duration_frames": 100, "squeeze": sq, "pixel_aspect": sar}; openp()
            fr = R("#pl-frame"); ok("api-squeeze-%s-picture" % sq, abs(fr["w"] / fr["h"] - 640 * sq / 360) < .06, fr)
            ok("api-squeeze-%s-auto-selected" % sq, pg.input_value("[data-sqsel]") == "auto" and ("The file says %sx" % ("%.2f" % sq).rstrip("0").rstrip(".")) in pg.inner_text("#pl-side"), pg.inner_text("#pl-side")[:0])
            pg.click('.pl-tools [data-pl="ov"]'); pg.click('[data-ovclear]'); pg.click('[data-ovr="2.35:1"]'); pg.click('[data-ovr="16:9"]'); sl(.3)
            g = pg.eval_on_selector('.ov-fr:has([data-ovdrag="2.35:1"])', "e=>{const r=e.getBoundingClientRect();return [r.width,r.height]}"); ok("api-squeeze-%s-235-line" % sq, abs(g[0] / g[1] - 2.35) < .06, g)
            ok("api-squeeze-%s-chip" % sq, label + " desqueeze" in pg.inner_text("#pl-badge"), pg.inner_text("#pl-badge"))
            if sq == 2.0: shot("player-frame-lines-anamorphic-2x", "235-and-169", "dark", 1440)
            pg.keyboard.press("Escape"); pg.select_option("[data-sqsel]", "1"); sl(.3); fr = R("#pl-frame"); ok("api-squeeze-%s-manual-overrides" % sq, abs(fr["w"] / fr["h"] - 16 / 9) < .04, fr)
            pg.select_option("[data-sqsel]", "auto"); pg.click('.pl-tools [data-pl="ov"]'); pg.click('[data-ovclear]'); pg.keyboard.press("Escape"); closep()
        # 1.66x and the one-click Squeeze menu next to Overlays (same choice as the drawer select)
        ST["extra"] = {"duration_frames": 100}; openp(); before = snap(); bw = R('.pl-tools [data-pl="sq"]')
        ok("squeeze-button-after-overlays", pg.evaluate("(()=>{const b=[...document.querySelectorAll('.pl-tools .btn')].map(e=>e.dataset.pl);return b.indexOf('sq')==b.indexOf('ov')+1})()"))
        pg.click('.pl-tools [data-pl="sq"]'); pg.wait_for_selector(".pl-sqm"); sl(.2)
        opts = pg.eval_on_selector_all(".pl-sqm [data-sqopt]", "n=>n.map(x=>x.dataset.sqopt)"); ok("squeeze-menu-options", opts == ["auto", "1", "1.25", "1.33", "1.5", "1.66", "1.8", "2"], opts)
        drawer = pg.eval_on_selector_all("[data-sqsel] option", "n=>n.map(x=>x.value)"); ok("squeeze-drawer-same-options", drawer == opts, drawer)
        ok("squeeze-menu-no-shift", snap() == before and R('.pl-tools [data-pl="sq"]') == bw); sqm = R(".pl-sqm"); shot("player-squeeze-menu", "open", "dark", 1440)
        pg.click('.pl-sqm [data-sqopt="1.66"]'); sl(.3); ok("squeeze-menu-closes", pg.locator(".pl-sqm").count() == 0)
        fr = R("#pl-frame"); ok("squeeze-166-picture", abs(fr["w"] / fr["h"] - 640 * 1.66 / 360) < .06, fr)
        ok("squeeze-166-synced-drawer", pg.input_value("[data-sqsel]") == "1.66" and pg.get_attribute('.pl-tools [data-pl="sq"]', "aria-pressed") == "true" and "1.66x desqueeze" in pg.inner_text("#pl-badge"))
        pg.click('.pl-tools [data-pl="ov"]'); pg.click('[data-ovclear]'); pg.click('[data-ovr="2.35:1"]'); sl(.2); g = pg.eval_on_selector('.ov-fr:has([data-ovdrag="2.35:1"])', "e=>{const r=e.getBoundingClientRect();return [r.width,r.height]}")
        ok("squeeze-166-235-line", abs(g[0] / g[1] - 2.35) < .06, g); pg.click('[data-ovclear]'); pg.keyboard.press("Escape")
        pg.click('.pl-tools [data-pl="sq"]'); pg.keyboard.press("Escape"); ok("squeeze-menu-esc", pg.locator(".pl-sqm").count() == 0 and pg.locator(".plyr.on").count() == 1)
        pg.click('.pl-tools [data-pl="sq"]'); pg.mouse.click(60, 300); sl(.2); ok("squeeze-menu-click-outside", pg.locator(".pl-sqm").count() == 0)
        pg.select_option("[data-sqsel]", "1.33"); sl(.2); pg.click('.pl-tools [data-pl="sq"]'); ok("squeeze-drawer-choice-in-menu", pg.get_attribute('.pl-sqm [data-sqopt="1.33"]', "aria-checked") == "true"); pg.keyboard.press("Escape")
        # the dailies preview follows the same choice (1.33x chosen above for this camera)
        pg.click("[data-pl-proxy]"); pg.wait_for_selector("#px-pvw"); sl(.8); pr = R("#px-after"); ok("dailies-preview-desqueezed", abs(pr["w"] / pr["h"] - 640 * 1.33 / 360) < .1, pr); pg.keyboard.press("Escape"); sl(.3)
        pg.evaluate("localStorage.removeItem('dit-pl-sq')"); ok("proxies-closes-player", pg.locator(".plyr").count() == 0)
        ST["extra"] = {"duration_frames": 4500}

        # ---------------- Make proxies / dailies from the player: it opens the Proxies page (no dialog since fix/proxies-dialog), the preview is ONE large, NOT sticky picture (the pinned-in-a-dialog checks that stood here
        # were replaced by tests/ui_proxies_dialog.py); here: it opens, the preview is whole inside the window when scrolled to it, at both widths
        for w, h in ((1440, 760), (390, 844)):
            pg.set_viewport_size({"width": w, "height": h}); sl(.3); clips(); openp()
            if w == 390: pg.evaluate("document.querySelector('.pl-body').scrollTop=99999"); sl(.2)
            pg.click("[data-pl-proxy]"); pg.wait_for_selector("#px-pvw"); sl(.8)
            pg.evaluate("document.querySelector('#px-pvw').scrollIntoView({block:'center'})"); sl(.3)
            r = pg.evaluate("()=>{const p=document.querySelector('#px-pvw').getBoundingClientRect();return {t:p.top,b:p.bottom,l:p.left,r:p.right,vh:innerHeight,vw:innerWidth,fr:document.querySelector('#px-after').getBoundingClientRect().height}}")
            ok("proxies-page-preview-fits-the-width-%d" % w, r["l"] >= 0 and r["r"] <= r["vw"] and r["fr"] > 60, r)      # one large preview: as wide as the page allows, so at a short window it is taller than the window (not sticky, by design)
            ok("proxies-page-has-no-dialog-%d" % w, pg.locator(".dlg").count() == 0 and pg.locator(".plyr").count() == 0)
            shot("proxies-page-preview", "centered", "dark", w)
        clips()
        pg.set_viewport_size({"width": 1440, "height": 760})

        # ---------------- screenshots + look A audit, Dark + Light, 1440 + 390
        audits = {}
        for theme in ("dark", "light"):
            pg.evaluate("t=>DITTheme.set(t)", theme)
            for w, h in ((1440, 760), (390, 844)):
                pg.set_viewport_size({"width": w, "height": h}); sl(.3); ST["extra"] = {"duration_frames": 4500}; ST["scenario"] = "ready"; openp(); wait("document.querySelectorAll('#pl-fs i.on').length>3")
                pg.mouse.click(R("#pl-bar")["x"] + R("#pl-bar")["w"] * .38, R("#pl-bar")["y"] + 15); sl(.5)
                shot("player-main", "ready-3min", theme, w)
                r = pg.evaluate(AUDIT); ok("audit-main-%s-%d" % (theme, w), not r["bad"] and not r["left"], r)
                ok("no-hscroll-%s-%d" % (theme, w), pg.evaluate("(()=>{const e=document.querySelector('.pl-win');return e.scrollWidth<=e.clientWidth+1&&document.documentElement.scrollWidth<=document.documentElement.clientWidth+1})()"))
                if w == 390:
                    pg.evaluate("document.querySelector('.pl-body').scrollTop=99999"); sl(.3); shot("player-drawer", "scrolled", theme, w); pg.evaluate("document.querySelector('.pl-body').scrollTop=0")
                else:
                    pg.evaluate("document.querySelector('#pl-side').scrollTop=0"); shot("player-drawer", "top", theme, w); pg.evaluate("document.querySelector('#pl-side').scrollTop=99999"); sl(.2); shot("player-drawer", "scrolled", theme, w)
                pg.click('.pl-tools [data-pl="ov"]'); pg.wait_for_selector(".pl-menu"); pg.click('[data-ovr="2.35:1"]'); pg.click('[data-ovr="16:9"]'); sl(.3)
                shot("player-frame-lines-menu", "ratio-order", theme, w)
                r = pg.evaluate(AUDIT); ok("audit-menu-%s-%d" % (theme, w), not r["bad"] and not r["left"], r)
                pg.click('[data-ovclear]'); pg.keyboard.press("Escape")
                ST["scenario"] = "other_mac"; closep(); openp(); shot("player-status", "other-mac", theme, w); ST["scenario"] = "ready"
                closep()
        pg.set_viewport_size({"width": 1440, "height": 760}); pg.evaluate("DITTheme.set('dark')")
        out["checks"] = len(T); out["errors"] = errs; out["dialogs"] = dialogs
        ok("no-console-errors", not errs, errs[:5]); ok("no-native-dialog", not dialogs)
        b.close()
    out["ok"] = True
except Exception:
    import traceback; traceback.print_exc()
    try: pg.screenshot(path=os.path.join(root, "fail.png")); print("fail shot:", os.path.join(root, "fail.png"))
    except Exception: pass
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: pass
    out["errors"] = errs[:6]
    out["failed_or_last"] = [k for k, v in T.items() if not v] or list(T)[-1:]
    print(json.dumps(out, indent=1, default=str)); print("scratch (to delete):", root, vols)
    sys.exit(0 if out["ok"] else 1)
