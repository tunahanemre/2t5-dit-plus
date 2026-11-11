"""Width measurement of every tab at 1280/1440/1920/2560 (ONE headless Chromium, temp profile). Prints, per tab and width: the #main box, the union of what is drawn in it
(content left/right, as a share of the window), and the width of each direct child of #main. Not collected by pytest.
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/wide_measure.py [SHOT_DIR]      env UI_PORT"""
import json, os, socket, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig
os.environ.setdefault("DIT_CLASSIC_SCROLLBARS", "1")
with socket.socket() as k:
    k.bind(("127.0.0.1", 0)); PORT = int(os.environ.get("UI_PORT") or k.getsockname()[1])
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
VIEWS = ["offload", "project", "library", "dailies", "sync", "drives", "reports", "calc", "settings"]
JS = """() => { const m = document.getElementById('main'); const mr = m.getBoundingClientRect();
 let l = 1e9, r = 0; const kids = [];
 for (const c of m.children) { const b = c.getBoundingClientRect(); if (!b.width || !b.height) continue; kids.push([c.tagName.toLowerCase() + (c.id ? '#' + c.id : '') + (c.className && typeof c.className === 'string' ? '.' + c.className.split(' ')[0] : ''), Math.round(b.left), Math.round(b.width)]);
   l = Math.min(l, b.left); r = Math.max(r, b.right); }
 return {vw: document.documentElement.clientWidth, main: [Math.round(mr.left), Math.round(mr.width)], pad: [getComputedStyle(m).paddingLeft, getComputedStyle(m).paddingRight], cl: Math.round(l), cr: Math.round(r), kids: kids.slice(0, 8), sw: document.documentElement.scrollWidth}; }"""


def mock(pg):
    link = {"state": "connected", "tone": "ok", "text": "Linked. Up to date.", "peer": "Mac mini", "role": "node"}
    pg.route("**/api/repl/link", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(link)))
    pg.route("**/api/node/link", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(link)))
    pg.route("**/api/node/macs", lambda r: r.fulfill(status=200, content_type="application/json", body='{"macs": []}'))


rig = Rig(PORT)
try:
    for w in (1280, 1440, 1920, 2560):
        pg = rig.page(w, 1000, "dark", mock=mock)
        for v in VIEWS:
            pg.click('.tab[data-v="%s"]' % v); pg.wait_for_timeout(1200)
            d = pg.evaluate(JS)
            used = (d["cr"] - d["cl"]) / d["vw"] * 100
            print("%4d %-9s main=%s pad=%s content=%d..%d (%.0f%% of vw) sw=%d" % (w, v, d["main"], d["pad"], d["cl"], d["cr"], used, d["sw"]))
            if os.environ.get("KIDS"):
                for kd in d["kids"]:
                    print("        ", kd)
            if shots and w == 1920 and v in ("offload", "library"):
                pg.screenshot(path=os.path.join(shots, "%s-%d.png" % (v, w)))
        pg.context.close()
    print("browser instances: 1")
finally:
    rig.close()
