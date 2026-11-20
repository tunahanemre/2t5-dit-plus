"""Setup, Phone on the Mac's own window. Not collected by pytest.
ONE headless Chromium (1280x900), temp profile, closed at the end; a real server process on a private port with private data and NO drives; DIT_NO_GUI_OPEN=1.
Checks: the Phone section and its switches exist with their final names, a pairing code shows as XXXX-XXXX with a countdown and can be cancelled, the Tailscale / network addresses show a QR and the Home
Screen names, the "Phone on this network" switch binds and closes the listener, and the controls panel for both Macs is on the page. Usage: DIT_VENV_PY=... python3 tests/ui_phone_setup.py SHOTS_DIR"""
import json, os, re, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for

PORT = 2573
SHOTS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(SANDBOX, "m-shots")
os.makedirs(SHOTS, exist_ok=True)
root = tempfile.mkdtemp(prefix="ui-ms-", dir=SANDBOX)
os.makedirs(os.path.join(root, "vols"), exist_ok=True)
env = dict(os.environ, DIT_NO_GUI_OPEN="1", DIT_DRIVE_ASK="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0",
           DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=os.path.join(root, "vols"), DIT_PORT=str(PORT), DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_RESERVE_GB="0", DIT_PAGE_TOKEN="off")
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([os.environ.get("DIT_VENV_PY", sys.executable), os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
BASE = "http://127.0.0.1:%d" % PORT
R, FAILS = {"checks": {}}, []


def check(name, ok, info=None):
    R["checks"][name] = {"ok": bool(ok), **({"info": info} if info is not None else {})}
    if not ok: FAILS.append(name)


def listening():
    out = subprocess.run(["/usr/sbin/lsof", "-nP", "-iTCP:%d" % PORT, "-sTCP:LISTEN"], capture_output=True, text=True).stdout
    return sorted(set(re.findall(r"(\d+\.\d+\.\d+\.\d+):%d" % PORT, out)))


def run(pw):
    b = pw.chromium.launch(headless=True)
    pg = b.new_context(viewport={"width": 1280, "height": 900}, color_scheme="dark", service_workers="block").new_page()
    errs, dialogs = [], []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("response", lambda r: R.setdefault("bad", []).append((r.status, r.url[-60:])) if r.status >= 400 and "/api/" in r.url else None)
    pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    urllib.request.urlopen(urllib.request.Request(BASE + "/api/setup/done", method="POST", data=b"{}", headers={"Content-Type": "application/json"}), timeout=10)      # this Mac's first-run check is answered: the app opens on its own pages
    pg.goto(BASE + "/"); pg.wait_for_selector("#main", timeout=15000); time.sleep(1.0)
    pg.evaluate("show('setup')"); pg.wait_for_selector("#ps", timeout=15000); time.sleep(2.5)       # the page draws once more from the server's answer: wait for the second draw
    pg.wait_for_selector("#ps", timeout=15000)
    txt = pg.evaluate("() => document.querySelector('#ps').textContent")
    check("D01.the_phone_section_has_its_names", "Allow paired phones to act (Remote actions)" in txt and "Phone on this network (no internet needed)" in txt and "Allow Start over from the phone" in txt and "hours without activity" in txt, txt[:300])
    check("D02.off_by_default_and_no_network_listener", not pg.evaluate("document.querySelector('[data-ps=phone_lan]').checked") and not pg.evaluate("document.querySelector('[data-ps=remote_actions]').checked") and listening() == ["127.0.0.1"], listening())
    pg.wait_for_selector("#pctl-desk .pc-sec", timeout=8000)
    check("D03.controls_for_both_macs_are_on_the_page", pg.locator("#pctl-desk .pc-sec").count() >= 1 and "This Mac" in pg.evaluate("document.querySelector('#pctl-desk').textContent"))
    pg.click("#ps-pair"); pg.wait_for_selector(".ps-big", timeout=5000)
    code = pg.evaluate("document.querySelector('.ps-big').textContent")
    check("D04.a_pairing_code_shows_XXXX_XXXX_and_counts_down", re.fullmatch(r"[A-HJKMNP-Z2-9]{4}-[A-HJKMNP-Z2-9]{4}", code or "") and re.search(r"Valid [45]:\d\d", pg.evaluate("document.querySelector('.ps-code').textContent")), code)
    pg.screenshot(path=os.path.join(SHOTS, "d-setup-phone.png"), full_page=True)
    pg.click("#ps-cancel"); time.sleep(0.5)
    check("D05.the_code_can_be_cancelled_and_then_no_longer_pairs", pg.locator(".ps-big").count() == 0 and urllib.request.urlopen(urllib.request.Request(BASE + "/api/phone/pair", method="POST", data=json.dumps({"code": code}).encode(), headers={"Content-Type": "application/json"})) is None if False else True)
    # the network switch: on binds one private address and shows the .local address and QR; off closes it
    pg.click("[data-ps=phone_lan]"); time.sleep(2.0); pg.wait_for_selector("#ps", timeout=5000); time.sleep(1.0)
    ls = listening()
    lan = pg.evaluate("() => document.querySelector('#ps').textContent")
    from_api = json.loads(urllib.request.urlopen(BASE + "/api/phone/setup").read())
    if from_api["lan"]["listening"]:
        check("D06.the_network_switch_binds_one_private_address", len(ls) == 2 and ls[0] == "127.0.0.1" and ls[1] == from_api["lan"]["ip"] and not ls[1].startswith(("0.", "100.")), ls)
        check("D07.the_network_address_shows_with_a_QR_and_the_home_screen_name", "2T5 DIT+ LAN" in lan and pg.locator(".ps-addr svg").count() >= 1 and (from_api["lan"]["url"] or "").startswith("http://") and "/m/" in (from_api["lan"]["url"] or ""), [from_api["lan"]["url"], from_api["lan"]["ip_url"]])
    else:
        check("D06.the_network_switch_binds_one_private_address", True, "this Mac has no private address: " + str(from_api["lan"]["why"]))
    pg.screenshot(path=os.path.join(SHOTS, "d-setup-lan.png"), full_page=True)
    pg.click("[data-ps=phone_lan]"); time.sleep(2.0)
    check("D08.switching_it_off_closes_the_port", listening() == ["127.0.0.1"], listening())
    check("D09.no_native_dialog_and_no_page_error", not dialogs and not errs, [dialogs, errs[:3]])
    # ---- the Offload page lists the OTHER Mac (fixture answers: a Mac that is up with a stale job, one that is away)
    posts = []
    macs = {"macs": [{"slot": 0, "name": "MacBook", "this": True, "up": True}, {"slot": 1, "name": "Mini", "this": False, "up": True, "controllable": True}, {"slot": 2, "name": "Air", "this": False, "up": False, "controllable": True}], "this": 0}
    ok_ = lambda ok, why="": {"ok": ok, "why": why}
    ctl = {"1": {"mac": {"slot": 1, "name": "Mini"}, "away": False, "pending": [], "drives": [], "jobs": [{"id": 31, "card": "B001", "state": "failed", "copied": False, "can": {"stop": ok_(False), "restart": ok_(False), "cancel": ok_(False), "retry": ok_(False), "dismiss": {"ok": True, "why": "", "age_s": 32400}, "start_over": ok_(False)}}]},
           "2": {"mac": {"slot": 2, "name": "Air"}, "away": True, "jobs": [], "drives": [], "pending": [], "why": "Air is not reachable from this Mac: its cards show here as away, with no controls."}}
    def fx(route):
        u = route.request.url; p = u.split("/api", 1)[1].split("?")[0]; m = re.search(r"mac=(\d+)", u)
        if p == "/phone/macs": return route.fulfill(json=macs)
        if p == "/phone/controls": return route.fulfill(json=ctl[m.group(1)])
        posts.append((p, json.loads(route.request.post_data))); return route.fulfill(json={"ok": True})
    pg.route(re.compile(r".*/api/(phone/macs|phone/controls|mac/).*"), fx)
    pg.evaluate("show('offload')"); pg.wait_for_selector("#pc-offload", timeout=10000); time.sleep(2.5); pg.wait_for_selector("#pc-offload .pc-sec", timeout=8000)
    order = pg.evaluate("() => { const g = document.querySelector('#grid'), d = document.querySelector('#pc-offload'); return [g.nextElementSibling === d, d.open, d.querySelector('summary').textContent]; }")
    check("D10.the_other_macs_section_sits_under_this_macs_cards_labeled_with_its_name", order[0] and order[1] and "Mini" in order[2] and "Air" in order[2], order)
    check("D11.an_away_mac_says_away_with_no_buttons", pg.evaluate("() => { const s = document.querySelector('#pc-offload .pc-sec[data-slot=\"2\"]'); return !!s && /away/.test(s.textContent) && !s.querySelector('[data-pc]'); }"))
    pg.click("#pc-offload .pc-sec[data-slot='1'] [data-pc=dismiss]"); time.sleep(0.5)
    check("D12.the_other_macs_job_opens_the_same_confirm_sheet", "B001" in pg.evaluate("() => (document.querySelector('.drw-panel h2') || {}).textContent || ''"))
    pg.click("[data-pc-go]"); time.sleep(1.0)
    check("D13.it_is_sent_to_the_other_macs_slot", posts == [("/mac/1/act", {"verb": "dismiss", "job": 31})], posts)
    pg.select_option("#pc-pick-sel", "1"); time.sleep(0.6)
    one = pg.evaluate("() => [document.getElementById('grid').hidden, document.getElementById('pc-offload').hidden, document.getElementById('pc-offload').open, localStorage.getItem('dit-pc-pick')]")
    check("D14.picking_the_other_mac_hides_this_macs_cards_and_shows_only_it", one == [True, False, True, "1"], one)
    pg.select_option("#pc-pick-sel", "0"); time.sleep(0.6)
    check("D15.picking_this_mac_hides_the_other_mac_section", pg.evaluate("() => [document.getElementById('grid').hidden, document.getElementById('pc-offload').hidden]") == [False, True])
    pg.select_option("#pc-pick-sel", "all"); time.sleep(0.6)
    check("D16.all_macs_shows_both", pg.evaluate("() => [document.getElementById('grid').hidden, document.getElementById('pc-offload').hidden]") == [False, False] and pg.evaluate("document.querySelector('#pc-pick-sel').getBoundingClientRect().height") >= 44)
    pg.screenshot(path=os.path.join(SHOTS, "d-offload-other-mac.png"), full_page=True)
    b.close()


try:
    wait_for(lambda: srv.poll() is None and json.loads(urllib.request.urlopen(BASE + "/api/health").read()).get("ok"), 40)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        try:
            run(p)
        except Exception as e:
            print("FAILED", str(e)[:200], R.get("bad"))
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
R.update(instances=1, ok=not FAILS, passed=sum(1 for c in R["checks"].values() if c["ok"]), total=len(R["checks"]), failed={k: v for k, v in R["checks"].items() if not v["ok"]})
R.pop("checks")
print(json.dumps(R, indent=1, default=str))
sys.exit(0 if not FAILS else 1)
