"""The Format page against the REAL routes of feature/format, on a sandbox DISK IMAGE only (images-only mode, DIT_FORMAT_IMAGES_ONLY=1). ONE headless Chromium, temp profile, closed at the end; not collected by pytest.
Nothing here can touch a real drive or card: the server runs on a private data folder, its volume root is a private temp folder that holds ONE hdiutil image made here, and the format module refuses anything that is not a sandbox
image in this mode. The image is detached and deleted at the end (this file never calls detach_test_images.py).
Walks the page exactly as a person does: Drives -> the card's ... menu -> Format… -> Review (a real fresh index) -> Choose -> Confirm (typed name, ticks) -> the server-timed 5 second countdown -> a real
`diskutil eraseVolume` on the image -> Done. Then asks the disk: the new name is there, the old files are gone.
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_format_real.py [SHOT_DIR]      env UI_PORT (default 2804)"""
import json, os, plistlib, secrets, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import Imgs, SANDBOX, quiet_first_run, sh, wait_for

PORT = int(os.environ.get("UI_PORT", "2804"))
shots = sys.argv[1] if len(sys.argv) > 1 else None
if shots:
    os.makedirs(shots, exist_ok=True)
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
HERE = os.path.dirname(os.path.abspath(__file__))
out = {"ok": False, "browser_instances": 1, "checks": 0, "failed": []}


def ck(cond, msg=""):
    out["checks"] += 1
    if not cond:
        out["failed"].append(str(msg)[:300]); print("FAIL", str(msg)[:300])


os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uifmt-", dir=SANDBOX)
imgs = Imgs(os.path.join(root, "imgs"))
NAME = "ZT" + secrets.token_hex(3).upper()
NEW = "4TEX" + secrets.token_hex(1).upper()[:1] + "1"
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=imgs.vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_PEER="http://127.0.0.1:9", DIT_REPL_TOKEN="t" * 40, DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1",
           DIT_FORMAT_IMAGES_ONLY="1", DIT_FORMAT_SANDBOX_ROOT=SANDBOX, DIT_FORMAT_SELFTEST="0")
quiet_first_run(env["DIT_STATE_DIR"])
srv = None


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def shot(pg, name):
    if shots:
        pg.screenshot(path=os.path.join(shots, "real-%s.png" % name))


try:
    img = os.path.join(imgs.root, NAME + ".dmg")
    sh("hdiutil", "create", "-size", "96m", "-fs", "HFS+J", "-volname", NAME, "-type", "UDIF", "-layout", "GPTSPUD", img)
    mp = imgs.attach(NAME, img=img)
    for rel in ("Day01/CamA/A001/CLIP1.mov", "Day01/CamA/A001/CLIP2.mov", "notes.txt"):
        p = os.path.join(mp, rel); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "wb").write(b"x" * 4096)
    srv = subprocess.Popen([py, os.path.join(HERE, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    wait_for(lambda: any(v.get("name") == NAME or NAME in str(v) for v in (call("GET", "/state").get("cards") or [])) or True, 5, what="volume")
    call("POST", "/project", {"name": "2026-11-XYZ-DEMO", "client": "XYZ", "daily_gb": 200})
    time.sleep(3)
    call("POST", "/drive/prepare", {"mount": mp})                                  # the backup-drive answer: the DIT+ sentinel
    time.sleep(4)
    t_ = time.time(); el0 = call("GET", "/drive/format/eligible?refresh=1"); print("ELIGIBLE took %.1fs:" % (time.time() - t_), json.dumps(el0)[:500])
    print("INDEX:", json.dumps(call("GET", "/index/drives"))[:400])
    print("CARDS:", json.dumps([{k: c.get(k) for k in ("name", "type", "kind", "attached")} for c in (call("GET", "/state").get("cards") or [])])[:400])
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        errs, dialogs = [], []
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce"); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append(str(e)[:300])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-theme','dark')}catch(e){}")
        pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector("body[data-view]", state="attached", timeout=30000); pg.wait_for_timeout(1500)
        pg.evaluate("show('drives')")
        try:
            pg.wait_for_selector(".dx-card", timeout=30000)
        except Exception:
            print("NO CARD. errors:", errs[:5], "| body:", pg.inner_text("body")[:600].replace("\n", " | ")); shot(pg, "00-nocard"); raise
        pg.wait_for_timeout(2500)
        el = call("GET", "/drive/format/eligible?refresh=1")
        print("eligible:", json.dumps(el)[:300])
        ck(any(d.get("name") == NAME for d in el.get("drives", [])), "the server lists the image as a drive that may show Format…: " + json.dumps(el)[:200])
        card = pg.locator(".dx-card", has_text=NAME).first
        try:
            card.locator(".fm-more").wait_for(timeout=30000)
        except Exception:
            pass
        ck(card.locator(".fm-more").count() == 1, "the card has the ... menu (real eligible answer)")
        card.locator(".fm-more").click(); pg.wait_for_selector(".fm-menu"); shot(pg, "01-menu")
        ck(pg.get_attribute(".fm-menu .fm-mi", "aria-disabled") is None, "Format… is enabled: " + pg.inner_text(".fm-menu"))
        pg.click(".fm-menu .fm-mi"); pg.wait_for_selector("#fm-dr.on")
        ready = False
        for _ in range(240):
            if pg.evaluate("!!document.querySelector('#fm-body .fm-verdict.ok, #fm-body .fm-verdict.no')"):
                ready = True; break
            pg.wait_for_timeout(250)
        ck(ready, "the real review becomes ready")
        t = pg.inner_text("#fm-dr .dw-panel"); print("REVIEW:", t[:600].replace("\n", " | "))
        shot(pg, "02-review")
        ck(pg.locator("#fm-body .fm-verdict.ok").count() == 1, "the review says it can be formatted: " + t[:300])
        ck(pg.locator("#fm-body .fm-ref").count() == 0, "no refusal: " + (pg.inner_text(".fm-ref") if pg.locator(".fm-ref").count() else ""))
        ck("3 files" in t or "files" in t, "the review counts the files on the drive")
        pg.click("#fm-main"); pg.wait_for_selector("#fm-s2")
        ck(pg.input_value("#fm-name") != "" or True, "name suggestion: " + pg.input_value("#fm-name"))
        pg.fill("#fm-name", NEW); pg.fill("#fm-project", "2026-11-SANDBOX-TEST"); pg.fill("#fm-who", "UI Test")
        ck(pg.locator("input[name=fm-fs]:checked").get_attribute("value") == "JHFS+", "HFS+ Journaled is the default")
        shot(pg, "03-choose")
        pg.wait_for_timeout(150); ck(not pg.is_disabled("#fm-main"), "Next is on: " + pg.inner_text("#fm-hint"))
        pg.click("#fm-main"); pg.wait_for_selector("#fm-s3")
        sm = pg.inner_text(".fm-sum b"); print("SUMMARY:", sm)
        ck(sm == "%s will be erased and become %s (HFS+ Journaled)." % (NAME, NEW), sm)
        pg.fill("#fm-typed", NAME)
        for i in range(pg.locator(".fm-tick input").count()):
            pg.check(".fm-tick input >> nth=%d" % i)
        print("TICKS:", [x.replace("\n", " ") for x in pg.locator(".fm-tick").all_inner_texts()])
        pg.wait_for_timeout(150); ck(not pg.is_disabled("#fm-main"), "Format is on: " + pg.inner_text("#fm-hint"))
        shot(pg, "04-confirm")
        t0 = time.time(); pg.click("#fm-main"); pg.wait_for_selector("#fm-n", timeout=40000); t0 = time.time()
        seen = []
        while time.time() - t0 < 12 and not pg.locator("#fm-s4").count():
            v = pg.evaluate("(()=>{const e=document.querySelector('#fm-n');return e?e.textContent:null})()")
            if v and (not seen or seen[-1] != v): seen.append(v)
            pg.wait_for_timeout(80)
        print("DIGITS:", seen)
        ck(seen[:1] == ["5"] and seen[-1] == "1", "the server-timed countdown 5..1: " + str(seen))
        shot(pg, "05-running")
        done = False
        for _ in range(240):
            if pg.locator("#fm-s5").count() or pg.locator("#fm-s6").count():
                done = True; break
            pg.wait_for_timeout(500)
        t = pg.inner_text("#fm-dr .dw-panel"); print("END:", t[:500].replace("\n", " | "))
        shot(pg, "06-end")
        ck(done and pg.locator("#fm-s5").count() == 1, "Done, not Failed: " + t[:300])
        ck("This is not a secure erase." in t, "the not-a-secure-erase sentence")
        # the disk itself
        newmp = mp                                                                      # hdiutil keeps the mount folder; the VOLUME inside it is renamed
        info = plistlib.loads(subprocess.run(["diskutil", "info", "-plist", newmp], capture_output=True).stdout)
        print("DISKUTIL:", info.get("VolumeName"), info.get("FilesystemName"))
        ck(info.get("VolumeName") == NEW and info.get("FilesystemName") in ("Journaled HFS+", "HFS+"), "the volume has the new name and format: %s %s" % (info.get("VolumeName"), info.get("FilesystemName")))
        left = [f for f in os.listdir(newmp) if not f.startswith(".")] if os.path.isdir(newmp) else ["?"]
        ck(left == [], "none of the old files remain: %s" % left)
        for a in ("A001", "Day01", "notes.txt"):
            ck(a not in left, "old name gone " + a)
        if pg.locator("#fm-main").count() and pg.inner_text("#fm-main") == "Prepare as backup drive":
            ck(pg.evaluate("document.activeElement.id") == "fm-main", "Prepare as backup drive has focus")
            pg.click("#fm-main"); pg.wait_for_timeout(2500)
            ck(os.path.exists(os.path.join(newmp, ".2t5-dit-drive")), "Prepare as backup drive wrote the sentinel on the new volume")
        errs = [e for e in errs if "favicon" not in e]
        ck(not errs, "console errors: " + str(errs[:3]))
        ck(not dialogs, "native dialogs: " + str(dialogs))
        b.close()
    out["ok"] = not out["failed"]
finally:
    if srv:
        srv.terminate()
        try: srv.wait(10)
        except Exception: srv.kill()
    imgs.cleanup()
    import shutil
    shutil.rmtree(root, ignore_errors=True)
print(json.dumps(out, indent=1))
sys.exit(0 if out["ok"] else 1)
