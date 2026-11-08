"""Headless UI check for "agents fill unreadable slates" (one Playwright Chromium, temp profile, closed at the end; not collected by pytest).
The REAL server and UI run on a seeded private data folder (real slate reader, real thumbnails). The new agent API is MOCKED in the page with Playwright routes,
exactly as the contract says, until feature/slate-agents-api exists:
  setting slate_agent_fill (bool, default true) in /api/state settings, per-field source on c.user[f].src ('typed' = no src | 'slate' | 'agent:<name>'),
  c.suggestion = {fields, agent, note}, POST /api/clip/{id}/slate/accept-suggestion | dismiss-suggestion | undo-agent, GET /api/door/slates/pending.
Checks: agent mark + tooltip, suggestion Accept/Dismiss/note, Undo agent fill, typing over an agent value makes it typed, "Waiting for an agent (N)" filter, offline empty state,
the setting, nothing new when it is off, look A (radius 0, no left stripe) on the new elements, keyboard focus, no native dialog, no console error, 390 px without horizontal scroll.
Screenshots (dark and light, 1440 and 390) go to SHOT_DIR.
usage: DIT_VENV_PY=~/.2t5-dit/test-venv/bin/python python3 tests/ui_slate_agents.py SHOT_DIR"""
import copy, json, os, subprocess, sys, tempfile, time, urllib.parse, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
PORT = 2576
FIX = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/slate-ocr/clips"
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
PY = os.environ.get("DIT_VENV_PY", sys.executable)
os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uisa-", dir=SANDBOX)
vols = tempfile.mkdtemp(prefix="uisavols-")
tdir = os.path.join(FIX, "..", "tools-built", "tools")
ocr = [os.path.join(tdir, d) for d in os.listdir(tdir) if d.startswith("ocr-") and not d.endswith(".new")][0]
seed = subprocess.run([PY, os.path.join(os.path.dirname(__file__), "ui_slate_seed.py"), root, FIX], capture_output=True, text=True, env=dict(os.environ, DIT_SLATE_OCR=ocr))
assert seed.returncode == 0, seed.stderr[-2000:]
env = dict(os.environ, DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0", DIT_DATA=os.path.join(root, "data"),
           DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_REPL_TOKEN="t" * 40, DIT_PEER="http://127.0.0.1:9", HOME=root, DIT_RESERVE_GB="0")
quiet_first_run(env['DIT_STATE_DIR'])
srv = subprocess.Popen([PY, os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=20).read().decode())


TS = "2026-11-08T10:00:00.000Z"
EN, TR, TAIL, PLAIN = "CLIPS/en_marker.mp4", "CLIPS/tr_hand.mp4", "CLIPS/tail_upside_down.mp4", "CLIPS/no_slate_plain.mp4"


def fresh():
    """the mocked server-side truth for the agent feature"""
    return {"setting": True, "online": True, "calls": [], "clips": {
        EN: {"user": {"scene": {"v": "12A", "src": "slate", "conf": .91, "ts": TS, "by": 0}, "shot": {"v": "34", "src": "agent:dit", "ts": TS, "by": 0}, "take": {"v": "4", "src": "agent:dit", "ts": TS, "by": 0}}, "sug": None, "unread": False, "prev": {}},
        TR: {"user": {}, "sug": None, "unread": True, "prev": {}},
        TAIL: {"user": {}, "sug": {"fields": {"scene": "73", "shot": "365", "take": "A"}, "agent": "dit", "note": "Chalk board, lower half is clear: SC 73 / SH 365 / TK A. The 3 could be an 8 in the scene number."}, "unread": True, "prev": {}},
        PLAIN: {"user": {"scene": {"v": "TYPED-7", "ts": TS, "by": 0}}, "sug": None, "unread": False, "prev": {}}}}


M = fresh()
JID = [1]


def rel_of(url):
    seg = urllib.parse.unquote(url.split("/api/clip/")[1].split("/slate/")[0])
    return urllib.parse.unquote(seg.split("~", 1)[1])


def waiting_rels():
    return [r for r, c in M["clips"].items() if c["unread"] and not c["user"] and not c["sug"]]


def install(pg):
    def lib(route):
        r = route.fetch(); j = r.json()
        for c in j.get("clips", []):
            m = M["clips"].get(c["rel"])
            JID[0] = c["job_id"]
            if not m:
                continue
            c["user"] = copy.deepcopy(m["user"]); c["suggestion"] = copy.deepcopy(m["sug"])
            if c.get("slate") is not None:
                c["slate"]["unread"] = m["unread"] and not m["user"]
                if m["unread"]:
                    c["slate"]["fields"] = {}; c["slate"]["conf"] = None
        route.fulfill(json=j)
    def state(route):
        r = route.fetch(); j = r.json(); j.setdefault("settings", {})["slate_agent_fill"] = M["setting"]; route.fulfill(json=j)
    def settings(route):
        b = json.loads(route.request.post_data or "{}")
        if "slate_agent_fill" in b:
            M["setting"] = bool(b["slate_agent_fill"]); M["calls"].append(("settings", b)); return route.fulfill(json={"ok": True})
        route.continue_()
    def fields(route):
        b = json.loads(route.request.post_data or "{}"); m = M["clips"].get(b.get("rel"))
        if not m:
            return route.continue_()
        for f, v in b["fields"].items():
            m["user"][f] = {"v": v, "ts": TS, "by": 0}          # typing over anything makes it 'typed': no src
            if v == "":
                m["user"].pop(f)
        M["calls"].append(("fields", b)); route.fulfill(json={"ok": True, "user": copy.deepcopy(m["user"])})
    def act(route):
        u = route.request.url; what = u.rsplit("/", 1)[1]; m = M["clips"][rel_of(u)]; M["calls"].append((what, rel_of(u)))
        if what == "accept-suggestion":
            sg = m["sug"]; m["prev"] = {"sug": sg}
            for f, v in sg["fields"].items():
                m["user"][f] = {"v": v, "src": "agent:" + sg["agent"], "ts": TS, "by": 0}
            m["sug"] = None
        elif what == "dismiss-suggestion":
            m["sug"] = None
        elif what == "undo-agent":
            for f in [f for f, e in m["user"].items() if str(e.get("src", "")).startswith("agent:")]:
                m["user"].pop(f)
            if m["prev"].get("sug"):
                m["sug"] = m["prev"]["sug"]; m["prev"] = {}
        route.fulfill(json={"ok": True, "user": copy.deepcopy(m["user"]), "suggestion": copy.deepcopy(m["sug"])})
    def pending(route):
        w = waiting_rels(); route.fulfill(json={"n": len(w), "online": M["online"], "clips": [{"job_id": JID[0], "rel": r} for r in w]})
    pg.route("**/api/library*", lib); pg.route("**/api/state", state); pg.route("**/api/settings", settings); pg.route("**/api/clip/fields", fields)
    pg.route("**/api/clip/*/slate/*", act); pg.route("**/api/door/slates/pending", pending)
    pg.route("**/api/setup/deps", lambda r: r.fulfill(json={"mac": {"host": "test"}, "first_run": False, "setup_needed": False, "items": []}))   # the first-run API is not part of this check
    pg.route("**/api/setup/gates", lambda r: r.fulfill(json={"gates": {}}))


AUDIT = """() => {
  const sel = '.sug, .sug *, .agz, .agz *, .ag, .wait-note, .wait-note *, .chip.fa, .chip.fa *, #lwait, label.f.fa small, .slate .sf';
  const bad = [];
  document.querySelectorAll(sel).forEach((e) => { const cs = getComputedStyle(e);
    const r = ['borderTopLeftRadius','borderTopRightRadius','borderBottomLeftRadius','borderBottomRightRadius'].some((k) => parseFloat(cs[k]) > 0);
    const left = parseFloat(cs.borderLeftWidth) > parseFloat(cs.borderRightWidth) || /inset\\s+[1-9]/.test(cs.boxShadow || '');
    if (r || left) bad.push((e.className && e.className.baseVal === undefined ? e.className : e.tagName) + (r ? ' radius' : '') + (left ? ' left-stripe' : '')); });
  return { n: document.querySelectorAll(sel).length, bad };
}"""

out = {"ok": False, "browser_instances": 1}
try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 40, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []

        def page(w, h, theme):
            ctx = b.new_context(viewport={"width": w, "height": h}); ctx.add_init_script("try{localStorage.setItem('dit-theme','%s')}catch(e){}" % theme)
            pg = ctx.new_page(); install(pg)
            pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
            return ctx, pg

        def library(pg):
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab", timeout=15000)
            pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="library"]'); pg.wait_for_selector(".clr", timeout=15000)
            pg.wait_for_function("document.querySelectorAll('.clr .slate img').length >= 3", timeout=10000) if False else None
            pg.wait_for_timeout(700)

        def shot(pg, name):
            if shots:
                pg.screenshot(path=os.path.join(shots, name))

        row = lambda pg, n: pg.locator('.clr[data-k$="CLIPS/%s"]' % n)

        # ---------- functional pass: dark, 1440 ----------
        ctx, pg = page(1440, 1100, "dark"); library(pg)
        en, tr, tail, plain = (row(pg, n) for n in ("en_marker.mp4", "tr_hand.mp4", "tail_upside_down.mp4", "no_slate_plain.mp4"))
        out["agent_chips_marked"] = en.locator(".chip.val.fa").count() == 2 and en.locator(".chip.val.fa small.ag").count() == 2
        out["agent_tooltip_names_agent"] = "agent dit" in (en.locator(".chip.val.fa").first.get_attribute("title") or "").lower()
        out["slate_mark_distinct"] = en.locator(".chip.val.fs").count() == 1 and en.locator(".chip.val.fa").count() == 2
        out["slate_chip_says_mixed"] = "slate + agent" in en.locator(".slate").inner_text().lower()
        out["undo_agent_visible_on_row"] = en.locator("[data-undo-agent]").count() == 1 and "undo agent fill" in en.locator("[data-undo-agent]").inner_text().lower()
        out["typed_row_has_no_new_ui"] = plain.locator(".sug, [data-undo-agent], .ag").count() == 0
        if os.environ.get("DBG"):
            print("SETTINGS", pg.evaluate("JSON.stringify(S.st.settings)")); print("KEYS", pg.evaluate("[...document.querySelectorAll('.clr')].map(e=>e.dataset.k)")); print("TAIL", pg.evaluate("(document.querySelector('.clr[data-k$=\"tail_upside_down.mp4\"]')||{}).outerHTML")[:2500]); print("ERRS", errs)
        st = tail.locator(".sug").inner_text().lower()
        out["suggestion_text"] = "agent suggests" in st and "sc 73 · sh 365 · tk a" in st
        out["suggestion_note"] = "lower half is clear" in st and "from dit" in st
        out["suggestion_buttons"] = tail.locator("[data-sug-accept]").inner_text() == "Accept" and tail.locator("[data-sug-dismiss]").inner_text() == "Dismiss"
        out["waiting_chip_on_unread"] = "waiting for an agent" in tr.locator(".slate").inner_text().lower() and "waiting for an agent" not in tail.locator(".slate").inner_text().lower()
        wb = pg.locator("#lwait")
        out["filter_label"] = wb.inner_text() == "Waiting for an agent (1)"
        wb.click(); pg.wait_for_timeout(300)
        out["filter_shows_only_waiting"] = pg.locator(".clr").count() == 1 and tr.count() == 1 and "waits" not in pg.inner_text(".wait-note") and "connected" in pg.inner_text(".wait-note")
        out["filter_pressed"] = wb.get_attribute("aria-pressed") == "true"
        wb.click(); pg.wait_for_timeout(200)
        out["filter_off_shows_all"] = pg.locator(".clr").count() == 4
        # keyboard: Tab to Accept, a visible focus ring, Enter accepts
        for _ in range(80):
            pg.keyboard.press("Tab")
            if pg.evaluate("document.activeElement && document.activeElement.hasAttribute('data-sug-accept')"):
                break
        ring = pg.evaluate("(() => { const e = document.activeElement, cs = getComputedStyle(e); return e.hasAttribute('data-sug-accept') && cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) >= 2; })()")
        out["accept_keyboard_focus_ring"] = bool(ring)
        pg.keyboard.press("Enter"); pg.wait_for_selector('#undo:not([hidden])', timeout=6000)
        out["accept_posted"] = ("accept-suggestion", TAIL) in M["calls"]
        out["accept_fills_with_agent_mark"] = tail.locator(".chip.val.fa").count() == 3 and tail.locator(".sug").count() == 0
        out["accept_undo_message"] = "dit filled sc 73" in pg.inner_text("#undo").lower() and pg.locator("#undo-go").count() == 1
        out["accept_focus_moves_on"] = pg.evaluate("document.activeElement && document.activeElement.hasAttribute('data-undo-agent')")
        out["slate_chip_says_agent"] = "filled by agent" in tail.locator(".slate").inner_text().lower()
        out["filter_count_after_accept"] = pg.locator("#lwait").inner_text() == "Waiting for an agent (1)"
        # Undo in the message brings the suggestion back
        pg.click("#undo-go"); pg.wait_for_timeout(500)
        out["undo_restores_suggestion"] = tail.locator(".sug").count() == 1 and tail.locator(".chip.val.fa").count() == 0 and ("undo-agent", TAIL) in M["calls"]
        # dismiss
        tail.locator("[data-sug-dismiss]").click(); pg.wait_for_timeout(500)
        out["dismiss_posted_and_said"] = ("dismiss-suggestion", TAIL) in M["calls"] and tail.locator(".sug").count() == 0 and "dismissed" in pg.inner_text("#toast").lower()
        out["dismissed_clip_waits_again"] = pg.locator("#lwait").inner_text() == "Waiting for an agent (2)"
        # typing over an agent value makes it typed: edit Shot on en_marker
        en.locator("[data-open]").click(); pg.wait_for_selector('.clr[data-k$="en_marker.mp4"] input[data-f="shot"]')
        out["editor_marks_agent_fields"] = en.locator("label.f.fa small.ag").count() == 2
        inp = en.locator('input[data-f="shot"]'); inp.fill("99"); inp.press("Enter"); pg.wait_for_timeout(700)
        out["typed_over_becomes_typed"] = en.locator(".chip.val.fa").count() == 1 and "shot 99" in en.inner_text().lower() and "src" not in M["clips"][EN]["user"]["shot"] and en.locator("label.f.fa small.ag").count() == 1
        out["byline_names_agent"] = "filled by agent dit" in pg.inner_text('.clr[data-k$="en_marker.mp4"] [data-by]').lower()
        # Undo agent fill removes only the agent values
        en.locator("[data-undo-agent]").click(); pg.wait_for_timeout(600)
        u = M["clips"][EN]["user"]
        out["undo_agent_fill_keeps_typed_and_slate"] = "take" not in u and u["shot"]["v"] == "99" and u["scene"]["src"] == "slate" and en.locator(".chip.val.fa").count() == 0 and "undone" in pg.inner_text("#toast").lower()
        out["undo_button_gone_when_nothing_to_undo"] = en.locator("[data-undo-agent]").count() == 0
        # the drawer shows the suggestion and the same buttons
        tail.locator("[data-drawer]").first.click(); pg.wait_for_selector(".drw-panel .drw-sec", timeout=5000)
        out["drawer_has_agent_block"] = pg.locator(".drw-panel [data-agz]").count() == 1
        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
        # look A on the new elements, with a suggestion, agent chips, the filter note and the waiting chip all on screen
        pg.click("#lwait"); pg.wait_for_timeout(250)
        a1 = pg.evaluate(AUDIT); pg.click("#lwait"); pg.wait_for_timeout(250); a2 = pg.evaluate(AUDIT)
        out["look_a_new_elements"] = (a1["n"] + a2["n"]) > 10 and not a1["bad"] and not a2["bad"]
        if not out["look_a_new_elements"]:
            out["look_a_detail"] = [a1, a2]
        ctx.close()

        # ---------- setting: on / off, nothing new when off ----------
        M.update(fresh())
        ctx, pg = page(1440, 1100, "dark"); library(pg)
        pg.click('.tab[data-v="more"]'); pg.click('.mitem[data-go="setup"]'); pg.wait_for_selector("#sl-agent", timeout=10000)
        out["setting_default_on"] = pg.is_checked("#sl-agent")
        out["setting_label_and_hint"] = pg.inner_text("#sl-agent + span h4") == "Agents can fill unreadable slates" and len(pg.inner_text("#sl-agent + span p")) < 170
        pg.uncheck("#sl-agent"); pg.wait_for_selector("#sl-msg:not([hidden])", timeout=6000); pg.wait_for_timeout(400)
        out["setting_off_saved"] = M["setting"] is False and "do not fill" in pg.inner_text("#sl-msg").lower()
        pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="library"]'); pg.wait_for_selector(".clr"); pg.wait_for_timeout(500)
        out["off_shows_nothing_new"] = (pg.locator(".sug").count() == 0 and pg.locator("#lwait:visible").count() == 0 and pg.locator(".slate .sf.wt").count() == 0
                                         and "waiting for an agent" not in pg.inner_text("#main").lower() and "agent suggests" not in pg.inner_text("#main").lower())
        out["off_keeps_existing_agent_mark"] = row(pg, "en_marker.mp4").locator(".chip.val.fa").count() == 2
        pg.click('.tab[data-v="more"]'); pg.click('.mitem[data-go="setup"]'); pg.wait_for_selector("#sl-agent"); pg.check("#sl-agent"); pg.wait_for_timeout(500)
        out["setting_on_again"] = M["setting"] is True
        ctx.close()

        # ---------- offline: the empty state waits until online ----------
        M.update(fresh()); M["online"] = False; M["clips"][TR]["unread"] = False; M["clips"][TR]["user"] = {"scene": {"v": "5B", "ts": TS, "by": 0}}
        ctx, pg = page(1440, 1100, "dark"); library(pg)
        out["offline_no_waiting_no_button"] = pg.locator("#lwait:visible").count() == 0
        M["clips"][TR].update(unread=True, user={})
        pg.reload(); pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="library"]'); pg.wait_for_selector(".clr"); pg.wait_for_timeout(500)
        pg.click("#lwait"); pg.wait_for_timeout(300)
        out["offline_note_says_waits"] = "offline" in pg.inner_text(".wait-note").lower() and "until it is online again" in pg.inner_text(".wait-note").lower()
        ctx.close()

        # ---------- screenshots: dark / light x 1440 / 390 ----------
        for theme in ("dark", "light"):
            for w, h in ((1440, 1250), (390, 1900)):
                M.update(fresh())
                ctx, pg = page(w, h, theme); library(pg)
                tag = "%s-%d" % (theme, w)
                if w == 390:
                    out["phone_no_hscroll_%s" % theme] = pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                    sizes = pg.evaluate("[...document.querySelectorAll('[data-sug-accept],[data-sug-dismiss],[data-undo-agent],#lwait')].map(e=>e.getBoundingClientRect().height)")
                    out["phone_tap_targets_%s" % theme] = bool(sizes) and min(sizes) >= 30
                shot(pg, "1-clips-agent-fill-and-suggestion-%s.png" % tag)
                pg.click("#lwait"); pg.wait_for_timeout(300); shot(pg, "2-filter-waiting-%s.png" % tag)
                M["online"] = False; M["clips"][TR].update(unread=False, user={"scene": {"v": "5B", "ts": TS, "by": 0}}); pg.reload()
                pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="library"]'); pg.wait_for_selector(".clr"); pg.wait_for_timeout(500)
                pg.evaluate("window.DITSlate.L.wait = true; window.DITSlate.reload()"); pg.wait_for_timeout(600)
                shot(pg, "3-filter-empty-mac-offline-%s.png" % tag)
                M["online"] = True; M["clips"][TR].update(unread=True, user={})
                pg.reload(); pg.click('.tab[data-v="reports"]'); pg.click('#phead [data-go="library"]'); pg.wait_for_selector(".clr"); pg.wait_for_timeout(500)
                tail_row = pg.locator('.clr[data-k$="tail_upside_down.mp4"] [data-drawer]').first
                tail_row.click(); pg.wait_for_selector(".drw-panel .drw-sec"); pg.wait_for_timeout(500); shot(pg, "4-drawer-suggestion-%s.png" % tag)
                pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
                pg.click('.tab[data-v="more"]'); pg.click('.mitem[data-go="setup"]'); pg.wait_for_selector("#sl-agent")
                pg.locator("#sl-on").scroll_into_view_if_needed(); pg.evaluate("window.scrollBy(0, -80)"); pg.wait_for_timeout(300)
                shot(pg, "5-setting-%s.png" % tag)
                ctx.close()
        out["console_errors"] = errs
        out["native_dialogs"] = dialogs
        b.close()
    checks = {k: v for k, v in out.items() if isinstance(v, bool) and k != "ok"}
    out["failed"] = [k for k, v in checks.items() if not v]
    out["ok"] = not out["failed"] and not out["console_errors"] and not out["native_dialogs"]
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
    print(json.dumps(out, indent=1))
    print("root:", root, "vols:", vols)
sys.exit(0 if out["ok"] else 1)
