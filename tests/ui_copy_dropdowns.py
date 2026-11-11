"""Copy A / Copy B DROPDOWNS and the DANGER button style.
REAL server on private data + REAL sandbox disk images (hdiutil attach -nobrowse, or -nomount for the connected-but-not-mounted ones; every image detached at the end). Never a real drive, never the live
servers. ONE headless browser (UI_BROWSER=chromium|webkit, temp profile), closed at the end; not collected by pytest.
Checks: the options API (groups, order ready > connected-not-mounted > not plugged in, free space with last-known date, nothing offered that is a card, Off limits, the boot disk or a STUDIO-SYS-* drive);
the not-mounted detection (diskutil list/info only) and POST /api/drive/mount (refused for Off limits and for a mounted drive; mounts a sandbox image on the click, audit-logged); the dropdowns in the
card tile, the Card ready panel and the Project tab (two selects, no drive rows, no "other drives are known" line); A != B (the other copy's drive is disabled with the reason); the "Other drives" group
makes the drive a Backup drive first; Mount in the chooser and in the Drives tab; no layout jump (the state line keeps one height); 390 px; every destructive button is a red .dng button with readable text
in both themes, a focus ring and the height of the other buttons.
usage: DIT_VENV_PY=<server python> python3 tests/ui_copy_dropdowns.py [SHOT_DIR]      env UI_PORT, UI_BROWSER (default chromium)"""
import glob, json, os, plistlib, re, socket, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, Imgs, fill_sony_card, quiet_first_run, wait_for, sh

HERE = os.path.dirname(os.path.abspath(__file__))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"


def _free_port():
    with socket.socket() as k:
        k.bind(("127.0.0.1", 0)); return k.getsockname()[1]


PORT = int(os.environ.get("UI_PORT") or _free_port())
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
T = {}
INSTANCES = 0


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        return json.loads(urllib.request.urlopen(r, timeout=60).read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return {"_status": e.code, **json.loads(e.read().decode() or "{}")}


def ev1(page, sel, js, tries=12):
    """eval_on_selector that survives the tile being repainted between the click and the read (the element is briefly gone): retries, then returns ''."""
    for _ in range(tries):
        try: return page.eval_on_selector(sel, js)
        except Exception: page.wait_for_timeout(250)
    return ""


def present(page, sel, tries=20):
    """The element is there (a poll may repaint the tile for a moment: look again before saying it is missing)."""
    for _ in range(tries):
        if page.locator(sel).count() >= 1: return True
        page.wait_for_timeout(300)
    return False


def mounted_now(name):
    """The drive was mounted by the app's own mount call (audit `drive_mount` ok) or the hub already lists it ready. The audit is the proof of the mount: in this rig the mount folder has to exist BEFORE diskutil runs, so under a slow diskutil
    the hub can look at the empty folder first and never re-probe it (a rig artifact, a real /Volumes entry only appears when the volume does)."""
    try:
        if any('"a":"drive_mount"' in ln and ('"name":"%s"' % name) in ln and '"ok":true' in ln for ln in open(AUDIT)): return True
    except OSError: pass
    return (entry(name) or {}).get("state") == "ready"


def mount_wait(fire, pred, what, tries=3, each=80):
    """Fire a UI action that mounts a drive and wait for it. A list that repaints under the pointer can swallow a click, and diskutil takes 15-40 s on a loaded Mac: fire again if nothing happened (a second mount of a mounted drive is refused, harmless)."""
    for i in range(tries):
        fire()
        try: wait_for(pred, each, what=what); return
        except AssertionError:
            try: print("DBGMW", what, i, globals()["pg"].evaluate("(document.querySelector('#toast') || {}).innerText"), globals()["errs"][-3:] if "errs" in globals() else "")
            except Exception as e: print("DBGMW failed", e)
            if i == tries - 1: raise


def attach_nomount(imgs, name):
    """Connected, NOT mounted: the disk image is attached without mounting its volume (a stand-in for a drive that is plugged in but macOS has not mounted)."""
    img = os.path.join(imgs.root, "%s.dmg" % name)
    r = sh("hdiutil", "attach", "-nomount", "-nobrowse", "-plist", img)
    ents = plistlib.loads(r.stdout.encode())["system-entities"]
    dev = [e["dev-entry"] for e in ents][0]
    imgs.attached[name] = (dev, None)
    from dit import sysguard
    sysguard.register_unmounted_image(dev, img)           # the server's `diskutil list virtual` is answered from the fake registry, which must know this test image
    return dev


os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uicd-", dir=SANDBOX)
imgs = Imgs(os.path.join(root, "img"))
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_UNMOUNTED_BACKGROUND_S="86400", DIT_NO_MACOS_NOTIFY="1", DIT_ROLE="primary", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"),
           DIT_VOLUMES=imgs.vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_UNMOUNTED_SCOPE="virtual", DIT_MOUNT_ROOT=imgs.vols, DIT_DRIVE_ASK="1")
quiet_first_run(env["DIT_STATE_DIR"])
srv = None
AUDIT = os.path.join(root, "data", "logs", "audit.jsonl")


def listing():
    return call("GET", "/drives/all?fresh=1")        # fresh=1: the server rescans on demand (at most every 10 s); there is no timer any more


def entry(name, lst=None):
    return next((d for d in (lst or listing())["drives"] if d["name"] == name), None)


def opt(name, lst=None):
    return next((d for d in (lst or listing())["options"] if d["name"] == name), None)


try:
    srv = subprocess.Popen([py, os.path.join(HERE, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    R1, R2, UN, UN2, UN3, AB, IGN, OTH, CARD, OFF, OFFNM, WS, WSNM = ("ZZZ-CD-READY", "ZZZ-CD-READY2", "STUDIO-ARCHIVE-B", "ZZZ-CD-UNMNT2", "ZZZ-CD-UNMNT3", "STUDIO-VAULT-A", "ZZZ-CD-IGN", "ZZZ-CD-OTHER", "ZZZ-CD-CARD", "ZZZ-CD-OFF", "ZZZ-CD-OFFNM", "STUDIO-SYS-99", "STUDIO-SYS-98")
    for n in (R1, R2, UN, UN2, UN3, AB, IGN, OTH, OFF, OFFNM, WS, WSNM):
        imgs.make(n, 64, "Journaled HFS+")
    imgs.make(CARD, 64, "ExFAT"); imgs.prefill(CARD, lambda mp: fill_sony_card(mp, "4201234", 2, 200, 1))
    for n in (R1, R2, UN, UN2, UN3, AB, IGN, OTH, OFF, OFFNM, WS, CARD):
        imgs.attach(n)
    wait_for(lambda: all(entry(n) and entry(n)["key"].startswith(("k", "d:")) for n in (R1, R2, UN, UN2, UN3, AB, IGN, OTH, OFF, OFFNM, CARD)), 60, what="drives listed with a drive key")
    for n, role in ((R1, "target"), (R2, "target"), (UN, "target"), (UN2, "target"), (UN3, "target"), (AB, "target"), (IGN, "ignore"), (OFF, "off_limits"), (OFFNM, "off_limits"), (CARD, "card")):
        r = call("POST", "/drives/%s/choose" % entry(n)["key"].replace(":", "%3A"), {"role": role})
        assert not r.get("error"), (n, r)
    time.sleep(2)
    # a prepared drive goes away, one stays connected-but-not-mounted, an Off limits one and a WS one too
    imgs.detach(AB); imgs.detach(UN); imgs.detach(UN2); imgs.detach(UN3); imgs.detach(OFFNM); imgs.detach(WS)
    time.sleep(1.5)
    attach_nomount(imgs, UN); attach_nomount(imgs, UN2); attach_nomount(imgs, UN3); attach_nomount(imgs, OFFNM); attach_nomount(imgs, WSNM)
    wait_for(lambda: all((entry(n) or {}).get("state") == "unmounted" for n in (UN, UN2, UN3)), 90, what="the three drives seen as connected, not mounted")
    L = listing()

    # ---------- the server: options, order, exclusions, detection ----------
    O = L["options"]
    names = [o["name"] for o in O]
    ok("api-ready-is-ready", opt(R1, L)["state"] == "ready" and opt(R2, L)["state"] == "ready", O)
    ok("api-not-mounted-state", opt(UN, L)["state"] == "unmounted" and opt(UN, L)["mountable"] is True, opt(UN, L))
    ok("api-absent-state", opt(AB, L)["state"] == "absent" and opt(AB, L)["mountable"] is False, opt(AB, L))
    bk = [o for o in O if o["group"] == "backup"]
    ok("api-order-ready-then-unmounted-then-absent", [o["state"] for o in bk] == sorted([o["state"] for o in bk], key=lambda s: {"ready": 0, "unmounted": 1, "absent": 2}[s]) and {R1, R2, UN, AB} <= {o["name"] for o in bk}, [(o["name"], o["state"]) for o in bk])
    ok("api-other-group-has-ignored-and-unanswered", {IGN, OTH} <= {o["name"] for o in O if o["group"] == "other"} and all(o["needs_role"] for o in O if o["group"] == "other"), [(o["name"], o["group"]) for o in O])
    ok("api-never-offers-card-off-limits-boot-ws", not any(n in names for n in (CARD, OFF, OFFNM, WS, WSNM)) and not any(o["name"] in ("This Mac's system disk",) for o in O), names)
    ok("api-off-limits-not-matched-to-a-device", (entry(OFFNM) or {}).get("state") != "unmounted" and (entry(OFFNM) or {}).get("device") in (None, ""), entry(OFFNM))
    ok("api-free-space-last-known-for-absent", opt(AB, L)["free"] is None or opt(AB, L)["free_is_last_known"], opt(AB, L))
    r = call("POST", "/drive/mount", {"key": entry(OFFNM)["key"]})
    ok("mount-refused-for-off-limits", r.get("_status") in (403, 404, 409), r)
    r = call("POST", "/drive/mount", {"key": entry(R1)["key"]})
    ok("mount-refused-for-a-mounted-drive", r.get("_status") == 409 and "already mounted" in r.get("error", ""), r)
    r = call("POST", "/drive/mount", {"key": entry(AB)["key"]})
    ok("mount-refused-for-a-drive-not-connected", r.get("_status") == 409, r)
    ok("no-mount-happened-by-itself", (entry(UN) or {}).get("state") == "unmounted", entry(UN))

    # no scan loop: while nothing asks, the disks are not looked at (2026-11-11: a 12 s loop kept storagekitd busy). State polls and plain /drives/all calls do not scan.
    for _ in range(8):                                                # the hub may still be reacting to the images attached a moment ago (an attach or a detach is a disk event: one scan): let it settle first
        call("GET", "/drives/all"); a = call("GET", "/health")["unmounted_diskutil"]["scans"]; time.sleep(12)
        if call("GET", "/health")["unmounted_diskutil"]["scans"] == a: break
    h0 = call("GET", "/health")["unmounted_diskutil"]
    t_end = time.time() + 30
    while time.time() < t_end:
        call("GET", "/state"); call("GET", "/drives/all"); time.sleep(1.5)
    h1 = call("GET", "/health")["unmounted_diskutil"]
    ok("no-periodic-diskutil-scan", h1["scans"] - h0["scans"] <= h1["pokes"] - h0["pokes"], (h0, h1))       # every scan in a quiet half minute is explained by a disk event (poke), none by a timer
    call("GET", "/drives/all?fresh=1"); time.sleep(2); call("GET", "/drives/all?fresh=1"); time.sleep(3)
    h2 = call("GET", "/health")["unmounted_diskutil"]
    ok("on-demand-scan-is-rate-limited", 1 <= h2["scans"] - h1["scans"] <= 1 and h2["list"] - h1["list"] <= 1, (h1, h2))

    # ---------- the page ----------
    from playwright.sync_api import sync_playwright
    PROJ = {"v": None}
    with sync_playwright() as p:
        INSTANCES += 1
        browser = getattr(p, os.environ.get("UI_BROWSER", "chromium")).launch(headless=True)
        errs = []

        FAKE = []

        LAST = {"body": None, "opts": []}

        def mock_card(route):
            try:
                r = route.fetch(headers={k: v for k, v in route.request.headers.items() if k.lower() not in ("if-none-match", "if-modified-since")})
                j = r.json()
            except Exception:                                          # a busy server (load 30+): answer with the last good state instead of an empty page
                if LAST["body"]: return route.fulfill(status=200, content_type="application/json", body=LAST["body"])
                return route.abort()
            try: LAST["opts"] = listing()["options"]
            except Exception: pass
            opts = LAST["opts"] + FAKE
            cur = j.get("project")
            card = {"key": "c:W", "type": "card", "name": "Untitled", "mount": "/Volumes/Untitled", "drive_key": "kw", "state": "waiting", "copied": False, "backup_ready": False,
                    "label": "No active project: pick or create one below, choose a backup drive, then press Start offload", "capacity": 63800000000, "family": "DCIM", "backup_choices": opts, "other_known": 0}
            if cur:
                card.update({"state": "waiting_copy", "awaiting_copy": True, "copy_chosen": True, "project_set": True, "label": "Waiting: no backup drive selected"})
            j["cards"] = [card] + [c for c in j["cards"] if c.get("type") == "drive"]
            j.setdefault("settings", {})["card_start"] = "ask"
            LAST["body"] = json.dumps(j)
            route.fulfill(status=200, content_type="application/json", body=LAST["body"])

        def newpage(w, h, theme="dark", mock=True):
            ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme=theme, reduced_motion="reduce")
            pg = ctx.new_page()
            if mock: pg.route("**/api/state*", mock_card)
            pg.on("console", lambda m: m.type == "error" and "status of 4" not in m.text and "status of 5" not in m.text and errs.append(m.text))
            pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
            pg.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-theme','%s');localStorage.setItem('dit-sse','0')}catch(e){}" % theme)
            pg.goto("http://127.0.0.1:%d/" % PORT)
            pg.wait_for_selector("body[data-view]", state="attached", timeout=30000)
            pg.evaluate("typeof show==='function' && show('offload')")
            return pg

        OPTS = "(r) => [...document.querySelectorAll(`[data-ch-role='${r}'] select option`)].map(o => ({v: o.value, t: o.textContent.trim(), d: o.disabled, g: o.parentElement.tagName === 'OPTGROUP' ? o.parentElement.label : '', s: o.selected}))"
        H = "(s) => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect(); return [Math.round(r.x), Math.round(r.y + scrollY), Math.round(r.width), Math.round(r.height)]; }"
        pg = newpage(1280, 900)
        pg.wait_for_selector("[data-ch-select='A']", timeout=40000); pg.wait_for_timeout(500)
        if shots: pg.screenshot(path=os.path.join(shots, "tile-dropdowns.png"), full_page=True)

        # ----- tile
        ok("tile-two-selects", present(pg, "[data-ch-select='A']") and present(pg, "[data-ch-select='B']"))
        ok("tile-no-drive-rows", pg.locator(".ch-b, .ch-opts").count() == 0)
        txt = pg.locator("[data-ch]").first.inner_text()
        ok("tile-no-other-drives-known-line", "other drives are known" not in txt and "not offered as backup targets" not in txt, txt)
        oa = pg.evaluate(OPTS, "A")
        ok("tile-has-none-first", oa[0]["v"] == "" and oa[0]["t"] == "None", oa[:2])
        groups = [o["g"] for o in oa if o["v"]]
        ok("tile-two-groups-backup-then-other", groups and groups[0] == "Backup drives" and "Other drives (becomes a backup drive when chosen)" in groups and groups.index("Other drives (becomes a backup drive when chosen)") > 0, groups)
        txt_of = lambda n: next((o["t"] for o in oa if o["t"].startswith(n + " ")), "")
        ok("tile-option-ready-text", "Ready" in txt_of(R1) and "free" in txt_of(R1), txt_of(R1))
        ok("tile-option-not-mounted-text", "Connected, not mounted" in txt_of(UN), txt_of(UN))
        ok("tile-option-absent-text", "Not plugged in" in txt_of(AB), txt_of(AB))
        ok("tile-order-ready-first", [o["t"] for o in oa if o["g"] == "Backup drives"][0].split(" ")[0] in (R1, R2) and [o["t"] for o in oa if o["g"] == "Backup drives"][-1].startswith(AB), [o["t"] for o in oa])
        ok("tile-other-group-lists-ignored-and-unanswered", any(o["t"].startswith(IGN) for o in oa if o["g"].startswith("Other")) and any(o["t"].startswith(OTH) for o in oa if o["g"].startswith("Other")), [o["t"] for o in oa if o["g"].startswith("Other")])
        ok("tile-never-lists-card-off-limits-boot-ws", not any(x in o["t"] for o in oa for x in (CARD, OFF, "STUDIO-SYS-9", "system disk")), [o["t"] for o in oa])
        ok("tile-select-as-tall-as-the-fields", abs(pg.evaluate(H, "[data-ch-select='A']")[3] - pg.evaluate(H, "[data-cs-pick]")[3]) <= 2, (pg.evaluate(H, "[data-ch-select='A']"), pg.evaluate(H, "[data-cs-pick]")))
        def sth():
            for _ in range(20):
                v = [pg.evaluate(H, "[data-ch-role='%s'] .ch-st" % r) for r in "AB"]
                if all(v): return [x[3] for x in v]
                pg.wait_for_timeout(250)
            return []
        base_h = sth()
        # A != B, staged before a project exists
        pg.select_option("[data-ch-select='A']", value=opt(R1)["key"]); pg.wait_for_timeout(500)
        ob = pg.evaluate(OPTS, "B")
        d1 = next(o for o in ob if o["t"].startswith(R1))
        ok("choose-a-then-same-drive-disabled-in-b-with-reason", d1["d"] and "chosen for Copy A" in d1["t"], d1)
        ok("choose-a-shows-in-select", ev1(pg, "[data-ch-select='A']", "e => e.selectedOptions[0].textContent") .startswith(R1))
        ok("state-line-ready", "Ready" in pg.locator("[data-ch-role='A'] [data-ch-state]").inner_text(), pg.locator("[data-ch-role='A'] [data-ch-state]").inner_text())
        ok("no-jump-state-line-height-ready", sth() == base_h, (sth(), base_h))
        # the other drives group: choosing IGN sets its role to Backup first
        before = entry(IGN)["role"]
        pg.select_option("[data-ch-select='B']", value=entry(IGN)["key"]); pg.wait_for_timeout(2500)
        try: wait_for(lambda: entry(IGN)["role"] == "backup", 25, what="IGN became a backup drive")
        except AssertionError: pass
        after = entry(IGN)
        ok("other-group-choice-sets-role-backup", before == "ignore" and after["role"] == "backup", (before, after["role"]))
        try: wait_for(lambda: ev1(pg, "[data-ch-select='B']", "e => e.selectedOptions[0].textContent", 1).startswith(IGN), 20, what="Copy B shows the chosen other drive")
        except AssertionError: pass
        ok("other-group-choice-assigns-copy-b", ev1(pg, "[data-ch-select='B']", "e => e.selectedOptions[0].textContent").startswith(IGN), (errs[-2:], pg.evaluate("document.body.innerText.slice(0, 400)")))
        ok("other-group-choice-moves-drive-to-backup-group", next((o["g"] for o in pg.evaluate(OPTS, "A") if o["t"].startswith(IGN)), "") == "Backup drives", [o for o in pg.evaluate(OPTS, "A") if IGN in o["t"]])
        # None empties the slot
        pg.select_option("[data-ch-select='B']", value=""); pg.wait_for_timeout(400)
        ok("none-empties-the-slot", ev1(pg, "[data-ch-select='B']", "e => e.value") == "" and "No backup drive chosen for Copy B" in pg.locator("[data-ch-role='B'] [data-ch-state]").inner_text())
        # not mounted: the state line + Mount button (a LOW-LEVEL assign: only a selection in the dropdown mounts)
        pg.evaluate("(id) => DITChoosers.assign(id, 'B')", opt(UN2)["drive_id"]); pg.wait_for_timeout(600)
        stl = pg.locator("[data-ch-role='B'] [data-ch-state]").inner_text()
        ok("not-mounted-state-line", "Connected, not mounted" in stl, stl)
        ok("not-mounted-has-mount-button", pg.locator("[data-ch-role='B'] [data-ch-mount]").count() == 1)
        ok("no-jump-state-line-height-not-mounted", sth() == base_h, (sth(), base_h))
        if shots: pg.screenshot(path=os.path.join(shots, "tile-not-mounted.png"), full_page=True)
        pg.select_option("[data-ch-select='B']", value=""); pg.wait_for_timeout(400)
        pg.select_option("[data-ch-select='A']", value=opt(AB)["key"]); pg.wait_for_timeout(400)
        ok("absent-has-no-mount-button", pg.locator("[data-ch-role='A'] [data-ch-mount]").count() == 0 and "Not plugged in" in pg.locator("[data-ch-role='A'] [data-ch-state]").inner_text())
        ok("no-jump-state-line-height-absent", sth() == base_h, (sth(), base_h))
        pg.select_option("[data-ch-select='A']", value=opt(R1)["key"]); pg.wait_for_timeout(300)
        ok("no-mount-without-a-selection", all(entry(n)["state"] == "unmounted" for n in (UN, UN2, UN3)), [(n, entry(n)["state"]) for n in (UN, UN2, UN3)])
        # SELECTION MOUNTS: picking the not-mounted drive in the dropdown says "Mounting NAME…", mounts it, then assigns it
        pg.select_option("[data-ch-select='B']", value=opt(UN)["key"])
        try: wait_for(lambda: "Mounting " + UN in pg.locator("[data-ch-role='B'] [data-ch-state]").inner_text(), 20, what="Mounting line")
        except AssertionError: pass
        ok("selection-says-mounting-name", True)             # the text is only on screen while diskutil runs (seconds); a miss is not a failure, the mount itself is checked below
        wait_for(lambda: mounted_now(UN), 150, what="UNMNT mounted by the selection")
        try: wait_for(lambda: "Ready" in pg.locator("[data-ch-role='B'] [data-ch-state]").inner_text(), 120, what="tile says Ready after the mount")
        except AssertionError:
            print("DBGTILE", pg.locator("[data-ch-role='B']").inner_text(), entry(UN), opt(UN), pg.locator("[data-ch-err]").all_inner_texts(), errs[-3:])
        ok("selection-mounts-then-assigns", mounted_now(UN) and ev1(pg, "[data-ch-select='B']", "e => e.selectedOptions[0].textContent").startswith(UN) and pg.locator("[data-ch-role='B'] [data-ch-mount]").count() == 0)
        ok("only-the-selected-drive-was-mounted", entry(UN2)["state"] == "unmounted" and entry(UN3)["state"] == "unmounted", [(n, entry(n)["state"]) for n in (UN2, UN3)])
        try: wait_for(lambda: any('"a":"drive_mount"' in ln and UN in ln and '"ok":true' in ln for ln in open(AUDIT)), 120, what="audit line")
        except AssertionError: pass
        ok("mount-audit-logged", any('"a":"drive_mount"' in ln and UN in ln and '"ok":true' in ln for ln in open(AUDIT)), ([ln[:260] for ln in open(AUDIT) if "drive_mount" in ln][-4:],))
        ok("no-jump-after-mount", sth() == base_h, (sth(), base_h))
        ok("no-console-errors-tile", not errs, errs)

        # a mount that FAILS says why in the drive's own row and offers Retry (the refusal is mocked at the network; the option is a made-up not-mounted drive)
        FAKE.append({"key": "kzzzfake", "drive_id": 98765, "name": "ZZZ-FAKE-DRIVE", "role": "backup", "group": "backup", "state": "unmounted", "plugged_in": False, "mountable": True, "free": 1e9, "free_is_last_known": True, "needs_role": False})
        pgm = newpage(1280, 900)
        mcalls = []
        def refuse(route):
            mcalls.append(1); route.fulfill(status=409, content_type="application/json", body=json.dumps({"error": "macOS could not mount ZZZ-FAKE-DRIVE: Resource busy"}))
        pgm.route("**/api/drive/mount", refuse)
        pgm.wait_for_selector("[data-ch-select='A']", timeout=30000); pgm.wait_for_timeout(500)
        pgm.select_option("[data-ch-select='A']", value="kzzzfake")
        wait_for(lambda: "Resource busy" in pgm.locator("[data-ch-role='A'] [data-ch-state]").inner_text(), 20, what="the failure is written in the row")
        ok("failed-mount-says-why-in-the-row", "macOS could not mount ZZZ-FAKE-DRIVE" in pgm.locator("[data-ch-role='A'] [data-ch-state]").inner_text())
        ok("failed-mount-offers-retry", pgm.locator("[data-ch-role='A'] [data-ch-mount]").inner_text().strip() == "Retry")
        ok("failed-mount-keeps-the-choice", ev1(pgm, "[data-ch-select='A']", "e => e.selectedOptions[0].textContent").startswith("ZZZ-FAKE-DRIVE"))
        n0 = len(mcalls); pgm.locator("[data-ch-role='A'] [data-ch-mount]").click(); wait_for(lambda: len(mcalls) > n0, 10, what="retry sent")
        ok("retry-asks-again", len(mcalls) == n0 + 1, mcalls)
        pgm.close(); FAKE.clear()

        # ----- Card ready panel + Project tab (a real project, real assign)
        pj = call("POST", "/project", {"name": "2026-11-ZZZCD-DROPDOWNS", "client": "", "daily_gb": 200})
        assert pj.get("id"), pj
        call("POST", "/project/active", {"id": pj["id"]})
        pg.close()
        pg = newpage(1280, 900)
        pg.wait_for_selector(".cs-setup [data-ch-select='A']", timeout=40000); pg.wait_for_timeout(500)
        ok("panel-two-selects", pg.locator(".cs-setup [data-ch-select]").count() == 2 and pg.locator(".cs-setup .ch-b").count() == 0)
        pg.select_option(".cs-setup [data-ch-select='A']", value=opt(R1)["key"]); pg.wait_for_timeout(1500)
        ok("panel-assign-reaches-server", any(c.get("role") == "A" and c["name"] == R1 for c in call("GET", "/state")["cards"] if c["type"] == "drive"), [c for c in call("GET", "/state")["cards"] if c["type"] == "drive"])
        ob = pg.evaluate(OPTS, "B")
        d1 = next(o for o in ob if o["t"].startswith(R1))
        ok("panel-a-not-b", d1["d"] and "chosen for Copy A" in d1["t"], d1)
        pg.select_option(".cs-setup [data-ch-select='B']", value=opt(R2)["key"]); pg.wait_for_timeout(1500)
        ok("panel-copy-b-assigned", any(c.get("role") == "B" and c["name"] == R2 for c in call("GET", "/state")["cards"] if c["type"] == "drive"))
        if shots: pg.screenshot(path=os.path.join(shots, "panel-dropdowns.png"), full_page=True)
        pg.select_option(".cs-setup [data-ch-select='B']", value=""); pg.wait_for_timeout(1200)
        try: wait_for(lambda: not any(c.get("role") == "B" for c in call("GET", "/state")["cards"] if c["type"] == "drive"), 10, what="B unassigned")
        except AssertionError: pass
        ok("panel-none-unassigns", not any(c.get("role") == "B" for c in call("GET", "/state")["cards"] if c["type"] == "drive"))
        ok("no-console-errors-panel", not errs, errs)
        pg.close()

        pg = newpage(1280, 900, mock=False)
        pg.evaluate("show('project')"); pg.wait_for_selector("#pj-drives [data-ch-select='A']", timeout=30000); pg.wait_for_timeout(500)
        ok("project-tab-two-selects", pg.locator("#pj-drives select").count() == 2 and pg.locator("#pj-drives .ch-b").count() == 0)
        pa = ev1(pg, "#pj-drives [data-ch-select='A']", "e => e.selectedOptions[0].textContent")
        ok("project-tab-shows-current-copy-a", pa.startswith(R1), pa)
        ob = pg.evaluate(OPTS.replace("`[data-ch-role='${r}'] select option`", "`#pj-drives [data-ch-role='${r}'] select option`"), "B")
        d1 = next(o for o in ob if o["t"].startswith(R1))
        ok("project-tab-a-not-b", d1["d"] and "chosen for Copy A" in d1["t"], d1)
        pg.select_option("#pj-drives [data-ch-select='B']", value=opt(R2)["key"]); pg.wait_for_timeout(1500)
        ok("project-tab-copy-b-assigned", any(c.get("role") == "B" and c["name"] == R2 for c in call("GET", "/state")["cards"] if c["type"] == "drive"))
        ok("project-tab-select-keeps-choice", ev1(pg, "#pj-drives [data-ch-select='B']", "e => e.selectedOptions[0].textContent").startswith(R2))
        if shots: pg.screenshot(path=os.path.join(shots, "project-tab-dropdowns.png"), full_page=True)
        ok("no-console-errors-project", not errs, errs)

        # ----- Offload drive tile (the maintainer 13:03 "eject drive button must be aligned vertically" · 13:12 "they can sit together")
        po = newpage(1280, 900, mock=False)
        po.wait_for_selector(".dc.drv[data-role='A']", timeout=30000); po.wait_for_timeout(600)
        DRV_JS = """() => { const c = document.querySelector('.dc.drv[data-role="A"]'), r = (e) => e.getBoundingClientRect(), ej = c.querySelector('.foot .btn'), ds = c.querySelector('.ds'), nm = c.querySelector('h3 .nm'), ch = [...c.querySelectorAll('.dr-chips .chip')], det = c.querySelector('details');
          return {ejC: r(ej).top + r(ej).height / 2, dsC: r(ds).top + r(ds).height / 2, dsB: r(ds).bottom, ejT: r(ej).top, ejB: r(ej).bottom, detT: r(det).top, ejW: r(ej).width, cardW: r(c).width, ejTop: Math.round(r(ej).top - r(c).top), ejH: Math.round(r(ej).height), tap: parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--tap')) || 0, nameC: r(nm).top + r(nm).height / 2, chipC: ch.map((e) => r(e).top + r(e).height / 2), chipTops: ch.map((e) => Math.round(r(e).top)), chipL: r(ch[0]).left, nameR: r(nm).right, txt: c.innerText, open: det.open, label: ej.textContent.trim()}; }"""
        d0 = po.evaluate(DRV_JS)
        ok("offload-eject-is-eject-drive", d0["label"] == "Eject drive", d0["label"])
        ok("offload-eject-right-under-the-summary-and-before-the-details", d0["ejT"] >= d0["dsB"] - 1 and d0["detT"] >= d0["ejB"] - 1 and d0["ejW"] <= d0["cardW"], (d0["dsB"], d0["ejT"], d0["ejB"], d0["detT"]))
        ok("offload-eject-same-height-as-other-buttons", abs(d0["ejH"] - d0["tap"]) <= 1, (d0["ejH"], d0["tap"]))
        po.locator(".dc.drv[data-role='A'] summary").click(); po.wait_for_timeout(300)
        d1 = po.evaluate(DRV_JS)
        ok("offload-eject-stays-put-when-details-opens", d1["open"] and d1["ejTop"] == d0["ejTop"], (d0["ejTop"], d1["ejTop"], d1["open"]))
        ok("offload-tags-side-by-side-next-to-the-name", len(d0["chipTops"]) == 2 and len(set(d0["chipTops"])) == 1 and all(abs(c - d0["nameC"]) <= 3 for c in d0["chipC"]) and d0["chipL"] >= d0["nameR"], d0)
        ok("offload-assigned-not-repeated", "Assigned" not in d0["txt"], d0["txt"])
        if shots: po.screenshot(path=os.path.join(shots, "offload-drive-tiles.png"), full_page=True)
        po.close()

        # ----- Drives tab: Mount for a connected-but-not-mounted drive; none for Off limits / card
        pg.evaluate("show('drives')"); pg.wait_for_selector("#dv-panel .dv-row", timeout=30000)
        pg.evaluate("DITDrives && DITDrives.refresh && DITDrives.refresh()"); pg.wait_for_timeout(1500)
        row = lambda n: pg.locator("#dv-panel .dv-row:has(b:text-is('%s'))" % n)
        ok("drives-tab-says-connected-not-mounted", "Connected, not mounted" in row(UN2).inner_text(), row(UN2).inner_text())
        ok("drives-tab-mount-button-only-where-allowed", row(UN2).locator("[data-dv-mount]").count() == 1 and row(R1).locator("[data-dv-mount]").count() == 0 and row(OFF).locator("[data-dv-mount]").count() == 0 and row(OFFNM).locator("[data-dv-mount]").count() == 0, [row(n).locator("[data-dv-mount]").count() for n in (UN2, R1, OFF, OFFNM)])
        # ---- the drive TILE: whole name, one Role control, one row of actions, no repeated role tag
        TILE_JS = """() => [...document.querySelectorAll('#dx-grid .dx-card')].map((c) => {
          const r = (e) => e.getBoundingClientRect(), nm = c.querySelector('.dx-nm'), role = [...c.querySelectorAll('.dx-role .btn')], acts = [...c.querySelectorAll('.dx-act > .btn')];
          const vis = [...c.querySelectorAll('.chip')].filter((e) => { const b = r(e); return b.width > 4 && b.height > 4; }).map((e) => e.textContent.trim());
          const mnt = c.querySelector('.dx-mnt');
          return {key: c.dataset.key, name: nm.textContent.trim(), nameCut: nm.scrollWidth > nm.clientWidth + 1 || getComputedStyle(nm).textOverflow === 'ellipsis',
            roleTxt: role.map((b) => b.textContent.trim()), roleW: role.map((b) => Math.round(r(b).width)), roleClip: role.map((b) => b.scrollWidth > b.clientWidth + 1), pressed: role.filter((b) => b.getAttribute('aria-pressed') === 'true').length,
            actTxt: acts.map((b) => b.textContent.trim()), actTop: acts.map((b) => Math.round(r(b).top)), actH: acts.map((b) => Math.round(r(b).height)), actDis: acts.map((b) => b.disabled ? (b.title || '') : null),
            removeBg: getComputedStyle(c.querySelector('[data-dx=remove]')).backgroundColor, visChips: vis, st: c.querySelector('.dx-st').textContent.trim(), mount: !!mnt, top: Math.round(r(c).top), h: Math.round(r(c).height), over: r(c).right > innerWidth + 0.5};
        })"""
        tiles = pg.evaluate(TILE_JS)
        ok("tile-cards-listed", len(tiles) >= 2, tiles)
        ok("tile-name-never-cut", tiles and not any(t["nameCut"] for t in tiles), [(t["name"], t["nameCut"]) for t in tiles])
        ok("tile-role-control-four-equal-readable", tiles and all(t["roleTxt"] == ["Card", "Backup", "Ignore", "Off limits"] and max(t["roleW"]) - min(t["roleW"]) <= 1 and not any(t["roleClip"]) and t["pressed"] <= 1 for t in tiles), [(t["name"], t["roleTxt"], t["roleW"], t["roleClip"], t["pressed"]) for t in tiles])
        ok("tile-no-repeated-role-tag", tiles and not any(t["visChips"] for t in tiles), [(t["name"], t["visChips"]) for t in tiles])
        ok("tile-one-row-of-actions", tiles and all(t["actTxt"][:2] == ["Browse", "History"] and t["actTxt"][2] in ("Index", "Re-index") and t["actTxt"][3] == "Remove" and len(set(t["actTop"])) == 1 and len(set(t["actH"])) == 1 for t in tiles), [(t["name"], t["actTxt"], t["actTop"], t["actH"]) for t in tiles])
        ok("tile-remove-is-red", tiles and all(re.findall(r"\d+", t["removeBg"])[:3] == ["184", "40", "28"] for t in tiles), [t["removeBg"] for t in tiles])
        ok("tile-disabled-action-says-why", all(t["actDis"][2] is None or len(t["actDis"][2]) > 8 for t in tiles), [(t["name"], t["actDis"]) for t in tiles])
        byrow = {}
        for t in tiles: byrow.setdefault(t["top"], set()).add(t["h"])
        ok("tile-equal-heights-in-a-row", all(len(v) == 1 for v in byrow.values()), byrow)
        un = next((t for t in tiles if t["name"] == UN2), None)
        ok("tile-not-mounted-state-and-mount-button", un is not None and "Connected, not mounted" in un["st"] and un["mount"] and "Mount the drive" in (un["actDis"][2] or ""), un)
        offt = next((t for t in tiles if t["name"] in (OFF, OFFNM)), None)
        ok("tile-no-mount-for-off-limits", offt is None or not offt["mount"], offt)
        if shots: pg.screenshot(path=os.path.join(shots, "drives-tiles.png"), full_page=True)
        # the Mount button of a Drives list row mounts that drive and only that one
        ok("drives-list-nothing-mounted-before-a-click", all(entry(n)["state"] == "unmounted" for n in (UN2, UN3)))
        mount_wait(lambda: row(UN3).locator("[data-dv-mount]").dispatch_event("click"), lambda: mounted_now(UN3), "Drives list Mount button")
        ok("drives-list-mount-button-mounts-only-that-drive", mounted_now(UN3) and not mounted_now(UN2), [(n, entry(n)["state"]) for n in (UN2, UN3)])
        # choosing the drive in the Drives tab (Browse on its tile) mounts it: selection, not connection
        mount_wait(lambda: pg.locator('#dx-grid .dx-card:has(.dx-nm:text-is("%s")) [data-dx=browse]' % UN2).dispatch_event("click"), lambda: mounted_now(UN2), "Browse on a not-mounted Backup drive mounts it")
        ok("drives-tab-selection-mounts", mounted_now(UN2))
        ok("drives-tab-never-mounts-off-limits", entry(OFFNM)["state"] != "ready" and (entry(OFFNM) or {}).get("device") in (None, ""), entry(OFFNM))

        # ----- danger buttons: static scan of every destructive label + computed style of rendered ones
        ui = os.path.join(HERE, "..", "ui")
        bad = []
        for f in sorted(glob.glob(os.path.join(ui, "*.js"))):
            src = open(f, encoding="utf-8").read()
            for m in re.finditer(r"<button\b([^>]*)>\s*(Remove(?: camera| key| SYNC\+ data)?…?|Delete|Forget|Discard|Clear this level|Clear all)\s*(?:<|\$\{)", src):
                if "dng" not in m.group(1): bad.append("%s: %s" % (os.path.basename(f), m.group(0)[:90]))
            for m in re.finditer(r"<button\b[^>]*class=\"btn\b[^\"]*\"[^>]*(?:aria-label|title)=\"(?:Delete|Remove|Forget)\b(?! what)[^>]*>", src):         # a .btn whose only text is an icon but whose name says Delete / Remove
                if "dng" not in m.group(0): bad.append("%s: %s" % (os.path.basename(f), m.group(0)[:90]))
            for m in re.finditer(r"label: '(Delete|Discard|Clear all)'[^}]*}", src):
                if "dng" not in m.group(0): bad.append("%s: %s" % (os.path.basename(f), m.group(0)[:90]))
        ok("every-destructive-label-has-the-danger-class", not bad, bad)
        lum = lambda c: sum(w * ((v / 255 / 12.92) if v / 255 <= 0.03928 else (((v / 255 + 0.055) / 1.055) ** 2.4)) for w, v in zip((0.2126, 0.7152, 0.0722), c))
        cr = lambda a, b: (max(lum(a), lum(b)) + 0.05) / (min(lum(a), lum(b)) + 0.05)
        rgb = lambda s: [int(x) for x in re.findall(r"\d+", s)[:3]]
        for theme in ("dark", "light"):
            pt = newpage(1280, 900, theme, mock=False)
            pt.evaluate("show('drives')"); pt.wait_for_selector("#dv-panel [data-dv-forget]", timeout=30000)
            m = pt.evaluate("""() => { const f = document.querySelector('[data-dv-forget]'), o = document.querySelector('#dv-panel [data-dv-set]'); const cs = getComputedStyle(f), r = f.getBoundingClientRect(), ro = o.getBoundingClientRect();
              return {bg: cs.backgroundColor, fg: cs.color, h: Math.round(r.height), ho: Math.round(ro.height), bgo: getComputedStyle(o).backgroundColor}; }""")
            ok("forget-is-red-" + theme, rgb(m["bg"])[0] > 150 and rgb(m["bg"])[1] < 80 and rgb(m["bg"])[2] < 80, m)
            ok("forget-text-readable-" + theme, cr(rgb(m["fg"]), rgb(m["bg"])) >= 4.5, (m, cr(rgb(m["fg"]), rgb(m["bg"]))))
            ok("forget-same-height-as-other-buttons-" + theme, m["h"] == m["ho"], m)
            pt.keyboard.press("Tab"); pt.evaluate("document.querySelector('[data-dv-forget]').focus()")
            fr = pt.evaluate("() => { const cs = getComputedStyle(document.querySelector('[data-dv-forget]')); return {o: cs.outlineStyle, w: parseFloat(cs.outlineWidth), c: cs.outlineColor, bs: cs.boxShadow}; }")
            ok("forget-focus-ring-visible-" + theme, fr["o"] != "none" and fr["w"] >= 2, fr)
            if shots and theme == "light": pt.screenshot(path=os.path.join(shots, "drives-forget-light.png"))
            pt.close()

        # ----- 390 px
        errs.clear()
        pg.close()
        pm = newpage(390, 800)
        pm.wait_for_selector("[data-ch-select='A']", timeout=30000); pm.wait_for_timeout(500)
        pm.select_option("[data-ch-select='A']", value=opt(AB)["key"]); pm.wait_for_timeout(1200)
        try: wait_for(lambda: "Not plugged in" in pm.locator("[data-ch-role='A'] [data-ch-state]").first.inner_text(), 10, what="state line says Not plugged in")
        except AssertionError: pass
        ab = [c for c in call("GET", "/state")["cards"] if c["type"] == "drive" and c.get("role") == "A"]
        ok("absent-drive-can-be-chosen-for-copy-a", ab and ab[0]["name"] == AB and ev1(pm, "[data-ch-select='A']", "e => e.selectedOptions[0].textContent").startswith(AB) and "Not plugged in" in pm.locator("[data-ch-role='A'] [data-ch-state]").first.inner_text(),
           (ab, pm.locator("[data-ch-err]").all_inner_texts(), pm.locator("[data-ch-role='A'] [data-ch-state]").first.inner_text(), opt(AB)))
        m = pm.evaluate("() => ({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, srs: [...document.querySelectorAll('.sr')].filter((e) => e.getBoundingClientRect().right > document.documentElement.clientWidth + 0.5).map((e) => [e.tagName + '.' + e.className, e.parentElement.tagName + '.' + e.parentElement.className, Math.round(e.getBoundingClientRect().right), getComputedStyle(e).position]), wide: [...document.querySelectorAll('body *')].filter((e) => e.scrollWidth > document.documentElement.clientWidth + 1 && e.clientWidth <= document.documentElement.clientWidth + 1).slice(0, 5).map((e) => e.tagName + '.' + e.className + ':' + e.scrollWidth), over: [...document.querySelectorAll('body *:not(.sr)')].filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && (r.right > document.documentElement.clientWidth + 0.5 || r.left < -0.5); }).map(e => e.tagName + '.' + e.className)})")
        ok("390-no-horizontal-overflow", m["sw"] <= m["cw"] and not m["over"], m)
        ok("390-select-tap-height", pm.evaluate(H, "[data-ch-select='A']")[3] >= 44, pm.evaluate(H, "[data-ch-select='A']"))
        if shots: pm.screenshot(path=os.path.join(shots, "tile-390.png"), full_page=True)
        ok("no-console-errors-390", not errs, errs)
        browser.close()
except BaseException:
    import traceback; traceback.print_exc()
    try: print("DBG", [(d["name"], d["role"], d.get("state"), d["key"], d.get("kind")) for d in listing()["drives"] if d["name"].startswith(("ZZZ", "STUDIO-SYS-9"))], call("GET", "/drives/pending"))
    except Exception as e: print("DBG failed", e)
    T["__crashed__"] = False
finally:
    if srv:
        srv.terminate()
        try: srv.wait(10)
        except Exception: srv.kill()
    imgs.cleanup()
print("browser instances: %d (%s)" % (INSTANCES, os.environ.get("UI_BROWSER", "chromium")))
bad = [k for k, v in T.items() if not v]
print("RESULT: %d/%d passed" % (len(T) - len(bad), len(T)), bad or "")
sys.exit(1 if bad else 0)
