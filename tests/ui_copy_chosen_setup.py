"""Regression: a WAITING card with no project and no job ALWAYS shows its own setup inside the
card tile (project picker, New project + Create and use, Copy A / Copy B choosers, Start offload), whether copy_chosen is true (he answered "Copy this card") or false. The separate
"Card ready" panel (newcard.js) sat below the grid, out of sight, and the tile only said "pick or create it on the Offload page". Not collected by pytest. ONE headless Chromium (temp profile),
closed at the end; the state is mocked by routing /api/state, nothing real is touched.
Checks: tile has [data-cs] with picker, new-project field, Create and use, both choosers and Start offload (disabled until set); setup is inside the viewport at 1280x900; no second 'Card ready' panel
and no second Start button; no stale "on the Offload page" or "in Setup" wording; same for copy_chosen false; a card that is NOT waiting (running job) shows no setup."""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
PORT = int(os.environ.get("DIT_TEST_PORT", 2592))
root = tempfile.mkdtemp(prefix="ucc-", dir=SANDBOX)
env = dict(os.environ, DIT_DRIVE_ASK="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0", DIT_DATA=os.path.join(root, "data"),
           DIT_PORT=str(PORT), DIT_RESERVE_GB="0", DIT_VOLUMES=os.path.join(root, "none"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([os.environ.get("DIT_VENV_PY", sys.executable), os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
res, bad = {}, []


def check(name, ok, info=""):
    res[name] = bool(ok)
    if not ok:
        bad.append("%s %s" % (name, info))


CARDS = {"v": []}


def card(copy_chosen, state="waiting_copy", job=None):
    return {"type": "card", "key": "c:F1860868", "name": "Untitled", "state": state, "label": "No project is set: pick or create one below, then press Start", "copy_chosen": copy_chosen, "awaiting_copy": True,
            "drive_key": "k414131e3864f6d", "copied": False, "job_id": job, "role_choice": None, "backup_ready": False, "identity": "resolved", "read_only": False, "mount": "/Volumes/Untitled", "capacity": 6.38e10,
            "family": "DCIM", "evidence": [], "alerts": [], "copies": [], "progress": None}


def route(pg):
    def h(r):
        try:
            hd = {k: v for k, v in r.request.headers.items() if k.lower() != "if-none-match"}
            j = r.fetch(headers=hd).json(); j["cards"] = CARDS["v"]; j["project"] = None
            r.fulfill(status=200, content_type="application/json", body=json.dumps(j))
        except Exception:
            r.continue_()
    pg.route("**/api/state", h)


def look(pg, tag):
    for _ in range(12):                                   # the first answer can be the real (empty) one: ask again until the mocked card is on screen
        if pg.query_selector(".dc[data-key]"):
            break
        pg.evaluate("() => poll()"); time.sleep(1.0)
    time.sleep(1.5)
    return pg.evaluate("""() => { const t = document.querySelector('.dc[data-key]'); const s = t && t.querySelector('[data-cs]'); const vh = innerHeight;
      const inView = (e) => { if (!e) return false; const r = e.getBoundingClientRect(); return r.height > 0 && r.top >= 0 && r.bottom <= vh; };
      const btn = t ? [...t.querySelectorAll('button')].filter(b => /start offload/i.test(b.textContent)) : [];
      return {setup: !!s, pick: !!(s && s.querySelector('[data-cs-pick]')), np: !!(s && s.querySelector('[data-cs-np]')), create: !!(s && s.querySelector('[data-cs-create]')), choosers: s ? s.querySelectorAll('select, [data-ch]').length : 0,
        start: btn.length, startDisabled: btn.length ? btn[0].disabled : null, inView: inView(s), ncPanel: document.querySelectorAll('#newcard .nc').length, startAll: [...document.querySelectorAll('button')].filter(b => /^start (offload|copying)/i.test(b.textContent.trim()) && b.getClientRects().length).length,
        text: document.getElementById('main').innerText}; }""")


try:
    wait_for(lambda: srv.poll() is None and json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=5).read().decode()).get("ok"), 40, what="server")
    from playwright.sync_api import sync_playwright
    errs = []
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        try:
            wc = b.new_context(); wp = wc.new_page(); wp.goto("http://127.0.0.1:%d/" % PORT); wp.wait_for_selector(".tab"); time.sleep(4); wc.close()      # the first page of a fresh server warms it up (its first state answer is not ready for a mocked card)
            for chosen in (True, False):
                tag = "copy_chosen=%s" % chosen
                ctx = b.new_context(viewport={"width": 1280, "height": 900}); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-sse','0')}catch(e){}")
                pg = ctx.new_page(); pg.on("pageerror", lambda e: errs.append(str(e))); route(pg); CARDS["v"] = [card(chosen)]
                pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); time.sleep(1.0)
                pg.evaluate("() => poll()")
                r = look(pg, tag); print(tag, r["text"][:300].replace("\n", " | "), file=sys.stderr)
                check("%s: the card carries its own setup (picker, new project, create, choosers, Start offload)" % tag, r["setup"] and r["pick"] and r["np"] and r["create"] and r["choosers"] >= 2 and r["start"] == 1, json.dumps({k: v for k, v in r.items() if k != "text"}))
                check("%s: Start offload is disabled until a project and a drive are set" % tag, r["startDisabled"] is True)
                check("%s: the setup is inside the first screen" % tag, r["inView"], json.dumps({k: v for k, v in r.items() if k != "text"}))
                check("%s: no second 'Card ready' panel and one Start button only" % tag, r["ncPanel"] == 0 and r["startAll"] == 1, json.dumps([r["ncPanel"], r["startAll"]]))
                check("%s: no stale 'on the Offload page' wording" % tag, "on the Offload page" not in r["text"] and "in Setup" not in r["text"])
                ctx.close()
            ctx = b.new_context(viewport={"width": 1280, "height": 900}); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-sse','0')}catch(e){}")
            pg = ctx.new_page(); pg.on("pageerror", lambda e: errs.append(str(e))); route(pg); CARDS["v"] = [card(True, "running", 7)]
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); time.sleep(1.0); pg.evaluate("() => poll()")
            r = look(pg, "running")
            check("a card that already has a job shows no setup", not r["setup"])
            ctx.close()
            # ---- 20:48 / 20:53: a connected-but-not-mounted drive is a tile with a Mount button; drive tiles re-order by keyboard and the order is kept in the layout store
            def drv(n, key, mounted):
                return {"type": "drive", "key": key, "drive_id": n, "name": "STUDIO-VAULT-%s" % "AB"[n - 1], "capacity": 4e12, "free": 2e12, "attached": mounted, "role": None, "state": "Unassigned" if mounted else "Connected, not mounted",
                        "used_by": [], "days_left": None, "mount": "/Volumes/X" if mounted else None, "other_projects": [], "mountable": not mounted, "mount_key": "k%d" % n if not mounted else None, "serial": None, "uuid": None}
            ctx = b.new_context(viewport={"width": 1280, "height": 900}); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-sse','0')}catch(e){}")
            pg = ctx.new_page(); pg.on("pageerror", lambda e: errs.append(str(e))); route(pg); CARDS["v"] = [drv(1, "d:1", True), drv(2, "d:2", False)]
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); time.sleep(1.0); pg.evaluate("() => poll()")
            look(pg, "drives")
            keys = lambda: pg.evaluate("() => [...document.querySelectorAll('#grid .dc[data-key]')].map(n => n.dataset.key)")
            check("not mounted drive: a tile with state 'Connected, not mounted' and a Mount button", pg.evaluate("() => { const t = document.querySelector('#grid .dc[data-key=\"d:2\"]'); return !!t && /connected, not mounted/i.test(t.innerText) && [...t.querySelectorAll('button')].some(b => b.textContent.trim() === 'Mount'); }"))
            check("tiles start in server order", keys() == ["d:1", "d:2"], str(keys()))
            pg.focus("#grid .dc[data-key='d:2'] [data-grip]"); pg.keyboard.press("ArrowUp"); time.sleep(0.8); pg.evaluate("() => poll()"); time.sleep(1.0)      # the settings save answers with the real (card-less) state: ask the mocked one again
            check("keyboard on the grip moves the tile (mounted and not mounted alike)", keys() == ["d:2", "d:1"], str(keys()))
            check("the order is kept in the layout store per user", pg.evaluate("() => JSON.stringify(DITLayout.get('tiles'))") == '["d:2","d:1"]')
            pg.evaluate("() => { DITLayout.reset('tiles'); S.order = []; }"); time.sleep(0.8); pg.evaluate("() => poll()"); time.sleep(1.0)
            check("reset gives the default order back", keys() == ["d:1", "d:2"], str(keys()))
            ctx.close()
        finally:
            b.close()
    errs = [e for e in errs if "favicon" not in e and "401" not in e and "404" not in e]
    check("no page errors", not errs, str(errs[:3]))
finally:
    srv.terminate(); time.sleep(1)
    print(json.dumps({"passed": sum(res.values()), "total": len(res), "failed": bad}, indent=1))
    print("browsers launched: 1 headless chromium, closed. logs:", root)
