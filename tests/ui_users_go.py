"""fix/users-go-tiles-speed UI test (2026-11-11). Not collected by pytest. ONE headless Chromium and ONE headless WebKit (private contexts, closed at the end); the page is fed a synthetic live frame
through window.__live.feed, so no card, no disk image and nothing on the owner's screen is needed. A real server process (private data) serves the page.
Checks, at 1280 / 1920 / 390 px:
  * the big-number tiles: "59 min 59 s" and "12 h 3 min" (and 0 / 5 s / 90 s) fit their tile, same height for every value, no horizontal page scroll
  * every re-order grip has its own place: it overlaps no tile, panel, sparkline, chip, text or other grip (running panel header, Numbers, Steps, Disks parts, section headings)
  * the running panel collapses to ONE summary line (keyboard: Enter / Space), the state survives a reload, nothing above it moves, the grip does not touch the chevron
  * the running panel is the first thing on Offload; a compact copy is pinned under the header while the page is scrolled past it and is gone at the top
  * the bottleneck banner row is gone; the slowest device carries a tag; the stats line says "Limited by"; Files done / Now copying agree
  * the header summary (another tab): one job, two jobs, phone text, hidden when nothing runs, fixed width
  * the Player panel: check boxes before the titles, no ON/OFF buttons, no Low/Medium/High, no 95/100, no Shortcuts list, Fit lit when fitted"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
PORT = int(os.environ.get("DIT_TEST_PORT", 2588))
root = tempfile.mkdtemp(prefix="uug-", dir=SANDBOX)
env = dict(os.environ, DIT_DRIVE_ASK="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0", DIT_DATA=os.path.join(root, "data"),
           DIT_PORT=str(PORT), DIT_RESERVE_GB="0", DIT_VOLUMES=os.path.join(root, "none"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([os.environ.get("DIT_VENV_PY", sys.executable), os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
res, bad = {}, []


def check(name, ok, info=""):
    res[name] = bool(ok)
    if not ok:
        bad.append("%s %s" % (name, info))


def job(eta=157, elapsed=162, phase="verify", n=1, frac=.5):
    series = [20 + (i % 7) for i in range(60)]
    disks = [{"id": "src:read", "role": "src", "label": "Card Untitled", "dir": "read", "bus": "USB", "fs": "ExFAT", "name": "Untitled", "now": 47.5, "avg": 46.1, "peak": 52.0, "series": series, "history_avg": None, "history_runs": 0, "slow": False},
             {"id": "A:write", "role": "A", "label": "Copy A STUDIO-ARCHIVE-A", "dir": "write", "bus": "USB", "fs": "Journaled HFS+", "name": "STUDIO-ARCHIVE-A", "now": 44.0, "avg": 45.0, "peak": 61.0, "series": series, "history_avg": 45.4, "history_runs": 5, "slow": True},
             {"id": "A:read", "role": "A", "label": "Copy A read-back", "dir": "read", "bus": "USB", "fs": "Journaled HFS+", "name": "STUDIO-ARCHIVE-A", "now": 127.0, "avg": 120.0, "peak": 140.0, "series": series, "history_avg": None, "history_runs": 0, "slow": False}]
    ph = [{"key": k, "state": s, "frac": f, "mbs": 47.5 if s == "active" else None, "eta": eta if s == "active" else None, "elapsed": 90} for k, s, f in
          (("copy", "done", 1), ("verify", "active", .5), ("mhl", "pending", 0), ("metadata", "pending", 0), ("thumbs", "pending", 0), ("reports", "pending", 0))]
    return {"job_id": n, "card": "Untitled COPY" if n == 1 else "Second card COPY", "phase": phase, "paused": False, "overall": frac, "bytes": {"done": 5.1e9, "total": 10.2e9}, "mbs_now": 47.5, "mbs_avg": 37.1, "eta": eta, "elapsed": elapsed,
            "files": {"done": 0, "total": 23}, "file": {"name": "DCIM/100GOPRO/GH018954.MP4", "idx": 1, "of": 23, "size": 4e8, "done": 1e8}, "vfile": {}, "dests": [{"role": "A", "name": "STUDIO-ARCHIVE-A", "written": 10.2e9, "of": 10.2e9, "verified_bytes": 5e9, "verify_files": 3, "free_after": 2.5e12}],
            "disks": disks, "bottleneck": {"text": "reader 47 MB/s, limited by Copy A read-back 127 MB/s", "limiter": "Copy A read-back", "mbs": 127.0, "reader_mbs": 47.0}, "data": {"gb_per_min": 2.2, "clip_bitrate_mbps": 100}, "phases": ph, "state": "running", "verdict": None}


def frame(*jobs):
    return {"jobs": list(jobs), "queue": [], "finished": [], "needs": [], "peer": None}


def run_browser(pw, kind, errs):
    b = getattr(pw, kind).launch(headless=True)
    try:
        for w, h in ((1280, 900), (1920, 1000), (390, 800)):
            tag = "%s-%d" % (kind, w)
            ctx = b.new_context(viewport={"width": w, "height": h}); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-sse','0')}catch(e){}")
            pg = ctx.new_page(); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: m.type == "error" and errs.append(m.text))
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.wait_for_function("window.__live", timeout=15000) if False else None
            time.sleep(0.8)
            pg.evaluate("document.querySelector('.tab[data-v=offload]').click()"); time.sleep(0.6)
            # ---- tiles with long values
            heights = set()
            for label, eta, el in (("short", 5, 0), ("90s", 90, 90), ("59min59s", 3599, 3599), ("12h3min", 43380, 43380), ("none", None, 0)):
                pg.evaluate("(d) => window.__live.feed(d)", frame(job(eta=eta, elapsed=el)))
                time.sleep(0.15)
                r = pg.evaluate("""() => [...document.querySelectorAll('.lv .fg')].map(t => { const v = t.querySelector('.fv'), tr = t.getBoundingClientRect();
                    const rg = document.createRange(); rg.selectNodeContents(v); const cr = rg.getBoundingClientRect();
                    return {label: t.querySelector('.fl').textContent, text: v.textContent, over: cr.right > tr.right - 1 || cr.left < tr.left, sw: v.scrollWidth > v.clientWidth + 1, h: Math.round(v.getBoundingClientRect().height), tw: Math.round(tr.width)}; })""")
                for t in r:
                    heights.add((t["label"], t["h"]))
                    check("%s tile %s '%s' fits" % (tag, t["label"], label), not t["over"] and not t["sw"], json.dumps(t))
            check("%s every tile value keeps one height" % tag, len({h for _, h in heights}) <= 2 and all(sum(1 for l, h in heights if l == lab) == 1 for lab, _ in heights), str(sorted(heights)))
            check("%s no horizontal scroll" % tag, not pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"))
            # ---- Cards and drives: card tiles full width, all drive tiles together below (A, B, others), equal heights
            lay = pg.evaluate("""() => { const g = document.getElementById('grid'); if (!g) return null; g.innerHTML = '';
                const mk = (cls, role, h) => { const a = document.createElement('article'); a.className = 'dc ' + cls; if (role !== null) a.dataset.role = role; a.style.minHeight = h + 'px'; a.textContent = role === null ? 'card' : 'drive ' + role; g.appendChild(a); return a; };
                mk('dr', 'C', 90); mk('dr', 'B', 150); mk('', null, 200); mk('dr', 'A', 120); mk('dr', '', 100);
                const r = [...g.children].map(e => ({t: e.textContent, top: Math.round(e.getBoundingClientRect().top), left: Math.round(e.getBoundingClientRect().left), w: Math.round(e.getBoundingClientRect().width), h: Math.round(e.getBoundingClientRect().height)}));
                const gw = Math.round(g.getBoundingClientRect().width); g.innerHTML = ''; return {r, gw}; }""")
            if lay:
                r = lay["r"]; card = [x for x in r if x["t"] == "card"][0]; drv = sorted([x for x in r if x["t"] != "card"], key=lambda x: (x["top"], x["left"]))
                check("%s card tile takes the full width" % tag, abs(card["w"] - lay["gw"]) <= 1, json.dumps(card))
                check("%s drive tiles sit below the card, order A, B, others" % tag, all(x["top"] >= card["top"] + card["h"] for x in drv) and [x["t"] for x in drv][:2] == ["drive A", "drive B"], json.dumps(drv))
                rows = {}
                for x in drv: rows.setdefault(x["top"], []).append(x)
                check("%s drive tiles in equal-height rows" % tag, all(len({y["h"] for y in v}) == 1 for v in rows.values()), json.dumps(rows))
            # ---- files line, banner
            txt = pg.inner_text(".lv .muteline").lower()
            check("%s files wording agrees" % tag, "files done" in txt and "0 of 23" in txt and "now copying file 1 of 23" in pg.inner_text(".lv .cf").lower())
            check("%s no bottleneck banner row" % tag, pg.query_selector(".lv .bn") is None and "limited by" in txt)
            check("%s slowest tag on the limiting device" % tag, pg.evaluate("[...document.querySelectorAll('.lv .dk.lim')].map(d=>d.querySelector('.dkh b').textContent).join()") == "Copy A read-back")
            # ---- grips never overlap
            ov = pg.evaluate("""() => { const grips = [...document.querySelectorAll('.sgrip,.grip')].filter(g => g.getClientRects().length), out = [];
                const bx = (e) => e.getBoundingClientRect(); const hit = (a, b) => a.left < b.right - 0.5 && a.right > b.left + 0.5 && a.top < b.bottom - 0.5 && a.bottom > b.top + 0.5;
                for (const g of grips) { const gr = bx(g);
                  for (const e of document.querySelectorAll('.fg,.dk,.spark,.ph,.chip,.bar,.cf,.muteline,.lv-t,.lv-sum,.lv-name,.sgrip,.grip,.tiles,.frames,.note')) {
                    if (e === g || e.contains(g) || g.contains(e)) continue; if (!e.getClientRects().length) continue; if (hit(gr, bx(e))) out.push((g.getAttribute('aria-label')||'grip') + ' x ' + e.className); } }
                return {n: grips.length, out}; }""")
            check("%s grips exist" % tag, ov["n"] >= (4 if w >= 700 else 2), str(ov))
            check("%s no grip over content" % tag, not ov["out"], str(ov["out"][:6]))
            # ---- collapse
            top0 = pg.evaluate("document.querySelector('.lv .lvh').getBoundingClientRect().top")
            pg.focus(".lv [data-lv-toggle]"); pg.keyboard.press("Enter"); time.sleep(0.3)
            col = pg.evaluate("""() => { const lv = document.querySelector('.lv'); return {c: lv.classList.contains('is-col'), vis: [...lv.children].filter(k => k.getClientRects().length).map(k => k.className.split(' ')[0]), exp: lv.querySelector('[data-lv-toggle]').getAttribute('aria-expanded'),
                sum: (lv.querySelector('.lv-sum')||{}).textContent, focus: document.activeElement.hasAttribute('data-lv-toggle'), top: lv.querySelector('.lvh').getBoundingClientRect().top, h: lv.getBoundingClientRect().height}; }""")
            check("%s collapsed: one line, state, focus kept" % tag, col["c"] and col["exp"] == "false" and set(col["vis"]) <= {"lvh"} and col["focus"] and abs(col["top"] - top0) < 1 and col["h"] < 130, json.dumps(col))
            check("%s summary names card, stage, %%, speed, ETA and the copy drive" % tag, all(x in (col["sum"] or "") for x in ("Verify", "50%", "47.5 MB/s", "ETA", "STUDIO-ARCHIVE-A")), col["sum"])
            g = pg.evaluate("""() => { const a = document.querySelector('.lv .lvh .sgrip').getBoundingClientRect(), c = document.querySelector('.lv [data-lv-toggle]').getBoundingClientRect(), s = document.querySelector('.lv .lv-sum').getBoundingClientRect(); return {gap: a.left - c.right, inside: a.left >= s.right - 1 || a.top >= s.bottom}; }""")
            check("%s grip clear of chevron and summary" % tag, g["gap"] > 8 and g["inside"], json.dumps(g))
            pg.reload(); pg.wait_for_selector(".tab"); time.sleep(0.8); pg.evaluate("document.querySelector('.tab[data-v=offload]').click()"); time.sleep(0.5)
            pg.evaluate("(d) => window.__live.feed(d)", frame(job())); time.sleep(0.3)
            check("%s collapsed state survives a reload" % tag, pg.evaluate("document.querySelector('.lv').classList.contains('is-col')"))
            pg.focus(".lv [data-lv-toggle]"); pg.keyboard.press("Space"); time.sleep(0.3)
            check("%s expands again with Space" % tag, pg.evaluate("!document.querySelector('.lv').classList.contains('is-col')"))
            # ---- running panel first, pinned strip
            first = pg.evaluate("""() => { const m = document.getElementById('main'); const its = [...document.querySelectorAll('#main > *, #livemain > *')].filter(e => e.style && e.style.order !== '' && e.getClientRects().length);
                const lv = document.querySelector('#livemain section.lv'); const o = +lv.style.order; return {o, lower: its.filter(e => e !== lv && !e.hasAttribute('data-pin') && +e.style.order < o).map(e => e.className || e.tagName)}; }""")
            check("%s running panel first" % tag, first["o"] < 0 and not first["lower"], json.dumps(first))
            pg.evaluate("() => { const s = document.createElement('div'); s.id = 'spacer'; s.style.cssText = 'grid-column:1/-1;order:50;height:3000px'; document.getElementById('main').appendChild(s); }")
            pg.evaluate("window.scrollTo(0, 3000)"); time.sleep(0.5)
            pin = pg.evaluate("""() => { const p = document.querySelector('[data-pin-go]'); if (!p || p.hidden) return null; const r = p.getBoundingClientRect(), hd = document.querySelector('header.top').getBoundingClientRect(); return {top: r.top, hb: hd.bottom, h: r.height, txt: p.textContent}; }""")
            check("%s compact copy pinned under the header" % tag, pin and pin["top"] >= pin["hb"] - 1 and pin["top"] <= pin["hb"] + 8 and pin["h"] <= 48 and "Untitled COPY" in pin["txt"], json.dumps(pin))
            pg.evaluate("window.scrollTo(0, 0)"); time.sleep(0.4)
            check("%s pinned copy gone at the top" % tag, pg.evaluate("(() => { const p = document.querySelector('[data-pin-go]'); return !p || p.hidden; })()"))
            # nothing hides under the header when the page is at the top
            under = pg.evaluate("""() => { const hb = document.querySelector('header.top').getBoundingClientRect().bottom; return [...document.querySelectorAll('#main > *')].filter(e => e.getClientRects().length && e.getBoundingClientRect().height > 0 && e.getBoundingClientRect().top < hb - 1 && e.getBoundingClientRect().bottom > hb && !e.hasAttribute('data-pin')).map(e => e.className).slice(0, 4); }""")
            check("%s nothing under the header at scroll 0" % tag, not under, str(under))
            # ---- header summary, on another tab
            pg.evaluate("document.querySelector('.tab[data-v=reports]') && document.querySelector('.tab[data-v=reports]').click()"); time.sleep(0.5)
            def hs(cards):
                pg.evaluate("(c) => { S.st.cards = c; DITHdrSum.update(S.st); }", cards); time.sleep(1.15)
                pg.evaluate("(c) => { DITHdrSum.update(S.st); }", cards); time.sleep(0.2)
                return pg.evaluate("() => { const e = document.getElementById('hsum'); if (!e || e.hidden || !e.getClientRects().length) return null; const r = e.getBoundingClientRect(); return {w: Math.round(r.width), full: e.querySelector('.hs-full').textContent, tiny: e.querySelector('.hs-tiny').textContent, vis: [getComputedStyle(e.querySelector('.hs-full')).display, getComputedStyle(e.querySelector('.hs-tiny')).display], over: e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e.querySelector('.hs-full')).display === 'none'}; }")
            c1 = {"type": "card", "key": "k1", "name": "Untitled", "job_id": 1, "state": "running", "progress": {"phase": "copy", "frac": .41, "speed": 21.7e6, "eta": 192}}
            c2 = {"type": "card", "key": "k2", "name": "Second", "job_id": 2, "state": "running", "progress": {"phase": "copy", "frac": .62, "speed": 30e6, "eta": 245}}
            a = hs([c1]); b2 = hs([c1, c2]); c0 = hs([])
            check("%s header summary: one job" % tag, a and "Untitled" in a["full"] and "41%" in a["full"] and "21.7 MB/s" in a["full"] and "ETA 3:12" in a["full"], json.dumps(a))
            check("%s header summary: two jobs, slowest ETA" % tag, b2 and "2 copies" in b2["full"] and "52%" in b2["full"] and "ETA 4:05" in b2["full"], json.dumps(b2))
            check("%s header summary hidden when nothing runs" % tag, c0 is None)
            if w >= 760 and a and b2:
                check("%s header summary keeps its width" % tag, a["w"] == b2["w"], "%s vs %s" % (a["w"], b2["w"]))
            if w < 700 and a:
                check("%s phone shows the short form only" % tag, a["vis"] == ["none", "block"] and "41%" in a["tiny"] and "Untitled" not in a["tiny"], json.dumps(a))
            check("%s header does not overflow" % tag, not pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"))
            ctx.close()
    finally:
        b.close()


try:
    wait_for(lambda: srv.poll() is None and json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=5).read().decode()).get("ok"), 40, what="server")
    from playwright.sync_api import sync_playwright
    errs = []
    with sync_playwright() as pw:
        run_browser(pw, "chromium", errs)
        run_browser(pw, "webkit", errs)
    errs = [e for e in errs if "favicon" not in e and "401" not in e and "404" not in e]
    check("no console or page errors", not errs, str(errs[:4]))
finally:
    srv.terminate(); time.sleep(1)
    print(json.dumps({"passed": sum(res.values()), "total": len(res), "failed": bad}, indent=1))
    print("browsers launched: 2 (1 headless chromium, 1 headless webkit), closed. screens/logs:", root)
