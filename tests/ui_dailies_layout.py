"""Page test for the Dailies page layout (Make proxies / dailies lives in the Dailies tab: no popup, no drawer). Not collected by pytest.
ONE headless Playwright Chromium with a temp profile (a new context per theme and size), closed at the end; the REAL app on a private data folder, the player/queue API from tests/player_fixture.py (fixture only).
Checks (tests/ui_dailies_checks.js, loaded into the page), at 1440 and 390, Dark and Light:
  hand-off      Clips -> Make proxies keeps the selection ("1 clip selected" + Clear); Clear gives "all N clips"; opening the page starts NOTHING (no POST /api/proxies until the Start button is pressed)
  one scroller  no element in the page scrolls; the document is the one scroll container (no nested scrolling)
  no overlap    scrolling top to bottom, elementFromPoint at the centre of every control returns that control (the sticky preview never covers a setting); the preview box never intersects a control box
  baselines     every field in a visual row shares its label top, control top and control height (swatches use the same label / field pattern)
  no jumps      control boxes are identical with the frame blocked (placeholder) and loaded, and before / after the LUT toggle (the note line is reserved)
  layout        1440: settings left, preview right and sticky inside its own column; 390: preview, then settings, then Start, then jobs; no sideways scroll; look A (radius 0)
Screenshots go to OUT.   usage: DIT_VENV_PY=<python> python3 tests/ui_dailies_layout.py OUT_DIR"""
import json, os, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for, quiet_first_run
import player_fixture as FX
OUT = sys.argv[1]
PORT = int(os.environ.get("DIT_TEST_PORT", 2641))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
here = os.path.dirname(os.path.abspath(__file__))
os.makedirs(OUT, exist_ok=True); os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uidaily-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
subprocess.run([py, os.path.join(here, "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uidailyvols-", dir=SANDBOX)
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([py, os.path.join(here, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
media = FX.make_media(os.path.join(root, "fxmedia"))
CHK = open(os.path.join(here, "ui_dailies_checks.js")).read()
CFG = {"host": "#px-page", "preview": "#px-pvw", "page": True}
results, errs, made = [], [], []


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def ok(name, cond, detail=None):
    results.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + json.dumps(detail, default=str)[:600]))


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("GET", "/projects")["projects"][0]["id"]; call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader"])
        for theme in ("dark", "light"):
            for w, h in ((1440, 1000), (390, 844)):
                tag = "%s-%d" % (theme, w); ST = {"scenario": "ready", "log": None}; gate = {"block": True}; posts = []
                ctx = b.new_context(viewport={"width": w, "height": h}); FX.install(ctx, ST, media); ctx.add_init_script(CHK); pg = ctx.new_page()
                pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
                pg.on("request", lambda r: r.method == "POST" and "/api/proxies" in r.url and posts.append(r.url))
                pg.route("**/api/clips/*/frame?*", lambda r: r.abort() if gate["block"] else r.fallback())
                pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.evaluate("t=>DITTheme.set(t)", theme); pg.evaluate("DITQueue.live([])"); pg.wait_for_timeout(400)
                pass
                pg.click('.tab[data-v="library"]'); pg.wait_for_selector("[data-sel]", timeout=20000); pg.wait_for_timeout(800)
                pg.wait_for_timeout(1200); pg.wait_for_selector('[data-sel]', state='attached'); pg.evaluate("document.querySelector('[data-sel]').click()"); pg.wait_for_selector("[data-bproxy]", state="attached"); pg.evaluate("document.querySelector('[data-bproxy]').click()"); pg.wait_for_selector("#px-set .px-tile", timeout=15000); pg.wait_for_timeout(600)
                ev = lambda js, arg=None: pg.evaluate(js, arg)
                ok("handoff-lands-on-dailies-" + tag, ev("S.view") == "dailies" and ev("!!document.querySelector('.dlg-bg,.dwr.on')") is False)
                ok("handoff-keeps-selection-" + tag, "1 clip selected" in pg.inner_text(".px-tgt") and pg.locator("[data-pxclear]").count() == 1, pg.inner_text(".px-tgt"))
                ok("opening-starts-nothing-" + tag, not posts, posts)
                # --- placeholder state (frame blocked)
                ok("placeholder-shown-" + tag, ev("document.querySelectorAll('.px-fr.empty .px-ph').length") == 2 and "no frame yet" in pg.inner_text("#px-before").lower(), pg.inner_text("#px-before"))
                A = ev("c=>DLC.boxes(c)", CFG)
                pg.screenshot(path=os.path.join(OUT, "dailies-placeholder-%s.png" % tag)); made.append(tag)
                # --- frame arrives (open the page again with the frame served)
                gate["block"] = False; pg.evaluate("show('dailies')"); pg.wait_for_selector("#px-set .px-tile"); [pg.wait_for_timeout(250) for _ in range(60) if pg.evaluate("document.querySelectorAll('.px-fr.empty').length")]; pg.wait_for_timeout(500)
                B = ev("c=>DLC.boxes(c)", CFG)
                d = ev("([a,b])=>DLC.diff(a,b)", [A, B]); ok("no-jump-frame-arrives-" + tag, d["ok"], d)
                # --- LUT toggle changes the note line
                pg.click("[data-pxlut]")
                pg.wait_for_timeout(700); C = ev("c=>DLC.boxes(c)", CFG)
                d = ev("([a,b])=>DLC.diff(a,b)", [B, C]); ok("no-jump-lut-note-" + tag, d["ok"], d)
                pg.click("[data-pxlut]"); pg.wait_for_timeout(600)       # LUT back on
                # --- turn a burn-in item on so every control type is on the page
                if pg.locator('[data-pxit="scene:on"]').count(): pg.check('[data-pxit="scene:on"]'); pg.wait_for_timeout(300)
                if pg.locator('[data-pxit="custom:on"]').count(): pg.check('[data-pxit="custom:on"]'); pg.wait_for_timeout(300)
                pg.evaluate("window.scrollTo(0,0)")
                r = ev("c=>DLC.oneScroller(c)", CFG); ok("one-scroll-container-" + tag, r["ok"], r)
                r = ev("c=>DLC.noOverlap(c)", CFG); ok("no-overlap-while-scrolling-" + tag, r["ok"], r)
                r = ev("c=>DLC.previewClear(c)", CFG); ok("preview-never-covers-settings-" + tag, r["ok"], r)
                r = ev("c=>DLC.baselines(c)", CFG); ok("baselines-one-grid-" + tag, r["ok"], r)
                r = ev("c=>DLC.hSide(c)", CFG); ok("no-sideways-scroll-" + tag, r["ok"], r)
                geo = ev("""()=>{const g=(s)=>{const e=document.querySelector(s);if(!e)return null;const r=e.getBoundingClientRect();return{l:r.left,t:r.top+scrollY,r:r.right,b:r.bottom+scrollY,h:r.height}};
                  const rad=[...document.querySelectorAll('#px-page *')].filter(e=>parseFloat(getComputedStyle(e).borderTopLeftRadius)>0).length;
                  return{pv:g('#px-pvw'),set:g('#px-set'),go:g('.pxp-go'),jobs:g('.qpanel'),jinfo:(()=>{const q=document.querySelector('#queue-host');return q?[getComputedStyle(q).display,q.innerHTML.length,q.parentElement.id,q.parentElement.className]:null})(),rad,tgt:g('.pxp-tgt')}}""")
                if w == 1440:
                    ok("layout-settings-left-preview-right-" + tag, geo["pv"]["l"] >= geo["set"]["r"] - 1 and geo["jobs"]["t"] >= geo["go"]["b"] - 1, geo)
                    pg.evaluate("window.scrollTo({top:700,behavior:'instant'})"); pg.wait_for_timeout(200)
                    top = pg.evaluate("document.querySelector('#px-pvw').getBoundingClientRect().top"); ok("preview-sticky-in-its-column-" + tag, 60 <= top <= 90, top)
                    pg.evaluate("window.scrollTo(0,0)")
                else:
                    ok("layout-stacked-preview-settings-start-jobs-" + tag, geo["pv"]["b"] <= geo["set"]["t"] + 40 and geo["go"]["b"] <= geo["jobs"]["t"] + 1, geo)
                ok("look-a-radius-0-" + tag, geo["rad"] == 0, geo["rad"])
                # --- Clear: back to all clips, nothing started
                pg.click("[data-pxclear]"); pg.wait_for_timeout(500); t = pg.inner_text(".px-tgt")
                ok("clear-gives-all-clips-" + tag, ("all " in t or "the 1 clip" in t) and pg.locator("[data-pxclear]").count() == 0, t)
                ok("still-nothing-started-" + tag, not posts, posts)
                # --- only the button starts a job
                pg.click('[data-pxgo="queue"]'); pg.wait_for_timeout(900); ok("button-starts-one-job-" + tag, len(posts) == 1, posts)
                pg.evaluate("window.scrollTo(0,0)"); pg.screenshot(path=os.path.join(OUT, "dailies-page-%s.png" % tag), full_page=True); made.append(tag)
                ctx.close()
        b.close()
except Exception:
    import traceback; traceback.print_exc(); results.append(("harness", False, "exception"))
    try: pg.screenshot(path=os.path.join(OUT, "debug.png")); print("view", pg.evaluate("S.view"), errs[:5], pg.inner_text("#main")[:300])
    except Exception as e2: print("dbg fail", e2)
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: pass
    bad = [r for r in results if not r[1]]
    print(json.dumps({"checks": len(results), "failed": len(bad), "console_errors": [e for e in errs if "400 (Bad Request)" not in e][:5], "browser_instances": 1}))
    print("scratch (to delete):", root, vols)
    sys.exit(1 if bad else 0)
