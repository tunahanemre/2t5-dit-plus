"""Screenshots of 2T5 SYNC+ and the DIT+ Sync tab: dark and light at 1440 and 390. ONE real server (card-safety seed) and ONE headless Chromium (temp profile) for everything; service and shell are the page-level mocks of tests/spmock.py.
Shots: empty state, lanes (2 cameras + 1 recorder), the drop outline, the No track / No match strips, the export drawer, a clip drawer, the DIT+ Sync tab with the clip browser.
usage: DIT_VENDOR_FFMPEG=<worktree>/vendor/ffmpeg ~/.pyenv/versions/3.10.12/bin/python3 -I tests/shots_syncplus.py [OUT_DIR]      env SP_PORT (2820-2829, default 2826)"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig
from spenv import INIT_COMMON
from spmock import Service, DitService, SHELL_JS, blk

OUT = sys.argv[1] if len(sys.argv) > 1 else __import__("tempfile").gettempdir() + "/dit-sandbox/_tmp/syncplus-shots"
os.makedirs(OUT, exist_ok=True)
PORT = int(os.environ.get("SP_PORT", 2826)); assert 2820 <= PORT <= 2829
INIT_DIT = "window.__dialogs = []; window.__opened = [];"
made = []


def shot(pg, name, theme, w):
    p = os.path.join(OUT, "syncplus-%s-%s-%d.png" % (name, theme, w)); pg.screenshot(path=p); made.append(p)


def sp_page(rig, svc, w, h, theme):
    ctx = rig.browser.new_context(viewport={"width": w, "height": h}, color_scheme=theme, reduced_motion="reduce")
    pg = ctx.new_page(); pg.errs = []; pg.ctx = ctx; pg.svc = svc
    pg.on("console", lambda m: m.type == "error" and pg.errs.append(m.text)); pg.on("pageerror", lambda e: pg.errs.append(str(e)))
    pg.add_init_script(INIT_COMMON % theme + SHELL_JS); pg.route("**/api/sp/**", svc.handler)
    pg.goto("http://127.0.0.1:%d/sync-plus.html" % PORT); pg.wait_for_selector(".ln-tb", timeout=20000); pg.wait_for_timeout(700)
    return pg


def dit_page(rig, svc, w, h, theme):
    def mock(pg):
        pg.add_init_script(INIT_DIT)
        for pat in ("**/api/sync/**", "**/api/collections**", "**/api/names", "**/api/mc/**", "**/api/thumb/**", "**/api/settings"): pg.route(pat, svc.dh)
        link = {"state": "connected", "tone": "ok", "text": "Linked. Up to date.", "peer": "Mac mini", "role": "node"}
        pg.route("**/api/repl/link", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(link)))
    return rig.page(w, h, theme, mock=mock)


rig = Rig(PORT)
try:
    rig.page(400, 300, "dark")                                   # launches the one browser; the page itself is not used
    for theme in ("dark", "light"):
        for w, h in ((1440, 900), (390, 844)):
            pg = sp_page(rig, Service(empty=True), w, h, theme); shot(pg, "empty-state", theme, w); pg.ctx.close()
            svc = Service(); pg = sp_page(rig, svc, w, h, theme); shot(pg, "lanes", theme, w)
            pg.evaluate("""() => { const dt = new DataTransfer(); dt.items.add(new File(['x'], 'a.mov')); window.dispatchEvent(new DragEvent('dragenter', {dataTransfer: dt, bubbles: true})); }""")
            pg.wait_for_timeout(200); shot(pg, "drop-outline", theme, w)
            pg.evaluate("""() => { const dt = new DataTransfer(); dt.items.add(new File(['x'], 'a.mov')); window.dispatchEvent(new DragEvent('dragleave', {dataTransfer: dt, bubbles: true})); }""")
            if w > 600:
                r = pg.locator('[data-lane="video|A cam"]').bounding_box()
                pg.evaluate("(a) => dispatchEvent(new CustomEvent('sp-event', {detail: {name: 'sync:dragover', data: {x: a[0], y: a[1]}}}))", [900, r["y"] + 20]); pg.wait_for_timeout(200); shot(pg, "drop-per-track", theme, w)
                pg.evaluate("dispatchEvent(new CustomEvent('sp-event', {detail: {name: 'sync:dragend', data: {}}}))")
            pg.ctx.close()
            svc = Service()
            for i in range(4): svc.clips.append(blk("D00%d" % i, "video", None, 36300 + i * 10, 20, "not_synced"))
            for i in range(3): svc.clips.append(blk("E00%d" % i, "video", "video|B cam", None, 15, "no_match", reason=["no camera audio", "RAW with no audio decode here", "tied between two groups"][i]))
            pg = sp_page(rig, svc, w, h, theme); shot(pg, "no-track-no-match-strips", theme, w)
            pg.locator("[data-key='1|A001C001']").click(); pg.keyboard.press("Enter"); pg.wait_for_timeout(500); shot(pg, "clip-drawer", theme, w); pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
            pg.locator("[data-key='2|R0001.wav']").dblclick(); pg.wait_for_timeout(500); pg.locator(".dwr [data-chn='0']").scroll_into_view_if_needed(); pg.locator(".dwr .dw-body").evaluate("e => e.scrollTop = e.scrollHeight"); pg.wait_for_timeout(200); shot(pg, "channel-rename-drawer", theme, w); pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
            pg.locator("[data-act=export]").click() if pg.locator("[data-act=export]").count() else pg.evaluate("SYNCPLUS.openExport()")
            pg.wait_for_timeout(600); shot(pg, "export-drawer", theme, w)
            pg.locator("[data-go]").click(); pg.wait_for_timeout(900); shot(pg, "export-running", theme, w)
            pg.wait_for_timeout(1800); shot(pg, "export-result", theme, w); pg.ctx.close()
            svc = DitService(); pg = dit_page(rig, svc, w, h, theme)
            if w > 600: pg.locator('.tab[data-v="sync"]').click()
            else: pg.evaluate("show('lanes')")
            pg.wait_for_selector("[data-sync-tab] .ln-tb", timeout=20000); pg.wait_for_timeout(1000)
            if w <= 600: pg.locator(".cb-tg").first.click(); pg.wait_for_timeout(500)
            shot(pg, "dit-sync-tab-clip-browser", theme, w); pg.context.close()
finally:
    n = 1 if rig.browser is not None else 0
    rig.close()
    print("browser instances launched: %d" % n)
print("\n".join(made)); print(len(made), "screenshots in", OUT)
