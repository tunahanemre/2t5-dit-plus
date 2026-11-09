"""Headless UI check of the pre-deploy UI fixes (ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest).
1. Frame lines: 2.35:1 has its own color (--p8), distinct from 2.39:1 and every other aspect, with AA label text in Dark and Light; on a 16:9 picture the 2.35 and 2.39 labels never overlap
   (the later one hangs on the right) at three window sizes; a lone frame keeps its label on the left; 2.35:1 sits before 2.39:1 in the list.
2. A system drive (target_allowed false) never shows an enabled backup-drive button: the first-run prompt, Setup -> Drives, a volume card and a drive card all show the button disabled with the
   reason as visible text; the button keeps its size, nothing moves on a repaint; an older server (field absent) behaves as before; the static footer under Remembered drives.
The two new backend fields are MOCKED on the page (Playwright routes), so this passes with or without the backend branch merged.
usage: ~/.pyenv/shims/python3 tests/ui_predeploy.py [SHOT_DIR]     (server runs in DIT_VENV_PY, default the av-sync venv)"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
import player_fixture as FX
PORT = int(os.environ.get("PREDEPLOY_PORT", "2651"))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uipd-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
subprocess.run([py, os.path.join(os.path.dirname(__file__), "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uipdvols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
print("server pid", srv.pid, "port", PORT)
media = FX.make_media(os.path.join(root, "fxmedia"))
ST = {"scenario": "ready", "log": None}
AUDIT = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui_looka.py")).read().split('AUDIT = """')[1].split('"""')[0]
out = {"ok": False, "browser_instances": 1}
T = {}
errs, dialogs = [], []


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def ok(name, cond, info=""):
    T[name] = bool(cond)
    assert cond, "%s %s" % (name, info)


def lum(rgb):
    c = [x / 255 for x in rgb]; c = [x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in c]
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]


def cr(a, b):
    x, y = sorted([lum(a), lum(b)], reverse=True); return (x + .05) / (y + .05)


def rgb(s):
    import re
    return [int(float(v)) for v in re.findall(r"[\d.]+", s)[:3]]


OVERLAP = """()=>{const L=[...document.querySelectorAll('.ov-lab')].map(e=>e.getBoundingClientRect());let o=0;
  for(let i=0;i<L.length;i++)for(let j=i+1;j<L.length;j++){const a=L[i],b=L[j];const w=Math.min(a.right,b.right)-Math.max(a.left,b.left),h=Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top);if(w>0&&h>0)o=Math.max(o,w*h)}
  return {n:L.length,area:o,rects:L.map(r=>[Math.round(r.left),Math.round(r.top),Math.round(r.width),Math.round(r.height)])}}"""

M = {"posts": [], "mock": False, "pending": [], "known": [], "cards": [], "legacy": False}
SYS_WHY = "Macintosh SYNTH is a system drive, so it can never be a backup drive."
D_SYS = {"drive_key": "k-sys", "name": "Macintosh SYNTH", "mount": "/Volumes/Macintosh SYNTH", "size": 500_000_000_000, "fs": "APFS", "suggestion": "target", "why": "Looks like a big drive with free space.",
         "seen_at": "2026-11-09T10:00:00Z", "target_allowed": False, "target_blocked_why": SYS_WHY}
D_OKD = dict(D_SYS, drive_key="k-ok", name="BACKUP-SYNTH", target_allowed=True, target_blocked_why=None)
K_SYS = {"drive_key": "k-sys", "name": "Macintosh SYNTH", "size": 500_000_000_000, "fs": "APFS", "role": "ignore", "chosen_at": "2026-11-09T09:00:00Z", "attached": True, "target_allowed": False, "target_blocked_why": SYS_WHY}
K_OK = dict(K_SYS, drive_key="k-ok", name="BACKUP-SYNTH", role="target", target_allowed=True, target_blocked_why=None)
C_OTHER_BAD = {"type": "other", "key": "vol-sys", "name": "Macintosh SYNTH", "mount": "/Volumes/Macintosh SYNTH", "capacity": 500_000_000_000, "why": "Not a known card or drive", "target_allowed": False, "target_blocked_why": SYS_WHY}
C_OTHER_OK = dict(C_OTHER_BAD, key="vol-ok", name="BACKUP-SYNTH", target_allowed=True, target_blocked_why=None)
C_DRIVE_BAD = {"type": "drive", "key": "drv-sys", "name": "Macintosh SYNTH 2", "mount": "/Volumes/Macintosh SYNTH 2", "state": "Not proven yet", "attached": True, "capacity": 500_000_000_000, "free": 400_000_000_000,
               "target_allowed": False, "target_blocked_why": SYS_WHY, "drive_id": 9001}
C_DRIVE_OK = dict(C_DRIVE_BAD, key="drv-ok", name="BACKUP-SYNTH 2", target_allowed=True, target_blocked_why=None, drive_id=9002)


def install(pg):
    def state(route):
        j = route.fetch().json()
        if M["mock"]:
            j["drives_pending"] = len(M["pending"]); j.setdefault("settings", {})["card_start"] = "ask"; j["cards"] = list(j.get("cards", [])) + [dict(c) for c in M["cards"]]
        route.fulfill(json=j)

    def drives(route):
        url = route.request.url.split("/api/drives/")[1]
        if route.request.method == "GET":
            return route.fulfill(json=M["pending"] if url == "pending" else M["known"])
        M["posts"].append((url, route.request.post_data)); route.fulfill(json={"ok": True})
    pg.route("**/api/state", state); pg.route("**/api/drives/**", drives)


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("GET", "/projects")["projects"][0]["id"]; call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader", "--autoplay-policy=no-user-gesture-required"])
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}); FX.install(ctx, ST, media); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:300])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        install(pg)
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab")
        sl = lambda x: pg.wait_for_timeout(int(x * 1000))

        def shot(name):
            if shots:
                pg.screenshot(path=os.path.join(shots, name + ".png"))

        # ======================================================= 1. frame lines
        pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="library"]'); pg.wait_for_selector("#lkind"); pg.click('[data-kind="video"]'); pg.wait_for_selector(".clr.vid", timeout=20000); sl(.6)

        def openp():
            pg.locator(".clr.vid .th").first.click(); pg.wait_for_selector(".plyr.on"); sl(.8)

        def closep():
            pg.keyboard.press("Escape"); sl(.4); assert pg.locator(".plyr").count() == 0
        for theme in ("dark", "light"):
            pg.evaluate("t=>DITTheme.set(t)", theme)
            for w, h in ((1440, 1000), (1000, 720), (390, 844)):
                pg.set_viewport_size({"width": w, "height": h}); sl(.3); openp()
                fr = pg.eval_on_selector("#pl-frame", "e=>e.getBoundingClientRect().toJSON()"); ratio = fr["width"] / fr["height"]
                tag = "%s-%d" % (theme, w)
                ok("frame-is-16x9-" + tag, abs(ratio - 16 / 9) < .03, ratio)
                pg.click('.pl-tools [data-pl="ov"]'); pg.wait_for_selector(".pl-menu"); sl(.2)
                ok("ratio-order-" + tag, pg.eval_on_selector_all(".pl-rb", "n=>n.map(x=>x.dataset.ovr)") == ["9:16", "4:5", "1:1", "4:3", "16:9", "1.85:1", "2:1", "2.35:1", "2.39:1"])
                sw = pg.eval_on_selector_all(".pl-rb .sw", "n=>n.map(x=>getComputedStyle(x).backgroundColor)")
                ok("nine-distinct-colors-" + tag, len(set(sw)) == 9, sw)
                pg.click('[data-ovr="2.35:1"]'); sl(.15); one = pg.evaluate(OVERLAP)
                ok("lone-label-left-" + tag, pg.locator(".ov-lab.r").count() == 0 and one["n"] == 1)
                pg.click('[data-ovr="2.39:1"]'); sl(.3)
                cols = pg.eval_on_selector_all(".ov-fr", "n=>n.map(x=>getComputedStyle(x).borderTopColor)"); ok("235-239-differ-" + tag, len(cols) == 2 and cols[0] != cols[1], cols)
                fy = pg.eval_on_selector_all(".ov-fr", "n=>n.map(x=>x.getBoundingClientRect().top)")
                ok("lines-are-close-" + tag, abs(fy[0] - fy[1]) < 24, fy)
                ov = pg.evaluate(OVERLAP); ok("labels-do-not-overlap-" + tag, ov["n"] == 2 and ov["area"] == 0 and pg.locator(".ov-lab.r").count() == 1, ov)
                lab = pg.eval_on_selector_all(".ov-lab", "n=>n.map(x=>{const c=getComputedStyle(x);return [c.backgroundColor,c.color]})")
                for bg, fg in lab:
                    ok("label-contrast-AA-%s" % tag, cr(rgb(bg), rgb(fg)) >= 4.5, (bg, fg))
                out.setdefault("p8", {})[theme] = {"label_bg": lab[0][0], "label_fg": lab[0][1], "contrast": round(cr(rgb(lab[0][0]), rgb(lab[0][1])), 2)}
                # a third frame far away must not flip anything else: 9:16 label stays left
                pg.click('[data-ovr="9:16"]'); sl(.3); ov3 = pg.evaluate(OVERLAP); ok("three-frames-no-overlap-" + tag, ov3["area"] == 0, ov3)
                r = pg.evaluate(AUDIT); ok("audit-lines-" + tag, not r["bad"] and not r["left"], r)
                pg.keyboard.press("Escape")                       # closes the menu only
                sl(.3); shot("player-235-239-%s" % tag)
                pg.keyboard.press("o"); sl(.2); pg.keyboard.press("o"); sl(.2)
                pg.click('.pl-tools [data-pl="ov"]') if pg.locator(".pl-menu").count() == 0 else None
                pg.wait_for_selector(".pl-menu"); pg.click('[data-ovclear]'); sl(.2); pg.keyboard.press("Escape"); closep()
        pg.set_viewport_size({"width": 1440, "height": 1000})

        # ======================================================= 2. system drive
        M.update(mock=True, cards=[C_OTHER_BAD, C_OTHER_OK, C_DRIVE_BAD, C_DRIVE_OK], known=[K_SYS, K_OK], pending=[])
        BTN = "getBoundingClientRect"
        for theme in ("dark", "light"):
            pg.evaluate("t=>DITTheme.set(t)", theme)
            for w, h in ((1440, 900), (390, 844)):
                pg.set_viewport_size({"width": w, "height": h}); tag = "%s-%d" % (theme, w)
                M["pending"] = []; print("drives", tag, flush=True)
                # --- cards on the main screen
                pg.reload(); pg.wait_for_selector(".tab"); pg.click('.tab[data-v="offload"]') if pg.locator('.tab[data-v="offload"]').count() else None
                pg.wait_for_selector('article[data-key="vol-sys"]', timeout=15000); sl(.4)
                bad_b = pg.locator('article[data-key="vol-sys"] [data-a="prepare"]'); ok_b = pg.locator('article[data-key="vol-ok"] [data-a="prepare"]')
                ok("volume-button-disabled-" + tag, bad_b.is_disabled() and ok_b.is_enabled() and bad_b.inner_text() == ok_b.inner_text())
                bb, ob = bad_b.bounding_box(), ok_b.bounding_box(); ok("volume-button-same-size-" + tag, abs(bb["width"] - ob["width"]) < .5 and abs(bb["height"] - ob["height"]) < .5, (bb, ob))
                note = pg.locator('article[data-key="vol-sys"] .dv-block'); ok("volume-reason-visible-" + tag, note.is_visible() and SYS_WHY in note.inner_text() and pg.locator('article[data-key="vol-ok"] .dv-block').count() == 0)
                dbad, dok = pg.locator('article[data-key="drv-sys"] [data-a="prepare"]'), pg.locator('article[data-key="drv-ok"] [data-a="prepare"]')
                ok("drive-prepare-disabled-" + tag, dbad.is_disabled() and dok.is_enabled() and pg.locator('article[data-key="drv-sys"] .dv-block').is_visible())
                a, c2 = dbad.bounding_box(), dok.bounding_box(); ok("drive-prepare-same-size-" + tag, abs(a["width"] - c2["width"]) < .5 and abs(a["height"] - c2["height"]) < .5, (a, c2))
                # nothing jumps on a repaint
                before = [pg.locator('article[data-key="%s"]' % k).bounding_box() for k in ("vol-sys", "vol-ok", "drv-sys")]
                sl(3.2); after = [pg.locator('article[data-key="%s"]' % k).bounding_box() for k in ("vol-sys", "vol-ok", "drv-sys")]
                ok("cards-do-not-jump-" + tag, before == after, (before, after))
                if theme == "dark" or w == 390: shot("system-volume-card-%s" % tag)
                r = pg.evaluate(AUDIT); ok("audit-cards-" + tag, not r["bad"] and not r["left"], r)
                ok("no-hscroll-cards-" + tag, pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 1)
                # --- first-run prompt, enabled drive first, then the system drive: same button size, only the disabled state differs
                M["pending"] = [dict(D_OKD)]; pg.wait_for_selector("#dv-scrim:not([hidden]) .dv", timeout=9000); sl(.9)
                s_ok = pg.locator('#dv-scrim [data-dv-role="target"]').bounding_box(); ok("prompt-ok-target-enabled-" + tag, pg.locator('#dv-scrim [data-dv-role="target"]').is_enabled() and pg.locator("#dv-scrim .dv-block").count() == 0)
                pg.evaluate("document.querySelector('#dv-scrim').hidden=true"); M["pending"] = []; sl(3.2)
                M["pending"] = [dict(D_SYS)]; pg.wait_for_selector("#dv-scrim:not([hidden]) .dv", timeout=9000); sl(.9)
                t = pg.locator('#dv-scrim [data-dv-role="target"]'); s_bad = t.bounding_box()
                ok("prompt-target-disabled-" + tag, t.is_disabled() and pg.locator('#dv-scrim [data-dv-role="card"]').is_enabled() and pg.locator('#dv-scrim [data-dv-role="ignore"]').is_enabled())
                ok("prompt-reason-visible-" + tag, SYS_WHY in pg.inner_text("#dv-scrim .dv-block") and pg.locator("#dv-scrim .dv-block").is_visible())
                # the blocked target button is the same width as the enabled one and as its two neighbours (the suggested one is taller by its "Suggested" chip, so heights are compared inside this dialog below)
                ws = pg.eval_on_selector_all("#dv-scrim .dv-b", "n=>n.map(x=>Math.round(x.getBoundingClientRect().width))")
                ok("prompt-same-button-size-" + tag, abs(s_ok["width"] - s_bad["width"]) < .5 and len(set(ws)) == 1, (s_ok, s_bad, ws))
                ok("prompt-default-not-target-" + tag, pg.evaluate("document.querySelector('#dv-scrim [data-def]').dataset.dvRole") == "ignore")
                heights = pg.eval_on_selector_all("#dv-scrim .dv-b", "n=>n.map(x=>Math.round(x.getBoundingClientRect().height))"); ok("prompt-buttons-equal-height-" + tag, len(set(heights)) == 1 if w > 700 else min(heights) >= 72, heights)   # phone: the buttons stack at their own text height, never below the minimum
                pb = pg.locator("#dv-scrim .dv").bounding_box(); sl(3.4); ok("prompt-does-not-jump-" + tag, pg.locator("#dv-scrim .dv").bounding_box() == pb)
                if theme == "dark" or w == 390: shot("system-first-run-prompt-%s" % tag)
                M["posts"].clear(); pg.wait_for_timeout(900); pg.keyboard.press("Enter"); sl(.4)                # Enter picks the suggestion, which is never the disabled target
                ok("enter-does-not-pick-target-" + tag, M["posts"] and all("target" not in (b or "") for _, b in M["posts"]) and "k-sys/choose" in M["posts"][0][0], M["posts"])
                r = pg.evaluate(AUDIT); ok("audit-prompt-" + tag, not r["bad"] and not r["left"], r)
                M["pending"] = []; sl(3.4)
                # --- Setup -> Drives
                pg.click('.tab[data-v="more"]'); pg.click('[data-go="setup"]'); pg.wait_for_selector('#dv-panel [data-key="k-sys"]', timeout=9000); sl(.4)
                tb = pg.locator('#dv-panel [data-dv-set="target"][data-key="k-sys"]'); ob2 = pg.locator('#dv-panel [data-dv-set="target"][data-key="k-ok"]')
                ok("setup-target-disabled-" + tag, tb.is_disabled() and ob2.is_enabled())
                a, c2 = tb.bounding_box(), ob2.bounding_box(); ok("setup-same-size-" + tag, abs(a["width"] - c2["width"]) < .5 and abs(a["height"] - c2["height"]) < .5, (a, c2))
                ok("setup-reason-visible-" + tag, SYS_WHY in pg.inner_text('#dv-panel .dv-row[data-key="k-sys"] .dv-block') and pg.locator('#dv-panel .dv-row[data-key="k-ok"] .dv-block').count() == 0)
                ok("setup-footer-" + tag, "System drives are never a card or a backup drive. None plugged in." in pg.inner_text("#dv-panel") and "Macintosh" not in pg.inner_text("[data-dv-sysnote]"))
                rows = pg.eval_on_selector_all("#dv-panel .dv-row", "n=>n.map(x=>x.getBoundingClientRect().toJSON())"); sl(3.2)
                ok("setup-does-not-jump-" + tag, rows == pg.eval_on_selector_all("#dv-panel .dv-row", "n=>n.map(x=>x.getBoundingClientRect().toJSON())"))
                if theme == "dark" or w == 390: pg.locator("#dv-panel").screenshot(path=os.path.join(shots, "system-setup-drives-%s.png" % tag)) if shots else None
                r = pg.evaluate(AUDIT); ok("audit-setup-" + tag, not r["bad"] and not r["left"], r)
                ok("no-hscroll-setup-" + tag, pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 1, pg.evaluate("[...document.querySelectorAll('body *')].filter(e=>e.getBoundingClientRect().right>innerWidth+1).slice(0,6).map(e=>e.tagName+'.'+e.className+' '+Math.round(e.getBoundingClientRect().right))"))
                pg.click('.tab[data-v="reports"]')

        # --- an older server: the fields are absent, everything behaves as before (backup-drive button enabled, no reason, no note)
        pg.set_viewport_size({"width": 1440, "height": 900})
        legacy = lambda d: {k: v for k, v in d.items() if k not in ("target_allowed", "target_blocked_why")}
        M.update(cards=[legacy(C_OTHER_BAD), legacy(C_DRIVE_BAD)], known=[legacy(K_SYS)], pending=[])
        pg.reload(); pg.wait_for_selector(".tab"); pg.click('.tab[data-v="offload"]'); pg.wait_for_selector('article[data-key="vol-sys"]', timeout=15000)
        ok("legacy-volume-enabled", pg.locator('article[data-key="vol-sys"] [data-a="prepare"]').is_enabled() and pg.locator('article[data-key="vol-sys"] .dv-block').count() == 0)
        ok("legacy-drive-enabled", pg.locator('article[data-key="drv-sys"] [data-a="prepare"]').is_enabled())
        M["pending"] = [legacy(D_SYS)]; pg.wait_for_selector("#dv-scrim:not([hidden]) .dv", timeout=9000)
        ok("legacy-prompt-enabled", pg.locator('#dv-scrim [data-dv-role="target"]').is_enabled() and pg.locator("#dv-scrim .dv-block").count() == 0)
        M["pending"] = []; sl(3.4)
        pg.click('.tab[data-v="more"]'); pg.click('[data-go="setup"]'); pg.wait_for_selector('#dv-panel [data-key="k-sys"]', timeout=9000)
        ok("legacy-setup-enabled", pg.locator('#dv-panel [data-dv-set="target"][data-key="k-sys"]').is_enabled())

        out["errors"] = errs; out["dialogs"] = dialogs; out["checks"] = len(T)
        real = [e for e in errs if "400 (Bad Request)" not in e]
        ok("no-console-errors", not real, real[:5]); ok("no-native-dialog", not dialogs)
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
    out["failed_or_last"] = [k for k, v in T.items() if not v] or list(T)[-1:]
    out["checks"] = len(T)
    print(json.dumps(out, indent=1, default=str)); print("scratch (to delete):", root, vols)
    sys.exit(0 if out["ok"] else 1)
