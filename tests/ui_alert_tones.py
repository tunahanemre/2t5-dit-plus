"""Headless UI check: every alert kind maps to a marker color class, and no non-error kind renders red. ONE Playwright Chromium, temp profile, closed at the end. Not collected by pytest.
Sandbox server on port 2634 (temp HOME / state / data / volumes); /api/state is answered by MOCK alerts through page.route, so no real alert is read or changed.
Kinds and levels come from the server code itself (every notify.alert call, via ast), plus every kind the drawer has a title for, so a new kind is covered the day it is added.
Run: DIT_VENV_PY=<python with the server's deps> python3 tests/ui_alert_tones.py   (the python that runs it needs Playwright)"""
import json, os, re, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
from test_alert_severity import server_levels, NEVER_BAD, MUST_BE_BAD
PORT = int(os.environ.get("DIT_TEST_PORT", 2634))
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uiat-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", sys.executable)
vols = tempfile.mkdtemp(prefix="uiatvols-")
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT),
           DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_NO_GUI_OPEN="1")
HERE = os.path.dirname(os.path.abspath(__file__))
srv = subprocess.Popen([py, os.path.join(HERE, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
NOW = time.time()
iso = lambda s: time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(NOW - s))
CARD = {"key": "c:x01", "type": "card", "name": "X01", "job_id": 1, "state": "running", "label": "Copying", "safe": False, "identity": "resolved", "camera": "Cam X", "card_label": "X01", "roll": "X001",
        "copies": [], "files": 120, "bytes": 3e10, "evidence": [], "alerts": [], "progress": None, "serial": "70253", "capacity": 5e11, "source_name": "X01", "can_resolve": False}
DRIVE = {"key": "d:7", "type": "drive", "name": "ZZZ-AUTO-DELETE-MINI-B", "drive_id": 7, "state": "Assigned", "role": "A", "attached": True, "free": 3e9, "capacity": 5e11, "mount": "/Volumes/ZZZ", "used_by": [], "serial": "s", "uuid": "u"}
M = {"alerts": []}
out = {"ok": False, "browser_instances": 1, "checks": 0, "kinds": 0}


def check(cond, what):
    out["checks"] += 1
    assert cond, what


def call(path):
    return json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api%s" % (PORT, path), timeout=30).read().decode())


try:
    lv = server_levels()
    js = open(os.path.join(HERE, "..", "ui", "alerts.js")).read()
    ui_kinds = set(re.findall(r"\b([a-z][a-z_]+): \['[^']*', '[a-z]*'\]", js))
    rows, i = [], 0                                                       # one row per (kind, level) the server can raise; UI-only kinds get info
    for kind in sorted(set(lv) | ui_kinds):
        for level in sorted(lv.get(kind) or {"info"}):
            i += 1; rows.append({"id": i, "kind": kind, "level": level, "text": "%s as %s" % (kind, level), "card_key": "X01" if i % 2 else None, "created": iso(120), "tg_state": "off", "job_id": 1})
    out["kinds"] = len({r["kind"] for r in rows})
    # a remembered card waiting: the exact row of the screenshot
    M["alerts"] = rows
    wait_for(lambda: srv.poll() is None and call("/health").get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs = []
        ctx = b.new_context(viewport={"width": 1440, "height": 1400}); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}")
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
        def h_state(route):
            r = route.fetch(); j = r.json(); j["alerts"] = [dict(a) for a in M["alerts"]]; j["cards"] = [CARD, DRIVE]; route.fulfill(status=200, content_type="application/json", body=json.dumps(j))
        LINK = json.dumps({"role": "primary", "text": "Primary only", "tone": "", "state": "ok"})
        pg.route("**/api/repl/link", lambda r: r.fulfill(status=200, content_type="application/json", body=LINK)); pg.route("**/api/state", h_state)
        def until(fn, timeout=15):                                        # the page's CSP forbids wait_for_function's string eval: poll a real function
            end = time.time() + timeout
            while time.time() < end:
                if pg.evaluate(fn): return
                pg.wait_for_timeout(100)
            raise AssertionError("timeout: " + fn)
        for theme in ("dark", "light"):
            pg.goto("http://127.0.0.1:%d/" % PORT)
            pg.evaluate("(t)=>{try{localStorage.setItem('dit-theme',t);localStorage.setItem('dit-view','offload');localStorage.removeItem('dit-alerts-read');sessionStorage.removeItem('dit-alerts-gone')}catch(e){}}", theme)
            pg.reload(); pg.wait_for_selector(".tab"); until("() => window.DITAlerts && DITAlerts.items().length > 0")
            pg.click("#alerts-btn"); pg.wait_for_selector(".al-row")
            res = pg.evaluate("""() => { const bad = getComputedStyle(document.documentElement).getPropertyValue('--bad').trim();
                const px = (c) => { const d = document.createElement('i'); d.style.color = c; document.body.appendChild(d); const v = getComputedStyle(d).color; d.remove(); return v; };
                const red = px(bad);
                return { red, rows: [...document.querySelectorAll('.al-row[data-id]')].map((r) => ({ id: +r.dataset.id, tone: r.dataset.tone, bg: getComputedStyle(r.querySelector('.al-sw')).backgroundColor, w: getComputedStyle(r.querySelector('.al-sw')).width, h: getComputedStyle(r.querySelector('.al-sw')).height })) }; }""")
            by = {r["id"]: r for r in res["rows"]}
            check(len(by) >= 40, (theme, "drawer shows the rows", len(by), len(rows)))                 # sync_* rows fold into one row per card (checked below); every other kind must have its own row
            seen_red = set()
            for a in rows:
                r = by.get(a["id"])
                if r is None:
                    check(a["kind"].startswith("sync_"), (theme, "row missing", a["kind"])); continue
                is_red = r["bg"] == res["red"]
                check(r["tone"] in ("bad", "warn", "ok", "info") and (r["tone"] == "bad") == is_red, (theme, a["kind"], a["level"], "tone class matches the painted color", r))
                check(r["w"] == "10px" and r["h"] == "10px", (theme, "marker stays a 10px square (Look A)", r))
                if is_red:
                    seen_red.add(a["kind"])
                    check(a["level"] == "bad" or a["kind"] in ("card_removed", "drive_missing"), (theme, "RED on a non-error", a["kind"], a["level"]))
                else:
                    check(a["level"] != "bad" and a["kind"] not in ("card_removed", "drive_missing"), (theme, "a real error is NOT red", a["kind"], a["level"]))
                if a["kind"] in NEVER_BAD:
                    check(not is_red, (theme, "never red", a["kind"]))
            check({"card_waiting", "no_drive", "not_primary", "verify_method_changed"}.isdisjoint(seen_red), (theme, seen_red))
            for k in MUST_BE_BAD:
                check(k in seen_red, (theme, "stays red", k))
            tones = {(a["kind"], a["level"]): by[a["id"]]["tone"] for a in rows if a["id"] in by}
            check(tones[("card_waiting", "info")] == "info" and tones[("disk_nearly_full", "warn")] == "warn" and tones[("copy_error", "bad")] == "bad" and tones[("safe", "ok")] == "ok", tones)
            pg.keyboard.press("Escape")
        # the toast of a fresh card_waiting is not red either
        M["alerts"] = rows[:0]
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); until("() => !!window.DITAlerts")
        M["alerts"] = [{"id": 900, "kind": "card_waiting", "level": "info", "text": "Untitled is a remembered card.", "card_key": "Untitled", "created": iso(5), "tg_state": "off", "job_id": None}]
        pg.evaluate("typeof poll==='function' && poll()"); pg.wait_for_selector(".al-toast", timeout=15000)
        t = pg.evaluate("(()=>{const e=document.querySelector('.al-toast');const red=(()=>{const d=document.createElement('i');d.style.color=getComputedStyle(document.documentElement).getPropertyValue('--bad');document.body.appendChild(d);const v=getComputedStyle(d).color;d.remove();return v})();return {tone:e.dataset.tone,border:getComputedStyle(e).borderTopColor,sw:getComputedStyle(e.querySelector('.al-sw')).backgroundColor,red}})()")
        check(t["tone"] == "info" and t["border"] != t["red"] and t["sw"] != t["red"], ("toast", t))
        check(not [e for e in errs if "alert" in e.lower()], errs[:4])
        b.close()
    out["ok"] = True
except BaseException:
    import traceback; traceback.print_exc(); raise
finally:
    srv.terminate()
    try: srv.wait(timeout=10)
    except Exception: pass
    print(json.dumps(out, indent=1))
    if not out["ok"]: sys.exit(1)
