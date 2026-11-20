"""VISUAL SYNC in the DIT+ Sync tab (lanes in 'dit' mode), against the REAL DIT+ server on the card-safety seed (the same component as SYNC+, cfg.mode 'dit').
The real /api/sync/lanes answers; for the slide the page route rewrites ONE payload (moves a camera clip to another camera track) so a sync result visibly changes the layout.
Checks: the + buttons in the CAMERAS / SOUND headers (no fake rows, no strips), unsynced clips red on their track, the slide (transform only, one wave), nothing slides with reduced motion, the Sync options menu, the double-click rename
(Enter saves, Escape cancels), the folder ghost under the hovered track (HTML5 drag from the clip browser carrying a folder), the About card from the DIT+ logo. ONE Playwright Chromium, temp profile, closed at the end.
usage: ~/.pyenv/versions/3.10.12/bin/python3 -I tests/ui_sync_visual_dit.py      env SP_PORT (2820-2829, default 2821)   env VS_OUT = folder for the stills"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig
from spenv import Checks

C = Checks(); ok = C.ok
PORT = int(os.environ.get("SP_PORT", 2821)); assert 2820 <= PORT <= 2829
OUT = os.environ.get("VS_OUT") or __import__("tempfile").gettempdir() + "/dit-sandbox/_tmp/dit-server/sync-visual-stills"
os.makedirs(OUT, exist_ok=True)
MOVE = {"on": False, "key": None}
# a sync result: the last timed camera clip of the first camera track that has one moves to ANOTHER camera track, 3 s later (applied to the lanes the way a poll would, through lanes.apply)
MOVE_JS = """() => {
  const L = DITSyncTab.lanes, d = JSON.parse(JSON.stringify(L.state().d)), cams = d.tracks.filter(t => t.kind === 'video');
  const c = [...d.clips].reverse().find(x => x.kind === 'video' && x.track && x.t != null && !['nomatch', 'notsynced'].includes(x.state)); if (!c) return null;
  const to = cams.find(t => t.id !== c.track); if (!to) return null;
  c.track = to.id; c.t = c.t + 3; c.t_own = c.t; L.apply(d); return c.key; }"""


HOLD = {"on": False, "held": [], "calls": []}


def lanes_route(route):
    HOLD["calls"].append((HOLD["on"], route.request.method, route.request.url[-60:]))
    r = route.fetch(); j = r.json()
    if HOLD["on"] and route.request.method == "GET" and not HOLD["held"]:
        HOLD["held"].append((route, r, j)); return                               # a stale answer, held until the test lets it go
    if MOVE["on"]:
        vs = j["tracks"]["video"]
        src = next((t for t in vs if t.get("clips")), None); dst = next((t for t in vs if t is not src), None)
        if src and dst and not MOVE["key"]:
            c = src["clips"][-1]; MOVE["key"] = c["key"]
        if src and dst and MOVE["key"]:
            c = next((x for x in src["clips"] if x["key"] == MOVE["key"]), None)
            if c:
                src["clips"].remove(c); c = dict(c); c["start_s"] = (c.get("start_s") or 0) + 3.0; dst["clips"].append(c)
    route.fulfill(response=r, body=json.dumps(j), headers=dict(r.headers, **{"content-type": "application/json"}))


def mock_red(pg):                                  # the rig's contexts are reduced-motion
    pg.route("**/api/sync/lanes**", lanes_route)
    link = {"state": "connected", "tone": "ok", "text": "Linked. Up to date.", "peer": "Mac mini"}
    pg.route("**/api/repl/link", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(dict(link, role="node"))))


def mock(pg):
    pg.emulate_media(reduced_motion="no-preference")
    pg.route("**/api/sync/lanes**", lanes_route)
    link = {"state": "connected", "tone": "ok", "text": "Linked. Up to date.", "peer": "Mac mini"}
    pg.route("**/api/repl/link", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(dict(link, role="node"))))


def goto(pg):
    pg.locator('.tab[data-v="sync"]').click(); pg.wait_for_selector("[data-sync-tab] .ln-tb", timeout=20000); pg.wait_for_timeout(1500)


def sliding(pg): return pg.evaluate("[...document.querySelectorAll('.blk[data-key]')].filter(b => b.getAnimations().length).map(b => b.dataset.key)")


def rect(pg, key):
    b = pg.locator(".blk[data-key='%s']" % key).first.bounding_box(); assert b, key; return b


rig = Rig(PORT)
try:
    pg = rig.page(1440, 900, "dark", mock=mock); goto(pg)
    ok("dit-plus-buttons-no-fake-rows-no-strips", pg.locator("[data-addtrack]").count() == 2 and pg.locator(".ln-strip,.ln-strips,.ln-new").count() == 0 and pg.locator(".ln-sec").all_inner_texts() == ["CAMERAS", "SOUND"], pg.locator(".ln-sec").all_inner_texts())
    ok("dit-every-clip-is-on-a-lane", pg.evaluate("(() => { const d = DITSyncTab.lanes.state().d; return d.clips.length === document.querySelectorAll('.ln-lane .blk').length; })()"))
    ok("dit-unsynced-clips-are-red-on-their-track", pg.evaluate("(() => { const t = document.createElement('i'); t.style.background = 'var(--bad)'; document.body.append(t); const red = getComputedStyle(t).backgroundColor; t.remove(); const bl = [...document.querySelectorAll('.ln-lane .blk.s-nomatch, .ln-lane .blk.s-notsynced')]; return bl.every(b => getComputedStyle(b).backgroundColor === red); })()"))
    ok("dit-toolbar-has-sync-options-and-fits", pg.locator("[data-act=syncopt]").count() == 1 and pg.evaluate("(() => { const t = document.querySelector('.st-wrap .ln-tb'); return t.scrollWidth <= t.clientWidth + 1; })()"))
    pg.locator("[data-act=syncopt]").click(); pg.wait_for_timeout(120)
    ok("dit-sync-options-per-kind", [x.lower() for x in pg.locator(".ln-mh").all_inner_texts()] == ["camera tracks", "sound tracks"] and pg.locator(".ln-mc").evaluate_all("e => e.map(x => x.getAttribute('aria-checked'))") == ["true", "true"])
    pg.keyboard.press("Escape"); pg.wait_for_timeout(80)
    # the slide, with the real server and one rewritten payload
    MOVE["on"] = False; MOVE["key"] = None
    names = pg.locator(".ln-lane .ln-tn").all_inner_texts()
    MOVE["key"] = pg.evaluate(MOVE_JS); pg.wait_for_timeout(80)
    s0 = sliding(pg)
    ok("dit-a-sync-result-slides-the-clip", MOVE["key"] in s0, (MOVE["key"], s0))
    an = pg.evaluate("(() => { const b = document.querySelector('.blk[data-key=\"" + (MOVE["key"] or "") + "\"]'); if (!b) return null; const a = b.getAnimations()[0]; const t = a.effect.getTiming(); return [t.duration, a.effect.getKeyframes().every(k => Object.keys(k).filter(x => !['offset', 'easing', 'composite', 'computedOffset'].includes(x)).every(x => x === 'transform'))]; })()")
    ok("dit-slide-transform-only-about-500-ms", an and 400 <= an[0] <= 600 and an[1], an)
    pg.screenshot(path=os.path.join(OUT, "dit-sync-tab-mid-slide.png"))
    pg.wait_for_timeout(1300)
    ok("dit-slide-ends", sliding(pg) == [])
    # reduced motion: no slide
    MOVE["on"] = False; pg2 = rig.page(1440, 900, "dark", mock=mock_red); goto(pg2)
    k2 = pg2.evaluate(MOVE_JS); pg2.wait_for_timeout(80)
    ok("dit-reduced-motion-no-slide-final-layout", sliding(pg2) == [] and k2 is not None and pg2.evaluate("(k) => { const b = document.querySelector('.blk[data-key=\"' + k + '\"]'); const lanes = DITSyncTab.lanes.state().d; return !!b; }", k2))
    MOVE["on"] = False
    # double-click rename (the real rename op on the real server)
    t0 = pg.locator(".ln-lane .ln-tn").first.inner_text()
    pg.locator(".ln-lane .ln-h .ln-tn").first.dblclick(); pg.wait_for_timeout(120)
    ok("dit-dblclick-opens-the-inline-field", pg.locator(".ln-ri").count() == 1 and pg.locator(".ln-ri").input_value() == t0)
    pg.keyboard.type("Cam Z"); pg.keyboard.press("Enter"); pg.wait_for_timeout(700)
    ok("dit-enter-saves", pg.locator(".ln-lane .ln-tn").first.inner_text() == "Cam Z", pg.locator(".ln-lane .ln-tn").all_inner_texts())
    pg.locator(".ln-lane .ln-h .ln-tn").first.dblclick(); pg.keyboard.type("Nope"); pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    ok("dit-escape-cancels", pg.locator(".ln-lane .ln-tn").first.inner_text() == "Cam Z")
    # Undo / Redo show the server's state at once, and an OLDER answer never brings a removed track back
    n0 = pg.locator(".ln-lane").count()
    pg.locator("[data-addtrack=video]").click(); pg.wait_for_timeout(900)
    ok("dit-add-track-shows", pg.locator(".ln-lane").count() == n0 + 1, pg.locator(".ln-lane .ln-tn").all_inner_texts())
    # the page's own fetch is wrapped (a service worker answers the page's requests, so a Playwright route cannot hold one): the FIRST lanes GET is fetched now but handed back later
    pg.evaluate("""() => { const f0 = window.fetch; window.__held = []; window.__hold = true;
      window.fetch = function (u, o) { const p = f0.apply(this, arguments); if (window.__hold && String(u).includes('/api/sync/lanes') && !(o && o.method === 'POST')) { window.__hold = false; return p.then((r) => new Promise((res) => window.__held.push(() => res(r)))); } return p; }; }""")
    pg.evaluate("() => { window.__stale = DITSyncTab.lanes.load(); }"); pg.wait_for_timeout(400)
    ok("dit-the-older-request-is-held", pg.evaluate("window.__held.length") == 1)
    pg.locator("[data-act=undo]").first.click(); pg.wait_for_timeout(1300)
    ok("dit-undo-shows-the-servers-state-at-once", pg.locator(".ln-lane").count() == n0, pg.locator(".ln-lane .ln-tn").all_inner_texts())
    pg.evaluate("() => { window.__held[0](); }"); pg.wait_for_timeout(700)
    ok("dit-a-stale-older-answer-does-not-bring-the-track-back", pg.locator(".ln-lane").count() == n0, pg.locator(".ln-lane .ln-tn").all_inner_texts())
    pg.locator("[data-act=redo]").first.click(); pg.wait_for_timeout(1300)
    ok("dit-redo-shows-the-servers-state-at-once", pg.locator(".ln-lane").count() == n0 + 1, pg.locator(".ln-lane .ln-tn").all_inner_texts())
    pg.locator("[data-act=undo]").first.click(); pg.wait_for_timeout(1000)
    # a FOLDER dragged from the clip browser: the ghost track under the hovered track
    pg.evaluate("""() => { const d = window.DITSyncTab.lanes.state().d; const items = d.clips.filter(c => c.kind === 'video').slice(0, 2).map(c => ({key: c.key, kind: c.kind, name: c.name})); items.folder = 'Roll 7'; DITLanes.dragged = items; }""")
    lane = pg.locator(".ln-lane").first.bounding_box()
    pg.evaluate("""(a) => { const dt = new DataTransfer(); dt.setData('application/x-dit-clips', '[]'); const el = document.elementFromPoint(a[0], a[1]); el.dispatchEvent(new DragEvent('dragover', {dataTransfer: dt, bubbles: true, cancelable: true, clientX: a[0], clientY: a[1]})); }""", [900, lane["y"] + 20]); pg.wait_for_timeout(300)
    ok("dit-folder-drag-opens-a-ghost-under-the-hovered-track", pg.locator(".ln-gtrk").count() == 1 and pg.locator(".ln-gtrk .ln-gt").inner_text() == "Add a new track: Roll 7", pg.locator(".ln-gtrk").count())
    pg.screenshot(path=os.path.join(OUT, "dit-folder-ghost.png"))
    pg.evaluate("DITLanes.dragged = null; document.dispatchEvent(new Event('dragend'))"); pg.wait_for_timeout(300)
    ok("dit-ghost-gone-after-the-drag", pg.locator(".ln-gtrk").count() == 0)
    # a folder dropped on the ghost track = the new track + its clips in ONE undo step (DIT+ keeps its undo in the page)
    r = pg.evaluate("""async () => { const L = window.DITSyncTab.lanes, st = L.state(), d = st.d; const vt = d.tracks.filter(t => t.kind === 'video'); const items = d.clips.filter(c => c.kind === 'video').slice(0, 2).map(c => ({key: c.key, kind: c.kind, name: c.name}));
      const h0 = st.hist.length, n0 = d.tracks.length; await L.dropFolder(items, {name: 'Roll 9', nVideo: 2, nSound: 0}, {ghost: 'video', after: vt[0].id});
      const h1 = st.hist.length, n1 = L.state().d.tracks.length, named = L.state().d.tracks.some(t => t.name === 'Roll 9');
      await L.doUndo('undo'); const j = await (await fetch('/api/sync/lanes?project_id=' + 1 + '&z=' + Date.now(), {cache: 'no-store', headers: {'X-DIT-Window': '1'}})).json(); const n2 = j.tracks.video.filter(t => t.name === 'Roll 9').length; return {h0, h1, n0, n1, named, n2}; }""")   # n2: the SERVER's answer after the one Undo (the page repaints on its next poll)
    ok("dit-folder-ghost-drop-is-one-undo-step", r["h1"] == r["h0"] + 1 and r["named"] and r["n2"] == 0, r)
    # About from the DIT+ logo
    pg.locator("#brand").click(); pg.wait_for_timeout(700)
    ok("dit-logo-opens-the-shared-about-card", pg.locator(".ab h3").inner_text() == "2T5 DIT+" and pg.locator(".ab-links a").nth(1).get_attribute("href") == "https://2t5.co/pages/dit-plus.html" and pg.locator("[data-ab-upd]").count() == 1, pg.locator(".ab").inner_text() if pg.locator(".ab").count() else "")
    pg.screenshot(path=os.path.join(OUT, "about-dit-plus-in-app.png"))
    ok("dit-no-page-errors", not [e for e in pg.errs if "pageerror" in e], pg.errs)
finally:
    n = rig.browser is not None
    rig.close() if hasattr(rig, "close") else None
    print("browser instances launched:", 1 if n else 0)
sys.exit(C.summary())
