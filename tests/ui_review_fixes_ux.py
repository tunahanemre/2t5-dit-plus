"""Headless check of the review-fixes UI items (UX-1 .. UX-12): NO JUMPS in the alerts drawer, the Make a report dialog and the Disks page; focus kept; menus close; contrast; touch targets.
ONE Playwright Chromium with a temp profile, closed at the end. Not collected by pytest. A private sandbox server (temp HOME / state / data, plain folders stand in for drives, DIT_NO_GUI_OPEN=1),
alerts, library and dismiss / restore answered by MOCK data through page.route: no real alert, drive or card is read or changed.
Run: DIT_VENV_PY=<server python> python3 tests/ui_review_fixes_ux.py [SHOT_DIR]   (the python that runs it needs Playwright)
Each combo is 1440 + 390, dark + light. 'Jump' = any untouched element whose box moved (> 0.6 px) when something else changed."""
import json, os, re, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for, quiet_first_run
PORT = int(os.environ.get("DIT_TEST_PORT", "2641"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots: os.makedirs(shots, exist_ok=True)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uirf-", dir=SANDBOX); vols = tempfile.mkdtemp(prefix="uirfvols-", dir=SANDBOX); scratch = os.path.join(root, "fake-mounts")
py = os.environ.get("DIT_VENV_PY", sys.executable); here = os.path.dirname(os.path.abspath(__file__))
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40, DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
quiet_first_run(env["DIT_STATE_DIR"])
subprocess.run([py, os.path.join(here, "ui_index_seed.py"), scratch], env=env, check=True)
srv = subprocess.Popen([py, os.path.join(here, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
NOW = time.time(); iso = lambda s: time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(NOW - s))
def A(i, kind, level, text, ck=None, ago=180): return {"id": i, "kind": kind, "level": level, "text": text, "card_key": ck, "created": iso(ago), "tg_state": "off", "job_id": None}
ALERTS = [A(9, "copy_error", "bad", "A file could not be copied: the drive stopped answering while the card was copying, so the copy was halted.", "Cam A · A01 · roll A001", 60),
          A(8, "disk_nearly_full", "warn", "Backup drive B has only 3 GB free.", "Backup drive B", 240), A(7, "camera_mismatch", "warn", "The clips on this card seem to come from a different camera than assigned.", "Cam X · X01", 600),
          A(6, "settings_check", "info", "Settings check (info only): 2 differences. Frame rate 25 vs 24.", "Cam X · X01", 3000), A(5, "report_failed", "warn", "The report could not be built: the disk is full.", None, 7200),
          A(4, "new_drive", "info", "A new drive was plugged in.", None, 9000)]
M = {"alerts": [], "gone": {}}
def reset(): M["alerts"] = [dict(a) for a in ALERTS]; M["gone"] = {}
CLIPS = [{"job_id": j, "card": "Cam %s · %s01" % ("ABC"[j - 1], "ABC"[j - 1]), "rel": "c%d.mov" % k, "name": "c%d.mov" % k, "kind": kind, "project_id": 1, "fps": 25, "thumb": False, "sound": {"track_names": ["Boom", "Lav"], "chips": [], "flags": {}} if kind == "sound" else None, "link": {"links": []}, "user": {}}
         for k, (j, kind) in enumerate([(1, "video"), (1, "sound"), (2, "sound"), (3, "video")])]
def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())

out = {"ok": False, "browser_instances": 1, "checks": 0, "jumps": []}
def check(cond, what):
    out["checks"] += 1
    assert cond, what
def lum(h):
    h = h.lstrip("#"); c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]; f = lambda x: x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4
    c = [f(x) for x in c]; return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]
def contrast(a, b): x, y = sorted([lum(a), lum(b)], reverse=True); return (x + .05) / (y + .05)

try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1440, "height": 900}); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}")
        pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append("PAGEERROR " + str(getattr(e, "stack", e))[:300])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        def h_state(route):
            r = route.fetch(); j = r.json(); j["alerts"] = [dict(a) for a in M["alerts"]]; route.fulfill(status=200, content_type="application/json", body=json.dumps(j))
        def h_dismiss(route):
            i = int(re.search(r"/alert/(\d+)/dismiss", route.request.url).group(1))
            for a in list(M["alerts"]):
                if a["id"] == i: M["alerts"].remove(a); M["gone"][i] = a
            route.fulfill(status=200, content_type="application/json", body='{"ok":true}')
        def h_restore(route):
            i = int(re.search(r"/alert/(\d+)/restore", route.request.url).group(1)); a = M["gone"].pop(i, None)
            if a: M["alerts"].append(a)
            route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "restored": bool(a)}))
        LINK = json.dumps({"role": "primary", "text": "Primary only", "tone": "", "state": "ok"})
        pg.route("**/api/repl/link", lambda r: r.fulfill(status=200, content_type="application/json", body=LINK))
        pg.route("**/api/state", h_state); pg.route("**/api/alert/*/dismiss", h_dismiss); pg.route("**/api/alert/*/restore", h_restore)
        pg.route("**/api/library?*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps({"clips": CLIPS})))

        def go(theme, w):
            reset(); pg.set_viewport_size({"width": w, "height": 900 if w > 800 else 844})
            pg.goto("http://127.0.0.1:%d/" % PORT)
            pg.evaluate("(t)=>{try{localStorage.setItem('dit-theme',t);localStorage.removeItem('dit-alerts-read');sessionStorage.removeItem('dit-alerts-gone')}catch(e){}}", theme)
            pg.reload(); pg.wait_for_selector(".tab"); wait_for(lambda: pg.evaluate("!!(typeof S!=='undefined' && S.st && S.st.alerts && S.st.alerts.length)"), 15, what="state"); pg.wait_for_timeout(500)
        def boxes(sel):
            return pg.evaluate("(s)=>Object.fromEntries([...document.querySelectorAll(s)].map((e,i)=>[e.dataset.id||e.id||('i'+i),(r=>[r.left,r.top,r.width,r.height])(e.getBoundingClientRect())]))", sel)
        def moved(a, b, what, only=None):
            bad = []
            for k, v in a.items():
                if only is not None and k not in only: continue
                if k in b and any(abs(x - y) > .6 for x, y in zip(v, b[k])): bad.append((k, [round(x, 1) for x in v], [round(x, 1) for x in b[k]]))
            if bad: out["jumps"].append((what, bad))
            check(not bad, ("JUMP", what, bad))
        def shot(name):
            if shots: pg.screenshot(path=os.path.join(shots, name + ".png"))

        for theme in ("dark", "light"):
            for w in (1440, 390):
                tag = "%s-%d" % (theme, w)
                # ================= UX-1 / UX-2 / UX-9: alerts drawer =================
                go(theme, w)
                pg.click("#alerts-btn"); pg.wait_for_selector(".al-panel"); pg.wait_for_timeout(500)
                a0 = boxes(".al-row[data-id]")
                pg.click('[data-al="markall"]'); pg.wait_for_timeout(300)
                moved(a0, boxes(".al-row[data-id]"), "UX-2 mark all read " + tag)                      # same size and place, read or unread
                go(theme, w); pg.click("#alerts-btn"); pg.wait_for_selector(".al-panel"); pg.wait_for_timeout(500)
                ids = pg.eval_on_selector_all(".al-row[data-id]", "n=>n.map(r=>r.dataset.id)")
                target = ids[2]
                before = boxes(".al-row[data-id]")
                pg.click('.al-row[data-id="%s"] [data-al="dismiss"]' % target); pg.wait_for_selector(".al-undo"); pg.wait_for_timeout(700)
                with_bar = boxes(".al-row[data-id]")
                check(pg.evaluate("getComputedStyle(document.querySelector('.al-undo')).position") == "absolute", "undo bar overlays")
                moved(before, with_bar, "UX-1 rows above the dismissed one " + tag, only=set(ids[:2]))
                shot("alerts-bar-" + tag)
                pg.wait_for_timeout(9300)                                                               # the bar leaves by itself
                check(pg.locator(".al-undo").count() == 0, "undo bar gone after 9 s")
                moved({k: v for k, v in with_bar.items() if k != target}, boxes(".al-row[data-id]"), "UX-1 bar leaves, nothing moves " + tag)
                # contrast of the time label against the panel
                col = pg.evaluate("(()=>{const cs=getComputedStyle(document.querySelector('.al-t')), p=getComputedStyle(document.querySelector('.al-panel')); const h=(c)=>'#'+c.match(/\\d+/g).slice(0,3).map(x=>(+x).toString(16).padStart(2,'0')).join(''); return [h(cs.color),h(p.backgroundColor)]})()")
                check(contrast(*col) >= 4.5, ("UX-9 .al-t contrast", col, contrast(*col)))
                # ================= UX-9: ok color =================
                tk = pg.evaluate("(()=>{const s=getComputedStyle(document.documentElement);return ['--ok','--bg','--surface','--surface2'].map(k=>s.getPropertyValue(k).trim())})()")
                for bg in tk[1:]: check(contrast(tk[0], bg) >= 4.5, ("UX-9 ok text", tag, tk, bg, contrast(tk[0], bg)))
                # ================= UX-3 / UX-4 / UX-10 (summary): Make a report =================
                pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
                pg.evaluate("DITExport.make()"); pg.wait_for_selector("#mroot #m-go"); pg.wait_for_timeout(400)
                def go_top(): return pg.evaluate("(r=>[r.top,r.height])(document.querySelector('#m-go').getBoundingClientRect())")
                pg.click("#m-opt summary"); check(pg.evaluate("document.getElementById('m-opt').open"), "options open")
                pg.click('input[name="m-scope"][value="card"]', force=True); pg.wait_for_timeout(200)
                check(pg.evaluate("document.getElementById('m-opt').open"), "UX-3 Options stay open after a Scope click " + tag)
                pg.focus('input[name="m-look"]:checked'); pg.keyboard.press("ArrowRight"); pg.wait_for_timeout(200)
                check(pg.evaluate("document.activeElement.name==='m-look' && document.activeElement.checked"), ("UX-3 focus stays on the Look group", pg.evaluate("document.activeElement.tagName")))
                pg.keyboard.press("ArrowRight"); pg.wait_for_timeout(100)
                check(pg.evaluate("document.activeElement.name==='m-look'"), "UX-3 arrow keys keep going")
                tops = {}
                for sc in ("card", "day", "project"):
                    pg.click('input[name="m-scope"][value="%s"]' % sc, force=True); pg.wait_for_timeout(150)
                    for lk in ("clips3", "contact", "soundlog", "ale", "csv", "soundcsv"):
                        pg.click('input[name="m-look"][value="%s"]' % lk, force=True); pg.wait_for_timeout(120)
                        tops[(sc, lk)] = go_top()[0]
                    out.setdefault("dbg", {})[tag + sc] = pg.evaluate("[...document.querySelectorAll('#mroot fieldset,#mroot #m-why,#mroot details,#mroot .dlg-foot,#mroot .m-nosel,#mroot .mprev')].map(e=>e.tagName+'.'+e.className+'#'+e.id+':'+Math.round(e.getBoundingClientRect().height))")
                # on a phone the dialog is as tall as its content (nothing is pinned to the window bottom): the "card" scope adds a card chooser (52 px), so the button sits lower there by design. What UX-4 promises there is that
                # picking a LOOK never moves it, so on a phone every scope is held to itself; on a desktop the button is pinned and must not move across scopes either.
                groups = [[v for (s_, l_), v in tops.items() if s_ == sc] for sc in ("card", "day", "project")] if "390" in tag else [list(tops.values())]
                check(all(max(g) - min(g) <= .6 for g in groups), ("UX-4 Make button never moves", tag, sorted((k, round(v, 1)) for k, v in tops.items())))
                shot("make-sound-" + tag)
                small = pg.evaluate("[...document.querySelectorAll('#mroot summary')].filter(e=>e.getBoundingClientRect().height<43.5).length")
                if w == 390: check(small == 0, "UX-10 summary 44 px at phone width")
                pg.click("[data-dlg-x2]"); pg.wait_for_timeout(300)
                # ================= Disks: UX-5 / UX-6 / UX-7 / UX-10 =================
                pg.evaluate("show('drives')"); pg.wait_for_selector(".dx-card"); pg.wait_for_timeout(500)
                if w == 390:
                    bx = pg.evaluate("(()=>{const r=document.querySelector('.dx-tick').getBoundingClientRect();return [r.width,r.height]})()"); check(bx[0] >= 43.5 and bx[1] >= 43.5, ("UX-10 tick box target", bx))
                    check(pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 1, "no sideways scroll at 390")
                wbtn = lambda: pg.evaluate("document.querySelector('[data-dx=rmsel]').getBoundingClientRect().width")
                pg.locator(".dxc").first.scroll_into_view_if_needed(); pg.wait_for_timeout(100); w0 = wbtn(); other0 = boxes(".dx-card")
                pg.evaluate("document.querySelector('#main').firstElementChild.__keep=1")
                pg.evaluate("document.querySelector('.dxc').focus({preventScroll:true})"); pg.keyboard.press("Space"); pg.wait_for_timeout(300)
                check(pg.evaluate("document.activeElement.classList.contains('dxc')") and pg.evaluate("document.querySelector('#main').firstElementChild.__keep===1"), "UX-5 tick box keeps focus, page not redrawn " + tag)
                check(abs(wbtn() - w0) < .6, ("UX-7 Remove selected width", w0, wbtn()))
                pg.evaluate("document.querySelectorAll('.dxc')[1].focus({preventScroll:true})"); pg.keyboard.press("Space"); pg.wait_for_timeout(200)             # a second box from the keyboard, still in place
                check(pg.evaluate("DITDrivesTab.state.sel.size") >= 1 and abs(wbtn() - w0) < .6, "UX-5/7 second tick")
                moved(other0, boxes(".dx-card"), "UX-7 ticking moves no card " + tag)
                pg.focus("#dx-kind"); pg.select_option("#dx-kind", "card"); pg.wait_for_timeout(900)
                check(pg.evaluate("document.activeElement.id") == "dx-kind", ("UX-5 filter keeps focus", pg.evaluate("document.activeElement.tagName")))
                pg.focus("#dx-kind"); pg.select_option("#dx-kind", ""); pg.wait_for_timeout(900)
                # the "..." menus are gone (UI round 2: Browse / History / Re-index / Remove sit on the card; Re-index opens a popover). UX-6 now means: one popover, Esc closes and returns focus, outside click closes
                pg.locator('.dx-card [data-dx="reindex"]:not([disabled])').first.click(); pg.wait_for_selector("#dx-pop.on")
                check(pg.locator("#dx-pop").count() == 1, "UX-6 one popover open at a time")
                pg.keyboard.press("Escape"); pg.wait_for_timeout(150)
                check(pg.locator("#dx-pop").count() == 0 and pg.evaluate("document.activeElement.dataset.dx") == "reindex", "UX-6 Escape closes and returns focus")
                pg.locator('.dx-card [data-dx="reindex"]:not([disabled])').first.click(); pg.wait_for_selector("#dx-pop.on"); pg.mouse.click(5, 5) if w == 1440 else pg.mouse.click(5, 40); pg.wait_for_timeout(150)
                check(pg.locator("#dx-pop").count() == 0, "UX-6 outside click closes")
                shot("disks-" + tag)
        out["errors"] = errs; out["dialogs"] = dialogs
        check(not errs and not dialogs, out)
        b.close()
    out["ok"] = True
except Exception:
    import traceback; traceback.print_exc()
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: pass
    print(json.dumps(out, indent=1, default=str)); print("scratch (to delete):", root, vols)
    sys.exit(0 if out["ok"] else 1)
