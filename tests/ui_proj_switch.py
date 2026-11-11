"""PROJECT SWITCHER (header pill #proj, ui/projswitch.js). Headless page check, ONE Chromium, temp profile, closed at the end; not collected by pytest.
Creates several projects on the private test server, then checks (desktop and phone width): the pill names the active project and is a menu button; click opens a menu under it that lists every
project newest first with the active one checked; opening it moves nothing (header, tab row and page boxes unchanged); arrows move, Enter picks and the app switches project (POST /api/project/active);
Esc and an outside click close it and return focus; "New project..." goes to Setup and focuses the create field; Space/Enter on the pill opens it.
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_proj_switch.py [SHOT_DIR]      env UI_PORT"""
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


BOXES = "(sels) => sels.map(s => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(n => Math.round(n * 10) / 10); })"
SELS = [".app>.top", "#brand", "#proj", "#tabs", "#main", "#alerts-btn", "#theme"]


def same(a, b, tol=0.6):
    return [(i, x, y) for i, (x, y) in enumerate(zip(a, b)) if (x is None) != (y is None) or (x and any(abs(p - q) > tol for p, q in zip(x, y)))]


rig = Rig(PORT)
try:
    for n in ("2026-09-ZULU-OLD", "2026-11-ACME-SPOT", "2026-10-BRAVO-FILM"):
        rig.call("POST", "/project", {"name": n, "client": "X", "daily_gb": 100, "activate": False})
    pg = rig.page(1440, 900, "dark")
    act_name = lambda: pg.evaluate("S.st.project && S.st.project.name")
    first = act_name()
    ok("pill-names-active-project", first and first.split("-", 2)[-1] in pg.inner_text("#proj").replace("\n", ""), (first, pg.inner_text("#proj")))
    ok("pill-is-menu-button", pg.get_attribute("#proj", "aria-haspopup") == "menu" and pg.get_attribute("#proj", "aria-expanded") == "false")
    for w, h in ((1440, 900), (390, 844)):
        pg.set_viewport_size({"width": w, "height": h}); pg.wait_for_timeout(1800)
        base = pg.evaluate(BOXES, SELS); sy = pg.evaluate("document.documentElement.scrollHeight")
        pg.click("#proj .pj-caret"); pg.wait_for_selector("#pjmenu")
        names = pg.evaluate("[...document.querySelectorAll('#pjmenu [role=menuitemradio] .pj-n')].map(e => e.textContent)")
        ok("menu-lists-all-newest-first-%d" % w, len(names) >= 4 and names == sorted(names, reverse=True), names)
        checked = pg.evaluate("[...document.querySelectorAll('#pjmenu [aria-checked=true] .pj-n')].map(e => e.textContent)")
        ok("active-checked-%d" % w, checked == [act_name()], (checked, act_name()))
        ok("menu-roles-%d" % w, pg.get_attribute("#pjmenu", "role") == "menu" and pg.get_attribute("#proj", "aria-expanded") == "true" and pg.locator("#pjmenu [role=menuitem]").inner_text().startswith("New project"))
        ok("menu-ends-with-new-project-%d" % w, pg.evaluate("document.querySelector('#pjmenu').lastElementChild.hasAttribute('data-pj-new')"))
        ok("menu-no-jump-%d" % w, not same(base, pg.evaluate(BOXES, SELS)) and pg.evaluate("document.documentElement.scrollHeight") == sy, same(base, pg.evaluate(BOXES, SELS)))
        mb = pg.evaluate("(() => { const m = document.querySelector('#pjmenu').getBoundingClientRect(), p = document.querySelector('#proj').getBoundingClientRect(); return {top: m.top, pb: p.bottom, l: m.left, r: m.right, w: innerWidth, pos: getComputedStyle(document.querySelector('#pjmenu')).position}; })()")
        ok("menu-under-pill-inside-screen-%d" % w, mb["pos"] == "fixed" and mb["top"] >= mb["pb"] and mb["l"] >= 0 and mb["r"] <= mb["w"], mb)
        if shots:
            pg.screenshot(path=os.path.join(shots, "switcher-%d.png" % w), clip={"x": 0, "y": 0, "width": w, "height": min(h, 460)})
        pg.keyboard.press("Escape"); pg.wait_for_timeout(100)
        ok("esc-closes-and-refocuses-%d" % w, not pg.evaluate("!!document.getElementById('pjmenu')") and pg.evaluate("document.activeElement.id") == "proj")
        pg.keyboard.press("Enter"); pg.wait_for_selector("#pjmenu")
        ok("enter-on-pill-opens-%d" % w, True)
        pg.locator("#main").click(position={"x": w - 8 if w < 600 else 1200, "y": 2}, force=True); pg.wait_for_timeout(100)
        ok("outside-click-closes-%d" % w, not pg.evaluate("!!document.getElementById('pjmenu')"))
        ok("closed-no-jump-%d" % w, not same(base, pg.evaluate(BOXES, SELS)), same(base, pg.evaluate(BOXES, SELS)))
    # pick another project with the keyboard
    pg.set_viewport_size({"width": 1440, "height": 900}); pg.wait_for_timeout(200)
    pg.focus("#proj"); pg.keyboard.press("Space"); pg.wait_for_selector("#pjmenu")
    pg.keyboard.press("Home"); pg.keyboard.press("ArrowDown")
    target = pg.evaluate("document.activeElement.querySelector('.pj-n').textContent")
    pg.keyboard.press("Enter"); pg.wait_for_function("(t) => S.st.project && S.st.project.name === t", arg=target, timeout=10000); pg.wait_for_timeout(300)
    ok("pick-switches-project", act_name() == target, (act_name(), target))
    ok("pill-shows-new-name", target.split("-", 2)[-1] in pg.inner_text("#proj").replace("\n", ""), pg.inner_text("#proj"))
    ok("menu-closed-after-pick", not pg.evaluate("!!document.getElementById('pjmenu')"))
    # New project...
    pg.click("#proj .pj-caret"); pg.wait_for_selector("#pjmenu"); pg.click("#pjmenu [data-pj-new]")
    pg.wait_for_function("() => document.activeElement && document.activeElement.id === 'np'", timeout=10000)
    ok("new-project-focuses-create-field", pg.evaluate("document.body.dataset.view") == "project")
    # no project at all: the pill reads No project; the menu still opens with New project
    pg2 = rig.page(1440, 900, "dark")
    pg2.evaluate("S.st = Object.assign({}, S.st, {project: null})"); pg2.evaluate("document.getElementById('proj').textContent = 'No project'")
    pg2.click("#proj"); pg2.wait_for_selector("#pjmenu")
    ok("menu-opens-with-no-active-project", pg2.locator("#pjmenu [role=menuitem]").count() == 1 and pg2.locator("#pjmenu [aria-checked=true]").count() == 0)
    ok("no-page-errors", not [e for e in pg.errs + pg2.errs if "404" not in e], (pg.errs + pg2.errs)[:3])
finally:
    rig.close()
fails = [k for k, v in T.items() if not v]
print(json.dumps({"ok": not fails, "checks": len(T), "failed": fails, "browser_instances": 1}, indent=1))
print("scratch (to delete):", rig.root, rig.vols)
sys.exit(1 if fails else 0)
