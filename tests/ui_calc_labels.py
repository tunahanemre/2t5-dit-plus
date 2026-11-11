"""Headless UI check of the Calculator's "Codec, size, frame rate and setting" list. ONE Playwright Chromium with a temp profile, closed at the end. Not collected by pytest.
A sandbox server only (port 2633, temp HOME / state / data / volumes). Nothing of the real app is read or changed.
Checks, for EVERY camera of EVERY maker in the bundled library: no two options have the same text, every library row is reachable (or is a true duplicate), no internal "[rank" jargon,
published rows carry no tag, estimates say "≈ estimate", the list is grouped by codec; then picking options in the real page still computes the figures the API computes for that row.
Run: DIT_VENV_PY=<python with the server's deps> python3 tests/ui_calc_labels.py   (the python that runs it needs Playwright)"""
import json, os, subprocess, sys, tempfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for
PORT = int(os.environ.get("DIT_TEST_PORT", 2633))
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uicl-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", sys.executable)
vols = tempfile.mkdtemp(prefix="uiclvols-")
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
srv = subprocess.Popen([py, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
out = {"ok": False, "browser_instances": 1, "checks": 0, "cameras": 0, "options": 0}


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=60).read().decode())


def check(cond, what):
    out["checks"] += 1
    assert cond, what


SWEEP = """async () => {
  const cams = (await (await fetch('/api/calc/cameras')).json()).cameras, bad = [], stat = {options: 0, cameras: 0, deduped: 0};
  for (const c of cams) {
    const rows = (await (await fetch('/api/calc/formats?camera=' + encodeURIComponent(c.family))).json()).formats, groups = DITCalcLabels.build(rows);
    const items = groups.flatMap((g) => g.items.map((i) => ({...i, codec: g.codec}))), texts = items.map((i) => i.text);
    stat.cameras++; stat.options += items.length; stat.deduped += rows.length - items.length;
    if (new Set(texts).size !== texts.length) bad.push([c.family, 'duplicate text', texts.find((t, k) => texts.indexOf(t) !== k)]);
    if (new Set(items.map((i) => i.id)).size !== items.length) bad.push([c.family, 'duplicate id']);
    items.forEach((i) => { if (/rank|\\[|\\]|undefined|null|NaN/.test(i.text)) bad.push([c.family, 'jargon', i.text]); });
    const byId = Object.fromEntries(rows.map((r) => [r.id, r]));
    items.forEach((i) => { const r = byId[i.id], est = !r.verified && r.method !== 'published'; if (est !== i.text.includes('≈ estimate')) bad.push([c.family, 'estimate tag', i.text]); });
    const seen = new Set(); groups.forEach((g) => { if (seen.has(g.codec)) bad.push([c.family, 'codec split over two groups', g.codec]); seen.add(g.codec); });
    // every row is either shown or is a true duplicate of one that is (same text, same data rate)
    const shown = new Set(items.map((i) => i.id));
    rows.forEach((r) => { if (!shown.has(r.id)) { const twin = items.find((i) => byId[i.id].mbps === r.mbps && i.text.replace(' · ≈ estimate', '').startsWith(r.codec)); if (!twin) bad.push([c.family, 'row lost', r.id]); } });
  }
  return {bad, stat};
}"""

try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs = []
        ctx = b.new_context(viewport={"width": 1440, "height": 900}); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}")
        pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append("PAGEERROR " + str(e)[:300]))
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector("body[data-view]", state="attached", timeout=30000)      # boot.js draws the first page: wait for it, or its late draw redraws Calculator over the picks below (the form resets to ARRI)
        pg.evaluate("show('calc')"); pg.wait_for_selector("#c-out .big", timeout=20000)
        res = pg.evaluate(SWEEP)
        out["cameras"], out["options"] = res["stat"]["cameras"], res["stat"]["options"]
        check(res["stat"]["cameras"] >= 60, res["stat"])
        check(not res["bad"], res["bad"][:8])

        # the Pocket 6K Pro from the bug report, through the real page
        maker = pg.eval_on_selector("#c-cams .f-maker", "s=>[...s.options].map(o=>o.value)")
        check("Blackmagic" in maker, maker)
        pg.select_option("#c-cams .f-maker", "Blackmagic")
        import time
        def until(expr, timeout=15):
            end = time.time() + timeout
            while time.time() < end:
                if pg.evaluate("!!(%s)" % expr): return
                pg.wait_for_timeout(100)
            raise AssertionError("timeout: " + expr)
        until("[...document.querySelectorAll('#c-cams .f-camera option')].some(o=>o.value.includes('Pocket Cinema Camera 6K Pro'))")
        pg.select_option("#c-cams .f-camera", "Blackmagic Pocket Cinema Camera 6K Pro / 6K G2")
        until("[...document.querySelectorAll('#c-cams .f-entry option')].some(o=>o.textContent.includes('6144×3456'))")
        opts = pg.eval_on_selector_all("#c-cams .f-entry option", "os=>os.map(o=>({id:o.value,text:o.textContent,group:o.parentElement.label}))")
        texts = [o["text"] for o in opts]
        check(len(set(texts)) == len(texts), "duplicate option text on the Pocket 6K Pro")
        check(any(t.startswith("Blackmagic RAW · 6144×3456 · 30 fps · 3:1") for t in texts), texts[:6])
        check(all("rank" not in t for t in texts), texts[:3])
        groups = pg.eval_on_selector_all("#c-cams .f-entry optgroup", "gs=>gs.map(g=>g.label)")
        check(len(groups) >= 2 and len(set(groups)) == len(groups) and "Blackmagic RAW" in groups, groups)
        braw = [t for t in texts if t.startswith("Blackmagic RAW · 6144×3456 · 30 fps")]
        check(braw[:4] == [t for t in braw if t.split(" · ")[3].startswith(("3:1", "5:1", "8:1", "12:1"))][:4] and len(braw) == 8, braw)
        out["sample"] = texts[:6] + texts[-3:]

        # picking an option computes what the API computes for that row, and the figure shown is that row's
        picks = [opts[0]["id"], opts[len(opts) // 2]["id"], opts[-1]["id"]]
        for pid in picks:
            pg.select_option("#c-cams .f-entry", pid)
            until("document.querySelector('#c-tbl table.ct')")
            pg.wait_for_timeout(800)
            api = call("POST", "/calc/plan", {"cameras": [{"label": "Cam A", "entry": pid, "audio_ch": 2, "hours": float(pg.input_value("#c-hours") or 1)}], "hours_per_day": float(pg.input_value("#c-hours") or 1),
                                              "days": float(pg.input_value("#c-days") or 1), "card_gb": float(pg.input_value("#c-card") or 512), "copies": int(pg.input_value("#c-copies") or 2), "drive_mbs": float(pg.input_value("#c-mbs") or 0) or None})
            want = api["cameras"][0]["mbps"]
            for _ in range(60):            # the table is redrawn after the page's own request returns
                cell = pg.inner_text("#c-tbl table.ct tr:nth-of-type(2) td:nth-of-type(2)").strip()
                if float(cell) == float(want): break
                pg.wait_for_timeout(100)
            check(float(cell) == float(want), (pid, cell, want))
            info = pg.inner_text("#c-cams .f-info")
            check(info and "rank" not in info.lower(), info)
        check(not [e for e in errs if "PAGEERROR" in e], errs[:5])
        b.close()
    out["ok"] = True
except BaseException:
    import traceback; traceback.print_exc(); raise
finally:
    srv.terminate()
    try: srv.wait(timeout=10)
    except Exception: pass
    print(json.dumps(out, indent=1, ensure_ascii=False))
    if not out["ok"]: sys.exit(1)
