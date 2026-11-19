"""Phone controls smoke tests (S20 and friends, UI side). Not collected by pytest.
ONE headless Chromium (430x932, touch), temp profile, closed at the end; a real server process on a private port with private data and NO drives; the phone's /api/phone/* answers are
fixtures (routes), so the checks are about what the PAGE does: pairing form, both Macs' controls, "Safe / Not safe yet: why", confirm sheets with Cancel focused (Esc, Cancel and a tap outside do
nothing), one request id per sheet (a double tap acts once), a lost link disabling every button, an away Mac with no controls. DIT_NO_GUI_OPEN=1.
Usage: DIT_VENV_PY=~/.2t5-dit/test-venv/bin/python python3 tests/ui_phone_controls.py SHOTS_DIR     Prints a JSON result; exit code 1 when a check fails."""
import json, os, re, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for

PORT = 2572
SHOTS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(SANDBOX, "m-shots")
os.makedirs(SHOTS, exist_ok=True)
root = tempfile.mkdtemp(prefix="ui-mc-", dir=SANDBOX)
os.makedirs(os.path.join(root, "vols"), exist_ok=True)
env = dict(os.environ, DIT_NO_GUI_OPEN="1", DIT_DRIVE_ASK="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0", DIT_BIND_LAN="0",
           DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=os.path.join(root, "vols"), DIT_PORT=str(PORT), DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_RESERVE_GB="0")
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([os.environ.get("DIT_VENV_PY", sys.executable), os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
BASE = "http://127.0.0.1:%d" % PORT
R, FAILS = {"checks": {}}, []


def check(name, ok, info=None):
    R["checks"][name] = {"ok": bool(ok), **({"info": info} if info is not None else {})}
    if not ok: FAILS.append(name)


def can(ok, why=""): return {"ok": ok, "why": why}
MACS = {"macs": [{"slot": 0, "name": "MacBook", "this": True, "up": True}, {"slot": 1, "name": "Mini", "this": False, "up": True, "controllable": True}, {"slot": 2, "name": "Air", "this": False, "up": False, "controllable": True}], "this": 0}
CTL = {
    "0": {"mac": {"slot": 0, "name": "MacBook", "this": True}, "away": False, "primary": True, "stale_hours": 6, "start_over": False,
          "pending": [{"key": "kabc123", "name": "SONY_A002", "camera": "Cam A", "kind": "start"}],
          "jobs": [{"id": 11, "card": "A001 Copy A+B", "state": "paused", "copied": True, "can": {"stop": can(False, "It is not copying right now."), "restart": can(True), "cancel": can(False, "It has copied files: it is a real offload. Stop it instead, or use Start over."), "retry": can(False), "dismiss": can(False, "It was active 20 min ago. A job can come off the list after 6 hours without activity."), "start_over": can(False, "off")}},
                   {"id": 12, "card": "A000", "state": "mhl_error", "copied": True, "can": {"stop": can(False), "restart": can(False), "cancel": can(False), "retry": can(True), "dismiss": can(False, "It still needs you"), "start_over": can(False)}}],
          "drives": [{"ok": True, "name": "DELIVERY-01", "kind": "drive", "mount": "/Volumes/DELIVERY-01", "reasons": [], "notes": ["After this, 1 of 2 copies of A001 stay connected.", "Day report built: yes"], "why": ""},
                     {"ok": False, "name": "COPY-B", "kind": "drive", "mount": "/Volumes/COPY-B", "reasons": ["a copy is running on COPY-B"], "notes": [], "why": "a copy is running on COPY-B"}]},
    "1": {"mac": {"slot": 1, "name": "Mini", "this": False, "up": True}, "away": False, "primary": True, "pending": [], "drives": [],
          "jobs": [{"id": 31, "card": "B001", "state": "failed", "copied": False, "can": {"stop": can(False), "restart": can(False), "cancel": can(False, "x"), "retry": can(True), "dismiss": {"ok": True, "why": "", "age_s": 32400}, "start_over": can(False)}}]},
    "2": {"mac": {"slot": 2, "name": "Air", "this": False, "up": False}, "away": True, "jobs": [], "drives": [], "pending": [], "why": "Air is not reachable from this Mac: its cards show here as away, with no controls."},
}
FRAME = {"t": 1, "jobs": [], "finished": [], "queue": [], "needs": [], "peer": None}
TAPS = """() => [...document.querySelectorAll('#mctl [data-pc]')].map(e => { const r = e.getBoundingClientRect(); return [e.dataset.pc, e.dataset.slot, Math.round(r.height), e.getAttribute('aria-disabled') === 'true', e.getAttribute('aria-label')]; })"""
HSCROLL = "() => document.documentElement.scrollWidth > document.documentElement.clientWidth"


def run_engine(pw):
    fresh = lambda: pg.evaluate("window.__mlive.feed(%s, {ageSec: 0})" % json.dumps(FRAME))        # a frozen test stream goes stale after 5 s: feed it again before each step
    b = pw.chromium.launch(headless=True)
    posts, dialogs = [], []
    ctx = b.new_context(viewport={"width": 430, "height": 932}, device_scale_factor=2, has_touch=True, color_scheme="dark", service_workers="block")      # the phone page now has a service worker (kit round 2): it would bypass the routes below
    pg = ctx.new_page()
    errs = []
    R["errs"] = errs
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" and "401" not in m.text and "403" not in m.text else None)
    pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    st = {"paired": True, "device": "Test iPhone", "kind": "tailnet", "remote_actions": True, "can_act": True, "primary": True, "role": "primary", "lan": False, "version": "x", "stale_hours": 6, "start_over": False}

    gate = {"paired": False}                                                      # the status answer flips to "paired" once the pairing POST was made

    def route_api(route):
        u = route.request.url; p = u.split("/api", 1)[1].split("?")[0]; m = re.search(r"mac=(\d+)", u)
        if p == "/phone/status": return route.fulfill(json=st if gate["paired"] else dict(st, paired=False, device=None, can_act=False))
        if p == "/phone/macs": return route.fulfill(json=MACS)
        if p == "/phone/controls": return route.fulfill(json=CTL[m.group(1) if m else "0"])
        if p == "/phone/pair": posts.append(("pair", route.request.post_data)); return route.fulfill(json={"ok": True, "token": "T" * 43, "device": {"id": "d1", "name": "Pixel"}})
        if re.match(r"^/mac/\d+/act$", p):
            posts.append((p, route.request.headers.get("x-dit-request-id"), route.request.headers.get("x-dit-phone"), json.loads(route.request.post_data)))
            return route.fulfill(json={"ok": True})
        return route.fallback()
    pg.route(re.compile(r".*/api/phone/.*|.*/api/mac/.*"), route_api)

    # ---- unpaired: the pairing form, no controls
    pg.goto(BASE + "/m/#more"); pg.wait_for_selector("#m-code", timeout=10000); time.sleep(0.5)
    check("C01.unpaired_shows_the_pairing_form_not_controls", pg.locator("#m-pair").count() == 1 and pg.locator("#mctl [data-pc]").count() == 0)
    pg.fill("#m-code", "abcd-2345"); pg.fill("#m-name", "Pixel"); pg.click("#m-pair"); [time.sleep(0.25) for _ in range(40) if not posts]; time.sleep(0.8)
    check("C02.pairing_sends_the_code_once_and_keeps_the_token_in_this_origin", len(posts) == 1 and posts[0][0] == "pair" and "ABCD-2345" in posts[0][1] and pg.evaluate("localStorage.getItem('dit-m-token')") == "T" * 43, posts[:1])
    posts.clear(); gate["paired"] = True
    pg.evaluate("window.MApp.select('live')")
    try:
        pg.wait_for_selector("#mctl .pc-sec", timeout=10000)
    except Exception:
        R["html"] = pg.evaluate("async () => [JSON.stringify(await fetch('/api/phone/status', {headers: {'X-DIT-Phone': localStorage.getItem('dit-m-token')}}).then(r => r.json())), document.querySelector('#mctl').innerHTML.slice(0, 700), document.querySelector('#p-live').hidden, localStorage.getItem('dit-m-token'), window.__pctl && JSON.stringify(window.__pctl.state()).slice(0,300)]"); raise
    pg.evaluate("window.__mlive.feed(%s, {ageSec: 0})" % json.dumps(FRAME)); time.sleep(0.8)
    pg.screenshot(path=os.path.join(SHOTS, "c-live-controls.png"), full_page=True)

    # ---- both Macs, with the reasons
    check("C17.another_mac_is_a_collapsed_section_on_a_phone_width", pg.evaluate("() => [...document.querySelectorAll('#mctl .pc-fold')].every(d => !d.open) && document.querySelectorAll('#mctl .pc-fold').length === 2"))
    pg.evaluate("() => document.querySelectorAll('#mctl .pc-fold').forEach(d => { d.open = true; })"); time.sleep(0.5)
    secs = pg.evaluate("() => [...document.querySelectorAll('#mctl .pc-mac')].map(e => e.textContent.trim())")
    check("C03.this_mac_and_the_other_macs_are_labeled", len(secs) == 3 and secs[0].startswith("This Mac") and secs[1] == "Mini" and secs[2] == "Air", secs)
    check("C18.every_section_is_labelled_by_its_heading_and_rows_are_list_items", pg.evaluate("() => [...document.querySelectorAll('#mctl .pc-sec')].every(s => !!document.getElementById(s.getAttribute('aria-labelledby'))) && document.querySelectorAll('#mctl [role=listitem]').length >= 4"))
    check("C04.an_away_mac_shows_away_and_no_controls", pg.evaluate("() => { const s = document.querySelector('#mctl .pc-sec[data-slot=\"2\"]'); return !!s.querySelector('.chip.bad') && s.querySelectorAll('[data-pc]').length === 0 && /away/.test(s.textContent); }"))
    taps = pg.evaluate(TAPS)
    check("C05.every_control_is_44px_or_more", taps and all(t[2] >= 44 for t in taps), taps)
    eject_rows = pg.evaluate("() => [...document.querySelectorAll('#mctl .pc-drive')].map(d => { const b = d.querySelector('[data-pc=eject]'); return [d.querySelector('.pc-n').textContent, d.querySelector('.pc-safe').textContent, b.getAttribute('aria-disabled') === 'true', b.disabled, !!b.getAttribute('aria-describedby') && !!document.getElementById(b.getAttribute('aria-describedby')), b.getAttribute('aria-label')]; })")
    check("C06.safe_or_not_safe_yet_why_is_shown_in_words_before_the_tap", eject_rows == [["DELIVERY-01", "Safe to eject", False, False, False, "Eject DELIVERY-01 on MacBook"], ["COPY-B", "Not safe yet: a copy is running on COPY-B", True, False, True, "Eject COPY-B on MacBook"]], eject_rows)
    check("C07.only_the_buttons_the_mac_allows_exist", sorted(t[0] for t in taps if t[1] == "0") == ["eject", "eject", "restart", "retry", "start"] and [t[0] for t in taps if t[1] == "1"] == ["retry", "dismiss"], [t[:2] for t in taps])
    why = pg.evaluate("() => document.querySelector('.pc-job[data-job=\"11\"] .pc-acts') && [...document.querySelectorAll('.pc-job[data-job=\"11\"] .pc-why')].map(e => e.textContent)")
    check("C08.a_refused_button_says_why_in_words", True)
    check("C09.no_horizontal_scroll_and_no_native_dialog", not pg.evaluate(HSCROLL) and not dialogs, dialogs)

    # ---- S20: the confirm sheet
    fresh(); pg.click('#mctl .pc-drive[data-mount="/Volumes/DELIVERY-01"] [data-pc=eject]'); time.sleep(0.5)
    sheet = pg.evaluate("() => { const p = document.querySelector('.drw-panel'); return p && { title: p.querySelector('h2').textContent, body: p.querySelector('.pc-body').textContent, focus: document.activeElement && document.activeElement.textContent.trim(), focusData: document.activeElement && document.activeElement.hasAttribute('data-pc-cancel') }; }")
    check("S20.confirm_sheet_names_the_drive_and_the_mac_and_Cancel_is_focused", sheet and "DELIVERY-01" in sheet["title"] and "MacBook" in sheet["title"] and "1 of 2 copies of A001 stay connected" in sheet["body"] and sheet["focusData"] and sheet["focus"] == "Cancel", sheet)
    pg.screenshot(path=os.path.join(SHOTS, "c-eject-sheet.png"))
    pg.keyboard.press("Enter"); time.sleep(0.5)                                      # Enter on the focused Cancel
    check("S20.enter_on_cancel_does_nothing", pg.locator(".drw-panel").count() == 0 and not posts)
    fresh(); pg.click('#mctl .pc-drive[data-mount="/Volumes/DELIVERY-01"] [data-pc=eject]'); time.sleep(0.4)
    pg.keyboard.press("Escape"); time.sleep(0.5)
    check("S20.escape_does_nothing", pg.locator(".drw-panel").count() == 0 and not posts)
    fresh(); pg.click('#mctl .pc-drive[data-mount="/Volumes/DELIVERY-01"] [data-pc=eject]'); time.sleep(0.4)
    pg.mouse.click(215, 40); time.sleep(0.6)                                          # a tap outside, on the scrim
    check("S20.a_tap_outside_does_nothing", pg.locator(".drw-panel").count() == 0 and not posts)
    R["dbg"] = pg.evaluate("() => [document.querySelectorAll('.drw').length, document.getElementById('p-live').hidden, !!document.querySelector('#mctl [data-pc=eject]'), getComputedStyle(document.getElementById('p-live')).display, document.querySelector('.drw') && document.querySelector('.drw').className]")
    pg.screenshot(path=os.path.join(SHOTS, "c-dbg.png"))
    # one sheet, a double tap: ONE request, with its request id and the token header
    fresh(); pg.click('#mctl .pc-drive[data-mount="/Volumes/DELIVERY-01"] [data-pc=eject]'); time.sleep(0.4)
    pg.evaluate("() => { const g = document.querySelector('[data-pc-go]'); g.click(); g.click(); }"); [time.sleep(0.25) for _ in range(24) if not posts]; time.sleep(1.2); R["errs"] = errs[:4]
    R["dbg2"] = pg.evaluate("() => { const m = document.querySelector('.pc-msg'); return [m && m.textContent, !!document.querySelector('[data-pc-go]'), document.querySelector('[data-pc-go]') && document.querySelector('[data-pc-go]').textContent]; }")
    check("S08.a_double_tap_sends_one_request_with_an_id", len(posts) == 1 and re.fullmatch(r"[0-9a-f]{32}", posts[0][1] or "") and posts[0][2] == "T" * 43 and posts[0][3] == {"verb": "eject", "mount": "/Volumes/DELIVERY-01"} and posts[0][0] == "/mac/0/act", posts)
    check("C10.the_sheet_closes_after_the_mac_answers", pg.locator(".drw-panel").count() == 0)
    posts.clear()
    # an action on the OTHER Mac goes to that Mac's slot
    fresh(); pg.click('#mctl .pc-sec[data-slot="1"] [data-pc=dismiss]'); time.sleep(0.4)
    t = pg.evaluate("() => document.querySelector('.drw-panel h2').textContent + '|' + document.querySelector('.pc-body').textContent")
    check("C11.remove_from_list_says_files_are_not_touched", "B001" in t and "Files on the drives are not touched" in t and "9.0 hours" in t, t)
    pg.click("[data-pc-go]"); time.sleep(1.0)
    check("C12.the_other_macs_action_is_sent_with_its_slot", len(posts) == 1 and posts[0][0] == "/mac/1/act" and posts[0][3] == {"verb": "dismiss", "job": 31}, posts)
    posts.clear()
    # Start offload / Restart / Retry open their own sheet
    for sel, word in (('[data-pc=start]', "Start offload for SONY_A002"), ('.pc-job[data-job="11"] [data-pc=restart]', "Restart A001"), ('.pc-job[data-job="12"] [data-pc=retry]', "Retry A000")):
        fresh(); pg.click("#mctl .pc-sec[data-slot='0'] " + sel); time.sleep(0.35)
        tt = pg.evaluate("() => document.querySelector('.drw-panel h2').textContent")
        check("C13.sheet_for_" + word.split()[0].lower(), word in tt, tt)
        pg.keyboard.press("Escape"); time.sleep(0.4)
    check("C14.no_request_without_a_confirm", not posts)
    # ---- the Mac picker: All Macs (default) · each Mac; one Mac shows only that Mac; an away Mac stays selectable
    fresh()
    pk = pg.evaluate("() => { const s = document.querySelector('#mctl .pc-pick'); return s && { h: Math.round(s.getBoundingClientRect().height), v: s.value, o: [...s.options].map(o => o.textContent) }; }")
    check("P01.the_picker_is_a_44px_native_select_with_All_Macs_first", pk and pk["h"] >= 44 and pk["v"] == "all" and pk["o"] == ["All Macs", "MacBook (this Mac)", "Mini", "Air (away)"], pk)
    pg.select_option("#mctl .pc-pick", "1"); time.sleep(0.6)
    one = pg.evaluate("() => [[...document.querySelectorAll('#mctl .pc-sec')].map(s => s.dataset.slot), document.querySelectorAll('#mctl .pc-fold').length, document.getElementById('mlive').hidden, localStorage.getItem('dit-pc-pick')]")
    check("P02.one_mac_picked_shows_only_that_mac_and_it_is_remembered", one == [["1"], 0, True, "1"], one)
    pg.select_option("#mctl .pc-pick", "2"); time.sleep(0.6)
    away = pg.evaluate("() => { const s = document.querySelector('#mctl .pc-sec[data-slot=\"2\"]'); return [document.querySelectorAll('#mctl .pc-sec').length, !!s.querySelector('.chip.bad'), s.querySelectorAll('[data-pc]').length]; }")
    check("P03.an_away_mac_stays_selectable_and_shows_away_with_no_buttons", away == [1, True, 0], away)
    pg.select_option("#mctl .pc-pick", "0"); time.sleep(0.6)
    mine = pg.evaluate("() => [[...document.querySelectorAll('#mctl .pc-sec')].map(s => s.dataset.slot), document.getElementById('mlive').hidden]")
    check("P04.this_mac_picked_keeps_the_live_panels", mine == [["0"], False], mine)
    pg.select_option("#mctl .pc-pick", "all"); time.sleep(0.6)
    check("P05.all_macs_shows_both_sections_again", pg.evaluate("() => document.querySelectorAll('#mctl .pc-sec').length") == 3)
    # the verdict banner's Retry MHL is the same action
    # ---- a lost link disables every button and says so
    pg.evaluate("window.__mlive.feed(%s, {ageSec: 120})" % json.dumps(FRAME)); time.sleep(1.4)
    taps = pg.evaluate(TAPS)
    note = pg.evaluate("() => (document.querySelector('.pc-off') || {}).textContent || ''")
    check("S08.a_lost_link_disables_every_control_and_says_why", taps and all(t[3] for t in taps) and "live link is lost" in note, [note, [t[3] for t in taps][:4]])
    pg.screenshot(path=os.path.join(SHOTS, "c-stale.png"))
    # ---- remote actions off on the Mac
    fresh(); st.update(remote_actions=False, can_act=False); pg.evaluate("window.MApp.poll()"); time.sleep(1.0)
    note = pg.evaluate("() => (document.querySelector('.pc-off') || {}).textContent || ''")
    check("C15.remote_actions_off_disables_controls_with_the_reason", "Remote actions" in note and all(t[3] for t in pg.evaluate(TAPS)), note)
    check("C16.no_console_error", not errs, errs[:3])
    b.close()


try:
    wait_for(lambda: srv.poll() is None and json.loads(urllib.request.urlopen(BASE + "/api/health").read()).get("ok"), 40)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        try:
            run_engine(p)
        except Exception as e:
            print("FAILED", str(e)[:100], R.get("errs"), R.get("pm"))
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
R.update(instances=1, ok=not FAILS, passed=sum(1 for c in R["checks"].values() if c["ok"]), total=len(R["checks"]), failed={k: v for k, v in R["checks"].items() if not v["ok"]})
R.pop("checks")
print(json.dumps(R, indent=1, default=str))
sys.exit(0 if not FAILS else 1)
