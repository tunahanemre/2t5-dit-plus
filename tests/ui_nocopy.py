"""Headless UI check for fix/no-target-no-copied (ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest). MOCKS ONLY: the real server and UI run on a private data
folder, /api/state, /api/drive/assign and /api/drives/*/start are fulfilled in the page. No real card, no live app, nothing opens on a screen.
Checks:
  * Card ready panel with NO backup drive: ONE amber message "No backup drive selected", Start disabled, the Copy A / Copy B choosers list the known backup drives (name, free space, plugged in or not,
    last known free space when unplugged), a direct link to the Drives tab; no word "Copied" anywhere; nothing is red
  * choosing a drive in the panel calls POST /api/drive/assign (the Setup call) with the project and the copy role, the panel updates (drive shown under Copy A, message gone, Start enabled) and
    NOTHING is started by the choice (no /start call); a refused assign is written in the panel
  * a card whose job waits for a backup drive (state waiting, nothing copied, identity unresolved): ONE status line, ONE waiting note, NO "Copied, identity needs you", no red box, no duplicate "Nothing was copied"
  * a card with a verified copy and an unresolved identity still says "Copied, identity needs you"
usage: DIT_VENV_PY=<server python> python3 tests/ui_nocopy.py [SHOT_DIR]"""
import json, os, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = int(os.environ.get("DIT_TEST_PORT", "2597"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uinc-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uincvols-")
py = os.environ.get("DIT_VENV_PY", sys.executable)
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40, DIT_NO_GUI_OPEN="1")
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


PROJ = {"id": 7, "name": "2026-11-MOTOCYLE-DIARIES", "client": "", "status": "open"}
CHOICES = [{"drive_id": 11, "name": "STUDIO-ARCHIVE-A", "plugged_in": True, "free": 3_200_000_000_000, "free_at": "2026-11-10T13:00:00", "free_is_last_known": False},
           {"drive_id": 12, "name": "STUDIO-VAULT-B", "plugged_in": False, "free": 1_800_000_000_000, "free_at": "2026-11-09T18:30:00", "free_is_last_known": True}]
M = {"mode": "panel", "assigned": [], "calls": [], "assign_status": 200, "project": PROJ, "ncards": []}


def cards():
    drives = [{"key": "d:%d" % d["drive_id"], "type": "drive", "drive_id": d["drive_id"], "name": d["name"], "role": d["role"], "attached": d["plugged_in"], "free": d["free"], "state": "Assigned", "capacity": 4_000_000_000_000}
              for d in M["assigned"]]
    ready = bool(M["assigned"])
    if M["mode"] == "panel":
        c = {"key": "c:U1", "type": "card", "name": "Untitled", "capacity": 63_800_000_000, "family": "DCIM", "drive_key": "k-untitled", "awaiting_copy": True, "copy_chosen": True, "project_set": True, "mount": "/Volumes/Untitled",
             "state": "waiting_copy", "copied": False, "no_target": not ready, "backup_ready": ready, "identity": None, "label": "Ready: press Start to copy this card" if ready else "Waiting: no backup drive selected",
             "backup_choices": [d for d in CHOICES if d["drive_id"] not in [a["drive_id"] for a in M["assigned"]]], "other_known": 2}
    elif M["mode"] == "job_waiting":
        c = {"key": "c:U1", "type": "card", "name": "Untitled", "capacity": 63_800_000_000, "family": "DCIM", "mount": "/Volumes/Untitled", "job_id": 5, "state": "waiting", "label": "Waiting for a backup drive", "copied": False,
             "reason": "no backup drive connected: Copy A is not assigned to this project", "identity": "unresolved", "identity_reason": "no registered card and the files do not clearly name one camera", "can_resolve": True,
             "files": 0, "bytes": 0, "copies": [{"role": "A", "state": "missing", "reason": "Copy A is not assigned to this project", "verified_files": 0, "drive": None}, {"role": "B", "state": "missing", "reason": "Copy B is not assigned to this project", "verified_files": 0, "drive": None}],
             "safe": False, "unsafe": False, "alerts": [{"id": 9, "kind": "no_drive", "level": "warn", "text": "Waiting for a backup drive. Copy A is not assigned to this project."}, {"id": 8, "kind": "unresolved_identity", "level": "warn", "text": "x"}],
             "backup_choices": CHOICES, "other_known": 1}
    else:                                                                    # copied, identity unresolved: the one place the word "Copied" is true
        c = {"key": "c:U1", "type": "card", "name": "Untitled", "capacity": 63_800_000_000, "family": "DCIM", "mount": "/Volumes/Untitled", "job_id": 5, "state": "done", "label": "Verified: safe to eject", "copied": True,
             "identity": "unresolved", "identity_reason": "no registered card", "can_resolve": True, "files": 10, "bytes": 1000, "copies": [], "safe": True, "unsafe": False, "alerts": []}
    return [c] + drives


def install(pg):
    def state(route):
        r = route.fetch(); j = r.json()
        j["project"] = M["project"]; j["pending_drives"] = []; j["drives_pending"] = 0; j["drive_choice"] = True
        j["cards"] = [c for c in j.get("cards", []) if c.get("type") not in ("card", "drive")] + cards()
        j.setdefault("settings", {})["card_start"] = "ask"
        j["alerts"] = []
        route.fulfill(json=j)

    def assign(route):
        body = json.loads(route.request.post_data); M["calls"].append(("assign", body))
        if M["assign_status"] != 200:
            return route.fulfill(status=409, json={"error": "STUDIO-ARCHIVE-A belongs to another project."})
        d = next(x for x in CHOICES if x["drive_id"] == body["drive_id"])
        M["assigned"] = [dict(d, role=body["role"])]
        route.fulfill(json={"ok": True})

    def drives(route):
        req = route.request; M["calls"].append((req.method, req.url.split("/api/")[1]))
        route.fulfill(json={"ok": True})
    def bcards(route):                                                       # what GET /api/browser/cards returns (not_copied now carries the live waiting cards, job_id None)
        route.fulfill(json={"cards": [], "not_copied": M["ncards"]})
    pg.route("**/api/browser/cards", bcards)
    pg.route("**/api/state", state); pg.route("**/api/drive/assign", assign); pg.route("**/api/drives/**", drives)


out = {"ok": False, "browser_instances": 1}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) 2T5-DIT-Plus/1.0")
        ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}")      # the "DIT+ is ready" first screen (ui_dit_ready.py) is shown once per session: this script is about the Offload page
        pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and "ERR_FAILED" not in m.text and "Failed to load resource" not in m.text and errs.append(m.text))
        pg.on("pageerror", lambda e: errs.append(str(getattr(e, "stack", e))[:300]))
        pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        install(pg)
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.wait_for_timeout(2000)

        def see(mode):
            M["mode"] = mode; pg.evaluate("show('offload')"); pg.wait_for_timeout(1800)

        # ---- 1. the Card ready panel with no backup drive
        M["assigned"] = []; M["calls"].clear(); see("panel")
        try:
            pg.wait_for_selector('#newcard [data-nc-key="k-untitled"]', timeout=10000)
        except Exception:
            print("DBG", pg.evaluate("({v:S.view,es:typeof EventSource,cards:(S.st&&S.st.cards||[]).map(c=>[c.name,c.type,c.awaiting_copy,c.drive_key,c.copy_chosen,c.state]),nc:(document.getElementById('newcard')||{}).outerHTML,needs:window.DITCardSetup&&S.st.cards.map(c=>DITCardSetup.needs(c))})"), file=sys.stderr); raise
        sec = pg.locator('[data-nc-key="k-untitled"]'); txt = sec.inner_text()
        assert sec.locator("[data-nc-nodrive]").count() == 1 and "No backup drive selected" in txt, txt
        assert txt.count("No backup drive selected") == 1, "ONE message, not three: " + txt
        assert sec.locator("[data-nc-start]").is_disabled(), "Start waits for a backup drive"
        assert "copied" not in txt.lower().replace("nothing has been copied", "").replace("files are copied", "").replace("copied to", ""), "no 'Copied' claim: " + txt
        assert sec.locator(".note.bad").count() == 0, "a missing backup drive is amber, never red"
        OPT = "(s) => [...document.querySelectorAll(s + ' option')].filter(o => o.value).map(o => o.textContent.trim())"
        assert len(pg.evaluate(OPT, '[data-nc-key="k-untitled"] [data-ch-select="A"]')) == 2 and len(pg.evaluate(OPT, '[data-nc-key="k-untitled"] [data-ch-select="B"]')) == 2
        bt = " | ".join(pg.evaluate(OPT, '[data-nc-key="k-untitled"] [data-ch-select="A"]'))
        assert "STUDIO-ARCHIVE-A" in bt and "Ready" in bt and "TB free" in bt, bt
        assert "Not plugged in" in bt and "last known" in bt and "2026-11-09" in bt, bt                      # an unplugged drive shows its last known free space with the date
        assert sec.locator('[data-ch-go="drives"]').count() == 1
        out["panel"] = {"chooser_options": len(pg.evaluate(OPT, '[data-nc-key="k-untitled"] [data-ch-select="A"]'))}
        if shots:
            pg.screenshot(path=os.path.join(shots, "panel-no-drive.png"))
        # ---- 2. choosing in the panel assigns (the Setup call), updates, starts nothing
        sec.locator('[data-ch-select="A"]').select_option(value="id:11"); pg.wait_for_timeout(2500)
        asg = [c for c in M["calls"] if c[0] == "assign"]
        assert asg and asg[0][1] == {"drive_id": 11, "project_id": 7, "role": "A"}, M["calls"]
        sec = pg.locator('[data-nc-key="k-untitled"]'); txt = sec.inner_text()
        assert sec.locator("[data-nc-nodrive]").count() == 0 and "STUDIO-ARCHIVE-A" in sec.locator('[data-ch-select="A"]').evaluate("e => e.selectedOptions[0].textContent"), txt
        assert sec.locator("[data-nc-start]").is_enabled()
        assert "does not start the copy" in txt, "assigning is not starting: " + txt
        assert not [c for c in M["calls"] if str(c[1]).endswith("start")], "choosing a drive must never start the copy"
        # a refused assign is written in the panel
        M["assigned"] = []; M["assign_status"] = 409; pg.evaluate("poll()"); pg.wait_for_timeout(1500)
        pg.locator('[data-nc-key="k-untitled"] [data-ch-select="A"]').select_option(value="id:12"); pg.wait_for_selector("[data-ch-err]", timeout=8000)
        assert "belongs to another project" in pg.locator("[data-ch-err]").inner_text()
        M["assign_status"] = 200
        # ---- 3. a card whose job waits for a backup drive: one status, one note, nothing "Copied", nothing red
        M["assigned"] = []; see("job_waiting")
        pg.wait_for_selector('article.dc[data-key="c:U1"]', timeout=10000)
        tile = pg.locator('article.dc[data-key="c:U1"]'); tt = tile.inner_text()
        assert "Copied" not in tt, "no 'Copied' for a card that was never copied: " + tt
        assert tt.lower().count("waiting for a backup drive") <= 2, "status line + the one note, not more: " + tt
        assert tile.locator("[data-waiting]").count() == 1, "ONE waiting note"
        assert "Nothing was copied" not in tt and tile.locator(".note.bad").count() == 0 and tile.locator(".state.bad").count() == 0, "no red, no duplicate 'nothing copied': " + tt
        assert tile.locator(".cp.warn").count() == 0, "the missing-copy boxes are the choosers now"
        assert len(pg.evaluate(OPT, 'article.dc[data-key="c:U1"] [data-ch-select="A"]')) == 2 and tile.locator('[data-ch-role="B"]').count() == 1
        # ---- 4. a verified copy with an unresolved identity: the one place the word is true
        see("copied"); pg.wait_for_selector('article.dc[data-key="c:U1"]')
        assert "Copied, identity needs you" in pg.locator('article.dc[data-key="c:U1"]').inner_text()
        # ---- 5. the Clips page (file browser), NO project: the waiting card is listed under "Not copied yet" with the real first blocker, never under "Copied cards"
        M["project"] = None
        M["ncards"] = [{"job_id": None, "name": "Untitled", "project": "", "status": "Waiting: no project picked", "state": "waiting_copy", "copied": False, "total_files": 0, "live": True}]
        pg.evaluate("poll()"); pg.wait_for_timeout(800)
        pg.evaluate("DITBrowser.open({ t: 'all' })"); pg.wait_for_selector("#bw-side [data-bw-notcopied]", timeout=15000)
        side = pg.locator("#bw-side"); st = side.inner_text()
        assert "not copied yet" in st.lower() and "Untitled" in st and "Waiting: no project picked" in st, st
        under = pg.evaluate("(()=>{const it=document.querySelector('#bw-side [data-bw-nc]');let e=it&&it.previousElementSibling;while(e&&e.tagName!=='H3')e=e.previousElementSibling;return e?e.textContent:null})()")
        assert under == "Not copied yet", under
        assert "No card has been copied yet." in st, "the Copied cards group stays empty: " + st
        for status in ("Waiting: no backup drive", "Not started: press Start"):                 # the other two blockers render the same way
            M["ncards"][0]["status"] = status
            pg.evaluate("DITBrowser.close()"); pg.evaluate("DITBrowser.open({ t: 'all' })"); pg.wait_for_selector("#bw-side [data-bw-nc]", timeout=15000)
            assert status in pg.locator("#bw-side").inner_text(), status
        if shots:
            pg.screenshot(path=os.path.join(shots, "clips-not-copied.png"))
        out["clips_not_copied"] = {"rendered": True, "chromium_instances": 1}
        assert not errs, errs[:3]
        assert not dialogs, dialogs
        out["ok"] = True
        b.close()
except Exception as e:
    import traceback; out["error"] = repr(e)[:600]; out["where"] = traceback.format_exc().splitlines()[-3:]
finally:
    srv.terminate()
    print(json.dumps(out))
    sys.exit(0 if out.get("ok") else 1)
