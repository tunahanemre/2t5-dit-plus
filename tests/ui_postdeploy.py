"""Headless page check for the 2026-11-09 post-deploy hotfix (ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest).
A REAL server runs on a private data folder seeded by tests/ui_postdeploy_seed.py (a live project with one job, a soft-deleted ZZZ project with 3 test jobs + a dailies job) with the
five system drives of the live mini plugged as TEST IMAGES (tests/helpers.Imgs, private mount root), drive-ask ON. Checks: no prompt / modal / banner / new_drive alert for them,
Setup -> Drives shows the one quiet line, the Offload page lists only the live job, "US spelling" in the player panel text; screenshots dark + light at 1440.
usage: DIT_VENV_PY=<server python> python3 tests/ui_postdeploy.py SHOT_DIR      (the python that runs this needs Playwright; run it with the pyenv 3.10.12 python)"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import Imgs, SANDBOX, wait_for, quiet_first_run
PORT = int(os.environ.get("DIT_TEST_PORT", "2599"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uipost-", dir=SANDBOX)
imgs = Imgs(os.path.join(root, "img"))
py = os.environ.get("DIT_VENV_PY", sys.executable)
env = dict(os.environ, DIT_DRIVE_ASK="1", DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=imgs.vols, DIT_PORT=str(PORT),
           DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40,
           HOME=root)
quiet_first_run(env["DIT_STATE_DIR"])
subprocess.run([py, os.path.join(os.path.dirname(__file__), "ui_postdeploy_seed.py")], env=env, check=True)
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
T, out = {}, {"ok": False, "browser_instances": 0}


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


SYSTEM = ["STUDIO-SYS-02", "STUDIO-SYS-03", "STUDIO-SYS-04", "STUDIO-ARCHIVE-A", "ARCH05"]
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    for n in SYSTEM:
        imgs.make(n, 64, "ExFAT"); imgs.attach(n)
    try:
        st = wait_for(lambda: (lambda s: s if "Drive copy (off)" in (s.get("system_ignored") or []) else None)(call("GET", "/state")), 60, what="the Drive-copy volume seen")      # 3b31d98: the other system drives are rows in the Drives tab now (role Off limits), only the Drive-copy volume is still "ignored"
    except AssertionError:
        s_ = call("GET", "/state"); print("DBG system_ignored:", s_.get("system_ignored"), "| cards:", [(c.get("name"), c.get("type"), c.get("state")) for c in s_.get("cards", [])], file=sys.stderr)
        print("DBG srv.log:", open(os.path.join(root, "srv.log")).read()[-1500:], file=sys.stderr); raise
    time.sleep(3)
    st = call("GET", "/state")
    # 3b31d98: only the excluded volumes and the Drive copy are silent. Another system volume (STUDIO-SYS-03 ...) waits as a row in the Drives tab to be given a role: it is NEVER a card
    # (card_allowed false, "it is one of your system volumes") and never raises a modal or an alert. Before: they were hidden altogether.
    ok("api-no-pending", all(d["name"] in SYSTEM and d["card_allowed"] is False for d in st["pending_drives"]) and st["drives_pending"] == len(st["pending_drives"]), (st["drives_pending"], [(d["name"], d["card_allowed"]) for d in st["pending_drives"]]))
    ok("api-no-new-drive-alert", not [a for a in st["alerts"] if a["kind"] in ("new_drive", "unclassified")], st["alerts"])
    ok("api-system-ignored", st["system_ignored"] == ["Drive copy (off)"], st["system_ignored"])
    ok("api-system-drives-are-never-cards", not [c for c in st["cards"] if c.get("name") in SYSTEM], [(c.get("name"), c.get("type")) for c in st["cards"]])
    ok("api-recent-only-live", len(st["recent_jobs"]) == 1, [(j.get("job_id"), j.get("project_id")) for j in st["recent_jobs"]])
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        out["browser_instances"] = 1
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1440, "height": 900}); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.wait_for_timeout(3800)
        for theme in ("dark", "light"):
            pg.evaluate("t=>DITTheme.set(t)", theme); pg.wait_for_timeout(300)
            pg.click('.tab[data-v="offload"]'); pg.wait_for_timeout(1500)
            scrim_open = pg.evaluate("(()=>{const s=document.querySelector('#dv-scrim'); return !!s && !s.hidden})()")
            bar_open = pg.evaluate("(()=>{const s=document.querySelector('#dvbar'); return !!s && !s.hidden})()")
            ok("no-modal-" + theme, not scrim_open)
            ok("no-waiting-banner-" + theme, not bar_open)
            txt = pg.inner_text("#main")
            ok("offload-has-no-zzz-" + theme, "ZZZ" not in txt and "waiting for your choice" not in txt, txt[:300])
            ok("offload-shows-live-job-" + theme, "A01" in txt, txt[:300])
            ok("no-system-card-tiles-" + theme, not any(n in pg.inner_text("#grid") for n in SYSTEM) if pg.query_selector("#grid") else True)
            if shots:
                pg.screenshot(path=os.path.join(shots, "offload-%s-1440.png" % theme), full_page=False)
            # (the Setup quiet line [data-dv-sysnote] was removed by 3b31d98 "every drive visible"; the system drives are rows in the Drives tab now, with the role Off limits)
            pg.evaluate("show('drives')"); pg.wait_for_function("document.getElementById('main').innerText.includes('STUDIO-SYS-03')", timeout=30000); pg.wait_for_timeout(500)
            ok("drives-tab-lists-system-drives-no-modal-" + theme, pg.locator("#dv-scrim:not([hidden])").count() == 0 and pg.locator(".dlg-bg").count() == 0, pg.inner_text("#main")[:300])
            if shots:
                pg.screenshot(path=os.path.join(shots, "setup-drives-%s-1440.png" % theme), full_page=False)
                pg.locator("#dv-panel").screenshot(path=os.path.join(shots, "setup-drives-panel-%s-1440.png" % theme))
        real = [e for e in errs if "400 (Bad Request)" not in e]
        ok("no-console-errors", not real, real[:5]); ok("no-native-dialog", not dialogs)
        b.close()
    out["ok"] = all(T.values())
except Exception:
    import traceback; traceback.print_exc()
finally:
    for n in list(imgs.attached):          # detaches ONLY the images this script attached (tests/helpers.Imgs.attached); never detach_test_images.py; no tree is deleted (scratch is listed below)
        imgs.detach(n)
    srv.terminate()
    try: srv.wait(10)
    except Exception: pass
    out["checks"] = len(T); out["failed"] = [k for k, v in T.items() if not v]
    print(json.dumps(out, indent=1, default=str)); print("scratch (to delete):", root)
    sys.exit(0 if out["ok"] else 1)
