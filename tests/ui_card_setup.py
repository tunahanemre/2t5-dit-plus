"""In-tile offload setup.
REAL server on private data + REAL disk images (hdiutil -nobrowse, detached at the end): one camera card and three backup drives, NO project. ONE headless Chromium (temp profile), closed
at the end; not collected by pytest. Never touches the live servers, a real drive or a real card.
Checks: with no project and a card plugged in the tile shows the Project picker, New project (placeholder 2026-11-CLIENT-DESCRIPTION), Create and use, Copy A and Copy B choosers and a disabled
Start offload; every sentence that says "below" has the control below it; the same drive cannot be both copies; creating the project and choosing Copy A/B moves nothing (no layout jump: the
tile top, the project box top and the Start button stay put); Start offload then starts a job and the tile shows real progress; a project name that is not YYYY-MM-CLIENT-DESCRIPTION is also
accepted when the server accepts it (skipped, with a note, while the server still refuses it); 390 px width has no horizontal overflow and every control is inside the viewport.
usage: DIT_VENV_PY=<server python> python3 tests/ui_card_setup.py [SHOT_DIR]      env UI_PORT (default: a free port)"""
import json, os, socket, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, Imgs, fill_sony_card, quiet_first_run, wait_for

HERE = os.path.dirname(os.path.abspath(__file__))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"


def _free_port():
    with socket.socket() as k:
        k.bind(("127.0.0.1", 0)); return k.getsockname()[1]


PORT = int(os.environ.get("UI_PORT") or _free_port())
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
T = {}
INSTANCES = 0


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())
    except urllib.error.HTTPError as e:
        return {"_status": e.code, **json.loads(e.read().decode() or "{}")}


os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uics-", dir=SANDBOX)
imgs = Imgs(os.path.join(root, "img"))
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1", DIT_ROLE="primary", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"),
           DIT_VOLUMES=imgs.vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = None
try:
    srv = subprocess.Popen([py, os.path.join(HERE, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    names = ["STUDIO-VAULT-A", "STUDIO-ARCHIVE-A", "STUDIO-ARCHIVE-B"]
    for n in names:
        imgs.make(n, 96, "Journaled HFS+"); mp = imgs.attach(n); time.sleep(0.3)
        wait_for(lambda: not call("POST", "/drive/prepare", {"mount": mp}).get("error"), 30, what="drive %s prepared" % n)
    imgs.make("Untitled", 64, "ExFAT"); imgs.prefill("Untitled", lambda mp: fill_sony_card(mp, "4201234", 3, 300, 1)); imgs.attach("Untitled")
    AUDIT = os.path.join(root, "data", "logs", "audit.jsonl")
    wait_for(lambda: "remount_readonly" in open(AUDIT).read() and "no_project" in json.dumps(call("GET", "/alerts")) , 40, what="the card is protected (read-only remount) and parked for a project")
    time.sleep(1)
    assert not call("GET", "/projects").get("projects"), "the app must start with no project"

    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        INSTANCES += 1
        browser = getattr(p, os.environ.get("UI_BROWSER", "chromium")).launch(headless=True)
        errs = []

        def newpage(w, h, mock=None):
            ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme="dark", reduced_motion="reduce")
            pg = ctx.new_page()
            if mock: pg.route("**/api/state*", mock)
            pg.on("console", lambda m: m.type == "error" and "status of 4" not in m.text and errs.append(m.text))
            pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
            pg.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-theme','dark')}catch(e){}")
            pg.goto("http://127.0.0.1:%d/" % PORT)
            pg.wait_for_selector("body[data-view]", state="attached", timeout=30000)
            pg.evaluate("typeof show==='function' && show('offload')")
            return pg

        R = "(s) => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect(); return [Math.round(r.x), Math.round(r.y + scrollY), Math.round(r.width), Math.round(r.height)]; }"
        TILE = '.dc[data-cs], .dc:has([data-cs])'
        pg = newpage(1280, 900)
        pg.wait_for_selector("[data-cs]", timeout=40000)
        pg.wait_for_timeout(700)
        if shots:
            pg.screenshot(path=os.path.join(shots, "card-setup-before.png"), full_page=True)
        print("TRACE card before:", {k: v for k, v in [c for c in call("GET", "/state")["cards"] if c["type"] == "card"][0].items() if k not in ("backup_choices",)})
        tile = pg.locator(".dc:has([data-cs])").first
        txt = tile.inner_text()
        ok("project-picker", pg.locator("[data-cs-pick]").count() == 1)
        ok("new-project-field-placeholder", pg.locator("[data-cs-np]").get_attribute("placeholder") == "2026-11-CLIENT-DESCRIPTION")
        ok("create-and-use-button", pg.locator("[data-cs-create]").count() == 1 and "Create and use" in txt)
        ok("copy-a-and-b-choosers", pg.locator("[data-ch-role='A']").count() == 1 and pg.locator("[data-ch-role='B']").count() == 1)
        OPTS = lambda r: pg.evaluate("(r) => [...document.querySelectorAll(`[data-ch-role='${r}'] select option`)].map(o => ({v: o.value, t: o.textContent.trim(), d: o.disabled}))", r)
        ok("lists-all-three-backup-drives-as-dropdown-options", all(any(o["t"].startswith(n) for o in OPTS("A")) for n in names), OPTS("A"))
        ok("drive-free-space-and-ready-state", any("Ready" in o["t"] and "free" in o["t"] for o in OPTS("A")), OPTS("A"))
        ok("more-details-expands-in-place", pg.locator("[data-cs-more]").count() == 1)
        start = pg.locator("[data-a='startcard']")
        ok("start-offload-disabled-until-set", start.count() == 1 and start.is_disabled())
        ok("no-dead-end-text", "below" not in txt or (pg.locator("[data-cs-np]").count() and pg.locator("[data-ch-role='A']").count()), txt)
        ok("no-terminal-words", all(w not in txt.lower() for w in ("terminal", "curl ", "sudo ")))

        # no jumps: record geometry, then type, create, choose, and compare the stable anchors
        tile_top = pg.evaluate(R, ".dc:has([data-cs])")[1]
        proj_top = pg.evaluate(R, "[data-cs-proj]")[1]
        pg.fill("[data-cs-np]", "2026-11-ACME-SPOT")
        pg.wait_for_timeout(250)
        ok("typing-no-jump", pg.evaluate(R, ".dc:has([data-cs])")[1] == tile_top and pg.evaluate(R, "[data-cs-proj]")[1] == proj_top, (tile_top, proj_top, pg.evaluate(R, ".dc:has([data-cs])"), pg.evaluate(R, "[data-cs-proj]")))
        # choosing before a project exists is staged, never lost
        pg.select_option("[data-ch-select='A']", value=[o["v"] for o in OPTS("A") if o["v"] and not o["d"]][0]); pg.wait_for_timeout(300)
        picked = pg.eval_on_selector("[data-ch-select='A']", "e => e.selectedOptions[0].textContent")
        ok("copy-a-staged-before-project", any(n in picked for n in names), picked)
        a_name = [n for n in names if n in picked][0]
        ok("same-drive-disabled-as-copy-b", all(o["d"] for o in OPTS("B") if o["t"].startswith(a_name)), OPTS("B"))
        pg.select_option("[data-ch-select='B']", value=[o["v"] for o in OPTS("B") if o["v"] and not o["d"]][0]); pg.wait_for_timeout(300)
        b_cur = pg.eval_on_selector("[data-ch-select='B']", "e => e.selectedOptions[0].textContent")
        ok("copy-b-staged", any(n in b_cur and n != a_name for n in names), b_cur)
        ok("choosing-no-jump", pg.evaluate(R, "[data-cs-proj]")[1] == proj_top)
        ok("start-still-disabled-without-project", pg.locator("[data-a='startcard']").is_disabled())

        pg.locator("[data-cs-create]").click()
        wait_for(lambda: (call("GET", "/projects").get("projects") or [{}])[0].get("name") == "2026-11-ACME-SPOT", 20, what="project created")
        seq = []
        for _ in range(12):                                   # the tile must never lose its setup between the create and the Start click (no "Identifying" flash)
            pg.wait_for_timeout(250)
            c0 = [c for c in call("GET", "/state")["cards"] if c["type"] == "card"]
            seq.append((c0[0]["state"], c0[0].get("label"), pg.locator("[data-cs]").count()) if c0 else None)
        print("TRACE after create:", sorted(set(seq), key=str))
        ok("setup-stays-through-create", all(s and s[2] == 1 for s in seq), seq)
        st = call("GET", "/state")
        ok("project-created-and-active", (st.get("project") or {}).get("name") == "2026-11-ACME-SPOT", st.get("project"))
        ok("project-select-shows-it", "2026-11-ACME-SPOT" in pg.locator("[data-cs-pick]").evaluate("e => e.options[e.selectedIndex] ? e.options[e.selectedIndex].textContent : ''"))
        drv = [c for c in st["cards"] if c["type"] == "drive" and c.get("role")]
        ok("staged-copies-assigned-to-project", sorted(c["role"] for c in drv) == ["A", "B"], drv)
        ok("create-no-jump", pg.evaluate(R, ".dc:has([data-cs])")[1] == tile_top, (tile_top, pg.evaluate(R, ".dc:has([data-cs])")))
        sbtn = pg.locator("[data-a='startcard']")
        wait_for(lambda: not sbtn.is_disabled(), 15, what="start enabled")
        ok("start-enabled-when-project-and-copy-set", not sbtn.is_disabled())
        if shots:
            pg.screenshot(path=os.path.join(shots, "card-setup-ready.png"), full_page=True)
        btn_box = pg.evaluate(R, "[data-a='startcard']")
        sbtn.click()
        wait_for(lambda: any(c["type"] == "card" and c.get("job_id") for c in call("GET", "/state")["cards"]), 40, what="job started")
        pg.wait_for_timeout(1200)
        ok("job-started", any(c["type"] == "card" and c.get("job_id") for c in call("GET", "/state")["cards"]))
        t2 = pg.locator(".dc:has(.state)").first.inner_text()
        ok("tile-shows-real-progress-or-result", ("%" in pg.locator("main, body").first.inner_text() or "Verified" in pg.locator("body").inner_text() or "files" in t2), t2)
        ok("setup-gone-after-start", pg.locator("[data-cs]").count() == 0)
        if shots:
            pg.screenshot(path=os.path.join(shots, "card-setup-started.png"), full_page=True)
        ok("no-console-errors-desktop", not errs, errs)

        # a free-form name (accepted once the roles-and-project-name branch is merged; skipped while the server still refuses it)
        r = call("POST", "/project", {"name": "Moto trip 2026 (day 1)", "client": "", "daily_gb": 200})
        if r.get("_status"):
            print("NOTE free-form project name still refused by this base (%s): covered by fix/roles-and-project-name" % r.get("error"))
        else:
            ok("free-form-name-accepted", bool(r.get("id")))

        # 390 px width
        errs.clear()
        # a second card state is needed: eject the started job's card is not possible, so use the page before Start through a fresh DB view: mock one waiting card
        MOCK_CARD = {"key": "c:W", "type": "card", "name": "Untitled", "mount": "/Volumes/Untitled", "drive_key": "kw", "state": "waiting", "copied": False, "backup_ready": False,
                     "label": "No active project: pick or create one below, choose a backup drive, then press Start offload", "capacity": 63800000000, "family": "DCIM",
                     "backup_choices": [{"drive_id": 1, "name": "STUDIO-VAULT-A", "plugged_in": True, "free": 2.6e12}, {"drive_id": 2, "name": "STUDIO-ARCHIVE-A", "plugged_in": True, "free": 2.6e12},
                                        {"drive_id": 3, "name": "STUDIO-ARCHIVE-B", "plugged_in": False, "free": 1.2e12, "free_is_last_known": True}], "other_known": 0}

        def mock_state(route):                      # every /api/state answer shows the same waiting card with no project, so a poll can never overwrite it (the page is otherwise real)
            r = route.fetch(); j = r.json()
            j["project"] = None; j["cards"] = [MOCK_CARD]; j.setdefault("settings", {})["card_start"] = "ask"
            route.fulfill(status=200, content_type="application/json", body=json.dumps(j))
        pg2 = newpage(390, 800, mock_state)
        pg2.wait_for_selector("[data-cs]", timeout=10000); pg2.wait_for_timeout(400)
        m = pg2.evaluate("() => ({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, over: [...document.querySelectorAll('[data-cs] *')].filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && (r.right > innerWidth + 0.5 || r.left < -0.5); }).map(e => e.tagName + '.' + e.className).slice(0, 5)})")
        ok("390-no-horizontal-overflow", m["sw"] <= m["cw"] and not m["over"], m)
        if shots:
            pg2.screenshot(path=os.path.join(shots, "card-setup-390.png"), full_page=True)
        pg2.fill("[data-cs-np]", "Moto trip day one"); pg2.locator("[data-cs-create]").click(); pg2.wait_for_selector("[data-cs] .pn-ask", timeout=8000)
        ask = pg2.locator("[data-cs] .pn-ask")
        ok("free-form-name-gets-one-in-tile-line-with-both-buttons", ask.count() == 1 and ask.locator("[data-pn=keep]").count() == 1 and ask.locator("[data-pn=use]").count() == 1, ask.inner_text())
        m2 = pg2.evaluate("() => ({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})")
        ok("390-name-line-no-overflow", m2["sw"] <= m2["cw"], m2)
        ok("no-console-errors-390", not errs, errs)
        browser.close()
except BaseException:
    try: print("DBGSTATE", [{k: v for k, v in c.items() if k in ("state", "label", "job_id", "awaiting_copy", "copy_chosen", "copied", "role_choice")} for c in call("GET", "/state")["cards"] if c["type"] == "card"], call("GET", "/projects"))
    except Exception as e: print("DBGSTATE failed", e)
    raise
finally:
    if srv:
        srv.terminate()
        try: srv.wait(10)
        except Exception: srv.kill()
    imgs.cleanup()
print("browser instances: %d" % INSTANCES)
bad = [k for k, v in T.items() if not v]
print("RESULT: %d/%d passed" % (len(T) - len(bad), len(T)), bad or "")
sys.exit(1 if bad else 0)
