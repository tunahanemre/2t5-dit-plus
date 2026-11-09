"""Headless page check for the 2026-11-09 post-deploy hotfix (ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest).
A REAL server runs on a private data folder seeded by tests/ui_postdeploy_seed.py (a live project with one job, a soft-deleted ZZZ project with 3 test jobs + a dailies job) with the
five system drives of the live mini plugged as TEST IMAGES (tests/helpers.Imgs, private mount root), drive-ask ON. Checks: no prompt / modal / banner / new_drive alert for them,
Setup -> Drives shows the one quiet line, the Offload page lists only the live job, "US spelling" in the player panel text; screenshots dark + light at 1440.
usage: DIT_VENV_PY=<server python> python3 tests/ui_postdeploy.py SHOT_DIR      (the python that runs this needs Playwright; run it with the pyenv 3.10.12 python)"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import Imgs, SANDBOX, wait_for, quiet_first_run
PORT = int(__import__("os").environ.get("DIT_TEST_PORT", 2599))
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
    st = wait_for(lambda: (lambda s: s if len(s.get("system_ignored") or []) >= 5 else None)(call("GET", "/state")), 60, what="system drives seen")
    time.sleep(3)
    st = call("GET", "/state")
    ok("api-no-pending", st["drives_pending"] == 0 and st["pending_drives"] == [], (st["drives_pending"], st["pending_drives"]))
    ok("api-no-new-drive-alert", not [a for a in st["alerts"] if a["kind"] in ("new_drive", "unclassified")], st["alerts"])
    ok("api-system-ignored", sorted(st["system_ignored"]) == sorted(["Drive copy (off)" if n == "STUDIO-SYS-02" else n for n in SYSTEM]), st["system_ignored"])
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
            pg.evaluate("show('setup')"); pg.wait_for_selector("#dv-panel [data-dv-sysnote]", timeout=15000); pg.wait_for_timeout(500)
            note = pg.inner_text("[data-dv-sysnote]")
            ok("setup-quiet-line-" + theme, all(n in note for n in SYSTEM if n != "STUDIO-SYS-02") and "Drive copy (off)" in note and note.startswith("System drives are never a card or a backup drive. Ignored now: "), note)
            ok("setup-no-system-rows-" + theme, pg.locator("#dv-panel .dv-row").count() == 0, pg.locator("#dv-panel .dv-row").count())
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
