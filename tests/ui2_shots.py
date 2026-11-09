"""Screenshots of every UI2 shell change, dark + light, 1440 and phone 390 (ONE headless Chromium, temp profile; not collected by pytest).
Names: <area>-<state>-<theme>-<width>.png. usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui2_shots.py SHOT_DIR     env UI_PORT (default 2700)
/api/fs/browse is mocked on the page until feature/ui2-api is merged."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig

PORT = int(os.environ.get("UI_PORT", "2700"))
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
link = {"state": "connected", "tone": "ok", "text": "Linked. Up to date.", "peer": "Mac mini"}
TREE = {"": {"path": "", "parent": None, "dirs": [], "volumes": [{"name": "STUDIO-SYS-01", "path": "/Volumes/STUDIO-SYS-01"}, {"name": "4TEX02", "path": "/Volumes/4TEX02"}]},
        "/Volumes/STUDIO-SYS-01": {"path": "/Volumes/STUDIO-SYS-01", "parent": "", "volumes": [], "dirs": [{"name": "EXPORTS", "path": "/Volumes/STUDIO-SYS-01/EXPORTS"}, {"name": "REPORTS", "path": "/Volumes/STUDIO-SYS-01/REPORTS"}, {"name": "DAILIES", "path": "/Volumes/STUDIO-SYS-01/DAILIES"}]},
        "/Volumes/STUDIO-SYS-01/EXPORTS": {"path": "/Volumes/STUDIO-SYS-01/EXPORTS", "parent": "/Volumes/STUDIO-SYS-01", "volumes": [], "dirs": [{"name": "2026-11-AVSYNC", "path": "/Volumes/STUDIO-SYS-01/EXPORTS/2026-11-AVSYNC"}]}}


def mock(pg):
    def h(route):
        route.fulfill(status=200, content_type="application/json", body=json.dumps(dict(link, role="node")))
    pg.route("**/api/repl/link", h); pg.route("**/api/node/link", h)
    def fs(route):
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(route.request.url).query).get("path", [""])[0]
        route.fulfill(status=200, content_type="application/json", body=json.dumps(TREE.get(q, TREE[""])))
    pg.route("**/api/fs/browse*", fs)
    pg.add_init_script("try{localStorage.setItem('dit-fs-mode','page')}catch(e){}")


rig = Rig(PORT)
n = 0


def shot(pg, area, state, theme, w, full=False):
    global n
    pg.screenshot(path=os.path.join(OUT, "%s-%s-%s-%d.png" % (area, state, theme, w)), full_page=full); n += 1


def go(pg, tab, wait=1100):
    pg.evaluate("show('%s')" % tab); pg.wait_for_timeout(wait)


try:
    for theme in ("dark", "light"):
        pg = rig.page(1440, 900, theme, mock=mock)
        for tab, area in (("offload", "offload"), ("library", "clips"), ("dailies", "dailies"), ("lanes", "sync-lanes"), ("match", "sync-match"), ("drives", "drives"), ("reports", "reports"),
                          ("calc", "calculator"), ("setup", "settings-setup"), ("alerts", "settings-alerts"), ("group", "settings-group"), ("agents", "settings-agents"), ("system", "settings-system")):
            go(pg, tab); shot(pg, area, "page", theme, 1440)
        go(pg, "setup", 1600); shot(pg, "settings-setup", "full", theme, 1440, True)
        # header, link states
        go(pg, "offload"); pg.screenshot(path=os.path.join(OUT, "header-link-both-%s-1440.png" % theme), clip={"x": 0, "y": 0, "width": 1440, "height": 64}); n += 1
        link.update(state="away", tone="bad", text="x")
        pg.wait_for_function("document.querySelector('#stat').classList.contains('bad')", timeout=15000) if False else None
        for _ in range(40):
            if pg.evaluate("document.querySelector('#stat').classList.contains('bad')"): break
            pg.wait_for_timeout(250)
        pg.wait_for_timeout(9000)      # the alert is raised after 8 s away
        pg.screenshot(path=os.path.join(OUT, "header-link-away-%s-1440.png" % theme), clip={"x": 0, "y": 0, "width": 1440, "height": 64}); n += 1
        shot(pg, "offload", "other-mac-away-no-banner", theme, 1440)
        pg.click("#alerts-btn"); pg.wait_for_timeout(600); shot(pg, "alerts-drawer", "link-alert", theme, 1440); pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
        go(pg, "alerts"); shot(pg, "settings-alerts", "link-alert", theme, 1440)
        pg.click('#stat'); pg.wait_for_timeout(300); shot(pg, "header-link-details", "away", theme, 1440); pg.keyboard.press("Escape")
        link.update(state="paused", tone="bad", text="The other Mac is on a different version (protocol/schema): sync is paused, both keep working")
        pg.wait_for_timeout(3500); pg.screenshot(path=os.path.join(OUT, "header-link-paused-%s-1440.png" % theme), clip={"x": 0, "y": 0, "width": 1440, "height": 64}); n += 1
        link.update(state="connected", tone="ok", text="Linked. Up to date.")
        pg.wait_for_timeout(3500)
        # groups
        go(pg, "offload", 1500); pg.click('h2.sec:has-text("Earlier offloads") .cl-t'); pg.wait_for_timeout(300); shot(pg, "offload", "group-collapsed", theme, 1440)
        pg.click('h2.sec:has-text("Earlier offloads") .cl-t'); pg.wait_for_timeout(300); shot(pg, "offload", "earlier-offloads-aligned", theme, 1440)
        # field row + folder browser inside the export dialog
        go(pg, "library", 1500); pg.click("#lexport"); pg.wait_for_selector("#x-folder", timeout=15000); pg.wait_for_timeout(500)
        pg.evaluate("document.querySelector('#x-folder').scrollIntoView({block:'center'})"); pg.wait_for_timeout(300); shot(pg, "export-dialog", "folder-fieldrow", theme, 1440)
        pg.click('[data-browse="x-folder"]'); pg.wait_for_selector(".fb-list .fb-i", timeout=8000); pg.wait_for_timeout(300); shot(pg, "folder-browser", "drives", theme, 1440)
        pg.click('.fb-i:has-text("STUDIO-SYS-01")'); pg.wait_for_timeout(500); pg.click('.fb-i:has-text("EXPORTS")'); pg.wait_for_timeout(500); shot(pg, "folder-browser", "inside-folder", theme, 1440)
        pg.click("[data-fb-ok]"); pg.wait_for_timeout(400); shot(pg, "export-dialog", "folder-chosen", theme, 1440)
        pg.keyboard.press("Escape"); pg.keyboard.press("Escape")
        # dailies dialog LUT row
        go(pg, "dailies"); pg.click("[data-px-open]"); pg.wait_for_selector(".px-lutrow", timeout=15000); pg.wait_for_timeout(600)
        pg.evaluate("document.querySelector('.px-lutset').scrollIntoView({block:'center'})"); pg.wait_for_timeout(300); shot(pg, "dailies-dialog", "lut-on", theme, 1440)      # the Review dailies preset starts with the LUT on
        pg.click("[data-pxlut]"); pg.wait_for_timeout(500); pg.evaluate("document.querySelector('.px-lutset').scrollIntoView({block:'center'})"); shot(pg, "dailies-dialog", "lut-off", theme, 1440)
        pg.keyboard.press("Escape")
        # 13 inch
        p13 = rig.page(1280, 720, theme, mock=mock); shot(p13, "rail", "fits-13-inch-no-scroll", theme, 1280); p13.context.close()
        pg.context.close()
        # phone
        ph = rig.page(390, 844, theme, mock=mock)
        shot(ph, "offload", "page", theme, 390)
        ph.click("#tab-more"); ph.wait_for_timeout(350); shot(ph, "phone-bar", "more-sheet", theme, 390); ph.keyboard.press("Escape")
        for tab, area in (("library", "clips"), ("dailies", "dailies"), ("lanes", "sync-lanes"), ("drives", "drives"), ("reports", "reports"), ("setup", "settings-setup"), ("alerts", "settings-alerts"), ("group", "settings-group"), ("agents", "settings-agents"), ("system", "settings-system")):
            go(ph, tab); shot(ph, area, "page", theme, 390)
        go(ph, "offload", 1500); ph.click('h2.sec:has-text("Earlier offloads") .cl-t'); ph.wait_for_timeout(300); shot(ph, "offload", "group-collapsed", theme, 390)
        ph.click('h2.sec:has-text("Earlier offloads") .cl-t')
        ph.context.close()
finally:
    rig.close()
print("shots", n, "browser_instances 1")
