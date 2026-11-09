"""ZOOMED crops (2x device scale) of the multicam group band in 2T5 SYNC+ and the DIT+ Sync tab, dark and light, plus the full lanes shots (via tests/shots_syncplus.py). ONE real server, ONE headless Chromium, temp profile.
usage: DIT_VENDOR_FFMPEG=<worktree>/vendor/ffmpeg ~/.pyenv/versions/3.10.12/bin/python3 -I tests/shots_group_zoom.py [OUT_DIR]      env SP_PORT (2820-2829, default 2827)"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig
from spenv import INIT_COMMON
from spmock import Service, DitService, SHELL_JS

OUT = sys.argv[1] if len(sys.argv) > 1 else __import__("tempfile").gettempdir() + "/dit-sandbox/_tmp/syncplus-shots"
os.makedirs(OUT, exist_ok=True)
PORT = int(os.environ.get("SP_PORT", 2827)); assert 2820 <= PORT <= 2829
made = []


def crop(pg, name, theme):
    r = pg.evaluate("(() => { const g = document.querySelector('.ln-grp'), c = document.querySelector('.ln-gn'), s = document.querySelector('.ln-lane'); const a = g.getBoundingClientRect(), t = c.getBoundingClientRect(), h = s.getBoundingClientRect(); return [a.left, a.top, a.right, a.bottom, t.top, h.left]; })()")
    l, t, rr, b, ct, hl = r
    clip = {"x": max(0, hl - 4), "y": max(0, ct - 26), "width": min(1440 - max(0, hl - 4), rr - hl + 240), "height": b - ct + 26 + 36}
    p = os.path.join(OUT, "syncplus-group-zoom-%s-%s-2x.png" % (name, theme)); pg.screenshot(path=p, clip=clip); made.append(p)


rig = Rig(PORT)
try:
    rig.page(400, 300, "dark")
    for theme in ("dark", "light"):
        svc = Service()
        ctx = rig.browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme=theme, reduced_motion="reduce", device_scale_factor=2)
        pg = ctx.new_page(); pg.add_init_script(INIT_COMMON % theme + SHELL_JS); pg.route("**/api/sp/**", svc.handler)
        pg.goto("http://127.0.0.1:%d/sync-plus.html" % PORT); pg.wait_for_selector(".ln-grp", timeout=20000); pg.wait_for_timeout(700); crop(pg, "sync-plus", theme)
        pg.locator("[data-key='1|A001C001']").hover(); pg.wait_for_timeout(200); crop(pg, "sync-plus-hover", theme); ctx.close()
        dsvc = DitService()
        ctx = rig.browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme=theme, reduced_motion="reduce", device_scale_factor=2)
        pg = ctx.new_page(); pg.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-theme','%s')}catch(e){}" % theme)
        for pat in ("**/api/sync/**", "**/api/collections**", "**/api/names", "**/api/mc/**", "**/api/thumb/**", "**/api/settings"): pg.route(pat, dsvc.dh)
        link = {"state": "connected", "tone": "ok", "text": "Linked. Up to date.", "peer": "Mac mini", "role": "node"}
        pg.route("**/api/repl/link", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(link)))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector("body[data-view]", state="attached", timeout=30000); pg.wait_for_timeout(900)
        pg.locator('.tab[data-v="sync"]').click(); pg.wait_for_selector("[data-sync-tab] .ln-grp", timeout=20000); pg.wait_for_timeout(900); crop(pg, "dit-sync-tab", theme)
        pg.locator(".blk[data-key='1|A001C001']").click(); pg.wait_for_timeout(200); crop(pg, "dit-sync-tab-selected", theme); ctx.close()
finally:
    n = 1 if rig.browser is not None else 0
    rig.close()
    print("browser instances launched: %d" % n)
print("\n".join(made))
