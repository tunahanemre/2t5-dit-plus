"""PROJECT FOLDERS UI (feature/folders-ui, spec v2 section 13). Headless page check, ONE Playwright Chromium with temp profiles, closed at the end; not collected by pytest.
The REAL server and UI run on the card-safety seed (tests/ui2_rig.py). The folder service is MOCKED on the page (tests/folders_mock.py) until feature/folders lands docs/FOLDERS-API.md.
Covers: the summary card (2T5, legacy), the editor drawer (roving-tabindex tree, Tab leaves it, Alt+arrows, rename, delete + Undo), the Problems panel, the non-live preview and its live summary,
token buttons at the cursor, templates (use, copy, delete, save as), Create full tree, the draft guard (project switch, close, 409 Show theirs / Keep mine), the save dialog, no layout jumps, a11y
(roles, names, focus trap, return focus, contrast, touch rows), Look A (radius 0, no left stripe, Dark and Light), no native dialog, no console error, the card identity, the Backup B choice.
Screenshots (dark and light, 1440 and 390) go to SHOT_DIR.
usage: DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1 ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_folders.py [SHOT_DIR]      env UI_PORT (default 2840)"""
import json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig
import folders_mock as FM

PORT = int(os.environ.get("UI_PORT", "2840"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
T = {}
BAD = []


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


BOXES = """(sels) => Object.fromEntries(sels.map(s => { const e = document.querySelector(s); if (!e) return [s, null]; const r = e.getBoundingClientRect();
  return [s, [Math.round(r.x*10)/10, Math.round(r.y*10)/10, Math.round(r.width*10)/10, Math.round(r.height*10)/10]]; }))"""
DOCBOXES = """(sels) => Object.fromEntries(sels.map(s => { const e = document.querySelector(s); if (!e) return [s, null]; const r = e.getBoundingClientRect();
  return [s, [Math.round(r.x*10)/10, Math.round((r.y + scrollY)*10)/10, Math.round(r.width*10)/10, Math.round(r.height*10)/10]]; }))"""      # page coordinates: a click scrolls the button into view (34 px here), which is not the tile moving
ED = [".fo-top .fo-bar", "#fo-note", ".fo-tb", "#fo-tree", ".fo-prob", "#fo-pv", ".fo-pvh", ".fo-foot", "#fo-save", ".fo-foot .btn"]
CONTRAST = """(sels) => {
  const cv = document.createElement('canvas'); cv.width = cv.height = 1; const cx = cv.getContext('2d', { willReadFrequently: true });
  const rgba = (c) => { cx.clearRect(0,0,1,1); cx.fillStyle = '#000'; cx.fillStyle = c; cx.fillRect(0,0,1,1); const d = cx.getImageData(0,0,1,1).data; return [d[0],d[1],d[2],d[3]/255]; };
  const over = (f, b) => [f[0]*f[3]+b[0]*(1-f[3]), f[1]*f[3]+b[1]*(1-f[3]), f[2]*f[3]+b[2]*(1-f[3]), 1];
  const bgOf = (e) => { const chain = []; for (let n = e; n; n = n.parentElement) { const c = rgba(getComputedStyle(n).backgroundColor); if (c[3] > 0) chain.push(c); if (c[3] >= 1) break; } let b = [10,10,10,1]; for (let i = chain.length - 1; i >= 0; i--) b = over(chain[i], b); return b; };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= .03928 ? v/12.92 : Math.pow((v+.055)/1.055, 2.4); }; return .2126*f(c[0])+.7152*f(c[1])+.0722*f(c[2]); };
  return sels.map((s) => { const e = document.querySelector(s); if (!e) return [s, null]; const bg = bgOf(e), fg = over(rgba(getComputedStyle(e).color), bg); const a = lum(fg), b = lum(bg); return [s, Math.round((Math.max(a,b)+.05)/(Math.min(a,b)+.05)*100)/100]; });
}"""
LOOKA = """() => {
  const bad = [], circle = (e) => /(^|\\s)(sdot|dot|ring)(\\s|$)/.test(String(e.className && e.className.baseVal !== undefined ? e.className.baseVal : e.className || ''));
  const scan = document.querySelectorAll('.fo-dwr *, #fo-sum, #fo-sum *, .dlg-bg *, .fo-fail, .fo-fail *, .cardid');
  const chk = (e, cs, tag) => {
    for (const k of ['borderTopLeftRadius','borderTopRightRadius','borderBottomLeftRadius','borderBottomRightRadius']) if (parseFloat(cs[k]) > 0 && !circle(e)) { bad.push(['radius', tag, e.className]); break; }
    const l = parseFloat(cs.borderLeftWidth) * (cs.borderLeftStyle !== 'none'), r = parseFloat(cs.borderRightWidth) * (cs.borderRightStyle !== 'none');
    if (l > r + 0.4 && !(e.classList && e.classList.contains('dw-panel'))) bad.push(['left-stripe', tag, e.className]);
    if (/inset\\s+[1-9]/.test(cs.boxShadow) && /inset\\s+[1-9]\\d*px\\s+0/.test(cs.boxShadow)) bad.push(['inset-shadow', tag, e.className]);
  };
  scan.forEach((e) => { const cs = getComputedStyle(e); chk(e, cs, e.tagName); for (const ps of ['::before','::after']) { const p = getComputedStyle(e, ps); if (p.content !== 'none' && p.content !== 'normal') chk(e, p, e.tagName + ps); } });
  return bad;
}"""
A11Y = """() => {
  const out = []; const root = document.querySelector('#fo-dwr .dw-panel'); if (!root) return ['no drawer'];
  root.querySelectorAll('button').forEach((b) => { const n = (b.getAttribute('aria-label') || b.textContent || '').trim(); if (!n) out.push('button without a name: ' + b.className); });
  root.querySelectorAll('input,select,textarea').forEach((i) => { if (!(i.labels && i.labels.length) && !i.getAttribute('aria-label')) out.push('field without a label: ' + (i.id || i.className)); });
  const lb = root.getAttribute('aria-labelledby'); if (!lb || !document.getElementById(lb) || !document.getElementById(lb).textContent.trim()) out.push('dialog not named');
  if (root.getAttribute('role') !== 'dialog' || root.getAttribute('aria-modal') !== 'true') out.push('dialog role');
  return out;
}"""


def abs_box(pg, sel):
    """the box in page coordinates (scroll added), so a scroll by a click is not a jump"""
    return pg.evaluate("(s) => { const r = document.querySelector(s).getBoundingClientRect(); return [Math.round((r.x + scrollX)*10)/10, Math.round((r.y + scrollY)*10)/10, Math.round(r.width*10)/10, Math.round(r.height*10)/10]; }", sel)


def boxes(pg, sels=ED):
    return pg.evaluate(BOXES, sels)


def same(a, b, tol=0.6):
    bad = []
    for k in a:
        x, y = a[k], b.get(k)
        if x is None and y is None:
            continue
        if x is None or y is None or any(abs(p - q) > tol for p, q in zip(x, y)):
            bad.append((k, x, y))
    return bad


def names(pg):
    return pg.evaluate("[...document.querySelectorAll('#fo-tree .fo-row')].map(r => r.querySelector('.fo-nm') ? r.querySelector('.fo-nm').textContent : (r.querySelector('.fo-in') ? r.querySelector('.fo-in').value : ''))")


def snap(pg):
    """the structure of the draft (names, nested), independent of what is expanded"""
    return pg.evaluate("JSON.stringify(DITFolders._state().tree.map(function f(n) { return [n.name, n.children.map(f)]; }))")


def settle(pg, extra=60):
    pg.wait_for_timeout(450)
    for _ in range(40):
        if pg.evaluate("(() => { const d = DITFolders._state(); return !d || d.pending === false; })()"):
            break
        pg.wait_for_timeout(100)
    pg.wait_for_timeout(extra)


def discard(pg):
    """Discard is off while the draft is clean"""
    if pg.locator("[data-fo=discard]").is_enabled():
        pg.click("[data-fo=discard]")
    settle(pg)


def pick(pg, name):
    """select a row by its name (clicking the folder icon never starts a rename)"""
    pg.evaluate("""(n) => { const r = [...document.querySelectorAll('#fo-tree .fo-row')].find(x => { const e = x.querySelector('.fo-nm'); return e && e.textContent === n; }); r.querySelector('.fo-fi').scrollIntoView({block:'nearest'}); }""", name)
    pg.locator("#fo-tree .fo-row", has=pg.locator(".fo-nm", has_text=re.compile("^" + re.escape(name) + "$"))).first.locator(".fo-fi").click()


def rename(pg, old, new):
    pick(pg, old)
    pg.keyboard.press("F2")
    pg.keyboard.type(new)
    pg.keyboard.press("Enter")
    settle(pg)


def active_in(pg, sel):
    return pg.evaluate("(s) => !!document.activeElement && !!document.activeElement.closest(s)", sel)


def dlg_title(pg):
    return pg.evaluate("(() => { const d = [...document.querySelectorAll('.dlg')].pop(); return d ? d.querySelector('h2').textContent : null; })()")


def dlg_text(pg):
    return pg.evaluate("(() => { const d = [...document.querySelectorAll('.dlg')].pop(); return d ? d.innerText : ''; })()")


def ask_click(pg, key):
    pg.locator('.dlg [data-ask="%s"]' % key).last.click()
    pg.wait_for_timeout(150)


def open_editor(pg):
    pg.evaluate("show('project')")
    pg.wait_for_selector("#fo-sum [data-fo=edit]", timeout=15000)
    pg.click("#fo-sum [data-fo=edit]")
    pg.wait_for_selector("#fo-tree .fo-row", timeout=15000)
    settle(pg, 200)


def close_editor_clean(pg):
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(250)


def newpage(rig, width, height, theme, touch=False, mock=None):
    from playwright.sync_api import sync_playwright
    if rig.pw is None:
        rig.pw = sync_playwright().start(); rig.browser = rig.pw.chromium.launch(headless=True)
    ctx = rig.browser.new_context(viewport={"width": width, "height": height}, color_scheme=theme, reduced_motion="reduce", has_touch=touch, is_mobile=touch)
    pg = ctx.new_page(); pg.errs = []; pg.dialogs = []
    pg.on("console", lambda m: m.type == "error" and pg.errs.append(m.text))
    pg.on("pageerror", lambda e: pg.errs.append(str(e)))
    pg.on("dialog", lambda d: (pg.dialogs.append(d.message), d.dismiss()))
    pg.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-theme','%s')}catch(e){}" % theme)
    if mock:
        mock(pg)
    pg.goto("http://127.0.0.1:%d/" % rig.port)
    pg.wait_for_selector("body[data-view]", state="attached", timeout=30000)
    pg.wait_for_timeout(900)
    return pg


def real_errors(pg):
    return [e for e in pg.errs if not re.search(r"status of (400|409|422|500)", e)]


def count_browsers():
    """browser (main) processes started by THIS run: descendants of this python, Chromium without --type (other sessions' browsers are not counted)"""
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True).stdout.splitlines()
    kids, cmd = {}, {}
    for l in out:
        parts = l.strip().split(None, 2)
        if len(parts) < 3:
            continue
        pid_, ppid_, c = int(parts[0]), int(parts[1]), parts[2]
        kids.setdefault(ppid_, []).append(pid_); cmd[pid_] = c
    mine, todo = set(), [os.getpid()]
    while todo:
        x = todo.pop()
        for k in kids.get(x, []):
            if k not in mine:
                mine.add(k); todo.append(k)
    return len([k for k in mine if "--user-data-dir" in cmd.get(k, "") and "--type=" not in cmd.get(k, "") and "chrom" in cmd.get(k, "").lower()])


rig = Rig(PORT)


def _call(method, path, body=None):
    """the rig's call with a longer timeout (the box can be busy: project creation took more than 30 s once)"""
    import urllib.request
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=180).read().decode())


rig.call = _call
try:
    pid = rig.call("GET", "/state")["project"]["id"]
    lp = rig.call("POST", "/project", {"name": "2026-11-LEGACY", "client": "T", "daily_gb": 100}).get("id")
    rig.call("POST", "/project/active", {"id": pid})
    ids = {p["name"]: p["id"] for p in rig.call("GET", "/projects")["projects"]}
    lp = ids.get("2026-11-LEGACY", lp)
    mock = FM.Mock(pid, legacy_pid=lp)
    CARDS = [FM.mk_card(7, choice=FM.role_choice()), FM.mk_card(8, name="NO_NAME", state="done", serial="", kind="none")]

    def mocks(p):
        FM.install(p, mock); FM.card_overlay(p, lambda: CARDS)

    pg = newpage(rig, 1440, 900, "dark", mock=mocks)
    ok("rig: one real project and a legacy one", pid and lp and pid != lp, (pid, lp))

    # ---------------------------------------------------------------- summary card
    pg.evaluate("show('project')")
    pg.wait_for_selector("#fo-sum [data-fo=edit]", timeout=15000)
    pg.wait_for_timeout(1200)
    sb = {"#fo-sum": abs_box(pg, "#fo-sum")}
    txt = pg.inner_text("#fo-sum")
    ok("summary: '17 folders, started from 2T5'", "17 folders, started from 2T5" in txt, txt)
    ok("summary: Edit folders button", pg.locator("#fo-sum [data-fo=edit]").inner_text() == "Edit folders")
    ok("summary: the intro sentence", "These are the folders every backup drive gets for this project. Each card then goes into its own day and roll folders." in txt)
    ok("summary: the old Destination folders wizard is gone from Setup", pg.locator("#r-wiz").count() == 0)
    ok("summary: not a native dialog button, Use original layout offered", pg.locator("#fo-sum [data-fo=orig]").count() == 1)

    # ---------------------------------------------------------------- camera name for folders (slug)
    ok("slug: one field per camera with the real label", pg.locator("#fo-sum input[data-cam]").count() == 2 and "Camera name for folders" in pg.inner_text("#fo-sum"))
    ok("slug: the field and its button sit on one row (fieldrow)", pg.locator("#fo-sum .fr .fr-c input[data-cam] ~ .btn").count() == 2)
    ok("slug: the locked camera says why, in view", "Locked after its first offload." in pg.inner_text("#fo-cs-11-h") and pg.input_value("#fo-cs-11") == "BMD6K", pg.inner_text("#fo-cs-11-h"))
    pg.fill("#fo-cs-12", "sd-688 x")
    ok("slug: typing keeps only uppercase A-Z and 0-9", pg.input_value("#fo-cs-12") == "SD688X", pg.input_value("#fo-cs-12"))
    pg.fill("#fo-cs-12", "BMD6K"); pg.click('#fo-sum [data-fo=slug][data-cam="12"]'); pg.wait_for_timeout(300)
    ok("slug: a name another camera uses is refused beside the field", "Another camera already uses BMD6K" in pg.inner_text("#fo-cs-12-h") and pg.input_value("#fo-cs-12") == "BMD6K", pg.inner_text("#fo-cs-12-h"))
    pg.fill("#fo-cs-12", "SD688"); pg.click('#fo-sum [data-fo=slug][data-cam="12"]'); pg.wait_for_timeout(500)
    ok("slug: a free name is saved and the field says so", mock.cams[1]["slug"] == "SD688" and "Saved." in pg.inner_text("#fo-cs-12-h") and pg.input_value("#fo-cs-12") == "SD688", pg.inner_text("#fo-cs-12-h"))
    pg.fill("#fo-cs-11", "BMD6KX"); pg.click('#fo-sum [data-fo=slug][data-cam="11"]'); pg.wait_for_selector(".dlg")
    ok("slug: changing a locked name asks in a dialog with the service's sentence", "has offloads. A new name starts a new folder name; old folders stay." in dlg_text(pg) and not pg.dialogs, dlg_text(pg))
    ask_click(pg, "no")
    ok("slug: Keep puts the old name back and changes nothing", pg.input_value("#fo-cs-11") == "BMD6K" and mock.cams[0]["slug"] == "BMD6K")
    pg.fill("#fo-cs-11", "BMD6KX"); pg.click('#fo-sum [data-fo=slug][data-cam="11"]'); pg.wait_for_selector(".dlg"); ask_click(pg, "go"); pg.wait_for_timeout(500)
    ok("slug: Change name sends confirm and saves", mock.cams[0]["slug"] == "BMD6KX" and any(c[1] == "/camera/11/slug" and c[2].get("confirm") is True for c in mock.calls))
    mock.cams[0]["slug"] = "BMD6K"; mock.cams[1]["slug"] = None
    pg.evaluate("show('project')"); pg.wait_for_selector("#fo-sum [data-fo=edit]", timeout=15000); pg.wait_for_timeout(500)

    # ---------------------------------------------------------------- editor opens
    pg.click("#fo-sum [data-fo=edit]")
    pg.wait_for_selector("#fo-tree .fo-row", timeout=15000)
    settle(pg, 900)
    ok("editor: a dialog named Project folders", pg.evaluate("(() => { const p = document.querySelector('#fo-dwr .dw-panel'); return p.getAttribute('role') === 'dialog' && document.getElementById(p.getAttribute('aria-labelledby')).textContent === 'Project folders'; })()"))
    ok("editor: the standing note is visible", "Saving changes nothing on your drives. The next offload creates any new folders. Files already offloaded stay where they are." in pg.inner_text("#fo-note") and pg.is_visible("#fo-note"))
    ok("editor: the tree is role=tree with 17 fixed folders in the preview", pg.get_attribute("#fo-tree", "role") == "tree" and "Created with the first offload (17 folders)" in pg.inner_text("#fo-pvb"), pg.inner_text("#fo-pvb")[:200])
    ok("editor: preview shows D01-10-15OCT/D01-RV-BMD6K-R01", "D01-10-15OCT/D01-RV-BMD6K-R01" in pg.inner_text("#fo-pvb"))
    ok("editor: preview shows the next day, other camera", "Next day, other camera" in pg.inner_text("#fo-pvb") and "D02-10-16OCT/D02-RV-CAMB-R01" in pg.inner_text("#fo-pvb"))
    ok("editor: live summary says 'Preview updated. 17 folders. 0 problems.'", pg.inner_text("#fo-live") == "Preview updated. 17 folders. 0 problems.", pg.inner_text("#fo-live"))
    ok("editor: Save is aria-disabled with the reason printed beside it", pg.get_attribute("#fo-save", "aria-disabled") == "true" and pg.inner_text("#fo-st").strip() == "No changes to save." and pg.get_attribute("#fo-save", "aria-describedby") == "fo-st", pg.inner_text("#fo-st"))
    ok("editor: Save reads 'Save...'", pg.inner_text("#fo-save") == "Save...")
    ok("editor: the 2T5 tree has the 17 role-correct folders (footage, sound, photos badges)", pg.locator("#fo-tree .fo-bd.role").count() == 3 and pg.locator("#fo-tree .fo-bd", has_text="Footage").count() == 1)
    ok("editor: day and roll rows say 'Changes per card'", pg.locator("#fo-tree .fo-bd", has_text="Changes per card").count() == 6)
    base_names = names(pg)
    base_snap = snap(pg)

    # ---------------------------------------------------------------- tree keyboard
    ok("tree: exactly one tab stop (roving tabindex)", pg.locator("#fo-tree .fo-row[tabindex='0']").count() == 1)
    pick(pg, "00-ASSETs")
    ok("tree: a click selects and focuses the row", active_in(pg, "#fo-tree .fo-row") and pg.get_attribute("#fo-tree .fo-row.sel", "aria-selected") == "true")
    pg.keyboard.press("ArrowDown")
    ok("tree: Down moves to the next visible row", pg.evaluate("document.activeElement.querySelector('.fo-nm').textContent") == "00-VIDEOs")
    pg.keyboard.press("ArrowLeft")
    ok("tree: Left collapses an open folder", pg.get_attribute("#fo-tree .fo-row.sel", "aria-expanded") == "false" and len(names(pg)) == len(base_names) - 2)
    pg.keyboard.press("ArrowRight")
    ok("tree: Right opens it again", pg.get_attribute("#fo-tree .fo-row.sel", "aria-expanded") == "true")
    pg.keyboard.press("ArrowRight")
    ok("tree: Right on an open folder goes to its first child", pg.evaluate("document.activeElement.querySelector('.fo-nm').textContent") == "{day_dir}")
    pg.keyboard.press("ArrowLeft"); pg.keyboard.press("ArrowLeft")
    ok("tree: Left on a closed child goes to the parent", pg.evaluate("document.activeElement.querySelector('.fo-nm').textContent") in ("00-VIDEOs", "00-ASSETs"))
    pg.keyboard.press("End")
    ok("tree: End goes to the last row", pg.evaluate("document.activeElement.querySelector('.fo-nm').textContent") == "03-EXPORTs")
    pg.keyboard.press("Home")
    ok("tree: Home goes to the first row", pg.evaluate("document.activeElement.querySelector('.fo-nm').textContent") == "{project}")
    pick(pg, "03-EXPORTs")
    pg.keyboard.press("Tab")
    ok("tree: Tab leaves the tree (no trap)", not active_in(pg, "#fo-tree") and active_in(pg, ".fo-dwr .dw-panel"))
    pg.keyboard.press("Shift+Tab")
    ok("tree: Shift+Tab comes back to the one tab stop", active_in(pg, "#fo-tree .fo-row[tabindex='0']"))
    pg.keyboard.press("Shift+Tab")
    ok("tree: Shift+Tab again leaves backwards to the toolbar", active_in(pg, ".fo-tb"))
    pick(pg, "03-EXPORTs")
    pg.keyboard.press("F2")
    ok("tree: F2 swaps the row into an input", pg.locator("#fo-tree .fo-in").count() == 1 and active_in(pg, ".fo-in"))
    pg.keyboard.type("zzz-cancelled"); pg.keyboard.press("Escape")
    ok("tree: Esc cancels the rename, the drawer stays open", snap(pg) == base_snap and pg.locator("#fo-dwr.on").count() == 1 and active_in(pg, "#fo-tree .fo-row"))
    pg.keyboard.press("Enter"); pg.keyboard.type("03-EXPORTS-NEW"); pg.keyboard.press("Enter")
    ok("tree: Enter renames, focus returns to the row", "03-EXPORTS-NEW" in names(pg) and active_in(pg, "#fo-tree .fo-row"))
    ok("tree: Save now enabled, no problem", (settle(pg), pg.get_attribute("#fo-save", "aria-disabled"))[1] == "false" and pg.inner_text("#fo-st").strip() == "Ready to save.", pg.inner_text("#fo-st"))
    pick(pg, "03-EXPORTS-NEW"); pg.keyboard.press("F2"); pg.keyboard.type("03-EXPORTs"); pg.keyboard.press("Enter"); settle(pg)
    ok("tree: renaming back makes it clean again", pg.get_attribute("#fo-save", "aria-disabled") == "true")
    pick(pg, "01-DOCs")
    pg.keyboard.press("Alt+ArrowDown"); pg.wait_for_timeout(120)
    ok("tree: Alt+Down reorders and announces the position", snap(pg) != base_snap and pg.inner_text("#fo-sr") == "Moved down. Position 3 of 4." and active_in(pg, "#fo-tree .fo-row"), pg.inner_text("#fo-sr"))
    pg.keyboard.press("Alt+ArrowUp"); pg.wait_for_timeout(120)
    ok("tree: Alt+Up moves it back", snap(pg) == base_snap and pg.inner_text("#fo-sr") == "Moved up. Position 2 of 4.", pg.inner_text("#fo-sr"))
    pick(pg, "03-EXPORTs")
    pg.keyboard.press("Alt+ArrowRight"); pg.wait_for_timeout(120)
    ok("tree: Alt+Right indents under the folder above", pg.get_attribute("#fo-tree .fo-row.sel", "aria-level") == "3" and pg.inner_text("#fo-sr").startswith("Indented under 02-IMPORTs"), pg.inner_text("#fo-sr"))
    pg.keyboard.press("Alt+ArrowLeft"); pg.wait_for_timeout(120)
    ok("tree: Alt+Left outdents", pg.get_attribute("#fo-tree .fo-row.sel", "aria-level") == "2" and pg.inner_text("#fo-sr").startswith("Outdented"), pg.inner_text("#fo-sr"))
    pg.keyboard.press("Delete")
    gone = "03-EXPORTs" not in names(pg)
    ok("tree: Delete removes the folder and offers Undo in the footer", gone and pg.locator("[data-fo-undo]").count() == 1 and "Deleted 03-EXPORTs" in pg.inner_text("#fo-st"), pg.inner_text("#fo-st"))
    pg.click("[data-fo-undo]")
    ok("tree: Undo brings it back in the same place", snap(pg) == base_snap)
    pg.keyboard.press("Alt+ArrowDown")
    pg.wait_for_timeout(100)
    ok("tree: Alt+Down on the last row is announced, nothing moves", snap(pg) == base_snap and "Already last" in pg.inner_text("#fo-sr"), pg.inner_text("#fo-sr"))
    pick(pg, "00-ASSETs")
    pg.click("[data-fo=add]")
    ok("tree: Add folder puts a new row in rename mode after the selected one", pg.locator("#fo-tree .fo-in").count() == 1 and active_in(pg, ".fo-in"))
    pg.keyboard.press("Escape")
    ok("tree: Esc on a new empty row removes it", snap(pg) == base_snap)
    pick(pg, "02-IMPORTs"); pg.click("[data-fo=sub]"); pg.keyboard.type("04-NEW"); pg.keyboard.press("Enter"); settle(pg)
    ok("tree: Add subfolder adds a child and opens its parent", "04-NEW" in names(pg) and pg.evaluate("(() => { const r = [...document.querySelectorAll('#fo-tree .fo-row')].find(x => x.querySelector('.fo-nm').textContent === '04-NEW'); return r.getAttribute('aria-level'); })()") == "3")
    discard(pg)
    ok("tree: Discard restores the saved tree", snap(pg) == base_snap and pg.get_attribute("#fo-save", "aria-disabled") == "true")
    close_editor_clean(pg); open_editor(pg)          # a fresh editor: everything expanded the way it loads

    # ---------------------------------------------------------------- problems
    pb0 = boxes(pg)
    rename(pg, "03-EXPORTs", "bad/name")
    settle(pg)
    probs = pg.inner_text("#fo-pl")
    ok("problems: a bad name shows one line in the Problems panel", "A folder name cannot contain" in probs and pg.locator("#fo-pl .fo-pr").count() == 1, probs)
    ok("problems: the count chip says 1", pg.inner_text("#fo-pc") == "1")
    ok("problems: the row is aria-invalid with a Problem badge (text, not color alone)", pg.evaluate("(() => { const r = [...document.querySelectorAll('#fo-tree .fo-row')].find(x => x.getAttribute('aria-invalid') === 'true'); return !!r && r.querySelector('[data-pb]').textContent.trim() === 'Problem'; })()"))
    ok("problems: nothing is printed under the rows (no inline error text in the tree)", pg.evaluate("[...document.querySelectorAll('#fo-tree .note, #fo-tree [role=alert], #fo-tree .fo-err')].length") == 0)
    ok("problems: Save stays aria-disabled and the reason is beside it", pg.get_attribute("#fo-save", "aria-disabled") == "true" and pg.inner_text("#fo-st").strip() == 'A folder name cannot contain / \\ : * ? " < > |.', pg.inner_text("#fo-st"))
    ok("problems: no layout shift of header, note, tree, panel, preview, footer", not same(pb0, boxes(pg)), same(pb0, boxes(pg)))
    pg.click("#fo-save", force=True)
    ok("problems: pressing the disabled Save moves focus to the first problem", active_in(pg, "#fo-pl .fo-pr"))
    pg.keyboard.press("Enter")
    ok("problems: a problem line focuses its row", active_in(pg, "#fo-tree .fo-row.bad") and pg.evaluate("document.activeElement.getAttribute('aria-selected')") == "true")
    ok("problems: live summary counts the problem", (pg.wait_for_timeout(1000), "1 problem" in pg.inner_text("#fo-live"))[1], pg.inner_text("#fo-live"))
    rename(pg, "bad/name", "00-assets"); settle(pg)
    ok("problems: two siblings equal ignoring case", "Two folders here are called" in pg.inner_text("#fo-pl"), pg.inner_text("#fo-pl"))
    rename(pg, "00-assets", "03-EXPORTs"); settle(pg)
    ok("problems: fixing it clears the panel ('No problems.')", pg.inner_text("#fo-pl").strip() == "No problems." and pg.inner_text("#fo-pc") == "0")
    # footage role removed: a whole-structure problem
    pick(pg, "{roll_dir}")
    # the first {roll_dir} row is under 00-VIDEOs (footage)
    pg.click("[data-fo=details]")
    pg.wait_for_selector("#fo-dtl.on")
    pg.select_option("#fo-dr", "")
    settle(pg)
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(200)
    ok("problems: a structure problem has no row ('Mark one folder for camera footage.')", "Mark one folder for camera footage." in pg.inner_text("#fo-pl") and pg.locator("#fo-tree .fo-row.bad").count() == 0, pg.inner_text("#fo-pl"))
    pg.click("#fo-pl .fo-pr"); ok("problems: a structure problem line sends focus into the tree", active_in(pg, "#fo-tree"))
    discard(pg)
    # preview error
    mock.fail_preview = True
    rename(pg, "03-EXPORTs", "03-EXPORTS2"); settle(pg)
    ok("problems: a preview that cannot run is a problem line and blocks Save", "The preview could not run" in pg.inner_text("#fo-pl") and pg.get_attribute("#fo-save", "aria-disabled") == "true")
    mock.fail_preview = False
    rename(pg, "03-EXPORTS2", "03-EXPORTs"); settle(pg)
    ok("problems: the preview recovers", pg.inner_text("#fo-pl").strip() == "No problems.")

    # ---------------------------------------------------------------- preview is not live; the live summary only fires on a count change
    ok("preview: the region is labeled, focusable and not a live region", pg.get_attribute("#fo-pv", "aria-label") == "Preview" and pg.get_attribute("#fo-pv", "tabindex") == "0" and pg.evaluate("!document.getElementById('fo-pv').closest('[aria-live]')"))
    ok("preview: a separate short message is the live one", pg.get_attribute("#fo-live", "aria-live") == "polite" and pg.get_attribute("#fo-live", "role") == "status")
    pg.evaluate("document.getElementById('fo-live').textContent = 'SENTINEL'")
    rename(pg, "03-EXPORTs", "03-DELIVER"); settle(pg); pg.wait_for_timeout(1100)
    ok("preview: a rename (same counts) does not speak", pg.inner_text("#fo-live") == "SENTINEL", pg.inner_text("#fo-live"))
    ok("preview: ... but the preview itself shows the new name", "03-DELIVER" in pg.inner_text("#fo-pvb"))
    pick(pg, "02-IMPORTs"); pg.click("[data-fo=sub]"); pg.keyboard.type("04-NEW"); pg.keyboard.press("Enter"); settle(pg); pg.wait_for_timeout(1100)
    ok("preview: a new folder changes the count and the message follows (~800 ms)", pg.inner_text("#fo-live") == "Preview updated. 18 folders. 0 problems.", pg.inner_text("#fo-live"))

    # ---------------------------------------------------------------- example card (the job param of the preview)
    ok("preview: an 'Example card' select starts on the sample card", pg.input_value("#fo-job") == "" and "Sample card" in pg.inner_text("#fo-job") and "(job 7)" in pg.inner_text("#fo-job"))
    pg.select_option("#fo-job", "7"); settle(pg)
    ok("preview: choosing a real card sends its job id with the preview", any(c[1] == "/preview" and c[2].get("job") == 7 for c in mock.calls))
    pg.select_option("#fo-job", ""); settle(pg)

    # ---------------------------------------------------------------- details drawer and tokens
    pb1 = boxes(pg)
    pick(pg, "04-NEW"); pg.click("[data-fo=details]"); pg.wait_for_selector("#fo-dtl.on"); pg.wait_for_timeout(150)
    ok("details: a nested drawer named Folder details opens over the editor", pg.evaluate("document.getElementById('fo-dtl-h').textContent") == "Folder details" and active_in(pg, "#fo-dtl"))
    ok("details: opening it moves nothing in the editor", not same(pb1, boxes(pg)), same(pb1, boxes(pg)))
    ok("details: the pieces are grouped, More pieces collapsed", pg.locator("#fo-dtl .fo-more[open]").count() == 0 and pg.locator("#fo-dtl .tokb", has_text="Day folder").count() == 1 and pg.locator("#fo-dtl .tokb", has_text="Roll folder").count() == 1 and pg.locator("#fo-dtl .fo-tg2").count() == 1 and pg.locator("#fo-dtl .fo-more .tokb", has_text="Scene").count() == 1)
    pg.fill("#fo-dn", "ab")
    pg.evaluate("(() => { const i = document.getElementById('fo-dn'); i.focus(); i.setSelectionRange(1, 1); })()")
    pg.click('#fo-dtl [data-ins="{roll_dir}"]')
    ok("details: a piece goes in at the cursor", pg.input_value("#fo-dn") == "a{roll_dir}b", pg.input_value("#fo-dn"))
    ok("details: focus stays in the name field after a piece", active_in(pg, "#fo-dn") or pg.evaluate("document.activeElement.id") == "fo-dn")
    settle(pg)
    ok("details: the row follows the name and shows 'Changes per card'", "a{roll_dir}b" in names(pg) and pg.locator("#fo-tree .fo-row.sel .fo-bd", has_text="Changes per card").count() == 1)
    pg.fill("#fo-dn", "x/y"); settle(pg)
    ok("details: typing a bad name moves nothing (problem line only)", not same(pb1, boxes(pg)) and "cannot contain" in pg.inner_text("#fo-pl"), same(pb1, boxes(pg)))
    pg.fill("#fo-dn", "04-NEW"); settle(pg)
    pg.check("#fo-dl"); settle(pg)
    ok("details: the created-with-the-first-card switch shows its badge", pg.locator("#fo-tree .fo-row.sel .fo-bd", has_text="Created with the first card").count() == 1)
    pg.uncheck("#fo-dl")
    pg.keyboard.press("Escape"); pg.wait_for_timeout(250)
    ok("details: Esc closes the nested drawer only; the editor stays and focus is back on the row", pg.locator("#fo-dtl").count() == 0 and pg.locator("#fo-dwr.on").count() == 1 and active_in(pg, "#fo-tree .fo-row"))
    discard(pg)

    # ---------------------------------------------------------------- templates
    pg.click('[data-fo=tpl]'); pg.wait_for_selector("#fo-tpl.on"); pg.wait_for_timeout(200)
    tl = pg.inner_text("#fo-tl")
    ok("templates: 2T5 (built in) and the user template are listed, the fragment is not", "2T5" in tl and "Built in" in tl and "Documentary" in tl and "2T5-FULL" not in tl, tl)
    ok("templates: a read-only preview of the selected one", "00-ASSETs" in pg.inner_text("#fo-tp") and "Built in. It cannot be changed" in pg.inner_text("#fo-tp"))
    ok("templates: Delete is off for the built-in one", pg.locator('#fo-tpl [data-t=del]').is_disabled())
    pg.click('#fo-tpl [data-tid="t-doc"]')
    ok("templates: selecting is solid cyan (aria-selected) and previews it", pg.get_attribute('#fo-tpl [data-tid="t-doc"]', "aria-selected") == "true" and "00-RUSHES" in pg.inner_text("#fo-tp") and not pg.locator('#fo-tpl [data-t=del]').is_disabled())
    pg.click('#fo-tpl [data-tid="t-2t5"]'); pg.click('#fo-tpl [data-t=copy]'); pg.wait_for_timeout(300)
    ok("templates: Make my own copy adds a user template", "My 2T5" in pg.inner_text("#fo-tl") and any(c[0] == "POST" and c[1] == "/templates" for c in mock.calls))
    pg.click('#fo-tpl [data-t=del]'); pg.wait_for_selector(".dlg")
    ok("templates: delete asks in a dialog (never a native confirm)", dlg_title(pg) == "Delete this template?" and not pg.dialogs)
    ask_click(pg, "yes"); pg.wait_for_timeout(250)
    ok("templates: deleted from the list", "My 2T5" not in pg.inner_text("#fo-tl"))
    pg.click('#fo-tpl [data-tid="t-doc"]'); pg.click('#fo-tpl [data-t=use]'); pg.wait_for_timeout(400); settle(pg)
    ok("templates: Use on a clean draft replaces the tree at once and closes the drawer", "00-RUSHES" in names(pg) and pg.locator("#fo-tpl").count() == 0 and "Started from Documentary" in pg.inner_text("#fo-st"), (names(pg), pg.inner_text("#fo-st")))
    ok("templates: the preview follows the new tree", "00-RUSHES" in pg.inner_text("#fo-pvb") and "00-CAMs/D01-10-15OCT/D01-RV-BMD6K-R01" in pg.inner_text("#fo-pvb") or "00-RUSHES/00-CAMs/D01-10-15OCT/D01-RV-BMD6K-R01" in pg.inner_text("#fo-pvb"), pg.inner_text("#fo-pvb")[:300])
    pg.click('[data-fo=tpl]'); pg.wait_for_selector("#fo-tpl.on"); pg.click('#fo-tpl [data-tid="t-2t5"]'); pg.click('#fo-tpl [data-t=use]'); pg.wait_for_selector(".dlg")
    ok("templates: Use on a dirty draft asks before it replaces", dlg_title(pg) == "Replace your changes?")
    ask_click(pg, "no"); pg.wait_for_timeout(200)
    ok("templates: Keep editing keeps the draft and the template drawer", "00-RUSHES" in names(pg) and pg.locator("#fo-tpl.on").count() == 1)
    pg.click('#fo-tpl [data-t=use]'); pg.wait_for_selector(".dlg"); ask_click(pg, "yes"); settle(pg, 200)
    ok("templates: Replace applies the 2T5 tree again", snap(pg) == base_snap and pg.locator("#fo-tpl").count() == 0)
    discard(pg)
    pg.click('[data-fo=tsave]'); pg.wait_for_selector(".dlg")
    ok("templates: Save as template opens an in-page dialog with a field and a button on one row", dlg_title(pg) == "Save as template" and pg.locator(".dlg .fr .fr-c #fo-tn").count() == 1 and pg.locator(".dlg .fr .fr-c .btn.pri").count() == 1)
    pg.click(".dlg .fr .btn.pri"); pg.wait_for_timeout(150)
    ok("templates: an empty name is refused beside the field", "1 to 40" in pg.inner_text("#fo-tn-h") and pg.locator(".dlg").count() == 1)
    pg.fill("#fo-tn", "Merzigo copy"); pg.keyboard.press("Enter"); pg.wait_for_timeout(300)
    ok("templates: saved, dialog closed, message in the footer", pg.locator(".dlg").count() == 0 and "Saved as template Merzigo copy." in pg.inner_text("#fo-st") and any(c[0] == "POST" and c[1] == "/templates" and c[2].get("name") == "Merzigo copy" for c in mock.calls))

    # ---------------------------------------------------------------- create full tree
    pg.click("[data-fo=full]"); pg.wait_for_selector(".dlg")
    ok("full tree: the dialog says how many folders it adds (51)", "This adds 51 folders to this project." in dlg_text(pg) and "created on the drives with the next offload" in dlg_text(pg), dlg_text(pg))
    ask_click(pg, "no")
    ok("full tree: Cancel changes nothing", pg.locator(".dlg").count() == 0 and not any(c[1].endswith("/full") and not (c[2] or {}).get("preview") for c in mock.calls))
    pg.click("[data-fo=full]"); pg.wait_for_selector(".dlg"); ask_click(pg, "go"); pg.wait_for_timeout(400); settle(pg)
    ok("full tree: one click adds the AI and export folders (68 folders)", "(68 folders)" in pg.inner_text("#fo-pvb"), pg.inner_text("#fo-pvb")[:120])
    ok("full tree: 04-AI is collapsed by default and the new revision is the saved one", pg.get_attribute("#fo-tree .fo-row:has(.fo-nm:text-is('04-AI'))", "aria-expanded") == "false" and pg.get_attribute("#fo-save", "aria-disabled") == "true")
    pg.click("[data-fo=full]"); pg.wait_for_timeout(500)
    ok("full tree: idempotent, a second click says nothing is left to add and asks nothing", pg.locator(".dlg").count() == 0 and "already has every folder of the full 2T5 structure" in pg.inner_text("#fo-st"), pg.inner_text("#fo-st"))
    mock.p[str(pid)]["tree"] = FM.t2t5(); mock.p[str(pid)]["rev"] = 3

    # ---------------------------------------------------------------- draft guard, save dialog, 409
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    open_editor(pg)
    rename(pg, "03-EXPORTs", "03-DELIVER")
    pick(pg, "02-IMPORTs"); pg.click("[data-fo=sub]"); pg.keyboard.type("04-NEW"); pg.keyboard.press("Enter"); settle(pg)
    pg.select_option("#fo-proj", str(lp)); pg.wait_for_selector(".dlg")
    ok("guard: switching project with unsaved changes asks (Keep editing / Discard / Save...)", dlg_title(pg) == "You have unsaved folder changes." and all(pg.locator('.dlg [data-ask="%s"]' % k).count() == 1 for k in ("keep", "discard", "save")), dlg_title(pg))
    ask_click(pg, "keep"); pg.wait_for_timeout(150)
    ok("guard: Keep editing keeps the draft and puts the select back", "04-NEW" in names(pg) and pg.input_value("#fo-proj") == str(pid))
    pg.click('#fo-dwr [data-fo=close]'); pg.wait_for_selector(".dlg")
    ok("guard: closing the drawer with unsaved changes asks too", dlg_title(pg) == "You have unsaved folder changes.")
    ask_click(pg, "keep"); pg.wait_for_timeout(100)
    pg.keyboard.press("Escape"); pg.wait_for_selector(".dlg")
    ok("guard: Esc asks as well", dlg_title(pg) == "You have unsaved folder changes.")
    ask_click(pg, "keep")
    # save dialog
    pg.click("#fo-save", force=True); pg.wait_for_selector(".dlg")
    sd = dlg_text(pg)
    ok("save dialog: counts Added / Renamed / Moved / Removed", "Added: 1. Renamed: 1. Moved: 0. Removed: 0." in sd, sd)
    ok("save dialog: lists the names and the standing sentence", "04-NEW" in sd and "03-EXPORTs to 03-DELIVER" in sd and "Renamed, moved and removed folders stay on the drives with their files. New offloads use the new names." in sd, sd)
    ok("save dialog: the button is 'Save structure'", pg.locator('.dlg [data-ask="go"]').inner_text() == "Save structure")
    ask_click(pg, "no")
    # role moves in the dialog: footage moved from 00-VIDEOs to 01-PHOTOs, photos left without a folder
    discard(pg)
    pick(pg, "{roll_dir}")
    pg.click("[data-fo=details]"); pg.wait_for_selector("#fo-dtl.on"); pg.select_option("#fo-dr", ""); pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
    pg.locator("#fo-tree .fo-row", has=pg.locator(".r-stills")).first.locator(".fo-fi").click()
    pg.click("[data-fo=details]"); pg.wait_for_selector("#fo-dtl.on"); pg.select_option("#fo-dr", "footage"); pg.keyboard.press("Escape"); settle(pg)
    pg.click("#fo-save", force=True); pg.wait_for_selector(".dlg"); sd = dlg_text(pg)
    ok("save dialog: role moves are listed (Footage and Photos)", "Role moves" in sd and "Footage:" in sd and "Photos:" in sd and "to none" in sd and "01-PHOTOs" in sd, sd)
    ask_click(pg, "no"); discard(pg)
    pg.check("#fo-reset"); settle(pg)
    ok("options: 'Reset roll count each day' makes the draft changeable", pg.get_attribute("#fo-save", "aria-disabled") == "false")
    pg.uncheck("#fo-reset"); settle(pg)
    ok("options: unchecking it makes the draft clean again", pg.get_attribute("#fo-save", "aria-disabled") == "true")
    pg.check("#fo-reset"); settle(pg); pg.click("#fo-save", force=True); pg.wait_for_selector(".dlg"); ask_click(pg, "go"); pg.wait_for_timeout(400)
    ok("options: the setting goes out with the save (roll_reset_daily)", any(c[0] == "POST" and c[1] == "/project/%s" % pid and c[2].get("roll_reset_daily") is True for c in mock.calls))
    mock.p[str(pid)]["tree"] = FM.t2t5(); mock.p[str(pid)]["rev"] = 3; mock.p[str(pid)]["roll"] = False
    close_editor_clean(pg); open_editor(pg)
    # populated + merge in the dialog
    discard(pg)
    rename(pg, "00-VIDEOs", "00-VIDEO-NEW")           # the first one is under 00-ASSETs and populated (4 offloads)
    pg.click("#fo-save", force=True); pg.wait_for_selector(".dlg"); sd = dlg_text(pg)
    ok("save dialog: a rename shows in the counts", "Renamed: 1" in sd and "00-VIDEOs to 00-VIDEO-NEW" in sd, sd)
    ask_click(pg, "go"); pg.wait_for_selector(".dlg"); sd = dlg_text(pg)
    ok("after saving: a rename of a populated folder says how many offloads are in it (the service answers it with the save)", "4 offloads are in this folder. Its files stay there." in sd and "00-ASSETs/00-VIDEOs" in sd, sd)
    ask_click(pg, "ok"); pg.wait_for_timeout(200)
    mock.p[str(pid)]["tree"] = FM.t2t5(); mock.p[str(pid)]["rev"] = 3; mock.p[str(pid)]["populated"] = {"00-ASSETs/00-VIDEOs": 4}
    close_editor_clean(pg); open_editor(pg)
    pick(pg, "01-DOCs"); pg.keyboard.press("Delete"); settle(pg)           # a name that is free again: the renamed folder takes the old folder's name
    rename(pg, "03-EXPORTs", "01-docs")
    pg.click("#fo-save", force=True); pg.wait_for_selector(".dlg")
    ok("save dialog: a name equal to an existing one warns it merges (ignoring case)", "This name matches a folder that already exists. New offloads will go into it." in dlg_text(pg), dlg_text(pg))
    ask_click(pg, "no")
    discard(pg)
    # 409 flow
    rename(pg, "03-EXPORTs", "03-DELIVER")
    pg.click("#fo-save", force=True); pg.wait_for_selector(".dlg")
    theirs = FM.copy.deepcopy(mock.p[str(pid)]["tree"]["nodes"]); theirs.append(FM.N("04-THEIRS"))          # somebody else added one folder (same ids as ours)
    mock.conflict_next = theirs
    ask_click(pg, "go"); pg.wait_for_selector(".dlg")
    ok("409: 'The structure was changed elsewhere.' with Show theirs / Keep mine, draft kept", dlg_title(pg) == "The structure was changed elsewhere." and pg.locator('.dlg [data-ask="theirs"]').inner_text() == "Show theirs" and pg.locator('.dlg [data-ask="mine"]').inner_text() == "Keep mine" and "03-DELIVER" in names(pg), dlg_title(pg))
    ask_click(pg, "theirs"); pg.wait_for_timeout(300); settle(pg)
    ok("409: Show theirs loads the other version with a way back", "04-THEIRS" in names(pg) and "03-DELIVER" not in names(pg) and pg.locator("[data-fo-undo]").count() == 1)
    pg.click("[data-fo-undo]"); settle(pg)
    ok("409: Undo brings my version back", "03-DELIVER" in names(pg) and "04-THEIRS" not in names(pg))
    pg.click("#fo-save", force=True); pg.wait_for_selector(".dlg"); mock.conflict_next = FM.copy.deepcopy(theirs); ask_click(pg, "go"); pg.wait_for_selector(".dlg")
    ask_click(pg, "mine"); pg.wait_for_timeout(500)
    st = mock.p[str(pid)]
    ok("409: Keep mine saves over it with the new revision", any(c[0] == "POST" and c[1] == "/project/%s" % pid and c[2].get("expect_rev") == st["rev"] - 1 for c in mock.calls) and "03-DELIVER" in [n["name"] for n in st["tree"]["nodes"]], (st["rev"], [n["name"] for n in st["tree"]["nodes"]]))
    ok("save: the footer says 'Saved. The next offload uses this structure.' with Undo", "Saved. The next offload uses this structure." in pg.inner_text("#fo-st") and pg.locator("[data-fo-undo]").count() == 1, pg.inner_text("#fo-st"))
    ok("save: Save goes back to disabled (clean)", (settle(pg), pg.get_attribute("#fo-save", "aria-disabled"))[1] == "true")
    pg.click("[data-fo-undo]"); pg.wait_for_timeout(500); settle(pg)
    ok("save: Undo re-saves the previous structure ('Undone. The previous structure is back.')", "03-EXPORTs" in names(pg) and "Undone. The previous structure is back." in pg.inner_text("#fo-st") and "03-EXPORTs" in [n["name"] for n in mock.p[str(pid)]["tree"]["nodes"]], pg.inner_text("#fo-st"))
    # save a real change and see the summary behind
    pick(pg, "02-IMPORTs"); pg.click("[data-fo=sub]"); pg.keyboard.type("04-NEW"); pg.keyboard.press("Enter"); settle(pg)
    pg.click("#fo-save", force=True); pg.wait_for_selector(".dlg"); ask_click(pg, "go"); pg.wait_for_timeout(500)
    want = FM.count_fixed(mock.p[str(pid)]["tree"]["nodes"]) + 1
    ok("save: the summary card behind the drawer shows the new folder count", ("%d folders, started from 2T5" % want) in pg.evaluate("document.getElementById('fo-sum').innerText"), (want, pg.evaluate("document.getElementById('fo-sum').innerText")))
    pg.click("[data-fo-undo]"); pg.wait_for_timeout(400)
    # two Macs saved from the same revision: the service lists both versions
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    oth = FM.copy.deepcopy(mock.p[str(pid)]["tree"]); oth["nodes"].append(FM.N("04-OTHER-MAC"))
    mock.p[str(pid)]["conflict"] = [{"id": "c1", "rev": mock.p[str(pid)]["rev"], "who": "Mac mini", "created": "2026-11-09T11:00:00Z", "tree": oth}]
    pg.evaluate("show('project')"); pg.wait_for_selector("#fo-sum [data-fo=edit]", timeout=15000); pg.wait_for_timeout(500)
    ok("two versions: the summary card says so", "Two versions" in pg.inner_text("#fo-sum"))
    pg.click("#fo-sum [data-fo=edit]"); pg.wait_for_selector(".dlg", timeout=15000)
    ok("two versions: opening the editor asks Show theirs / Keep mine", dlg_title(pg) == "The structure was changed elsewhere." and pg.locator('.dlg [data-ask="theirs"]').count() == 1 and pg.locator('.dlg [data-ask="mine"]').count() == 1, dlg_title(pg))
    ask_click(pg, "theirs"); settle(pg)
    ok("two versions: Show theirs shows the other Mac's folders, with a way back, and Save is on", "04-OTHER-MAC" in names(pg) and pg.locator("[data-fo-undo]").count() == 1 and pg.get_attribute("#fo-save", "aria-disabled") == "false", pg.inner_text("#fo-st"))
    pg.click("[data-fo-undo]"); settle(pg)
    ok("two versions: Undo brings this Mac's folders back and Save stays on (choosing settles it)", "04-OTHER-MAC" not in names(pg) and pg.get_attribute("#fo-save", "aria-disabled") == "false")
    pg.click("#fo-save", force=True); pg.wait_for_selector(".dlg"); ask_click(pg, "go"); pg.wait_for_timeout(500)
    ok("two versions: saving the chosen one settles it", mock.p[str(pid)]["conflict"] == [] and any(c[0] == "POST" and c[1] == "/project/%s" % pid and c[2].get("expect_rev") == mock.p[str(pid)]["rev"] - 1 for c in mock.calls))
    # a11y + look A inside the open editor
    a11y = pg.evaluate(A11Y)
    ok("a11y: every button has a name, every field a label, the dialog is named", not a11y, a11y)
    ok("a11y: rows carry level, position, size and selected", pg.evaluate("[...document.querySelectorAll('#fo-tree .fo-row')].every(r => +r.getAttribute('aria-level') > 0 && +r.getAttribute('aria-posinset') > 0 && +r.getAttribute('aria-setsize') > 0 && r.hasAttribute('aria-selected'))"))
    pg.focus("#fo-tree .fo-row.sel")
    leaked = pg.evaluate("""() => { const p = document.querySelector('#fo-dwr .dw-panel'); return p ? 1 : 0; }""")
    outside = 0
    for _ in range(45):
        pg.keyboard.press("Tab")
        if not pg.evaluate("!!document.activeElement.closest('#fo-dwr .dw-panel')"):
            outside += 1
    ok("a11y: Tab never leaves the open drawer (focus trap, 45 presses)", outside == 0 and leaked == 1, outside)
    outside = 0
    for _ in range(45):
        pg.keyboard.press("Shift+Tab")
        if not pg.evaluate("!!document.activeElement.closest('#fo-dwr .dw-panel')"):
            outside += 1
    ok("a11y: Shift+Tab neither", outside == 0, outside)
    ok("looka: radius 0, no left stripe (dark)", pg.evaluate(LOOKA) == [], pg.evaluate(LOOKA))
    cs = pg.evaluate(CONTRAST, [".fo-row:not(.sel) .fo-nm", ".fo-row.sel .fo-nm", ".fo-keys", "#fo-st", ".fo-pvb h4", ".fo-note", ".fo-bd", ".fo-pr .fo-pm", ".fo-live"])
    lowc = [c for c in cs if c[1] is not None and c[1] < 4.5]
    ok("a11y: text contrast at least 4.5 (dark)", not lowc, lowc)
    ok("native dialogs: none so far", not pg.dialogs, pg.dialogs)
    close_editor_clean(pg)
    ok("a11y: Esc on a clean draft closes the drawer and returns focus to Edit folders", pg.locator("#fo-dwr").count() == 0 and pg.evaluate("document.activeElement.getAttribute('data-fo')") == "edit", (dlg_title(pg), pg.locator("#fo-dwr").count(), pg.evaluate("document.activeElement.outerHTML.slice(0, 80)")))
    ok("summary: the card did not move while the editor opened and closed", not same(sb, {"#fo-sum": abs_box(pg, "#fo-sum")}), same(sb, {"#fo-sum": abs_box(pg, "#fo-sum")}))
    ok("console: no error on the desktop page", not real_errors(pg), real_errors(pg))
    ok("native dialogs: none on the desktop page", not pg.dialogs, pg.dialogs)

    # ---------------------------------------------------------------- offload row: the card identity; Backup B choice
    pg.evaluate("show('offload')"); pg.wait_for_selector("[data-cardid]", timeout=15000); pg.wait_for_timeout(500)
    cl = pg.evaluate("[...document.querySelectorAll('[data-cardid]')].map(e => e.innerText)")
    ok("card: the offload tile shows 'Card: NAME · brand model · Reader serial …'", cl[0] == "Card: EOS_DIGITAL · Canon CFexpress Type B 512GB · Reader serial 0123456789AB", cl)
    ok("card: no serial prints the plain sentence, not a fake serial", "No serial could be read from this card or its reader." in cl[1] and "Reader serial" not in cl[1], cl)
    pg.click('article[data-key="card-J7"] summary')
    dl = pg.inner_text('article[data-key="card-J7"] details dl')
    ok("card: Roll details carry name, brand, model, reader serial, UUID, capacity, file system", all(x in dl for x in ("Card name", "EOS_DIGITAL", "Brand", "Canon", "Model", "CFexpress Type B 512GB", "Reader serial", "0123456789AB", "Volume UUID", "4C1B7E2A", "Capacity", "512", "File system", "exFAT")), dl)
    ok("card: a reader serial is never labeled as the card's own", "Serial\n" not in dl.replace("Reader serial", ""), dl)
    J7 = ['article[data-key="card-J7"]']
    tb = pg.evaluate(DOCBOXES, J7)
    fl = pg.inner_text(".fo-fail")
    ok("B fail: the notice names the drive, the reason and the two choices", "Backup B could not create its folders: that drive is read-only." in fl and "Choose what happens next." in fl and "not safe to format until both copies are verified" in fl, fl)
    ok("B fail: buttons read 'Copy to A now' and 'Wait for B', none pressed", pg.locator("[data-fo-choice=copy_now]").inner_text() == "Copy to A now" and pg.locator("[data-fo-choice=wait]").inner_text() == "Wait for B" and pg.get_attribute("[data-fo-choice=copy_now]", "aria-pressed") == "false")
    pg.click("[data-fo-choice=copy_now]"); pg.wait_for_timeout(400)
    ok("B fail: Copy to A now is sent to the service and shown pressed (solid cyan)", mock.choices.get("7") == "copy_now" and pg.get_attribute("[data-fo-choice=copy_now]", "aria-pressed") == "true" and "Backup A is copying now." in pg.inner_text(".fo-fail"), (mock.choices, pg.inner_text(".fo-fail")))
    ok("B fail: the choice does not move the tile", not same(tb, pg.evaluate(DOCBOXES, J7)), same(tb, pg.evaluate(DOCBOXES, J7)))
    pg.click("[data-fo-choice=wait]"); pg.wait_for_timeout(300)
    ok("B fail: Wait for B changes the sentence, not the box", mock.choices.get("7") == "wait" and "Waiting for Backup B." in pg.inner_text(".fo-fail") and not same(tb, pg.evaluate(DOCBOXES, J7)), (pg.inner_text(".fo-fail"), same(tb, pg.evaluate(DOCBOXES, J7))))
    bc = pg.evaluate(CONTRAST, [".fo-fail .fo-ft", ".cardid", ".fo-seg .btn[aria-pressed=true]"])
    ok("a11y: choice and card line contrast at least 4.5", all(c[1] is None or c[1] >= 4.5 for c in bc), bc)
    ok("console: no error on the offload page", not real_errors(pg), real_errors(pg))
    pg.context.close()

    # ---------------------------------------------------------------- legacy project
    rig.call("POST", "/project/active", {"id": lp})
    pg = newpage(rig, 1440, 900, "dark", mock=mocks)
    pg.evaluate("show('project')"); pg.wait_for_selector("#fo-sum", timeout=15000); pg.wait_for_timeout(600)
    lt = pg.inner_text("#fo-sum")
    ok("legacy: 'This project still uses its original folder layout.' with an example", "This project still uses its original folder layout." in lt and "Example: 2026-11-LEGACY/D01_2026-10-15/CamA_Ayse/A001" in lt and "{project}/{day}_{date}/{camera}_{operator}/{roll}" in lt and "Nothing changes until you save." in lt, lt)
    ok("legacy: the button is 'Switch to a folder structure...'", pg.locator("#fo-sum [data-fo=switch]").inner_text() == "Switch to a folder structure...")
    pg.click("#fo-sum [data-fo=switch]"); pg.wait_for_selector("#fo-tree .fo-row", timeout=15000); settle(pg, 300)
    ok("legacy: the editor opens pre-filled and asks which day to start with ('Start with day 3 (the next day).')", pg.is_visible("#fo-legacy") and pg.input_value("#fo-from") == "3" and "Start with day 3 (the next day)." in pg.inner_text("#fo-from-h"), pg.inner_text("#fo-from-h"))
    ok("legacy: Save is enabled without an edit (switching is the change)", pg.get_attribute("#fo-save", "aria-disabled") == "false", pg.inner_text("#fo-st"))
    pg.click("#fo-save", force=True); pg.wait_for_selector(".dlg")
    ok("legacy: the save dialog names the start day", "Start with day 3 (the next day)." in dlg_text(pg), dlg_text(pg))
    ask_click(pg, "go"); pg.wait_for_timeout(500)
    ok("legacy: after saving the summary is a folder structure", "folders" in pg.evaluate("document.getElementById('fo-sum').innerText") and any(c[0] == "POST" and c[1] == "/project/%s" % lp and c[2].get("apply_from_day") == 3 for c in mock.calls))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    pg.click("#fo-sum [data-fo=orig]"); pg.wait_for_selector(".dlg")
    ok("legacy: Use original layout asks in a dialog", dlg_title(pg) == "Use the original folder layout?" and not pg.dialogs)
    ask_click(pg, "go"); pg.wait_for_timeout(500)
    ok("legacy: back on the original layout", "This project still uses its original folder layout." in pg.evaluate("document.getElementById('fo-sum').innerText"))
    ok("console: no error on the legacy page", not real_errors(pg), real_errors(pg))
    pg.context.close()
    rig.call("POST", "/project/active", {"id": pid})

    # ---------------------------------------------------------------- read-only Mac
    def ro_mock(p):
        FM.install(p, mock); FM.card_overlay(p, lambda: CARDS, extra=lambda j: j.update(read_only=True))
    pg = newpage(rig, 1440, 900, "dark", mock=ro_mock)
    pg.evaluate("S.ro = true; show('project')"); pg.wait_for_selector("#fo-sum [data-fo=edit]", timeout=15000)
    ok("read-only: the summary says so and Use original layout is off", "This Mac is read-only. Change the structure on the main Mac." in pg.inner_text("#fo-sum") and pg.locator("#fo-sum [data-fo=orig]").is_disabled())
    pg.click("#fo-sum [data-fo=edit]"); pg.wait_for_selector("#fo-tree .fo-row", timeout=15000); settle(pg)
    ok("read-only: the tree is visible, every changing control is off, Save is disabled with the reason", all(pg.locator("[data-fo=%s]" % k).is_disabled() for k in ("add", "sub", "full", "tsave", "tpl")) and pg.get_attribute("#fo-save", "aria-disabled") == "true" and "read-only" in pg.inner_text("#fo-st"), pg.inner_text("#fo-st"))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
    pg.context.close()

    # ---------------------------------------------------------------- a server without the folder service: the old panel stays, nothing asks a missing route
    def no_service(p):              # the release server HAS the folder service now: the page decides by 'default_folder_template' in the state settings, so take that key out
        def h(route):
            try:
                r = route.fetch(); j = r.json(); (j.get("settings") or {}).pop("default_folder_template", None); route.fulfill(response=r, body=__import__("json").dumps(j))
            except Exception:      # the page closed while the call was in flight
                pass
        p.route("**/api/state*", h)
    pg = newpage(rig, 1440, 900, "dark", mock=no_service)
    pg.evaluate("show('project')"); pg.wait_for_selector("#r-wiz", timeout=15000); pg.wait_for_timeout(500)
    ok("no service: the Project tab keeps the Destination folders panel and no summary card", pg.locator("#fo-sum").count() == 0 and "destination folders" in pg.inner_text("#main").lower())
    ok("no service: no console error (the missing route is never asked)", not pg.errs, pg.errs)
    pg.context.close()

    # ---------------------------------------------------------------- Light, and the phone (390, touch)
    for theme in ("light",):
        pg = newpage(rig, 1440, 900, theme, mock=mocks)
        open_editor(pg)
        ok("looka: radius 0, no left stripe (light)", pg.evaluate(LOOKA) == [], pg.evaluate(LOOKA))
        cs = pg.evaluate(CONTRAST, [".fo-row:not(.sel) .fo-nm", ".fo-row.sel .fo-nm", ".fo-keys", "#fo-st", ".fo-pvb h4", ".fo-note", ".fo-bd", ".fo-live"])
        lowc = [c for c in cs if c[1] is not None and c[1] < 4.5]
        ok("a11y: text contrast at least 4.5 (light)", not lowc, lowc)
        rename(pg, "03-EXPORTs", "a:b"); settle(pg)
        cs = pg.evaluate(CONTRAST, [".fo-pr .fo-pm", ".fo-pk", ".fo-row.bad .fo-pb"])
        lowc = [c for c in cs if c[1] is not None and c[1] < 4.5]
        ok("a11y: problem line and badge contrast at least 4.5 (light)", not lowc, lowc)
        ok("row height is 36 px on a fine pointer", pg.evaluate("document.querySelector('#fo-tree .fo-row').getBoundingClientRect().height") == 36)
        pg.context.close()
    pg = newpage(rig, 390, 844, "dark", touch=True, mock=mocks)
    pg.evaluate("show('project')"); pg.wait_for_selector("#fo-sum [data-fo=edit]", timeout=15000)
    ok("phone: no horizontal scroll on Setup", pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"))
    pg.click("#fo-sum [data-fo=edit]"); pg.wait_for_selector("#fo-tree .fo-row", timeout=15000); settle(pg, 300)
    ok("phone: the drawer is full screen and nothing scrolls sideways", pg.evaluate("(() => { const p = document.querySelector('#fo-dwr .dw-panel'); const r = p.getBoundingClientRect(); return Math.abs(r.width - innerWidth) < 1 && p.scrollWidth <= p.clientWidth + 1 && document.documentElement.scrollWidth <= innerWidth + 1; })()"))
    ok("phone: rows are 44 px or more on a coarse pointer", pg.evaluate("[...document.querySelectorAll('#fo-tree .fo-row')].every(r => r.getBoundingClientRect().height >= 43.5)"))
    ok("phone: buttons are 44 px or more", pg.evaluate("[...document.querySelectorAll('#fo-dwr .btn')].every(b => b.offsetParent === null || b.getBoundingClientRect().height >= 43.5)"))
    ok("phone: the preview is below the tree in the same panel", pg.evaluate("document.getElementById('fo-pv').getBoundingClientRect().top > document.getElementById('fo-tree').getBoundingClientRect().top"))
    ok("looka: radius 0, no left stripe (phone)", pg.evaluate(LOOKA) == [], pg.evaluate(LOOKA))
    ok("console: no error on the phone page", not real_errors(pg), real_errors(pg))
    pg.context.close()

    # ---------------------------------------------------------------- screenshots
    if shots:
        mock.p[str(pid)]["tree"] = FM.t2t5(); mock.p[str(pid)]["rev"] = 3          # the shots show the plain 2T5 tree
        for theme in ("dark", "light"):
            for w, h in ((1440, 900), (390, 844)):
                tag = "%s-%d" % (theme, w)
                pg = newpage(rig, w, h, theme, touch=(w == 390), mock=mocks)
                if w == 390:
                    pg.add_style_tag(content=".tabs,.msheet{visibility:hidden!important}")         # the fixed phone bar would cover the element shots
                pg.evaluate("show('project')"); pg.wait_for_selector("#fo-sum [data-fo=edit]", timeout=15000)
                pg.evaluate("document.getElementById('fo-sum').scrollIntoView({block:'center'})"); pg.wait_for_timeout(300)
                pg.screenshot(path=os.path.join(shots, "01-summary-card-%s.png" % tag))
                pg.click("#fo-sum [data-fo=edit]"); pg.wait_for_selector("#fo-tree .fo-row", timeout=15000); settle(pg, 400)
                pick(pg, "{roll_dir}")
                pg.wait_for_timeout(100)
                pg.screenshot(path=os.path.join(shots, "02-editor-2t5-tree-%s.png" % tag))
                pg.evaluate("document.getElementById('fo-pv').scrollIntoView({block:'start'})"); pg.wait_for_timeout(200)
                pg.evaluate("document.querySelectorAll('#fo-pvb h4')[1].scrollIntoView({block:'start'})")
                pg.wait_for_timeout(150)
                pg.screenshot(path=os.path.join(shots, "03-editor-preview-%s.png" % tag))
                pg.evaluate("document.getElementById('fo-pvb').scrollTop = 0; document.querySelector('#fo-dwr .dw-panel').scrollTop = 0"); pg.wait_for_timeout(100)
                rename(pg, "03-EXPORTs", "03/EXPORTs"); settle(pg)
                pick(pg, "02-IMPORTs"); pg.click("[data-fo=sub]"); pg.keyboard.type("{scene}"); pg.keyboard.press("Enter"); settle(pg)
                pg.evaluate("document.querySelector('.fo-prob').scrollIntoView({block:'center'})"); pg.wait_for_timeout(200)
                pg.screenshot(path=os.path.join(shots, "04-problems-%s.png" % tag))
                discard(pg)
                pg.evaluate("document.querySelector('#fo-dwr .dw-panel').scrollTop = 0")
                pg.click('[data-fo=tpl]'); pg.wait_for_selector("#fo-tpl.on"); pg.wait_for_timeout(300)
                pg.screenshot(path=os.path.join(shots, "05-template-drawer-%s.png" % tag))
                pg.keyboard.press("Escape"); pg.wait_for_timeout(200); pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
                pg.evaluate("show('offload')"); pg.wait_for_selector("[data-cardid]", timeout=15000); pg.wait_for_timeout(500)
                pg.click('article[data-key="card-J7"] summary'); pg.wait_for_timeout(200)
                pg.locator('article[data-key="card-J7"]').scroll_into_view_if_needed()
                pg.locator('article[data-key="card-J7"]').screenshot(path=os.path.join(shots, "06-card-identity-roll-details-%s.png" % tag))
                pg.locator('article[data-key="card-J8"]').screenshot(path=os.path.join(shots, "06b-card-no-serial-%s.png" % tag))
                pg.locator('article[data-key="card-J7"] .fo-fail').scroll_into_view_if_needed(); pg.wait_for_timeout(150)
                pg.locator('article[data-key="card-J7"]').screenshot(path=os.path.join(shots, "07-copy-to-a-choice-%s.png" % tag))
                pg.click("[data-fo-choice=copy_now]"); pg.wait_for_timeout(300)
                pg.locator('article[data-key="card-J7"]').screenshot(path=os.path.join(shots, "08-copy-to-a-chosen-%s.png" % tag))
                ok("shots %s: no console error" % tag, not real_errors(pg), real_errors(pg))
                pg.context.close()
                mock.choices.clear()
    nb = count_browsers()
    print("BROWSERS (main chromium processes while running):", nb)
    ok("one headless Chromium for the whole run", nb == 1, nb)
finally:
    rig.close()
bad = [k for k, v in T.items() if not v]
print("\n%d checks, %d failed" % (len(T), len(bad)))
for b in bad:
    print("  FAILED:", b)
sys.exit(1 if bad else 0)
