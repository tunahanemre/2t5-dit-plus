"""Headless UI check for "Format a backup drive" (spec 2026-11-09 v2, branch feature/format-ui). ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest.
The REAL server serves the page (private data, sandbox port); the format API is MOCKED in the page with Playwright routes, in the shapes of docs/FORMAT-API.md (feature/format), so nothing can touch a drive:
there is no disk image, no diskutil, no real volume. The Drives page cards come from a mock of /api/index/drives. (tests/ui_format_real.py runs the same page against the real routes on sandbox images.)
Checks: the card menu (Format... last, danger text, disabled with the reason visible; only for the drives the server's eligible list names), every step (Review, Choose, Confirm, countdown, Formatting, Done, Failed),
the refusals, the three cancel reasons (+ Cancel, Esc, x, scrim), a fresh token after a cancel, the delivery form, the Disk Utility row (no button), a reload while formatting, NO JUMPS (box measurements across every step and
every digit), a11y (dialog, focus trap, focus to step headings, one announcement, real radios and checkboxes, aria-describedby), look A (radius 0, no left stripe, dark + light, contrast), exact wording,
"file list" never "archive", no native dialog, no console error, 390 px without sideways scroll. Screenshots (dark + light, 1440 and 390, every step) go to SHOT_DIR.
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_format.py [SHOT_DIR]      env UI_PORT (default 2801)"""
import copy, json, os, re, sys
from urllib.parse import urlparse, parse_qs
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig

PORT = int(os.environ.get("UI_PORT", "2801"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
out = {"ok": False, "browser_instances": 1, "checks": 0, "failed": []}
GO_MS = 5000


def ck(cond, msg=""):
    out["checks"] += 1
    if not cond:
        import traceback; msg = "line %d: %s" % (traceback.extract_stack()[-2].lineno, msg)
        out["failed"].append(str(msg)[:300])
        print("FAIL", str(msg)[:300])


CARDS = [
    {"key": "U-T7", "name": "T7 Spare", "kind_label": "backup drive", "attached": 1, "files": 12480, "capacity": 2_000_000_000_000, "last": {"finished": "2026-11-09 09:00:00", "added": 3, "removed": 0, "changed": 0}, "removed": 0},
    {"key": "U-LACIE", "name": "LaCie 2", "kind_label": "backup drive", "attached": 0, "days_away": 12, "files": 800, "capacity": 4_000_000_000_000, "last": {"finished": "2026-10-28 09:00:00", "added": 0, "removed": 0, "changed": 0}, "removed": 0},
    {"key": "U-BUSY", "name": "4TEX01", "kind_label": "backup drive", "attached": 1, "files": 900, "capacity": 2_000_000_000_000, "last": {"finished": "2026-11-09 08:00:00", "added": 0, "removed": 0, "changed": 0}, "removed": 0},
    {"key": "U-SONY", "name": "SONY-CARD-01", "kind_label": "card", "attached": 1, "files": 120, "capacity": 128_000_000_000, "last": {"finished": "2026-11-09 07:00:00", "added": 1, "removed": 0, "changed": 0}, "removed": 0},
    {"key": "U-WS", "name": "STUDIO-SYS-01", "kind_label": "ignored", "attached": 1, "files": 5, "capacity": 2_000_000_000_000, "last": None, "removed": 0},
    {"key": "U-NEW", "name": "Untitled", "kind_label": "unknown", "attached": 1, "files": 0, "capacity": 1_000_000_000_000, "last": None, "removed": 0},
]
ELIGIBLE = [{"drive": "U-T7", "mount": "/Volumes/T7 Spare", "name": "T7 Spare", "format": "show", "reason": None, "code": None, "quarantined": False, "quarantine_note": None},
            {"drive": "U-BUSY", "mount": "/Volumes/4TEX01", "name": "4TEX01", "format": "disabled", "reason": "A copy is using this drive. Wait for it to finish.", "code": "in_use_job", "quarantined": False, "quarantine_note": None}]
FOLDERS = [{"name": "2026-11-XYZ-DEMO", "files": 9000, "bytes": 1_400_000_000_000}, {"name": "2026-10-OLD", "files": 3000, "bytes": 380_000_000_000}] + [{"name": "Folder %02d" % i, "files": 10 + i, "bytes": 1_000_000_000 * i} for i in range(1, 13)]
DELIVERY = "DIT+ cannot check this copy. Delivered 2026-11-02. LTO tape ID LT-0412. Entered by Ayse Yilmaz on 2026-11-03."
TXT_TICK1 = "The other Mac cannot be reached. I checked that nobody uses this drive there."
TXT_TICK2 = "1,204 files here (214 GB) have no backup in DIT+. I know they will be gone."
DONE_TEXT = "Formatted. 4TEX01 is empty. This is not a secure erase."
LIST_TEXT = "File list saved as T7 Spare, as it was for 2026-11-XYZ-DEMO."


def session(state="ready", **kw):
    s = {"session": "S1", "state": state, "drive": "T7 Spare", "mount": "/Volumes/T7 Spare", "counter": {"files": 0}, "step": None, "message": None, "token": None, "refusals": [], "review": None, "choices": None, "ticks": [], "armed": None, "result": None, "new_mount": None}
    s.update(kw)
    return s


READY = session(
    "ready", token="tok-1",
    review={"verdict": {"ok": True, "text": "Can be formatted: every clip keeps 2 copies."},
            "header": {"name": "T7 Spare", "capacity": 2_000_000_000_000, "format": "exFAT", "bus": "USB", "scheme": "GPT", "serial": "123456", "mounted_at": "/Volumes/T7 Spare"},
            "on_drive": {"files": 12480, "bytes": 1_820_000_000_000, "top_folders": FOLDERS, "show_all_cap": 50},
            "offloads": [{"job": 1, "project": "2026-11-XYZ-DEMO", "day": "2026-11-02", "camera": "Cam A", "card_label": "A001", "role": "B", "files": 210, "bytes": 90_000_000_000, "finished": "2026-11-02 18:20", "state": "done"},
                         {"job": 2, "project": "2026-10-OLD", "day": "2026-10-12", "camera": "Cam B", "card_label": "B002", "role": "B", "files": 90, "bytes": 30_000_000_000, "finished": "2026-10-12 17:00", "state": "done"}],
            "projects": [{"project": "2026-11-XYZ-DEMO", "project_id": 7, "jobs": 1, "delivery": None}, {"project": "2026-10-OLD", "project_id": 3, "jobs": 1, "delivery": DELIVERY}],
            "other_copies": [{"job": 1, "role": "A", "drive": "T7 Spare", "plugged_in": True, "checked_just_now": True, "counted": True, "text": "Copy on T7 Spare. Plugged in. Checked just now."},
                             {"job": 1, "role": "D", "drive": "LaCie 2", "plugged_in": False, "checked_just_now": False, "counted": False, "text": "Copy on LaCie 2. Not plugged in. It does not count."}],
            "unknown": {"files": 1204, "bytes": 214_000_000_000, "samples": ["notes.txt", "scratch/take1.mov"]},
            "ending": [{"project": "2026-10-XYZ", "role": "B", "text": "It will stop being Copy B for 2026-10-XYZ."}], "copies_counted": {}, "delivery_notes": [], "short": []},
    choices={"formats": [{"id": "JHFS+", "label": "HFS+ Journaled", "help": "Mac OS Extended (Journaled). Mac only. Recommended: your standard for backup drives.", "enabled": True, "why_disabled": None, "default": True, "warning": None},
                         {"id": "APFS", "label": "APFS", "help": "APFS. Mac only. Needs a GUID drive. Not recommended for a spinning hard disk.", "enabled": False, "why_disabled": "APFS. Needs a GUID drive. This drive is not APFS.", "default": False, "warning": None},
                         {"id": "ExFAT", "label": "exFAT", "help": "exFAT. Mac and Windows. No journal: a pulled cable can damage it.", "enabled": True, "why_disabled": None, "default": False, "warning": None}],
             "suggested_name": "4TEX01", "name_protected_re": "^(STUDIO-.*|STUDIO-ARCHIVE-.*|STUDIO-VAULT-.*|ARCH\\d.*|A001.*)$", "name_pattern": "letters, numbers, - and _, up to 11 characters", "current_name": "T7 Spare"},
    ticks=[{"id": "peer_unknown", "n": 1, "text": TXT_TICK1}, {"id": "unknown_files", "n": 2, "text": TXT_TICK2, "files": 1204, "bytes": 214_000_000_000}])
REFUSED = session("refused", review={"verdict": {"ok": False, "text": "Cannot be formatted yet: This drive has camera folders on it (DCIM). DIT+ never formats a camera card. Format it in the camera."}, "header": {"name": "T7 Spare"}},
                  refusals=[{"code": "in_use_job", "text": "A copy is using this drive. Wait for it to finish.", "clears_by_waiting": True},
                            {"code": "card_layout", "text": "This drive has camera folders on it (DCIM). DIT+ never formats a camera card. Format it in the camera.", "clears_by_waiting": False}])
KEEP2 = copy.deepcopy(READY)
KEEP2.update({"state": "refused", "token": None, "choices": None, "ticks": [],
              "refusals": [{"code": "keep_two", "text": "14 clips would have fewer than 2 copies. Copy them to another drive first, or mark the project Delivered/Archived.", "clears_by_waiting": False,
                            "short": [{"project": "2026-11-XYZ-DEMO", "job": 1, "rel": "A001C001.mov", "copies": 1, "on": ["T7 Spare"]}, {"project": "2026-11-XYZ-DEMO", "job": 1, "rel": "A001C002.mov", "copies": 1, "on": ["T7 Spare"]}]}]})
KEEP2["review"]["verdict"] = {"ok": False, "text": "Cannot be formatted yet: 14 clips have fewer than 2 copies."}


class Mock:
    def __init__(self):
        self.reset()

    def reset(self):
        self.calls = []
        self.sess = copy.deepcopy(READY)
        self.index_polls = 2
        self.polls = 0
        self.tokens = 1
        self.go_ms = GO_MS
        self.state = "idle"
        self.result = {"erased": True, "mounted": True, "new_name": "4TEX01", "new_mount": "/Volumes/4TEX01", "fs": "JHFS+", "saved_list": 7, "text": DONE_TEXT, "list_text": LIST_TEXT}
        self.running_polls = 2
        self.du = []
        self.status_drop = False
        self.arm_status = 200
        self.arm_error = None
        self.final = "done"
        self.fail = {"code": "partway", "text": "Formatting stopped partway. The drive may be empty or unreadable. Do not use it as a backup until it is formatted again."}
        self.unknown_first = False
        self.resume = None
        self.armed = None
        self.eligible = copy.deepcopy(ELIGIBLE)

    def n(self, path):
        return [c for c in self.calls if c[1] == path]


M = Mock()


def mock_pages(pg):
    from playwright.sync_api import Route

    def state(route: Route):
        req = route.request
        hdr = {k: v for k, v in req.headers.items() if k.lower() != "if-none-match"}
        r = route.fetch(headers=hdr)
        try:
            j = r.json()
        except Exception:
            return route.fulfill(response=r)
        j.setdefault("settings", {})["drive_format_enabled"] = True
        route.fulfill(json=j)

    def drives(route):
        route.fulfill(json={"drives": copy.deepcopy(CARDS)})

    def fmt(route):
        req = route.request
        u = urlparse(req.url); path = u.path[len("/api"):]; q = parse_qs(u.query)
        body = json.loads(req.post_data) if req.post_data else None
        M.calls.append((req.method, path, body))
        J = lambda j, s=200: route.fulfill(status=s, json=j)
        if path == "/drive/format/eligible":
            return J({"drives": M.eligible, "disk_utility": M.du})
        if path == "/drive/format/review" and req.method == "POST":
            M.polls = 0
            return J(session("indexing", counter={"files": 1200, "phase": "reading 1 drive(s)"}))
        if path == "/drive/format/review":
            M.polls += 1
            if M.polls <= M.index_polls:
                return J(session("indexing", counter={"files": 4210}))
            s = copy.deepcopy(M.sess); s["token"] = s.get("token") and "tok-%d" % M.tokens
            return J(s)
        if path == "/drive/format/arm":
            if M.arm_error:
                return J(M.arm_error[1], M.arm_error[0])
            if M.arm_status != 200:
                return J({"error": "The drive changed while you were reviewing. Start again.", "code": "changed"}, M.arm_status)
            M.armed = "A%d" % len(M.n("/drive/format/arm")); M.state = "armed"
            return J({"armed_id": M.armed, "go_after_ms": M.go_ms, "expires_ms": M.go_ms + 10000, "state": "armed"})
        if path == "/drive/format/cancel":
            M.state = "idle"; M.tokens += 1
            return J(session("ready", token="tok-%d" % M.tokens, message="Canceled. Nothing was erased."))
        if path == "/drive/format/run":
            M.state = "running"; M.rp = 0
            return J(session("running", step="checking the drive"))
        if path == "/drive/format/status":
            if M.status_drop:
                return route.abort()
            if "session" not in q:
                if M.resume:
                    return J(M.resume)
                return J({"state": "idle"})
            if M.state == "running":
                M.rp += 1
                if M.unknown_first and M.rp == 1:
                    return J(session("unknown"))
                if M.rp > M.running_polls:
                    M.state = M.final
            if M.state == "done":
                return J(session("done", result=M.result, new_mount="/Volumes/4TEX01"))
            if M.state == "failed":
                return J(session("failed", result=M.fail))
            return J(session(M.state if M.state in ("armed", "running") else "ready"))
        if path == "/project/delivery":
            return J({"ok": True})
        if path == "/drive/prepare":
            return J({"ok": True})
        return J({"error": "not mocked"}, 404)

    pg.route(re.compile(r".*/api/state(\?.*)?$"), state)
    pg.route(re.compile(r".*/api/index/drives.*"), drives)
    pg.route(re.compile(r".*/api/index/[^/]+/archives.*"), lambda r: r.fulfill(json=[]))
    pg.route(re.compile(r".*/api/drives/.*"), lambda r: r.fulfill(json=[]))
    pg.route(re.compile(r".*/api/(drive/format/|project/delivery|drive/prepare).*"), fmt)


AUDIT = """()=>{
  const bad=[], left=[]; const rad=(cs)=>['borderTopLeftRadius','borderTopRightRadius','borderBottomLeftRadius','borderBottomRightRadius'].some(k=>parseFloat(cs[k])>0);
  document.querySelectorAll('#fm-dr *, #fm-dr, .fm-menu *, .fm-menu, .fm-more, #fm-du *').forEach(e=>{ const cs=getComputedStyle(e); if(cs.display==='none')return;
    if(rad(cs))bad.push(e.tagName+'.'+e.className+' '+cs.borderTopLeftRadius);
    ['::before','::after'].forEach(p=>{const c2=getComputedStyle(e,p); if(c2.content&&c2.content!=='none'&&rad(c2))bad.push(e.tagName+'.'+e.className+p)});
    const lw=parseFloat(cs.borderLeftWidth), rw=parseFloat(cs.borderRightWidth);
    if(cs.borderLeftStyle!=='none'&&lw>=2&&lw>rw&&!e.matches('.dw-panel'))left.push(e.tagName+'.'+e.className+' left '+lw);
    if(/inset\\s+-?[1-9]\\d*px\\s+0(px)?\\s+0/.test(cs.boxShadow))left.push(e.tagName+'.'+e.className+' inset shadow');
  }); return {bad:[...new Set(bad)].slice(0,10), left:[...new Set(left)].slice(0,10)};}"""
HALF = """()=>{const bad=[];document.querySelectorAll('#fm-dr *').forEach(e=>{const cs=getComputedStyle(e);if(cs.display==='none'||cs.visibility==='hidden')return;const K=['Top','Right','Bottom','Left'];const w=K.map(k=>cs['border'+k+'Style']==='none'?0:parseFloat(cs['border'+k+'Width']));const n=w.filter(x=>x>0).length;if(n&&n<4){const pc=getComputedStyle(e.parentElement);const full=K.every(k=>pc['border'+k+'Style']!=='none'&&parseFloat(pc['border'+k+'Width'])>0);if(!(full&&n===1&&w[2]>0)&&!e.matches('.dw-panel,.fm-msgs,.fm-steps,.fm-steps *'))bad.push(e.tagName+'.'+e.className+' '+w)}});return bad.slice(0,8)}"""
BOXES = """()=>{const o={};const q=(k,s)=>{const e=document.querySelector(s);if(!e)return;const r=e.getBoundingClientRect();o[k]=[Math.round(r.x*10)/10,Math.round(r.y*10)/10,Math.round(r.width*10)/10,Math.round(r.height*10)/10]};
 q('panel','#fm-dr .dw-panel');q('head','#fm-dr .dw-head');q('steps','#fm-dr .fm-steps');q('msgs','#fm-msgs');q('foot','#fm-dr .fm-foot');q('main','#fm-main');q('left','#fm-l');q('body','#fm-body');return o}"""
PAGEBOXES = """()=>{const o={};document.querySelectorAll('#dx-root h2, #dx-root .dx-card, #dx-root .dx-card *, #dx-root .ixbar').forEach((e,i)=>{const r=e.getBoundingClientRect();o[e.tagName+'.'+String(e.className).split(' ')[0]+'|'+(e.dataset.key||e.id||i)]=[Math.round(r.x),Math.round(r.y+scrollY),Math.round(r.width),Math.round(r.height)]});return o}"""
CONTRAST = """(sel)=>{const e=document.querySelector(sel); if(!e) return null; const cs=getComputedStyle(e);
  const px=(c)=>{const cv=document.createElement('canvas');cv.width=cv.height=1;const x=cv.getContext('2d');x.fillStyle='#808080';x.fillRect(0,0,1,1);x.fillStyle=c;x.fillRect(0,0,1,1);return [...x.getImageData(0,0,1,1).data]};
  const L=(c)=>{const f=(v)=>{v/=255;return v<=.03928?v/12.92:Math.pow((v+.055)/1.055,2.4)};return .2126*f(c[0])+.7152*f(c[1])+.0722*f(c[2])};
  const a=px(cs.color), b=px(cs.backgroundColor), l1=L(a), l2=L(b); return (Math.max(l1,l2)+.05)/(Math.min(l1,l2)+.05)}"""


def until(pg, js, timeout=8000, step=120):
    t = 0
    while t < timeout:
        try:
            if pg.evaluate("!!(" + js + ")"):
                return True
        except Exception:
            pass
        pg.wait_for_timeout(step); t += step
    return False


def run_all(rig, pg, vw):
    phone = vw < 700
    tag = "%d" % vw

    def shot(name):
        if not shots:
            return
        for th in ("dark", "light"):
            pg.evaluate("t=>DITTheme.set(t)", th); pg.wait_for_timeout(260)
            pg.screenshot(path=os.path.join(shots, "%s-%s-%s.png" % (name, th, tag)))
        pg.evaluate("t=>DITTheme.set(t)", "dark"); pg.wait_for_timeout(120)

    def audit(t):
        r = pg.evaluate(AUDIT); ck(not r["bad"] and not r["left"], "look A %s %s %s" % (tag, t, r))
        h = pg.evaluate(HALF); ck(not h, "complete boxes %s %s %s" % (tag, t, h))
        ck(pg.evaluate("document.documentElement.scrollWidth<=innerWidth+1") and pg.evaluate("(()=>{const p=document.querySelector('#fm-dr .dw-panel');return !p||p.scrollWidth<=p.clientWidth+1})()"), "no sideways scroll %s %s" % (tag, t))

    def boxes():
        return pg.evaluate(BOXES)

    def fixed_same(a, b, t, keys=("panel", "head", "steps", "msgs", "foot", "main", "left")):
        bad = {k: (a.get(k), b.get(k)) for k in keys if a.get(k) != b.get(k)}
        ck(not bad, "NO JUMPS %s %s: %s" % (tag, t, bad))

    def text():
        return pg.inner_text("#fm-dr .dw-panel")

    def go_drives():
        pg.evaluate("show('drives')"); pg.wait_for_selector(".dx-card"); pg.wait_for_timeout(900)

    def card(n):
        return pg.locator(".dx-card", has_text=n).first

    def open_menu(n):
        card(n).locator(".fm-more").click(); pg.wait_for_selector(".fm-menu")

    def start_review(n="T7 Spare"):
        open_menu(n); pg.click(".fm-menu .fm-mi"); pg.wait_for_selector("#fm-dr.on")

    def ready():
        ck(until(pg, "document.querySelector('#fm-body .fm-verdict.ok, #fm-body .fm-verdict.no')", 12000), "the review becomes ready")

    def closeall():
        if pg.evaluate("document.querySelector('#fm-dr') && document.querySelector('#fm-dr').classList.contains('on')"):
            pg.keyboard.press("Escape"); pg.wait_for_timeout(450)

    M.reset(); go_drives()

    # ---- 1. the card menu
    base = pg.evaluate(PAGEBOXES)
    ck(pg.locator(".dx-card .fm-more").count() == 2, "menu only on the two drives the server's eligible list names: %d" % pg.locator(".dx-card .fm-more").count())
    ck(len([c for c in M.calls if c[1] == "/drive/format/eligible"]) >= 1, "the page asks the server which drives may show Format…")
    ck(card("LaCie 2").locator(".fm-more").count() == 0, "a backup drive that is not plugged in (not in the list) shows no Format item")
    ck(card("SONY-CARD-01").locator(".fm-more").count() == 0 and card("STUDIO-SYS-01").locator(".fm-more").count() == 0 and card("Untitled").locator(".fm-more").count() == 0, "no Format on a card, an ignored or an unclassified drive")
    ck(pg.evaluate("[...document.querySelectorAll('.dx-card h3')].map(h=>Math.round(h.getBoundingClientRect().height)).every((x,_,a)=>x===a[0])"), "card heads keep their height (every head the same height, with or without the menu button: the heads are 66 px / 74 px since the Offload-style card, fb13efb, not 24) %s" % pg.evaluate("[...document.querySelectorAll('.dx-card h3')].map(h=>[h.textContent.trim().slice(0,14),Math.round(h.getBoundingClientRect().height),!!h.querySelector('.fm-more')])"))
    ck(card("T7 Spare").locator(".fm-more").get_attribute("aria-haspopup") == "menu" and card("T7 Spare").locator(".fm-more").get_attribute("aria-label") == "More for T7 Spare", "menu button names")
    open_menu("T7 Spare")
    items = pg.locator(".fm-menu [role=menuitem]")
    ck(items.count() == 1 and items.first.inner_text().strip() == "Format…", "Format… is the (last) menu item")
    ck(pg.get_attribute(".fm-menu .fm-mi", "aria-disabled") is None, "enabled on a clean plugged-in drive")
    col = pg.evaluate("[getComputedStyle(document.querySelector('.fm-menu .fm-mi')).color, getComputedStyle(document.documentElement).getPropertyValue('--bad-text').trim()]")
    ck(col[0] != pg.evaluate("getComputedStyle(document.body).color"), "danger text colour on the item " + str(col))
    ck(pg.evaluate("document.activeElement.classList.contains('fm-mi')"), "focus goes into the menu")
    ck(pg.evaluate(PAGEBOXES) == base, "opening the menu moves nothing on the page")
    audit("menu"); shot("01-menu")
    pg.keyboard.press("Escape"); pg.wait_for_timeout(150)
    ck(pg.locator(".fm-menu").count() == 0 and pg.evaluate("document.activeElement.classList.contains('fm-more')"), "Esc closes the menu and returns focus to the ... button")
    open_menu("4TEX01")
    ck(pg.get_attribute(".fm-menu .fm-mi", "aria-disabled") == "true" and "A copy is using this drive. Wait for it to finish." in pg.inner_text(".fm-menu"), "disabled with the reason visible: " + pg.inner_text(".fm-menu"))
    d = pg.get_attribute(".fm-menu .fm-mi", "aria-describedby"); ck(d and pg.inner_text("#" + d).startswith("A copy is using this drive"), "the reason is the item's description")
    shot("01-menu-disabled")
    if not pg.locator(".fm-menu").count(): open_menu("4TEX01")      # a screenshot at phone width can resize the page, which closes a menu
    pg.dispatch_event(".fm-menu .fm-mi", "click"); pg.wait_for_timeout(200)
    ck(pg.locator("#fm-dr.on").count() == 0 and not M.n("/drive/format/review"), "a disabled item opens nothing")
    pg.keyboard.press("Escape")
    ck(pg.evaluate(PAGEBOXES) == base, "the menu left the page as it was")

    # ---- 2. Review: indexing, then ready
    M.reset(); M.index_polls = 3
    start_review(); pg.wait_for_timeout(200)
    dlg = pg.locator("#fm-dr .dw-panel")
    ck(dlg.get_attribute("role") == "dialog" and dlg.get_attribute("aria-modal") == "true" and dlg.get_attribute("aria-labelledby") == "fm-h" and pg.inner_text("#fm-h") == "Format T7 Spare", "role=dialog, aria-modal, titled 'Format T7 Spare'")
    ck(pg.evaluate("document.activeElement.id")== "fm-s1", "focus goes to the Review heading: " + pg.evaluate("document.activeElement.outerHTML.slice(0,80)"))
    ck(pg.evaluate("[...document.querySelectorAll('.fm-steps li')].map(l=>l.textContent.trim().replace(/\\s+/g,' '))") == ["1 Review", "2 Choose", "3 Confirm"], "steps: 1 Review · 2 Choose · 3 Confirm")
    ck(pg.get_attribute(".fm-steps li[data-s='1']", "aria-current") == "step" and pg.locator(".fm-steps li[aria-current]").count() == 1 and pg.evaluate("document.querySelector('.fm-steps ol').tagName") == "OL", "ordered list with aria-current=step")
    t = text()
    ck("This erases everything on the drive. It cannot be undone." in t, "warning in step 1")
    ck(re.search(r"Reading the drive for a fresh list… [\d,]+ files so far \(nothing is changed\)", t), "counter wording: " + t[:300])
    ck(pg.locator("#fm-dr .fm-skel").count() == 1, "a fixed-height skeleton while indexing")
    ck(pg.is_disabled("#fm-main") and pg.inner_text("#fm-main") == "Next" and pg.inner_text("#fm-l button >> nth=1") == "Cancel", "Next is off while indexing; Cancel is there")
    a = boxes(); shot("02-review-indexing")
    audit("review indexing")
    ready()
    b = boxes(); fixed_same(a, b, "indexing -> ready")
    t = text()
    for s in ("Can be formatted: every clip keeps 2 copies.", "On this drive", "Offloads and projects", "Other copies", "Files DIT+ does not know", "Ending",
              "12,480 files, 1.82 TB. File list updated just now.", "Copy on T7 Spare. Plugged in. Checked just now.", "Copy on LaCie 2. Not plugged in. It does not count.",
              "DIT+ cannot check this copy. Delivered 2026-11-02. LTO tape ID LT-0412. Entered by Ayse Yilmaz on 2026-11-03.", "It will stop being Copy B for 2026-10-XYZ.", "1,204 files, 214 GB."):
        ck(s.lower() in t.lower(), "review text: " + s)
    ck(pg.evaluate("document.querySelector('#fm-body .fm-verdict').getBoundingClientRect().top") < pg.evaluate("document.querySelector('#fm-body h4').getBoundingClientRect().top"), "the verdict comes first")
    ck(pg.locator("#fm-body .fm-list >> nth=0").locator("li").count() == 8 and pg.locator("[data-fm=all]").first.inner_text().startswith("Show all (14)"), "long list collapsed to 8 with a Show all")
    pg.click("[data-fm=all]"); ck(pg.locator("#fm-body .fm-list >> nth=0").locator("li").count() == 14, "Show all opens the rest"); pg.click("[data-fm=all]")
    ck(not re.search(r"archive", re.sub(r"Archived", "", t), re.I), "the word 'archive' is never in the drawer (file list instead)")
    ck(not pg.is_disabled("#fm-main"), "Next is on when nothing refuses")
    audit("review ready"); shot("02-review-ready")
    pg.evaluate("document.querySelector('#fm-body').scrollTop=99999"); shot("02-review-scrolled"); pg.evaluate("document.querySelector('#fm-body').scrollTop=0")
    # a cancel during indexing: Canceled. Nothing was erased.
    pg.keyboard.press("Escape"); pg.wait_for_timeout(500)
    ck(len(M.n("/drive/format/cancel")) == 1, "leaving the review ends the session on the server")
    ck(pg.evaluate("document.activeElement.classList.contains('fm-more')"), "focus returns to the ... button on close")
    M.reset(); M.index_polls = 99
    start_review(); pg.wait_for_timeout(300); pg.click("#fm-l button >> nth=1"); pg.wait_for_timeout(500)
    ck("Canceled. Nothing was erased." in pg.inner_text("#toast"), "canceling the index: " + pg.inner_text("#toast"))

    # ---- 3. refusals
    M.reset(); M.index_polls = 0; M.sess = copy.deepcopy(REFUSED)
    start_review(); ready(); t = text()
    ck("This drive has camera folders on it (DCIM). DIT+ never formats a camera card. Format it in the camera." in t and "A copy is using this drive. Wait for it to finish." in t, "refusal wording: " + t[:400])
    order = pg.evaluate("[...document.querySelectorAll('.fm-ref')].map(e=>e.dataset.code)"); ck(order == ["card_layout", "in_use_job"], "permanent refusals come first: " + str(order))
    ck(pg.locator(".fm-ref[role=alert]").count() == 2, "refusals are role=alert")
    ck(pg.locator("#fm-body fieldset").count() == 0 and pg.locator("#fm-body input").count() == 0, "no choices are shown with a refusal")
    ck(pg.is_disabled("#fm-main") and pg.inner_text("#fm-l button >> nth=1") == "Close", "Next stays off; Close")
    ck(pg.locator("[data-fm=again]").count() == 1, "a wait-and-see refusal offers Check again")
    audit("refused"); shot("03-refused")
    n0 = len(M.n("/drive/format/review")); M.sess = copy.deepcopy(READY); pg.click("[data-fm=again]"); ready()
    ck(len(M.n("/drive/format/review")) > n0 and not pg.is_disabled("#fm-main"), "Check again reviews the drive again")
    closeall()
    # keep-2 refusal -> delivery form
    M.reset(); M.index_polls = 0; M.sess = copy.deepcopy(KEEP2)
    start_review(); ready()
    ck("14 clips would have fewer than 2 copies." in text() and "A001C002.mov" in text(), "keep-2 wording and the clip list")
    pg.click(".fm-ref [data-fm=deliver]"); pg.wait_for_selector("#fm-s7")
    ck(pg.inner_text("#fm-s7") == "Mark as Delivered / Archived" and pg.evaluate("document.activeElement.id") == "fm-s7", "delivery form heading has focus")
    t = text()
    for s in ("Where is the other copy?", "LTO tape ID", "Cloud location", "Post-house receipt", "Other", "Reference", "Who is entering this?", "Date"):
        ck(s in t, "delivery form: " + s)
    ck(pg.is_disabled("#fm-main") and pg.inner_text("#fm-main") == "Save", "Save waits for the fields")
    ck(pg.locator("#fm-body fieldset input[type=radio]").count() == 6, "real radios")
    shot("03-delivery-empty")
    pg.check("input[name=fm-dwhere][value=lto]"); pg.fill("#fm-dref", "LT-0412"); pg.fill("#fm-dwho", "Ayse Yilmaz"); pg.wait_for_timeout(100)
    ck(not pg.is_disabled("#fm-main"), "Save is on when filled"); audit("delivery"); shot("03-delivery-filled")
    M.sess = copy.deepcopy(READY); pg.click("#fm-main"); ready()
    dc = M.n("/project/delivery")
    ck(len(dc) == 1 and str(dc[0][2]["project_id"]) == "7", dc)
    ck(dc[0][2]["where_kind"] == "lto" and dc[0][2]["ref"] == "LT-0412" and dc[0][2]["who"] == "Ayse Yilmaz" and dc[0][2]["state"] == "delivered" and dc[0][2]["kind"] == "set", dc[0][2])
    ck(pg.evaluate("document.querySelector('#fm-s1')!==null"), "after Save the review runs again")
    closeall()

    # ---- 4. Choose
    M.reset(); M.index_polls = 0
    start_review(); ready()
    a = boxes(); pg.click("#fm-main"); pg.wait_for_selector("#fm-s2"); pg.wait_for_timeout(100)
    fixed_same(a, boxes(), "Review -> Choose")
    ck(pg.evaluate("document.activeElement.id") == "fm-s2", "focus goes to the Choose heading")
    ck(pg.get_attribute(".fm-steps li[data-s='2']", "aria-current") == "step", "step 2 is current")
    t = text()
    ck("This erases everything on the drive. It cannot be undone." in t and pg.locator(".fm-note.red").count() == 0, "neutral warning in step 2 (the red box is only in step 3)")
    ck("The list of what is on this drive is saved first, as a read-only file list you can still browse and search. This saves names and sizes only. It does not save the files." in t, "file-list sentence")
    for s in ("This drive was used for:", "New name", "Suggested: 4TEX01", "Who is formatting this drive?", "Format"):
        ck(s in t, "choose text: " + s)
    ck(pg.input_value("#fm-name") == "4TEX01" and pg.input_value("#fm-project") == "2026-11-XYZ-DEMO", "prefilled name and project")
    lab = pg.evaluate("[...document.querySelectorAll('.fr-l')].map(l=>l.textContent)"); ck("Name" not in lab, "the field is 'New name', never 'Name': " + str(lab))
    fs = pg.locator("#fm-body fieldset.fm-fs")
    ck(fs.count() == 1 and fs.locator("legend").inner_text() == "Format" and fs.locator("input[type=radio]").count() == 3, "radios in a fieldset with a legend")
    ck(fs.locator("input[value='JHFS+']").is_checked(), "HFS+ Journaled is the default")
    ck("Mac OS Extended (Journaled). Mac only. Recommended: your standard for backup drives." in t and "exFAT. Mac and Windows. No journal: a pulled cable can damage it." in t, "format reasons")
    ap = fs.locator("input[value=APFS]"); ck(ap.is_disabled(), "APFS is disabled here")
    d = ap.get_attribute("aria-describedby"); ck(d and "GUID" in pg.inner_text("#" + d), "a disabled option has a described reason")
    for v in ("JHFS+", "ExFAT"):
        d = fs.locator("input[value='%s']" % v).get_attribute("aria-describedby"); ck(d and pg.locator("#" + d).count() == 1, "radio described " + v)
    sel = pg.evaluate("(()=>{const l=document.querySelector('.fm-opt:has(input:checked)');const cs=getComputedStyle(l);const a=getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();return [cs.backgroundColor,a]})()")
    ck(sel[0] not in ("rgba(0, 0, 0, 0)", "rgb(0, 0, 0)"), "the selected format is a solid box " + str(sel))
    pg.check("input[value=ExFAT]"); pg.wait_for_timeout(80)
    ck(pg.evaluate("getComputedStyle(document.querySelector('.fm-opt:has(input:checked)')).backgroundColor") == sel[0] and fs.locator("input[value='JHFS+']").is_checked() is False, "selecting exFAT moves the solid cyan")
    pg.check("input[value='JHFS+']")
    audit("choose"); shot("04-choose")
    # Enter never goes on
    pg.focus("#fm-name"); pg.keyboard.press("Enter"); pg.wait_for_timeout(150)
    ck(pg.locator("#fm-s2").count() == 1 and not M.n("/drive/format/arm"), "Enter in the name field does not submit or go on")
    pg.fill("#fm-name", "bad name"); pg.wait_for_timeout(100)
    ck(pg.inner_text("#fm-hint") == "Use letters, numbers, - and _, up to 11 characters." and pg.is_disabled("#fm-main"), "bad name: " + pg.inner_text("#fm-hint"))
    a = boxes(); shot("04-choose-bad-name")
    pg.fill("#fm-name", "WHITE-X"); pg.wait_for_timeout(100); ck(pg.inner_text("#fm-hint") == "That name belongs to a protected drive.", pg.inner_text("#fm-hint"))
    pg.fill("#fm-name", ""); pg.wait_for_timeout(100); ck(pg.is_disabled("#fm-main"), "empty name")
    fixed_same(a, boxes(), "hint changes")
    pg.fill("#fm-name", "4TEX01"); pg.fill("#fm-project", ""); pg.wait_for_timeout(100); ck(pg.is_disabled("#fm-main") and "what this drive was used for" in pg.inner_text("#fm-hint"), "project is required: " + pg.inner_text("#fm-hint"))
    pg.fill("#fm-project", "2026-11-XYZ-DEMO"); pg.fill("#fm-who", "A"); pg.wait_for_timeout(100); ck(pg.is_disabled("#fm-main"), "who needs 2 characters")
    pg.fill("#fm-who", "The maintainer"); pg.wait_for_timeout(100); ck(not pg.is_disabled("#fm-main"), "all set: Next is on")
    pg.click("#fm-l button >> nth=0"); pg.wait_for_selector("#fm-s1"); ck(pg.evaluate("document.activeElement.id") == "fm-s1", "Back goes to Review and focuses its heading")
    ck(not re.search("Reading the drive", text()), "Back shows the review again, not the skeleton")
    pg.click("#fm-main"); pg.wait_for_selector("#fm-s2"); ck(pg.input_value("#fm-who") == "The maintainer" and pg.input_value("#fm-name") == "4TEX01", "the choices are kept when going back and forth")

    # ---- 5. Confirm
    a = boxes(); pg.click("#fm-main"); pg.wait_for_selector("#fm-s3"); pg.wait_for_timeout(100)
    fixed_same(a, boxes(), "Choose -> Confirm")
    ck(pg.evaluate("document.activeElement.id") == "fm-s3", "focus goes to the Confirm heading")
    t = text()
    ck(pg.locator(".fm-note.red").count() == 1 and "This erases everything on the drive. It cannot be undone." in pg.inner_text(".fm-note.red"), "the red box is in step 3")
    ck("T7 Spare will be erased and become 4TEX01 (HFS+ Journaled)." in pg.inner_text(".fm-sum b"), "summary box: " + pg.inner_text(".fm-sum"))
    ck("2 TB" in pg.inner_text(".fm-sum small") and "Volumes/T7 Spare" in pg.inner_text(".fm-sum small") and "123456" in pg.inner_text(".fm-sum small"), "capacity, short serial and mount under it: " + pg.inner_text(".fm-sum small"))
    ck("Type the current name to continue: T7 Spare" in pg.inner_text("label.fm-typed") and "Type the current name exactly, including capital letters." in t, "typed-name label and hint")
    ck("The other Mac cannot be reached. I checked that nobody uses this drive there." in t and "1,204 files here (214 GB) have no backup in DIT+. I know they will be gone." in t, "numbered ticks")
    ck(pg.locator(".fm-tick input[type=checkbox]").count() == 2, "real checkboxes")
    ck(pg.inner_text("#fm-main") == "Format T7 Spare" and pg.is_disabled("#fm-main"), "the button is named 'Format T7 Spare' and waits")
    ck(pg.inner_text("#fm-hint") == "Type the current name to continue.", "the line under it says why: " + pg.inner_text("#fm-hint"))
    bg = pg.evaluate("[getComputedStyle(document.querySelector('.fm-note.red')).backgroundColor, getComputedStyle(document.querySelector('.fm-sum')).borderTopColor]")
    audit("confirm empty"); shot("05-confirm-empty")
    pg.fill("#fm-typed", "t7 spare"); pg.check(".fm-tick input >> nth=0"); pg.check(".fm-tick input >> nth=1"); pg.wait_for_timeout(100)
    ck(pg.is_disabled("#fm-main") and pg.inner_text("#fm-hint") == "Type the current name to continue.", "capital letters count")
    pg.fill("#fm-typed", "T7 Spare"); pg.uncheck(".fm-tick input >> nth=1"); pg.wait_for_timeout(100)
    ck(pg.is_disabled("#fm-main") and "Tick" in pg.inner_text("#fm-hint"), "a missing tick keeps it off: " + pg.inner_text("#fm-hint"))
    pg.check(".fm-tick input >> nth=1"); pg.wait_for_timeout(100)
    ck(not pg.is_disabled("#fm-main"), "typed name + ticks turn the button on")
    red = pg.evaluate("(()=>{const b=document.querySelector('#fm-main');const cs=getComputedStyle(b);return [cs.backgroundColor,cs.color,cs.borderTopStyle]})()")
    ck(red[0] not in ("rgba(0, 0, 0, 0)", "transparent") and red[1] == "rgb(255, 255, 255)" and red[2] == "solid", "the danger button is solid red with white text " + str(red))
    ck(pg.evaluate(CONTRAST, "#fm-main") >= 4.5 and pg.evaluate(CONTRAST, ".fm-note.red") >= 4.5, "red button and red box: contrast %s / %s" % (pg.evaluate(CONTRAST, "#fm-main"), pg.evaluate(CONTRAST, ".fm-note.red")))
    pg.focus("#fm-typed"); pg.keyboard.press("Enter"); pg.wait_for_timeout(200)
    ck(not M.n("/drive/format/arm") and pg.evaluate("document.querySelector('#fm-cd').classList.contains('idle')"), "Enter in the typed field does not arm")
    audit("confirm ready"); shot("05-confirm-ready")

    # ---- 6. countdown
    pre = boxes(); pre_in = pg.evaluate("""(()=>{const o={};['.fm-sum','label.fm-typed','#fm-typed','.fm-tick >> nth=0','#fm-cd'].forEach(()=>{});for(const s of ['.fm-sum','#fm-typed','.fm-tick','#fm-cd']){const r=document.querySelector(s).getBoundingClientRect();o[s]=[r.x,r.y,r.width,r.height]}return o})()""")
    mutations = pg.evaluate("window.__say=0; new MutationObserver(m=>{window.__say+=m.length}).observe(document.querySelector('#fm-say'),{childList:true,characterData:true,subtree:true}); 1")
    pg.click("#fm-main"); pg.wait_for_selector("#fm-n")
    pg.wait_for_timeout(120)
    ck(pg.evaluate("document.activeElement.id") == "fm-main" and pg.inner_text("#fm-main") == "Cancel", "Cancel has focus when the countdown starts")
    ck(boxes()["main"] == pre["main"], "Cancel is exactly the size and place of the Format button %s vs %s" % (boxes()["main"], pre["main"]))
    fixed_same(pre, boxes(), "Confirm -> countdown")
    post_in = pg.evaluate("""(()=>{const o={};for(const s of ['.fm-sum','#fm-typed','.fm-tick','#fm-cd']){const r=document.querySelector(s).getBoundingClientRect();o[s]=[r.x,r.y,r.width,r.height]}return o})()""")
    ck(post_in == pre_in, "the Confirm content does not move when the countdown starts %s" % {k: (pre_in[k], post_in[k]) for k in pre_in if pre_in[k] != post_in[k]})
    ck("Formatting T7 Spare in" in pg.inner_text("#fm-cd") and pg.inner_text("#fm-n") == "5", "countdown text: " + pg.inner_text("#fm-cd"))
    ck(pg.get_attribute("#fm-cd", "aria-live") == "off", "the visible digits are aria-live=off")
    ck(pg.inner_text("#fm-say") == "Formatting starts in 5 seconds. Press Cancel to stop.", "announced: " + pg.inner_text("#fm-say"))
    ck(all(pg.is_disabled(s) for s in ("#fm-typed", ".fm-tick input >> nth=0")), "the fields are locked during the countdown")
    arm = M.n("/drive/format/arm")[0][2]
    ck(arm["session"] == "S1" and arm["token"] == "tok-1" and arm["name"] == "4TEX01" and arm["fs"] == "JHFS+" and arm["typed"] == "T7 Spare" and arm["ticks"] == ["peer_unknown", "unknown_files"] and arm["project"] == "2026-11-XYZ-DEMO" and arm["who"] == "The maintainer", arm)
    seen, boxes_seen, cb, say_n = [], set(), set(), None
    import time
    t0 = time.time()
    shot("06-countdown-5")
    while time.time() - t0 < GO_MS / 1000 + 0.6:
        rr = pg.evaluate("(()=>{const a=document.querySelector('.fm-cbox'),b=document.querySelector('#fm-cd');if(!a||!b)return null;const f=(e)=>{const r=e.getBoundingClientRect();return [r.x,r.y,r.width,r.height].join()};return [a.textContent,f(a),f(b),window.__say]})()")
        if rr:
            if not seen or seen[-1] != rr[0]:
                seen.append(rr[0])
            cb.add(rr[1]); boxes_seen.add(rr[2]); say_n = rr[3]
        if len(seen) == 3 and not getattr(run_all, "_s3", 0):
            shot("06-countdown-3"); run_all._s3 = 1
        if pg.locator("#fm-s4").count():
            break
        pg.wait_for_timeout(60)
    run_all._s3 = 0
    ck(seen[:5] == ["5", "4", "3", "2", "1"], "digits count down 5..1: " + str(seen))
    ck(len(cb) == 1 and len(boxes_seen) <= 1, "the digit box keeps one size and place (%d) and so does the countdown block (%d)" % (len(cb), len(boxes_seen)))
    ck(say_n == 1, "the countdown is announced ONCE, not per second (%s)" % say_n)
    pg.wait_for_selector("#fm-s4", timeout=4000)
    run = M.n("/drive/format/run")
    ck(len(run) == 1 and run[0][2] == {"session": "S1", "armed_id": arm and "A1"}, "run is called once at zero with the armed id: " + str(run))
    # ---- 7. running (Esc and x are inert)
    ck(T_RUN(pg), "running text")
    pg.keyboard.press("Escape"); pg.wait_for_timeout(250)
    ck(pg.locator("#fm-dr.on").count() == 1 and pg.locator("#fm-s4").count() == 1 and not M.n("/drive/format/cancel"), "Esc does nothing while formatting")
    ck(pg.is_disabled("#fm-dr .dw-x") and pg.get_attribute("#fm-dr .dw-x", "aria-disabled") == "true", "x is inert while formatting")
    if not phone: pg.click("#fm-dr .dw-scrim", position={"x": 5, "y": 5}); pg.wait_for_timeout(200)
    ck(pg.locator("#fm-dr.on").count() == 1, "the scrim is inert while formatting")
    audit("running"); shot("07-running")
    ck(boxes()["foot"] == pre["foot"] and boxes()["main"] == pre["main"], "footer unchanged while formatting")
    # ---- 8. done
    pg.wait_for_selector("#fm-s5", timeout=8000)
    t = text()
    ck("Formatted. 4TEX01 is empty. This is not a secure erase." in t and "File list saved as T7 Spare, as it was for 2026-11-XYZ-DEMO." in t, "done wording: " + t[:300])
    ck(pg.evaluate("document.activeElement.id") == "fm-main" and pg.inner_text("#fm-main") == "Prepare as backup drive" and pg.inner_text("#fm-l button >> nth=1") == "Not now", "Prepare as backup drive is focused; Not now")
    ck(boxes()["main"] == pre["main"], "the primary keeps its size on Done %s vs %s" % (boxes()["main"], pre["main"]))
    audit("done"); shot("08-done")
    pg.click("#fm-main"); pg.wait_for_timeout(500)
    pr = M.n("/drive/prepare")
    ck(len(pr) == 1 and pr[0][2] == {"mount": "/Volumes/4TEX01"}, "Prepare posts the new mount: " + str(pr))
    ck(pg.locator("#fm-dr.on").count() == 0, "the drawer closes")

    # ---- 9. the three cancel reasons + Cancel, Esc, x
    def to_confirm(first=False):
        if first:
            M.reset(); M.index_polls = 0
        start_review(); ready(); pg.click("#fm-main"); pg.wait_for_selector("#fm-s2"); pg.click("#fm-main"); pg.wait_for_selector("#fm-s3")
        pg.fill("#fm-typed", "T7 Spare"); pg.check(".fm-tick input >> nth=0"); pg.check(".fm-tick input >> nth=1"); pg.wait_for_timeout(100)

    def arm_and_wait():
        pg.click("#fm-main"); pg.wait_for_selector("#fm-n"); pg.wait_for_timeout(250)

    def back_in_confirm(reason, tag_):
        pg.wait_for_selector("#fm-cd.idle", timeout=5000)
        ck(until(pg, "document.querySelector('#fm-cs').textContent.length>0", 4000), "reason shows " + tag_)
        ck(pg.inner_text("#fm-cs") == reason, "%s: %r" % (tag_, pg.inner_text("#fm-cs")))
        ck("Nothing was erased." in pg.inner_text("#fm-cs"), "ends with 'Nothing was erased.' " + tag_)
        ck(pg.locator("#fm-s3").count() == 1 and pg.inner_text("#fm-main") == "Format T7 Spare" and pg.is_disabled("#fm-main"), "back on Confirm, asking again " + tag_)
        ck(not M.n("/drive/format/run"), "run was never called " + tag_)

    to_confirm(True)
    tokens = []
    for how, reason in (("button", "Canceled. Nothing was erased."), ("esc", "Canceled. Nothing was erased."), ("x", "Canceled. Nothing was erased."), ("scrim", "Canceled. Nothing was erased."),
                        ("hidden", "Canceled because the page was hidden. Nothing was erased."), ("link", "Canceled because the connection dropped. Nothing was erased.")):
        if how == "scrim" and phone:
            continue                                                    # the phone drawer is full width: there is no scrim to click
        n_arm = len(M.n("/drive/format/arm")); arm_and_wait()
        tokens.append(M.n("/drive/format/arm")[-1][2]["token"])
        if how == "button": pg.click("#fm-main")
        elif how == "esc": pg.keyboard.press("Escape")
        elif how == "x": pg.click("#fm-dr .dw-x")
        elif how == "scrim": pg.click("#fm-dr .dw-scrim", position={"x": 5, "y": 5})
        elif how == "hidden":
            pg.evaluate("Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});document.dispatchEvent(new Event('visibilitychange'))")
        elif how == "link":
            M.status_drop = True; pg.wait_for_timeout(2600)
        back_in_confirm(reason, how)
        if how == "hidden": pg.evaluate("delete document.hidden")
        if how == "link": M.status_drop = False
        if how in ("button",): shot("09-canceled")
        if how == "hidden": shot("09-canceled-hidden")
        if how == "link": shot("09-canceled-link")
        ck(len(M.n("/drive/format/cancel")) >= len(tokens), "cancel posted " + how)
        audit("canceled " + how)
        pg.fill("#fm-typed", "T7 Spare"); pg.check(".fm-tick input >> nth=0"); pg.check(".fm-tick input >> nth=1"); pg.wait_for_timeout(120)
        ck(pg.evaluate("document.querySelector('#fm-dr').classList.contains('on')") and not pg.is_disabled("#fm-main"), "can ask again " + how)
    ck(len(set(tokens)) == len(tokens) and tokens[0] == "tok-1", "a FRESH token is issued after every cancel: " + str(tokens))
    ck(M.n("/drive/format/arm")[1][2]["token"] != M.n("/drive/format/arm")[0][2]["token"], "the second arm uses the new token")
    # focus trap + dialog attributes inside the open drawer
    seen_ids = []
    for _ in range(14):
        pg.keyboard.press("Tab"); seen_ids.append(pg.evaluate("document.querySelector('#fm-dr .dw-panel').contains(document.activeElement)"))
    for _ in range(14):
        pg.keyboard.press("Shift+Tab"); seen_ids.append(pg.evaluate("document.querySelector('#fm-dr .dw-panel').contains(document.activeElement)"))
    ck(all(seen_ids), "the focus trap keeps Tab and Shift+Tab inside the drawer")
    ck(pg.evaluate("[...document.querySelectorAll('#fm-body [aria-describedby]')].every(e=>e.getAttribute('aria-describedby').split(' ').every(i=>document.getElementById(i)))"), "every aria-describedby points at a real element")
    ck(pg.evaluate("document.getElementById('fm-err').getAttribute('role')") == "alert", "errors have role=alert")
    # a server stop at arm: stale -> back to the review
    M.arm_status = 409
    pg.click("#fm-main"); pg.wait_for_selector("#fm-s1"); ck("Something changed while you were looking" in pg.inner_text("#toast") or "The drive changed" in pg.inner_text("#toast"), "a stale arm goes back to Review: " + pg.inner_text("#toast"))
    M.arm_status = 200
    closeall()
    # the server alone knows a name is taken: arm answers 400 name_taken -> back to Choose with the sentence in the alert slot
    M.reset(); M.index_polls = 0; M.arm_error = (400, {"error": "That name is already used by another drive.", "code": "name_taken"})
    to_confirm(); pg.click("#fm-main"); pg.wait_for_selector("#fm-s2")
    ck(until(pg, "document.querySelector('#fm-err').textContent.includes('already used')", 3000) and pg.get_attribute("#fm-err", "role") == "alert", "name_taken: back on Choose, the sentence is announced as an alert")
    ck(not M.n("/drive/format/run"), "nothing ran")
    M.arm_error = None
    closeall()

    # ---- 10. failed: three honest texts, Close / Try again
    for kind, txt in (("did_not_start", "Formatting did not start. Nothing was erased."), ("partway", "Formatting stopped partway. The drive may be empty or unreadable. Do not use it as a backup until it is formatted again."),
                      ("lost", "DIT+ lost track of the format. Check the drive before you use it.")):
        M.reset(); M.index_polls = 0; M.go_ms = 1500; M.final = "failed"; M.running_polls = 1
        M.fail = {"code": kind, "text": txt} if kind != "lost" else {"code": "lost"}            # "lost" carries no text: the page's own sentence is used
        to_confirm(); arm_and_wait(); pg.wait_for_selector("#fm-s6", timeout=9000)
        ck(txt in text(), "failed wording %s: %s" % (kind, text()[:200]))
        ck(pg.locator("#fm-s6 ~ .fm-state .fm-ref[role=alert]").count() + pg.locator(".fm-state .fm-ref[role=alert]").count() >= 1, "failure is role=alert")
        ck(pg.inner_text("#fm-main") == "Try again" and pg.inner_text("#fm-l button >> nth=1") == "Close", "Close / Try again")
        if kind == "partway":
            audit("failed"); shot("10-failed")
            n0 = len(M.n("/drive/format/review")); pg.click("#fm-main"); ready()
            ck(len(M.n("/drive/format/review")) > n0 and pg.locator("#fm-s1").count() == 1 and M.n("/drive/format/review")[-1][0] == "GET", "Try again goes back to Review with a fresh review")
            closeall()
        else:
            pg.click("#fm-l button >> nth=1"); pg.wait_for_timeout(450)
            ck(pg.locator("#fm-dr.on").count() == 0, "Close closes")
    # done but not mounted
    M.reset(); M.index_polls = 0; M.go_ms = 1500; M.running_polls = 3; M.unknown_first = True
    M.result = {"erased": True, "mounted": False, "new_name": "4TEX01", "new_mount": None, "saved_list": None, "text": "Formatted. The drive has not mounted yet.", "list_text": "Nothing to save: the drive was empty."}
    to_confirm(); arm_and_wait(); pg.wait_for_selector("#fm-s4", timeout=9000)
    ck(until(pg, "document.querySelector('#fm-body .fm-state p').textContent.startsWith('Still formatting')", 6000), "more than 15 minutes (state unknown): 'Still formatting… Do not unplug the drive.' and the page keeps waiting")
    ck(pg.locator("#fm-s6").count() == 0, "an unknown state is not shown as a failure")
    pg.wait_for_selector("#fm-s5", timeout=9000)
    ck("Formatted. The drive has not mounted yet." in text() and "Nothing to save: the drive was empty." in text(), "formatted but not mounted, empty list: " + text()[:200])
    ck(pg.inner_text("#fm-main") == "Close" and pg.evaluate("document.querySelector('#fm-main').disabled") is False, "no Prepare when there is no mount")
    pg.click("#fm-main"); pg.wait_for_timeout(450); ck(pg.locator("#fm-dr.on").count() == 0, "Close closes")

    # ---- 10b. a reload while formatting: the page cannot lose it, and an armed countdown is not resumed silently
    M.reset(); M.running_polls = 4
    M.resume = session("running", step="erasing")
    M.state = "running"; M.rp = 0
    pg.reload(); pg.wait_for_selector("body[data-view]", state="attached"); pg.evaluate("show('drives')"); pg.wait_for_selector(".dx-card")
    ck(until(pg, "document.querySelector('#fm-s4')", 8000) and pg.evaluate("document.querySelector('#fm-dr').classList.contains('on')"), "a reload while formatting opens the drawer on the Formatting step")
    pg.keyboard.press("Escape"); pg.wait_for_timeout(200); ck(pg.locator("#fm-dr.on").count() == 1, "and it stays: Esc is inert")
    pg.wait_for_selector("#fm-s5", timeout=9000); pg.click("#fm-l button >> nth=1"); pg.wait_for_timeout(450)
    M.reset(); M.resume = session("armed"); M.state = "armed"
    pg.reload(); pg.wait_for_selector("body[data-view]", state="attached"); pg.evaluate("show('drives')"); pg.wait_for_selector(".dx-card")
    ck(until(pg, "document.querySelector('#toast') && document.querySelector('#toast').textContent.includes('Nothing was erased')", 8000) and len(M.n("/drive/format/cancel")) == 1 and not M.n("/drive/format/run"), "a reload during the countdown cancels it (never resumes) and says so")
    M.resume = None

    # ---- 11. the Disk Utility row
    M.reset(); M.du = [{"disk": "disk9", "size": 2_000_000_000_000, "text": "A new drive macOS cannot write to. Initialize it in Disk Utility, then come back."}]
    go_drives(); pg.wait_for_timeout(500)
    ck(pg.locator("#fm-du-row").count() == 1 and pg.inner_text("#fm-du-row") == "A new drive macOS cannot write to. Initialize it in Disk Utility, then come back.", "Disk Utility row wording")
    ck(pg.locator("#fm-du button, #fm-du a, #fm-du-row button").count() == 0, "the Disk Utility row has no button")
    audit("disk utility"); shot("11-disk-utility-row")
    M.du = []

    # ---- 12. page-wide
    errs = [e for e in pg.errs if "ERR_FAILED" not in e and "409" not in e and "400" not in e]      # the mocked dropped link (aborted status) and the mocked 409 / 400 answers are logged by the browser itself
    ck(not errs, "console errors: " + str(errs[:3]))
    ck(not pg.dialogs, "native dialogs: " + str(pg.dialogs))
    return True


def T_RUN(pg):
    return pg.inner_text("#fm-body .fm-state p") == "Formatting T7 Spare… This usually takes under a minute. Do not unplug the drive. Closing this does not stop the format."


def main():
    rig = Rig(PORT)
    try:
        for vw, vh in [x for x in ((1440, 900), (390, 844)) if not os.environ.get("UI_VW") or str(x[0]) == os.environ["UI_VW"]]:
            pg = rig.page(vw, vh, "dark", mock=mock_pages)
            pg.evaluate("localStorage.setItem('dit-fs-mode','page')")
            run_all(rig, pg, vw)
            print("viewport", vw, "done; checks so far", out["checks"], "failed", len(out["failed"]))
        out["ok"] = not out["failed"]
    finally:
        rig.close()
    print(json.dumps({k: out[k] for k in ("ok", "checks", "failed", "browser_instances")}, indent=1))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
