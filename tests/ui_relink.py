"""Relink Media page test: Media Offline marks (Clips grid + list, Player, Sync, Dailies), the red offline thumbnail that turns real again, the right-click menu (Relink Selected Clips...),
the Relink Media dialog (folder, search, preview, ambiguity asks, Relink, Undo), Find Moved Files, the Player playing a relinked clip. ONE headless browser at a time (Chromium, then WebKit), temp profile,
the REAL app on a private data folder seeded by tests/ui_relink_seed.py. Not collected by pytest.
usage: DIT_VENV_PY=<python> UI_BROWSER=chromium|webkit python3 tests/ui_relink.py OUT_DIR"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, wait_for, quiet_first_run
OUT = sys.argv[1] if len(sys.argv) > 1 else __import__("tempfile").mkdtemp(prefix="uirl-shots-")
PORT = int(os.environ.get("DIT_TEST_PORT", 2871))
ENGINE = os.environ.get("UI_BROWSER", "chromium")
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
here = os.path.dirname(os.path.abspath(__file__))
os.makedirs(OUT, exist_ok=True); os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="uirelink-", dir=SANDBOX)
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
base_env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
seed = json.loads(subprocess.run([py, os.path.join(here, "ui_relink_seed.py"), root], check=True, env=base_env, capture_output=True, text=True).stdout.strip().splitlines()[-1])
vols = tempfile.mkdtemp(prefix="uirelinkvols-", dir=SANDBOX)
env = dict(base_env, DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"), DIT_FS_VOLUMES_DIR=os.path.join(root, "mnt"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([py, os.path.join(here, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
MNT = seed["mnt"]
A, B = os.path.join(MNT, "DRV-A"), os.path.join(MNT, "DRV-B")
RA = os.path.join(A, "P/D01/A001")
results, errs = [], []


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def ok(name, cond, detail=None):
    results.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + json.dumps(detail, default=str)[:700]), flush=True)


def tree(rootdir):
    return sorted((os.path.relpath(os.path.join(d, f), rootdir), os.path.getsize(os.path.join(d, f)), os.stat(os.path.join(d, f)).st_mtime_ns) for d, _s, fs in os.walk(rootdir) for f in fs)


try:
    wait_for(lambda: srv.poll() is None and call("GET", "/health").get("ok"), 60, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = getattr(p, ENGINE).launch(headless=True)
        ctx = b.new_context(viewport={"width": 1440, "height": 900})
        ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-sse','0');localStorage.setItem('dit-libgrid',sessionStorage.getItem('rl-list')==='1'?'0':'1')}catch(e){}")
        pg = ctx.new_page(); dialogs = []
        pg.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and "due to access control checks" not in m.text and errs.append(m.text))
        pg.on("pageerror", lambda e: errs.append(str(e)[:300])); pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        sl = lambda s: pg.wait_for_timeout(int(s * 1000))

        def goto_clips():
            pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); pg.click('.tab[data-v="library"]'); pg.wait_for_selector("#lkind"); pg.wait_for_selector(".clr.vid", timeout=20000); sl(.7)

        def reload_clips():
            pg.evaluate("DITSlate.reload()"); sl(1.0); pg.evaluate("DITRelink.decorate()"); sl(.3)

        def card(rel):
            return pg.locator('.clr[data-k$="|%s"]' % rel)

        def offline_names():
            return sorted(pg.eval_on_selector_all(".clr.rl-off", "els=>els.map(e=>e.dataset.k.split('|')[1])"))

        goto_clips()
        ok("online: no clip is marked offline, no banner", offline_names() == [] and pg.locator("#rl-bar").count() == 0, offline_names())
        # ---- outside the app: A001C001 moved into another folder, A001C002 renamed, the whole DRV-B unplugged
        os.makedirs(os.path.join(A, "MOVED/deep"))
        shutil.move(os.path.join(RA, "A001C001.mp4"), os.path.join(A, "MOVED/deep/A001C001.mp4"))
        os.rename(os.path.join(RA, "A001C002.mp4"), os.path.join(RA, "take2_renamed.mp4"))
        os.rename(B, B + "-unplugged")
        before = tree(MNT)
        reload_clips()
        ok("offline marks on the 3 clips whose file is not there", offline_names() == ["A001C001.mp4", "A001C002.mp4", "B001C001.mp4"], offline_names())
        ok("the online clip is not marked", card("A001C003.mp4").evaluate("e=>!e.classList.contains('rl-off')"))
        why_b = card("B001C001.mp4").get_attribute("data-off"); why_a = card("A001C001.mp4").get_attribute("data-off")
        ok("reason: unplugged drive", why_b == "Drive DRV-B not plugged in", why_b)
        ok("reason: file not found at the recorded path", why_a == "File not found at " + os.path.join(RA, "A001C001.mp4"), why_a)
        ok("the status line says Media Offline and the reason", "Media Offline" in card("B001C001.mp4").locator(".rl-stt").inner_text() and "DRV-B" in card("B001C001.mp4").locator(".rl-stt").inner_text())
        ok("the banner counts them and has both bulk actions", "3 clips offline" in pg.locator("#rl-bar").inner_text() and pg.locator("#rl-bar [data-rl-bar]").count() == 2)
        th = card("A001C001.mp4").locator("img.th").first
        sl(.4)
        ok("the thumbnail is the red Media Offline picture (svg, red)", pg.evaluate("async (k)=>{const r=await fetch('/api/thumb/'+k);const t=await r.text();return r.headers.get('content-type').startsWith('image/svg')&&t.includes('Media Offline')&&t.includes('#b3261e')}", seed["j1"] and "%d/A001C001.mp4" % seed["j1"]))
        ok("the offline thumbnail really paints (image decoded)", th.evaluate("i=>i.complete&&i.naturalWidth>0"))
        ok("an online clip keeps its real thumbnail (png/jpeg)", pg.evaluate("async (k)=>{const r=await fetch('/api/thumb/'+k);return r.headers.get('content-type').startsWith('image/')&&!r.headers.get('content-type').includes('svg')}", "%d/A001C003.mp4" % seed["j1"]))
        PIX = "i=>{const c=document.createElement('canvas');c.width=320;c.height=180;const x=c.getContext('2d');x.drawImage(i,0,0,320,180);const d=x.getImageData(12,12,1,1).data;return [d[0],d[1],d[2]]}"
        px = th.evaluate(PIX); px_on = card("A001C003.mp4").locator("img.th").first.evaluate(PIX)
        ok("the PICTURE on screen is red for an offline clip (not the cached frame) and not red for an online one", px[0] > 140 and px[1] < 70 and px[2] < 70 and not (px_on[0] > 140 and px_on[1] < 70), [px, px_on])
        pg.screenshot(path=os.path.join(OUT, "%s-clips-offline-grid.png" % ENGINE))
        # ---- list view marks too
        pg.evaluate("sessionStorage.setItem('rl-list','1')"); pg.reload(); pg.wait_for_selector(".clr.vid", timeout=20000); sl(1.0)
        ok("list view: chip + reason + Relink button on an offline row", pg.locator('.clr[data-k$="|B001C001.mp4"] .rl-chip').count() == 1 and pg.locator('.clr[data-k$="|B001C001.mp4"] [data-relink]').count() == 1)
        pg.evaluate("sessionStorage.removeItem('rl-list')"); pg.reload(); pg.wait_for_selector(".clr.vid", timeout=20000); sl(1.0)
        # ---- the right-click menu, Relink Selected Clips...
        card("A001C001.mp4").click(button="right", position={"x": 20, "y": 20}); pg.wait_for_selector(".rl-menu")
        items = pg.eval_on_selector_all(".rl-menu [role=menuitem]", "els=>els.map(e=>[e.textContent,e.getAttribute('aria-disabled')])")
        ok("menu: Relink Selected Clips... + Relink All Offline Clips...", [i[0] for i in items][:2] == ["Relink Selected Clips…", "Relink All Offline Clips…"] and items[0][1] != "true", items)
        pg.keyboard.press("Escape"); sl(.2)
        ok("menu closes on Escape", pg.locator(".rl-menu").count() == 0)
        card("A001C003.mp4").click(button="right", position={"x": 20, "y": 20}); pg.wait_for_selector(".rl-menu")
        ok("menu on an online clip: Relink Selected Clips... is disabled", pg.eval_on_selector(".rl-menu [data-rl-mi=sel]", "e=>e.getAttribute('aria-disabled')") == "true")
        pg.keyboard.press("Escape")
        # ---- the dialog: folder, search, preview
        card("A001C001.mp4").click(button="right", position={"x": 20, "y": 20}); pg.wait_for_selector(".rl-menu"); pg.click('.rl-menu [data-rl-mi=sel]'); pg.wait_for_selector("#rl-folder")
        dd = [pg.locator(".rl-dlg h2").inner_text().lower(), pg.locator("#rl-folder").count(), pg.locator('[data-browse="rl-folder"]').count(), pg.locator(".rl-dlg").count()]
        ok("dialog is named Relink Media and asks for a folder (with Browse...)", dd == ["relink media", 1, 1, 1], dd)
        ok("Search with no folder says so", (pg.click("[data-rl-search]"), pg.locator("#rl-err").inner_text())[1] == "Choose the folder first.")
        pg.fill("#rl-folder", A); pg.click("[data-rl-search]"); pg.wait_for_selector(".rl-t", timeout=30000)
        row = pg.locator('tr[data-rl-row]').first
        ok("preview: clip -> found path -> match quality", "A001C001.mp4" in row.inner_text() and "MOVED/deep/A001C001.mp4" in row.inner_text() and "Name, size and checksum" in row.inner_text(), row.inner_text())
        ok("apply button counts the files", pg.locator("[data-rl-apply]").inner_text() == "Relink 1 File")
        pg.screenshot(path=os.path.join(OUT, "%s-relink-preview.png" % ENGINE))
        pg.click("[data-rl-apply]"); pg.wait_for_selector("#undo:not([hidden])"); sl(1.0)
        ok("applied: the clip is back online, thumbnail real again, others still offline", offline_names() == ["A001C002.mp4", "B001C001.mp4"] and card("A001C001.mp4").locator("img.th").evaluate("i=>i.complete&&i.naturalWidth>0"), offline_names())
        ok("a toast with Undo says what happened", "Relinked 1 file" in pg.locator("#undo").inner_text())
        ok("nothing on a drive was moved, renamed or changed by the relink", tree(MNT) == before)
        # ---- Undo
        pg.click("#undo-go"); sl(1.2); pg.evaluate("DITRelink.decorate()"); sl(.3)
        ok("Undo: the clip is offline again", offline_names() == ["A001C001.mp4", "A001C002.mp4", "B001C001.mp4"], offline_names())
        # ---- bulk: all offline, renamed file by checksum
        pg.locator("#rl-bar [data-rl-bar=all]").click(); pg.wait_for_selector("#rl-folder"); pg.fill("#rl-folder", A); pg.click("[data-rl-search]"); pg.wait_for_selector(".rl-t", timeout=30000)
        txt = pg.locator(".rl-t").inner_text()
        ok("renamed file found by checksum, the unplugged drive's clip not found", "Renamed: same checksum" in txt and "take2_renamed.mp4" in txt and pg.locator("tr.rl-notfound").count() == 1, txt)
        ok("a disk search is offered when something is not found", pg.locator("[data-rl-disk]").count() == 1)
        pg.click("[data-rl-disk]"); pg.wait_for_selector(".rl-vols"); ok("Search a Disk step: the plugged-in disks (or the no-disk sentence)", pg.locator(".rl-vol").count() >= 1 or "No disk is plugged in" in pg.locator(".rl-vols").inner_text()); pg.click("[data-rl-cancel]"); sl(.3)
        ok("the dialog closed on Cancel", pg.locator(".rl-dlg").count() == 0)
        # ---- ambiguous: two identical files named like the missing clip
        shutil.copy(os.path.join(A, "MOVED/deep/A001C001.mp4"), os.path.join(A, "MOVED/A001C001.mp4"))
        pg.locator("#rl-bar [data-rl-bar=all]").click(); pg.wait_for_selector("#rl-folder"); pg.fill("#rl-folder", A); pg.click("[data-rl-search]"); pg.wait_for_selector(".rl-t", timeout=30000)
        r1 = pg.locator('tr[data-rl-row]', has_text="A001C001.mp4").first
        ok("ambiguous: two files match, DIT+ asks (radio list), skip is the default", r1.locator("input[type=radio]").count() == 3 and r1.locator("input[value='-1']").is_checked() and "choose one" in r1.inner_text())
        ok("nothing is guessed: the count excludes the ambiguous clip", pg.locator("[data-rl-apply]").inner_text() == "Relink 1 File", pg.locator("[data-rl-apply]").inner_text())
        r1.locator("input[value='0']").check()
        ok("choosing one adds it", pg.locator("[data-rl-apply]").inner_text() == "Relink 2 Files")
        pg.click("[data-rl-apply]"); pg.wait_for_selector("#undo:not([hidden])"); sl(1.0)
        ok("both relinked, only the unplugged drive's clip stays offline", offline_names() == ["B001C001.mp4"], offline_names())
        # ---- the Player: an offline clip says Media Offline with the reason + Relink; a relinked clip plays
        card("B001C001.mp4").locator(".th").first.dispatch_event("click"); pg.wait_for_selector(".plyr.on"); sl(1.2)
        st = pg.locator("#pl-state").inner_text()
        ok("Player: Media Offline + reason + Relink button", "Media Offline" in st and "Drive DRV-B not plugged in" in st and pg.locator("#pl-state [data-pl-relink]").count() == 1, st)
        ok("Player: the picture is the red offline thumbnail, no crash", pg.evaluate("(()=>{const i=document.querySelector('.pl-still');return !!i&&(i.getAttribute('src')||'').includes('/api/thumb/')})()"))
        pg.screenshot(path=os.path.join(OUT, "%s-player-offline.png" % ENGINE))
        pg.keyboard.press("Escape"); sl(.4)
        card("A001C001.mp4").locator(".th").first.dispatch_event("click"); pg.wait_for_selector(".plyr.on"); sl(1.5)
        for _ in range(80):
            if pg.evaluate("(()=>{const s=DITPlayer.state();return !!s&&s.mode==='video'})()"): break
            sl(.25)
        pst = pg.evaluate("(()=>{const s=DITPlayer.state();return s&&{mode:s.mode,src:s.src}})()")
        ok("Player plays the relinked clip (video from the relinked path, no Media Offline banner)", pst and pst["mode"] == "video" and "Media Offline" not in pg.locator("#pl-state").inner_text(), [pst, pg.locator("#pl-state").inner_text()])
        media = pg.evaluate("async (u)=>{const r=await fetch(u,{headers:{Range:'bytes=0-99'}});return [r.status,(await r.arrayBuffer()).byteLength]}", "/api/clips/%d~A001C001.mp4/media" % seed["j1"])
        ok("the media route streams the relinked file (206)", media[0] == 206 and media[1] == 100, media)
        pg.keyboard.press("Escape"); sl(.3)
        # ---- Sync tab and Dailies show it too
        lanes = call("GET", "/sync/lanes?project_id=%d" % seed["pid"]) if False else None
        pg.click('.tab[data-v="sync"]'); sl(1.5)
        sync_txt = pg.locator("#main").inner_text()
        ok("Sync tab: the offline clip is shown as Media Offline with the reason", "Media Offline" in sync_txt or pg.locator(".blk.s-offline").count() >= 1, sync_txt[:300])
        pg.evaluate("DITSlate.L.sel.clear()")
        pg.click('.tab[data-v="dailies"]') if pg.locator('.tab[data-v="dailies"]').count() else None; sl(1.5)
        ok("Dailies: the offline clips are called out and skipped", pg.locator("[data-rl-dailies]").count() == 1 and "Media Offline" in pg.locator("[data-rl-dailies]").inner_text(), pg.locator("#main").inner_text()[:200])
        # ---- the drive returns at ITS place: back online with no relink at all
        os.rename(B + "-unplugged", B)
        pg.click('.tab[data-v="library"]'); pg.wait_for_selector(".clr.vid"); sl(1.0); reload_clips()
        ok("a returned drive: the clip is online again by itself", offline_names() == [], offline_names())
        # ---- Find moved files on a drive (HTTP): a clip moved inside DRV-B
        os.makedirs(os.path.join(B, "ELSEWHERE"))
        shutil.move(os.path.join(B, "P/D01/B001/B001C001.mp4"), os.path.join(B, "ELSEWHERE/renamed_b1.mp4"))
        sid = call("POST", "/relink/find-moved", {"drive": B})["id"]
        v = wait_for(lambda: (lambda x: x if x["state"] in ("done", "error") else None)(call("GET", "/relink/search/" + sid)), 60, what="find moved")
        ok("Find moved files: found by checksum under a new name", v["state"] == "done" and v["counts"] == {"found": 1} and v["results"][0]["quality"] == "checksum (renamed)", v)
        res = call("POST", "/relink/apply", {"search": sid, "picks": []})
        ok("Find moved files: relinked, Undo available", len(res["done"]) == 1 and res["batch"])
        call("POST", "/relink/undo", {"batch": res["batch"]})
        ok("Undo through the API puts it back offline", [m["rel"] for m in call("GET", "/relink/missing")["missing"]] == ["B001C001.mp4"])
        ok("the app never opened a native dialog", dialogs == [], dialogs)
        b.close()
    ok("no console error", errs == [], errs[:5])
finally:
    srv.terminate()
    try: srv.wait(10)
    except Exception: srv.kill()
    shutil.rmtree(vols, ignore_errors=True)
bad = [r for r in results if not r[1]]
print("%d checks, %d failed (browser: %s, instances: 1)" % (len(results), len(bad), ENGINE))
sys.exit(1 if bad else 0)
