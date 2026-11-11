"""The line on a drive card, "2.51 TB free of 8.00 TB · about 11 shooting days left" (it looked cut off in his 12:29 screenshot). ONE headless Chromium, temp profile, closed at the end. Not collected by pytest.
Real server on a seeded private data folder; /api/state is given a drive card with free / capacity / days_left. At several window sizes AND scroll positions the line must be whole:
 - its own text fits (scrollWidth <= clientWidth, no ellipsis, its height is whole lines),
 - no ancestor up to <body> clips it (an overflow other than visible whose box ends before the line does),
 - nothing covers it (the sticky header, the tab bar, a toast): elementFromPoint at five points of the text is the line or a child of it,
 - it sits inside its card.
Run: DIT_VENV_PY=<venv with numpy> python3 tests/ui_driveline.py"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for, quiet_first_run
PORT = int(os.environ.get("DIT_TEST_PORT", 2597))
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uidl-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", sys.executable)
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
subprocess.run([py, os.path.join(os.path.dirname(__file__), "ui_avsync_seed.py"), root], check=True, env=base_env)
vols = tempfile.mkdtemp(prefix="uidlvols-")
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([py, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
T, errs = {}, []
out = {"ok": False, "browser_instances": 1}


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


FAILS = []


def ok(name, cond, info=""):
    T[name] = bool(cond)
    if not cond:
        FAILS.append("%s | %s" % (name, json.dumps(info)[:260]))


TB = 1_000_000_000_000
CARDS = [{"type": "drive", "key": "drv-%d" % i, "name": "BACKUP-A%d" % i, "mount": "/Volumes/BACKUP-A%d" % i, "state": "Ready", "attached": True, "capacity": 8 * TB, "free": int(2.51 * TB), "days_left": 11, "days_estimate": i == 2,
          "role": "A" if i == 1 else None, "drive_id": 7000 + i, "target_allowed": True, "uuid": "UUID-%d" % i, "serial": "SER%d" % i, "used_by": []} for i in range(1, 4)]
CARDS[2]["name"] = "A-VERY-LONG-BACKUP-DRIVE-NAME-FOR-A-NARROW-WINDOW-STUDIO-VAULT-B"
LINE = """()=>{
  const res=[]; document.querySelectorAll('.dc .where').forEach((w)=>{
    const card=w.closest('.dc'), r=w.getBoundingClientRect(), cr=card.getBoundingClientRect(), cs=getComputedStyle(w), lh=parseFloat(cs.lineHeight)||parseFloat(cs.fontSize)*1.3;
    const clip=[]; for(let e=w.parentElement;e&&e!==document.documentElement;e=e.parentElement){const s=getComputedStyle(e); if((s.overflowX!=='visible'||s.overflowY!=='visible')&&e!==document.body){const b=e.getBoundingClientRect(); if(b.bottom<r.bottom-0.5||b.right<r.right-0.5||b.top>r.top+0.5||b.left>r.left+0.5||(e.scrollHeight>e.clientHeight+1&&s.overflowY!=='visible'&&b.height<r.bottom-b.top)) clip.push((e.className||e.tagName)+'')}}
    const pts=[[.02,.5],[.25,.5],[.5,.5],[.75,.5],[.98,.5]].map(([fx,fy])=>{const x=r.left+r.width*fx,y=r.top+r.height*fy; if(x<0||y<0||x>innerWidth||y>innerHeight) return 'offscreen'; const t=document.elementFromPoint(x,y); return (t===w||w.contains(t))?'ok':((t&&(t.className||t.tagName))+'')});
    res.push({gtc:getComputedStyle(card).gridTemplateColumns, cardW:Math.round(cr.width), disp:getComputedStyle(card).display, text:w.textContent.trim(), w:r.width, h:r.height, lines:Math.round(r.height/lh), sw:w.scrollWidth, cw:w.clientWidth, sh:w.scrollHeight, ch:w.clientHeight, inCard:r.left>=cr.left-0.5&&r.right<=cr.right+0.5&&r.top>=cr.top-0.5&&r.bottom<=cr.bottom+0.5, clip, pts, top:r.top, hdr:(document.querySelector('.top')||{getBoundingClientRect:()=>({bottom:0})}).getBoundingClientRect().bottom, ell:cs.textOverflow, ov:cs.overflow})});
  return res}"""
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    pid = call("GET", "/projects")["projects"][0]["id"]; call("POST", "/project/active", {"id": pid})
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        sizes = [(1920, 1080), (1680, 1050), (1440, 900), (1280, 800), (1100, 760), (900, 700), (768, 1024), (390, 844)]
        for (w, h) in sizes:
            ctx = b.new_context(viewport={"width": w, "height": h}); pg = ctx.new_page()
            pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)[:300]))

            def state(route):
                j = route.fetch(headers={k: v for k, v in route.request.headers.items() if k.lower() != "if-none-match"}).json()
                j["cards"] = list(j.get("cards", [])) + [dict(c) for c in CARDS]
                route.fulfill(json=j)
            pg.route("**/api/state", state)
            pg.add_init_script("sessionStorage.setItem('dit-ready-seen','1'); localStorage.setItem('dit-sse','0')")
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".dc .where", timeout=30000); pg.wait_for_timeout(700)
            H = pg.evaluate("document.documentElement.scrollHeight")
            for frac in (0, .25, .5, 1):
                pg.evaluate("window.scrollTo(0, %d)" % int(max(0, H - h) * frac)); pg.wait_for_timeout(250)
                rows = pg.evaluate(LINE)
                ok("lines-found-%dx%d-%s" % (w, h, frac), len(rows) >= 3, rows)
                for i, r in enumerate(rows):
                    tag = "%dx%d scroll=%s card=%d" % (w, h, frac, i)
                    onscreen = all(x != "offscreen" for x in r["pts"])
                    ok("text-is-the-line " + tag, "free of" in r["text"] and "shooting day" in r["text"], r["text"])
                    ok("no-ellipsis-no-clip-in-itself " + tag, r["sw"] <= r["cw"] + 1 and r["sh"] <= r["ch"] + 1 and r["ell"] != "ellipsis", r)
                    ok("reads-as-one-or-two-lines " + tag, r["w"] >= 200 and r["lines"] <= 2, r)      # was 51 px wide and 7 lines at 1920
                    ok("inside-its-card " + tag, r["inCard"], r)
                    ok("no-ancestor-clips-it " + tag, not r["clip"], r)
                    # the fixed bars (header on top, the tab bar at the bottom of a phone) pass over content while it scrolls: that is not a cut. A line that sits between them must be uncovered; at the end of
                    # the page every line must be (the page keeps room under its last card).
                    bar = 70 if w <= 760 else 0
                    between = r["top"] > r["hdr"] + 2 and r["top"] + r["h"] < h - bar - 2
                    if onscreen and (between or frac == 1):
                        ok("nothing-covers-it " + tag, all(x == "ok" for x in r["pts"]), r)
            ctx.close()
        b.close()
    out.update(ok=not FAILS, checks=len(T), failed=len(FAILS), first_failures=FAILS[:14], errors=errs[:5])
except BaseException as e:
    import traceback
    traceback.print_exc(); out.update(ok=False, failed_or_last=list(T)[-1:], err=str(e)[:900])
finally:
    try:
        srv.terminate(); srv.wait(timeout=10)
    except Exception:
        pass
print(json.dumps(out, indent=1))
sys.exit(0 if out["ok"] else 1)
