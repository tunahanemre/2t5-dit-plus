"""DRIVE CARD ALIGNMENT (Offload page, ui/app.js driveCard / otherCard, ui/calc.css). Headless page check, ONE Chromium, temp profile, closed at the end; not collected by pytest.
Renders three real cards with known data (an unassigned drive with Copy A/B holders and long button labels, an assigned drive, an unknown drive) and checks: the name, the status line and the first
button share one center line (within 1 px); the chip's left edge equals the name's left edge; the bar, the "free of" line and the note share one left edge and one width; the buttons of a card are one
width and one height, the same height on every card; a long label does not change a button's height; and the cards stay inside the page on a phone.
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_drivecard_align.py [SHOT_DIR]      env UI_PORT"""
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


MOUNT = """(w) => {
  S.ro = false;
  S.st = Object.assign({}, S.st, {project: {id: 1, name: 'T'}, cards: [{type: 'drive', role: 'A', drive_id: 9, name: 'STUDIO-ARCHIVE-A', key: 'd9'}, {type: 'drive', role: 'B', drive_id: 8, name: 'STUDIO-ARCHIVE-B', key: 'd8'}]});
  const base = {type: 'drive', attached: true, mount: '/Volumes/X', capacity: 8e12, free: 2.67e12, serial: 'S1', uuid: 'U1', other_projects: [], used_by: []};
  const cs = [Object.assign({}, base, {key: 'd1', drive_id: 1, name: 'STUDIO-VAULT-A', state: 'Unassigned'}),
              Object.assign({}, base, {key: 'd2', drive_id: 2, name: 'STUDIO-ARCHIVE-A', state: 'Assigned', role: 'A', free: 0.9e12}),
              {type: 'other', key: 'o1', name: 'Untitled', mount: '/Volumes/U', capacity: 1e12, why: 'Not a camera card'}];
  let h = document.getElementById('dctest'); if (!h) { h = document.createElement('div'); h.id = 'dctest'; document.body.appendChild(h); }
  h.style.cssText = 'position:absolute;left:' + (w < 500 ? 20 : 100) + 'px;top:70px;width:' + w + 'px;z-index:9000;background:var(--bg);display:grid;gap:12px';
  h.innerHTML = cs.map(render1).join('');
}"""
MEASURE = """() => [...document.querySelectorAll('#dctest .dc')].map((c) => {
  const r = (e) => e && e.getBoundingClientRect(), cy = (e) => { const b = r(e); return b.top + b.height / 2; };
  const nm = c.querySelector('h3 .nm'), chip = c.querySelector('h3 .chip'), st = c.querySelector('.ds > .state, .ds > .where'), first = c.querySelector('.foot .btn');
  const ds = c.querySelector('.ds'), bar = ds.querySelector('.bar'), free = ds.querySelector('.bar + .where'), note = ds.querySelector('.note');
  const btns = [...c.querySelectorAll('.foot .btn')].map((b) => { const q = r(b); return [Math.round(q.width * 10) / 10, Math.round(q.height * 10) / 10, Math.round(q.top * 10) / 10, Math.round(q.bottom * 10) / 10]; });
  return {key: c.dataset.key, nameC: cy(nm), stateC: cy(st), btnC: first ? cy(first) : null, nameL: r(nm).left, chipL: r(chip).left, chipT: r(chip).top, nameB: r(nm).bottom,
          bar: bar ? [r(bar).left, r(bar).width] : null, free: free ? [r(free).left, r(free).width] : null, note: note ? [r(note).left, r(note).width] : null, btns,
          right: r(c).right, w: innerWidth, h: r(c).height};
})"""
DX_LIST = {"drives": [
    {"key": "k1", "name": "STUDIO-VAULT-A", "attached": True, "capacity": 8e12, "files": 120345, "running": False, "kind": "backup drive", "last": {"finished": "2026-11-10T10:00:00", "added": 12}},
    {"key": "k2", "name": "A-very-long-drive-name-STUDIO-ARCHIVE-B-extra-long", "attached": False, "days_away": 9, "capacity": 2e12, "files": 5, "running": False, "kind": "card"},
    {"key": "k3", "name": "CARD-A001", "attached": True, "capacity": 5e11, "files": 800, "running": True, "kind": "card", "last": {"finished": "2026-11-09T10:00:00"}},
    {"key": "k4", "name": "OLD", "attached": False, "removed": True, "removed_at": "2026-11-01T10:00:00", "capacity": 1e12, "files": 3, "kind": "drive"}]}
rig = Rig(PORT)
try:
    pg = rig.page(1440, 900, "dark")
    pg.evaluate(MOUNT, 1100); pg.wait_for_timeout(300)
    cards = pg.evaluate(MEASURE)
    ok("three-cards", len(cards) == 3, cards)
    for c in cards:
        k = c["key"]
        ys = [y for y in (c["nameC"], c["stateC"], c["btnC"]) if y is not None]
        ok("first-line-centers-within-1px-" + k, max(ys) - min(ys) <= 1, (c["nameC"], c["stateC"], c["btnC"]))
        ok("chip-left-equals-name-left-" + k, abs(c["chipL"] - c["nameL"]) <= 1 and c["chipT"] >= c["nameB"] - 1, (c["chipL"], c["nameL"]))
        if c["bar"]:
            edges = [x for x in (c["bar"], c["free"], c["note"]) if x]
            ok("bar-free-note-one-left-and-width-" + k, all(abs(e[0] - edges[0][0]) <= 1 and abs(e[1] - edges[0][1]) <= 1 for e in edges), edges)
        if c["btns"]:
            ok("buttons-same-size-" + k, len({(b[0], b[1]) for b in c["btns"]}) == 1, c["btns"])
            gaps = {round(c["btns"][i + 1][2] - c["btns"][i][3], 1) for i in range(len(c["btns"]) - 1)}
            ok("buttons-even-gap-" + k, len(gaps) <= 1, gaps)
    ok("button-height-same-on-every-card", len({b[1] for c in cards for b in c["btns"]}) == 1, [c["btns"] for c in cards])
    ok("unassigned-has-long-labels", len(cards[0]["btns"]) == 3, cards[0]["btns"])
    if shots:
        pg.screenshot(path=os.path.join(shots, "drivecards-1440.png"), clip={"x": 80, "y": 50, "width": 1180, "height": 600})
    pg.evaluate(MOUNT, 640); pg.wait_for_timeout(250)
    mid = pg.evaluate(MEASURE)
    ok("mid-width-first-line-and-buttons", all(max(y for y in (c["nameC"], c["stateC"], c["btnC"]) if y) - min(y for y in (c["nameC"], c["stateC"], c["btnC"]) if y) <= 1 and len({(b[0], b[1]) for b in c["btns"]}) <= 1 for c in mid), mid)
    pg.set_viewport_size({"width": 390, "height": 844}); pg.evaluate(MOUNT, 340); pg.wait_for_timeout(250)
    ph = pg.evaluate(MEASURE)
    ok("phone-inside-page", all(c["right"] <= c["w"] + 1 for c in ph) and pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), [(c["right"], c["w"]) for c in ph])
    ok("phone-chip-under-name", all(abs(c["chipL"] - c["nameL"]) <= 1 for c in ph), [(c["chipL"], c["nameL"]) for c in ph])
    ok("phone-button-height-equal", len({b[1] for c in ph for b in c["btns"]}) == 1, [c["btns"] for c in ph])
    if shots:
        pg.screenshot(path=os.path.join(shots, "drivecards-390.png"), clip={"x": 0, "y": 40, "width": 390, "height": 800})
    ok("no-page-errors", not [e for e in pg.errs if "404" not in e], pg.errs[:3])
    # ---- the Drives tab (dx-card, ui/drives-tab.js): the SAME layout rules, with the list mocked
    off_name_x = pg.evaluate("(() => { const c = document.querySelector('#dctest .dc'); return Math.round((c.querySelector('h3 .nm').getBoundingClientRect().left - c.getBoundingClientRect().left) * 10) / 10; })()")
    pg.set_viewport_size({"width": 1440, "height": 1400})
    pd = rig.page(1440, 1400, "dark", mock=lambda p: p.route("**/api/index/drives*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(DX_LIST))))
    pd.evaluate("show('drives')"); pd.wait_for_selector(".dx-card", timeout=15000); pd.wait_for_timeout(800)
    DXM = """() => [...document.querySelectorAll('.dx-card')].map((c) => {
      const r = (e) => e && e.getBoundingClientRect(), cy = (e) => { const b = r(e); return b.top + b.height / 2; };
      const nm = c.querySelector('.dx-nm'), chip = c.querySelector('.dr-chips .chip'), st = c.querySelector('.dx-st'), first = c.querySelector('.dx-act .btn');
      const btns = [...c.querySelectorAll('.dx-act .btn')].filter((b) => !b.classList.contains('dx-one') && !b.closest('.dx-role')).map((b) => [Math.round(r(b).width * 10) / 10, Math.round(r(b).height * 10) / 10]);
      return {nameC: cy(nm), stateC: cy(st), btnC: cy(first), nameL: r(nm).left - r(c).left, chipL: r(chip).left - r(nm).left, h: Math.round(r(c).height * 10) / 10, btns, one: !!c.querySelector('.dx-one'), faL: r(c.querySelector('.dx-fa')).left, laL: r(c.querySelector('.dx-la')).left, stL: r(st).left};
    })"""
    dx = pd.evaluate(DXM)
    ok("dx-four-cards", len(dx) == 4, len(dx))
    ok("dx-first-line-centers-within-1px", all(max(c["nameC"], c["stateC"], c["btnC"]) - min(c["nameC"], c["stateC"], c["btnC"]) <= 1 for c in dx), [(c["nameC"], c["stateC"], c["btnC"]) for c in dx])
    ok("dx-chip-left-equals-name-left", all(abs(c["chipL"]) <= 1 for c in dx), [c["chipL"] for c in dx])
    ok("dx-name-starts-at-same-x-on-every-card", len({round(c["nameL"]) for c in dx}) == 1, [c["nameL"] for c in dx])
    ok("dx-name-x-equals-offload-card-name-x", abs(dx[0]["nameL"] - off_name_x) <= 1, (dx[0]["nameL"], off_name_x))
    ok("dx-middle-column-one-left-edge", all(abs(c["faL"] - c["laL"]) <= 1 and abs(c["faL"] - c["stL"]) <= 1 for c in dx), [(c["stL"], c["faL"], c["laL"]) for c in dx])
    ok("dx-buttons-same-size", len({tuple(b) for c in dx for b in c["btns"]}) == 1, [c["btns"] for c in dx])
    ok("dx-button-height-equals-offload-button-height", {b[1] for c in dx for b in c["btns"]} == {cards[0]["btns"][0][1]}, ([c["btns"] for c in dx][:1], cards[0]["btns"][:1]))
    ok("dx-every-card-same-height", len({c["h"] for c in dx}) == 1, [c["h"] for c in dx])
    if shots:
        pd.screenshot(path=os.path.join(shots, "dx-cards-1440.png"), clip={"x": 96, "y": 300, "width": 1344, "height": 820})
    pd.set_viewport_size({"width": 390, "height": 844}); pd.wait_for_timeout(300)
    ok("dx-phone-inside-page", pd.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), pd.evaluate("document.documentElement.scrollWidth"))
    ok("dx-no-page-errors", not [e for e in pd.errs if "404" not in e], pd.errs[:3])
finally:
    rig.close()
fails = [k for k, v in T.items() if not v]
print(json.dumps({"ok": not fails, "checks": len(T), "failed": fails, "browser_instances": 1}, indent=1))
print("scratch (to delete):", rig.root, rig.vols)
sys.exit(1 if fails else 0)
