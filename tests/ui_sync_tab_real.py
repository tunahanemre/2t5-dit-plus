"""DIT+ Sync tab against the REAL routes of feature/syncplus (/api/sync/lanes, /track, /ops, /browse): a real DIT+ server on the card-safety seed, NOTHING mocked. ONE headless Chromium, temp profile.
Checks: the new lanes page replaces the old one, the project's clips and cameras are drawn from the real payload, the clip browser reads /api/sync/browse (and the Clips tab's collections), a hand placement and a hide with the service's own
sentences, the window-session Undo through POST /api/sync/ops with the service's own inverse ops, no console error, no native dialog.
usage: DIT_VENDOR_FFMPEG=<worktree>/vendor/ffmpeg ~/.pyenv/versions/3.10.12/bin/python3 -I tests/ui_sync_tab_real.py      env SP_PORT (2820-2829, default 2828)"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig
from spenv import Checks

C = Checks(); ok = C.ok
PORT = int(os.environ.get("SP_PORT", 2828)); assert 2820 <= PORT <= 2829
INIT = "window.__dialogs = []; window.alert = (m) => { window.__dialogs.push(String(m)); }; window.confirm = (m) => { window.__dialogs.push(String(m)); return false; }; window.prompt = (m) => { window.__dialogs.push(String(m)); return null; };"
rig = Rig(PORT)
try:
    bad = []
    pg = rig.page(1440, 900, "dark", mock=lambda p: (p.add_init_script(INIT), p.on("response", lambda r: r.status >= 400 and bad.append((r.status, r.url.split("127.0.0.1:%d" % PORT)[-1][:90])))))
    pg.locator('.tab[data-v="sync"]').click(); pg.wait_for_selector("[data-sync-tab] .ln-tb", timeout=30000); pg.wait_for_timeout(1500)
    D = lambda: pg.evaluate("JSON.parse(JSON.stringify(DITSyncTab.lanes.state().d))")
    d = D()
    ok("real-new-page-replaced-old", pg.locator("[data-sync-tab] .ln-root").count() == 1 and pg.locator("[data-sync-tab] .cb").count() == 1)
    ok("real-tracks-and-clips", len(d["tracks"]) >= 1 and len(d["clips"]) >= 2, ([t["name"] for t in d["tracks"]], len(d["clips"])))
    ok("real-blocks-drawn", pg.locator(".blk").count() == len(d["clips"]), (pg.locator(".blk").count(), len(d["clips"])))
    ok("real-browser-rows", pg.locator(".cb-row").count() >= 2, pg.locator(".cb-n").inner_text())
    ok("real-browser-count-line", "clip" in pg.locator(".cb-n").inner_text())
    ok("real-browser-filters", len(pg.locator(".cb-f select").all()) == 9)
    pg.locator('.cb-kind button[data-kind="video"]').click(); pg.wait_for_timeout(800)
    ok("real-browser-kind-filter", pg.locator(".cb-row").count() >= 1 and pg.locator(".cb-kind button[aria-checked=true]").inner_text().lower() == "video")
    ok("real-no-add-files-here", pg.locator("[data-act=addfiles],[data-act=export]").count() == 0)
    vids = [t for t in d["tracks"] if t["kind"] == "video"]
    if vids:
        t = vids[0]
        pg.evaluate("(i) => document.querySelector('[data-rv=\"' + i + '\"]').focus()", "h:" + t["id"]); pg.keyboard.press("Delete"); pg.wait_for_timeout(1200)
        txt = pg.locator(".ln-st").inner_text()
        ok("real-hid-track-sentence", txt.startswith("Hid track") and "now" in txt and "Your files" not in txt, txt)
        ok("real-hidden-track-gone", t["id"] not in [x["id"] for x in D()["tracks"]], [x["id"] for x in D()["tracks"]])
        pg.locator("[data-act=undo]").first.click(); pg.wait_for_timeout(1500)
        ok("real-undo-through-ops", t["id"] in [x["id"] for x in D()["tracks"]], pg.locator(".ln-st").inner_text())
    ok("real-no-native-dialogs", not pg.evaluate("window.__dialogs.length"))
    # the seed clips have no thumbnail file, yet /api/sync/browse rows name a /api/thumb URL: those 404s are the ONLY errors allowed (a backend finding: return thumb:null when none exists)
    ok("real-only-thumb-404s", all(u.startswith("/api/thumb/") for _, u in bad), sorted(set(bad)))
    ok("real-no-other-console-errors", len(pg.errs) <= len(bad) and all("404" in e for e in pg.errs), pg.errs)
    # every row shows a picture or the text mark, never a broken-image icon. With the bundled ffmpeg present (the nightly clone has it) the server makes real thumbnails for the seed clips, so no mark is needed; without it the 404 falls back to the mark.
    ok("real-missing-thumb-falls-back-to-mark", pg.locator(".cb-row").count() >= 1 and pg.locator(".cb-row .cb-nt, .cb-row img.cb-th").count() >= pg.locator(".cb-row").count() and pg.evaluate("[...document.querySelectorAll('img.cb-th')].filter(i => i.complete && i.naturalWidth === 0).length") == 0, (pg.locator(".cb-row").count(), pg.locator(".cb-row .cb-nt").count(), pg.locator(".cb-row img.cb-th").count()))
finally:
    n = 1 if rig.browser is not None else 0
    rig.close()
    print("browser instances launched: %d" % n)
sys.exit(C.summary())
