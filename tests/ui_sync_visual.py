"""VISUAL SYNC (and friends) in the SYNC+ window: headless page checks of ui/lanes.js, ui/sync-plus.js, ui/about.js.
Slide (FLIP, transform only, ~520 ms, one wave) when a payload changes where clips are drawn; nothing slides with prefers-reduced-motion, during a rename / open menu (queued, applied after), for a kind whose
"Let Sync reorder clips" is off, or when a clip only changes state; unsynced clips are solid danger-token red on their track (no strips); the + in the CAMERAS / SOUND headers; double-click a track name to rename;
the Sync options menu (per kind); the FOLDER drag ghost track under the hovered track; the header and ruler room; the About card; no hard-coded hex in the new CSS.
ONE Playwright Chromium (Python, the machine-wide slot), temp profile, closed at the end (the count is printed). Not collected by pytest.
usage: ~/.pyenv/versions/3.10.12/bin/python3 -I tests/ui_sync_visual.py      env SP_PORT (2820-2829, default 2822)   env VS_OUT = folder for the stills"""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from spenv import Env, Checks
from spmock import Service, blk

C = Checks(); ok = C.ok
T1, T2, T3 = "video|A cam", "video|B cam", "sound|Rec 1"
WT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.environ.get("VS_OUT") or __import__("tempfile").gettempdir() + "/dit-sandbox/_tmp/dit-server/sync-visual-stills"
os.makedirs(OUT, exist_ok=True)


def bb(pg, sel):
    b = pg.locator(sel).first.bounding_box(); assert b, "no box for " + sel; return b


def rect(pg, key): return bb(pg, ".blk[data-key='%s']" % key)


def reload(pg, wait=60): pg.evaluate("SYNCPLUS.state().lanes.load()"); pg.wait_for_timeout(wait)


def emit(pg, name, data=None):
    pg.evaluate("(a) => dispatchEvent(new CustomEvent('sp-event', {detail: {name: a[0], data: a[1]}}))", [name, data]); pg.wait_for_timeout(120)


def calls(pg): return pg.evaluate("window.__spCalls")


def status(pg): return pg.locator(".ln-st").inner_text().strip()


def sliding(pg): return pg.evaluate("[...document.querySelectorAll('.blk[data-key]')].filter(b => b.getAnimations().length).map(b => b.dataset.key)")


def posts(svc, path): return [c[2] for c in svc.calls if c[1] == path and c[0] == "POST"]


def moved(a, b): return abs(a["x"] - b["x"]) > 2 or abs(a["y"] - b["y"]) > 2


def drop(pg, x, y, folder=None, nv=1, ns=0, did="d1"):
    pg.evaluate("window.__spCalls.length = 0")
    d = {"dropId": did, "x": x, "y": y, "nVideo": nv, "nSound": ns, "nFolder": 1 if folder else 0}
    if folder: d["folder"] = folder
    emit(pg, "sync:drop", d); return [c for c in calls(pg) if c[0] == "PlaceDrop"]


def over(pg, x, y, folder=None):
    d = {"x": x, "y": y}
    if folder: d["folder"] = folder
    emit(pg, "sync:dragover", d); pg.wait_for_timeout(260)


def mid(b): return b["x"] + 400, b["y"] + b["height"] / 2


env = Env(os.environ.get("SP_PORT", 2822))
try:
    # ================================================================ 1. the slide
    svc = Service(); pg = env.sp(svc, reduced=False)
    R0 = {k: rect(pg, k) for k in ("1|A001C001", "1|A001C003", "1|B001C002", "2|R0002.wav")}
    svc.c("A001C003").update(track=T2, t=36135.0); svc.c("B001C002").update(track=T1, t=36500.0, state="matched", reason=None); reload(pg)
    s0 = sliding(pg)
    ok("moved-clips-slide", "1|A001C003" in s0 and "1|B001C002" in s0, s0)
    ok("unmoved-clips-do-not-animate", not ({"1|A001C001", "1|A001C002", "1|C0099", "2|R0001.wav", "2|R0002.wav"} & set(s0)), s0)
    an = pg.evaluate("(() => { const a = document.querySelector(\".blk[data-key='1|A001C003']\").getAnimations()[0]; const t = a.effect.getTiming(); return [t.duration, t.easing, a.effect.getKeyframes().map(k => Object.keys(k).filter(x => !['offset', 'easing', 'composite', 'computedOffset'].includes(x)).join(','))]; })()")
    ok("slide-is-400-to-600-ms-ease-out-transform-only", 400 <= an[0] <= 600 and an[1].startswith("cubic-bezier") and all(k == "transform" for k in an[2]), an)
    dl = pg.evaluate("[...document.querySelectorAll('.blk[data-key]')].filter(b => b.getAnimations().length).map(b => b.getAnimations()[0].effect.getTiming().delay)")
    ok("one-wave-small-stagger-not-one-at-a-time", len(dl) >= 2 and max(dl) <= 260 and max(dl) < 520, dl)
    ok("slide-starts-at-the-old-spot", pg.evaluate("(() => { const b = document.querySelector(\".blk[data-key='1|A001C003']\"); const tr = getComputedStyle(b).transform; return tr; })()") != "none")
    pg.wait_for_timeout(1300)
    ok("slides-end", sliding(pg) == [], sliding(pg))
    laneB = bb(pg, '[data-lane="video|B cam"]'); r3 = rect(pg, "1|A001C003")
    ok("final-layout-is-on-the-new-track", laneB["y"] <= r3["y"] <= laneB["y"] + laneB["height"] and moved(R0["1|A001C003"], r3), (laneB, r3))
    ok("unmoved-clip-never-moved", not moved(R0["1|A001C001"], rect(pg, "1|A001C001")))
    # a result that only changes a state does not slide
    svc.c("A001C002").update(state="no_match", reason="weak match (best 0.31, needs 0.50)"); before = rect(pg, "1|A001C002"); reload(pg)
    ok("state-change-only-no-slide", sliding(pg) == [] and not moved(before, rect(pg, "1|A001C002")), sliding(pg))
    RED = pg.evaluate("(() => { const t = document.createElement('i'); t.style.background = 'var(--bad)'; document.body.append(t); const c = getComputedStyle(t).backgroundColor; t.remove(); return c; })()")
    ok("it-turns-red-in-place", pg.evaluate("(k) => getComputedStyle(document.querySelector(\".blk[data-key='\" + k + \"']\")).backgroundColor", "1|A001C002") == RED and "No match" in pg.locator(".blk[data-key='1|A001C002']").get_attribute("title"))
    pg.screenshot(path=os.path.join(OUT, "lanes-after-slide-dark.png"))
    pg.ctx.close()

    # ================================================================ 2. prefers-reduced-motion
    svc = Service(); pg = env.sp(svc, reduced=True)
    R0 = rect(pg, "1|A001C003")
    svc.c("A001C003").update(track=T2, t=36135.0); reload(pg, 50)
    laneB = bb(pg, '[data-lane="video|B cam"]'); r3 = rect(pg, "1|A001C003")
    ok("reduced-motion-no-slide-final-layout-at-once", sliding(pg) == [] and laneB["y"] <= r3["y"] <= laneB["y"] + laneB["height"] and moved(R0, r3), (sliding(pg), r3))
    ok("reduced-motion-media-query-is-on", pg.evaluate("matchMedia('(prefers-reduced-motion:reduce)').matches"))
    pg.ctx.close()

    # ================================================================ 3. never interrupt: rename, menu (queued, applied after)
    svc = Service(); pg = env.sp(svc, reduced=False)
    R0 = rect(pg, "1|A001C003")
    pg.locator('.ln-h[data-track="video|A cam"] .ln-tn').dblclick(); pg.wait_for_timeout(150)
    ok("dblclick-track-name-opens-an-inline-field", pg.locator(".ln-ri").count() == 1 and pg.locator(".ln-ri").input_value() == "A cam" and pg.evaluate("document.activeElement.className") == "ln-ri")
    svc.c("A001C003").update(track=T2, t=36135.0); reload(pg, 200)
    ok("no-animation-and-no-move-while-renaming", sliding(pg) == [] and not moved(R0, rect(pg, "1|A001C003")), sliding(pg))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(120)
    ok("queued-payload-applies-after-the-rename-ends", moved(R0, rect(pg, "1|A001C003")) or "1|A001C003" in sliding(pg))
    pg.wait_for_timeout(1300)
    ok("escape-cancelled-the-rename-no-call", not [c for c in posts(svc, "/track") if c.get("action") == "rename"])
    svc.c("A001C003").update(track=T1, t=36130.0); R1 = rect(pg, "1|A001C003")
    pg.locator("[data-act=syncopt]").click(); pg.wait_for_timeout(120); reload(pg, 200)
    ok("no-animation-while-a-menu-is-open", sliding(pg) == [] and not moved(R1, rect(pg, "1|A001C003")), sliding(pg))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(900)
    ok("queued-payload-applies-after-the-menu-closes", moved(R1, rect(pg, "1|A001C003")) or "1|A001C003" in sliding(pg))
    pg.wait_for_timeout(1000)
    pg.ctx.close()

    # ================================================================ 4. Sync options (per kind): the menu, and "reorder off" = no slide for that kind
    svc = Service(); pg = env.sp(svc, reduced=False)
    pg.locator("[data-act=syncopt]").click(); pg.wait_for_timeout(120)
    ok("sync-options-menu-two-groups", [x.lower() for x in pg.locator(".ln-mh").all_inner_texts()] == ["camera tracks", "sound tracks"] and pg.locator(".ln-mc").all_inner_texts() == ["Let Sync reorder clips", "Let Sync reorder clips"], pg.locator(".ln-menu").inner_text())
    ok("reorder-defaults-on-both", pg.locator(".ln-mc").evaluate_all("e => e.map(x => x.getAttribute('aria-checked'))") == ["true", "true"] and pg.locator(".ln-mc").first.get_attribute("role") == "menuitemcheckbox")
    ok("no-move-to-the-end-in-the-lanes-menu", "end" not in pg.locator(".ln-menu").inner_text().lower() and "unsynced" not in pg.locator(".ln-menu").inner_text().lower())
    n0 = len(svc.calls)
    pg.locator(".ln-mc").nth(1).click(); pg.wait_for_timeout(200)
    ok("sound-reorder-off-says-so", status(pg) == "Sound tracks: Sync keeps clips where they are.", status(pg))
    ok("option-op-is-the-services-sync_option", {"session": 3, "action": "sync_option", "option": "sync_reorders", "kind": "sound", "value": False} in posts(svc, "/track"), posts(svc, "/track"))
    pg.locator("[data-act=syncopt]").click(); pg.wait_for_timeout(120)
    ok("per-kind-state-camera-on-sound-off", pg.locator(".ln-mc").evaluate_all("e => e.map(x => x.getAttribute('aria-checked'))") == ["true", "false"], pg.locator(".ln-mc").evaluate_all("e => e.map(x => x.getAttribute('aria-checked'))"))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(100)
    Rs = rect(pg, "2|R0002.wav"); Rc = rect(pg, "1|A001C003")
    svc.c("A001C003").update(track=T2, t=36135.0); svc.c("R0002.wav").update(t=36200.0, state="matched"); reload(pg)
    s1 = sliding(pg)
    ok("camera-reorder-on-camera-clip-slides", "1|A001C003" in s1, s1)
    ok("sound-reorder-off-sound-clip-does-not-slide-but-is-in-place", "2|R0002.wav" not in s1 and moved(Rs, rect(pg, "2|R0002.wav")), (s1, Rs, rect(pg, "2|R0002.wav")))
    pg.wait_for_timeout(1300)
    pg.ctx.close()

    # ================================================================ 4b. the Sync button: the result's moves slide
    svc = Service(); pg = env.sp(svc, reduced=False)
    def hook():
        svc.c("A001C003").update(track=T2, t=36135.0); svc.c("R0002.wav").update(t=36210.0)
        return [{"key": "1|A001C003", "from_track": T1, "to_track": T2, "from_start_s": 36130.0, "to_start_s": 36135.0, "from_state": "candidates", "to_state": "candidates"}]
    svc.on_sync = hook
    ok("sync-button-and-options-are-one-box", pg.evaluate("(() => { const s = document.querySelector('[data-act=sync]').closest('.ln-sync-g'); return !!s && s.querySelector('[data-act=syncopt]') !== null && s.getBoundingClientRect().height === 48; })()"))   # the big SYNC at the bottom center, the options caret attached
    pg.locator("[data-act=sync]").click(); pg.wait_for_timeout(150)
    ok("sync-button-posts-the-sync-action", {"session": 3, "action": "sync"} in posts(svc, "/track"), posts(svc, "/track"))
    ok("sync-moves-slide-into-their-tracks", "1|A001C003" in sliding(pg) and "2|R0002.wav" in sliding(pg), sliding(pg))
    ok("sync-says-the-services-sentence", status(pg) == "Synced. 1 clip moved.", status(pg))
    pg.wait_for_timeout(1200); pg.ctx.close()

    # ================================================================ 4c. ONE row per track: overlaps cover each other, a thin outline, one dismissible note per Sync result
    svc = Service(); pg = env.sp(svc, reduced=True)
    ok("no-note-without-overlaps", pg.locator(".ln-note").is_hidden())
    svc.clips.append(blk("A001C004", "video", T1, 36065.0, 50)); reload(pg, 200)
    tops = pg.evaluate("[...document.querySelectorAll('[data-lane=\"video|A cam\"] .blk')].map(b => [b.style.top, b.style.height])")
    ok("one-row-every-block-same-top-and-height", len(set(map(tuple, tops))) == 1, tops)
    ok("overlapping-clip-has-the-thin-outline-and-is-on-top", pg.evaluate("(() => { const bs = [...document.querySelectorAll('[data-lane=\"video|A cam\"] .blk')], o = document.querySelector(\".blk[data-key='1|A001C004']\"); const s = getComputedStyle(o); return o.classList.contains('ov') && s.outlineStyle === 'solid' && s.outlineWidth === '1px' && bs.indexOf(o) > bs.indexOf(document.querySelector(\".blk[data-key='1|A001C002']\")); })()"))
    ok("note-says-which-and-what-to-do", pg.locator(".ln-note").is_visible() and pg.locator("[data-note]").inner_text() == "1 clip overlaps on A cam. Add a track or turn off reorder for camera tracks.", pg.locator("[data-note]").inner_text())
    ok("note-is-in-the-notice-style-warn-outline-no-layout-change", pg.evaluate("(() => { const n = document.querySelector('.ln-note'); const s = getComputedStyle(n); return s.position === 'absolute' && s.borderTopStyle === 'solid' && s.borderRadius === '0px'; })()"))
    pg.screenshot(path=os.path.join(OUT, "overlap-one-row-and-note.png"))
    pg.locator("[data-notex]").click(); pg.wait_for_timeout(100)
    ok("note-dismisses", pg.locator(".ln-note").is_hidden())
    reload(pg, 200); svc.c("A001C004").update(dur=51.0); reload(pg, 200)
    ok("no-nagging-for-the-same-overlap", pg.locator(".ln-note").is_hidden())
    svc.clips.append(blk("A001C005", "video", T1, 36070.0, 20)); reload(pg, 200)
    ok("a-new-overlap-shows-the-note-again", pg.locator(".ln-note").is_visible() and pg.locator("[data-note]").inner_text().startswith("2 clips overlap on A cam."), pg.locator("[data-note]").inner_text())
    pg.locator('.ln-h[data-track="video|A cam"] .ln-tn').dblclick(); pg.keyboard.type("Cam One"); pg.keyboard.press("Enter"); pg.wait_for_timeout(500)
    ok("note-uses-the-current-track-name-after-a-rename", "overlap on Cam One." in pg.locator("[data-note]").inner_text() or "on Cam One." in pg.locator("[data-note]").inner_text(), pg.locator("[data-note]").inner_text())
    svc.clips = [c for c in svc.clips if c["name"] not in ("A001C004", "A001C005")]; reload(pg, 200)
    ok("note-goes-when-the-overlap-goes", pg.locator(".ln-note").is_hidden())
    ok("no-two-subrows-anymore", pg.locator(".blk.two").count() == 0)
    pg.ctx.close()

    # ================================================================ 4d. Undo / Redo show the server's state at once: a SLOWER, OLDER answer (a poll that started before the Undo) must never overwrite it
    svc = Service(); pg = env.sp(svc, reduced=True)
    pg.locator("[data-addtrack=video]").click(); pg.wait_for_timeout(300)
    ok("undo-setup-camera-3-exists", pg.locator('[data-lane="video|Camera 3"]').count() == 1)
    held = []
    def slow(route):
        if route.request.method == "GET" and "/lanes" in route.request.url and not held:
            held.append((route, svc.payload())); return                         # the stale answer: held until the test lets it go
        svc.handler(route)
    pg.route("**/api/sp/lanes**", slow)
    pg.evaluate("() => { window.__stale = SYNCPLUS.state().lanes.load(); }"); pg.wait_for_timeout(150)      # a block body: evaluate must not wait for the held request
    ok("the-older-request-is-held", len(held) == 1)
    pg.locator("[data-act=undo]").first.click(); pg.wait_for_timeout(500)
    ok("undo-shows-the-servers-state-at-once", pg.locator('[data-lane="video|Camera 3"]').count() == 0 and not any(t["id"] == "video|Camera 3" for t in svc.tracks), pg.locator(".ln-lane .ln-tn").all_inner_texts())
    import json as _json
    held[0][0].fulfill(status=200, content_type="application/json", body=_json.dumps(held[0][1])); pg.wait_for_timeout(500)
    ok("a-stale-older-answer-does-not-bring-the-track-back", pg.locator('[data-lane="video|Camera 3"]').count() == 0 and pg.evaluate("!SYNCPLUS.state().lanes.state().d.tracks.some(t => t.id === 'video|Camera 3')"), pg.locator(".ln-lane .ln-tn").all_inner_texts())
    pg.locator("[data-act=redo]").click(); pg.wait_for_timeout(500)
    ok("redo-shows-the-servers-state-at-once", pg.locator('[data-lane="video|Camera 3"]').count() == 1, pg.locator(".ln-lane .ln-tn").all_inner_texts())
    pg.ctx.close()

    # ================================================================ 4e. a FOLDER dropped from the clip browser is a SOFT placement (_soft: no lock, no "Placed by hand"); a single-clip drag still locks
    svc = Service(); pg = env.sp(svc, reduced=True)
    DROP = """(a) => { const dt = new DataTransfer(); dt.setData('application/x-dit-clips', '[]'); const el = document.elementFromPoint(a[0], a[1]);
      ['dragover', 'drop'].forEach((t) => el.dispatchEvent(new DragEvent(t, {dataTransfer: dt, bubbles: true, cancelable: true, clientX: a[0], clientY: a[1]}))); }"""
    FOLDER = """() => { const d = SYNCPLUS.state().lanes.state().d; const it = d.clips.filter(c => c.kind === 'video').slice(0, 2).map(c => ({key: c.key, kind: c.kind, name: c.name})); it.folder = 'Roll 9'; DITLanes.dragged = it; }"""
    B = bb(pg, '[data-lane="video|B cam"]'); pg.evaluate(FOLDER); n0 = len(posts(svc, "/track"))
    pg.evaluate(DROP, [900, B["y"] + 20]); pg.wait_for_timeout(500)
    asg = [c for c in posts(svc, "/track")[n0:] if c.get("action") == "assign"]
    ok("folder-drop-on-a-track-is-a-soft-assign", asg and asg[0].get("_soft") is True and asg[0].get("track") == T2, posts(svc, "/track")[n0:])
    A = bb(pg, '[data-lane="video|A cam"]'); pg.evaluate(FOLDER); n0 = len(posts(svc, "/track"))
    pg.evaluate("(a) => { const dt = new DataTransfer(); dt.setData('application/x-dit-clips', '[]'); document.elementFromPoint(a[0], a[1]).dispatchEvent(new DragEvent('dragover', {dataTransfer: dt, bubbles: true, cancelable: true, clientX: a[0], clientY: a[1]})); }", [900, A["y"] + 20]); pg.wait_for_timeout(300)
    gb = bb(pg, ".ln-gtrk"); pg.evaluate(DROP, [900, gb["y"] + gb["height"] / 2]); pg.wait_for_timeout(700)
    new = posts(svc, "/track")[n0:]
    ok("folder-drop-on-the-ghost-adds-the-track-then-a-soft-assign", any(c.get("action") == "add" and c.get("after_track") == T1 for c in new) and any(c.get("action") == "assign" and c.get("_soft") is True for c in new), new)
    n0 = len(posts(svc, "/track")); pg.evaluate("() => { DITLanes.dragged = null; }")
    sb = bb(pg, "[data-key='1|A001C003']"); pg.mouse.move(sb["x"] + sb["width"] / 2, sb["y"] + sb["height"] / 2); pg.mouse.down(); pg.mouse.move(sb["x"] + 20, sb["y"] + 40, steps=3)
    pg.mouse.move(1000, bb(pg, '[data-lane="video|B cam"]')["y"] + 20, steps=8); pg.mouse.up(); pg.wait_for_timeout(500)
    one = [c for c in posts(svc, "/track")[n0:] if c.get("action") == "assign"]
    ok("single-clip-drag-still-a-hand-placement-no-soft-flag", one and "_soft" not in one[0], posts(svc, "/track")[n0:])
    pg.ctx.close()

    # ================================================================ 4f. the waveform: steady loud sound (white noise) is NOT drawn as one solid warning-color block; a spike in quiet sound still is
    svc = Service(); svc.clips = [blk("S_STEADY.wav", "sound", T3, 36000, 40, peaks="/api/sp/peaks/steady"), blk("S_SPIKY.wav", "sound", T3, 36050, 40, peaks="/api/sp/peaks/spiky")]
    pg = env.sp(svc, reduced=True); pg.wait_for_timeout(1500)
    WAVE = """(k) => { const b = document.querySelector(".blk[data-key='" + k + "'] canvas.ln-wc"); if (!b) return null; const g = b.getContext('2d'), w = b.width, h = b.height, d = g.getImageData(0, Math.round(h / 2) - 1, w, 3).data; const cs = getComputedStyle(document.querySelector('.ln-root'));
      const lum = (s) => { const t = document.createElement('i'); t.style.color = s; document.body.append(t); const c = getComputedStyle(t).color.match(/[\\d.]+/g).map(Number); t.remove(); return c; };
      const ok = lum(cs.getPropertyValue('--ok').trim() || '#3DDC97'), hot = lum(cs.getPropertyValue('--warn').trim() || '#FFCF4A'); let nOk = 0, nHot = 0;
      for (let x = 0; x < w; x++) { const i = (1 * w + x) * 4; if (!d[i + 3]) continue; const r = [d[i], d[i + 1], d[i + 2]], dist = (a) => Math.abs(a[0] - r[0]) + Math.abs(a[1] - r[1]) + Math.abs(a[2] - r[2]); if (dist(hot) < dist(ok)) nHot++; else nOk++; } return [nOk, nHot]; }"""
    st = pg.evaluate(WAVE, "2|S_STEADY.wav"); sp_ = pg.evaluate(WAVE, "2|S_SPIKY.wav")
    ok("waveform-canvases-drawn", st is not None and sp_ is not None and st[0] + st[1] > 20 and sp_[0] + sp_[1] > 20, (st, sp_))
    ok("steady-loud-sound-is-the-normal-wave-color-not-all-warning", st and st[1] <= 0.05 * (st[0] + st[1]), st)
    ok("a-spike-in-quiet-sound-is-still-warning-colored", sp_ and 0 < sp_[1] <= 0.2 * (sp_[0] + sp_[1]), sp_)
    pg.ctx.close()

    # ================================================================ 4g. Add files / Add folder: dimmed ONLY when the page has no app shell (a plain browser cannot open the file dialogs); inside the app they are enabled and not dimmed (light theme)
    pg = env.sp(Service(), theme="light", reduced=True)
    ok("with-the-app-shell-add-files-and-folder-are-enabled-and-not-dimmed", pg.evaluate("[...document.querySelectorAll('[data-act=addfiles],[data-act=addfolder]')].every(b => !b.disabled && getComputedStyle(b).opacity === '1')") and pg.locator("[data-act=addfiles]").count() == 2)
    pg.ctx.close()
    pg = env.sp(Service(), theme="light", shell=False, reduced=True)
    ok("without-the-app-shell-they-are-disabled-with-the-reason-as-tooltip", pg.evaluate("[...document.querySelectorAll('[data-act=addfiles],[data-act=addfolder]')].every(b => b.disabled && getComputedStyle(b).opacity !== '1' && b.title === 'Open SYNC+ as an app to add files.')"))
    pg.ctx.close()

    # ================================================================ 5. + buttons, new-track row opens, no strips
    svc = Service(); pg = env.sp(svc, reduced=False)
    ok("no-strips-no-fake-rows", pg.locator(".ln-strip, .ln-strips, .ln-new").count() == 0 and pg.locator("[data-addtrack]").count() == 2)
    pg.locator("[data-addtrack=sound]").click(); pg.wait_for_timeout(110)
    ok("new-track-row-opens-with-a-height-expand", pg.evaluate("[...document.querySelectorAll('.ln-lane')].some(r => r.getAnimations().length)"))
    pg.wait_for_timeout(800)
    ok("plus-in-sound-header-adds-sound-2", status(pg) == "Added Sound 2." and pg.locator('[data-lane="sound|Sound 2"]').count() == 1, status(pg))
    pg.ctx.close()

    # ================================================================ 6. FOLDER drag: the ghost track under the hovered track
    svc = Service(); pg = env.sp(svc, reduced=True)
    A = bb(pg, '[data-lane="video|A cam"]'); Bl = bb(pg, '[data-lane="video|B cam"]'); S = bb(pg, '[data-lane="sound|Rec 1"]'); F = {"name": "Cam C Roll 1", "nVideo": 3, "nSound": 0}
    FR0, FR1, FR2 = bb(pg, ".ln-wrap"), bb(pg, ".ln-sbar"), bb(pg, ".ln-tb")
    over(pg, 900, A["y"] + 20, {"name": "Cam C Roll 1", "nVideo": 3, "nSound": 0})
    g = pg.locator(".ln-gtrk"); ok("ghost-pops-up-during-a-folder-drag", g.count() == 1 and g.get_attribute("data-ghost") == "video")
    gb = bb(pg, ".ln-gtrk"); A2 = bb(pg, '[data-lane="video|A cam"]')
    ok("ghost-is-directly-under-the-hovered-track", abs(gb["y"] - (A2["y"] + A2["height"])) <= 2, (gb, A2))
    ok("ghost-label", pg.locator(".ln-gtrk .ln-gt").inner_text() == "Add a new track: Cam C Roll 1", pg.locator(".ln-gtrk").inner_text())
    ok("ghost-dashed-semi-transparent-accent-outline", pg.evaluate("(() => { const e = document.querySelector('.ln-gtrk'); const t = getComputedStyle(e.querySelector('.ln-t')); return [parseFloat(getComputedStyle(e).opacity) < 1, t.borderTopStyle === 'dashed', t.borderTopColor]; })()")[:2] == [True, True])
    ok("hovered-track-lights-up-with-the-hint", "over" in pg.locator('[data-lane="video|A cam"]').get_attribute("class") and pg.locator(".ln-dhint").inner_text() == "Add to this track and rename it to Cam C Roll 1", pg.locator(".ln-dhint").inner_text())
    ok("folder-drag-hides-the-sort-automatically-outline", pg.evaluate("parseFloat(getComputedStyle(document.querySelector('.ln-outline')).opacity)") == 0)
    pg.screenshot(path=os.path.join(OUT, "folder-ghost-under-a-cam.png"))
    Bl = bb(pg, '[data-lane="video|B cam"]'); over(pg, 900, Bl["y"] + 20, F)
    gb = bb(pg, ".ln-gtrk"); Bl2 = bb(pg, '[data-lane="video|B cam"]')
    ok("ghost-moves-under-the-next-track-only-one", pg.locator(".ln-gtrk").count() == 1 and abs(gb["y"] - (Bl2["y"] + Bl2["height"])) <= 2, (gb, Bl2))
    ok("ghost-does-not-resize-the-frame", bb(pg, ".ln-wrap") == FR0 and bb(pg, ".ln-sbar") == FR1 and bb(pg, ".ln-tb") == FR2)
    over(pg, 900, gb["y"] + gb["height"] / 2, F)
    ok("hint-on-the-ghost", pg.locator(".ln-dhint").inner_text() == "Drop to add as a new track" and pg.locator(".ln-gtrk").count() == 1, pg.locator(".ln-dhint").inner_text())
    gb = bb(pg, ".ln-gtrk"); c = drop(pg, 900, gb["y"] + gb["height"] / 2, F, did="g1")
    ok("drop-on-the-ghost-makes-a-track-named-after-the-folder-under-the-hovered-one", c and c[0][2].get("track_id") == "new-video" and c[0][2].get("name") == "Cam C Roll 1" and c[0][2].get("after") == T2, c)
    ok("ghost-gone-after-the-drop", pg.locator(".ln-gtrk").count() == 0)
    A = bb(pg, '[data-lane="video|A cam"]'); over(pg, 900, A["y"] + 20, F)
    c = drop(pg, 900, A["y"] + 20, F, did="g2"); pg.wait_for_timeout(300)
    ok("folder-on-a-track-adds-there", c and c[0][2] == {"track_id": T1}, c)
    ok("folder-on-a-track-renames-it", any(x.get("action") == "rename" and x.get("track") == T1 and x.get("name") == "Cam C Roll 1" for x in posts(svc, "/track")), posts(svc, "/track"))
    ok("track-name-updates-in-place", "Cam C Roll 1" in pg.locator('.ln-h[data-track="video|A cam"] .ln-tn').inner_text() or pg.locator(".ln-lane .ln-tn").first.inner_text() == "Cam C Roll 1", pg.locator(".ln-lane .ln-tn").all_inner_texts())
    tb = bb(pg, ".ln-tb"); over(pg, 900, 500, F); c = drop(pg, 700, tb["y"] + 10, F, did="g3")
    ok("folder-dropped-anywhere-else-does-nothing", c and c[0][2] == "none", c)
    svc = Service(); pg.ctx.close(); pg = env.sp(svc, reduced=True)
    A = bb(pg, '[data-lane="video|A cam"]')
    over(pg, 900, A["y"] + 20)
    ok("plain-files-no-ghost-only-the-add-hint", pg.locator(".ln-gtrk").count() == 0 and pg.locator(".ln-dhint").inner_text() == "Add to this track", pg.locator(".ln-dhint").inner_text())
    c = drop(pg, 900, A["y"] + 20, None, did="f1"); pg.wait_for_timeout(200)
    ok("plain-files-add-and-never-rename", c and c[0][2] == {"track_id": T1} and not [x for x in posts(svc, "/track") if x.get("action") == "rename"], c)
    S = bb(pg, '[data-lane="sound|Rec 1"]')
    over(pg, 900, A["y"] + 20, {"name": "Sound Roll", "nVideo": 0, "nSound": 4})
    ok("sound-folder-over-a-camera-track-no-ghost", pg.locator(".ln-gtrk").count() == 0)
    over(pg, 900, S["y"] + 15, {"name": "Sound Roll", "nVideo": 0, "nSound": 4})
    ok("sound-folder-over-a-sound-track-ghost-is-a-sound-ghost", pg.locator(".ln-gtrk").get_attribute("data-ghost") == "sound")
    emit(pg, "sync:dragend", {}); pg.wait_for_timeout(200)
    ok("ghost-gone-when-the-drag-ends", pg.locator(".ln-gtrk").count() == 0 and pg.locator(".ln-dhint").is_hidden())
    over(pg, 900, A["y"] + 20, {"name": "A.B:C", "nVideo": 1, "nSound": 0}); gb = bb(pg, ".ln-gtrk")
    c = drop(pg, 900, gb["y"] + 10, {"name": "A.B:C", "nVideo": 1, "nSound": 0}, did="g4")
    ok("folder-name-is-cleaned-to-a-valid-track-name", c and c[0][2].get("name") == "A B C", c)
    FD = {"name": "DAY1", "nVideo": 6, "nSound": 0, "devices": ["A cam", "B cam"]}        # BARE device names; a track called "A cam" already exists
    A = bb(pg, '[data-lane="video|A cam"]'); over(pg, 900, A["y"] + 20, FD)
    ok("two-cameras-in-the-folder-one-ghost-row-per-camera", pg.locator(".ln-gwrap .ln-gtrk").count() == 2 and pg.locator(".ln-gwrap .ln-gt").all_inner_texts() == ["Add a new track: DAY1 A cam", "Add a new track: DAY1 B cam"], pg.locator(".ln-gwrap").inner_text() if pg.locator(".ln-gwrap").count() else "none")
    FD1 = {"name": "DAY1", "nVideo": 3, "nSound": 0}
    over(pg, 900, A["y"] + 20, FD1)
    ok("two-cameras-to-one-camera-at-the-same-spot-no-stale-row", pg.locator(".ln-gtrk").count() == 1 and pg.locator(".ln-gwrap").count() == 0 and pg.locator("[data-ghost]").count() == 1 and pg.locator(".ln-gt").inner_text() == "Add a new track: DAY1", pg.locator(".ln-gtrk").count())
    over(pg, 900, A["y"] + 20, FD)
    ok("one-camera-to-two-cameras-at-the-same-spot-rebuilds-the-set", pg.locator(".ln-gwrap").count() == 1 and pg.locator(".ln-gwrap .ln-gtrk").count() == 2 and pg.locator("[data-ghost]").count() == 1)
    over(pg, 900, A["y"] + 20, {"name": "DAY1", "nVideo": 6, "nSound": 0, "devices": ["A cam", "B cam", "C cam"]})
    ok("three-cameras-three-rows-one-set", pg.locator(".ln-gwrap .ln-gtrk").count() == 3 and pg.locator("[data-ghost]").count() == 1)
    over(pg, 900, A["y"] + 20, FD)
    gw = bb(pg, ".ln-gwrap"); A2 = bb(pg, '[data-lane="video|A cam"]')
    ok("camera-ghost-rows-sit-under-the-hovered-track", abs(gw["y"] - (A2["y"] + A2["height"])) <= 2 and abs(gw["height"] - 80) <= 2, (gw, A2))
    c = drop(pg, 900, gw["y"] + 10, FD, did="g5")
    ok("drop-on-the-camera-ghosts-sends-one-new-track-per-camera", c and c[0][2].get("track_id") == "new-video" and c[0][2].get("devices") == ["A cam", "B cam"] and c[0][2].get("after") == T1, c)
    ok("devices-are-bare-names-never-uniqued-against-existing-tracks", c and all(not d.endswith(" 2") for d in c[0][2].get("devices", [])) and c[0][2].get("devices") == ["A cam", "B cam"], c)
    over(pg, 900, A["y"] + 20, FD); emit(pg, "sync:dragleave", {}); pg.wait_for_timeout(250)
    ok("native-dragleave-removes-the-ghost-and-the-highlight", pg.locator(".ln-gwrap, .ln-gtrk").count() == 0 and not pg.evaluate("[...document.querySelectorAll('.ln-lane.over')].length"))
    pg.ctx.close()

    # ================================================================ 7. rename by double-click: Enter / blur save, Escape cancels, text only
    svc = Service(); pg = env.sp(svc, reduced=True)
    nm = lambda: pg.locator('.ln-h[data-track="video|A cam"] .ln-tn, .ln-h[data-track="video|A cam"] .ln-ri').first
    pg.locator('.ln-h[data-track="video|A cam"] .ln-tn').dblclick(); pg.keyboard.type("Cam One"); pg.keyboard.press("Enter"); pg.wait_for_timeout(300)      # the field opens with the whole name selected
    ok("enter-saves-through-the-existing-rename-op", any(x.get("action") == "rename" and x.get("name") == "Cam One" for x in posts(svc, "/track")) and pg.locator(".ln-lane .ln-tn").first.inner_text() == "Cam One", posts(svc, "/track"))
    n = len(posts(svc, "/track")); pg.locator('.ln-h[data-track="video|A cam"] .ln-tn').dblclick(); pg.keyboard.type("Zzz"); pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
    ok("escape-cancels-no-call", len(posts(svc, "/track")) == n and pg.locator(".ln-lane .ln-tn").first.inner_text() == "Cam One")
    pg.locator('.ln-h[data-track="video|A cam"] .ln-tn').dblclick(); pg.keyboard.type("Cam & Co"); pg.locator(".ln-sbar").click(); pg.wait_for_timeout(300)
    ok("blur-saves", any(x.get("name") == "Cam & Co" for x in posts(svc, "/track")), posts(svc, "/track"))
    ok("name-is-text-never-markup", pg.evaluate("(() => { const e = document.querySelector('.ln-lane .ln-tn'); return e.textContent === 'Cam & Co' && e.children.length === 0; })()"))
    pg.locator('.ln-h[data-track="video|A cam"] .ln-tn').dblclick(); pg.keyboard.type("Bad<i>"); pg.keyboard.press("Enter"); pg.wait_for_timeout(200)
    ok("bad-name-says-why-and-keeps-the-field", pg.locator(".ln-ri[aria-invalid=true]").count() == 1 and "cannot include" in status(pg), status(pg))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(150)
    pg.ctx.close()

    # ================================================================ 8. header, ruler and toolbar rows, at the default and a narrow window
    svc = Service(); pg = env.sp(svc, reduced=True)
    top = bb(pg, ".sp-top"); brand = bb(pg, ".sp-brand"); sess = bb(pg, "#sp-session"); tb = bb(pg, ".ln-tb"); rl = bb(pg, ".ln-ruler")
    ok("header-is-its-own-48-px-row", abs(top["height"] - 48) < 1 and tb["y"] >= top["y"] + top["height"] - 1, (top, tb))
    ok("logo-and-session-have-a-clear-gap", sess["x"] - (brand["x"] + brand["width"]) >= 16, (brand, sess))
    ok("logo-and-session-centered-in-the-header", abs((brand["y"] + brand["height"] / 2) - (top["y"] + top["height"] / 2)) <= 1.5 and abs((sess["y"] + sess["height"] / 2) - (top["y"] + top["height"] / 2)) <= 1.5)
    ok("header-has-side-padding", brand["x"] >= 16 - 1)
    ok("toolbar-below-the-header-with-its-own-row", tb["height"] >= 44 and tb["y"] - (top["y"] + top["height"]) >= -1)
    ok("ruler-32-px-with-room-for-the-label", abs(rl["height"] - 32) < 1 and pg.evaluate("(() => { const e = document.querySelector('.ln-ruler .ln-rh'); const r = e.getBoundingClientRect(); return e.scrollWidth <= e.clientWidth + 1 && r.height >= 30; })()"))
    pg.screenshot(path=os.path.join(OUT, "header-default-1440.png"), clip={"x": 0, "y": 0, "width": 1440, "height": 220})
    pg.ctx.close()
    pg = env.sp(Service(), w=390, h=844, reduced=True)
    brand = bb(pg, ".sp-brand"); sess = bb(pg, "#sp-session"); top = bb(pg, ".sp-top")
    ok("narrow-header-no-overlap-no-overflow", sess["x"] >= brand["x"] + brand["width"] + 8 and pg.evaluate("(() => { const t = document.querySelector('.sp-top'); return t.scrollWidth <= t.clientWidth + 1; })()") and top["x"] == 0, (brand, sess))
    pg.screenshot(path=os.path.join(OUT, "header-narrow-390.png"), clip={"x": 0, "y": 0, "width": 390, "height": 260})
    pg.ctx.close()

    # ================================================================ 9. About card
    for theme in ("dark", "light"):
        svc = Service(); pg = env.sp(svc, reduced=True, theme=theme)
        pg.locator("#sp-gear").click(); pg.wait_for_timeout(120)
        ok("settings-menu-has-about-" + theme, "About 2T5 Sync+" in pg.locator(".ln-menu").inner_text())
        pg.locator(".ln-mi", has_text="About 2T5 Sync+").click(); pg.wait_for_timeout(700)
        card = pg.locator(".ab")
        ok("about-card-opens-" + theme, card.count() == 1 and card.locator("h3").inner_text() == "2T5 Sync+" and card.locator(".mk").count() == 1, card.inner_text() if card.count() else "")
        ok("about-version-from-the-running-app-" + theme, re.match(r"^Version \d", card.locator(".ab-ver").inner_text()) is not None, card.locator(".ab-ver").inner_text())
        ok("about-links-" + theme, card.locator(".ab-links a").all_inner_texts() == ["2t5.co", "2T5 Sync+ page", "GitHub"] and card.locator(".ab-links a").nth(1).get_attribute("href") == "https://2t5.co/pages/sync-plus.html", card.locator(".ab-links a").all_inner_texts())
        ok("about-copyright-one-line-" + theme, re.match(r"^© 20\d\d 2T5 Film\. All rights reserved\.$", card.locator(".ab-c").inner_text()) is not None, card.locator(".ab-c").inner_text())
        card.locator("[data-ab-notices]").click(); pg.wait_for_timeout(200)
        ok("about-notices-ffmpeg-and-blackmagic-raw-" + theme, "FFmpeg" in card.locator(".ab-notices").inner_text() and "Blackmagic RAW" in card.locator(".ab-notices").inner_text() and card.locator("[data-ab-notices]").get_attribute("aria-expanded") == "true")
        ok("about-no-by-tagline-no-private-data-" + theme, "by 2T5 Film" not in card.inner_text() and "@" not in card.inner_text())
        ok("about-square-corners-" + theme, pg.evaluate("[...document.querySelectorAll('.ab .btn, .ab-notices, .dlg')].every(e => getComputedStyle(e).borderRadius === '0px')"))
        pg.screenshot(path=os.path.join(OUT, "about-sync-plus-%s.png" % theme))
        card.locator("[data-ab-x]").click(); pg.wait_for_timeout(300)
        ok("about-closes-" + theme, pg.locator(".ab").count() == 0)
        emit(pg, "sync:menu", {"id": "about"}); pg.wait_for_timeout(500)
        ok("shell-menu-about-opens-the-card-" + theme, pg.locator(".ab").count() == 1)
        pg.evaluate("document.querySelector('[data-ab-x]').click()")
        if theme == "dark":
            pg.evaluate("DITAbout.open({app: 'player-plus'})"); pg.wait_for_timeout(500)
            ok("about-player-plus", pg.locator(".ab h3").inner_text() == "2T5 Player+" and pg.locator(".ab-links a").nth(1).get_attribute("href").endswith("/player-plus.html"))
            pg.screenshot(path=os.path.join(OUT, "about-player-plus-dark.png")); pg.evaluate("document.querySelector('[data-ab-x]').click()"); pg.wait_for_timeout(300)
            pg.evaluate("DITAbout.open({app: 'dit-plus'})"); pg.wait_for_timeout(500)
            ok("about-dit-plus", pg.locator(".ab h3").inner_text() == "2T5 DIT+" and pg.locator(".ab-links a").nth(1).get_attribute("href").endswith("/dit-plus.html"))
            pg.screenshot(path=os.path.join(OUT, "about-dit-plus-dark.png"))
        ok("about-no-console-errors-" + theme, not pg.errs, pg.errs)
        pg.ctx.close()

    # ================================================================ 10. the export drawer (the Where section, the order checkbox) still + theme tokens only in the new CSS
    svc = Service(); pg = env.sp(svc, reduced=True, theme="light")
    pg.locator("[data-act=export]").click(); pg.wait_for_timeout(600)
    ok("where-is-save-to-and-one-writes-line", pg.locator("label[for=ex-folder]").inner_text() == "Save to" and pg.locator("[data-writes]").inner_text() == "Writes: Session 1 - Resolve.xml")
    pg.locator(".dw-body").evaluate("e => e.scrollTop = 0"); pg.screenshot(path=os.path.join(OUT, "export-drawer-where-light.png"))
    pg.ctx.close()
    SEL = re.compile(r"\.ln-add|\.ln-gtrk|\.ln-dhint|\.s-nomatch|\.s-notsynced|\.fly|\.ln-mh|\.ln-mc|\.ex-chk|\.ex-wr|\.ln-sect")
    HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
    bad = []
    for f in ("lanes.css", "sync-plus.css"):
        for i, ln in enumerate(open(os.path.join(WT, "ui", f)).read().splitlines(), 1):
            if SEL.search(ln) and HEX.search(ln): bad.append((f, i, ln[:90]))
    for i, ln in enumerate(open(os.path.join(WT, "ui", "about.css")).read().splitlines(), 1):
        if HEX.search(ln): bad.append(("about.css", i, ln[:90]))
    ok("no-hard-coded-hex-in-the-new-css", not bad, bad)
    ok("us-spelling-in-the-new-strings", not re.search(r"colour|behaviour|organis|centre\b", "".join(open(os.path.join(WT, "ui", f)).read() for f in ("about.js", "about.css"))))
finally:
    n = env.browsers
    env.close()
    print("browser instances launched:", n)
sys.exit(C.summary())
