"""NO JUMPS. Headless page check, ONE Chromium, temp profile, closed at the end; not collected by pytest.
Measures element boxes before and after state changes (polls, hover, tab switches, link state flips, drawer open, scroll, More sheet) and fails when a box that should
stay put moved or resized. Every UI2 component goes in here. Also checks the aligned rows (Earlier offloads, field + button row, the dialog LUT row).
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_no_jumps.py [SHOT_DIR]      env UI_PORT (default 2700)"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig

PORT = int(os.environ.get("UI_PORT", "2700"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
T = {}


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


BOXES = """(sels) => Object.fromEntries(sels.map(s => { const e = document.querySelector(s); if (!e) return [s, null]; const r = e.getBoundingClientRect();
  return [s, [Math.round(r.x*10)/10, Math.round(r.y*10)/10, Math.round(r.width*10)/10, Math.round(r.height*10)/10]]; }))"""
SHELL = [".app>.top", "#brand", "#stat", "#alerts-btn", "#theme", "#tabs", "#proj"]


def boxes(pg, sels):
    return pg.evaluate(BOXES, sels)


def same(a, b, tol=0.6):
    bad = []
    for k in a:
        x, y = a[k], b.get(k)
        if x is None and y is None:
            continue
        if x is None or y is None or any(abs(p - q) > tol for p, q in zip(x, y)):
            bad.append((k, x, y))
    return bad


link = {"state": "connected", "tone": "ok", "text": "Linked. Up to date.", "peer": "Mac mini"}


def mock(pg):
    pg.on("response", lambda r: r.status >= 400 and print("  http", r.status, r.url))
    def h(route):
        route.fulfill(status=200, content_type="application/json", body=json.dumps(dict(link, role="node")))
    pg.route("**/api/repl/link", h); pg.route("**/api/node/link", h)
    pg.route("**/api/node/macs", lambda r: r.fulfill(status=200, content_type="application/json", body='{"macs": []}'))      # an empty team list: the header falls back to ONE icon read from the link text; the per-Mac icons are tested in ui_macs.py


rig = Rig(PORT)
try:
    pg = rig.page(1440, 900, "dark", mock=mock)
    # 1. the shell never moves while pages change
    base = boxes(pg, SHELL)
    for v in ("library", "dailies", "sync", "drives", "reports", "calc", "settings", "offload"):
        pg.click('.tab[data-v="%s"]' % v); pg.wait_for_timeout(500)
        bad = same(base, boxes(pg, SHELL))
        ok("shell-still-on-" + v, not bad, bad)
    # 2. a poll or two changes nothing on the Offload page
    pg.wait_for_timeout(1500)
    S1 = [".app>.top", "#tabs", "main", "#cards-h", "#grid", "#hid-line", "#recent"]
    a = boxes(pg, S1); pg.wait_for_timeout(4200); ok("offload-poll-no-move", not same(a, boxes(pg, S1)), same(a, boxes(pg, S1)))
    # 3. the link icon: green -> red -> green, same size, no banner, nothing moves, an alert appears and resolves
    st = lambda: pg.evaluate("document.querySelector('#stat').className+'|'+document.querySelector('#stat button[data-mac]').getAttribute('aria-label')      /* the icons are buttons now (ui/macs.js); with a plain link answer there is one icon that carries the label */")
    ok("link-green", "ok" in st().split("|")[0].split() and "Both Macs connected" in st(), st())
    pg.screenshot(path=os.path.join(shots, "link-both-dark-1440.png")) if shots else None
    a = boxes(pg, SHELL + ["main", "#cards-h"])
    link.update(state="away", tone="bad", text="The other Mac is not reachable.")
    pg.wait_for_function if False else None
    for _ in range(40):
        if "bad" in st().split("|")[0].split(): break
        pg.wait_for_timeout(250)
    ok("link-red", "bad" in st().split("|")[0].split() and "not connected" in st(), st())
    ok("link-no-banner", pg.evaluate("!document.querySelector('#linkbar,.linkbar')") and pg.evaluate("document.querySelector('#stat').innerText.trim()===''"))
    ok("link-flip-no-move", not same(a, boxes(pg, SHELL + ["main", "#cards-h"])), same(a, boxes(pg, SHELL + ["main", "#cards-h"])))
    for _ in range(50):
        if pg.evaluate("(window.DITAlerts&&DITAlerts.virtual().length)||0"): break
        pg.wait_for_timeout(250)
    ok("link-alert-raised", pg.evaluate("DITAlerts.virtual().length") == 1 and "away" in pg.evaluate("DITAlerts.virtual()[0].text"), pg.evaluate("JSON.stringify(DITAlerts.virtual())"))
    pg.screenshot(path=os.path.join(shots, "link-away-dark-1440.png")) if shots else None
    a = boxes(pg, SHELL + ["main"])
    pg.click("#alerts-btn"); pg.wait_for_timeout(500)
    ok("alert-drawer-has-link", "Other Mac away" in pg.inner_text(".al-body") and pg.query_selector('.al-body [data-al="linkdetails"]') is not None)
    pg.screenshot(path=os.path.join(shots, "alert-link-away-dark-1440.png")) if shots else None
    pg.keyboard.press("Escape"); pg.wait_for_timeout(500)
    ok("drawer-no-move", not same(a, boxes(pg, SHELL + ["main"])), same(a, boxes(pg, SHELL + ["main"])))
    link.update(state="connected", tone="ok", text="Linked. Up to date.")
    for _ in range(50):
        if "ok" in st().split("|")[0].split(): break
        pg.wait_for_timeout(250)
    ok("link-back-green", "ok" in st().split("|")[0].split(), st())
    ok("link-alert-resolved", pg.evaluate("DITAlerts.virtual().length") == 0)
    # paused: different versions
    link.update(state="not_syncing", tone="bad", text="The other Mac is on a different version (protocol/schema): sync is paused, both keep working")
    for _ in range(40):
        if "different versions" in st(): break
        pg.wait_for_timeout(250)
    ok("link-paused-label", "Sync paused: different versions" in st(), st())
    link.update(state="connected", tone="ok", text="Linked. Up to date.")
    # 4. sticky header: still at y=0 after the page scrolls, content moves under it
    pg.click('.tab[data-v="settings"]'); pg.wait_for_timeout(900)
    pg.evaluate("window.scrollTo(0, 400)"); pg.wait_for_timeout(300)
    ok("header-sticky", abs(boxes(pg, [".app>.top"])[".app>.top"][1]) < 0.6 and pg.evaluate("window.scrollY") > 100, boxes(pg, [".app>.top"]))
    ok("rail-sticky", abs(boxes(pg, ["#tabs"])["#tabs"][1] - 60) < 1.5, boxes(pg, ["#tabs"]))
    pg.evaluate("window.scrollTo(0, 0)")
    # 4b. the tab row: every tab a COMPLETE box (4 borders), one height, the selected one solid accent with a dark label, a gap under the row, no open bottom
    for pagev in ("setup", "lanes"):
        pg.evaluate("show('%s')" % pagev); pg.wait_for_timeout(700)
        tr = pg.evaluate("""(()=>{const bs=[...document.querySelectorAll('#phead .subnav button')];const cs=bs.map(b=>getComputedStyle(b));const sel=bs.findIndex(b=>b.getAttribute('aria-current')==='page');
          const acc=getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();const m=document.querySelector('main').getBoundingClientRect().top,r=document.querySelector('#phead .subnav').getBoundingClientRect().bottom;
          return {n:bs.length,full:cs.every(c=>['Top','Right','Bottom','Left'].every(s=>parseFloat(c['border'+s+'Width'])>=1)),h:[...new Set(bs.map(b=>Math.round(b.getBoundingClientRect().height)))],sel:sel,selBg:sel>=0?cs[sel].backgroundColor:'',
          up:cs.every(c=>c.textTransform==='uppercase'&&parseInt(c.fontWeight)>=700),rad:cs.every(c=>c.borderTopLeftRadius==='0px'),gap:m-r}})()""")
        ok("tabrow-complete-boxes-" + pagev, tr["n"] >= 2 and tr["full"] and len(tr["h"]) == 1 and tr["up"] and tr["rad"] and tr["sel"] >= 0 and tr["gap"] >= 8, tr)
        if shots:
            pg.screenshot(path=os.path.join(shots, "tabrow-%s-dark-1440.png" % pagev), clip={"x": 96, "y": 60, "width": 700, "height": 70})
    # 5. rail fits a 13-inch window (1280x720) with no scroll
    p13 = rig.page(1280, 720, "dark", mock=mock)
    ok("rail-fits-13in", p13.evaluate("(()=>{const t=document.getElementById('tabs');return t.scrollHeight<=t.clientHeight+1})()"))
    p13.context.close()
    # 6. Earlier offloads: every cell is on the Report button's center line
    pg.click('.tab[data-v="offload"]'); pg.wait_for_timeout(1500)
    rows = pg.evaluate("""[...document.querySelectorAll('table.off tr:not(.hd)')].filter(r=>r.querySelector('[data-a=jobreport]')).map(r=>{const b=r.querySelector('[data-a=jobreport]').getBoundingClientRect();const bc=b.top+b.height/2;
      return [...r.cells].slice(0,6).map(c=>{const g=document.createRange();g.selectNodeContents(c);const q=g.getBoundingClientRect();return Math.abs((q.top+q.height/2)-bc)})})""")
    ok("earlier-rows-centered", rows and all(max(r) < 1.6 for r in rows), rows[:2])
    pg.screenshot(path=os.path.join(shots, "earlier-offloads-dark-1440.png")) if shots else None
    # 7. collapse / expand is the viewer's own action: it remembers, the header and rail do not move
    a = boxes(pg, SHELL)
    pg.click('h2.sec:has-text("Earlier offloads") .cl-t'); pg.wait_for_timeout(300)
    ok("collapse-hides", not pg.is_visible("#recent table"))
    ok("collapse-shell-still", not same(a, boxes(pg, SHELL)))
    pg.screenshot(path=os.path.join(shots, "group-collapsed-dark-1440.png")) if shots else None
    pg.reload(); pg.wait_for_selector("body[data-view]", state="attached"); pg.wait_for_timeout(1500)
    ok("collapse-remembered", not pg.is_visible("#recent table") and pg.get_attribute('h2.sec:has-text("Earlier offloads") .cl-t', "aria-expanded") == "false")
    pg.click('h2.sec:has-text("Earlier offloads") .cl-t'); pg.wait_for_timeout(300)
    ok("expand-shows", pg.is_visible("#recent table"))
    # 8. field + button row: same height and top, hint 8 px under (export dialog needs the folder field)
    pg.evaluate("document.body.insertAdjacentHTML('beforeend','<div id=frt style=\"position:fixed;left:140px;top:120px;width:640px;background:var(--surface);padding:12px;z-index:5\">'+DITFieldRow.html({id:'frt-i',label:'Folder (remembered)',value:'/Volumes/X/Out',browse:true,buttons:[{label:'Add'}],hint:'The folder must already exist.'})+'</div>')")
    f = pg.evaluate("""(()=>{const i=document.querySelector('#frt-i').getBoundingClientRect(),bs=[...document.querySelectorAll('#frt .fr-c .btn')].map(b=>b.getBoundingClientRect()),h=document.querySelector('#frt .fr-h').getBoundingClientRect();
      return {ih:i.height,it:i.top,bs:bs.map(b=>[b.height,b.top]),gap:h.top-i.bottom}})()""")
    ok("fieldrow-same-height-top", all(abs(b[0] - f["ih"]) < .6 and abs(b[1] - f["it"]) < .6 for b in f["bs"]), f)
    ok("fieldrow-hint-8px", 7.5 <= f["gap"] <= 12.5, f)
    pg.screenshot(path=os.path.join(shots, "fieldrow-dark-1440.png")) if shots else None
    pg.evaluate("document.getElementById('frt').remove()")
    # 9. the proxies dialog LUT row: toggle and select on one line, same height; hint under; turning the LUT on moves nothing
    pg.click('.tab[data-v="dailies"]'); pg.wait_for_timeout(800)
    pg.click("[data-px-open]"); pg.wait_for_selector(".px-lutrow", timeout=15000); pg.wait_for_timeout(500)
    l0 = pg.evaluate("""(()=>{const r=document.querySelector('.px-lutrow'),b=r.querySelector('[data-pxlut]').getBoundingClientRect(),s=r.querySelector('select').getBoundingClientRect(),h=r.querySelector('.px-luth').getBoundingClientRect();return {bt:b.top,bh:b.height,st:s.top,sh:s.height,ht:h.top,hb:b.bottom,rect:JSON.stringify(r.getBoundingClientRect())}})()""")
    ok("lut-toggle-select-aligned", abs(l0["bt"] - l0["st"]) < .6 and abs(l0["bh"] - l0["sh"]) < .6, l0)
    ok("lut-hint-under", 7.5 <= l0["ht"] - l0["hb"] <= 12.5, l0)
    pg.screenshot(path=os.path.join(shots, "dialog-lut-row-dark-1440.png")) if shots else None
    pg.click("[data-pxlut]"); pg.wait_for_timeout(500)
    l1 = pg.evaluate("""(()=>{const r=document.querySelector('.px-lutrow');return JSON.stringify(r.getBoundingClientRect())})()""")
    ok("lut-toggle-no-move", l1 == l0["rect"] or abs(json.loads(l1)["height"] - json.loads(l0["rect"])["height"]) < 1.5, (l1, l0["rect"]))
    # dialog: only the x stays while the dialog scrolls
    pg.evaluate("document.querySelector('.dlg-bg').scrollTo(0,300)"); pg.wait_for_timeout(300)
    xb = pg.evaluate("JSON.stringify(document.querySelector('.dlg [data-dlg-x]').getBoundingClientRect())")
    tb = pg.evaluate("JSON.stringify(document.querySelector('.dlg>header h2').getBoundingClientRect())")
    ok("dialog-x-pinned-title-scrolls", json.loads(xb)["top"] < 70 and json.loads(tb)["bottom"] < 0, (xb, tb))
    pg.keyboard.press("Escape")
    ok("no-console-errors", not [e for e in pg.errs if "404" not in e], pg.errs[:3]);     # the seed clips have no media: their preview frame is a 404 by design ok("no-native-dialog", not pg.dialogs)
    # 10. phone: five slots, labels on one line, the More sheet floats, nothing moves
    ph = rig.page(390, 844, "dark", mock=mock)
    slots = ph.evaluate("[...document.querySelectorAll('#tabs .tab')].filter(t=>t.offsetParent).map(t=>{const r=t.getBoundingClientRect(),l=t.querySelector('.tl').getBoundingClientRect();return [t.querySelector('.tl').textContent,Math.round(r.height),Math.round(l.height),t.scrollWidth<=t.clientWidth+1]})")
    ok("phone-five-slots", len(slots) == 5 and [s[0] for s in slots] == ["Offload", "Clips", "Dailies", "Sync", "More"], slots)
    ok("phone-labels-one-line-no-clip", all(s[1] == 58 and s[2] < 16 and s[3] for s in slots), slots)
    a = boxes(ph, SHELL + ["main"])
    ph.click("#tab-more"); ph.wait_for_timeout(400)
    ok("phone-sheet-open", ph.is_visible("#msheet") and len(ph.query_selector_all("#msheet .ms-i")) == 4)
    ok("phone-sheet-no-move", not same(a, boxes(ph, SHELL + ["main"])), same(a, boxes(ph, SHELL + ["main"])))
    ph.screenshot(path=os.path.join(shots, "phone-more-sheet-dark-390.png")) if shots else None
    ph.click('#msheet [data-go="settings"]'); ph.wait_for_timeout(800)
    ok("phone-more-selected", ph.get_attribute("#tab-more", "aria-selected") == "true" and not ph.is_visible("#msheet"))
    ok("phone-no-hscroll", ph.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
    ok("phone-no-errors", not ph.errs, ph.errs[:3])
finally:
    rig.close()
fails = [k for k, v in T.items() if not v]
print(json.dumps({"ok": not fails, "checks": len(T), "failed": fails, "browser_instances": 1}, indent=1))
print("scratch (to delete):", rig.root, rig.vols)
sys.exit(1 if fails else 0)
