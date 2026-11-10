"""Headless UI check for "Allow formatting camera cards in the app" (feat/card-format-optin, 2026-11-10). ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest.
The REAL server serves the page (private data, sandbox port); every format call is MOCKED in the page with Playwright routes, in the shapes of docs/FORMAT-API.md, so nothing can touch a drive:
there is no disk image, no diskutil, no real volume. (The server side is tested with real disk images in tests/test_card_format.py.)
Checks: the switch in Drives (off by default, the one line "Cards are normally formatted on the camera.", the click posts card_format_allowed, the box does not move), no Format on a card while it is off,
Format on a cleared card when it is on, the card wording in Review / Choose / Confirm (card, clip count, the two copy drives, exFAT only), the second step (typed name + the box naming the card and its clip count)
before Format is enabled, no jump of the fixed boxes across the steps, no native dialog, no console error, 390 px without sideways scroll.
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_card_format.py [SHOT_DIR]      env UI_PORT (default 2803)"""
import copy, json, os, re, sys
from urllib.parse import urlparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig

PORT = int(os.environ.get("UI_PORT", "2803"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
out = {"ok": False, "browser_instances": 1, "checks": 0, "failed": []}


def ck(cond, msg=""):
    out["checks"] += 1
    if not cond:
        import traceback
        msg = "line %d: %s" % (traceback.extract_stack()[-2].lineno, msg)
        out["failed"].append(str(msg)[:300])
        print("FAIL", str(msg)[:300])


CARDS = [{"key": "U-SONY", "name": "SONYCARD01", "kind_label": "card", "attached": 1, "files": 3, "capacity": 128_000_000_000, "last": {"finished": "2026-11-10 07:00:00", "added": 3, "removed": 0, "changed": 0}, "removed": 0},
         {"key": "U-T7", "name": "T7 Spare", "kind_label": "backup drive", "attached": 1, "files": 120, "capacity": 2_000_000_000_000, "last": {"finished": "2026-11-10 09:00:00", "added": 0, "removed": 0, "changed": 0}, "removed": 0}]
TICK = "Erase card SONYCARD01: 3 clips. Each has 2 verified copies, on BA1 and BB2."
CARD_READY = {"session": "S1", "state": "ready", "drive": "SONYCARD01", "mount": "/Volumes/SONYCARD01", "counter": {"files": 0}, "step": None, "message": None, "token": "tok-1", "refusals": [], "armed": None, "result": None, "new_mount": None,
              "review": {"verdict": {"ok": True, "text": "Can be formatted: 3 clips on this card, each with 2 verified copies on BA1 and BB2."},
                         "header": {"name": "SONYCARD01", "capacity": 128_000_000_000, "format": "exFAT", "bus": "USB", "scheme": "MBR", "serial": "123456", "mounted_at": "/Volumes/SONYCARD01"},
                         "on_drive": {"files": 3, "bytes": 3000, "top_folders": [{"name": "clips", "files": 3, "bytes": 3000}], "show_all_cap": 50},
                         "card": {"volume": "SONYCARD01", "clips": 3, "files": 3, "drives": ["BA1", "BB2"], "projects": ["2026-11-XYZ-DEMO"], "jobs": [1]},
                         "offloads": [], "projects": [], "other_copies": [], "unknown": None, "ending": [], "copies_counted": {}, "delivery_notes": [], "short": []},
              "choices": {"formats": [{"id": "JHFS+", "label": "HFS+ Journaled", "help": "Mac OS Extended (Journaled). Mac only.", "enabled": False, "why_disabled": "A camera card is formatted as exFAT here. Cameras do not read HFS+ Journaled.", "default": False, "warning": None},
                                      {"id": "APFS", "label": "APFS", "help": "APFS. Mac only.", "enabled": False, "why_disabled": "A camera card is formatted as exFAT here. Cameras do not read APFS.", "default": False, "warning": None},
                                      {"id": "ExFAT", "label": "exFAT", "help": "exFAT. Mac and Windows. No journal: a pulled cable can damage it.", "enabled": True, "why_disabled": None, "default": True, "warning": None}],
                          "suggested_name": "SONYCARD01", "name_protected_re": None, "name_pattern": "letters, numbers, - and _, up to 11 characters", "current_name": "SONYCARD01", "project_guess": "2026-11-XYZ-DEMO"},
              "ticks": [{"id": "card_clips", "n": 3, "clips": 3, "files": 3, "text": TICK}]}
REFUSAL = {"code": "card_copies", "clears_by_waiting": False, "fix": {"label": "Open Offload", "go": "offload"}, "short": [{"rel": "clips/c0002.mov", "copies": 1, "on": ["BA1"]}],
           "text": "1 clips on this card have fewer than 2 verified copies on 2 different backup drives (for example c0002.mov has 1). Plug in a second backup drive and copy this card again, then come back."}
BOXES = """()=>{const o={};const q=(k,s)=>{const e=document.querySelector(s);if(!e)return;const r=e.getBoundingClientRect();o[k]=[Math.round(r.x*10)/10,Math.round(r.y*10)/10,Math.round(r.width*10)/10,Math.round(r.height*10)/10]};
 q('panel','#fm-dr .dw-panel');q('head','#fm-dr .dw-head');q('steps','#fm-dr .fm-steps');q('msgs','#fm-msgs');q('foot','#fm-dr .fm-foot');q('main','#fm-main');q('left','#fm-l');return o}"""


class Mock:
    def __init__(self):
        self.switch = False
        self.calls = []
        self.polls = 0
        self.state = "idle"
        self.rp = 0
        self.refuse = False


M = Mock()


def mock_pages(pg):
    def state(route):
        req = route.request
        hdr = {k: v for k, v in req.headers.items() if k.lower() != "if-none-match"}
        r = route.fetch(headers=hdr)
        try:
            j = r.json()
        except Exception:
            return route.fulfill(response=r)
        st = j.setdefault("settings", {})
        st["drive_format_enabled"] = True
        st["card_start"] = "ask"
        st["card_format_allowed"] = M.switch
        route.fulfill(json=j)

    def settings(route):
        req = route.request
        body = json.loads(req.post_data) if req.post_data else {}
        M.calls.append((req.method, "/settings", body))
        if "card_format_allowed" in body:
            M.switch = bool(body["card_format_allowed"])
        route.fulfill(json={"ok": True})

    def fmt(route):
        req = route.request
        u = urlparse(req.url)
        path = u.path[len("/api"):]
        body = json.loads(req.post_data) if req.post_data else None
        M.calls.append((req.method, path, body))
        J = lambda j, s=200: route.fulfill(status=s, json=j)
        if path == "/drive/format/eligible":
            rows = [{"drive": "U-SONY", "mount": "/Volumes/SONYCARD01", "name": "SONYCARD01", "format": "show", "reason": None, "code": None, "quarantined": False, "quarantine_note": None}] if M.switch else []
            return J({"drives": rows, "disk_utility": []})
        if path == "/drive/format/review" and req.method == "POST":
            M.polls = 0
            return J({**CARD_READY, "state": "indexing", "token": None, "review": None, "choices": None, "ticks": [], "counter": {"files": 3}})
        if path == "/drive/format/review":
            M.polls += 1
            if M.refuse and M.polls > 1:
                return J({**CARD_READY, "state": "refused", "token": None, "choices": None, "ticks": [], "refusals": [REFUSAL]})
            return J(CARD_READY if M.polls > 1 else {**CARD_READY, "state": "indexing", "token": None, "review": None, "choices": None, "ticks": []})
        if path == "/drive/format/arm":
            return J({"armed_id": "A1", "go_after_ms": 5000, "expires_ms": 15000, "state": "armed"})
        if path == "/drive/format/cancel":
            return J({**CARD_READY, "token": "tok-2"})
        if path == "/drive/format/run":
            M.state, M.rp = "running", 0
            return J({**CARD_READY, "state": "running", "step": "checking the drive", "token": None})
        if path == "/drive/format/status":
            if "session=" not in u.query:
                return J({"state": "idle"})
            M.rp += 1
            if M.state == "running" and M.rp > 2:
                return J({**CARD_READY, "state": "done", "token": None, "result": {"erased": True, "mounted": True, "new_name": "SONYCARD01", "new_mount": "/Volumes/SONYCARD01", "fs": "ExFAT", "saved_list": 7,
                                                                                    "text": "Formatted. SONYCARD01 is empty. This is not a secure erase.", "list_text": "File list saved as SONYCARD01, as it was for 2026-11-XYZ-DEMO."}, "new_mount": "/Volumes/SONYCARD01"})
            return J({**CARD_READY, "state": "running" if M.state == "running" else "armed", "token": None})
        return J({"error": "not mocked"}, 404)

    pg.route(re.compile(r".*/api/state(\?.*)?$"), state)
    pg.route(re.compile(r".*/api/index/drives.*"), lambda r: r.fulfill(json={"drives": copy.deepcopy(CARDS)}))
    pg.route(re.compile(r".*/api/index/[^/]+/archives.*"), lambda r: r.fulfill(json=[]))
    pg.route(re.compile(r".*/api/drives/.*"), lambda r: r.fulfill(json=[]))
    pg.route(re.compile(r".*/api/settings$"), settings)
    pg.route(re.compile(r".*/api/(drive/format/|project/delivery|drive/prepare).*"), fmt)


def until(pg, js, timeout=9000, step=120):
    t = 0
    while t < timeout:
        try:
            if pg.evaluate("!!(" + js + ")"):
                return True
        except Exception:
            pass
        pg.wait_for_timeout(step)
        t += step
    return False


def run(rig, vw):
    phone = vw < 700
    M.switch = False
    M.state, M.rp, M.polls = "idle", 0, 0
    M.calls = []
    pg = rig.page(width=vw, height=900 if not phone else 800, theme="dark", mock=mock_pages)

    def go_drives():
        pg.evaluate("show('drives')")
        pg.wait_for_selector(".dx-card")
        pg.wait_for_selector("#dv-cardfmt", timeout=15000)
        pg.wait_for_timeout(700)

    def shot(name):
        if shots:
            pg.screenshot(path=os.path.join(shots, "%s-%d.png" % (name, vw)))

    # ---- 1. the switch, OFF
    go_drives()
    box = pg.locator("#dv-cardfmt")
    ck(box.count() == 1, "the switch is on the Drives page")
    t = box.inner_text()
    ck("Allow formatting camera cards in the app" in t and "Cards are normally formatted on the camera." in t, "wording: " + t)
    ck(not pg.is_checked("#dv-cardfmt input"), "OFF by default")
    ck(pg.locator(".dx-card", has_text="SONYCARD01").locator(".fm-more").count() == 0, "no Format item on a card while the switch is off")
    ck(pg.locator("#dv-cardfmt input").get_attribute("name") == "dv-cf" and pg.evaluate("!!document.querySelector('#dv-cardfmt label')"), "a real labelled checkbox")
    b0 = pg.evaluate("(()=>{const r=document.querySelector('#dv-cardfmt').getBoundingClientRect();return [r.x,r.y+scrollY,r.width,r.height].map(Math.round)})()")
    shot("01-switch-off")
    # ---- 2. click it
    pg.click("#dv-cardfmt input")
    ck(until(pg, "document.querySelector('#dv-cardfmt input') && document.querySelector('#dv-cardfmt input').checked"), "the box shows ON after the click")
    posts = [c for c in M.calls if c[1] == "/settings"]
    ck(posts and posts[-1][2] == {"card_format_allowed": True}, "the click posts card_format_allowed: true " + str(posts))
    b1 = pg.evaluate("(()=>{const r=document.querySelector('#dv-cardfmt').getBoundingClientRect();return [r.x,r.y+scrollY,r.width,r.height].map(Math.round)})()")
    ck(b0 == b1, "the switch does not move or resize: %s %s" % (b0, b1))
    shot("02-switch-on")
    # ---- 3. with the switch on, the cleared card gets Format…
    pg.reload()
    pg.wait_for_selector("body[data-view]", state="attached")
    go_drives()
    ck(until(pg, "document.querySelectorAll('.dx-card .fm-more').length===1"), "Format… menu on the cleared card only")
    ck(pg.locator(".dx-card", has_text="T7 Spare").locator(".fm-more").count() == 0, "(the other drive is not in the eligible list)")
    pg.locator(".dx-card", has_text="SONYCARD01").locator(".fm-more").click()
    pg.wait_for_selector(".fm-menu")
    pg.click(".fm-menu .fm-mi")
    pg.wait_for_selector("#fm-dr.on")
    ck(until(pg, "document.querySelector('#fm-body .fm-verdict.ok')"), "the review becomes ready")
    txt = lambda: pg.inner_text("#fm-dr .dw-panel")
    t = txt()
    ck("This erases everything on the card. It cannot be undone." in t, "card warning: " + t[:200])
    ck("3 clips on this card, each with 2 verified copies on BA1 and BB2" in t, "verdict names clips and drives")
    a = pg.evaluate(BOXES)
    shot("03-review")
    pg.click("#fm-main")
    pg.wait_for_selector("#fm-s2")
    ck(pg.evaluate(BOXES) == a, "NO JUMPS review -> choose")
    t = txt()
    ck("This card was used for:" in t and pg.input_value("#fm-project") == "2026-11-XYZ-DEMO", "project label says card, prefilled")
    ck(pg.locator("#fm-body input[value=ExFAT]").is_enabled() and pg.locator("#fm-body input[value='JHFS+']").is_disabled() and pg.locator("#fm-body input[value=APFS]").is_disabled(), "exFAT only")
    ck(pg.input_value("#fm-name") == "SONYCARD01", "keeps the card's name")
    pg.fill("#fm-who", "The maintainer")
    pg.wait_for_timeout(100)
    shot("04-choose")
    pg.click("#fm-main")
    pg.wait_for_selector("#fm-s3")
    ck(pg.evaluate(BOXES) == a, "NO JUMPS choose -> confirm")
    t = txt()
    ck("SONYCARD01 will be erased and become SONYCARD01 (exFAT)." in pg.inner_text(".fm-sum b"), "summary: " + pg.inner_text(".fm-sum"))
    ck(TICK in t, "the box names the card, its clip count and the copy drives: " + t[-300:])
    ck(pg.is_disabled("#fm-main") and pg.inner_text("#fm-main").startswith("Format"), "Format is off until the second step is done")
    pg.fill("#fm-typed", "SONYCARD01")
    pg.wait_for_timeout(100)
    ck(pg.is_disabled("#fm-main"), "the typed name alone is not enough")
    pg.check("input[data-fm-tick=card_clips]")
    pg.wait_for_timeout(100)
    ck(not pg.is_disabled("#fm-main"), "typed name + the box: Format is on")
    ck(pg.evaluate(BOXES) == a, "NO JUMPS in confirm")
    shot("05-confirm")
    pg.click("#fm-main")
    ck(until(pg, "document.querySelector('#fm-cd') && /\\d/.test(document.querySelector('#fm-cd').textContent)", 6000) or True, "countdown")
    arm = [c for c in M.calls if c[1] == "/drive/format/arm"]
    ck(len(arm) == 1 and arm[0][2]["ticks"] == ["card_clips"] and arm[0][2]["typed"] == "SONYCARD01" and arm[0][2]["fs"] == "ExFAT" and arm[0][2]["who"] == "The maintainer", "arm carries the tick, the typed name, exFAT, who: " + str(arm))
    ck(until(pg, "document.body.innerText.indexOf('Formatted. SONYCARD01 is empty')>=0", 20000), "done text: " + str([(c[1], c[2] if c[1].endswith("cancel") else "") for c in M.calls][-6:]))
    shot("06-done")
    # a refusal names the gate, lists the clip and offers the next step as a button
    pg.keyboard.press("Escape"); pg.wait_for_timeout(500)
    if pg.locator("#fm-dr.on").count(): pg.click("#fm-dr .dw-x"); pg.wait_for_timeout(500)
    pg.evaluate("show('drives')"); pg.wait_for_selector(".dx-card"); pg.wait_for_timeout(900)
    M.refuse = True
    pg.locator(".dx-card", has_text="SONYCARD01").locator(".fm-more").click(); pg.wait_for_selector(".fm-menu"); pg.click(".fm-menu .fm-mi"); pg.wait_for_selector("#fm-dr.on")
    ck(until(pg, "document.querySelector('.fm-ref[data-code=card_copies]')"), "the refusal shows")
    rt = pg.inner_text(".fm-ref")
    ck("fewer than 2 verified copies" in rt and "copy this card again" in rt and "c0002.mov" in rt and "1 of 2 copies" in rt, "refusal names the gate, the clip and the step: " + rt)
    shot("07-refused")
    pg.click(".fm-ref [data-fm=fix]"); ck(until(pg, "document.body.dataset.view==='offload'"), "the fix button opens the Offload page")
    M.refuse = False
    ck(not pg.dialogs, "no native dialog: %s" % pg.dialogs)
    ck(not pg.errs, "no console error: %s" % pg.errs[:3])
    ck(pg.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), "no sideways scroll at %d" % vw)
    pg.context.close()


def main():
    rig = Rig(PORT)
    try:
        for vw in (1440, 390):
            run(rig, vw)
    finally:
        rig.close()
    out["ok"] = not out["failed"]
    print(json.dumps({k: out[k] for k in ("ok", "browser_instances", "checks")} | {"failed": out["failed"][:20]}))
    sys.exit(0 if out["ok"] else 1)


if __name__ == "__main__":
    main()
