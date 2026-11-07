"""Headless UI check for the slate reader (one Playwright Chromium, temp profile, closed at the end; not collected by pytest):
Clips rows show 'from slate' chips and the slate frame in the editor, typing over a slate value removes the mark, a typed value is kept, the Setup tab has the
'Read slates' switch (ON by default, saves), no native dialog, no console error, phone width without horizontal scroll.
usage: DIT_VENV_PY=~/.2t5-dit/test-venv/bin/python python3 tests/ui_slate.py SHOT_DIR"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = 2574
FIX = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/slate-ocr/clips"
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
PY = os.environ.get("DIT_VENV_PY", sys.executable)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uisl-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uislvols-")
ocr = [os.path.join(FIX, "..", "tools-built", "tools", d) for d in os.listdir(os.path.join(FIX, "..", "tools-built", "tools")) if d.startswith("ocr-") and not d.endswith(".new")][0]
seed_env = dict(os.environ, DIT_SLATE_OCR=ocr)
seed = subprocess.run([PY, os.path.join(os.path.dirname(__file__), "ui_slate_seed.py"), root, FIX], capture_output=True, text=True, env=seed_env)
assert seed.returncode == 0, seed.stderr[-2000:]
info = json.loads(seed.stdout.strip().splitlines()[-1])
env = dict(os.environ, DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0", DIT_DATA=os.path.join(root, "data"),
           DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_REPL_TOKEN="t" * 40, DIT_PEER="http://127.0.0.1:9", HOME=root, DIT_RESERVE_GB="0")
srv = subprocess.Popen([PY, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=20).read().decode())


out = {"ok": False, "browser_instances": 1, "seeded": info["scans"]}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 40, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1440, "height": 900}); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab", timeout=15000)
        pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="library"]'); pg.wait_for_selector(".clr", timeout=15000)
        row = lambda n: pg.locator('.clr[data-k$="CLIPS/%s"]' % n)
        txt = row("en_marker.mp4").inner_text()
        out["row_chips"] = "Scene 12A" in txt and "from slate" in txt and "Take 4" in txt
        out["fs_chips"] = row("en_marker.mp4").locator(".chip.val.fs").count() == 3
        out["tr_row"] = "Scene 5B" in row("tr_hand.mp4").inner_text()
        out["tail_row"] = "Scene 8" in row("tail_upside_down.mp4").inner_text()
        t4 = row("no_slate_plain.mp4").inner_text()
        out["typed_kept_and_unmarked"] = "TYPED-7" in t4 and "from slate" not in t4 and "Shot" not in t4
        out["tooltip"] = (row("en_marker.mp4").locator(".chip.val.fs").first.get_attribute("title") or "").startswith("From the slate")
        row("en_marker.mp4").locator("[data-open]").click(); pg.wait_for_selector('.clr[data-k$="en_marker.mp4"] .cl-slate img', timeout=8000)
        img = pg.evaluate("(() => { const i = document.querySelector('.clr[data-k$=\"en_marker.mp4\"] .cl-slate img'); return new Promise(r => { if (i.complete) r([i.naturalWidth, i.naturalHeight]); else i.onload = () => r([i.naturalWidth, i.naturalHeight]); }); })()")
        out["slate_frame_loads"] = img[0] >= 400
        by = pg.inner_text('.clr[data-k$="en_marker.mp4"] [data-by]')
        out["byline"] = "read from the slate" in by
        out["slate_note"] = "Slate read at 0:01" in pg.inner_text('.clr[data-k$="en_marker.mp4"] .cl-slate') and "roll A003" in pg.inner_text('.clr[data-k$="en_marker.mp4"] .cl-slate')
        if shots:
            pg.screenshot(path=os.path.join(shots, "clips-slate-1440.png"))
        # correct the take: the mark goes, the other two keep theirs
        inp = pg.locator('.clr[data-k$="en_marker.mp4"] input[data-f="take"]'); inp.fill("7"); inp.press("Enter"); time.sleep(1.0)
        t1 = row("en_marker.mp4").inner_text()
        out["edit_removes_mark"] = "Take 7" in t1 and t1.count("from slate") == 2
        lib = {c["rel"]: c for c in call("GET", "/library")["clips"]}["CLIPS/en_marker.mp4"]
        out["api_take_unmarked"] = lib["user"]["take"]["v"] == "7" and "src" not in lib["user"]["take"] and lib["user"]["scene"]["src"] == "slate"
        # Setup: the switch
        pg.click('.tab[data-v="more"]'); pg.click('.mitem[data-go="setup"]'); pg.wait_for_selector("#sl-on", timeout=10000)
        out["switch_default_on"] = pg.is_checked("#sl-on") and call("GET", "/state")["settings"]["read_slates"] is True
        out["switch_next_to_key_rotation"] = pg.evaluate("(() => { const a = document.querySelector('#k-rot').closest('.panel'), b = document.querySelector('#sl-on').closest('.panel'); return a.nextElementSibling.nextElementSibling === b || a.parentElement.nextElementSibling === b || (b.previousElementSibling && b.previousElementSibling.previousElementSibling === a); })()")
        pg.uncheck("#sl-on"); pg.wait_for_selector("#sl-msg:not([hidden])", timeout=8000); time.sleep(0.5)
        out["switch_off_saved"] = call("GET", "/state")["settings"]["read_slates"] is False and "not read" in pg.inner_text("#sl-msg")
        if shots:
            pg.locator("#sl-on").scroll_into_view_if_needed(); pg.screenshot(path=os.path.join(shots, "setup-slates-1440.png"))
        pg.check("#sl-on"); pg.wait_for_selector("#sl-msg:not([hidden])"); time.sleep(0.5)
        out["switch_on_saved"] = call("GET", "/state")["settings"]["read_slates"] is True
        # phone width
        pg.set_viewport_size({"width": 390, "height": 844})
        pg.click('.tab[data-v="reports"]'); time.sleep(0.5)
        pg.click('#phead [data-go="library"]'); pg.wait_for_selector(".clr")
        out["phone_no_hscroll"] = pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        if shots:
            pg.screenshot(path=os.path.join(shots, "clips-slate-390.png"))
        out["console_errors"] = errs
        out["native_dialogs"] = dialogs
        b.close()
    checks = {k: v for k, v in out.items() if isinstance(v, bool) and k != "ok"}
    out["ok"] = all(checks.values()) and not out["console_errors"] and not out["native_dialogs"]
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
    print(json.dumps(out, indent=1))
    print("root:", root)
sys.exit(0 if out["ok"] else 1)
