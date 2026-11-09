"""Shots of the player, Make proxies / dailies, the queue and the power indicators, from the REAL app with the fixture API (tests/player_fixture.py, fixture only), plus an idle / playing CPU measurement.
ONE headless Chromium with a temp profile (one browser, a new context per theme and size), closed at the end. Dark and Light, 1440 and 390; a tall 390 page is cut into parts of at most 2600 px (under 20:1).
Usage: shots_player.py <out-dir>      Sends nothing anywhere."""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
import player_fixture as FX
OUT = sys.argv[1]
PORT = 2598
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
os.makedirs(OUT, exist_ok=True); os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uishot-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0")
subprocess.run([py, os.path.join(os.path.dirname(__file__), "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uishotvols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
media = FX.make_media(os.path.join(root, "fxmedia"))


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


made, perf, errs = [], {}, []
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("GET", "/projects")["projects"][0]["id"]; call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader", "--autoplay-policy=no-user-gesture-required"])
        for theme in (("dark", "light") if not os.environ.get("PERF_ONLY") else ()):
            for w, h in ((1440, 1000), (390, 844)):
                ST = {"scenario": "ready", "log": None}
                ctx = b.new_context(viewport={"width": w, "height": h}); FX.install(ctx, ST, media); pg = ctx.new_page()
                pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
                pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.evaluate("t=>DITTheme.set(t)", theme); pg.evaluate("DITQueue.live([])"); pg.wait_for_timeout(400)
                tag = "%s-%d" % (theme, w)
                sl = lambda x: pg.wait_for_timeout(int(x * 1000))

                def shot(name, parts=False):
                    path = os.path.join(OUT, "%s-%s.png" % (name, tag))
                    if parts and w == 390:
                        n = pg.evaluate("document.documentElement.scrollHeight"); pg.set_viewport_size({"width": 390, "height": min(n, 2600)}); sl(.4); n = pg.evaluate("document.documentElement.scrollHeight"); off = 0; k = 0
                        while off < n:
                            k += 1; pth = os.path.join(OUT, "%s-%s%s.png" % (name, tag, "-p%d" % k if n > 2600 else "")); pg.screenshot(path=pth, full_page=True, clip={"x": 0, "y": off, "width": 390, "height": min(2600, n - off)}); made.append(pth); off += 2600
                        pg.set_viewport_size({"width": 390, "height": 844}); return
                    pg.screenshot(path=path); made.append(path)

                def clips():
                    pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="library"]'); pg.wait_for_selector("#lkind"); pg.click('[data-kind="video"]'); pg.wait_for_selector(".clr.vid", timeout=20000); sl(.6)

                def openp():
                    pg.locator(".clr.vid .th").first.click(); pg.wait_for_selector(".plyr.on"); pg.wait_for_function("DITPlayer.state()&&DITPlayer.state().mode==='video'", timeout=8000) if False else None
                    for _ in range(60):
                        if pg.evaluate("()=>{const s=DITPlayer.state();return !!(s&&s.mode&&document.querySelector('#pl-state').hidden!==undefined)}"): break
                        sl(.1)
                    sl(1.0)

                def closep(): pg.keyboard.press("Escape"); sl(.4)
                def phone_part2():
                    if w == 390: pg.evaluate("()=>{document.querySelector('.pl-body').scrollTop=9999}"); sl(.3)
                def phone_top():
                    if w == 390: pg.evaluate("()=>{document.querySelector('.pl-body').scrollTop=0}"); sl(.3)

                clips()
                # 1. the player with video + linked recorder sound
                openp(); pg.click('[data-pl="play"]'); sl(.9); pg.keyboard.press("Space"); pg.keyboard.press("a"); sl(.5); pg.keyboard.press("ArrowRight"); sl(.5)
                shot("player-sound"); phone_part2(); shot("player-sound-more") if w == 390 else None; phone_top()
                # 2. LUT on, and LUT vs No LUT side by side
                pg.keyboard.press("Home"); sl(.4)
                if not pg.evaluate("DITPlayer.state().lut"): pg.keyboard.press("l")
                sl(.6); shot("lut-on")
                pg.click('[data-pl="split"]') if w == 1440 else pg.evaluate("document.querySelector('[data-pl=split]').click()"); sl(.6); shot("lut-vs-no-lut-side-by-side")
                pg.evaluate("document.querySelector('[data-pl=split]').click()"); sl(.2)
                # 3. false colour with the BMD legend, zebra, peaking
                pg.keyboard.press("f"); sl(.7); shot("false-color-legend"); pg.keyboard.press("f")
                pg.keyboard.press("z"); sl(.6); shot("zebra"); pg.keyboard.press("z")
                pg.keyboard.press("p"); sl(.6); shot("peaking"); pg.keyboard.press("p")
                # 4. overlays: 16:9 + 9:16 with the mask, the menu with the opacity sliders
                pg.click('.pl-tools [data-pl="ov"]'); pg.wait_for_selector(".pl-menu"); pg.click('[data-ovr="16:9"]'); pg.click('[data-ovr="9:16"]'); pg.check('[data-ovx="thirds"]'); pg.select_option("[data-ovsafe]", "93/90"); sl(.4)
                pg.select_option("[data-ovact]", "9:16"); sl(.3); shot("overlays-menu-and-sliders"); pg.keyboard.press("Escape"); sl(.3); shot("overlays-16x9-9x16-mask")
                pg.click('.pl-tools [data-pl="ov"]'); pg.click("[data-ovclear]"); pg.keyboard.press("Escape"); sl(.2)
                closep()
                # 5. RAW "building proxy" with frame stills
                ST["scenario"] = "building"; ST["progress"] = .42; openp()
                for _ in range(3): pg.keyboard.press("ArrowRight"); sl(.35)
                shot("raw-building-proxy-stills"); closep(); ST["scenario"] = "ready"
                # 6. the other states, one calm screen each
                for sc, nm in (("needs_decoder", "state-needs-decoder"), ("other_mac", "state-other-mac")):
                    ST["scenario"] = sc; openp(); shot(nm); closep()
                ST["scenario"] = "ready"

                # 7. Make proxies / dailies: dialog, transform preview, progress
                pg.locator(".clr.vid [data-sel]").first.check(); pg.click("[data-bproxy]"); pg.wait_for_selector("#px-root .px-tile"); sl(1.2)
                pg.evaluate("document.querySelector('.dlg-bg').scrollTop=0"); shot("proxies-dialog", parts=True)
                pg.locator("#px-after").scroll_into_view_if_needed(); sl(.3); pg.evaluate("()=>{document.querySelector('#px-pv').scrollIntoView({block:'start'});document.querySelector('.dlg-bg').scrollTop-=110}"); sl(.3)
                shot("proxies-transform-preview")
                pg.locator('[data-ir="name"] [data-pxc="bgc"]').click(); pg.wait_for_selector(".px-cp"); sl(.3); shot("proxies-colour-picker"); pg.click(".px-cp [data-done]")
                pg.evaluate("document.querySelector('.dlg-bg').scrollTop=0"); pg.click('[data-pxgo="now"]'); sl(.8)
                pg.evaluate("DITQueue.load(true)"); sl(1.0); shot("proxies-progress"); closep()
                # 8. the queue: running, queued, failed with reasons, waiting for battery, stopped, on hold
                Q = ST["qjob"]
                ST["queue"] = [Q(1, "Review dailies · A001", "running", 12, 40), Q(2, "Edit proxies · B002", "queued", 0, 8), Q(3, "Review dailies · C003", "queued", 0, 5),
                               Q(4, "Review dailies · D004", "partial", 3, 4, failed_clips=[(1, "decoder_missing"), (2, "no_space")]),
                               Q(5, "Review dailies · E005", "queued", 0, 6, waiting="Waiting: battery 22%, floor 30%")]
                ST["offload"] = True; pg.click('.tab[data-v="offload"]'); pg.wait_for_selector("#queue-host .qj"); ST["power"]["battery"].update(pct=22, ac=False, charging=False, minutes_remaining=95); ST["power"].update(power_saver_active=True, active_because="on battery"); pg.evaluate("DITPower.read()"); pg.evaluate("DITQueue.load(true)"); sl(1.0)
                pg.evaluate("document.querySelector('#queue-host').scrollIntoView()"); sl(.3); shot("queue", parts=True)
                pg.click('[data-qj="1"] [data-qa="stop"]'); sl(.8); pg.click('#queue-host [data-qall="stop"]'); sl(.8); pg.evaluate("window.scrollTo(0,0)"); sl(.3); shot("queue-stopped-and-on-hold", parts=True)
                # 9. Settings: dailies after offload, power saver, floor
                pg.click('.tab[data-v="more"]'); pg.click('[data-go="system"]'); pg.wait_for_selector("#px-set-host"); sl(.5); pg.evaluate("document.querySelector('#px-set-host details').open=true"); pg.locator("#px-set-host").scroll_into_view_if_needed(); sl(.3); shot("settings-dailies-and-power")
                if w == 1440:
                    pg.evaluate("window.scrollTo(0,0)"); shot("header-battery-power-saver-queue")
                ctx.close()

        # ---- CPU: one idle page, one page playing with the LUT and false colour on (main-thread busy time over 6 s, from CDP Performance.getMetrics)
        ST = {"scenario": "ready", "log": None}; ctx = b.new_context(viewport={"width": 1440, "height": 1000}); FX.install(ctx, ST, media); pg = ctx.new_page(); pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.evaluate("DITQueue.live([])")
        cdp = ctx.new_cdp_session(pg); cdp.send("Performance.enable")
        m = lambda: {x["name"]: x["value"] for x in cdp.send("Performance.getMetrics")["metrics"]}

        def measure(label, secs=6):
            a = m(); t0 = time.time(); pg.wait_for_timeout(secs * 1000); c = m(); dt = time.time() - t0
            perf[label] = {"main_thread_busy_pct": round(100 * (c["TaskDuration"] - a["TaskDuration"]) / dt, 2), "script_pct": round(100 * (c["ScriptDuration"] - a["ScriptDuration"]) / dt, 2), "layout_pct": round(100 * (c["LayoutDuration"] - a["LayoutDuration"]) / dt, 2), "heap_mb": round(c["JSHeapUsedSize"] / 1e6, 1)}
        pg.wait_for_timeout(2500); measure("idle_page_offload")
        pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="library"]'); pg.wait_for_selector("#lkind"); pg.click('[data-kind="video"]'); pg.wait_for_selector(".clr.vid"); pg.wait_for_timeout(800); measure("idle_clips_page")
        pg.locator(".clr.vid .th").first.click(); pg.wait_for_selector(".plyr.on"); pg.wait_for_timeout(1500); pg.evaluate("document.querySelector('.plyr video').loop=true"); measure("player_open_paused")
        pg.keyboard.press("Space"); pg.wait_for_timeout(500); measure("player_playing_plain")
        pg.keyboard.press("l"); pg.keyboard.press("f"); pg.wait_for_timeout(500); measure("player_playing_lut_false_color")
        pg.keyboard.press("f"); pg.keyboard.press("z"); pg.keyboard.press("Space"); pg.wait_for_timeout(500); measure("paused_zebra_animating")
        ST["power"]["battery"].update(pct=50, ac=False, charging=False); ST["power"].update(power_saver_active=True, active_because="on battery"); pg.evaluate("DITPower.read()"); pg.wait_for_timeout(900); measure("paused_zebra_power_saver_static")
        pg.keyboard.press("z"); pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
        pg.evaluate("()=>Object.defineProperty(document,'hidden',{value:true,configurable:true})"); pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))"); measure("hidden_tab", 4)
        ctx.close(); b.close()
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: pass
    print(json.dumps({"shots": len(made), "files": [os.path.basename(x) for x in made], "console_errors": [e for e in errs if "400 (Bad Request)" not in e][:5], "perf": perf, "browser_instances": 1}, indent=1))
    print("scratch (to delete):", root, vols)
