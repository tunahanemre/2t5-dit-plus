"""PROJECT FOLDERS UI against the REAL folder service (feature/folders merged in; not collected by pytest). Run it in a throwaway worktree that has both branches, never in a live checkout.
No mocks: the real server on the card-safety seed, ONE headless Chromium with a temp profile. Checks the contract the page was written against (docs/FOLDERS-API.md): Setup summary / legacy card,
the editor (tree from the real template or from_legacy, preview, problems by node id), a save with the real diff, templates (use / copy / delete), Create full tree, Use original layout,
the two console-error rules. usage: DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1 ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_folders_real.py      env UI_PORT (default 2846)"""
import json, os, re, sys, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig

PORT = int(os.environ.get("UI_PORT", "2846"))
T = {}


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


def names(pg):
    return pg.evaluate("[...document.querySelectorAll('#fo-tree .fo-row')].map(r => r.querySelector('.fo-nm') ? r.querySelector('.fo-nm').textContent : '')")


def settle(pg):
    pg.wait_for_timeout(450)
    for _ in range(60):
        if pg.evaluate("(() => { const d = DITFolders._state(); return !d || d.pending === false; })()"):
            break
        pg.wait_for_timeout(100)
    pg.wait_for_timeout(100)


def dlg_title(pg):
    return pg.evaluate("(() => { const d = [...document.querySelectorAll('.dlg')].pop(); return d ? d.querySelector('h2').textContent : null; })()")


def ask(pg, key):
    pg.locator('.dlg [data-ask="%s"]' % key).last.click(); pg.wait_for_timeout(200)


rig = Rig(PORT)


def _call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=180).read().decode())


rig.call = _call
try:
    st = rig.call("GET", "/state")
    pid = st["project"]["id"]
    ok("real: the state carries default_folder_template (the signal the page waits for)", "default_folder_template" in st["settings"], list(st["settings"])[:8])
    pg = rig.page()
    pg.evaluate("show('project')"); pg.wait_for_selector("#fo-sum", timeout=20000); pg.wait_for_timeout(600)
    s0 = pg.inner_text("#fo-sum")
    ok("real: a project without a structure shows the legacy card", "This project still uses its original folder layout." in s0 and "Switch to a folder structure..." in s0, s0)
    ok("real: the legacy card shows the template and an example path", "Example: " in s0 and re.search(r"Example: \S+/", s0) is not None, s0)
    pg.click("#fo-sum [data-fo=switch]"); pg.wait_for_selector("#fo-tree .fo-row", timeout=20000); settle(pg)
    nm = names(pg)
    ok("real: the editor opens with the original layout as a tree (from_legacy)", len(nm) >= 3 and pg.is_visible("#fo-legacy"), nm)
    ok("real: the preview answers with fixed folders and a landing path", "Created with the first offload" in pg.inner_text("#fo-pvb") and "Where this card goes" in pg.inner_text("#fo-pvb"), pg.inner_text("#fo-pvb")[:300])
    ok("real: no problems on the legacy tree", pg.inner_text("#fo-pl").strip() in ("No problems.",) or pg.inner_text("#fo-pc") == "0", pg.inner_text("#fo-pl"))
    # start from the built-in 2T5 template
    pg.click("[data-fo=tpl]"); pg.wait_for_selector("#fo-tpl.on"); pg.wait_for_timeout(400)
    ok("real: the template drawer lists 2T5 as built in", "2T5" in pg.inner_text("#fo-tl") and "Built in" in pg.inner_text("#fo-tl"), pg.inner_text("#fo-tl"))
    pg.click('#fo-tpl [data-t=use]'); settle(pg); pg.wait_for_timeout(400)
    tn = names(pg)
    ok("real: Use puts the 2T5 tree in the draft (00-ASSETs, 01-DOCs, 02-IMPORTs, 03-EXPORTs)", all(x in tn for x in ("00-ASSETs", "01-DOCs", "02-IMPORTs", "03-EXPORTs")), tn)
    ok("real: the live summary says 17 folders", "17 folders" in pg.inner_text("#fo-pvb") or "(17 folders)" in pg.inner_text("#fo-pvb"), pg.inner_text("#fo-pvb")[:120])
    ok("real: the preview shows the day and roll folder", re.search(r"D\d\d-\d\d-\d\d[A-Z]{3}/D\d\d-RV-[A-Z0-9]+-R\d\d", pg.inner_text("#fo-pvb")) is not None, pg.inner_text("#fo-pvb"))
    # a bad name: the problem comes back by node id and lands on the row
    pg.locator("#fo-tree .fo-row", has=pg.locator(".fo-nm", has_text="03-EXPORTs")).first.locator(".fo-fi").click()
    pg.keyboard.press("F2"); pg.keyboard.type("a/b"); pg.keyboard.press("Enter"); settle(pg)
    ok("real: a/b gives the service's message on its row and blocks Save", "cannot contain" in pg.inner_text("#fo-pl") and pg.locator("#fo-tree .fo-row.bad").count() == 1 and pg.get_attribute("#fo-save", "aria-disabled") == "true", pg.inner_text("#fo-pl"))
    ok("real: the first message is printed beside Save", "cannot contain" in pg.inner_text("#fo-st"), pg.inner_text("#fo-st"))
    pg.keyboard.press("F2"); pg.keyboard.type("03-EXPORTs"); pg.keyboard.press("Enter"); settle(pg)
    ok("real: fixing it clears the problem", pg.inner_text("#fo-pc") == "0" and pg.get_attribute("#fo-save", "aria-disabled") == "false", (pg.inner_text("#fo-pl"), pg.inner_text("#fo-st")))
    pg.click("#fo-save"); pg.wait_for_selector(".dlg"); ok("real: the save dialog opens", dlg_title(pg) == "Save structure", dlg_title(pg))
    ask(pg, "go"); pg.wait_for_timeout(900)
    j = rig.call("GET", "/foldertree/project/%s" % pid)
    ok("real: the structure is saved (revision, 2T5 started from, no longer legacy)", j.get("has_structure") and not j.get("legacy") and j.get("tree") and j["tree"].get("v") == 1, {k: j.get(k) for k in ("has_structure", "legacy", "rev", "started_from")})
    ok("real: the footer says Saved with Undo", "Saved. The next offload uses this structure." in pg.inner_text("#fo-st"), pg.inner_text("#fo-st"))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(500)
    sm = pg.inner_text("#fo-sum")
    ok("real: the summary card now says 17 folders, started from 2T5", "17 folders, started from 2T5" in sm, sm)
    # Create full tree: the real preview count
    pg.click("#fo-sum [data-fo=edit]"); pg.wait_for_selector("#fo-tree .fo-row", timeout=20000); settle(pg)
    pg.click("[data-fo=full]"); pg.wait_for_selector(".dlg", timeout=15000)
    ft = pg.evaluate("[...document.querySelectorAll('.dlg')].pop().innerText")
    ok("real: Create full tree says how many folders it adds (the service's count)", re.search(r"This adds (\d+) folders", ft) is not None, ft)
    ask(pg, "go"); pg.wait_for_timeout(900); settle(pg)
    j2 = rig.call("GET", "/foldertree/project/%s" % pid)
    ok("real: the full tree is saved as a new revision", j2["rev"] > j["rev"], (j["rev"], j2["rev"]))
    pg.click("[data-fo=full]"); pg.wait_for_timeout(700)
    ok("real: a second Create full tree adds nothing", pg.locator(".dlg").count() == 0 and "already has every folder" in pg.inner_text("#fo-st"), pg.inner_text("#fo-st"))
    # Save as template + delete it
    pg.click("[data-fo=tsave]"); pg.wait_for_selector(".dlg"); pg.fill("#fo-tn", "Real UI test"); pg.keyboard.press("Enter"); pg.wait_for_timeout(600)
    tl = rig.call("GET", "/foldertree/templates")
    mine = [t for t in tl["templates"] if t["name"] == "Real UI test"]
    ok("real: Save as template stored it", len(mine) == 1 and not mine[0]["builtin"], [t["name"] for t in tl["templates"]])
    pg.click("[data-fo=tpl]"); pg.wait_for_selector("#fo-tpl.on"); pg.click('#fo-tpl [data-tid="%s"]' % mine[0]["id"]); pg.click('#fo-tpl [data-t=del]'); pg.wait_for_selector(".dlg"); ask(pg, "yes"); pg.wait_for_timeout(600)
    ok("real: delete (POST .../delete) removed it", not [t for t in rig.call("GET", "/foldertree/templates")["templates"] if t["name"] == "Real UI test"])
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300); pg.keyboard.press("Escape"); pg.wait_for_timeout(500)
    # Use original layout
    pg.click("#fo-sum [data-fo=orig]"); pg.wait_for_selector(".dlg"); ask(pg, "go"); pg.wait_for_timeout(900)
    ok("real: Use original layout puts the legacy card back", "This project still uses its original folder layout." in pg.inner_text("#fo-sum"), pg.inner_text("#fo-sum"))
    ok("real: no console error", not [e for e in pg.errs if not re.search(r"status of (400|409|422)", e)], pg.errs)
    ok("real: no native dialog", not pg.dialogs, pg.dialogs)
finally:
    rig.close()
bad = [k for k, v in T.items() if not v]
print("\n%d checks, %d failed" % (len(T), len(bad)))
for b in bad:
    print("  FAILED:", b)
sys.exit(1 if bad else 0)
