"""UI test (2026-11-11): ONE panel per card on Offload. Not collected by pytest. ONE headless Chromium, then ONE headless WebKit (run one at a time, private contexts, closed at the end);
nothing opens on the owner's screen. A real server process (private data) serves the page; the live frame is fed through window.__live.feed and the card list is injected by routing /api/state,
so no card, no disk image and no real offload is needed.
Requirement: one panel for the active and the finished offload, no separate sections.
Checks:
  * a running job -> exactly ONE panel for that card (the card tile is its body, never a second tile in Cards and drives)
  * the job finishes -> the SAME DOM element, now finished (verified copies, clearance row, camera, actions), no duplicate section, no "Just finished" line, no second tile
  * the live-only parts (big speed tiles, device sparklines, current-file line) are gone; the height glides (reduced motion: instant); nothing below jumps to the end at once
  * collapse chevron and the pinned one-line summary exist only while running; a finished panel is never collapsed and pins nothing
  * two cards -> two panels, each keeps its own element through its own finish; running first, finished ones newest first
  * only the last three finished jobs keep a panel (older ones go to Earlier offloads / their tile as before)
Usage: python3 ui_one_panel.py [chromium|webkit|both]   (default both, sequentially)"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
PORT = int(os.environ.get("DIT_TEST_PORT", 2591))
root = tempfile.mkdtemp(prefix="uop-", dir=SANDBOX)
env = dict(os.environ, DIT_DRIVE_ASK="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0", DIT_DATA=os.path.join(root, "data"),
           DIT_PORT=str(PORT), DIT_RESERVE_GB="0", DIT_VOLUMES=os.path.join(root, "none"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([os.environ.get("DIT_VENV_PY", sys.executable), os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
res, bad = {}, []


def check(name, ok, info=""):
    res[name] = bool(ok)
    if not ok:
        bad.append("%s %s" % (name, info))


SERIES = [20 + (i % 7) for i in range(60)]


def job(n, state="running", frac=.5):
    """A live job frame; state 'done' = a finished one (verdict, every step done)."""
    fin = state == "done"
    disks = [{"id": "src:read", "role": "src", "label": "Card Untitled", "dir": "read", "bus": "USB", "fs": "ExFAT", "name": "Untitled", "now": 47.5, "avg": 46.1, "peak": 52.0, "series": SERIES, "history_avg": None, "history_runs": 0, "slow": False},
             {"id": "A:write", "role": "A", "label": "Copy A STUDIO-ARCHIVE-A", "dir": "write", "bus": "USB", "fs": "Journaled HFS+", "name": "STUDIO-ARCHIVE-A", "now": 44.0, "avg": 45.0, "peak": 61.0, "series": SERIES, "history_avg": 45.4, "history_runs": 5, "slow": False}]
    keys = ("copy", "verify", "mhl", "metadata", "thumbs", "reports")
    ph = [{"key": k, "state": "done" if fin or i < 1 else ("active" if i == 1 else "pending"), "frac": 1 if fin or i < 1 else (frac if i == 1 else 0), "mbs": None if fin or i != 1 else 47.5, "eta": None if fin or i != 1 else 157, "elapsed": 90} for i, k in enumerate(keys)]
    return {"job_id": n, "card": "Card %d COPY" % n, "phase": "done" if fin else "verify", "paused": False, "overall": 1 if fin else frac, "bytes": {"done": 1.02e10 if fin else 5.1e9, "total": 1.02e10}, "mbs_now": 0 if fin else 47.5, "mbs_avg": 37.1,
            "eta": None if fin else 157, "elapsed": 162, "files": {"done": 23 if fin else 0, "total": 23}, "file": {} if fin else {"name": "DCIM/100GOPRO/GH018954.MP4", "idx": 1, "of": 23, "size": 4e8, "done": 1e8}, "vfile": {},
            "dests": [{"role": "A", "name": "STUDIO-ARCHIVE-A", "written": 1.02e10, "of": 1.02e10, "verified_bytes": 1.02e10 if fin else 5e9, "verify_files": 3, "free_after": 2.5e12}], "disks": disks,
            "bottleneck": {"text": "reader 47 MB/s, limited by Copy A 44 MB/s", "limiter": "Copy A", "mbs": 44.0, "reader_mbs": 47.0}, "data": {"gb_per_min": 2.2, "clip_bitrate_mbps": 100}, "phases": ph,
            "state": "done" if fin else "running", "verdict": {"kind": "safe", "text": "Safe to eject: 2 verified copies"} if fin else None}


def frame(running=(), finished=()):
    return {"jobs": [job(n) for n in running], "queue": [], "finished": [job(n, "done") for n in finished], "needs": [], "peer": None}


def card(n, state="running"):
    safe = state == "done"
    return {"type": "card", "key": "k%d" % n, "name": "Untitled %d" % n, "camera": "Cam %s" % "ABCDEF"[n - 1], "card_label": "A00%d" % n, "roll": "001", "job_id": n, "state": state, "safe": safe, "label": "Verified" if safe else "Copying",
            "files": 23, "bytes": 1.02e10, "mount": "/Volumes/Untitled%d" % n, "identity": "resolved", "copied": safe, "read_only": False, "evidence": [], "alerts": [],
            "copies": [{"role": "A", "state": "complete", "drive": "STUDIO-ARCHIVE-A", "verified_files": 23, "mhl_ok": 1}, {"role": "B", "state": "complete", "drive": "STUDIO-ARCHIVE-B", "verified_files": 23, "mhl_ok": 1}] if safe else [],
            "progress": None if safe else {"phase": "verify", "frac": .5, "speed": 4e7, "eta": 120, "files_done": 3, "files_total": 23},
            "clearance": {"state": "none", "level": "neutral", "text": "Not cleared to format in the camera"} if safe else None}


CARDS = {"v": []}


def setup(pg):
    def h(route):
        try:
            hd = {k: v for k, v in route.request.headers.items() if k.lower() != "if-none-match"}          # always a full answer, never a 304
            j = route.fetch(headers=hd).json(); j["cards"] = CARDS["v"]
            route.fulfill(status=200, content_type="application/json", body=json.dumps(j))
        except Exception:
            route.continue_()
    pg.route("**/api/state", h)


def put(pg, cards, running=(), finished=(), wait=0.35):
    CARDS["v"] = cards
    pg.evaluate("() => poll()"); time.sleep(0.15)
    pg.evaluate("(d) => window.__live.feed(d)", frame(running, finished)); time.sleep(wait)


def info(pg):
    return pg.evaluate("""() => { const ps = [...document.querySelectorAll('#livemain section.lv[data-job]')];
      return {panels: ps.map(p => ({job: +p.dataset.job, mode: p.dataset.mode, cls: p.className, top: Math.round(p.getBoundingClientRect().top), h: Math.round(p.getBoundingClientRect().height), order: p.style.order,
                col: p.classList.contains('is-col'), tile: p.querySelectorAll('.dc[data-key]').length, tiles: p.querySelectorAll('.tiles').length, sparks: p.querySelectorAll('svg.spark').length, cf: p.querySelectorAll('.cf').length,
                toggle: p.querySelectorAll('[data-lv-toggle]').length, text: p.innerText})),
        gridTiles: [...document.querySelectorAll('#grid .dc[data-key]')].map(n => n.dataset.key), allTiles: [...document.querySelectorAll('.dc[data-key]')].map(n => n.dataset.key),
        pin: document.querySelectorAll('[data-pin]').length, pinShown: !!document.querySelector('[data-pin-go]:not([hidden])'), fin1: document.querySelectorAll('.fin1').length, justFinished: /just finished/i.test(document.getElementById('livemain').innerText),
        idle: !!document.getElementById('idle'), noHScroll: document.documentElement.scrollWidth <= document.documentElement.clientWidth}; }""")


def run_browser(pw, kind, errs):
    b = getattr(pw, kind).launch(headless=True)
    try:
        for w, h, rm in ((1280, 900, "no-preference"), (390, 800, "no-preference"), (1280, 900, "reduce")):
            tag = "%s-%d%s" % (kind, w, "-rm" if rm == "reduce" else "")
            if os.environ.get("UOP_ONLY") and os.environ["UOP_ONLY"] not in tag:
                continue
            ctx = b.new_context(viewport={"width": w, "height": h}, reduced_motion=rm)
            # the page's own live stream is replaced by a silent one, so only the frames fed here reach the panels (a late stream frame would otherwise replace them)
            ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-sse','0')}catch(e){}; const RealES = window.EventSource; window.EventSource = function (u) { if (/\\/api\\/live\\/stream/.test(String(u))) { this.readyState = 1; this.close = () => {}; return; } return new RealES(u); };")
            pg = ctx.new_page(); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: m.type == "error" and errs.append(m.text))
            setup(pg); CARDS["v"] = []
            t_nav = time.time(); pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); time.sleep(0.8)
            # Offload is the first screen. The view is drawn once from the page's memory and once more when the server's answer differs (instant.js stale-while-revalidate); the synthetic
            # frames are fed only after no redraw happened for 2 s, so no late redraw swaps the panel element under the test.
            pg.wait_for_selector("#grid", state="attached"); pg.wait_for_function("window.__live", timeout=15000)
            pg.evaluate("() => { const m = __live.mount; window.__mounts = 0; __live.mount = function () { window.__mounts++; return m.apply(this, arguments); }; }")
            quiet_since, last_n = time.time(), -1
            while time.time() - quiet_since < 2.0 and time.time() - t_nav < 25:
                n = pg.evaluate("window.__mounts")
                if n != last_n:
                    last_n, quiet_since = n, time.time()
                time.sleep(0.2)

            # ---- 1. a running job: exactly ONE panel; the card tile is its body
            put(pg, [card(1)], running=[1])
            i = info(pg)
            check("%s running: one panel" % tag, len(i["panels"]) == 1 and i["panels"][0]["mode"] == "run", json.dumps(i["panels"])[:300])
            check("%s running: the card exists once, inside the panel, not in Cards and drives" % tag, i["allTiles"] == ["k1"] and i["gridTiles"] == [] and i["panels"][0]["tile"] == 1, json.dumps([i["allTiles"], i["gridTiles"]]))
            check("%s running: live parts present, chevron and pinned strip present" % tag, i["panels"][0]["tiles"] == 1 and i["panels"][0]["sparks"] >= 2 and i["panels"][0]["toggle"] == 1 and i["pin"] == 1)
            check("%s running: first thing on the page" % tag, i["panels"][0]["order"] != "" and int(i["panels"][0]["order"]) < 0, str(i["panels"][0]["order"]))
            check("%s running: Pause stays reachable (the tile's buttons show in the panel)" % tag, pg.evaluate("() => { const b = document.querySelector('.lv[data-job=\"1\"] .dc [data-a=pause]'); return !!b && b.getClientRects().length > 0; }"))
            check("%s running: no second progress or state line from the tile" % tag, pg.evaluate("() => [...document.querySelectorAll('.lv[data-job=\"1\"] .dc .state, .lv[data-job=\"1\"] .dc .bar')].every(e => !e.getClientRects().length)"))
            pg.evaluate("() => { const p = document.querySelector('#livemain section.lv[data-job=\"1\"]'); window.__p1 = p; p.__tag = 'P1'; }")
            # collapse + the pinned summary work while it runs
            pg.evaluate("() => { const s = document.createElement('div'); s.id = 'spacer'; s.style.cssText = 'grid-column:1/-1;order:50;height:3000px'; document.getElementById('main').appendChild(s); }")
            pg.evaluate("window.scrollTo(0, 3000)"); time.sleep(0.5)
            check("%s running: pinned one-line summary shows once the panel scrolls away" % tag, info(pg)["pinShown"])
            if os.environ.get("UOP_DEBUG"):
                print("DEBUG", pg.evaluate("() => JSON.stringify({view: S.view, cards: (S.st.cards || []).map(c => c.key + ':' + c.state), pj: [...__live.panelJobs()], panels: document.querySelectorAll('section.lv').length, live: document.getElementById('livemain') && document.getElementById('livemain').innerHTML.slice(0, 300), y: scrollY, ih: innerHeight, sh: document.documentElement.scrollHeight})")[:1200], file=sys.stderr)
            pg.evaluate("() => window.scrollTo(0, 0)"); time.sleep(0.3)
            if os.environ.get("UOP_DEBUG"):
                print("DEBUG2", pg.evaluate("() => JSON.stringify({mounts: window.__mounts, grid: !!document.getElementById('grid'), y: scrollY, toggles: document.querySelectorAll('[data-lv-toggle]').length, panels: [...document.querySelectorAll('section.lv')].map(p => p.className + '|' + p.dataset.job + '|' + p.dataset.mode), view: S.view, html: document.getElementById('livemain') && document.getElementById('livemain').children.length})"), file=sys.stderr)
            pg.focus(".lv[data-job='1'] [data-lv-toggle]"); pg.keyboard.press("Enter"); time.sleep(0.3)
            i = info(pg)
            check("%s running: collapses to one line" % tag, i["panels"][0]["col"] and i["panels"][0]["h"] < 140, json.dumps(i["panels"][0])[:200])
            if os.environ.get("UOP_DEBUG"):
                print("DEBUG3", pg.evaluate("() => JSON.stringify({mounts: window.__mounts, same: window.__p1 === document.querySelector('#livemain section.lv[data-job=\"1\"]'), tag: (document.querySelector('#livemain section.lv[data-job=\"1\"]') || {}).__tag, inDoc: document.body.contains(window.__p1)})"), file=sys.stderr)
            check("%s collapsed running panel is still the same element" % tag, pg.evaluate("() => window.__p1 === document.querySelector('#livemain section.lv[data-job=\"1\"]')"))
            pg.focus(".lv[data-job='1'] [data-lv-toggle]"); pg.keyboard.press("Space"); time.sleep(0.3)
            check("%s running: expands again" % tag, not info(pg)["panels"][0]["col"])

            if os.environ.get("UOP_SHOTS"):
                pg.screenshot(path=os.path.join(os.environ["UOP_SHOTS"], "%s-running.png" % tag))
            # ---- 2. the job finishes: the SAME element turns into the finished card, in place
            top_below0 = pg.evaluate("() => document.getElementById('cards-h').getBoundingClientRect().top")
            h0 = info(pg)["panels"][0]["h"]
            CARDS["v"] = [card(1, "done")]
            pg.evaluate("() => poll()"); time.sleep(0.1)
            pg.evaluate("(d) => window.__live.feed(d)", frame((), [1])); time.sleep(0.06)
            mid = pg.evaluate("() => { const p = document.querySelector('#livemain section.lv[data-job=\"1\"]'); return {h: p.style.height, tr: p.style.transition, top: document.getElementById('cards-h').getBoundingClientRect().top, rh: p.getBoundingClientRect().height}; }")
            time.sleep(0.9)
            i = info(pg); p = i["panels"][0] if i["panels"] else {}
            top_end = pg.evaluate("() => document.getElementById('cards-h').getBoundingClientRect().top")
            same = pg.evaluate("() => window.__p1 === document.querySelector('#livemain section.lv[data-job=\"1\"]') && window.__p1.__tag === 'P1' && document.body.contains(window.__p1)")
            check("%s finished: the SAME panel element, now finished" % tag, same and p.get("mode") == "fin" and "fin-ok" in p.get("cls", ""), json.dumps(p)[:300])
            check("%s finished: exactly one panel, no second section, no 'Just finished' line, no 'No offload running'" % tag, len(i["panels"]) == 1 and i["fin1"] == 0 and not i["justFinished"] and not i["idle"], json.dumps([len(i["panels"]), i["fin1"], i["justFinished"], i["idle"]]))
            check("%s finished: the card exists once, inside the panel" % tag, i["allTiles"] == ["k1"] and i["gridTiles"] == [] and p.get("tile") == 1, json.dumps([i["allTiles"], i["gridTiles"]]))
            txt = p.get("text", "")
            check("%s finished: result text (safe to eject, both copies verified, clearance, camera)" % tag, all(x in txt for x in ("Verified: safe to eject", "Copy A verified", "Copy B verified", "Clearance", "Cam A")), txt[:400])
            check("%s finished: actions (Report, Log, Proxies, Eject card)" % tag, all(pg.evaluate("(t) => [...document.querySelectorAll('.lv[data-job=\"1\"] .dc .foot .btn')].some(b => b.textContent.trim() === t)", t) for t in ("Report", "Log", "Proxies", "Eject card")))
            check("%s finished: live-only parts gave way (tiles, sparklines, current file)" % tag, p.get("tiles") == 0 and p.get("sparks") == 0 and p.get("cf") == 0)
            check("%s finished: no collapse chevron, not collapsed, nothing pinned" % tag, p.get("toggle") == 0 and not p.get("col") and i["pin"] == 0 and not i["pinShown"])
            check("%s finished: still the first thing, ahead of Cards and drives" % tag, p.get("order") != "" and int(p["order"]) < 0 and p["top"] < top_end)
            if rm == "reduce":
                check("%s reduced motion: instant, no height animation left behind" % tag, mid["h"] == "" and mid["tr"] == "", json.dumps(mid))
            else:
                if abs(h0 - p["h"]) > 20:
                    check("%s finished: the height glides (still animating shortly after, then released)" % tag, mid["h"] != "" and "height" in mid["tr"] and pg.evaluate("() => document.querySelector('#livemain section.lv[data-job=\"1\"]').style.height") == "", json.dumps(mid))
                    check("%s finished: nothing below jumps to its final place at once" % tag, abs(mid["top"] - top_below0) < abs(top_end - top_below0) - 2 or abs(top_end - top_below0) < 3, "start %s mid %s end %s" % (top_below0, mid["top"], top_end))
            check("%s finished: no horizontal page scroll" % tag, i["noHScroll"])
            # the finished tile keeps working in the panel (Eject asks inline), and the pinned strip stays gone
            pg.click(".lv[data-job='1'] .dc [data-a=ejectask]"); time.sleep(0.4)
            check("%s finished: Eject card asks inline inside the same panel" % tag, pg.evaluate("() => !!document.querySelector('.lv[data-job=\"1\"] .dc .ejask')") and pg.evaluate("() => window.__p1 === document.querySelector('#livemain section.lv[data-job=\"1\"]')"))
            pg.click(".lv[data-job='1'] .dc [data-a=ejectno]"); time.sleep(0.3)

            if os.environ.get("UOP_SHOTS"):
                pg.screenshot(path=os.path.join(os.environ["UOP_SHOTS"], "%s-finished.png" % tag))
            # ---- 3. two cards = two panels, each keeps its own element
            put(pg, [card(1, "done"), card(2)], running=[2], finished=[1])
            i = info(pg)
            check("%s two cards: two panels (one finished, one running), one tile each" % tag, [(x["job"], x["mode"]) for x in i["panels"]] == [(1, "fin"), (2, "run")] or sorted((x["job"], x["mode"]) for x in i["panels"]) == [(1, "fin"), (2, "run")],
                  json.dumps([(x["job"], x["mode"]) for x in i["panels"]]))
            check("%s two cards: each card once, inside its own panel" % tag, sorted(i["allTiles"]) == ["k1", "k2"] and i["gridTiles"] == [] and all(x["tile"] == 1 for x in i["panels"]), json.dumps([i["allTiles"], i["gridTiles"]]))
            byjob = {x["job"]: x for x in i["panels"]}
            check("%s two cards: the running one is above the finished one" % tag, byjob[2]["top"] < byjob[1]["top"], json.dumps([byjob[2]["top"], byjob[1]["top"]]))
            check("%s two cards: chevron and pinned strip belong to the running one only" % tag, byjob[2]["toggle"] == 1 and byjob[1]["toggle"] == 0 and i["pin"] == 1)
            pg.evaluate("() => { const p = document.querySelector('#livemain section.lv[data-job=\"2\"]'); window.__p2 = p; }")
            put(pg, [card(1, "done"), card(2, "done")], running=[], finished=[2, 1], wait=1.0)
            i = info(pg)
            check("%s two cards: both finished, still two panels" % tag, len(i["panels"]) == 2 and all(x["mode"] == "fin" for x in i["panels"]), json.dumps([(x["job"], x["mode"]) for x in i["panels"]]))
            check("%s two cards: the running one became the finished one in the same element" % tag, pg.evaluate("() => window.__p2 === document.querySelector('#livemain section.lv[data-job=\"2\"]')"))
            check("%s two cards: the first finished one is still the same element" % tag, pg.evaluate("() => window.__p1 === document.querySelector('#livemain section.lv[data-job=\"1\"]')"))
            byjob = {x["job"]: x for x in i["panels"]}
            check("%s two cards: finished panels in time order (newest first)" % tag, byjob[2]["top"] < byjob[1]["top"])
            check("%s two cards: each card once, inside its own panel; no pinned strip, no chevron" % tag, sorted(i["allTiles"]) == ["k1", "k2"] and i["gridTiles"] == [] and i["pin"] == 0 and all(x["toggle"] == 0 for x in i["panels"]))

            # ---- 4. only the last three finished jobs keep a panel; an older card is a tile in Cards and drives again
            put(pg, [card(1, "done"), card(2, "done"), card(3, "done"), card(4, "done")], running=[], finished=[4, 3, 2, 1], wait=0.8)
            i = info(pg)
            if os.environ.get("UOP_DEBUG"):
                print("DEBUG4", pg.evaluate("() => JSON.stringify({cards: (S.st.cards || []).map(c => c.key + ':' + c.job_id), pj: [...__live.panelJobs()], panels: [...document.querySelectorAll('#livemain section.lv[data-job]')].map(p => p.dataset.job + ':' + !!p.querySelector('[data-slot]') + ':' + p.querySelectorAll('.dc').length), sig: [...S.sig.keys()]})"), file=sys.stderr)
            check("%s older finished job: three panels, the fourth card is back in Cards and drives" % tag, [x["job"] for x in i["panels"]] == [4, 3, 2] and i["gridTiles"] == ["k1"] and sorted(i["allTiles"]) == ["k1", "k2", "k3", "k4"], json.dumps([[x["job"] for x in i["panels"]], i["gridTiles"], i["allTiles"]]))
            # a card with no job yet is a tile as before
            put(pg, [card(5, "done")], running=[], finished=[], wait=0.6)
            i = info(pg)
            check("%s no panels: the card is a plain tile and the page says nothing runs" % tag, i["panels"] == [] and i["gridTiles"] == ["k5"] and i["idle"])
            # ---- 5. (no re-copy) states live inside the same single panel: warn and stop, "Copy again" asks why first, Eject stays, never a Start button
            if "already_copied" in open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ui", "app.js")).read():
                ac = card(5); ac["already_copied"] = {"text": "This card was already copied and verified. Nothing was copied again."}
                put(pg, [ac], running=[], finished=[5], wait=0.9)
                i = info(pg); p = i["panels"][0] if i["panels"] else {}
                check("%s already copied: one finished panel with the warning, Copy again and Eject card, no Start button" % tag,
                      len(i["panels"]) == 1 and p.get("mode") == "fin" and "Already copied." in p.get("text", "") and i["allTiles"] == ["k5"] and i["gridTiles"] == [] and pg.evaluate(
                          "() => { const b = [...document.querySelectorAll('.lv[data-job=\"5\"] .dc .foot .btn')].map(x => x.textContent.trim()); return b.includes('Copy again') && b.includes('Eject card') && !b.some(t => /start/i.test(t)); }"))
                pg.evaluate("() => { window.__p5 = document.querySelector('#livemain section.lv[data-job=\"5\"]'); }")
                pg.click(".lv[data-job='5'] .dc [data-a=againask]"); time.sleep(0.4)
                check("%s already copied: Copy again asks why inside the same panel" % tag, pg.evaluate("() => !!document.querySelector('.lv[data-job=\"5\"] .dc [data-again-form] [data-again-reason]') && window.__p5 === document.querySelector('#livemain section.lv[data-job=\"5\"]')"))
                pg.click(".lv[data-job='5'] .dc [data-a=againno]"); time.sleep(0.3)
                check("%s already copied: Cancel closes the question, the panel is unchanged" % tag, pg.evaluate("() => !document.querySelector('.lv[data-job=\"5\"] [data-again-form]') && window.__p5 === document.querySelector('#livemain section.lv[data-job=\"5\"]')"))
            if os.environ.get("UOP_DEBUG"):
                print('DEBUG5', tag, pg.evaluate('window.__mounts'), file=sys.stderr)
            ctx.close()
    finally:
        b.close()


which = sys.argv[1] if len(sys.argv) > 1 else "both"
try:
    wait_for(lambda: srv.poll() is None and json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=5).read().decode()).get("ok"), 40, what="server")
    from playwright.sync_api import sync_playwright
    errs = []
    with sync_playwright() as pw:
        for kind in (["chromium", "webkit"] if which == "both" else [which]):
            run_browser(pw, kind, errs)
    errs = [e for e in errs if "favicon" not in e and "401" not in e and "404" not in e]
    check("no console or page errors", not errs, str(errs[:4]))
finally:
    srv.terminate(); time.sleep(1)
    print(json.dumps({"passed": sum(res.values()), "total": len(res), "failed": bad}, indent=1))
    print("browsers launched: 1 at a time (headless chromium, then headless webkit), closed. logs:", root)
