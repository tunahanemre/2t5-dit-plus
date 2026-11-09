"""DIT+ Sync tab additions (ui/sync-tab.js, ui/clipbrowse.js, the lanes in 'dit' mode): headless page checks. A REAL DIT+ server on the card-safety seed serves the app; the new routes of docs/SYNCPLUS-API.md section 2
(/api/sync/lanes, /track, /ops, /browse) and the Clips tab's /api/collections are page-level mocks (tests/spmock.py DitService) because feature/syncplus has not landed them. ONE Playwright Chromium, temp profile, closed at the end.
Checks: the lanes page replaces the old page only when the route exists, no Add files / Export here, "Hid track" wording, Undo covers this window session (inverse ops replayed through /api/sync/ops), the clip browser (filters,
collections, per-instance state, drag of keys, the keyboard "Add to track..." path, the track name on a clip), no-jump boxes, look A in dark and light, 390 px, no native dialog, no console error.
usage: ~/.pyenv/versions/3.10.12/bin/python3 -I tests/ui_sync_tab.py      env SP_PORT (2820-2829, default 2821)"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig
from spenv import Checks, boxes, same, box_audit, band_pixels
from spmock import DitService, blk

C = Checks(); ok = C.ok
PORT = int(os.environ.get("SP_PORT", 2821)); assert 2820 <= PORT <= 2829
T1, T2, T3 = "video|A cam", "video|B cam", "sound|Rec 1"
INIT = "window.__dialogs = []; window.__opened = []; window.alert = (m) => { window.__dialogs.push(['alert', String(m)]); }; window.confirm = (m) => { window.__dialogs.push(['confirm', String(m)]); return false; }; window.prompt = (m) => { window.__dialogs.push(['prompt', String(m)]); return null; }; window.open = (u) => { window.__opened.push(String(u)); return null; };"


def mock_for(svc):
    def mock(pg):
        pg.svc = svc
        pg.add_init_script(INIT)
        for pat in ("**/api/sync/**", "**/api/collections**", "**/api/names", "**/api/mc/**", "**/api/thumb/**", "**/api/settings"): pg.route(pat, svc.dh)
        link = {"state": "connected", "tone": "ok", "text": "Linked. Up to date.", "peer": "Mac mini"}
        pg.route("**/api/repl/link", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(dict(link, role="node"))))
    return mock


def goto_lanes(pg):
    pg.locator('.tab[data-v="sync"]').click(); pg.wait_for_selector("[data-sync-tab] .ln-tb", timeout=20000); pg.wait_for_timeout(900)


def bb(pg, sel):
    b = pg.locator(sel).first.bounding_box(); assert b, sel; return b


def status(pg): return pg.locator(".ln-st").inner_text().strip()


def track_calls(svc): return [c[2] for c in svc.calls if c[1] == "/sync/track"]


rig = Rig(PORT)
try:
    # ---------------------------------------------------------------- 0. an older server (no /api/sync/lanes): the previous page stays
    pg0 = rig.page(1440, 900, "dark", mock=lambda p: (p.add_init_script(INIT), p.route("**/api/sync/lanes**", lambda r: r.fulfill(status=404, content_type="application/json", body='{"error":"not found"}'))))   # the older server: the route is absent
    pg0.locator('.tab[data-v="sync"]').click(); pg0.wait_for_timeout(1500)
    ok("older-server-keeps-old-lanes-page", pg0.locator("[data-sync-tab]").count() == 0 and pg0.locator("#main").inner_text().strip() != "", pg0.locator("#main").inner_text()[:100])
    ok("older-server-no-js-error", not [e for e in pg0.errs if "pageerror" in e or "TypeError" in e], pg0.errs)

    # ---------------------------------------------------------------- 1. the page
    svc = DitService(); pg = rig.page(1440, 900, "dark", mock=mock_for(svc)); goto_lanes(pg)
    ok("lanes-page-replaces-old", pg.locator("[data-sync-tab]").count() == 1 and pg.locator(".st-wrap .ln-root").count() == 1 and pg.locator(".st-wrap .cb").count() == 1)
    ok("sync-subnav-keeps-lanes-and-match", [x.lower() for x in pg.locator("#phead .subnav button").all_inner_texts()] == ["lanes", "match"], pg.locator("#phead .subnav button").all_inner_texts())
    ok("no-add-files-no-export-in-dit", pg.locator("[data-act=addfiles],[data-act=addfolder],[data-act=export]").count() == 0)
    ok("undo-covers-this-window-session", pg.locator(".ln-uhint").inner_text() == "Undo covers this window session.")
    ok("toolbar-switches", [x.lower() for x in pg.locator("[data-sw] button").all_inner_texts()] == ["dailies", "raw", "auto", "off"], pg.locator("[data-sw] button").all_inner_texts())
    ok("raw-is-default", pg.locator("[data-sw=media] button[aria-checked=true]").inner_text().lower() == "raw")
    ok("toolbar-fits-without-scrolling-at-1440", pg.evaluate("(() => { const t = document.querySelector('.st-wrap .ln-tb'); return t.scrollWidth <= t.clientWidth + 1; })()"), pg.evaluate("(() => { const t = document.querySelector('.st-wrap .ln-tb'); return [t.scrollWidth, t.clientWidth]; })()"))
    ok("lanes-drawn", pg.locator(".ln-lane").count() == 3 and pg.locator(".blk").count() >= 9)
    ok("block-names-not-squeezed-by-the-app-css", pg.evaluate("document.querySelector(\".blk[data-key='1|A001C001'] .ln-bt\").getBoundingClientRect().width") >= 60, pg.evaluate("document.querySelector(\".blk[data-key='1|A001C001'] .ln-bt\").getBoundingClientRect().width"))
    ok("short-names-never-truncated-at-1440", pg.evaluate("[...document.querySelectorAll('.cb-row')].filter(r => r.querySelector('.cb-nm').textContent.length <= 12).every(r => { const n = r.querySelector('.cb-n1'); return n.scrollWidth <= n.clientWidth; })"), pg.evaluate("[...document.querySelectorAll('.cb-row')].map(r => [r.querySelector('.cb-nm').textContent, r.querySelector('.cb-n1').scrollWidth, r.querySelector('.cb-n1').clientWidth])"))
    ok("name-line-has-no-duplicate-track-label", pg.evaluate("[...document.querySelectorAll('.cb-l1')].every(l => !l.querySelector('.cb-tk'))") and pg.locator(".cb-add").first.inner_text() == "+ Track" and pg.locator(".cb-add").first.get_attribute("aria-label").startswith("Add ") and pg.locator(".cb-add").first.get_attribute("title") == "Add to track...")
    ok("tracks-are-project-roster", pg.locator(".ln-lane .ln-tn").all_inner_texts() == ["A cam", "B cam", "Rec 1"], pg.locator(".ln-lane .ln-tn").all_inner_texts())
    fr = bb(pg, ".st-wrap")
    ok("frame-fits-window", fr["y"] + fr["height"] <= 900 + 1 and fr["height"] >= 480, fr)

    # ---------------------------------------------------------------- 2. the clip browser
    ok("browser-rows", pg.locator(".cb-row").count() == 9, pg.locator(".cb-row").count())
    ok("browser-kind-boxes", [x.lower() for x in pg.locator(".cb-kind button").all_inner_texts()] == ["all", "video", "sound"] and pg.locator(".cb-kind button[aria-checked=true]").inner_text().lower() == "all")
    ok("browser-filters-are-the-clips-tab-ones", [x.lower() for x in pg.locator(".cb-f span").all_inner_texts()] == ["day", "camera", "card", "scene", "take", "rating", "label", "flag", "synced"], pg.locator(".cb-f span").all_inner_texts())
    pg.locator(".cb-q").fill("A001C00"); pg.wait_for_timeout(700)
    ok("search-filters-rows", pg.locator(".cb-row").count() == 3 and "3 clips" in pg.locator(".cb-n").inner_text(), (pg.locator(".cb-row").count(), pg.locator(".cb-n").inner_text()))
    pg.locator(".cb-q").fill(""); pg.wait_for_timeout(700)
    pg.locator('.cb-kind button[data-kind="sound"]').click(); pg.wait_for_timeout(500)
    ok("kind-sound-only", pg.locator(".cb-row").count() == 2 and all("wav" in x.lower() for x in pg.locator(".cb-nm").evaluate_all("e => e.map(x => x.textContent)")), pg.locator(".cb-nm").evaluate_all("e => e.map(x => x.textContent)"))
    pg.locator('.cb-kind button[data-kind="all"]').click(); pg.wait_for_timeout(500)
    pg.locator('select[data-f="synced"]').select_option("not_synced"); pg.wait_for_timeout(500)
    ok("synced-filter", pg.locator(".cb-row").count() == 3 and "R0002.wav" in pg.locator(".cb-nm").evaluate_all("e => e.map(x => x.textContent)"), pg.locator(".cb-nm").evaluate_all("e => e.map(x => x.textContent)"))
    pg.locator('select[data-f="synced"]').select_option(""); pg.wait_for_timeout(500)
    cols = pg.locator("select.cb-col option").all_inner_texts()
    ok("collections-listed", cols[:1] == ["All clips"] and "Scene 4 (4)" in cols, cols)
    pg.locator("select.cb-col").select_option("c1"); pg.wait_for_timeout(500)
    ok("collection-narrows", pg.locator(".cb-row").count() == 4); pg.locator("select.cb-col").select_option(""); pg.wait_for_timeout(500)
    ok("row-shows-track-name", "A cam" in pg.locator(".cb-row[data-key='1|A001C001'] .cb-tk").inner_text() and pg.locator(".cb-row[data-key='1|C0099'] .cb-tk").inner_text() == "No track")
    # per-instance state
    pg.locator(".cb-row[data-key='1|A001C001']").click(); pg.wait_for_timeout(100)
    ok("browser-selection-is-its-own", pg.evaluate("DITSyncTab.cb.sel().length") == 1 and pg.evaluate("DITSlate.L.sel.size") == 0 and pg.evaluate("DITSyncTab.lanes.state().sel.size") == 0)
    pg.evaluate("window.__cb2 = DITClipBrowse.create(document.body.appendChild(Object.assign(document.createElement('div'), {style: 'position:fixed;left:-9999px;width:300px;height:300px'})), {api, projectId: () => 1, trackName: () => '', tracks: () => [], onPlace: () => {}, open: true})")
    pg.wait_for_timeout(600)
    ok("second-browser-has-own-state", pg.evaluate("__cb2.sel().length") == 0 and pg.evaluate("DITSyncTab.cb.sel().length") == 1)
    pg.locator("select.cb-col").first.select_option("c1"); pg.wait_for_timeout(300)
    ok("filter-in-one-not-in-other", pg.evaluate("__cb2.state().col") == "" and pg.evaluate("DITSyncTab.cb.state().col") == "c1"); pg.locator("select.cb-col").first.select_option(""); pg.wait_for_timeout(300); pg.evaluate("__cb2.destroy(); __cb2.el.remove()")
    pg.locator(".cb-tg").first.click(); pg.wait_for_timeout(200)
    ok("collapse-fixed-width-40", abs(bb(pg, "#st-cb")["width"] - 40) < 1 and pg.evaluate("localStorage.getItem('dit-cb-open')") == "0", bb(pg, "#st-cb"))
    ok("collapsed-lanes-fill", bb(pg, "#st-ln")["width"] > 1000)
    pg.locator(".cb-tg").first.click(); pg.wait_for_timeout(500)
    ok("expand-back-300", abs(bb(pg, "#st-cb")["width"] - 360) < 1)
    ok("no-console-errors-browser", not pg.errs, pg.errs)

    svcL = DitService(); svcL.clips.append(blk("DW0001C021_251020_132307_a1I7H.mxf", "video", T1, 36300, 20)); pgL = rig.page(1440, 900, "dark", mock=mock_for(svcL)); goto_lanes(pgL)
    ok("long-name-cut-in-the-middle-end-stays", pgL.locator(".cb-row .cb-n2").count() == 1 and pgL.locator(".cb-row .cb-n2").inner_text().endswith(".mxf") and pgL.evaluate("(() => { const r = [...document.querySelectorAll('.cb-row')].find(x => x.querySelector('.cb-n2')); const n = r.querySelector('.cb-nm'); return n.scrollWidth <= n.clientWidth + 1; })()"))
    pgL.context.close()
    # ---------------------------------------------------------------- 3. dragging keys and the keyboard way
    n0 = len(track_calls(svc))
    pg.evaluate("""(a) => { const row = document.querySelector(".cb-row[data-key='1|C0099']"); const lane = document.querySelector('[data-lane="' + a + '"] .ln-t'); const r = lane.getBoundingClientRect(); const dt = new DataTransfer();
      row.dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer: dt}));
      const o = {bubbles: true, cancelable: true, dataTransfer: dt, clientX: 900, clientY: r.top + r.height / 2}; lane.dispatchEvent(new DragEvent('dragover', o)); lane.dispatchEvent(new DragEvent('drop', o)); row.dispatchEvent(new DragEvent('dragend', {bubbles: true, dataTransfer: dt})); }""", T2)
    pg.wait_for_timeout(500)
    tr = track_calls(svc)[n0:]
    ok("drag-from-browser-assigns-by-key", tr and tr[0]["action"] == "assign" and tr[0]["clips"] == [{"job_id": 1, "rel": "C0099"}] and tr[0]["track"] == T2 and "paths" not in tr[0], tr)
    ok("drag-carries-no-path", all("/" not in str(c.get("clips", "")) for c in track_calls(svc)))
    ok("moved-message", status(pg) == "Moved C0099 to B cam.", status(pg))
    pg.wait_for_timeout(600)
    ok("browser-row-now-names-the-track", pg.locator(".cb-row[data-key='1|C0099'] .cb-tk").inner_text() == "B cam", pg.locator(".cb-row[data-key='1|C0099'] .cb-tk").inner_text())
    pg.evaluate("document.querySelector(\".cb-row[data-key='1|A001C003']\").focus()"); pg.keyboard.press("Enter"); pg.wait_for_timeout(250)
    ok("add-to-track-menu-by-keyboard", pg.locator(".ln-menu").count() == 1 and "B cam" in pg.locator(".ln-mi").all_inner_texts(), pg.locator(".ln-mi").all_inner_texts())
    pg.locator(".ln-mi", has_text="B cam").click(); pg.wait_for_timeout(500)
    ok("add-to-track-assigns", pg.svc.c("A001C003")["track"] == T2 and status(pg) == "Moved A001C003 to B cam.", status(pg))

    # ---------------------------------------------------------------- 4. Hid track, window-session Undo (inverse ops through /api/sync/ops)
    svc = DitService(); pg = rig.page(1440, 900, "dark", mock=mock_for(svc)); goto_lanes(pg)
    pg.evaluate("document.querySelector('[data-rv=\"h:video|B cam\"]').focus()"); pg.keyboard.press("Backspace"); pg.wait_for_timeout(200)
    ok("backspace-does-not-hide", any(t["id"] == T2 for t in svc.tracks))
    pg.keyboard.press("Delete"); pg.wait_for_timeout(500)
    ok("hid-track-wording", status(pg) == "Hid track B cam. Its 3 clips now have no track.", status(pg))
    ok("hide-sent-as-remove-action", track_calls(svc)[-1]["action"] == "remove" and track_calls(svc)[-1]["project_id"] > 0)
    ok("undo-enabled-after-hide", not pg.locator("[data-act=undo]").first.is_disabled())
    pg.locator("[data-sw=mc] button[data-v=off]").click(); pg.wait_for_timeout(400)
    ok("undo-still-pinned-after-other-message", not pg.locator("[data-act=undo]").first.is_disabled())
    pg.locator("[data-act=undo]").first.click(); pg.wait_for_timeout(600)
    ops = [c[2] for c in svc.calls if c[1] == "/sync/ops"]
    ok("undo-replays-inverse-ops", ops and ops[0]["ops"] == [{"op": "restore", "snap": 0}] and ops[0]["project_id"] > 0, ops)
    ok("undo-brings-the-track-back", any(t["id"] == T2 for t in svc.tracks) and pg.locator(".ln-lane .ln-tn", has_text="B cam").count() == 1 and status(pg) == "Undone.", status(pg))
    pg.locator("[data-act=redo]").click(); pg.wait_for_timeout(600)
    ok("redo-replays-redo-ops", not any(t["id"] == T2 for t in svc.tracks) and [c[2] for c in svc.calls if c[1] == "/sync/ops"][-1]["ops"] == [{"op": "restore", "snap": 1}])
    ok("multicam-setting-key", {"sync_multicam": False} in [c[2] for c in svc.calls if c[1] == "/settings" and c[0] == "POST"])
    pg.locator(".blk[data-key='1|A001C001']").dblclick(); pg.wait_for_timeout(500)
    labels = pg.locator(".dwr select[data-rt] option").all_inner_texts()
    vals = [float(x.split(":")[0]) / float(x.split(":")[1]) for x in labels[1:]]
    ok("dit-drawer-aspect-list-sorted-with-2.35", labels == ["No frame line", "9:16", "4:5", "1:1", "4:3", "16:9", "1.85:1", "2:1", "2.35:1", "2.39:1"] and vals == sorted(vals), labels)
    pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
    pg.locator(".blk[data-key='2|R0001.wav']").dblclick(); pg.wait_for_timeout(500)
    ok("dit-channels-fieldrows-scope-and-note", pg.locator(".dwr .fr.ln-fr").count() == 2 and [x.lower() for x in pg.locator(".ln-chseg [data-scope]").all_inner_texts()] == ["this file", "this roll", "this recorder"] and pg.locator(".ln-chn").inner_text() == "Used as track names in your export")
    pg.locator(".ln-chseg [data-scope=roll]").click(); pg.locator(".dwr [data-chn='0']").fill("Boom pole"); pg.locator(".dwr [data-chn='0']").press("Tab"); pg.wait_for_timeout(500)
    nm = [c[2] for c in svc.calls if c[1] == "/names"][-1]
    ok("dit-channel-rename-roll-scope", nm["scope"] == "roll" and nm["ref"] == "2" and nm["ch"] == 1 and nm["name"] == "Boom pole", nm)
    ok("dit-channel-message-and-undo", pg.locator(".ln-chmsg").inner_text().startswith("Channel 1 is called Boom pole in every file of this roll.") and pg.locator(".ln-chmsg .ln-sl").count() == 1, pg.locator(".ln-chmsg").inner_text())
    ok("dit-no-preview-route-no-play-call", not [c for c in svc.calls if c[1].endswith("/play")])
    pg.locator(".ln-chmsg .ln-sl").click(); pg.wait_for_timeout(400); ok("dit-channel-undo", [c[2] for c in svc.calls if c[1] == "/names"][-1]["name"] == "Boom")
    pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
    ok("no-console-errors-hide-undo", not pg.errs, pg.errs)

    # ---------------------------------------------------------------- 5. no jumps (boxes) while polling, selecting, filtering, switching tabs
    svc = DitService(); pg = rig.page(1440, 900, "dark", mock=mock_for(svc)); goto_lanes(pg)
    S = [".app>.top", "#tabs", "#phead", ".st-wrap", "#st-cb", "#st-ln", ".ln-tb", ".ln-ruler", ".ln-strip[data-strip=notrack]", ".ln-strip[data-strip=nomatch]", ".ln-sbar", ".cb-q", ".cb-list"]
    a = boxes(pg, S); pg.wait_for_timeout(4800)
    ok("poll-moves-nothing", not same(a, boxes(pg, S)), same(a, boxes(pg, S)))
    pg.locator(".blk[data-key='1|A001C001']").click(); pg.locator(".cb-row[data-key='1|A001C002']").click(); pg.locator("[data-act=selmenu]").click(); pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
    ok("select-moves-nothing", not same(a, boxes(pg, S)), same(a, boxes(pg, S)))
    pg.locator('select[data-f="synced"]').select_option("synced"); pg.wait_for_timeout(500); pg.locator('select[data-f="synced"]').select_option(""); pg.wait_for_timeout(500)
    ok("filter-moves-nothing-around-the-list", not same(a, boxes(pg, S)), same(a, boxes(pg, S)))
    pg.locator('.tab[data-v="library"]').click(); pg.wait_for_timeout(500); pg.locator('.tab[data-v="sync"]').click(); pg.wait_for_selector("[data-sync-tab] .ln-tb"); pg.wait_for_timeout(800)
    ok("tab-round-trip-same-frame", not same(a, boxes(pg, S)), same(a, boxes(pg, S)))
    n = len([c for c in svc.calls if c[1] == "/sync/lanes"]); pg.locator('.tab[data-v="drives"]').click(); pg.wait_for_timeout(5200)
    ok("no-polling-after-leaving", len([c for c in svc.calls if c[1] == "/sync/lanes"]) <= n + 1, (n, len([c for c in svc.calls if c[1] == "/sync/lanes"])))

    # ---------------------------------------------------------------- 6. look A in dark and light, no native dialog
    AUDIT = """() => { const bad = []; for (const e of document.querySelectorAll('.st-wrap *, .dwr *, .ln-menu, .ln-menu *, .dlg *')) { for (const ps of [null, '::before', '::after']) { const s = getComputedStyle(e, ps); if (ps && (s.content === 'none' || s.content === 'normal')) continue;
        const r = ['TopLeft','TopRight','BottomLeft','BottomRight'].map(c => s['border'+c+'Radius']); if (r.some(x => x !== '0px')) bad.push(['radius', e.tagName, e.className, ps]);
        if (!ps) { const w = ['Top','Right','Bottom'].map(x => parseFloat(s['border'+x+'Width'])), l = parseFloat(s.borderLeftWidth); if (l > 0 && w.every(x => x === 0) && !e.classList.contains('tick') && !(e.classList.contains('dw-panel') && l === 1)) bad.push(['left-stripe', e.tagName, e.className]); } } } return bad.slice(0, 10); }"""
    for theme in ("dark", "light"):
        svc = DitService(); pg = rig.page(1440, 900, theme, mock=mock_for(svc)); goto_lanes(pg)
        bad = pg.evaluate(AUDIT); ok("look-a-sync-tab-" + theme, not bad, bad)
        bad = box_audit(pg, align="#st-ln"); ok("box-audit-sync-tab-" + theme, not bad, bad)
        bad = band_pixels(pg); ok("band-no-divider-pixels-in-padding-sync-tab-" + theme, not bad, bad)
        ok("band-exists-sync-tab-" + theme, pg.locator(".ln-grp").count() == 1 and pg.locator(".ln-gn").count() == 1)
        pg.locator(".blk[data-key='1|A001C001']").dblclick(); pg.wait_for_timeout(500); bad = pg.evaluate(AUDIT); ok("look-a-sync-drawer-" + theme, not bad, bad); pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
        pg.locator("[data-act=addtrack]").click(); bad = pg.evaluate(AUDIT); ok("look-a-sync-menu-" + theme, not bad, bad); pg.keyboard.press("Escape")
        ok("no-native-dialogs-" + theme, not pg.evaluate("window.__dialogs.length") and not pg.evaluate("window.__opened.length") and not pg.dialogs, pg.dialogs)
        ok("no-console-errors-" + theme, not pg.errs, pg.errs)
        ok("selected-switch-solid-accent-" + theme, pg.evaluate("getComputedStyle(document.querySelector('.cb-kind button[aria-checked=true]')).backgroundColor") == pg.evaluate("(() => { const d = document.createElement('i'); d.style.background = 'var(--accent)'; document.body.append(d); const c = getComputedStyle(d).backgroundColor; d.remove(); return c; })()"))

    # ---------------------------------------------------------------- 7. phone width
    svc = DitService(); pg = rig.page(390, 844, "dark", mock=mock_for(svc))
    pg.evaluate("show('lanes')"); pg.wait_for_selector("[data-sync-tab] .ln-tb", timeout=20000); pg.wait_for_timeout(900)
    ok("phone-no-horizontal-scroll", pg.evaluate("document.scrollingElement.scrollWidth") <= 390, pg.evaluate("document.scrollingElement.scrollWidth"))
    ok("phone-browser-starts-collapsed", pg.evaluate("document.querySelector('#st-cb').classList.contains('cb-closed')"))
    ok("phone-lanes-as-list", pg.evaluate("document.querySelector('.ln-root').classList.contains('ln-narrow')") and pg.locator(".ln-mv").count() >= 5)
    ok("phone-no-errors", not [e for e in pg.errs if "pageerror" in e], pg.errs)
finally:
    n = rig.browser is not None
    rig.close()
    print("browser instances launched: %d" % (1 if n else 0))
sys.exit(C.summary())
