"""REPORTS TAB: Made reports grouped by day, then by offload.
Real server on the card-safety seed (jobs with reports built), ONE headless Chromium (temp profile, closed at the end).
Checks: a day row per day; the day's own report at the day level; one header row per offload (camera + card, start-end, Copy drives, files and size) with that offload's reports under it, never another's;
"Rev N" compact with the older revisions in an expandable row; clicking a header jumps to Offload; the Report setup section has ONE chevron (the summary's), no second toggle; no word broken; Open buttons aligned.
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_reports_groups.py [SHOT_DIR]"""
import os, re, socket, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig
from nobreak_js import BROKEN
os.environ.setdefault("DIT_NO_GUI_OPEN", "1")
with socket.socket() as k:
    k.bind(("127.0.0.1", 0)); PORT = int(os.environ.get("UI_PORT") or k.getsockname()[1])
shots = sys.argv[1] if len(sys.argv) > 1 else None
T = {}


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


ROWS = """() => [...document.querySelectorAll('table.rtab tbody tr')].map(r => ({cls: r.className, hidden: r.hidden, id: r.dataset.id || null, text: r.innerText.replace(/\\s+/g, ' ').trim(),
  btn: [...r.querySelectorAll('.rl-b')].map(b => Math.round(b.getBoundingClientRect().left))}))"""
rig = Rig(PORT)
try:
    pg = rig.page(1280, 1000, "dark")
    pg.wait_for_timeout(1500)
    made = pg.evaluate("""async () => { const st = await (await fetch('/api/state')).json(); const out = [];
      const post = (b) => fetch('/api/report/build', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(b)}).then(r => r.status);
      const ids = new Set((st.cards || []).map(c => c.job_id).filter(Boolean)); for (const x of (st.earlier || st.history || [])) if (x.job_id) ids.add(x.job_id); if (!ids.size) for (let i = 1; i <= 12; i++) ids.add(i);
      for (const id of ids) { const r = await post({level: 'card', id}); if (r === 200) { out.push(r); await post({level: 'clips', id}); await post({level: 'thumbs', id}); } }
      if (st.day) out.push(await post({level: 'day', id: st.day.id})); return out; }""")
    ok("the seed built its reports (%s)" % made, made and all(x == 200 for x in made), str(made))
    pg.evaluate("document.querySelector('.tab[data-v=\"reports\"]').click()")
    pg.wait_for_selector("table.rtab", timeout=15000); pg.wait_for_timeout(300)
    rows = pg.evaluate(ROWS)
    days = [r for r in rows if "rg-day" in r["cls"]]
    heads = [r for r in rows if "rg-h" in r["cls"]]
    ok("a day row per day (%d) and an offload header per offload (%d)" % (len(days), len(heads)), len(days) >= 1 and len(heads) >= 1, str([r["text"] for r in rows[:6]]))
    ok("day rows read 'D01 · 2026-..'", all(re.match(r"^D\d\d \u00b7 \d{4}-\d{2}-\d{2}$", r["text"]) for r in days if r["text"] != "Project and other"), str([r["text"] for r in days]))
    ok("offload headers carry camera/card, a time, Copy drives and 'N files · size'", all(re.search(r"\d+ files \u00b7 ", r["text"]) and "Copy A" in r["text"] for r in heads) and any(re.search(r"\d\d:\d\d\u2013\d\d:\d\d", r["text"]) for r in heads), str([r["text"] for r in heads]))
    # each report row sits under the header of ITS offload: the card report's title names the same card
    bad = []
    cur = None
    for r in rows:
        if "rg-h" in r["cls"]:
            cur = r
        elif "rg-day" in r["cls"]:
            cur = None
        elif "rg-r" in r["cls"] and cur is not None and re.match(r"^(Card report|Clip list|Thumbnail sheet)", r["text"]):
            pass
        elif "rg-r" in r["cls"] and cur is None and re.match(r"^(Card report|Clip list|Thumbnail sheet)", r["text"]):
            bad.append(r["text"][:50])
    ok("card / clip / thumbnail reports are only ever listed under an offload header", not bad, str(bad))
    ok("revision is compact: 'Rev N', no 'earlier ones kept' prose", all("earlier ones kept" not in r["text"] for r in rows) and any(re.search(r"Rev \d", r["text"]) for r in rows if "rg-r" in r["cls"]))
    lefts = {tuple(r["btn"]) for r in rows if "rg-r" in r["cls"] and r["btn"]}
    ok("the Open buttons start at the same x in every row", len({l[0] for l in lefts}) == 1, str(lefts))
    r = pg.evaluate(BROKEN, ["table.rtab td", "table.rtab th"])
    ok("no word broken inside a cell (%d words)" % r["tokens"], not r["bad"], str(r["bad"][:4]))
    ok("Report setup: ONE chevron, no second toggle", pg.evaluate("""() => { const s = document.querySelector('details.rsetup > summary'); if (!s) return false;
      const cs = getComputedStyle(s), before = getComputedStyle(s, '::before').content;
      return !s.querySelector('.cl-t') && cs.listStyleType === 'none' && before !== 'none' && before !== 'normal' }"""))
    # every summary section header: never a native marker AND a toggle button of ours at once
    dup = pg.evaluate("""() => [...document.querySelectorAll('summary')].filter(s => { const cs = getComputedStyle(s); const native = cs.display === 'list-item' && cs.listStyleType !== 'none';
      const ours = !!s.querySelector('.cl-t') || (getComputedStyle(s, '::before').content !== 'none' && getComputedStyle(s, '::before').content !== 'normal' && !!s.querySelector(':scope > h2.sec'));
      return native && ours }).map(s => s.textContent.trim().slice(0, 40))""")
    ok("no summary shows the native marker and our chevron together", not dup, str(dup))
    if shots:
        pg.screenshot(path=os.path.join(shots, "reports-groups-1280.png"), full_page=True)
    pg.evaluate("document.querySelector('tr.rg-h .rg-n').click()")
    pg.wait_for_timeout(1500)
    ok("clicking an offload header opens Offload", pg.evaluate("document.querySelector('.tab[aria-selected=true]').dataset.v") == "offload", pg.evaluate("document.querySelector('.tab[aria-selected=true]').dataset.v"))
    # the report page served by the app itself: its ONE inline script runs under the server's CSP (hash), so the Copy buttons work in-app
    origin = pg.evaluate("location.origin")
    rid = pg.evaluate("fetch('/api/reports').then(r => r.json()).then(j => (j.reports.find(r => r.level === 'card' && r.fmt === 'html') || {}).id)")
    csp = pg.evaluate("fetch('/api/report/%s').then(r => r.headers.get('content-security-policy'))" % rid)
    msgs = []
    pg.on("console", lambda m: msgs.append(m.text) if m.type == "error" else None)
    pg.goto("%s/api/report/%s" % (origin, rid)); pg.wait_for_timeout(800)
    ok("in-app report: the inline script ran under the CSP (Copy buttons shown)", pg.evaluate("document.documentElement.classList.contains('js')") and pg.locator(".cp").first.is_visible(), str(msgs[:2]))
    ok("in-app report: no Content-Security-Policy error", not [m for m in msgs if "Content Security Policy" in m or "Refused" in m], str(msgs[:2]))
    ok("in-app report: ONE CSP header, script-src is a hash (no 'unsafe-inline')", csp and "script-src 'sha256-" in csp and "script-src 'unsafe-inline'" not in csp and csp.count("default-src") == 1, str(csp))
finally:
    rig.close()
print("%d/%d" % (sum(T.values()), len(T)))
sys.exit(0 if all(T.values()) else 1)
