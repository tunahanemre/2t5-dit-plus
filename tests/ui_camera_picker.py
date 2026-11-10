"""CAMERA MODEL PICKER (Add camera form, ui/modelpick.js). Headless page check, ONE Chromium, temp profile, closed at the end; not collected by pytest.
Renders the real resolveForm() of a project with no camera, then checks: name field, model field and both buttons share one row and one height; typing "fx" lists Sony FX3, FX6, FX9 under one brand
heading; the list opens as an overlay (nothing on the page moves); arrows / Enter pick, Esc closes; the picked model_id is stored and posted to /api/camera; free text that is not in the list
is still posted as the model (no id); the name placeholder offers the next free letter; every brand he shoots on is in the list.
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_camera_picker.py [SHOT_DIR]      env UI_PORT"""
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


MOUNT = """(cams) => {
  S.proj = Object.assign({}, S.proj, {cameras: cams});
  let h = document.getElementById('mptest'); if (!h) { h = document.createElement('div'); h.id = 'mptest'; h.style.cssText = 'position:fixed;left:24px;top:60px;width:900px;z-index:9000;background:var(--bg)'; document.body.appendChild(h); }
  h.innerHTML = resolveForm({job_id: 1});
}"""
ROW = """() => { const q = (s) => document.querySelector(s).getBoundingClientRect();
  return {name: q('#rf-new'), model: q('#rf-newm'), add: q('#mptest [data-a="rfaddcam"]'), cancel: q('#mptest [data-a="cancelform"]'), form: q('#mptest [data-form]'), ph: document.querySelector('#rf-new').placeholder}; }"""
PAGE = "(() => { const s = [...document.querySelectorAll('#mptest [data-form] > *, #mptest .row')].map((e) => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map((n) => Math.round(n * 10) / 10); }); const f = document.querySelector('#mptest [data-form]').getBoundingClientRect(); return [s, f.height, document.documentElement.scrollHeight]; })()"
rig = Rig(PORT)
try:
    posted = []
    def mock(pg):
        def cam(route):
            posted.append(json.loads(route.request.post_data or "{}"))
            route.fulfill(status=200, content_type="application/json", body='{"id": 99}')
        pg.route("**/api/camera", cam)
    pg = rig.page(1440, 900, "dark", mock=mock)
    pg.evaluate(MOUNT, [{"id": 1, "label": "Cam A"}, {"id": 2, "label": "Cam B"}]); pg.wait_for_timeout(200)
    pg.evaluate(MOUNT, []); pg.wait_for_timeout(200)
    r = pg.evaluate(ROW)
    ys = [round(r[k]["y"] + r[k]["height"] / 2, 1) for k in ("name", "model", "add", "cancel")]
    ok("one-row", max(ys) - min(ys) <= 1, ys)
    hs = {round(r[k]["height"], 1) for k in ("name", "model", "add", "cancel")}
    ok("equal-heights", len(hs) == 1, hs)
    ok("name-placeholder-first-letter", r["ph"] == "Cam A", r["ph"])
    nn = pg.evaluate("[DITModelPick.nextName([]), DITModelPick.nextName([{label:'Cam A'},{label:'cam b'}]), DITModelPick.nextName([{label:'Cam B'}])]")
    ok("name-placeholder-next-free-letter", nn == ["Cam A", "Cam C", "Cam A"], nn)
    before = pg.evaluate(PAGE)
    pg.click("#rf-newm"); pg.wait_for_selector("#mptest [role=option]")
    ok("opens-on-click-all-listed", pg.locator("#mptest [role=option]").count() >= 100, pg.locator("#mptest [role=option]").count())
    ok("combobox-aria", pg.get_attribute("#rf-newm", "role") == "combobox" and pg.get_attribute("#rf-newm", "aria-expanded") == "true" and pg.get_attribute("#rf-newm-list", "role") == "listbox")
    ok("open-moves-nothing", pg.evaluate(PAGE) == before, (before, pg.evaluate(PAGE)))
    lb = pg.evaluate("(() => { const l = document.querySelector('#rf-newm-list').getBoundingClientRect(), i = document.querySelector('#rf-newm').getBoundingClientRect(); return [l.top >= i.bottom - .5, getComputedStyle(document.querySelector('#rf-newm-list')).position]; })()")
    ok("list-is-an-overlay", lb == [True, "absolute"], lb)
    if shots:
        pg.screenshot(path=os.path.join(shots, "picker-open-all.png"), clip={"x": 0, "y": 40, "width": 900, "height": 520})
    brands = set(pg.evaluate("[...document.querySelectorAll('#rf-newm-list .mp-g')].map(e => e.textContent)"))
    need = {"ARRI", "RED", "Sony", "Canon", "Blackmagic Design", "Panasonic", "Nikon", "Fujifilm", "GoPro", "DJI", "Insta360", "Apple"}
    ok("every-brand-listed", need <= brands, need - brands)
    pg.fill("#rf-newm", "fx"); pg.wait_for_timeout(150)
    got = pg.evaluate("[...document.querySelectorAll('#rf-newm-list [role=option]')].map(e => e.textContent)")
    ok("fx-lists-sony-fx3-fx6-fx9", any("FX3" in g for g in got) and any("FX6" in g for g in got) and any("FX9" in g for g in got), got)
    ok("fx-grouped-under-brand", pg.evaluate("[...document.querySelectorAll('#rf-newm-list .mp-g')].map(e => e.textContent)")[0] == "Sony")
    ok("filter-is-narrow", len(got) < 15, len(got))
    if shots:
        pg.screenshot(path=os.path.join(shots, "picker-fx.png"), clip={"x": 0, "y": 40, "width": 900, "height": 420})
    pg.keyboard.press("ArrowDown"); pg.keyboard.press("ArrowDown")
    act = pg.evaluate("document.querySelector('#rf-newm').getAttribute('aria-activedescendant')")
    ok("arrows-move-active", bool(act) and pg.evaluate("document.getElementById(%s).getAttribute('aria-selected')" % json.dumps(act)) == "true" and act.endswith("o1"), act)
    pg.keyboard.press("Enter"); pg.wait_for_timeout(100)
    mid = pg.evaluate("document.querySelector('#rf-newm').dataset.modelId")
    ok("enter-picks-and-closes", bool(mid) and pg.get_attribute("#rf-newm-list", "hidden") is not None and pg.input_value("#rf-newm").startswith("Sony"), (mid, pg.input_value("#rf-newm")))
    pg.fill("#rf-newm", "Sony"); pg.wait_for_selector("#mptest [role=option]"); pg.keyboard.press("Escape"); pg.wait_for_timeout(80)
    ok("esc-closes", pg.get_attribute("#rf-newm-list", "hidden") is not None)
    # pick by mouse, then add: the id is posted
    pg.fill("#rf-newm", "alexa 35"); pg.wait_for_selector("#mptest [role=option]")
    pg.locator("#mptest [role=option]").first.click(); pg.wait_for_timeout(100)
    pg.fill("#rf-new", "Cam A")
    pg.click('#mptest [data-a="rfaddcam"]'); pg.wait_for_timeout(600)
    ok("picked-posts-model-id", bool(posted) and posted[-1].get("model_id", "").startswith("arri-alexa-35") and posted[-1]["brand"] == "ARRI" and posted[-1]["label"] == "Cam A", posted[-1:])
    # free text: not in the list, kept as the model, no id
    pg.evaluate(MOUNT, []); pg.wait_for_timeout(100)
    pg.fill("#rf-new", "Cam B"); pg.fill("#rf-newm", "My old Hi8 handycam"); pg.wait_for_selector("#mptest .mp-none"); pg.keyboard.press("Tab")
    pg.click('#mptest [data-a="rfaddcam"]'); pg.wait_for_timeout(600)
    ok("free-text-kept-as-model", posted[-1].get("model") == "My old Hi8 handycam" and not posted[-1].get("model_id"), posted[-1:])
    # picked, then edited by hand: the id is dropped, the text is kept
    pg.evaluate(MOUNT, []); pg.wait_for_timeout(100)
    pg.fill("#rf-new", "Cam C"); pg.fill("#rf-newm", "gopro hero13"); pg.wait_for_selector("#mptest [role=option]"); pg.locator("#mptest [role=option]").first.click()
    pg.keyboard.type(" modded"); pg.keyboard.press("Escape")
    pg.click('#mptest [data-a="rfaddcam"]'); pg.wait_for_timeout(600)
    ok("edited-after-pick-drops-id-keeps-text", "modded" in posted[-1].get("model", "") and not posted[-1].get("model_id"), posted[-1:])
    # narrow screen
    pg.set_viewport_size({"width": 390, "height": 844}); pg.evaluate(MOUNT, []); pg.evaluate("document.getElementById('mptest').style.width='360px'"); pg.wait_for_timeout(200)
    ok("narrow-no-page-overflow", pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), pg.evaluate("document.documentElement.scrollWidth"))
    ok("no-page-errors", not [e for e in pg.errs if "404" not in e], pg.errs[:3])
finally:
    rig.close()
fails = [k for k, v in T.items() if not v]
print(json.dumps({"ok": not fails, "checks": len(T), "failed": fails, "browser_instances": 1}, indent=1))
print("scratch (to delete):", rig.root, rig.vols)
sys.exit(1 if fails else 0)
