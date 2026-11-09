"""ONE POPUP SIZE. Opens every popup the page can open at 390, 768 and 1440 wide and FAILS if any two differ
by even a pixel (width or height), in dark and light. Short dialogs keep the size; long content scrolls inside it. Takes a screenshot of each and builds a contact sheet per theme and width.
Docked side panels (.dw-panel, .fm-panel, the clip drawer .drw) are not popups and are not measured.
Headless, ONE Chromium with a temp profile, closed at the end; not collected by pytest. The server is real (tests/ui2_rig.py). Popups whose opener does not exist in the checked-out build are skipped.
usage: python3 tests/ui_popups.py OUT_DIR PREFIX      (PREFIX is "after" for this branch, "before" when run from a checkout of the base commit)      env UI_PORT (default 2900)"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig

PORT = int(os.environ.get("UI_PORT", "2900"))
out = sys.argv[1] if len(sys.argv) > 1 else None
prefix = sys.argv[2] if len(sys.argv) > 2 else "after"
if out:
    os.makedirs(out, exist_ok=True)
T = {}


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


LONG = "".join("<p>Paragraph %d. Long content scrolls inside the popup; the size of the popup never follows it. The quick brown fox jumps over the lazy dog.</p>" % i for i in range(40))
OPENERS = [
    ("nudge", "NUDGE"),                    # first: a key press in an earlier popup would make it wait (the nudge never shows over recent input)
    ("short", "KIT.dialog({title:'A short question', html:'<p>Are you sure?</p><div class=\"dlg-foot\"><button type=\"button\" class=\"btn\" data-dlg-x2>Cancel</button><button type=\"button\" class=\"btn pri\">OK</button></div>'})"),
    ("long-wide", "KIT.dialog({title:'A long, wide dialog', wide:true, html:%s})" % json.dumps(LONG)),
    ("about", "DITBrand.about()"),
    ("export", "DITExport.open({})"),
    ("destination-folders", "DITRules.wizard()"),
    ("nle-export", "DITSync.nle()"),
    ("choose-folder", "(()=>{try{localStorage.setItem('dit-fs-mode','page')}catch(e){}const i=document.createElement('input');i.id='tmp-ch';document.body.appendChild(i);DITFieldRow.choose(i)})()"),
    ("drive-prompt", "(()=>{const r=document.createElement('div');r.id='dv-scrim-test';r.className='dv-scrim';r.innerHTML='<div class=\"dv\" role=\"alertdialog\"><div class=\"dv-top\"><span class=\"dv-count\">New drive</span></div><h2 class=\"dv-name\">SANDBOX SSD</h2><p>What is this drive for?</p><button class=\"btn pri\">Copy this card</button></div>';document.body.appendChild(r)})()"),
    ("mac", "MAC"),
]
SEL = ".dv, .dlg"


def boxes_of(pg):
    return pg.evaluate("(()=>{const e=[...document.querySelectorAll('.dv,.dlg')].filter(x=>x.getClientRects().length).pop();if(!e)return null;const r=e.getBoundingClientRect();return[r.x,r.y,r.width,r.height]})()")


def close(pg):
    pg.evaluate("document.getElementById('dv-scrim-test')&&document.getElementById('dv-scrim-test').remove();document.getElementById('tmp-ch')&&document.getElementById('tmp-ch').remove()")
    for _ in range(4):
        if not pg.evaluate("!!document.querySelector('.dlg-bg')"):
            break
        pg.keyboard.press("Escape"); pg.wait_for_timeout(150)
    pg.evaluate("document.querySelectorAll('.dlg-bg').forEach(e=>e.remove())")


def mock_mac(pg):
    now = time.time()
    me = {"id": "u1", "self": True, "name": "Edit Suite", "computer_name": "Edit Suite", "state": "self", "code": None, "version": "2.0.0", "protocol": 5, "custom": False, "pending_for": []}
    pe = {"id": "u2", "self": False, "name": "DIT Cart", "computer_name": "DIT Cart", "state": "connected", "code": "ok", "away_s": 0, "cause": None, "note": None, "last_seen": now, "url": "http://100.64.0.2:2560", "version": "2.0.0", "protocol": 5, "sync_state": "synced", "synced_at": now, "rows_waiting": 0}
    link = {"role": "node", "state": "synced", "tone": "ok", "text": "Synced with DIT Cart (3 s ago)", "peer": "DIT Cart"}
    j = lambda b: (lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(b)))
    pg.route("**/api/repl/link", j(link)); pg.route("**/api/node/link", j(link)); pg.route("**/api/node/macs", j({"macs": [me, pe]}))
    pg.route(lambda u: "/api/node/mac?" in u, j({"mac": pe, "tailscale": {"state": "running", "installed": True, "message": "", "device": {"host": "dit-cart", "dns": "dit-cart.tailnet-example.ts.net", "ipv4": "100.64.0.2", "ipv6": "fd7a::2", "online": True, "last_seen": now, "os": "macOS", "direct": True, "relay": None, "latency_ms": None}},
                                                  "dit": {"port": 2560, "version": "2.0.0", "sync_version": 5}, "sync": {"state": "synced", "last_sync": now, "rows_waiting": 0, "files_waiting": 0}}))


def open_one(pg, name, js, rig):
    if name == "nudge":
        rig.call("POST", "/settings", {"nudge_on": True, "sponsors_live": True, "nudge_state": {"days": ["2026-01-01", "2026-01-02", "2026-01-03"], "shown": 0, "snooze": 0}})
        pg.evaluate("document.hasFocus=()=>true;poll()"); pg.wait_for_timeout(3500)
        for _ in range(6):
            try: pg.evaluate("DITNudge.check()")
            except Exception: return False
            pg.wait_for_timeout(900)
            if pg.query_selector(".dlg.nd"): return True
            rig.call("POST", "/settings", {"nudge_state": {"days": ["2026-01-01", "2026-01-02", "2026-01-03"], "shown": 0, "snooze": 0}}); pg.evaluate("poll()")
        return False
    if name == "mac":
        if not pg.evaluate("typeof DITMacs!=='undefined'"): return False
        pg.evaluate("DITMacs.open(DITMacs.items()[1].id)"); pg.wait_for_timeout(700)
        return bool(pg.query_selector(".dlg.mx"))
    if pg.evaluate("(()=>{try{return !!(%s)}catch(e){return true}})()" % {"about": "window.DITBrand", "export": "window.DITExport", "destination-folders": "window.DITRules", "nle-export": "window.DITSync"}.get(name, "true")) is False:
        return False
    try:
        pg.evaluate("(async()=>{%s})().catch(()=>0)" % js)
    except Exception as e:
        print("  (could not open %s: %s)" % (name, str(e)[:80])); return False
    pg.wait_for_timeout(800)
    return bool(pg.query_selector(SEL)) and bool(boxes_of(pg))


rig = Rig(PORT)
try:
    sheets = {}
    for theme in ("dark", "light"):
        for (w, h) in ((390, 844), (768, 1024), (1440, 900)):
            pg = rig.page(w, h, theme, mock=mock_mac)
            seen = {}
            for name, js in OPENERS:
                try:
                    opened = open_one(pg, name, js, rig)
                except Exception as e:
                    print("  (%s: %s)" % (name, str(e)[:100])); opened = False
                if not opened:
                    close(pg); continue
                b = boxes_of(pg)
                seen[name] = b
                if out:
                    os.makedirs(os.path.join(out, "_raw"), exist_ok=True)
                    p = os.path.join(out, "_raw", "%s-%s-%d-%s.png" % (prefix, theme, w, name)); pg.screenshot(path=p)
                    sheets.setdefault((theme, w), []).append((name, p))
                close(pg)
            sizes = {(round(b[2], 2), round(b[3], 2)) for b in seen.values()}
            print("  %s %d: %d popups, sizes %s" % (theme, w, len(seen), sorted(sizes)))
            ok("popups-opened-%s-%d" % (theme, w), len(seen) >= 6, sorted(seen))
            ok("nudge-opened-%s-%d" % (theme, w), "nudge" in seen)
            ok("one-size-%s-%d" % (theme, w), len(sizes) == 1, {k: v[2:] for k, v in seen.items()})
            exp_w = min(640, w - 32); exp_h = min(560, h - 32)
            ok("token-size-%s-%d" % (theme, w), sizes == {(exp_w, exp_h)}, (sizes, exp_w, exp_h))
            ok("gutter-%s-%d" % (theme, w), all(b[0] >= 15.9 and b[0] + b[2] <= w - 15.9 and b[1] >= 15.9 for b in seen.values()), seen)
            pg.context.close()
    if out:
        from PIL import Image, ImageDraw
        for (theme, w), items in sheets.items():
            cols = 3 if w >= 768 else 5
            tw = 520 if w >= 768 else 230
            ims = []
            for name, p in items:
                im = Image.open(p).convert("RGB"); r = tw / im.width; im = im.resize((tw, int(im.height * r)))
                ims.append((name, im))
            th = max(i.height for _, i in ims) + 22
            rows = (len(ims) + cols - 1) // cols
            sheet = Image.new("RGB", (cols * (tw + 8) + 8, rows * (th + 8) + 8), (40, 40, 44))
            d = ImageDraw.Draw(sheet)
            for k, (name, im) in enumerate(ims):
                x, y = 8 + (k % cols) * (tw + 8), 8 + (k // cols) * (th + 8)
                d.text((x, y + 2), "%s  %s %d: %s" % (prefix, theme, w, name), fill=(235, 235, 235)); sheet.paste(im, (x, y + 20))
            sheet.save(os.path.join(out, "%s-sheet-%s-%d.png" % (prefix, theme, w)))
finally:
    rig.close()
fails = [k for k, v in T.items() if not v]
print("\n%d checks, %d failed" % (len(T), len(fails)))
sys.exit(1 if fails else 0)
