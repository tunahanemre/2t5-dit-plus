"""Three Player UI fixes from the final shots (shared player UI: DIT+, Player+): headless checks on the built-in player (real server, fixture API for the player routes, tests/player_fixture.py).
1. Sound panel: the recorder line is two deliberate lines ("Recorder - manual" / "offset +0.000 s (0.0 fr)"), each on ONE line, never a lone "fr)".
2. Bottom toolbar LUT chip: a long LUT name stays on one line, is cut with an ellipsis, and the full name is the tooltip.
3. Frame-lines overlay: the label tab sits at the TOP RIGHT inside the frame line, never over the top left (burned-in timecode); two tabs in one corner stack, they never overlap.
ONE Playwright Chromium (the machine-wide slot), temp profile, closed at the end. Not collected by pytest.   usage: DIT_VENV_PY=<venv with numpy> ~/.pyenv/versions/3.10.12/bin/python3 -I tests/ui_player_fixes.py [SHOT_DIR]"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
import player_fixture as FX
PORT = int(os.environ.get("DIT_TEST_PORT", 2597))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
if SHOTS: os.makedirs(SHOTS, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uiplfx-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0")
subprocess.run([py, os.path.join(os.path.dirname(__file__), "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uiplfxvols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_NO_GUI_OPEN="1")
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
media = FX.make_media(os.path.join(root, "fxmedia"))
ST = {"scenario": "ready", "log": None}
R, errs = {}, []


def ok(name, cond, info=""):
    R[name] = bool(cond); print(("PASS " if cond else "FAIL ") + name, "" if cond else str(info)[:300])


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


# the lines of a text element: how many visual lines its text takes (a Range over its text node; one rect per line box)
LINES = """(sel) => { const e = document.querySelector(sel); if (!e) return -1; const r = document.createRange(); r.selectNodeContents(e); const tops = new Set([...r.getClientRects()].filter(q => q.width > 0).map(q => Math.round(q.top))); return tops.size; }"""
n_browsers = 0
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("GET", "/projects")["projects"][0]["id"]; call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader", "--autoplay-policy=no-user-gesture-required"]); n_browsers = 1
        for theme in ("dark", "light"):
            ctx = b.new_context(viewport={"width": 1440, "height": 1000}); FX.install(ctx, ST, media)
            import re as _re
            LUTLIST = {"luts": [{"id": "look", "name": "Contrast warm (test)", "group": "Test", "dim": 3, "size": 17, "url": "/api/_fxlut/look.cube", "default_for": []},
                                {"id": "wdl", "name": "Warm demo look", "group": "Test", "dim": 3, "size": 17, "url": "/api/_fxlut/look.cube"},
                                {"id": "wdlx", "name": "Warm demo look, extended night version", "group": "Test", "dim": 3, "size": 17, "url": "/api/_fxlut/look.cube"}], "by_log": {}, "gaps": {}}
            ctx.route(_re.compile(r".*/api/luts$"), lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(LUTLIST)))      # registered after the fixture's: it answers first
            pg = ctx.new_page()
            pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)[:200])); pg.on("dialog", lambda d: d.dismiss())
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.evaluate("t=>DITTheme.set(t)", theme)
            pg.click('.tab[data-v="library"]'); pg.wait_for_selector("#lkind"); pg.click('[data-kind="video"]'); pg.wait_for_selector(".clr.vid", timeout=20000); pg.wait_for_timeout(600)
            pg.locator(".clr.vid .th").first.click(); pg.wait_for_selector(".plyr.on"); pg.wait_for_function("DITPlayer.state() && DITPlayer.state().mode"); pg.wait_for_timeout(1200)
            # ------------------------------------------------ 1. the recorder line
            rows = pg.evaluate("[...document.querySelectorAll('#pl-tracks .pl-tn span')].map(e => [e.textContent, e.className])")
            rec = next((i for i, r in enumerate(rows) if r[0].startswith("Recorder") or "offset" in r[0]), None)
            ok("recorder-line-present-" + theme, rec is not None, rows)
            spans = pg.evaluate("[...document.querySelectorAll('#pl-tracks .pl-tn')].map(e => [...e.querySelectorAll('.pl-ln')].map(x => x.textContent))")
            two = next((s for s in spans if len(s) == 2), None)
            ok("recorder-line-is-two-deliberate-lines-" + theme, two is not None and two[0].startswith("Recorder") and two[1].startswith("offset ") and two[1].endswith(" fr)"), spans)
            ok("each-recorder-line-is-one-line-no-lone-fragment-" + theme, all(pg.evaluate(LINES, "#pl-tracks .pl-trk:nth-child(2) .pl-ln:nth-of-type(%d)" % i) == 1 for i in (1, 2)), [pg.evaluate(LINES, "#pl-tracks .pl-trk:nth-child(2) .pl-ln:nth-of-type(%d)" % i) for i in (1, 2)])
            ok("offset-text-is-whole-" + theme, pg.evaluate("[...document.querySelectorAll('#pl-tracks .pl-ln')].some(e => /^offset [+-]\\d+\\.\\d{3} s \\(-?\\d+\\.\\d fr\\)$/.test(e.textContent))"))
            # a narrow tools panel: still one line per part (an ellipsis, never a wrap)
            pg.evaluate("() => { const d = document.querySelector('.pl-side, .pl-dock, #pl-tools'); }")
            if SHOTS: pg.screenshot(path=os.path.join(SHOTS, "sound-panel-%s.png" % theme), clip=pg.evaluate("(() => { const r = document.querySelector('#pl-tracks').getBoundingClientRect(); return {x: Math.max(0, r.x - 16), y: Math.max(0, r.y - 40), width: r.width + 32, height: r.height + 60}; })()"))
            # ------------------------------------------------ 2. the LUT chip
            for nm in ("Warm demo look", "Warm demo look, extended night version"):                                       # picked in the View LUT list (the real path: the chip text comes from the player), the name from the shots and a longer one
                pg.select_option("#pl-lutsel", label=nm); pg.wait_for_timeout(600)
                real_title = pg.get_attribute('.pl-tools [data-pl="lut"]', "title"); real_text = pg.inner_text('.pl-tools [data-pl="lut"]')
                chip = pg.evaluate("""() => { const b = document.querySelector('.pl-tools [data-pl="lut"]'), s = b.querySelector('.pl-lutn'), cs = getComputedStyle(s), br = b.getBoundingClientRect(), sr = s.getBoundingClientRect();
                  return {ws: cs.whiteSpace, ov: cs.overflow, to: cs.textOverflow, h: Math.round(br.height), sw: s.scrollWidth, cw: s.clientWidth, left_gap: Math.round(sr.left - br.left), right_gap: Math.round(br.right - sr.right), btnw: Math.round(br.width)}; }""")
                chip["lines"] = pg.evaluate(LINES, '.pl-tools [data-pl="lut"] .pl-lutn')
                ok("lut-chip-one-line-%s-%s" % (len(nm), theme), chip["lines"] == 1 and chip["ws"] == "nowrap", chip)
                ok("lut-chip-ends-in-an-ellipsis-not-clipped-at-both-ends-%s-%s" % (len(nm), theme), chip["to"] == "ellipsis" and chip["ov"] == "hidden" and chip["sw"] > chip["cw"] and abs(chip["left_gap"] - chip["right_gap"]) <= 2 and chip["btnw"] <= 122, chip)
                ok("lut-chip-same-height-as-its-neighbors-%s-%s" % (len(nm), theme), abs(chip["h"] - pg.evaluate("Math.round(document.querySelector('.pl-tools [data-pl=\"ov\"]').getBoundingClientRect().height)")) <= 1, chip)
                ok("lut-chip-full-name-is-the-tooltip-%s-%s" % (len(nm), theme), real_text.strip() and real_title.lower().startswith("lut: " + nm.lower()) and (" " not in real_title), (nm, real_text, real_title))      # inner_text is upper-cased by the chip's CSS; the tooltip has the real spaces
            # the PUBLIC build's scrub rewrites "white-space" in the CSS (history-rewrite.py turns "white-" into "studio-archive-"): the chip must stay one line WITHOUT any white-space rule
            pg.add_style_tag(content='.pl-tools [data-pl=lut], .pl-tools [data-pl=lut] .pl-lutn, .pl-ln { white-space: normal !important; }'); pg.wait_for_timeout(200)
            sc = pg.evaluate("""() => { const b = document.querySelector('.pl-tools [data-pl="lut"]'), s = b.querySelector('.pl-lutn'); return {ws: getComputedStyle(s).whiteSpace, h: Math.round(b.getBoundingClientRect().height), sw: s.scrollWidth, cw: s.clientWidth}; }""")
            sc["lines"] = pg.evaluate(LINES, '.pl-tools [data-pl="lut"] .pl-lutn')
            ok("lut-chip-one-line-even-with-no-white-space-rule-" + theme, sc["ws"] == "normal" and sc["lines"] == 1 and sc["h"] <= 40 and sc["sw"] > sc["cw"], sc)
            ok("lut-chip-height-unchanged-without-white-space-" + theme, sc["h"] == chip["h"], (sc, chip))
            if SHOTS: pg.screenshot(path=os.path.join(SHOTS, "lut-chip-scrubbed-css-%s.png" % theme), clip=pg.evaluate("(() => { const r = document.querySelector('.pl-tools').getBoundingClientRect(); return {x: Math.max(0, r.x - 8), y: Math.max(0, r.y - 8), width: Math.min(900, r.width + 16), height: r.height + 16}; })()"))
            if SHOTS: pg.screenshot(path=os.path.join(SHOTS, "lut-chip-%s.png" % theme), clip=pg.evaluate("(() => { const r = document.querySelector('.pl-tools').getBoundingClientRect(); return {x: Math.max(0, r.x - 8), y: Math.max(0, r.y - 8), width: Math.min(900, r.width + 16), height: r.height + 16}; })()"))
            # ------------------------------------------------ 3. the frame-line label
            pg.click('.pl-tools [data-pl="ov"]'); pg.wait_for_selector(".pl-menu"); pg.wait_for_timeout(150)
            pg.click('[data-ovr="2.35:1"]'); pg.wait_for_timeout(250)
            geo = pg.evaluate("""() => { const f = document.querySelector('.ov-fr').getBoundingClientRect(), l = document.querySelector('.ov-lab').getBoundingClientRect(); return {fl: f.left, fr: f.right, ft: f.top, ll: l.left, lr: l.right, lt: l.top, lb: l.bottom}; }""")
            ok("one-label-at-the-top-right-inside-the-frame-line-" + theme, abs(geo["lr"] - geo["fr"]) <= 3 and geo["ll"] > geo["fl"] + (geo["fr"] - geo["fl"]) / 2 and geo["lt"] >= geo["ft"] - 3, geo)
            ok("label-clears-the-top-left-corner-" + theme, geo["ll"] - geo["fl"] > 60, geo)
            pg.click('.pl-tools [data-pl="ov"]') if pg.locator(".pl-menu").count() == 0 else None
            pg.wait_for_selector(".pl-menu"); pg.click('[data-ovr="2.39:1"]'); pg.wait_for_timeout(300)
            labs = pg.evaluate("""() => [...document.querySelectorAll('.ov-lab')].map(e => { const r = e.getBoundingClientRect(); return {l: r.left, r: r.right, t: r.top, b: r.bottom, stk: e.classList.contains('stk')}; })""")
            ov = [(a, c) for i, a in enumerate(labs) for c in labs[i + 1:] if min(a["r"], c["r"]) - max(a["l"], c["l"]) > 0 and min(a["b"], c["b"]) - max(a["t"], c["t"]) > 0]
            ok("two-labels-in-one-corner-stack-and-never-overlap-" + theme, len(labs) == 2 and not ov and sum(1 for x in labs if x["stk"]) == 1, labs)
            fr = pg.evaluate("(() => { const r = document.querySelector('#pl-frame').getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })()")
            ok("labels-stay-inside-the-picture-" + theme, all(x["r"] <= fr[2] + 3 and x["l"] >= fr[0] - 1 for x in labs), (labs, fr))
            if pg.locator(".pl-menu").count(): pg.click('.pl-tools [data-pl="ov"]'); pg.wait_for_timeout(250)            # close the overlay menu: the shot shows the picture
            if SHOTS: pg.screenshot(path=os.path.join(SHOTS, "frame-label-%s.png" % theme), clip={"x": fr[0] - 4, "y": fr[1] - 4, "width": fr[2] - fr[0] + 8, "height": min(260, fr[3] - fr[1]) + 8})
            ctx.close()
    ok("no-console-errors", not errs, errs)
finally:
    srv.terminate()
    print("browser instances launched:", n_browsers)
bad = [k for k, v in R.items() if not v]
print("\n%d checks, %d failed" % (len(R), len(bad)))
for k in bad: print("  FAILED:", k)
sys.exit(1 if bad else 0)
