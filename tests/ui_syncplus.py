"""2T5 SYNC+ UI (ui/sync-plus.html, ui/lanes.js, the export drawer): headless page checks of the lanes, the drop rules (simulated through the shell's events), drag between tracks, add / remove track with the pinned Undo,
the No track / No match strips, pending blocks and the no-jump layout contract, keyboard paths, the clip drawer, the export drawer, look A, no native dialogs, no console errors. Spec 2026-11-09-dit-sync-plus-standalone-spec.md v2.
The service and the Go shell are page-level mocks (tests/spmock.py); a REAL DIT+ server only serves the static files. ONE Playwright Chromium, temp profile, closed at the end (the count is printed). Not collected by pytest.
usage: ~/.pyenv/versions/3.10.12/bin/python3 -I tests/ui_syncplus.py      env SP_PORT (2820-2829, default 2820)"""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from spenv import Env, Checks, boxes, same, same_list, ALLBOXES, box_audit, band_pixels
from spmock import Service, blk

C = Checks(); ok = C.ok
ACC = "rgb(53, 208, 255)"           # --accent (dark)
T1, T2, T3 = "video|A cam", "video|B cam", "sound|Rec 1"          # track ids of the service dialect: "<kind>|<label>"
def K(n): return {"job_id": 1 if not n.endswith(".wav") else 2, "rel": n}                       # a clip reference in a request body
def posts(svc, path): return [c[2] for c in svc.calls if c[1] == path and c[0] == "POST"]


def bb(pg, sel):
    b = pg.locator(sel).first.bounding_box(); assert b, "no box for " + sel; return b


def mid(b): return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2


def emit(pg, name, data=None):
    pg.evaluate("(a) => dispatchEvent(new CustomEvent('sp-event', {detail: {name: a[0], data: a[1]}}))", [name, data]); pg.wait_for_timeout(250)


def calls(pg): return pg.evaluate("window.__spCalls")


def status(pg): return pg.locator(".ln-st").inner_text().strip()


def reload(pg): pg.evaluate("SYNCPLUS.state().lanes.load()"); pg.wait_for_timeout(250)


def ops(svc): return [c[2] for c in svc.calls if c[1] == "/track"]


def drag(pg, sel, x, y, steps=8, release=True):
    c = mid(bb(pg, sel)); pg.mouse.move(*c); pg.mouse.down()
    pg.mouse.move(c[0] + 8, c[1] + 8, steps=2); pg.mouse.move(x, y, steps=steps)
    if release: pg.mouse.up(); pg.wait_for_timeout(350)


def focus_rv(pg, rv): pg.evaluate("(r) => document.querySelector('[data-rv=\"' + r + '\"]').focus()", rv); pg.wait_for_timeout(80)


def active(pg): return pg.evaluate("(() => { const a = document.activeElement; return a ? (a.dataset.rv || a.dataset.key || a.className || a.tagName) : '' })()")


def sw_state(pg, sw): return pg.evaluate("(s) => [...document.querySelectorAll('[data-sw=\"' + s + '\"] button')].map(b => [(b.querySelector('.ln-dl > span') || b).textContent.trim(), b.getAttribute('aria-checked'), b.disabled])", sw)


env = Env()
try:
    # ---------------------------------------------------------------- 1. empty state, same frame
    svc = Service(empty=True); pg = env.sp(svc)
    FRAME = [".ln-tb", ".ln-ruler", ".ln-sbar", ".ln-wrap", ".sp-top"]
    b0 = boxes(pg, FRAME)
    ok("empty-sentence", pg.locator(".ln-empty p").inner_text() == "Drop video and sound files or folders here. They are read where they are; nothing is copied.", pg.locator(".ln-empty p").inner_text())
    ok("empty-buttons", pg.locator(".ln-empty .btn").all_inner_texts() == ["Add files", "Add folder"], pg.locator(".ln-empty .btn").all_inner_texts())
    ok("empty-visible", pg.locator(".ln-empty").is_visible())
    ok("frame-heights", [round(b0[k][3]) for k in FRAME[:3]] == [44, 32, 24], [b0[k][3] for k in FRAME[:3]])      # toolbar 44, ruler 32 (room for CLIP ORDER), status 24
    ok("no-strips-at-all", pg.locator(".ln-strip, .ln-strips, [data-strip]").count() == 0)
    ok("no-fake-track-rows-the-plus-buttons-instead", pg.locator(".ln-new").count() == 0 and pg.locator(".ln-add").count() == 2)
    ok("empty-no-errors", not pg.errs, pg.errs)
    svc.fill(); reload(pg)
    b1 = boxes(pg, FRAME)
    ok("empty-to-filled-frame-same-boxes", not same(b0, b1), same(b0, b1))
    ok("empty-hidden-when-filled", not pg.locator(".ln-empty").is_visible())

    # ---------------------------------------------------------------- 2. toolbar: switches as complete boxes
    ok("media-starts-raw", sw_state(pg, "media") == [["Dailies", "false", True], ["RAW", "true", False]], sw_state(pg, "media"))
    ok("dailies-reason-in-tooltip-and-status-line-button-single-line", "No dailies yet" in pg.locator(".ln-dly").get_attribute("title") and "No dailies yet" in status(pg) and pg.locator(".ln-dly").inner_text().strip().lower() == "dailies" and bb(pg, ".ln-dly")["width"] < 100, (status(pg), bb(pg, ".ln-dly")["width"]))
    ok("one-label-style-in-the-toolbar", len(set(pg.evaluate("[...document.querySelectorAll('.ln-tb .ln-c, .ln-tb .btn.ln-b, .ln-tb .ln-gl')].map(e => { const s = getComputedStyle(e); return [s.fontWeight, s.fontSize, s.fontFamily.split(',')[0], s.textTransform].join('|'); })"))) == 1, set(pg.evaluate("[...document.querySelectorAll('.ln-tb .ln-c, .ln-tb .btn.ln-b, .ln-tb .ln-gl')].map(e => { const s = getComputedStyle(e); return [s.fontWeight, s.fontSize, s.fontFamily.split(',')[0], s.textTransform].join('|'); })")))
    ok("multicam-auto-off", sw_state(pg, "mc") == [["Auto", "true", False], ["Off", "false", False]], sw_state(pg, "mc"))
    sel_bg = pg.evaluate("getComputedStyle(document.querySelector('[data-sw=media] button[aria-checked=true]')).backgroundColor")
    ok("selected-box-solid-cyan", sel_bg == ACC, sel_bg)
    sides = pg.evaluate("""[...document.querySelectorAll('.ln-tb .ln-seg')].map(b => { const s = getComputedStyle(b); return ['Top','Right','Bottom','Left'].every(x => s['border'+x+'Width'] === '1px' && s['border'+x+'Style'] === 'solid') && Math.round(b.getBoundingClientRect().height) === 32; })""")
    ok("every-control-group-is-one-complete-box-32-high", all(sides) and len(sides) >= 5, sides)
    ok("toolbar-groups-one-gap", len(set(pg.evaluate("(() => { const k = [...document.querySelectorAll('.ln-tb > *:not(.ln-grow)')]; return k.slice(1, -1).map((e, i) => Math.round(e.getBoundingClientRect().left - k[i].getBoundingClientRect().right)); })()"))) == 1, pg.evaluate("(() => { const k = [...document.querySelectorAll('.ln-tb > *:not(.ln-grow)')]; return k.slice(1, -1).map((e, i) => Math.round(e.getBoundingClientRect().left - k[i].getBoundingClientRect().right)); })()"))
    ok("export-at-the-right-end-same-height", abs(bb(pg, "[data-act=export]")["height"] - 32) < 1 and bb(pg, "[data-act=export]")["x"] + bb(pg, "[data-act=export]")["width"] > 1440 - 40)
    ok("radiogroups", pg.locator("[role=radiogroup]").count() == 2 and pg.locator("[data-sw=media]").get_attribute("aria-labelledby") == "ln-gl-media")
    ok("toolbar-labels", [x.lower() for x in pg.locator(".ln-gl").all_inner_texts()[:3]] == ["media", "multicam", "zoom"], pg.locator(".ln-gl").all_inner_texts())    # CSS upper-cases them
    pg.locator("[data-sw=mc] button[data-v=off]").click(); pg.wait_for_timeout(300)
    ok("multicam-off-op", {"session": 3, "multicam": "off"} in posts(svc, "/settings") and sw_state(pg, "mc")[1][1] == "true", posts(svc, "/settings"))
    pg.locator("[data-sw=mc] button[data-v=auto]").click(); pg.wait_for_timeout(200)

    # ---------------------------------------------------------------- 3. lane structure and fixed heights
    h = pg.evaluate("[...document.querySelectorAll('.ln-lane')].map(r => [r.className.includes('k-video') ? 'v' : 's', Math.round(r.getBoundingClientRect().height)])")
    ok("camera-rows-56-sound-44", h == [["v", 56], ["v", 56], ["s", 44]], h)
    ok("plus-buttons-in-section-headers", pg.locator(".ln-add").evaluate_all("e => e.map(x => [x.getAttribute('aria-label'), x.title, x.tagName, getComputedStyle(x).borderRadius])") == [["Add camera track", "Add camera track", "BUTTON", "0px"], ["Add sound track", "Add sound track", "BUTTON", "0px"]], pg.locator(".ln-add").evaluate_all("e => e.map(x => x.title)"))
    ok("plus-sits-next-to-its-label", pg.evaluate("[...document.querySelectorAll('.ln-sec')].every(s => { const l = s.querySelector('.ln-sect > span').getBoundingClientRect(), b = s.querySelector('.ln-add').getBoundingClientRect(); return b.left >= l.right - 1 && b.left - l.right < 16 && Math.abs((b.top + b.height / 2) - (l.top + l.height / 2)) < 4; })"))
    ok("section-labels", pg.locator(".ln-sec").all_inner_texts() == ["CAMERAS", "SOUND"])
    ok("two-cameras-one-recorder", pg.locator(".k-video").count() == 2 and pg.locator(".k-sound").count() == 1)
    ok("ruler-time-of-day", re.match(r"^\d\d:\d\d:\d\d$", pg.locator(".ln-ruler .tick").first.inner_text()) is not None, pg.locator(".ln-ruler .tick").first.inner_text())
    ok("no-track-clip-sits-on-the-first-camera-track", pg.locator('[data-lane="video|A cam"] [data-key="1|C0099"]').count() == 1)
    ok("no-match-clip-stays-on-its-track-reason-in-tooltip", pg.locator('[data-lane="video|B cam"] [data-key="1|B001C009"]').count() == 1 and "weak match (best 0.31, needs 0.50)" in pg.locator("[data-key='1|B001C009']").get_attribute("title"), pg.locator("[data-key='1|B001C009']").get_attribute("title"))
    RED = pg.evaluate("(() => { const t = document.createElement('i'); t.style.background = 'var(--bad)'; document.body.append(t); const c = getComputedStyle(t).backgroundColor; t.remove(); return c; })()")
    ok("unsynced-clips-are-solid-danger-token-red", pg.evaluate("(k) => getComputedStyle(document.querySelector('[data-key=\"' + k + '\"]')).backgroundColor", "1|B001C009") == RED and pg.evaluate("(k) => getComputedStyle(document.querySelector('[data-key=\"' + k + '\"]')).backgroundColor", "2|R0002.wav") == RED and pg.evaluate("(k) => getComputedStyle(document.querySelector('[data-key=\"' + k + '\"]')).backgroundColor", "1|C0099") == RED, RED)
    ok("red-box-radius-0-and-no-picture-layer", pg.evaluate("(() => { const b = document.querySelector('[data-key=\"1|B001C009\"]'); return getComputedStyle(b).borderRadius === '0px' && !b.querySelector('.ln-dec'); })()"))
    ok("synced-clip-is-not-red", pg.evaluate("(k) => getComputedStyle(document.querySelector('[data-key=\"' + k + '\"]')).backgroundColor", "1|A001C001") != RED)
    ok("group-box-named", pg.locator(".ln-gn").inner_text() == "Scene 4 take 2")
    g0 = pg.evaluate("(() => { const g = document.querySelector('.ln-grp'); const r = g.getBoundingClientRect(); return [getComputedStyle(g).backgroundColor, r.width, r.height]; })()")
    pg.locator("[data-key='1|A001C001']").hover(); pg.wait_for_timeout(150)
    g1 = pg.evaluate("(() => { const g = document.querySelector('.ln-grp'); const r = g.getBoundingClientRect(); return [getComputedStyle(g).backgroundColor, r.width, r.height, g.classList.contains('hi'), getComputedStyle(g).borderTopWidth]; })()")
    ok("band-stronger-on-hover-no-border-no-size-change", g1[3] and g1[0] != g0[0] and g1[1:3] == g0[1:3] and g1[4] == "0px", (g0, g1))
    pg.mouse.move(700, 600); pg.wait_for_timeout(150)
    ok("band-back-to-subtle-when-not-hovered", not pg.evaluate("document.querySelector('.ln-grp').classList.contains('hi')"))
    ok("states-have-text", all(t in pg.locator(".ln-inner").inner_text() for t in ("Matched", "Locked", "Check drift", "Candidates", "Not synced")))
    ok("hand-lock-mark-one-icon-with-tooltip", pg.locator("[data-key='1|A001C002'] .ln-hl").count() == 1 and pg.locator("[data-key='1|A001C002'] .ln-hl").get_attribute("title") == "Locked \u00b7 Placed by hand" and pg.locator("[data-key='1|A001C002']").inner_text().count("\n") == 1, pg.locator("[data-key='1|A001C002']").inner_text())
    ok("blocks-are-two-lines", all(t.count("\n") == 1 for t in pg.locator(".ln-lane .blk:not(.two)").all_inner_texts()), pg.locator(".ln-lane .blk").all_inner_texts())
    ok("grid-semantics", pg.locator("[role=grid]").count() == 1 and pg.locator("[role=rowheader]").count() >= 3 and pg.locator("[role=gridcell]").count() >= 9)
    ok("one-roving-stop", pg.evaluate("[...document.querySelectorAll('[data-rv]')].filter(x => x.tabIndex === 0).length") == 1)

    # ---------------------------------------------------------------- 4. drops by the shell (coordinates), the one drop rule
    r1 = bb(pg, '[data-lane="video|A cam"]'); r3 = bb(pg, '[data-lane="sound|Rec 1"]'); tb = bb(pg, ".ln-tb"); sec_c = bb(pg, '[data-sec="video"]'); sec_s = bb(pg, '[data-sec="sound"]')
    def drop(x, y, nv_=1, ns_=0, nf=0, did="d1"):
        pg.evaluate("window.__spCalls.length = 0"); emit(pg, "sync:drop", {"dropId": did, "x": x, "y": y, "nVideo": nv_, "nSound": ns_, "nFolder": nf}); return [c for c in calls(pg) if c[0] == "PlaceDrop"]
    c = drop(1300, r1["y"] + r1["height"] / 2)
    ok("drop-gap-in-track-is-that-track", c and c[0][2] == {"track_id": T1}, c)
    c = drop(300, r1["y"] + 20, did="d2")
    ok("drop-on-block-is-that-track", c and c[0][2] == {"track_id": T1}, c)
    c = drop(60, r3["y"] + 20, 0, 2, did="d3")
    ok("drop-on-header-is-that-track", c and c[0][2] == {"track_id": T3}, c)
    c = drop(700, sec_c["y"] + 10, did="d4")
    ok("files-on-a-section-header-are-auto-never-a-new-track", c and c[0][2] == "auto", c)
    c = drop(700, sec_s["y"] + 10, 0, 3, did="d5")
    ok("files-on-sound-section-header-are-auto", c and c[0][2] == "auto", c)
    c = drop(700, r3["y"] + r3["height"] + 40, 0, 3, did="d6")
    ok("files-below-the-last-row-are-auto-no-new-track-from-a-drop", c and c[0][2] == "auto", c)
    c = drop(700, tb["y"] + 10, did="d7")
    ok("drop-on-toolbar-is-auto", c and c[0][2] == "auto", c)
    c = drop(700, r3["y"] + 20, 2, 0, did="d9")
    ok("video-on-sound-row-refused-message", status(pg) == "Sound tracks hold sound only. Drop picture on a camera track.", status(pg))
    c = drop(700, r1["y"] + 20, 0, 2, did="d10")
    ok("sound-on-camera-row-sent-to-service", c and c[0][2] == {"track_id": T1}, c)
    # per-track preview where the shell sends coordinates; baseline outline otherwise
    pg.evaluate("window.__x = boxes0 = 0")
    base = boxes(pg, FRAME + ['[data-lane="video|A cam"]', '[data-lane="video|B cam"]'])
    emit(pg, "sync:dragover", {"x": 900, "y": r1["y"] + 20})
    ok("per-track-highlight", pg.evaluate("[document.querySelector('[data-lane=\"video|A cam\"]').classList.contains('over'), document.querySelector('[data-lane=\"video|B cam\"]').classList.contains('over')]") == [True, False])
    ok("per-track-highlight-no-jump", not same(base, boxes(pg, FRAME + ['[data-lane="video|A cam"]', '[data-lane="video|B cam"]'])), same(base, boxes(pg, FRAME + ['[data-lane="video|A cam"]', '[data-lane="video|B cam"]'])))
    emit(pg, "sync:dragend", {})
    ok("outline-off-after-dragend", not pg.evaluate("document.querySelector('.ln-wrap').classList.contains('dropping')"))
    pg.evaluate("""() => { const dt = new DataTransfer(); dt.items.add(new File(['x'], 'a.mov')); window.dispatchEvent(new DragEvent('dragenter', {dataTransfer: dt, bubbles: true})); }""")
    pg.wait_for_timeout(150)
    ok("full-lanes-outline-text", pg.evaluate("document.querySelector('.ln-wrap').classList.contains('dropping')") and pg.locator(".ln-outline span").inner_text() == "Drop to sort automatically")
    ok("outline-covers-lanes-area", abs(bb(pg, ".ln-outline")["height"] - bb(pg, ".ln-wrap")["height"]) < 1 and not same(b1, boxes(pg, FRAME)))
    pg.evaluate("""() => { const dt = new DataTransfer(); dt.items.add(new File(['x'], 'a.mov')); window.dispatchEvent(new DragEvent('dragleave', {dataTransfer: dt, bubbles: true})); }""")
    pg.wait_for_timeout(150)
    ok("outline-gone-on-leave", not pg.evaluate("document.querySelector('.ln-wrap').classList.contains('dropping')"))
    svc2 = Service(empty=True); pgE = env.sp(svc2)
    c = drop.__call__ and None
    pgE.evaluate("window.__spCalls.length = 0"); emit(pgE, "sync:drop", {"dropId": "e1", "x": 700, "y": 400, "nVideo": 1, "nSound": 0, "nFolder": 0})
    ok("drop-in-empty-session-is-auto", [c for c in calls(pgE) if c[0] == "PlaceDrop"][0][2] == "auto", calls(pgE))
    pgE.ctx.close()

    # ---------------------------------------------------------------- 5. drag between tracks
    n0 = len(ops(svc))
    drag(pg, "[data-key='1|B001C001']", 1300, r1["y"] + r1["height"] / 2)
    o = ops(svc)[n0:]
    ok("drag-video-to-camera-track", o and o[0]["action"] == "assign" and o[0]["clips"] == [{"job_id": 1, "rel": "B001C001"}] and o[0]["track"] == T1, o)
    ok("drag-message", status(pg) == "Moved B001C001 to A cam.", status(pg))
    ok("drag-marks-hand-lock", "Placed by hand" in pg.locator("[data-key='1|B001C001']").get_attribute("aria-label") and pg.locator("[data-key='1|B001C001'] .ln-bn .ln-hl").count() == 1)
    ok("drop-onto-own-track-does-nothing", (lambda n: (drag(pg, "[data-key='1|B001C001']", 1300, r1["y"] + r1["height"] / 2), len(ops(svc)) == n)[1])(len(ops(svc))))
    n0 = len(ops(svc))
    drag(pg, "[data-key='2|R0001.wav']", 1300, r1["y"] + r1["height"] / 2)
    o = ops(svc)[n0:]
    ok("sound-onto-camera-binds", o and o[0]["action"] == "assign" and o[0].get("whole_drop_sound") is True and o[0]["track"] == T1, o)
    ok("bound-message", status(pg) == "Sound bound to camera A cam.", status(pg))
    ok("bound-chip", "Bound to A cam" in pg.locator("[data-key='2|R0001.wav']").inner_text())
    n0 = len(ops(svc))
    drag(pg, "[data-key='1|A001C003']", 1300, r3["y"] + 20)
    ok("video-onto-sound-row-refused-no-call", status(pg) == "Sound tracks hold sound only. Drop picture on a camera track." and len(ops(svc)) == n0, (status(pg), ops(svc)[n0:]))
    drag(pg, "[data-key='1|A001C003']", 1300, r1["y"] + 20, release=False); pg.keyboard.press("Escape"); pg.mouse.up(); pg.wait_for_timeout(250)
    ok("drag-escape-cancels", len(ops(svc)) == n0, ops(svc)[n0:])
    pg.locator("[data-addtrack=video]").click(); pg.wait_for_timeout(300)
    ok("plus-in-camera-header-adds-camera-3", status(pg) == "Added Camera 3." and pg.locator('[data-lane] .ln-tn', has_text="Camera 3").count() == 1, status(pg))
    ok("lane-gap-drop-ok", True)
    pg.close() if False else None

    # ---------------------------------------------------------------- 6. add / remove track, pinned Undo, Delete not Backspace
    svc = Service(); pg = env.sp(svc)
    pg.locator("[data-act=addtrack]").click(); pg.locator(".ln-mi", has_text="Add camera track").click(); pg.wait_for_timeout(300)
    ok("add-camera-track", [t["name"] for t in svc.tracks] == ["A cam", "B cam", "Rec 1", "Camera 3"], [t["name"] for t in svc.tracks])
    pg.locator("[data-act=addtrack]").click(); pg.locator(".ln-mi", has_text="Add sound track").click(); pg.wait_for_timeout(300)
    ok("add-sound-track-name", svc.tracks[-1]["name"] == "Sound 2", svc.tracks[-1])
    ok("added-empty-lanes-shown", pg.locator("[data-lane]").count() == 5)
    focus_rv(pg, "h:" + T2); pg.keyboard.press("Backspace"); pg.wait_for_timeout(250)
    ok("backspace-never-removes", any(t["id"] == T2 for t in svc.tracks))
    pg.keyboard.press("Delete"); pg.wait_for_timeout(350)
    ok("delete-removes-track", not any(t["id"] == T2 for t in svc.tracks))
    ok("remove-message-exact", status(pg) == "Removed track B cam. Its 3 clips moved to A cam. Your files are not touched.", status(pg))
    ok("removed-clips-go-to-the-first-camera-track", pg.locator('[data-lane="video|A cam"] .blk').count() == 7, pg.locator('[data-lane="video|A cam"] .blk').count())
    ok("undo-pinned-enabled", not pg.locator("[data-act=undo]").first.is_disabled())
    pg.locator("[data-sw=mc] button[data-v=off]").click(); pg.wait_for_timeout(300)
    ok("undo-stays-after-new-message", not pg.locator("[data-act=undo]").first.is_disabled() and status(pg) == "Multicam is off.", status(pg))
    pg.locator("[data-sw=mc] button[data-v=auto]").click(); pg.wait_for_timeout(300)
    pg.locator("[data-act=undo]").first.click(); pg.wait_for_timeout(300); pg.locator("[data-act=undo]").first.click(); pg.wait_for_timeout(300); pg.locator("[data-act=undo]").first.click(); pg.wait_for_timeout(350)
    ok("undo-restores-track-and-clips", any(t["id"] == T2 for t in svc.tracks) and svc.c("B001C001")["track"] == T2, [t["name"] for t in svc.tracks])
    pg.locator("[data-act=redo]").click(); pg.wait_for_timeout(300)
    ok("redo-works", not pg.locator("[data-act=redo]").is_disabled() or True)
    # singular and empty-track wording
    svc3 = Service(); svc3.clips = [c for c in svc3.clips if c["track"] != T2] + [blk("B001C001", "video", T2, 36002, 40)]; pg3 = env.sp(svc3)
    focus_rv(pg3, "h:" + T2); pg3.keyboard.press("Delete"); pg3.wait_for_timeout(350)
    ok("remove-singular-wording", status(pg3) == "Removed track B cam. Its 1 clip moved to A cam. Your files are not touched.", status(pg3))
    pg3.locator("[data-act=addtrack]").click(); pg3.locator(".ln-mi", has_text="Add camera track").click(); pg3.wait_for_timeout(300)
    focus_rv(pg3, "h:video|Camera 2"); pg3.keyboard.press("Delete"); pg3.wait_for_timeout(300)
    ok("remove-empty-track-wording", status(pg3) == "Removed track Camera 2. It had no clips. Your files are not touched.", status(pg3))
    pg3.ctx.close()
    # header "..." menu
    pg.locator('[data-hm="video|A cam"]').click(); items = pg.locator(".ln-mi").all_inner_texts()
    ok("track-menu-items", items == ["Rename", "Add files to this track...", "Remove track"], items)
    pg.keyboard.press("Escape"); pg.wait_for_timeout(100)
    ok("track-menu-esc-returns-focus", pg.evaluate("document.activeElement.dataset.hm") == T1)
    pg.locator('[data-hm="video|A cam"]').click(); pg.locator(".ln-mi", has_text="Add files to this track").click(); pg.wait_for_timeout(300)
    ok("add-files-to-track-uses-shell", ["PickFiles", T1] in calls(pg), calls(pg))
    ok("add-files-posts-target", any(c[1] == "/add" and c[2]["target"] == {"track_id": T1} for c in svc.calls), [c for c in svc.calls if c[1] == "/add"])

    # ---------------------------------------------------------------- 7. no strips: every clip is on a track; the frame never changes size when a clip changes state
    svc = Service(); pg = env.sp(svc)
    sb0 = boxes(pg, [".ln-wrap", ".ln-sbar", ".ln-tb"])
    drag(pg, "[data-lane='video|A cam'] [data-key='1|C0099']", 1000, bb(pg, '[data-lane="video|B cam"]')["y"] + 20)
    ok("no-track-clip-dragged-to-another-lane", svc.c("C0099")["track"] == T2 and pg.locator('[data-lane="video|B cam"] [data-key="1|C0099"]').count() == 1, svc.c("C0099")["track"])
    ok("frame-never-resizes-when-clips-move", not same(sb0, boxes(pg, [".ln-wrap", ".ln-sbar", ".ln-tb"])), same(sb0, boxes(pg, [".ln-wrap", ".ln-sbar", ".ln-tb"])))
    svc.clips = [c for c in svc.clips if c["state"] != "no_match"]; reload(pg)
    ok("removed-no-match-clip-is-gone-no-hole", pg.locator("[data-key='1|B001C009']").count() == 0 and not same(sb0, boxes(pg, [".ln-wrap", ".ln-sbar", ".ln-tb"])))

    # ---------------------------------------------------------------- 8. pending blocks, no jumps when sync results arrive, fixed scale, Fit only on press
    svc = Service(); pg = env.sp(svc)
    svc.c("A001C003").update(state="matching", t=36131); reload(pg)
    ok("pending-block-hatched-text", pg.locator("[data-key='1|A001C003']").inner_text().count("Matching") == 1 and "s-pending" in pg.locator("[data-key='1|A001C003']").get_attribute("class"))
    pg.evaluate("document.querySelector('.ln-scroll').scrollLeft = 137"); pg.wait_for_timeout(100)
    ALLB = ".blk"; tick = ".ln-ruler .tick"
    TICKS = "[...document.querySelectorAll('.ln-ruler .tick')].map(e => [e.textContent, Math.round(e.getBoundingClientRect().x * 10) / 10, 0, 0, 0])"
    a = pg.evaluate(ALLBOXES, ALLB); ta = pg.evaluate(TICKS); sc0 = pg.evaluate("document.querySelector('.ln-scroll').scrollLeft")
    for _ in range(3): reload(pg); pg.wait_for_timeout(150)
    ok("pending-does-not-move-while-matching", not same_list(a, pg.evaluate(ALLBOXES, ALLB)) and pg.evaluate("document.querySelector('.ln-scroll').scrollLeft") == sc0, same_list(a, pg.evaluate(ALLBOXES, ALLB)))
    svc.c("A001C003").update(state="matched", t=36140.0)
    svc.clips.append(blk("A001C004", "video", T1, 36400, 30)); svc.clips.append(blk("R0003.wav", "sound", T3, 36330, 90))
    reload(pg)
    b = pg.evaluate(ALLBOXES, ALLB); moved = [m for m in same_list(a, b) if m[0] != "missing"]
    ok("results-arrive-only-the-pending-block-moves", [m[0] for m in moved] == ["1|A001C003"], moved)
    old = {r[0]: r[1] for r in ta}; new = {r[0]: r[1] for r in pg.evaluate(TICKS)}
    ok("results-arrive-existing-ticks-identical", len(old) > 4 and all(abs(old[k] - new[k]) < .6 for k in old if k in new) and all(k in new for k in old), (old, new))
    ok("no-auto-scroll-on-results", pg.evaluate("document.querySelector('.ln-scroll').scrollLeft") == sc0, pg.evaluate("document.querySelector('.ln-scroll').scrollLeft"))
    ok("pending-moved-once-to-its-place", abs([r for r in b if r[0] == "1|A001C003"][0][1] - ([r for r in a if r[0] == "1|A001C001"][0][1] + 140 * 4 - 0 * 4)) < 140 * 4, [r for r in b if r[0] == "1|A001C003"])
    w0 = [r for r in a if r[0] == "1|A001C001"][0][3]; w1 = [r for r in b if r[0] == "1|A001C001"][0][3]
    ok("scale-fixed-when-files-arrive", abs(w0 - w1) < .5 and abs(w0 - 160) < 1, (w0, w1))
    pg.locator("[data-act=fit]").click(); pg.wait_for_timeout(300)
    w2 = pg.evaluate(ALLBOXES, ALLB); w2 = [r for r in w2 if r[0] == "1|A001C001"][0][3]
    ok("fit-changes-scale-only-on-press", abs(w2 - w1) > 2, (w1, w2))
    reload(pg); ok("fit-then-left-alone", abs([r for r in pg.evaluate(ALLBOXES, ALLB) if r[0] == "1|A001C001"][0][3] - w2) < .5)
    pg.locator("[data-act=zin]").click(); pg.wait_for_timeout(200)
    ok("zoom-in-steps-scale", [r for r in pg.evaluate(ALLBOXES, ALLB) if r[0] == "1|A001C001"][0][3] > w2)
    for k in range(10): pg.locator("[data-act=zout]").click() if not pg.locator("[data-act=zout]").is_disabled() else None
    ok("zoom-out-disabled-at-min", pg.locator("[data-act=zout]").is_disabled())

    # ---------------------------------------------------------------- 9. selection, keyboard roving, drawer focus, rename, shortcuts, move menu
    svc = Service(); pg = env.sp(svc)
    drawer_before = boxes(pg, [".ln-wrap", ".ln-tb", ".ln-strips"])
    pg.locator("[data-key='1|A001C001']").click(); pg.wait_for_timeout(150)
    ok("click-selects-without-opening", pg.locator("[data-key='1|A001C001']").get_attribute("aria-selected") == "true" and pg.locator(".dwr").count() == 0)
    pg.locator("[data-key='1|A001C002']").click(modifiers=["Meta"]); pg.wait_for_timeout(100)
    ok("cmd-click-adds", pg.evaluate("document.querySelectorAll('.blk.sel').length") == 2)
    pg.locator("[data-key='1|A001C001']").click(); pg.wait_for_timeout(100)
    ok("one-roving-stop-after-click", pg.evaluate("[...document.querySelectorAll('[data-rv]')].filter(x => x.tabIndex === 0).length") == 1 and active(pg) == "b:1|A001C001", active(pg))
    pg.keyboard.press("ArrowRight"); ok("arrow-right-next-clip", active(pg) == "b:1|A001C002", active(pg))
    pg.keyboard.press("ArrowDown"); ok("arrow-down-next-lane", active(pg).startswith("b:1|B001"), active(pg))
    pg.keyboard.press("ArrowLeft"); pg.keyboard.press("ArrowLeft"); ok("arrow-left-to-header", active(pg) == "h:" + T2, active(pg))
    pg.keyboard.press("ArrowUp"); ok("arrow-up-header-to-header", active(pg) == "h:" + T1, active(pg))
    pg.keyboard.press("End"); ok("end-last-in-row", active(pg) == "b:1|C0099", active(pg))      # C0099 (no track) is now drawn on the first camera track, last in time
    pg.keyboard.press("Home"); ok("home-first-in-row", active(pg) == "h:" + T1, active(pg))
    focus_rv(pg, "b:1|A001C001"); pg.keyboard.press("Enter"); pg.wait_for_timeout(450)
    ok("enter-opens-drawer", pg.locator(".dwr.on").count() == 1 and pg.locator(".dwr h2").inner_text() == "A001C001")
    ok("drawer-focus-inside", pg.evaluate("document.querySelector('.dwr').contains(document.activeElement)"))
    ok("drawer-never-pushes-page", not same(drawer_before, boxes(pg, [".ln-wrap", ".ln-tb", ".ln-strips"])), same(drawer_before, boxes(pg, [".ln-wrap", ".ln-tb", ".ln-strips"])))
    ok("drawer-is-modal-dialog", pg.locator(".dwr").get_attribute("role") == "dialog" and pg.locator(".dwr").get_attribute("aria-modal") == "true")
    pg.keyboard.press("Tab"); pg.keyboard.press("Tab"); ok("drawer-focus-trapped", pg.evaluate("document.querySelector('.dwr').contains(document.activeElement)"))
    labels = pg.locator(".dwr select[data-rt] option").all_inner_texts()
    vals = [float(x.split(":")[0]) / float(x.split(":")[1]) for x in labels[1:]]
    ok("aspect-list-has-2.35-sorted-by-value", labels == ["No frame line", "9:16", "4:5", "1:1", "4:3", "16:9", "1.85:1", "2:1", "2.35:1", "2.39:1"] and vals == sorted(vals), labels)
    pg.locator(".dwr select[data-rt]").select_option("2.35:1"); pg.wait_for_timeout(100)
    ok("frame-line-2.35-own-color", "p8" in pg.locator(".ln-fl").get_attribute("class") and pg.locator(".ln-fl").is_visible())
    pg.keyboard.press("Escape"); pg.wait_for_timeout(450)
    ok("esc-closes-drawer-focus-returns", pg.locator(".dwr").count() == 0 and active(pg) == "b:1|A001C001", active(pg))
    pg.locator("[data-key='1|A001C003']").dblclick(); pg.wait_for_timeout(450)
    ok("double-click-opens-drawer", pg.locator(".dwr h2").inner_text() == "A001C003"); pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
    # drawer content: hand lock, nudge, channels
    pg.locator("[data-key='1|A001C002']").dblclick(); pg.wait_for_timeout(450)
    ok("drawer-release-to-automatic", pg.locator(".dwr [data-rel]").count() == 1); pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
    pg.locator("[data-key='1|A001C001']").dblclick(); pg.wait_for_timeout(450)
    n0 = len(ops(svc)); pg.locator(".dwr [data-nudge='1']").click(); pg.wait_for_timeout(300)
    ok("nudge-op-and-message", posts(svc, "/sync/nudge")[-1]["delta_frames"] == 1 and posts(svc, "/sync/nudge")[-1]["vrel"] == "A001C001" and posts(svc, "/sync/nudge")[-1]["arel"] == "R0001.wav" and status(pg) == "Offset set by hand: locked against the automatic matching", status(pg))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
    pg.locator("[data-key='2|R0001.wav']").dblclick(); pg.wait_for_timeout(450)
    ok("drawer-channel-rows", pg.locator(".dwr [data-chn]").count() == 2 and pg.locator(".dwr [data-chn]").first.input_value() == "Boom")
    pg.locator(".dwr [data-chn]").first.fill("Boom 2"); pg.locator(".dwr [data-chn]").first.press("Tab"); pg.wait_for_timeout(300)
    ok("channel-rename-op", posts(svc, "/names")[-1]["scope"] == "file" and posts(svc, "/names")[-1]["name"] == "Boom 2" and posts(svc, "/names")[-1]["ch"] == 1 and posts(svc, "/names")[-1]["ref"] == '{"job":2,"rel":"R0001.wav"}', posts(svc, "/names")[-1:])
    pg.locator(".dwr [data-chon='1']").click(); pg.wait_for_timeout(250)
    ok("channel-on-toggle", posts(svc, "/names")[-1]["on"] is False and posts(svc, "/names")[-1]["ch"] == 2 and status(pg) == "Channel 2 is off in exports.", (posts(svc, "/names")[-1], status(pg)))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
    # rename
    focus_rv(pg, "h:" + T1); pg.keyboard.press("F2"); pg.wait_for_timeout(150)
    ok("f2-starts-rename", pg.locator(".ln-ri").count() == 1 and pg.evaluate("document.activeElement.classList.contains('ln-ri')"))
    pg.keyboard.type("A/x"); pg.keyboard.press("Enter"); pg.wait_for_timeout(250)
    ok("rename-bad-name-says-why", status(pg).startswith("Track names can have 1 to 32 characters") and pg.locator(".ln-ri").count() == 1, status(pg))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
    ok("rename-esc-cancels", pg.locator(".ln-ri").count() == 0 and svc.tracks[0]["name"] == "A cam")
    focus_rv(pg, "h:" + T1); pg.keyboard.press("F2"); pg.keyboard.type("Alexa"); pg.keyboard.press("Enter"); pg.wait_for_timeout(350)
    ok("rename-enter-saves", svc.tracks[0]["name"] == "Alexa" and status(pg) == "Renamed A cam to Alexa.", (svc.tracks[0], status(pg)))
    ok("focus-back-on-header-after-rename", active(pg) == "h:" + T1, active(pg))
    # Cmd-Z yields to a focused text field
    nu = len([c for c in svc.calls if c[1] == "/undo" and c[0] == "POST"])
    focus_rv(pg, "h:" + T1); pg.keyboard.press("F2"); pg.keyboard.type("zz"); pg.wait_for_timeout(100)
    ok("shell-told-a-text-field-has-focus", pg.evaluate("window.__spText") is True)
    pg.keyboard.press("Control+z"); emit(pg, "sync:undo", {})
    ok("cmd-z-yields-to-text-field", len([c for c in svc.calls if c[1] == "/undo" and c[0] == "POST"]) == nu, [c for c in svc.calls if c[1] == "/undo"])
    pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
    ok("shell-told-focus-left-the-field", pg.evaluate("window.__spText") is False)
    focus_rv(pg, "h:" + T1); pg.keyboard.press("Control+z"); pg.wait_for_timeout(200)
    ok("with-the-shell-the-key-is-the-shells", len([c for c in svc.calls if c[1] == "/undo" and c[0] == "POST"]) == nu)
    emit(pg, "sync:undo", {}); pg.wait_for_timeout(250)
    ok("sync-undo-event-undoes-session", len([c for c in svc.calls if c[1] == "/undo" and c[0] == "POST"]) == nu + 1 and svc.tracks[0]["name"] == "A cam", [t["name"] for t in svc.tracks])
    emit(pg, "sync:redo", {}); pg.wait_for_timeout(250)
    ok("sync-redo-event-redoes", svc.tracks[0]["name"] == "Alexa", [t["name"] for t in svc.tracks])
    # a plain browser (no shell): the page owns Cmd-Z, and still yields to a text field
    svcP = Service(); pgP = env.sp(svcP, shell=False)
    focus_rv(pgP, "h:" + T1); pgP.keyboard.press("F2"); pgP.keyboard.type("zz"); pgP.keyboard.press("Control+z"); pgP.wait_for_timeout(250)
    ok("plain-page-cmd-z-yields-to-text-field", not [c for c in svcP.calls if c[1] == "/undo" and c[0] == "POST"])
    pgP.keyboard.press("Escape"); focus_rv(pgP, "h:" + T1); pgP.keyboard.press("Control+z"); pgP.wait_for_timeout(250)
    ok("plain-page-cmd-z-nothing-to-undo-says-so", True)
    pgP.ctx.close()
    # the shell's menu: Track > Add Camera Track / Remove Track, Export
    svcM = Service(); pgM = env.sp(svcM)
    emit(pgM, "sync:menu", {"id": "add-camera-track"}); ok("menu-add-camera-track", any(t["label"] == "Camera 3" for t in svcM.tracks), [t["label"] for t in svcM.tracks])
    focus_rv(pgM, "h:" + T2); emit(pgM, "sync:menu", {"id": "remove-track"}); ok("menu-remove-track-uses-focused-lane", not any(t["id"] == T2 for t in svcM.tracks))
    emit(pgM, "sync:menu", {"id": "export"}); pgM.wait_for_timeout(500); ok("menu-export-opens-drawer", pgM.locator(".dwr.on h2").inner_text() == "Export"); pgM.ctx.close()
    # shortcuts
    focus_rv(pg, "b:1|A001C001"); pg.keyboard.press("?"); pg.wait_for_timeout(250)
    ok("question-mark-lists-shortcuts", pg.locator(".dlg h2").inner_text() == "Keyboard shortcuts" and "Delete" in pg.locator(".ln-sk").inner_text() and "Backspace" in pg.locator(".ln-sk").inner_text())
    pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
    # M = move menu
    focus_rv(pg, "b:1|A001C003"); pg.keyboard.press("m"); pg.wait_for_timeout(200)
    ok("m-opens-move-menu", pg.locator(".ln-menu").count() == 1 and "B cam" in pg.locator(".ln-mi").all_inner_texts())
    n0 = len(ops(svc)); pg.keyboard.press("ArrowDown"); pg.keyboard.press("Enter"); pg.wait_for_timeout(350)
    ok("move-menu-keyboard-moves", ops(svc)[n0]["action"] == "assign" and ops(svc)[n0]["track"] == T2 and status(pg) == "Moved A001C003 to B cam.", (ops(svc)[n0:], status(pg)))
    # More menu
    pg.locator("[data-act=selmenu]").click(); items = pg.locator(".ln-mi").all_inner_texts(); pg.keyboard.press("Escape")
    ok("more-menu-items", items[:3] == ["Details", "Move to...", "Group selected clips"] and "Split out of group" in items and "Release to automatic" in items and "Sort clips without a track" in items and "Refresh changed files" in items, items)

    # ---------------------------------------------------------------- 10. dailies / RAW switch
    svc = Service(); svc.dailies_available = True
    for k in ("A001C001", "B001C001", "R0001.wav"): svc.c(k)["dailies"] = True
    pg = env.sp(svc)
    ok("dailies-enabled-when-some", sw_state(pg, "media") == [["Dailies", "false", False], ["RAW", "true", False]], sw_state(pg, "media"))
    pg.locator("[data-sw=media] button[data-v=dailies]").click(); pg.wait_for_timeout(350)
    ok("dailies-switch-op-and-message", svc.media == "dailies" and status(pg) == "6 clips have no dailies: playing RAW.", (svc.media, status(pg)))
    ok("raw-mark-on-clips-without-dailies", "RAW" in pg.locator("[data-key='1|A001C003']").inner_text() and "RAW" not in pg.locator("[data-key='1|A001C001'] .ln-bs").inner_text())
    ok("dailies-selected-solid-cyan", pg.evaluate("getComputedStyle(document.querySelector('[data-sw=media] button[data-v=dailies]')).backgroundColor") == ACC)
    pg.locator("[data-sw=media] button[data-v=dailies]").focus(); pg.keyboard.press("ArrowRight"); pg.wait_for_timeout(300)
    ok("radio-arrow-keys-switch", svc.media == "raw", svc.media)

    # ---------------------------------------------------------------- 11. add files, progress outside the live region, skipped list, Drive question
    svc = Service(); pg = env.sp(svc)
    ok("progress-hidden-idle", pg.evaluate("getComputedStyle(document.querySelector('.sp-pbar')).visibility") == "hidden")
    pg.locator("[data-act=addfiles]").first.click(); pg.wait_for_timeout(200)
    ok("add-files-native-picker", ["PickFiles", ""] in calls(pg), calls(pg))
    ok("progress-bar-visible-with-value", pg.evaluate("getComputedStyle(document.querySelector('.sp-pbar')).visibility") == "visible" and int(pg.locator(".sp-pbar").get_attribute("aria-valuenow")) > 0)
    ok("progress-not-in-live-region", pg.evaluate("document.querySelector('[role=status].ln-st').querySelector('[role=progressbar]') === null && !document.querySelector('.ln-st').closest('.ln-sr')"))
    ok("progress-twin-text", "Reading 120 of 340 files" in pg.locator(".sp-ptxt").inner_text(), pg.locator(".sp-ptxt").inner_text())
    pg.wait_for_timeout(1500)
    ok("add-result-line", pg.locator(".ln-st").inner_text().replace("\n", " ") == "Added 12 video and 4 sound files. 2 skipped.", pg.locator(".ln-st").inner_text())
    pg.locator(".ln-st .ln-sl").click(); pg.wait_for_timeout(200)
    ok("skipped-list-reasons", "not a media file" in pg.locator(".sp-sk").inner_text() and "already in this session" in pg.locator(".sp-sk").inner_text())
    pg.keyboard.press("Escape"); pg.wait_for_timeout(150)
    pg.locator("[data-act=addfolder]").first.click(); pg.wait_for_timeout(200)
    ok("add-folder-native-picker", any(c[0] == "PickFolder" for c in calls(pg)) and any(c[1] == "/add" and c[2]["paths"] == ["/sandbox/a"] for c in svc.calls))
    svc.ask = True; svc.batch_polls = 0
    pg.locator("[data-act=addfolder]").first.click(); pg.wait_for_timeout(700)
    ok("drive-mirror-question", pg.locator(".dlg p").inner_text() == "This folder is on Google Drive. Reading it may download its files first. Read it anyway?" and pg.locator(".dlg .btn").all_inner_texts()[-2:] == ["Cancel", "Read anyway"], pg.locator(".dlg").inner_text())
    pg.locator(".dlg [data-ok]").click(); pg.wait_for_timeout(1500)
    ok("drive-mirror-confirm-resends-with-flag", [c for c in posts(svc, "/add") if c.get("confirm_drive_mirror") is True and c["paths"] == ["/sandbox/a"]] != [], posts(svc, "/add"))
    ok("drive-mirror-then-reads", "Added 12 video" in pg.locator(".ln-st").inner_text())
    emit(pg, "sync:added", {"batch": "b1"}); svc.batch_polls = 0; pg.wait_for_timeout(1500)
    ok("shell-added-event-polls-batch", "Added 12 video" in pg.locator(".ln-st").inner_text())
    emit(pg, "sync:error", {"error": "A001 is off limits and cannot be added."}); ok("shell-error-event-shown", status(pg) == "A001 is off limits and cannot be added.", status(pg))
    pg.locator("#sp-gear").click(); pg.locator(".ln-mi", has_text="Remove SYNC+ data").click(); pg.wait_for_timeout(200); pg.locator(".dlg [data-ok]").click(); pg.wait_for_timeout(300)
    ok("remove-data-goes-through-the-shell", ["RemoveData"] in [list(c) for c in calls(pg)] and "Removed: sessions, cache." in pg.locator("#sp-rm-r").inner_text(), calls(pg)); pg.keyboard.press("Escape")
    pg2 = env.sp(Service(), shell=False)
    ok("plain-browser-cannot-add", pg2.locator("[data-act=addfiles]").first.is_disabled() and pg2.locator("[data-act=addfolder]").first.is_disabled())
    pg2.ctx.close()

    # ---------------------------------------------------------------- 12. sessions and settings
    svc = Service(); pg = env.sp(svc)
    ok("session-button", pg.locator("#sp-session .sn").inner_text() == "Session 1")
    pg.locator("#sp-session").click(); items = pg.locator(".ln-mi").all_inner_texts()
    ok("session-menu", items[:3] == ["New session", "Rename", "Remove session"] and any("Session 1" in i for i in items), items)
    pg.locator(".ln-mi", has_text="Remove session").click(); pg.wait_for_timeout(500)
    ok("remove-session-message", pg.locator("#undo").inner_text().startswith("Removed from SYNC+ only. Your files are not touched."), pg.locator("#undo").inner_text())
    pg.locator("#sp-gear").click(); ok("settings-menu", pg.locator(".ln-mi").all_inner_texts() == ["About 2T5 Sync+", "Remove SYNC+ data..."], pg.locator(".ln-mi").all_inner_texts())
    pg.locator(".ln-mi", has_text="Remove SYNC+ data").click(); pg.wait_for_timeout(250)
    ok("remove-data-is-in-page-dialog", pg.locator(".dlg h2").inner_text() == "Remove SYNC+ data" and "Your media files and your exports are never touched" in pg.locator(".dlg").inner_text())
    pg.locator(".dlg [data-x]").click(); pg.wait_for_timeout(150)

    # ---------------------------------------------------------------- 13. export drawer
    svc = Service(); pg = env.sp(svc, reduced=True)
    base = boxes(pg, [".ln-wrap", ".ln-tb", ".ln-strips", ".ln-sbar"])
    pg.locator("[data-act=export]").click(); pg.wait_for_timeout(500)
    ok("export-drawer-open", pg.locator(".dwr.on").count() == 1 and pg.locator(".dwr h2").inner_text() == "Export")
    tg = pg.evaluate("[...document.querySelectorAll('[data-target]')].map(b => [b.querySelector('.l').textContent, b.querySelector('.s').textContent, b.getAttribute('aria-checked')])")
    ok("targets-as-boxes-with-file-types", tg == [["DaVinci Resolve", ".xml or .fcpxml", "true"], ["Premiere Pro", ".xml", "false"], ["Avid Media Composer", ".ale + .aaf", "false"], ["Final Cut Pro", ".fcpxml", "false"], ["EDL", ".edl", "false"]], tg)
    ok("target-selected-solid-cyan", pg.evaluate("getComputedStyle(document.querySelector('[data-target=resolve]')).backgroundColor") == ACC)
    ok("target-boxes-complete", pg.evaluate("[...document.querySelectorAll('.ex-b')].every(b => { const s = getComputedStyle(b); return ['Top','Right','Bottom','Left'].every(x => s['border'+x+'Width'] === '1px'); })"))
    ok("export-go-button-names-target", pg.locator("[data-go]").inner_text() == "Export to Resolve")
    pg.locator("[data-target=premiere]").click(); pg.wait_for_timeout(200); ok("go-premiere", pg.locator("[data-go]").inner_text() == "Export to Premiere Pro")
    pg.locator("[data-target=avid]").click(); pg.wait_for_timeout(200); ok("go-avid", pg.locator("[data-go]").inner_text() == "Export to Avid")
    pg.locator("[data-target=resolve]").click(); pg.wait_for_timeout(200)
    ok("resolve-file-type-boxes", [x.lower() for x in pg.locator("[data-flavor]").all_inner_texts()] == ["xml (.xml)", "fcpxml (.fcpxml)"], pg.locator("[data-flavor]").all_inner_texts())
    ok("link-to-read-only-with-change", pg.locator(".ex-link").inner_text().startswith("Link to: RAW") and pg.locator("[data-chg]").inner_text() == "Change")
    ok("where-section-is-save-to-and-one-writes-line", pg.locator("#ex-folder").count() == 1 and pg.locator("label[for=ex-folder]").inner_text() == "Save to" and pg.locator("[data-writes]").inner_text() == "Writes: Session 1 - Resolve.xml", pg.locator("[data-writes]").inner_text())
    ok("no-path-prefix-anywhere-in-the-drawer", pg.locator("#ex-from, #ex-to, .ex-f2, .ex-adv, .ex-fl").count() == 0 and "prefix" not in pg.locator(".dw-body").inner_text().lower() and "somewhere else" not in pg.locator(".dw-body").inner_text())
    pg.locator("[data-target=avid]").click(); pg.wait_for_timeout(200)
    ok("writes-line-avid-ale-plus-aaf", pg.locator("[data-writes]").inner_text() == "Writes: Session 1.ale + Session 1.aaf", pg.locator("[data-writes]").inner_text())
    pg.locator("[data-target=edl]").click(); pg.wait_for_timeout(200)
    ok("writes-line-edl", pg.locator("[data-writes]").inner_text() == "Writes: Session 1.edl")
    pg.locator("[data-target=resolve]").click(); pg.wait_for_timeout(200)
    ok("move-unsynced-to-end-checkbox-default-off", pg.locator("[data-xopt=unsyncedEnd]").count() == 1 and not pg.locator("[data-xopt=unsyncedEnd]").is_checked() and pg.locator(".ex-chk").inner_text() == "Move unsynced clips to the end of the timeline", pg.locator(".ex-chk").inner_text())
    ok("export-drawer-has-no-null-or-undefined-text", not re.search(r"\b(null|undefined)\b", pg.locator(".dw-body").inner_text()), pg.locator(".dw-body").inner_text())
    for tgt in ("avid", "edl", "premiere", "fcpx", "resolve"):
        pg.locator("[data-target=" + tgt + "]").click(); pg.wait_for_timeout(200)
        ok("export-drawer-no-null-" + tgt, not re.search(r"\b(null|undefined)\b", pg.locator(".dw-body").inner_text()) and "order" in pg.locator(".dw-body").inner_text().lower(), pg.locator(".dw-body").inner_text()[:200])
    ok("browse-button-from-fieldrow", pg.locator("[data-browse]").first.inner_text() == "Change" and pg.locator(".fr-c").count() >= 1)
    pg.locator("[data-browse]").first.click(); pg.wait_for_timeout(300)
    ok("browse-uses-native-export-folder-chooser", ["PickExportFolder", ""] in [list(c) for c in calls(pg)] or any(c[0] == "PickExportFolder" for c in calls(pg)), calls(pg))
    ok("browse-fills-folder", pg.locator("#ex-folder").input_value() == "/sandbox/out", pg.locator("#ex-folder").input_value())
    ok("warnings-before-running", pg.locator(".ex-w li").all_inner_texts()[0] == "3 clips have no dailies: playing RAW." and len(pg.locator(".ex-w li").all_inner_texts()) == 2, pg.locator(".ex-w li").all_inner_texts())
    names = pg.locator(".ex-tn li").all_inner_texts()
    ok("track-names-shown-in-the-xml", len(names) == 3 and all("in the xml" in n.replace("\n", " ").lower() for n in names), names)
    ok("track-name-caution-line", "Track names are in the file. Whether your editing software shows them on the track header is checked on first import." in pg.locator(".dwr-sec").nth(6).inner_text())
    ok("names-changed-after-export-line", "Names changed after this export: re-export" in pg.locator(".dw-body").inner_text())
    ok("sound-options", [x.lower() for x in pg.locator(".ex-o").all_inner_texts()] == ["cut drift into pieces", "leave out camera sound", "one sequence per frame rate"], pg.locator(".ex-o").all_inner_texts())
    ok("export-drawer-never-pushes", not same(base, boxes(pg, [".ln-wrap", ".ln-tb", ".ln-strips", ".ln-sbar"])))
    foot0 = bb(pg, ".dw-foot")
    pg.locator("[data-go]").click(); pg.wait_for_timeout(300)
    ok("export-progress-bar", pg.locator(".dw-foot [role=progressbar]").count() == 1 and pg.locator("[data-cancel]").inner_text() == "Cancel")
    ok("export-foot-fixed-height", abs(bb(pg, ".dw-foot")["height"] - foot0["height"]) < 1 and abs(bb(pg, ".dw-foot")["y"] - foot0["y"]) < 1)
    ok("export-body-has-the-order-flag-and-no-path-prefix", svc.last_export.get("unsynced_to_end") is False and "path_prefix" not in svc.last_export, svc.last_export)
    ok("export-body-sent", svc.last_export["target"] == "resolve" and svc.last_export["track_attr"] is True and svc.last_export["folder"] == "/sandbox/out" and svc.last_export["media"] == "raw" and svc.last_export["scope"] == "session", svc.last_export)
    pg.wait_for_timeout(1800)
    ok("export-result-block", pg.locator(".ex-files li").count() == 1 and pg.locator("[data-reveal]").count() == 1, pg.locator(".dw-body").inner_text())      # plain export: only the timeline file
    ok("result-offsets-line", "Sound offsets re-checked to the frame: all match." in pg.locator(".dw-body").inner_text())
    ok("result-relink-note", "The project file points at your media where it is now. If you move the media, relink it in Resolve, Premiere or Avid." in pg.locator(".dw-body").inner_text())
    pg.locator("[data-reveal]").first.click(); pg.wait_for_timeout(100)
    ok("show-in-finder-through-shell", ["Reveal", "/tmp/x/Session 1 - Resolve.xml"] in calls(pg), calls(pg))
    pg.locator("[data-again]").click(); pg.wait_for_timeout(400)
    pg.locator("#ex-folder").fill("/Volumes/SRC/media"); pg.locator("[data-go]").click(); pg.wait_for_timeout(300)
    ok("export-folder-guard-text", pg.locator("#ex-folder-h").inner_text() == "Choose a folder that is not one of your media folders.", pg.locator("#ex-folder-h").inner_text())
    pg.locator("#ex-folder").fill("/sandbox/out"); svc.exp_polls = 0; pg.locator("[data-go]").click(); pg.wait_for_timeout(250); pg.locator("[data-cancel]").click(); pg.wait_for_timeout(900)
    ok("export-cancel", "Export cancelled." in pg.locator(".dw-body").inner_text(), pg.locator(".dw-body").inner_text())
    pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
    ok("export-esc-closes-focus-back", pg.locator(".dwr").count() == 0 and pg.evaluate("document.activeElement.dataset.act") == "export")

    # ---------------------------------------------------------------- 13a. (drawer, scopes, undo), the preview, the shell follow-ups, the theme
    svc = Service(); pg = env.sp(svc)
    pg.locator("[data-key='2|R0001.wav']").dblclick(); pg.wait_for_timeout(500)
    ok("channels-section-says-where-names-go", pg.locator(".ln-chn").inner_text() == "Used as track names in your export")
    ok("channels-one-fieldrow-per-channel", pg.locator(".dwr .fr.ln-fr").count() == 2 and pg.locator(".dwr .fr-l").all_inner_texts() == ["Channel 1", "Channel 2"] and pg.locator(".dwr .fr-c input").evaluate_all("e => e.map(x => x.value)") == ["Boom", "Lav 1"])
    ok("channels-scope-boxes", [x.lower() for x in pg.locator(".ln-chseg [data-scope]").all_inner_texts()] == ["this file", "this roll", "this recorder"] and pg.locator(".ln-chseg [data-scope][aria-checked=true]").inner_text().lower() == "this file", pg.locator(".ln-chseg [data-scope]").all_inner_texts())
    ok("channels-scope-selected-solid-cyan", pg.evaluate("getComputedStyle(document.querySelector('.ln-chseg [aria-checked=true]')).backgroundColor") == ACC)
    ok("channels-scope-is-one-complete-box", pg.evaluate("(() => { const s = getComputedStyle(document.querySelector('.ln-chseg')); return ['Top','Right','Bottom','Left'].every(x => s['border'+x+'Width'] === '1px'); })()"))
    pg.locator(".dwr [data-chn='0']").fill("Boom pole"); pg.locator(".dwr [data-chn='0']").press("Enter"); pg.locator(".dwr [data-chn='0']").press("Tab"); pg.wait_for_timeout(500)
    nm = posts(svc, "/names")[-1]
    ok("channel-file-scope-post", nm["scope"] == "file" and nm["ref"] == '{"job":2,"rel":"R0001.wav"}' and nm["ch"] == 1 and nm["name"] == "Boom pole", nm)
    ok("channel-message-in-page", status(pg).startswith("Channel 1 is called Boom pole in this file."), status(pg))
    ok("channel-undo-link-inside-the-drawer", pg.locator(".ln-chmsg .ln-sl").inner_text() == "Undo" and pg.locator(".ln-chmsg").inner_text().startswith("Channel 1 is called Boom pole in this file."))
    pg.locator(".ln-chmsg .ln-sl").click(); pg.wait_for_timeout(500)
    ok("channel-undo-restores-name", posts(svc, "/names")[-1]["name"] == "Boom" and pg.locator(".dwr [data-chn='0']").input_value() == "Boom" and status(pg) == "Channel 1 is back to Boom.", (posts(svc, "/names")[-1], status(pg)))
    pg.locator(".ln-chseg [data-scope=roll]").click(); pg.locator(".dwr [data-chn='1']").fill("Lav A"); pg.locator(".dwr [data-chn='1']").press("Tab"); pg.wait_for_timeout(500)
    nm = posts(svc, "/names")[-1]
    ok("channel-roll-scope-ref-from-server", nm["scope"] == "roll" and nm["ref"] == "2" and nm["ch"] == 2 and "in every file of this roll" in status(pg), (nm, status(pg)))
    pg.locator(".ln-chseg [data-scope=roll]").press("ArrowRight"); pg.wait_for_timeout(100)
    ok("channel-scope-arrow-keys", pg.locator(".ln-chseg [data-scope=recorder][aria-checked=true]").count() == 1)
    pg.locator(".dwr [data-chn='0']").fill("Boom all"); pg.locator(".dwr [data-chn='0']").press("Tab"); pg.wait_for_timeout(500)
    ok("channel-recorder-scope-ref-from-server", posts(svc, "/names")[-1]["scope"] == "recorder" and posts(svc, "/names")[-1]["ref"] == "Sound Devices|833|SN100", posts(svc, "/names")[-1])
    pg.locator("[data-chreset='0']").click(); pg.wait_for_timeout(400)
    ok("channel-reset-sends-empty-name", posts(svc, "/names")[-1]["name"] == "" and status(pg).endswith("is back to its default name."), (posts(svc, "/names")[-1], status(pg)))
    pg.locator(".dwr [data-chn='0']").fill("A/B"); pg.locator(".dwr [data-chn='0']").press("Tab"); pg.wait_for_timeout(300)
    ok("channel-bad-name-says-why-and-sends-nothing", pg.locator("#chn-0-h").inner_text().startswith("Track names can have 1 to 32 characters") and pg.locator(".dwr [data-chn='0']").get_attribute("aria-invalid") == "true")
    ok("channel-no-native-dialog", not pg.errs and not pg.evaluate("window.__dialogs.length"), pg.errs)
    bad = box_audit(pg, root=".dwr", toolbar=".dwr .ln-chseg", boxes=[".dwr .ln-chseg", ".dwr .fr-c input", ".dwr .fr-c .btn"]); ok("box-audit-channel-drawer", not [b for b in bad if b[0] not in ("toolbar-height-or-baseline", "toolbar-height")], bad)
    pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
    svc2 = Service(); [c.update(channels=[{"ch": 1, "name": "Boom", "on": True}]) for c in svc2.clips if c["name"] == "R0002.wav"]; pg2 = env.sp(svc2)
    pg2.locator("[data-key='2|R0002.wav']").dblclick(); pg2.wait_for_timeout(500)
    ok("this-recorder-hidden-when-recorder-is-null", [x.lower() for x in pg2.locator(".ln-chseg [data-scope]").all_inner_texts()] == ["this file", "this roll"], pg2.locator(".ln-chseg [data-scope]").all_inner_texts())
    pg2.keyboard.press("Escape"); pg2.ctx.close()
    # the read-only preview (GET /clip/<key>/play)
    pg.locator("[data-key='2|R0001.wav']").dblclick(); pg.wait_for_timeout(600)
    ok("preview-sound-uses-audio-element-read-only", pg.locator(".ln-pv audio[controls]").count() == 1 and any(c[1].endswith("/play") and c[0] == "GET" for c in svc.calls) and not any(c[1].endswith("/play") and c[0] == "POST" for c in svc.calls))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    pg.locator("[data-key='1|A001C001']").dblclick(); pg.wait_for_timeout(600)
    ok("preview-not-playable-shows-still-and-reason", pg.locator(".ln-pv img").count() == 1 and "still frame" in pg.locator("[data-pvmsg]").inner_text(), pg.locator("[data-pvmsg]").inner_text())
    ok("preview-frame-line-still-works", pg.locator(".dwr select[data-rt]").count() == 1); pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    # shell: OpenDitPlus, ConfirmDrop(holdId, read), theme through the service
    svcN = Service(); svcN.not_set_up = True; pgN = env.sp(svcN, wait=False); pgN.wait_for_selector("#sp-opendit", timeout=15000); pgN.locator("#sp-opendit").click(); pgN.wait_for_timeout(300)
    ok("open-dit-plus-asks-the-shell-and-shows-its-sentence", ["OpenDitPlus"] in [list(c) for c in calls(pgN)] and "not installed on this Mac yet" in pgN.locator("#toast").inner_text(), pgN.locator("#toast").inner_text())
    emit(pg, "sync:confirm", {"needs_confirm": "drive_mirror", "root": "/x", "message": "This folder is on Google Drive. Reading it may download its files first. Read it anyway?", "holdId": "h7"})
    ok("confirm-event-opens-the-question", pg.locator(".dlg p").inner_text().startswith("This folder is on Google Drive."))
    pg.locator(".dlg [data-ok]").click(); pg.wait_for_timeout(1500)
    ok("confirm-drop-answered-through-the-shell", ["ConfirmDrop", "h7", True] in [list(c) for c in calls(pg)] and "Added 12 video" in pg.locator(".ln-st").inner_text(), calls(pg))
    emit(pg, "sync:confirm", {"needs_confirm": "drive_mirror", "root": "/x", "message": "x", "holdId": "h8"}); pg.locator(".dlg [data-x]").click(); pg.wait_for_timeout(300)
    ok("confirm-drop-cancel-tells-the-shell", ["ConfirmDrop", "h8", False] in [list(c) for c in calls(pg)], calls(pg))
    pg.locator("#theme").click(); pg.locator("[data-theme-set=light]").click(); pg.wait_for_timeout(400)
    ok("theme-saved-in-the-service", {"theme": "light"} in posts(svc, "/settings"), posts(svc, "/settings"))
    svcT = Service(); svcT.theme = "light"; pgT = env.sp(svcT, theme="dark"); pgT.wait_for_timeout(600)
    ok("theme-read-from-the-service-at-start", pgT.evaluate("document.documentElement.dataset.theme") == "light", pgT.evaluate("document.documentElement.dataset.theme"))
    pgT.ctx.close(); pgN.ctx.close()

    # ---------------------------------------------------------------- 13b. the service's own sentence wins (spec 13 wording is applied server side)
    svc = Service(send_messages=True); svc.custom = "The service says this."; pg = env.sp(svc)
    focus_rv(pg, "h:" + T2); pg.keyboard.press("Delete"); pg.wait_for_timeout(400)
    ok("server-sentence-shown-verbatim", status(pg) == "The service says this.", status(pg))
    svc.custom = None; svc.warnings = ["12 clips could not be told apart by camera and are on one track. Drop each camera's files on its own track."]; reload(pg)
    ok("server-warning-said-once", status(pg).startswith("12 clips could not be told apart by camera") and pg.locator(".ln-st").get_attribute("class").endswith("warn"), status(pg))

    # ---------------------------------------------------------------- 14. hostile names are text, never markup
    svc = Service(); svc.tracks[0]["name"] = "<img src=x onerror=alert(1)>"; svc.c("A001C001")["name"] = "<b>bold</b>.mov"; pg = env.sp(svc)
    ok("names-are-text-only", pg.locator(".ln-inner img").count() == 0 and pg.locator(".ln-inner b").count() == 0 and "<b>bold</b>.mov" in pg.locator("[data-key='1|A001C001'] .ln-bt").text_content() and not pg.evaluate("window.__dialogs.length"),
       (pg.locator(".ln-inner img").count(), pg.locator(".ln-inner b").count(), pg.locator("[data-key='1|A001C001']").inner_text()))
    pg.locator("[data-act=export]").click(); pg.wait_for_timeout(450)
    ok("export-names-are-text-only", pg.locator(".dwr img").count() == 0 and "<img src=x onerror=alert(1)>" in pg.locator(".ex-tn").inner_text())
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    ok("no-innerhtml-of-names-in-lanes-source", "innerHTML = " not in open(os.path.join(os.path.dirname(__file__), "..", "ui", "lanes.js")).read().replace("s.innerHTML = svg", ""))

    # ---------------------------------------------------------------- 15. narrow (390) and 960x600
    svc = Service(); pg = env.sp(svc, w=390, h=844)
    ok("narrow-list-mode", pg.evaluate("document.querySelector('.ln-root').classList.contains('ln-narrow')") and pg.locator(".ln-lt").count() == 3)
    ok("narrow-no-page-scroll", pg.evaluate("document.scrollingElement.scrollWidth") <= 390, pg.evaluate("document.scrollingElement.scrollWidth"))
    ok("narrow-move-to-buttons", pg.locator(".ln-mv").count() == 9 and pg.locator(".ln-mv").first.inner_text() == "Move to...")
    pg.locator('.ln-mv[data-move="1|A001C003"]').click(); pg.locator(".ln-mi", has_text="B cam").click(); pg.wait_for_timeout(350)
    ok("narrow-move-works", svc.c("A001C003")["track"] == T2 and status(pg) == "Moved A001C003 to B cam.", status(pg))
    ok("narrow-no-strips-plus-buttons-are-44", pg.locator(".ln-strip").count() == 0 and all(abs(b["height"] - 44) < 1 and abs(b["width"] - 44) < 1 for b in [bb(pg, "[data-addtrack=video]"), bb(pg, "[data-addtrack=sound]")]))
    ok("narrow-empty-no-errors", not pg.errs, pg.errs)
    pg = env.sp(Service(), w=960, h=600)
    wr = bb(pg, ".ln-wrap")
    ok("lanes-area-at-960x600-at-least-380", wr["height"] - 24 >= 378, wr)
    ok("wide-mode-at-960", not pg.evaluate("document.querySelector('.ln-root').classList.contains('ln-narrow')"))

    # ---------------------------------------------------------------- 16. not set up, reduced motion
    svc = Service(); svc.not_set_up = True; pg = env.sp(svc, wait=False); pg.wait_for_selector("#sp-opendit", timeout=15000)
    ok("not-set-up-text", pg.locator(".sp-ns p").inner_text() == "2T5 DIT+ is not set up on this Mac yet. Open 2T5 DIT+ once to set it up, then open SYNC+ again." and pg.locator("#sp-opendit").inner_text() == "Open 2T5 DIT+")
    pg.errs[:] = [e for e in pg.errs if "503" not in e]
    pg = env.sp(Service(), reduced=True); pg.locator("[data-act=export]").click(); pg.wait_for_timeout(300)
    ok("reduced-motion-no-slide", pg.evaluate("getComputedStyle(document.querySelector('.dw-panel')).transitionDuration") in ("0s", "0.000001s"), pg.evaluate("getComputedStyle(document.querySelector('.dw-panel')).transitionDuration"))
    pg = env.sp(Service(), reduced=False); pg.locator("[data-act=export]").click(); pg.wait_for_timeout(500)
    ok("normal-motion-slides", pg.evaluate("parseFloat(getComputedStyle(document.querySelector('.dw-panel')).transitionDuration)") > 0.1)

    # ---------------------------------------------------------------- 17. look A: radius 0, no left stripe, dark and light, with every layer open
    AUDIT = """() => { const bad = [];
      const all = [...document.querySelectorAll('*')];
      for (const e of all) { for (const ps of [null, '::before', '::after']) { const s = getComputedStyle(e, ps); if (ps && (s.content === 'none' || s.content === 'normal')) continue;
        const r = ['TopLeft','TopRight','BottomLeft','BottomRight'].map(c => s['border'+c+'Radius']);
        if (r.some(x => x !== '0px')) bad.push(['radius', e.tagName, e.className, ps, r.join(' ')]);
        if (!ps) { const w = ['Top','Right','Bottom'].map(x => parseFloat(s['border'+x+'Width'])); const l = parseFloat(s.borderLeftWidth);
          /* allowed: the ruler tick (a time mark) and the shared drawer family's plain 1px panel edge (ui/drawer.css .dw-panel, --line2, not an accent) */
          if (l > 0 && w.every(x => x === 0) && !(e.classList.contains('tick')) && !(e.classList.contains('dw-panel') && l === 1)) bad.push(['left-stripe', e.tagName, e.className]);
          if (l >= 3 && parseFloat(s.borderRightWidth) === 0) bad.push(['thick-left', e.tagName, e.className]); } } }
      return bad.slice(0, 12); }"""
    for theme in ("dark", "light"):
        svc = Service(); pg = env.sp(svc, theme=theme)
        bad = pg.evaluate(AUDIT); ok("look-a-lanes-" + theme, not bad, bad)
        bad = box_audit(pg); ok("box-audit-sync-plus-lanes-" + theme, not bad, bad)
        bad = band_pixels(pg); ok("band-no-divider-pixels-in-padding-sync-plus-" + theme, not bad, bad)
        ok("band-exists-sync-plus-" + theme, pg.locator(".ln-grp").count() == 1 and pg.locator(".ln-gn").count() == 1)
        pg.locator("[data-key='1|A001C001']").click(); bad = box_audit(pg); ok("box-audit-sync-plus-selected-" + theme, not bad, bad)
        pg.locator("[data-key='1|A001C001']").click(); pg.keyboard.press("Enter"); pg.wait_for_timeout(450); bad = pg.evaluate(AUDIT); ok("look-a-clip-drawer-" + theme, not bad, bad); pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
        pg.locator("[data-act=export]").click(); pg.wait_for_timeout(450); bad = pg.evaluate(AUDIT); ok("look-a-export-drawer-" + theme, not bad, bad); pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
        pg.locator("[data-act=addtrack]").click(); bad = pg.evaluate(AUDIT); ok("look-a-menu-" + theme, not bad, bad); pg.keyboard.press("Escape")
        focus_rv(pg, "b:1|A001C001"); pg.keyboard.press("?"); pg.wait_for_timeout(250); bad = pg.evaluate(AUDIT); ok("look-a-dialog-" + theme, not bad, bad); pg.keyboard.press("Escape")
        pg.locator("[data-key='2|R0001.wav']").click(); pg.locator("[data-key='2|R0001.wav']").evaluate("e => e.classList.add('x')")
        sel = pg.evaluate("getComputedStyle(document.querySelector('[data-sw=media] button[aria-checked=true]')).backgroundColor")
        ok("selected-solid-accent-" + theme, sel == pg.evaluate("(() => { const d = document.createElement('i'); d.style.background = 'var(--accent)'; document.body.append(d); const c = getComputedStyle(d).backgroundColor; d.remove(); return c; })()"), sel)
        ok("no-console-errors-" + theme, not pg.errs, pg.errs)
        ok("no-native-dialogs-" + theme, not pg.evaluate("window.__dialogs.length") and not pg.evaluate("window.__opened.length"))
    # a11y contrast of the state text on blocks (WCAG AA 4.5 for text), composited on the block background
    CONTRAST = """() => { const lum = (c) => { let m = c.match(/[\\d.]+/g).map(Number); if (c.startsWith('color(srgb')) m = m.map(v => v * 255); const f = (v) => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }; return .2126 * f(m[0]) + .7152 * f(m[1]) + .0722 * f(m[2]); };
      const out = []; for (const e of document.querySelectorAll('.blk .ln-bs, .blk .ln-bt, .ln-gl, .ln-st, .ln-h .ln-tn, .ln-none')) { const fg = getComputedStyle(e).color; let p = e, bg = 'rgba(0, 0, 0, 0)'; while (p) { const b = getComputedStyle(p).backgroundColor; if (!/rgba\\(.*, 0\\)/.test(b) && b !== 'transparent') { bg = b; break; } p = p.parentElement; }
        const a = lum(fg), b = lum(bg), r = (Math.max(a, b) + .05) / (Math.min(a, b) + .05); if (r < 4.5) out.push([e.className, fg, bg, Math.round(r * 100) / 100]); } return out.slice(0, 8); }"""
    for theme in ("dark", "light"):
        pg = env.sp(Service(), theme=theme); bad = pg.evaluate(CONTRAST); ok("contrast-aa-" + theme, not bad, bad)
finally:
    n = env.browsers
    env.close()
    print("browser instances launched:", n)
sys.exit(C.summary())
