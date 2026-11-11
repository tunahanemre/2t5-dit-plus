"""Re-order the left rail tabs (feat/rail-reorder), headless, ONE browser at a time: Chromium, then WebKit (each closed before the next). Not collected by pytest.
Covers: drag (placeholder, floating copy, nothing around it moves, the drop is not a click), keyboard move (Option+Arrows, Home / End, focus stays, live announcement), the right-click menu,
persistence after a reload (server setting ui_layout + browser cache), PER USER and per Mac (macOS account A, B, A again on the same state: never shared; the old section order is the
starting point of a user with nothing saved), no replication (the setting is not in a replicated table; a second server keeps its own), Settings > Layout (arrows, Reset tab order, Reset
section order), no sticky "saved for both Macs / Reset order" strip anywhere, Settings never hidden, deep link and tab clicks after a move, a tab added later (generic list), reduced motion
(no animation), the phone bottom bar (first four = bar, the rest in More in the same order), no console error.
Run: python3 tests/ui_rail_reorder.py [chromium|webkit|both]   (default both; DIT_VENV_PY = a python with numpy if the server needs one)"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for, free_port

os.makedirs(SANDBOX, exist_ok=True)
HERE = os.path.dirname(os.path.abspath(__file__))
py = os.environ.get("DIT_VENV_PY") or sys.executable
root = tempfile.mkdtemp(prefix="rail-", dir=SANDBOX)
CHECKS = []
SERVERS = []


def ok(cond, what, extra=None):
    CHECKS.append((bool(cond), what))
    if not cond:
        raise AssertionError("%s %s" % (what, extra if extra is not None else ""))


def serve(name, user, port=None):
    """A test server (own HOME / state / data under root/<name>) running as macOS account `user` (getpass reads USER)."""
    port = port or free_port(); d = os.path.join(root, name); os.makedirs(d, exist_ok=True)
    vols = os.path.join(d, "vols"); os.makedirs(vols, exist_ok=True)
    env = dict(os.environ, DIT_ROLE="primary", HOME=d, USER=user, LOGNAME=user, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(d, "state"), DIT_DATA=os.path.join(d, "data"), DIT_VOLUMES=vols,
               DIT_PORT=str(port), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(d, "none.env"))
    p = subprocess.Popen([py, os.path.join(HERE, "..", "server.py")], env=env, stdout=open(os.path.join(d, "srv-%s.log" % user), "w"), stderr=subprocess.STDOUT)
    SERVERS.append(p)
    wait_for(lambda: p.poll() is None and api(port, "GET", "/health").get("ok"), 60, what="server " + name)
    return p, port


def stop(p):
    p.terminate()
    try: p.wait(15)
    except Exception: p.kill()


def api(port, method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


ORDER = "()=>[...document.querySelectorAll('#tabs > .tab:not(.tab-more)')].map(t=>t.dataset.v)"
DEFAULT = ["offload", "project", "library", "dailies", "sync", "drives", "reports", "calc", "settings"]


def run_browser(kind, p_):
    b = getattr(p_, kind).launch(headless=True)          # ONE browser, temp profile (a new context), closed at the end of this function
    errs = []
    srv, port = serve("mac1-" + kind, "alice")
    base = "http://127.0.0.1:%d/" % port
    try:
        def page(width=1440, height=900, reduced=False):
            ctx = b.new_context(viewport={"width": width, "height": height}, reduced_motion="reduce" if reduced else "no-preference")
            ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}")
            pg = ctx.new_page()
            pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
            pg.goto(base); pg.wait_for_selector(".tab")
            wait_for(lambda: pg.evaluate("!!(S.st && S.st.os_user)"), 20, what="state")
            return ctx, pg
        order = lambda pg: pg.evaluate(ORDER)
        box = lambda pg, i: pg.locator('#tabs > .tab[data-v="%s"]' % i).bounding_box()
        settle = lambda pg, ms=350: pg.wait_for_timeout(ms)

        ctx, pg = page()
        # ---- start: the page's own order, no strip, user known
        ok(order(pg) == DEFAULT, kind + ": default order", order(pg))
        ok(pg.evaluate("S.st.os_user") == "alice", kind + ": the page knows the macOS user", pg.evaluate("S.st.os_user"))
        ok(pg.evaluate("'ui_layout' in S.st.settings"), kind + ": server lists ui_layout")
        for v in ("offload", "setup", "reports"):
            pg.evaluate("show('%s')" % v); settle(pg, 500)
            txt = pg.evaluate("document.body.innerText").lower()
            ok("saved for both macs" not in txt and "reset order" not in txt, kind + ": no sticky order strip on " + v)
            ok(pg.locator(".secbar:not([hidden])").count() == 0, kind + ": no .secbar on " + v)
        pg.evaluate("show('offload')")

        # ---- drag: Reports above Clips
        nav0 = pg.locator("#tabs").bounding_box(); tops0 = sorted(round(box(pg, i)["y"]) for i in DEFAULT)
        view0 = pg.evaluate("S.view"); r = box(pg, "reports"); l = box(pg, "library")
        pg.mouse.move(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2); pg.mouse.down()
        pg.mouse.move(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2 - 20, steps=4)
        ok(pg.locator(".rr-ghost").count() == 1 and pg.locator(".tab.rr-ph").count() == 1, kind + ": placeholder + floating copy while dragging")
        pg.mouse.move(l["x"] + l["width"] / 2, l["y"] + l["height"] / 2 - 6, steps=14); settle(pg)
        tops1 = sorted(round(box(pg, i)["y"]) for i in DEFAULT)
        ok(tops1 == tops0 and pg.locator("#tabs").bounding_box() == nav0, kind + ": no jump: every slot and the rail keep their place while dragging", (tops0, tops1))
        ok(pg.evaluate(ORDER) == ["offload", "project", "reports", "library", "dailies", "sync", "drives", "calc", "settings"], kind + ": the others made room", pg.evaluate(ORDER))
        pg.mouse.up(); settle(pg)
        ok(pg.locator(".rr-ghost").count() == 0 and pg.locator(".tab.rr-ph").count() == 0, kind + ": drag cleaned up")
        ok(pg.evaluate("S.view") == view0 and pg.evaluate("document.querySelector('.tab[aria-selected=true]').dataset.v") == "offload", kind + ": the drop is not a click on the tab")
        want1 = ["offload", "project", "reports", "library", "dailies", "sync", "drives", "calc", "settings"]
        ok(order(pg) == want1, kind + ": order after drop", order(pg))
        # a plain click still navigates
        pg.click('.tab[data-v="drives"]'); settle(pg); ok(pg.evaluate("S.view") == "drives", kind + ": a click on a moved rail still opens the page")
        # Escape cancels a drag
        r = box(pg, "calc"); pg.mouse.move(r["x"] + 30, r["y"] + 20); pg.mouse.down(); pg.mouse.move(r["x"] + 30, r["y"] - 120, steps=8); pg.keyboard.press("Escape"); pg.mouse.up(); settle(pg)
        ok(order(pg) == want1 and pg.locator(".rr-ghost").count() == 0, kind + ": Escape cancels the drag", order(pg))

        # ---- keyboard: Option+Arrow, focus stays, announced
        pg.locator('#tabs > .tab[data-v="sync"]').focus(); pg.keyboard.press("Alt+ArrowUp"); settle(pg)
        ok(order(pg) == ["offload", "project", "reports", "library", "sync", "dailies", "drives", "calc", "settings"], kind + ": Option+Up moves the tab one place", order(pg))
        ok(pg.evaluate("document.activeElement.dataset.v") == "sync", kind + ": focus stays on the moved tab")
        ok("Sync moved to place 5 of 9" in pg.inner_text("#rr-live"), kind + ": announced", pg.inner_text("#rr-live"))
        pg.keyboard.press("Alt+End"); settle(pg); ok(order(pg)[-1] == "sync", kind + ": Option+End moves it last")
        pg.keyboard.press("Alt+Home"); settle(pg); ok(order(pg)[0] == "sync", kind + ": Option+Home moves it first")
        pg.keyboard.press("Alt+ArrowUp"); settle(pg); ok("already first" in pg.inner_text("#rr-live"), kind + ": at the end of the list it says so")
        pg.keyboard.press("ArrowDown"); settle(pg); ok(pg.evaluate("document.activeElement.dataset.v") != "sync" and order(pg)[0] == "sync", kind + ": plain arrows still move the focus, not the tab")
        pg.evaluate("__rail.reset()")
        # ---- right-click menu
        t = box(pg, "calc"); pg.mouse.click(t["x"] + 20, t["y"] + 20, button="right"); pg.wait_for_selector("#rr-menu")
        ok([x for x in pg.eval_on_selector_all("#rr-menu button", "n=>n.map(x=>x.textContent)")] == ["Move up", "Move down", "Move to top", "Move to bottom", "Reset tab order"], kind + ": menu items")
        pg.click('#rr-menu >> text=Move to top'); settle(pg); ok(order(pg)[0] == "calc", kind + ": menu: move to top", order(pg))
        pg.keyboard.press("Shift+F10") if False else None
        pg.locator('#tabs > .tab[data-v="calc"]').focus(); pg.locator('#tabs > .tab[data-v="calc"]').dispatch_event("contextmenu", {"clientX": 0, "clientY": 0}); pg.wait_for_selector("#rr-menu")
        pg.keyboard.press("Escape"); ok(pg.locator("#rr-menu").count() == 0 and pg.evaluate("document.activeElement.dataset.v") == "calc", kind + ": Escape closes the menu and returns focus")
        pg.evaluate("__rail.reset()")

        # ---- persistence: reload, server setting, browser cache
        pg.evaluate("__rail.move('reports', 1); __rail.move('settings', 0)"); settle(pg, 900)
        saved = order(pg); ok(saved[:3] == ["settings", "offload", "reports"], kind + ": two moves", saved)
        st = api(port, "GET", "/state")["settings"]["ui_layout"]
        ok(st.get("alice", {}).get("rail") == saved, kind + ": saved on the server under the macOS user", st)
        pg.reload(); pg.wait_for_selector(".tab"); settle(pg, 500); ok(order(pg) == saved, kind + ": survives a reload", [order(pg), pg.evaluate("[DITLayout.get('rail'), DITLayout.user(), JSON.stringify(S.st.settings.ui_layout), localStorage.getItem('dit-layout:alice'), typeof __rail, __rail.defaults()]")])
        ok(json.loads(pg.evaluate("localStorage.getItem('dit-layout:alice')"))["rail"] == saved, kind + ": browser cache keyed by the user")
        pg.evaluate("localStorage.clear()"); pg.reload(); pg.wait_for_selector(".tab"); settle(pg, 500); ok(order(pg) == saved, kind + ": the server copy alone is enough", [order(pg), errs[-2:], pg.evaluate("[DITLayout.user(), DITLayout.get('rail'), S.view]")])
        # deep link + settings reachable
        pg.goto("about:blank"); pg.goto(base + "#calc"); pg.wait_for_selector(".tab"); settle(pg, 600); ok(pg.evaluate("S.view") == "calc" and order(pg) == saved, kind + ": #calc deep link still opens Calculator on a re-ordered rail")
        pg.goto(base); pg.wait_for_selector(".tab"); settle(pg, 400)
        ok(pg.locator('#tabs > .tab[data-v="settings"]').is_visible(), kind + ": Settings visible (moved to the top)")

        # ---- Settings > Layout
        pg.click('#tabs > .tab[data-v="settings"]'); settle(pg, 500)
        ok("Layout" in pg.eval_on_selector_all("#phead .subnav button", "n=>n.map(x=>x.textContent)"), kind + ": Settings has a Layout page")
        pg.click('#phead [data-go="layout"]'); pg.wait_for_selector("#rr-list"); settle(pg)
        rows = lambda: pg.eval_on_selector_all("#rr-list .rr-row", "n=>n.map(x=>x.dataset.rrId)")
        ok(rows() == saved, kind + ": the Layout list shows the rail order", rows())
        pg.click('[data-rr-dn="settings"]'); settle(pg); ok(order(pg)[1] == "settings" and rows() == order(pg), kind + ": Layout arrows move the tab", order(pg))
        ok(pg.evaluate("document.activeElement.dataset.rrDn") == "settings", kind + ": focus stays on the arrow")
        pg.click("#rr-reset-tabs"); settle(pg); ok(order(pg) == DEFAULT and rows() == DEFAULT, kind + ": Reset tab order", order(pg))
        ok(api(port, "GET", "/state")["settings"]["ui_layout"]["alice"]["rail"] == [], kind + ": reset is stored (empty), not deleted")
        # sections: custom order, then Reset section order here
        pg.evaluate("show('setup')"); settle(pg, 700)
        ids0 = pg.eval_on_selector_all("#main [data-sec]", "n=>n.map(x=>x.dataset.sec)")
        ok(len(ids0) >= 4, kind + ": sections present", ids0)
        vis = lambda: pg.evaluate("[...document.querySelectorAll('#main [data-sec]')].sort((a,b)=>(+a.style.order||0)-(+b.style.order||0)).map(x=>x.dataset.sec)")
        pg.locator('#main [data-sec] [data-sgrip]').nth(0).focus(); pg.keyboard.press("ArrowDown"); settle(pg)
        ids1 = vis(); ok(ids1 != ids0, kind + ": a section moved")
        ok(pg.locator(".secbar:not([hidden])").count() == 0 and "reset order" not in pg.evaluate("document.body.innerText").lower(), kind + ": and still no strip")
        settle(pg, 900); ok(api(port, "GET", "/state")["settings"]["ui_layout"]["alice"]["sections"].get("setup"), kind + ": section order saved under the user")
        pg.reload(); pg.wait_for_selector(".tab"); pg.evaluate("show('setup')"); settle(pg, 800); ok(vis() == ids1, kind + ": section order survives a reload", (ids1, vis()))
        pg.evaluate("show('layout')"); pg.wait_for_selector("#rr-reset-secs"); pg.click("#rr-reset-secs"); settle(pg)
        pg.evaluate("show('setup')"); settle(pg, 700); ok(vis() == ids0, kind + ": Reset section order")

        # ---- a tab added LATER is just another item of the list
        pg.evaluate("""()=>{const t=document.getElementById('tabs'), b=document.createElement('button'); b.className='tab'; b.setAttribute('role','tab'); b.dataset.v='extra'; b.setAttribute('aria-selected','false');
          b.innerHTML='<svg class="ic" viewBox="0 0 24 24"></svg><span class="tl">Extra</span>'; t.insertBefore(b, t.children[1]); VIEWS.extra=async()=>{document.getElementById('main').innerHTML='<div class="panel">extra</div>'}; TABOF.extra='extra'}""")
        settle(pg, 300); ok(order(pg) == ["offload", "extra"] + DEFAULT[1:], kind + ": a tab added later takes the place it was built in", order(pg))
        pg.evaluate("__rail.move('reports', 0)"); settle(pg)
        pg.evaluate("()=>{const x=document.querySelector('.tab[data-v=extra]'); x.remove(); document.getElementById('tabs').insertBefore(x, document.querySelector('.tab[data-v=library]'))}"); settle(pg, 300)
        ok(order(pg).index("extra") == order(pg).index("offload") + 1 or order(pg).index("extra") == order(pg).index("library") - 1, kind + ": added again: still a member of the list", order(pg))
        pg.locator('#tabs > .tab[data-v="extra"]').focus(); pg.keyboard.press("Alt+ArrowDown"); settle(pg)
        o = order(pg); ok(o.index("extra") >= 1 and len(o) == 10, kind + ": the new tab can be moved by keyboard", o)
        pg.evaluate("__rail.reset()"); pg.reload(); pg.wait_for_selector(".tab"); settle(pg, 400)
        ctx.close()

        # ---- reduced motion: no animation; normal motion: slides
        ctx, pg = page(reduced=True); pg.locator('#tabs > .tab[data-v="dailies"]').focus(); pg.keyboard.press("Alt+ArrowUp")
        ok(pg.evaluate("document.getAnimations().length") == 0, kind + ": reduced motion: no animation"); ok(order(pg)[2] == "dailies", kind + ": and it still moves"); pg.evaluate("__rail.reset()"); ctx.close()
        ctx, pg = page(); pg.locator('#tabs > .tab[data-v="dailies"]').focus(); pg.keyboard.press("Alt+ArrowUp")
        ok(pg.evaluate("document.getAnimations().length") >= 1, kind + ": normal motion: the tabs slide"); pg.evaluate("__rail.reset()"); ctx.close()

        # ---- phone: bottom bar follows the order, the rest in More in order, drag in the bar
        ctx, pg = page(390, 800)
        bar = lambda: pg.eval_on_selector_all("#tabs > .tab:not(.tab-more)", "n=>n.filter(x=>x.getClientRects().length).map(x=>x.dataset.v)")
        ok(bar() == DEFAULT[:4], kind + ": phone: first four in the bar", bar())
        pg.evaluate("__rail.move('settings', 0); __rail.move('calc', 1)"); settle(pg, 500)
        o = order(pg); ok(bar() == o[:4] and o[:2] == ["settings", "calc"], kind + ": phone: the bar follows the order", (bar(), o))
        pg.click("#tab-more"); pg.wait_for_selector("#msheet .ms-i")
        ok(pg.eval_on_selector_all("#msheet .ms-i", "n=>n.map(x=>x.dataset.go)") == o[4:], kind + ": phone: the rest are in More, in order", pg.eval_on_selector_all("#msheet .ms-i", "n=>n.map(x=>x.dataset.go)"))
        pg.keyboard.press("Escape")
        a = box(pg, o[0]); c = box(pg, o[2]); pg.mouse.move(a["x"] + a["width"] / 2, a["y"] + a["height"] / 2); pg.mouse.down()
        pg.mouse.move(c["x"] + c["width"] / 2 + 4, c["y"] + c["height"] / 2, steps=12); pg.mouse.up(); settle(pg, 400)
        o2 = order(pg); ok(o2[2] == o[0] and bar() == o2[:4], kind + ": phone: drag along the bar", (o, o2))
        ok(pg.evaluate("document.documentElement.scrollWidth <= innerWidth"), kind + ": phone: no horizontal scroll")
        ok(pg.locator('#tab-more').is_visible(), kind + ": phone: More always there, so Settings is reachable")
        pg.evaluate("show('layout')"); pg.wait_for_selector("#rr-list"); ok(pg.evaluate("document.documentElement.scrollWidth <= innerWidth"), kind + ": phone: Layout page fits")
        pg.evaluate("__rail.reset()"); ctx.close()

        errs = [e for e in errs if not (kind == "webkit" and "access control checks" in e)]       # WebKit logs this for a fetch cut off by the test's own navigation (about:blank -> #calc)
        ok(not errs, kind + ": no console error", errs[:3])
    finally:
        b.close()
        stop(srv)


def main():
    which = (sys.argv[1] if len(sys.argv) > 1 else "both")
    from playwright.sync_api import sync_playwright
    kinds = ["chromium", "webkit"] if which == "both" else [which]
    try:
        with sync_playwright() as p_:
            for k in kinds:
                run_browser(k, p_)
        # ---- per user, per Mac, never replicated (no browser needed: the server setting + one more browser run below)
        # user A -> B -> A on the SAME state; and a second Mac (own state) is untouched
        srv, port = serve("peruser", "alice")
        api(port, "POST", "/settings", {"ui_layout": {"alice": {"rail": ["settings", "offload"], "sections": {"setup": ["x"]}}}, "ui_order": {"setup": ["legacy-a", "legacy-b"]}})
        stop(srv)
        d = os.path.join(root, "peruser")
        from playwright.sync_api import sync_playwright as sp2
        with sp2() as p_:
            b = p_.chromium.launch(headless=True)
            try:
                def look(user, port_):
                    ctx = b.new_context(viewport={"width": 1440, "height": 900}); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1')}catch(e){}"); pg = ctx.new_page()
                    pg.goto("http://127.0.0.1:%d/" % port_); pg.wait_for_selector(".tab"); wait_for(lambda: pg.evaluate("!!(S.st && S.st.os_user)"), 20, what="state"); pg.wait_for_timeout(500)
                    r = {"user": pg.evaluate("S.st.os_user"), "rail": pg.evaluate(ORDER), "secs": pg.evaluate("DITLayout.get('sections')")}; ctx.close(); return r
                for user, want_rail, want_secs in (("alice", ["settings", "offload"], {"setup": ["x"]}), ("bob", DEFAULT, {"setup": ["legacy-a", "legacy-b"]}), ("alice", ["settings", "offload"], {"setup": ["x"]})):
                    env_state = os.path.join(d, "state")
                    p2, port2 = serve("peruser", user)
                    try:
                        r = look(user, port2)
                        ok(r["user"] == user, "per user: the page runs as " + user, r)
                        ok(r["rail"][:len(want_rail)] == want_rail and (user == "alice" or r["rail"] == DEFAULT), "per user: %s sees %s" % (user, "their own tab order" if user == "alice" else "the default order, not alice's"), r)
                        ok(r["secs"] == want_secs, "per user: %s section order (a user with nothing saved starts from this Mac's older order)" % user, r)
                        if user == "bob":
                            api(port2, "POST", "/settings", {"ui_layout": {**api(port2, "GET", "/state")["settings"]["ui_layout"], "bob": {"rail": ["reports"], "sections": {}}}})
                            ok(api(port2, "GET", "/state")["settings"]["ui_layout"]["alice"]["rail"] == ["settings", "offload"], "per user: bob's save leaves alice's entry alone")
                    finally:
                        stop(p2)
                # a second Mac = its own state: nothing of alice's
                p3, port3 = serve("mac2", "alice")
                try:
                    ok(api(port3, "GET", "/state")["settings"]["ui_layout"] == {}, "per Mac: a second server has none of the first one's layout")
                finally:
                    stop(p3)
            finally:
                b.close()
        src = open(os.path.join(HERE, "..", "dit", "repl.py")).read()
        ok("`setting` (machine local) is not replicated" in src and '("setting"' not in src.split("TABLES = [")[1].split("]\nPK")[0], "no replication: the settings table is machine local and not in the replicated tables")
        print(json.dumps({"ok": True, "checks": len(CHECKS), "browsers": kinds + ["chromium (per-user run)"], "max_browsers_at_once": 1}))
    except AssertionError as e:
        print("FAIL:", e); print(json.dumps({"ok": False, "passed": sum(1 for c in CHECKS if c[0]), "failed": [c[1] for c in CHECKS if not c[0]]})); sys.exit(1)
    finally:
        for s in SERVERS:
            if s.poll() is None:
                stop(s)


main()
