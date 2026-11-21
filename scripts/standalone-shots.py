#!/usr/bin/env python3
"""Headless window shots of a standalone app on DEMO data, for its product page.

    python3 scripts/standalone-shots.py <player|sync> "<path to the .app>" <output folder>

Starts the app's own private service from the runtime inside the .app (the same environment the shell gives it, a temporary data folder, an ephemeral port, loopback only), makes demo media
with the bundled ffmpeg, loads the window page in ONE headless Playwright Chromium (temporary profile, closed at the end; the machine-wide browser slot applies) and saves PNG shots.
The shell's job of adding the token header is done here by a route handler. Nothing opens on a screen; nothing of the app's real data folder is touched.
Run it with the Python that has Playwright (pyenv 3.10.12).
"""
import json, os, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request

which, app, out = sys.argv[1], sys.argv[2], sys.argv[3]
rt = os.path.join(app, "Contents", "Resources", "runtime")
os.makedirs(out, exist_ok=True)
work = tempfile.mkdtemp(prefix="sa-shots-")
data, demo, exp = [os.path.join(work, n) for n in ("data", "demo", "exports")]
for d in (data, demo, exp):
    os.makedirs(d, exist_ok=True)
FF = os.path.join(rt, "app", "vendor", "ffmpeg", "ffmpeg")
spec = {"player": ("DIT_PLAYER_ONLY", "standalone.token", "player.db"), "sync": ("DIT_SYNC_ONLY", "sync-plus.token", "sync-plus.db")}[which]
shots = []


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def ff(*a):
    subprocess.run([FF, "-v", "error", "-y", *a], check=True)


port = free_port()
home = os.path.join(work, "home")
os.makedirs(home)
os.makedirs(os.path.join(home, "Movies", "2T5 Player+"))      # the dialog's default folder ~/Movies/2T5 Player+/Exports needs its parent (this HOME is a temporary one)
os.makedirs(os.path.join(home, "Movies", "2T5 Sync+"))
env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": home, "LANG": "en_US.UTF-8", spec[0]: "1", "DIT_STANDALONE_APP": "1", "DIT_DATA": data, "DIT_STATE_DIR": os.path.join(data, "state"),
       "DIT_DB_PATH": os.path.join(data, spec[2]), "DIT_STANDALONE_DIR": data, "DIT_TELEGRAM_ENV": os.path.join(data, "state", "none-t.env"), "DIT_REPL_TOKEN_FILE": os.path.join(data, "state", "none-r.env"),
       "DIT_PORT": str(port), "DIT_BIND_TAILNET": "0", "DIT_BIND_LAN": "0", "DIT_PARENT_PID": str(os.getpid()), "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
       "PYTHONPATH": os.path.join(rt, "app") + ":" + os.path.join(rt, "site-packages"), "DIT_NO_GUI_OPEN": "1", "DIT_NO_MACOS_NOTIFY": "1", "DIT_SYNC_EXPORT_ROOT": exp, "DIT_PLAYER_EXPORT_DEFAULT": exp}
fw = os.path.join(app, "Contents", "Frameworks")
if os.path.isdir(os.path.join(fw, "BlackmagicRawAPI.framework")):
    env["DIT_BRAW_LIB"] = fw
for k, f in (("DIT_BRAW2RAW", "braw2raw"), ("DIT_BRAW_FRAME", "dit-braw-frame")):
    p = os.path.join(rt, "app", "bin", f)
    if os.path.isfile(p):
        env[k] = p
svc = subprocess.Popen([os.path.join(rt, "python", "bin", "python3.12"), os.path.join(rt, "app", "server.py")], env=env, cwd=data, stdout=open(os.path.join(work, "service.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None, raw=False):
    tok = open(os.path.join(data, spec[1])).read().strip()
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None)
    req.add_header("X-DIT-Standalone", tok)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            b = r.read()
            return r.status, (b if raw else json.loads(b or b"{}"))
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:300]


def wait_service():
    for _ in range(300):
        try:
            h = json.load(urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port, timeout=2))
            if h.get("ok"):
                return
        except Exception:
            pass
        time.sleep(0.3)
    raise SystemExit("the service did not start: " + open(os.path.join(work, "service.log")).read()[-800:])


def make_cube(path):
    n = 17
    with open(path, "w") as f:
        f.write('TITLE "Warm demo look"\nLUT_3D_SIZE %d\n' % n)
        for b in range(n):
            for g in range(n):
                for r in range(n):
                    rr, gg, bb = r / (n - 1), g / (n - 1), b / (n - 1)
                    f.write("%.5f %.5f %.5f\n" % (min(1, rr * 1.10 + 0.02), gg * 0.98, max(0, bb * 0.80)))


try:
    wait_service()
    from playwright.sync_api import sync_playwright

    def snap(page, name, note=""):
        page.wait_for_timeout(700)
        p = os.path.join(out, name + ".png")
        page.screenshot(path=p)
        shots.append({"file": name + ".png", "what": note})
        print("shot", name)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--autoplay-policy=no-user-gesture-required"])   # ONE headless Chromium, closed below
        try:
            tok = lambda: open(os.path.join(data, spec[1])).read().strip()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.route("**/api/**", lambda route: route.continue_(headers={**route.request.headers, "x-dit-standalone": tok()}))      # the shell's job: it adds the token to the service's routes
            # no machine path in any shot: every path the service says (the temporary work folder, its real path under /private, the demo media, the export folder, the data folder) is shown as a neutral
            # one, e.g. "Save to" reads ~/Movies/2T5 Sync+/Exports/Day 1 demo. Responses only; nothing is sent back to the service with these names in this flow.
            LAB = "2T5 Sync+" if which == "sync" else "2T5 Player+"
            neutral = []
            for base_dir in {work, os.path.realpath(work)}:
                neutral += [(os.path.join(base_dir, "exports"), "~/Movies/%s/Exports" % LAB), (os.path.join(base_dir, "demo"), "~/Movies/%s/Day 1 demo" % LAB),
                            (os.path.join(base_dir, "home"), "~"), (os.path.join(base_dir, "data"), "~/Library/Application Support/%s" % LAB), (base_dir, "~/Movies/%s" % LAB)]
            neutral.sort(key=lambda t: -len(t[0]))

            def scrub(route):
                r = route.fetch(headers={**route.request.headers, "x-dit-standalone": tok()})
                body = r.body()
                if "json" in (r.headers.get("content-type") or "") or "text" in (r.headers.get("content-type") or ""):
                    t = body.decode("utf-8", "replace")
                    for old, new in neutral:
                        t = t.replace(old, new)
                    body = t.encode("utf-8")
                route.fulfill(response=r, body=body, headers={k: v for k, v in r.headers.items() if k.lower() not in ("content-length", "content-encoding")})
            page.unroute("**/api/**")
            page.route("**/api/**", scrub)
            base = "http://127.0.0.1:%d/" % port

            if which == "player":
                a, b, snd, lutdir = os.path.join(demo, "A001_C003_0612.mov"), os.path.join(demo, "A001_C004_0612.mov"), os.path.join(demo, "SOUND_ROLL_004.wav"), os.path.join(work, "luts")
                os.makedirs(lutdir)
                make_cube(os.path.join(lutdir, "Warm demo look.cube"))
                ff("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25:d=12", "-f", "lavfi", "-i", "sine=f=330:d=12", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-timecode", "10:21:05:00", a)
                ff("-f", "lavfi", "-i", "smptebars=s=1280x720:r=25:d=8", "-f", "lavfi", "-i", "sine=f=220:d=8", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-timecode", "10:22:40:00", b)
                ff("-f", "lavfi", "-i", "sine=f=660:d=12", "-ac", "2", "-c:a", "pcm_s24le", snd)
                print(call("POST", "/api/standalone/settings", {"lut_library_dir": lutdir, "export_dir": exp})[0], "settings")
                print(call("POST", "/api/standalone/open", {"paths": [a, b], "play": True})[0], "open")
                pl = call("GET", "/api/standalone/playlist")[1]
                first = pl["items"][0]["id"]
                print(call("POST", "/api/standalone/%s/sound" % first, {"path": snd})[0], "sound")
                page.goto(base, wait_until="load")
                page.wait_for_timeout(2500)
                page.wait_for_timeout(1500)
                snap(page, "player-01-clip-playing", "a clip playing, time code, the tools panel")
                # LUT compare: our own demo LUT from the LUT folder
                sel = page.locator("#pl-lutsel")
                if sel.count():
                    sel.select_option(label="Warm demo look")
                    page.wait_for_timeout(800)
                    page.locator('button[data-pl="split"]').click()
                    snap(page, "player-02-lut-compare", "the Compare wipe: source on the left, the LUT on the right")
                    page.locator('button[data-pl="split"]').click()
                # false color
                page.locator('input[data-plck="false"]').check(force=True)
                snap(page, "player-03-false-color", "false color with its legend")
                page.locator('input[data-plck="false"]').uncheck(force=True)
                # frame lines: the overlays menu, a 2.35:1 and a 9:16 frame on
                page.locator('button[data-pl="ov"]').first.click()
                page.wait_for_timeout(500)
                for r in ("2.35:1", "16:9"):
                    b_ = page.locator('button[data-ovr="%s"]' % r)
                    if b_.count():
                        b_.first.click()
                snap(page, "player-04-frame-lines", "frame lines (2.35:1 and 16:9) with the overlay menu")
                page.keyboard.press("Escape")
                # sound panel
                side = page.locator("#pl-side")
                if side.count():
                    side.screenshot(path=os.path.join(out, "player-05-sound-panel.png"))
                    shots.append({"file": "player-05-sound-panel.png", "what": "the tools side panel with the Sound section: a camera track and an attached recorder file"})
                    print("shot player-05-sound-panel")
                # playlist
                if not page.locator("#sl-drawer").is_visible():        # the list is open by default; open it only when it is not
                    page.locator("#sl-pl").click()
                snap(page, "player-06-playlist", "the playlist with two clips")
                # export
                page.locator("#sl-ex").click()
                snap(page, "player-07-export", "the export dialog")
                try:
                    page.locator('[data-pxgo="now"]').last.scroll_into_view_if_needed()
                    page.locator('[data-pxgo="now"]').last.click(timeout=5000)      # "Export now" in the dialog's footer
                    page.wait_for_timeout(2000)
                    page.get_by_text("done and verified").first.wait_for(state="visible", timeout=240000)      # the job card says so when the export is finished and checked
                except Exception as e:
                    print("export wait:", str(e)[:200])
                page.mouse.move(720, 450)
                fin = page.get_by_text("done and verified").first
                if fin.count():
                    fin.scroll_into_view_if_needed()          # the progress and the finished files sit below the preview: show them
                snap(page, "player-08-export-done", "an export finished: the files written and the checks")

            else:
                nz = os.path.join(work, "noise.wav")
                cam, snd = os.path.join(demo, "A001C001.mov"), os.path.join(demo, "SOUND_004.wav")
                cam2, snd2 = os.path.join(demo, "A001C002.mov"), os.path.join(demo, "SOUND_005.wav")
                # the same speech-like level on the camera's audio and the recorder's: syllables of different loudness with a gap every 1.6 s, so the waveform is not a flat band in the pictures
                # and the two stay the same signal (the match is by waveform)
                ENV = "volume='if(lt(mod(t,1.6),0.35),0.03,0.25+0.75*abs(sin(2*PI*t*1.7))*(0.55+0.45*sin(2*PI*t*0.31)))':eval=frame"
                ff("-f", "lavfi", "-i", "anoisesrc=d=10:c=pink:r=48000:a=0.5:seed=7", "-ac", "1", nz)
                ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=10", "-i", nz, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-timecode", "10:00:00:00", "-shortest", cam)
                ff("-i", nz, "-af", "adelay=400,volume=0.7", "-ac", "1", "-c:a", "pcm_s24le", "-write_bext", "1", "-metadata", "time_reference=1728000000", snd)
                ff("-f", "lavfi", "-i", "smptebars=s=640x360:r=25:d=7", "-f", "lavfi", "-i", "anoisesrc=d=7:c=white:r=48000:a=0.4:seed=3", "-af", ENV, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-timecode", "10:00:16:00", "-shortest", cam2)
                ff("-f", "lavfi", "-i", "anoisesrc=d=8:c=white:r=48000:a=0.4:seed=3", "-af", ENV, "-ac", "1", "-c:a", "pcm_s24le", "-write_bext", "1", "-metadata", "time_reference=1728768000", snd2)
                c, s = call("POST", "/api/sp/sessions", {"name": "Day 1 demo"})
                sid = s["id"]
                c, a = call("POST", "/api/sp/add", {"session": sid, "paths": [demo]})
                for _ in range(120):
                    st = call("GET", "/api/sp/batch/%s" % a["batch"])[1]
                    if isinstance(st, dict) and st.get("finished"):
                        break
                    time.sleep(0.5)
                for _ in range(120):                       # wait for the sweep to match
                    l = call("GET", "/api/sp/lanes?session=%d" % sid)[1]
                    if '"state": "matched"' in json.dumps(l):
                        break
                    time.sleep(1.5)
                # the page runs here in a plain browser, without the app's shell: give it a stand-in shell (as tests/spmock.py SHELL_JS does) whose pickers open nothing, so ADD FILES and ADD FOLDER
                # are enabled as they are in the real app (a plain browser shows them disabled, which is misleading in a product picture)
                page.add_init_script("""
                  window.__spShell = {
                    PickFiles: async () => [], PickFolder: async () => '', PickExportFolder: async () => '', Reveal: () => {},
                    PlaceDrop: async () => ({ok: true}), OpenDitPlus: async () => ({ok: false}), ConfirmDrop: async () => ({ok: true}),
                    SetSession: () => {}, TextFocus: () => {}, RemoveData: async () => [], Quit: () => {}
                  };
                  try { localStorage.setItem('dit-fs-mode', 'native'); } catch (e) {}
                """)
                page.goto(base, wait_until="load")
                page.wait_for_timeout(3000)
                fit = page.get_by_role("button", name="Fit", exact=False)
                if fit.count():
                    fit.first.click()
                snap(page, "sync-01-session-lanes", "the session lanes: camera tracks and sound tracks with matched clips")
                # the clip drawer: click a camera clip block
                blk = page.locator(".blk").first
                if blk.count():
                    blk.dblclick()                           # a double click opens the clip's details drawer
                    page.wait_for_timeout(800)
                    snap(page, "sync-02-clip-drawer", "the clip drawer for one clip")
                    page.keyboard.press("Escape")
                page.locator("button:visible", has_text="Export").first.click()
                bad = page.evaluate("() => { const t = document.body.innerText + [...document.querySelectorAll('input,textarea')].map((e) => e.value).join(' '); return /\\/var\\/|\\/private\\/|\\/Users\\/|\\/Volumes\\//.test(t); }")
                print("machine path visible in the export drawer:", bad)
                assert not bad, "a machine path is visible in the export drawer"
                snap(page, "sync-03-export-drawer", "the export drawer")
            print("page errors:", errs)
        finally:
            browser.close()
finally:
    svc.terminate()
    try:
        svc.wait(timeout=15)
    except Exception:
        svc.kill()
with open(os.path.join(out, "shots.json"), "w") as f:
    json.dump({"app": which, "shots": shots}, f, indent=1)
print(json.dumps({"app": which, "shots": [s["file"] for s in shots]}))
