"""Copy A / Copy B chooser ALIGNMENT. Headless page check, ONE Chromium, temp profile, closed at the end; not collected by pytest.
Renders the chooser (ui/choosers.js, DITChoosers.html) into the real page with known drives and checks: every row has the same height in every state (rest, hover, picked, unplugged, disabled),
the name and the meta text share one vertical center (within 1 px), the name's left edge equals the box title's left edge, the rows have an even gap and do not overlap, and the footnote starts at the
boxes' content edge. Run next to ui_no_jumps.py (same Rig).
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_chooser_align.py [SHOT_DIR]      env UI_PORT (default: a free port)"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig


def _free_port():
    import socket
    with socket.socket() as k:
        k.bind(("127.0.0.1", 0)); return k.getsockname()[1]


PORT = int(os.environ.get("UI_PORT") or _free_port())
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
T = {}


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


DRIVES = [{"drive_id": 1, "name": "STUDIO-VAULT-A", "plugged_in": True, "free": 2.67e12},
          {"drive_id": 2, "name": "STUDIO-ARCHIVE-A", "plugged_in": True, "free": 2.67e12},
          {"drive_id": 3, "name": "STUDIO-ARCHIVE-B", "plugged_in": False, "free": 1.2e12, "free_is_last_known": True, "free_at": "2026-11-09"}]
MOUNT = """(drives) => {
  S.st = Object.assign({}, S.st, {project: {id: 1, name: 'T'}, cards: [], settings: Object.assign({}, (S.st || {}).settings, {card_start: 'auto'})});
  let h = document.getElementById('chtest'); if (!h) { h = document.createElement('div'); h.id = 'chtest'; h.style.cssText = 'position:fixed;left:24px;top:80px;width:760px;z-index:9999;background:var(--bg)'; document.body.appendChild(h); }
  h.innerHTML = DITChoosers.html({backup_choices: drives, other_known: 0});
}"""
MEASURE = """() => {
  const r = (e) => e.getBoundingClientRect();
  const boxes = [...document.querySelectorAll('#chtest .ch-box')].map((b) => {
    const t = r(b.querySelector(':scope>b')), cur = r(b.querySelector('[data-ch-cur]'));
    const rows = [...b.querySelectorAll('.ch-b')].map((x) => { const rr = r(x), n = r(x.querySelector(':scope>b')), m = r(x.querySelector(':scope>.muted')); const cs = getComputedStyle(x);
      return {top: rr.top, bottom: rr.bottom, h: rr.height, nameL: n.left, nameC: n.top + n.height / 2, metaC: m.top + m.height / 2, metaR: m.right, rowR: rr.right, pt: parseFloat(cs.paddingTop), pb: parseFloat(cs.paddingBottom), bw: cs.borderLeftWidth}; });
    return {titleL: t.left, curL: cur.left, boxL: r(b).left, boxR: r(b).right, rows};
  });
  const f = document.querySelector('#chtest [data-ch-auto]'); const fs = getComputedStyle(f);
  return {boxes, footL: r(f).left + parseFloat(fs.paddingLeft)};
}"""
rig = Rig(PORT)
try:
    pg = rig.page(1440, 900, "dark")
    pg.evaluate(MOUNT, DRIVES); pg.wait_for_timeout(300)
    if shots:
        pg.locator("#chtest").screenshot(path=os.path.join(shots, "chooser-rest.png"))
    m = pg.evaluate(MEASURE)
    bx = m["boxes"]
    ok("two-boxes-three-rows", len(bx) == 2 and all(len(b["rows"]) == 3 for b in bx), bx)
    hs = {round(r["h"], 1) for b in bx for r in b["rows"]}
    ok("rows-equal-height", len(hs) == 1, hs)
    ok("rows-vertical-center-name-meta-1px", all(abs(r["nameC"] - r["metaC"]) <= 1 for b in bx for r in b["rows"]), [(r["nameC"], r["metaC"]) for b in bx for r in b["rows"]])
    ok("rows-equal-top-bottom-padding", all(r["pt"] == r["pb"] for b in bx for r in b["rows"]), [(r["pt"], r["pb"]) for b in bx for r in b["rows"]][:3])
    ok("name-left-equals-title-left", all(abs(r["nameL"] - b["titleL"]) <= 1 for b in bx for r in b["rows"]), [(b["titleL"], [r["nameL"] for r in b["rows"]]) for b in bx])
    ok("name-left-equals-no-drive-line-left", all(abs(r["nameL"] - b["curL"]) <= 1 for b in bx for r in b["rows"]), [(b["curL"], [r["nameL"] for r in b["rows"]]) for b in bx])
    gaps = {round(b["rows"][i + 1]["top"] - b["rows"][i]["bottom"], 1) for b in bx for i in range(2)}
    ok("rows-even-gap-no-overlap", len(gaps) == 1 and min(gaps) >= 4, gaps)
    ok("rows-and-meta-inside-box", all(r["rowR"] <= b["boxR"] + .6 and r["metaR"] <= b["boxR"] and r["nameL"] >= b["boxL"] for b in bx for r in b["rows"]), [(b["boxR"], [r["rowR"] for r in b["rows"]]) for b in bx])
    ok("meta-right-edges-aligned", len({round(r["metaR"] - r["rowR"], 1) for b in bx for r in b["rows"]}) == 1, [(r["metaR"], r["rowR"]) for b in bx for r in b["rows"]][:3])
    ok("footnote-left-equals-title-left", abs(m["footL"] - bx[0]["titleL"]) <= 1, (m["footL"], bx[0]["titleL"]))
    # states: hover, focus, picked, disabled must not change any row box
    base = [r["h"] for b in bx for r in b["rows"]]
    base_box = pg.evaluate("[...document.querySelectorAll('#chtest .ch-b')].map(e=>{const r=e.getBoundingClientRect();return [r.x,r.y,r.width,r.height]})")
    rows = pg.locator("#chtest .ch-b")
    for i in (0, 2):
        rows.nth(i).hover(); pg.wait_for_timeout(120)
        if shots and i == 0:
            pg.locator("#chtest").screenshot(path=os.path.join(shots, "chooser-hover.png"))
        ok("hover-row-%d-no-resize" % i, pg.evaluate("[...document.querySelectorAll('#chtest .ch-b')].map(e=>{const r=e.getBoundingClientRect();return [r.x,r.y,r.width,r.height]})") == base_box)
    pg.mouse.move(2, 2)
    pg.evaluate("document.querySelector('#chtest .ch-b').setAttribute('aria-pressed','true')"); pg.keyboard.press("Tab")
    ok("picked-and-focus-no-resize", pg.evaluate("[...document.querySelectorAll('#chtest .ch-b')].map(e=>{const r=e.getBoundingClientRect();return [r.x,r.y,r.width,r.height]})") == base_box)
    pg.evaluate("document.querySelectorAll('#chtest .ch-b').forEach(e=>e.disabled=true)")
    ok("disabled-no-resize", pg.evaluate("[...document.querySelectorAll('#chtest .ch-b')].map(e=>{const r=e.getBoundingClientRect();return [r.x,r.y,r.width,r.height]})") == base_box)
    # narrow width: one column, still aligned, nothing overflows the box
    pg.set_viewport_size({"width": 390, "height": 844}); pg.evaluate("document.getElementById('chtest').style.width='350px'"); pg.wait_for_timeout(200)
    n = pg.evaluate(MEASURE)
    ok("narrow-rows-equal-height", len({round(r["h"], 1) for b in n["boxes"] for r in b["rows"]}) == 1)
    ok("narrow-name-left-equals-title-left", all(abs(r["nameL"] - b["titleL"]) <= 1 for b in n["boxes"] for r in b["rows"]))
    ok("narrow-no-overflow", not pg.evaluate("[...document.querySelectorAll('#chtest .ch-b')].some(e=>e.scrollWidth>e.clientWidth+1)"))
    if shots:
        pg.locator("#chtest").screenshot(path=os.path.join(shots, "chooser-narrow.png"))
    ok("no-page-errors", not [e for e in pg.errs if "404" not in e], pg.errs[:3])
finally:
    rig.close()
fails = [k for k, v in T.items() if not v]
print(json.dumps({"ok": not fails, "checks": len(T), "failed": fails, "browser_instances": 1}, indent=1))
print("scratch (to delete):", rig.root, rig.vols)
sys.exit(1 if fails else 0)
