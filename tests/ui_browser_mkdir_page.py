"""The browser half of tests/ui_browser_mkdir.py (not collected by pytest). ONE headless engine (chromium or webkit), temp profile, closed at the end. Never a visible window.
usage: python3 ui_browser_mkdir_page.py <cfg.json>     cfg: {port, engine, phase: main|unplugged, keys: {bak, ign, card, off}, mounts: {bak, ign}, shots}
Prints one JSON line {checks, fails}. Runs under the Python that has playwright (the pyenv one); the server runs in the pytest process."""
import json, os, sys, time

if len(sys.argv) < 2:      # a HELPER of tests/ui_browser_mkdir.py (it writes the config and starts this one): run alone it has nothing to do (the nightly runner lists it with the other ui_ scripts)
    print("skip: helper of ui_browser_mkdir.py, needs the config that script writes"); sys.exit(0)
cfg = json.load(open(sys.argv[1]))
from playwright.sync_api import sync_playwright

FAILS, N = [], [0]


def ck(cond, msg):
    N[0] += 1
    if not cond:
        FAILS.append(str(msg)[:300])


def waitdir(p, t=4.0):
    """The page shows a new folder at once (optimistic); the disk follows a moment later."""
    end = time.time() + t
    while time.time() < end:
        if os.path.isdir(p):
            return True
        time.sleep(0.1)
    return os.path.isdir(p)


def boxes(pg):
    """Boxes that must not move when a name field or a message line appears (NO JUMPS)."""
    return pg.evaluate("""() => { const o = {}; for (const [k, s] of Object.entries({t1: '.bw-t1', t2: '.bw-t2', path: '.bw-pathrow', ls: '#bw-ls', foot: '.bw-foot', side: '#bw-side', back: '[data-bw=back]', mk: '[data-bw=mk]', info: '[data-bw=info]'})) {
        const e = document.querySelector('#bw ' + s); if (!e) continue; const r = e.getBoundingClientRect(); o[k] = [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]; } return o; }""")


def same(a, b, skip=()):
    return {k: (a.get(k), b.get(k)) for k in a if k not in skip and a.get(k) != b.get(k)}


def open_drive(pg, key):
    pg.evaluate("(k) => window.DITBrowser.open({t: 'drive', key: k})", key)
    pg.wait_for_selector("#bw.on", timeout=8000)
    pg.wait_for_function("() => !document.querySelector('#bw .bw-spin') && document.querySelector('#bw #bw-h').textContent !== 'Browse'", timeout=8000)
    pg.wait_for_timeout(500)


def names(pg):
    return pg.evaluate("() => [...document.querySelectorAll('#bw-lb .bw-r .bw-nm, #bw-lb .bw-r input.bw-ed')].map(n => n.value !== undefined && n.tagName === 'INPUT' ? '[' + n.value + ']' : n.textContent.trim())")


def mk_state(pg):
    return pg.evaluate("() => { const b = document.querySelector('#bw [data-bw=mk]'), w = document.querySelector('#bw-mkwhy'); return {disabled: b.disabled, why: w.hidden ? '' : w.textContent}; }")


def new_via_button(pg, name):
    pg.click("#bw [data-bw=mk]")
    pg.wait_for_selector("#bw-ed", timeout=4000)
    pg.fill("#bw-ed", name)


def main():
    with sync_playwright() as p:
        eng = getattr(p, cfg["engine"])
        b = eng.launch(headless=True)
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, color_scheme="dark", reduced_motion="reduce")
        pg = ctx.new_page(); errs = []; dialogs = []
        pg.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errs.append(m.text))   # a refused write (400/409) is logged by the engine itself; that is the expected answer
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-theme','dark')}catch(e){}")
        pg.goto("http://127.0.0.1:%d/" % cfg["port"])
        pg.wait_for_selector("body[data-view]", state="attached", timeout=30000)
        pg.wait_for_function("() => window.DITBrowser", timeout=15000)
        pg.wait_for_timeout(600)
        K, M = cfg["keys"], cfg.get("mounts", {})
        if cfg["phase"] == "unplugged":
            open_drive(pg, K["bak"])
            st = mk_state(pg)
            ck(st["disabled"] and st["why"].rstrip(".") == "Plug the drive in to create folders", "unplugged drive: %s" % st)
            pg.keyboard.press("Shift+Meta+N")
            pg.wait_for_timeout(300)
            ck(pg.query_selector("#bw-ed") is None, "shortcut must not open a name field on an unplugged drive")
            ck(pg.query_selector("#bw-bar:not([hidden])") is not None, "shortcut on a disabled drive says why")
            saved = pg.evaluate("() => [...document.querySelectorAll('#bw-lb .bw-nm')].map(n => n.textContent.trim())")
            ck(any("Day 01" in s for s in saved), "folder created earlier stays in the saved list: %s" % saved)
            ck(not errs, "console errors: %s" % errs[:3])
            b.close()
            return
        # ---- 1. a Backup drive: button on, no reason text ----
        open_drive(pg, K["bak"])
        st = mk_state(pg)
        ck(not st["disabled"] and st["why"] == "", "backup drive button: %s" % st)
        base = boxes(pg)
        # ---- 2. New folder: field in the list, focused, no jump ----
        pg.click("#bw [data-bw=mk]")
        pg.wait_for_selector("#bw-ed", timeout=4000)
        ck(pg.evaluate("() => document.activeElement && document.activeElement.id") == "bw-ed", "field is focused")
        ck(pg.input_value("#bw-ed") == "New folder", "default name: %s" % pg.input_value("#bw-ed"))
        ck(pg.evaluate("() => document.querySelector('#bw-ed').selectionEnd - document.querySelector('#bw-ed').selectionStart") == len("New folder"), "default name is selected")
        d = same(base, boxes(pg), skip=())
        ck(not d, "NO JUMPS with the field open: %s" % d)
        rowh = pg.evaluate("() => [document.querySelector('#bw-lb .bw-r:has(#bw-ed)').getBoundingClientRect().height, document.querySelector('#bw-lb .bw-r:not(:has(#bw-ed))') ? document.querySelector('#bw-lb .bw-r:not(:has(#bw-ed))').getBoundingClientRect().height : 0]")
        ck(rowh[1] == 0 or rowh[0] == rowh[1], "row height of the field row = other rows: %s" % rowh)
        # Esc cancels and keeps the drawer open
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(150)
        ck(pg.query_selector("#bw-ed") is None and pg.evaluate("() => document.querySelector('#bw').classList.contains('on')"), "Esc cancels the field, drawer stays")
        ck(not os.path.exists(os.path.join(M["bak"], "New folder")), "Esc created nothing on disk")
        # ---- 3. type + Enter: shows at once, selected; the disk has it ----
        new_via_button(pg, "Day 01")
        pg.keyboard.press("Enter")
        pg.wait_for_selector("#bw-lb .bw-r.sel .bw-nm:has-text('Day 01')", timeout=1500)
        ck(True, "folder shown selected")
        pg.wait_for_function("() => !document.querySelector('#bw-lb .bw-spin')", timeout=3000)
        pg.wait_for_timeout(300)
        ck(waitdir(os.path.join(M["bak"], "Day 01")), "Day 01 exists on the drive")
        ck(pg.query_selector("#bw-ed") is None, "field gone after create")
        d = same(base, boxes(pg))
        ck(not d, "NO JUMPS after create: %s" % d)
        # ---- 4. illegal name: message with the fix, one click ----
        new_via_button(pg, "a:b")
        pg.keyboard.press("Enter")
        pg.wait_for_selector("#bw-bar:not([hidden])", timeout=3000)
        bar = pg.inner_text("#bw-bar")
        ck("Cannot use" in bar and "Try" in bar, "illegal name message with the fix: %s" % bar)
        ck(pg.query_selector("#bw-ed") is not None, "field stays open after an illegal name")
        d = same(base, boxes(pg))
        ck(not d, "NO JUMPS with the message line: %s" % d)
        fix_label = pg.inner_text("#bw-bar [data-bw=baract]")
        ck(fix_label.startswith("Use"), "fix button: %s" % fix_label)
        fixname = fix_label[fix_label.index("“") + 1:fix_label.rindex("”")]
        pg.click("#bw-bar [data-bw=baract]")
        pg.wait_for_function("(n) => [...document.querySelectorAll('#bw-lb .bw-nm')].some(x => x.textContent.trim() === n)", arg=fixname, timeout=3000)
        pg.wait_for_timeout(300)
        ck(waitdir(os.path.join(M["bak"], fixname)), "fixed name created: %s" % fixname)
        # ---- 5. duplicate: offers name (2) ----
        new_via_button(pg, "Day 01")
        pg.keyboard.press("Enter")
        pg.wait_for_selector("#bw-bar:not([hidden])", timeout=3000)
        ck("already exists" in pg.inner_text("#bw-bar"), "duplicate message: %s" % pg.inner_text("#bw-bar"))
        ck("Day 01 (2)" in pg.inner_text("#bw-bar [data-bw=baract]"), "duplicate offers (2)")
        pg.click("#bw-bar [data-bw=baract]")
        pg.wait_for_function("() => [...document.querySelectorAll('#bw-lb .bw-nm')].some(x => x.textContent.trim() === 'Day 01 (2)')", timeout=3000)
        pg.wait_for_timeout(300)
        ck(waitdir(os.path.join(M["bak"], "Day 01 (2)")), "Day 01 (2) on the drive")
        # ---- 6. shortcut Shift+Cmd+N ----
        pg.click("#bw-lb .bw-r:has(.bw-nm:has-text('Day 01 (2)'))")
        pg.keyboard.press("Shift+Meta+N")
        pg.wait_for_selector("#bw-ed", timeout=3000)
        ck(True, "Shift+Cmd+N opens the field")
        pg.keyboard.press("Escape")
        # ---- 7. rename with F2 ----
        pg.click("#bw-lb .bw-r:has(.bw-nm:has-text('Day 01 (2)'))")
        pg.focus("#bw-ls")
        pg.keyboard.press("F2")
        pg.wait_for_selector("#bw-ed", timeout=3000)
        pg.fill("#bw-ed", "Day 02")
        pg.keyboard.press("Enter")
        pg.wait_for_function("() => [...document.querySelectorAll('#bw-lb .bw-nm')].some(x => x.textContent.trim() === 'Day 02')", timeout=3000)
        pg.wait_for_timeout(300)
        ck(waitdir(os.path.join(M["bak"], "Day 02")) and not os.path.exists(os.path.join(M["bak"], "Day 01 (2)")), "renamed on the drive")
        # ---- 8. right-click on empty space ----
        pg.click("#bw-ls", button="right", position={"x": 300, "y": 260})
        pg.wait_for_selector("#bw-menu", timeout=2000)
        ck("New folder" in pg.inner_text("#bw-menu"), "empty-space menu has New folder")
        pg.keyboard.press("Escape")
        # ---- 9. a name field inside a sub folder (path param) + Grid ----
        pg.dblclick("#bw-lb .bw-r:has(.bw-nm:has-text('Day 02'))")
        pg.wait_for_function("() => document.querySelector('#bw-h').textContent.includes('Day 02')", timeout=3000)
        new_via_button(pg, "A-CAM")
        pg.keyboard.press("Enter")
        pg.wait_for_function("() => [...document.querySelectorAll('#bw-lb .bw-nm')].some(x => x.textContent.trim() === 'A-CAM')", timeout=3000)
        pg.wait_for_timeout(300)
        ck(waitdir(os.path.join(M["bak"], "Day 02", "A-CAM")), "created inside the open sub folder")
        pg.click("#bw [data-bw=view][data-v=grid]")
        pg.wait_for_timeout(200)
        pg.click("#bw [data-bw=mk]")
        pg.wait_for_selector("#bw-lb .bw-t #bw-ed", timeout=3000)
        ck(True, "name field in the Grid")
        pg.keyboard.press("Escape")
        pg.click("#bw [data-bw=view][data-v=list]")
        # ---- 10. Ignore drive: one confirm line ----
        open_drive(pg, K["ign"])
        st = mk_state(pg)
        ck(not st["disabled"], "ignore drive button on: %s" % st)
        new_via_button(pg, "HANDOFF")
        pg.keyboard.press("Enter")
        pg.wait_for_selector("#bw-bar:not([hidden])", timeout=3000)
        ck(pg.inner_text("#bw-bar").startswith("This drive is set to Ignore. Create the folder anyway?"), "ignore confirm line: %s" % pg.inner_text("#bw-bar"))
        ck(pg.inner_text("#bw-bar [data-bw=baract]") == "Create anyway", "Create anyway button")
        ck(not os.path.exists(os.path.join(M["ign"], "HANDOFF")), "nothing created before the confirm")
        pg.click("#bw-bar [data-bw=baract]")
        pg.wait_for_function("() => [...document.querySelectorAll('#bw-lb .bw-nm')].some(x => x.textContent.trim() === 'HANDOFF')", timeout=3000)
        pg.wait_for_timeout(300)
        ck(waitdir(os.path.join(M["ign"], "HANDOFF")), "created after Create anyway")
        # ---- 11. card / off-limits drives: button off with the reason ----
        for kk, word in (("card", "card"), ("off", "off")):
            if not K.get(kk):
                continue
            try:
                open_drive(pg, K[kk])
            except Exception as e:      # an off-limits drive is not in the list at all: that is fine too
                ck(kk == "off", "could not open %s: %s" % (kk, e)); continue
            st = mk_state(pg)
            ck(st["disabled"] and word in st["why"].lower(), "%s drive: button off with reason: %s" % (kk, st))
            pg.keyboard.press("Shift+Meta+N")
            pg.wait_for_timeout(250)
            ck(pg.query_selector("#bw-ed") is None, "%s: shortcut opens no field" % kk)
        # ---- 12. the All view and a narrow window ----
        pg.evaluate("() => window.DITBrowser.close()")
        pg.wait_for_timeout(400)
        pg.set_viewport_size({"width": 390, "height": 800})
        open_drive(pg, K["bak"])
        ov = pg.evaluate("() => { const t = document.querySelector('#bw .bw-t1'); const r = document.querySelector('#bw .dw-panel'); return [t.scrollWidth, t.clientWidth, document.documentElement.scrollWidth, window.innerWidth, r.scrollWidth, r.clientWidth]; }")
        ck(ov[0] <= ov[1] + 1 and ov[2] <= ov[3] + 1, "390 px: no sideways scroll %s" % ov)
        new_via_button(pg, "NARROW")
        pg.keyboard.press("Enter")
        pg.wait_for_function("() => [...document.querySelectorAll('#bw-lb .bw-nm b, #bw-lb .bw-nm')].some(x => x.textContent.trim().startsWith('NARROW'))", timeout=3000)
        pg.wait_for_timeout(300)
        ck(waitdir(os.path.join(M["bak"], "NARROW")), "narrow: created")
        if cfg.get("shots"):
            pg.screenshot(path=os.path.join(cfg["shots"], "%s-narrow.png" % cfg["engine"]))
        ck(not dialogs, "no native dialog: %s" % dialogs)
        ck(not errs, "console errors: %s" % errs[:3])
        b.close()


try:
    main()
except Exception as e:
    import traceback
    tb = traceback.format_exc()
    FAILS.append("EXC at " + " | ".join(l.strip() for l in tb.splitlines() if "ui_browser_mkdir_page.py" in l or l.startswith("  File") is False and l.strip().startswith(("pg.", "new_via", "open_drive")))[-400:] + " :: " + tb.splitlines()[-1][:150])
print(json.dumps({"engine": cfg["engine"], "phase": cfg["phase"], "checks": N[0], "fails": FAILS}))
