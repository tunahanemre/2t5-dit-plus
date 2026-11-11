"""Copy A / Copy B chooser ALIGNMENT, for the DROPDOWN version. Headless page check, ONE Chromium, temp
profile, closed at the end; not collected by pytest. Renders the chooser (ui/choosers.js, DITChoosers.html) into the real page with known drives and checks: the select starts at the box title's left edge
and fills the box, it is as tall as every other field, the state line under it keeps ONE height in every state (nothing chosen, ready, connected-not-mounted with Mount, not plugged in), its text starts at the
same left edge, the footnote starts at the content edge, and at 390 px nothing overflows the box.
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


DRIVES = [{"key": "k1", "drive_id": 1, "name": "STUDIO-VAULT-A", "state": "ready", "plugged_in": True, "free": 2.67e12, "group": "backup", "mountable": False},
          {"key": "k2", "drive_id": 2, "name": "STUDIO-ARCHIVE-A", "state": "unmounted", "plugged_in": False, "free": 2.67e12, "free_is_last_known": True, "free_at": "2026-11-10", "group": "backup", "mountable": True},
          {"key": "k3", "drive_id": 3, "name": "STUDIO-ARCHIVE-B", "state": "absent", "plugged_in": False, "free": 1.2e12, "free_is_last_known": True, "free_at": "2026-11-09", "group": "backup", "mountable": False},
          {"key": "k4", "drive_id": None, "name": "STUDIO-VAULT-B", "role": "ignore", "state": "absent", "plugged_in": False, "free": 1.1e12, "free_is_last_known": True, "free_at": "2026-11-10", "group": "other", "needs_role": True}]
MOUNT = """(drives) => {
  S.st = Object.assign({}, S.st, {project: null, cards: [], settings: Object.assign({}, (S.st || {}).settings, {card_start: 'ask'})});
  let h = document.getElementById('chtest'); if (!h) { h = document.createElement('div'); h.id = 'chtest'; h.style.cssText = 'position:fixed;left:24px;top:80px;width:760px;z-index:9999;background:var(--bg)'; document.body.appendChild(h); }
  window.__drives = drives; h.innerHTML = DITChoosers.html({backup_choices: drives, other_known: 0});
}"""
PICK = """(v) => { const h = document.getElementById('chtest'); h.innerHTML = DITChoosers.html({backup_choices: window.__drives, other_known: 0}); }"""
MEASURE = """() => {
  const r = (e) => e.getBoundingClientRect();
  const boxes = [...document.querySelectorAll('#chtest .ch-box')].map((b) => {
    const t = r(b.querySelector(':scope>b')), s = r(b.querySelector('select')), st = r(b.querySelector('.ch-st')), stt = b.querySelector('.ch-st>span'), cur = r(b.querySelector('[data-ch-cur]'));
    return {titleL: t.left, selL: s.left, selR: s.right, selH: s.height, stH: st.height, stTL: stt ? r(stt).left : null, boxL: r(b).left, boxR: r(b).right, curL: cur.left, curR: cur.right, over: b.scrollWidth > b.clientWidth + 1};
  });
  const f = document.querySelector('#chtest [data-ch-auto]'), fs = getComputedStyle(f);
  return {boxes, footL: r(f).left + parseFloat(fs.paddingLeft), fieldH: r(document.querySelector('input, select:not(.ch-sel)') || document.body).height};
}"""
rig = Rig(PORT)
try:
    pg = rig.page(1440, 900, "dark")
    pg.evaluate(MOUNT, DRIVES); pg.wait_for_timeout(300)
    if shots:
        pg.locator("#chtest").screenshot(path=os.path.join(shots, "chooser-rest.png"))
    m = pg.evaluate(MEASURE); bx = m["boxes"]
    ok("two-boxes-two-selects", len(bx) == 2 and pg.locator("#chtest select").count() == 2 and pg.locator("#chtest .ch-b").count() == 0, bx)
    ok("select-left-equals-title-left", all(abs(b["selL"] - b["titleL"]) <= 1.5 for b in bx), [(b["titleL"], b["selL"]) for b in bx])
    ok("select-fills-the-box", all(abs(b["selR"] - b["curR"]) <= 1 and abs(b["selL"] - b["curL"]) <= 1 for b in bx), bx)
    ok("select-inside-box", all(b["selR"] <= b["boxR"] + .6 and b["selL"] >= b["boxL"] for b in bx), bx)
    ok("state-line-left-equals-title-left", all(abs(b["stTL"] - b["titleL"]) <= 1.5 for b in bx), [(b["titleL"], b["stTL"]) for b in bx])
    ok("footnote-left-equals-title-left", abs(m["footL"] - bx[0]["titleL"]) <= 1.5, (m["footL"], bx[0]["titleL"]))
    ok("select-as-tall-as-a-field", all(abs(b["selH"] - bx[0]["selH"]) < 0.6 for b in bx) and bx[0]["selH"] >= 30, bx[0]["selH"])
    # every state of the state line keeps ONE height
    heights = set()
    for key in ("", "k1", "k2", "k3"):
        pg.evaluate("(k) => { const h = document.getElementById('chtest'); S.st.project = null; window.__pickKey = k; }", key)
        if key:
            pg.evaluate("(k) => DITChoosers.assign(window.__drives.find((d) => d.key === k).drive_id, 'A')", key); pg.wait_for_timeout(250)
        hs = pg.evaluate("[...document.querySelectorAll('#chtest .ch-st')].map(e => Math.round(e.getBoundingClientRect().height * 10) / 10)")
        heights.update(hs)
        if shots and key == "k2": pg.locator("#chtest").screenshot(path=os.path.join(shots, "chooser-not-mounted.png"))
    ok("state-line-one-height-in-every-state", len(heights) == 1, heights)
    # narrow width: still aligned, nothing overflows the box
    pg.set_viewport_size({"width": 390, "height": 844}); pg.evaluate("document.getElementById('chtest').style.width='350px'"); pg.wait_for_timeout(250)
    n = pg.evaluate(MEASURE)["boxes"]
    ok("narrow-select-left-equals-title-left", all(abs(b["selL"] - b["titleL"]) <= 1.5 for b in n), n)
    ok("narrow-no-overflow", not any(b["over"] or b["selR"] > b["boxR"] + .6 for b in n), n)
    if shots:
        pg.locator("#chtest").screenshot(path=os.path.join(shots, "chooser-narrow.png"))
    ok("no-page-errors", not [e for e in pg.errs if "404" not in e], pg.errs[:3])
finally:
    rig.close()
fails = [k for k, v in T.items() if not v]
print(json.dumps({"ok": not fails, "checks": len(T), "failed": fails, "browser_instances": 1}, indent=1))
print("scratch (to delete):", rig.root, rig.vols)
sys.exit(1 if fails else 0)
