"""2T5 SYNC+ page against the REAL sync-only service (feature/syncplus, docs/SYNCPLUS-API.md): the routes are the service's, nothing is mocked except the Go shell (window.__spShell, the folder chooser answers a temp folder). Sandbox media only
(tests/sp_real_media.py: two cameras + one recorder, synthetic), read as a read-only SOURCE; the export goes to a temp folder on the internal disk. No app is launched, PluralEyes is never run.
Checks: the real lanes payload through ui/lanes-wire.js, add / rename / hand placement / remove track with the service's own sentences and server-side Undo, the media and multicam settings, the export preview and a real export
(files on disk, MZ.TrackName on video and audio tracks, 01:00:00:00), the source media byte-identical after the run, no console error, no native dialog.
usage: DIT_VENDOR_FFMPEG=<worktree>/vendor/ffmpeg PYTHONPATH=<worktree> ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_syncplus_real.py      env SP_PORT (2820-2829, default 2827)"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from spenv import Checks, INIT_COMMON, boxes
from spmock import SHELL_JS

SB = __import__("tempfile").gettempdir() + "/dit-sandbox"
WT = os.path.dirname(HERE)
PORT = int(os.environ.get("SP_PORT", 2827)); assert 2820 <= PORT <= 2829
PY = os.environ.get("DIT_VENV_PY", SB + "/dit-server/av-venv/bin/python")
MEDIA = SB + "/_tmp/sp-real-media/set1"
C = Checks(); ok = C.ok


def listing(root):
    out = {}
    for d, _, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f); st = os.stat(p); out[p] = (st.st_size, st.st_mtime_ns)
    return out


if not os.path.isdir(MEDIA):
    subprocess.run([PY, os.path.join(HERE, "sp_real_media.py"), MEDIA], check=True, env=dict(os.environ, PYTHONPATH=WT))
before = listing(MEDIA)
root = tempfile.mkdtemp(prefix="spreal-", dir=SB + "/_tmp/dit-server"); data = os.path.join(root, "2T5 SYNC+"); out = tempfile.mkdtemp(prefix="spreal-out-")
env = dict(os.environ, HOME=root, DIT_SYNC_ONLY="1", DIT_DATA=data, DIT_STATE_DIR=os.path.join(data, "state"), DIT_DB_PATH=os.path.join(data, "sync-plus.db"), DIT_STANDALONE_DIR=data, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1", DIT_PARENT_PID=str(os.getpid()), DIT_RESERVE_GB="0")
os.makedirs(data, exist_ok=True)
srv = subprocess.Popen([PY, os.path.join(WT, "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
TOKEN = None
pw = browser = None


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json", "X-DIT-Standalone": TOKEN or ""})
    return json.loads(urllib.request.urlopen(r, timeout=60).read().decode())


try:
    t0 = time.time()
    while time.time() - t0 < 90:
        if srv.poll() is not None: raise RuntimeError("service exited: see %s/srv.log" % root)
        try:
            h = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=3).read().decode())
            if h.get("ok") and os.path.exists(os.path.join(data, "sync-plus.token")): break
        except Exception: time.sleep(0.4)
    else: raise RuntimeError("service did not start")
    TOKEN = open(os.path.join(data, "sync-plus.token")).read().strip()
    ok("service-is-sync-only", h.get("sync_only") is True and h.get("protocol") == "syncplus-1", h)
    ses = call("POST", "/sp/sessions", {"name": "Real run"}); sid = ses["id"]
    b = call("POST", "/sp/add", {"session": sid, "paths": [MEDIA], "target": "auto"})
    for _ in range(240):
        bd = call("GET", "/sp/batch/" + str(b["batch"]))
        if bd.get("finished"): break
        time.sleep(0.5)
    ok("real-add-finished", bd.get("finished") and "Added 2 video and 1 sound" in bd.get("message", ""), bd)
    for _ in range(120):                                                       # the worker matches by itself
        lz = call("GET", "/sp/lanes?session=%s" % sid)
        if lz["counts"].get("pending", 0) == 0 and lz["counts"].get("synced", 0) >= 1: break
        time.sleep(1)
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start(); browser = pw.chromium.launch(headless=True)
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme="dark", reduced_motion="reduce", extra_http_headers={"X-DIT-Standalone": TOKEN})
    pg = ctx.new_page(); errs = []; pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
    pg.on("dialog", lambda d: (errs.append("NATIVE DIALOG " + d.message), d.dismiss()))
    shell = SHELL_JS.replace("return '/sandbox/out'", "return '%s'" % out)
    pg.add_init_script(INIT_COMMON % "dark" + shell)
    pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".ln-tb", timeout=30000); pg.wait_for_timeout(1500)
    D = lambda: pg.evaluate("JSON.parse(JSON.stringify(SYNCPLUS.state().lanes.state().d))")
    d = D()
    names = [t["name"] for t in d["tracks"]]
    ok("real-lanes-drawn", len(d["tracks"]) >= 3 and len(d["clips"]) == 3, (names, len(d["clips"])))
    ok("real-track-ids-are-kind-bar-label", all(t["id"] == t["kind"] + "|" + t["label"] for t in d["tracks"]), [t["id"] for t in d["tracks"]])
    ok("real-clip-keys", all("|" in c["key"] and c["key"].split("|", 1)[1].lower().endswith((".mov", ".wav")) for c in d["clips"]), [c["key"] for c in d["clips"]])
    ok("real-blocks-on-screen", pg.locator(".blk").count() == 3 and pg.locator(".ln-lane").count() >= 3)
    ok("real-states-have-text", all(s in ("Matched", "Locked", "Check drift", "Candidates", "Not synced", "Matching", "No match") for s in [x.split("\n")[1] if "\n" in x else x for x in pg.locator(".ln-lane .blk .ln-bs").all_inner_texts()]), pg.locator(".ln-lane .blk .ln-bs").all_inner_texts())
    ok("real-media-starts-raw-dailies-none-yet", pg.locator("[data-sw=media] button[aria-checked=true]").inner_text().lower() == "raw" and "no dailies yet" in pg.locator("[data-sw=media] button").first.get_attribute("title").lower())
    ok("real-ruler-time-of-day", pg.locator(".ln-ruler .tick").count() > 2 and pg.locator(".ln-ruler .tick").first.inner_text().count(":") == 2, pg.locator(".ln-ruler .tick").first.inner_text())
    ok("real-no-console-errors-load", not errs, errs)
    F = [".ln-tb", ".ln-ruler", ".ln-sbar"]      # the frame: the No track / No match strips are gone (every clip is on a track), so there is no strip box to keep still
    a = boxes(pg, F)

    # add a track: the service's own sentence
    pg.locator("[data-act=addtrack]").click(); pg.locator(".ln-mi", has_text="Add camera track").click(); pg.wait_for_timeout(900)
    d2 = D()
    ok("real-add-camera-track", len(d2["tracks"]) == len(d["tracks"]) + 1 and any(t["added"] for t in d2["tracks"]), [t["name"] for t in d2["tracks"]])
    ok("real-add-says-something", pg.locator(".ln-st").inner_text().strip() != "", pg.locator(".ln-st").inner_text())
    new = [t for t in d2["tracks"] if t["added"]][0]
    # rename it (the names route)
    pg.evaluate("(i) => document.querySelector('[data-rv=\"' + i + '\"]').focus()", "h:" + new["id"]); pg.keyboard.press("F2"); pg.keyboard.type("Gimbal"); pg.keyboard.press("Enter"); pg.wait_for_timeout(900)
    ok("real-rename-track", "Gimbal" in [t["name"] for t in D()["tracks"]], [t["name"] for t in D()["tracks"]])
    # hand placement by drag: the B clip onto A cam
    ca = [c for c in D()["clips"] if c["name"].startswith("A001")][0]; cb = [c for c in D()["clips"] if c["name"].startswith("B001")][0]
    r = pg.locator('[data-lane="%s"]' % ca["track"]).bounding_box(); bb = pg.locator("[data-key='%s']" % cb["key"]).bounding_box()
    pg.mouse.move(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2); pg.mouse.down(); pg.mouse.move(bb["x"] + 30, bb["y"] + 30, steps=2); pg.mouse.move(1100, r["y"] + r["height"] / 2, steps=8); pg.mouse.up(); pg.wait_for_timeout(1200)
    cb2 = [c for c in D()["clips"] if c["key"] == cb["key"]][0]
    ok("real-hand-placement", cb2["track"] == ca["track"] and cb2["hand"] is True, cb2)
    ok("real-move-sentence", pg.locator(".ln-st").inner_text().startswith("Moved ") and " to " in pg.locator(".ln-st").inner_text(), pg.locator(".ln-st").inner_text())
    ok("real-undo-enabled", not pg.locator("[data-act=undo]").first.is_disabled())
    pg.locator("[data-act=undo]").first.click(); pg.wait_for_timeout(1200)
    cb3 = [c for c in D()["clips"] if c["key"] == cb["key"]][0]
    ok("real-server-undo-restores", cb3["track"] == cb["track"] and cb3["hand"] is False, cb3)
    pg.locator("[data-act=redo]").click(); pg.wait_for_timeout(1200)
    ok("real-server-redo", [c for c in D()["clips"] if c["key"] == cb["key"]][0]["track"] == ca["track"])
    # remove a track: Delete on the added track (empty)
    pg.evaluate("(i) => document.querySelector('[data-rv=\"' + i + '\"]').focus()", "h:" + new["id"]); pg.keyboard.press("Delete"); pg.wait_for_timeout(1000)
    ok("real-remove-track", new["id"] not in [t["id"] for t in D()["tracks"]], [t["id"] for t in D()["tracks"]])
    ok("real-remove-sentence", pg.locator(".ln-st").inner_text().startswith("Removed track") and "Your files are not touched." in pg.locator(".ln-st").inner_text(), pg.locator(".ln-st").inner_text())
    # settings
    pg.locator("[data-sw=mc] button[data-v=off]").click(); pg.wait_for_timeout(900)
    ok("real-multicam-off", D()["multicam"] == "off", D()["multicam"])
    pg.locator("[data-sw=mc] button[data-v=auto]").click(); pg.wait_for_timeout(900)
    # the clip drawer on the sound file: channel names from the iXML
    snd = [c for c in D()["clips"] if c["kind"] == "sound"][0]
    pg.locator("[data-key='%s']" % snd["key"]).dblclick(); pg.wait_for_timeout(600)
    ok("real-drawer-channel-names", pg.locator(".dwr [data-chn]").count() == 4 and pg.locator(".dwr [data-chn]").first.input_value() == "Boom", pg.locator(".dwr [data-chn]").evaluate_all("e => e.map(x => x.value)"))
    pg.locator(".dwr [data-chn]").first.fill("Boom pole"); pg.locator(".dwr [data-chn]").first.press("Tab"); pg.wait_for_timeout(900)
    ok("real-channel-rename-saved", [c for c in D()["clips"] if c["key"] == snd["key"]][0]["channels"][0]["name"] == "Boom pole", [c for c in D()["clips"] if c["key"] == snd["key"]][0]["channels"])
    sc = [x.lower() for x in pg.locator(".ln-chseg [data-scope]").all_inner_texts()]
    ok("real-scope-offers-file-roll-recorder", sc == ["this file", "this roll", "this recorder"], sc)
    pg.locator(".ln-chseg [data-scope=roll]").click(); pg.locator(".dwr [data-chn='1']").fill("Lav roll"); pg.locator(".dwr [data-chn='1']").press("Tab"); pg.wait_for_timeout(1200)
    ok("real-roll-scope-rename", [c for c in D()["clips"] if c["key"] == snd["key"]][0]["channels"][1]["name"] == "Lav roll" and "Channel 2 is called" in pg.locator(".ln-chmsg").inner_text(), (pg.locator(".ln-chmsg").inner_text(), [c for c in D()["clips"] if c["key"] == snd["key"]][0]["channels"]))
    pg.locator(".ln-chmsg .ln-sl").click(); pg.wait_for_timeout(1200)
    ok("real-channel-undo", [c for c in D()["clips"] if c["key"] == snd["key"]][0]["channels"][1]["name"] != "Lav roll", [c for c in D()["clips"] if c["key"] == snd["key"]][0]["channels"])
    pg.locator(".ln-chseg [data-scope=recorder]").click(); pg.locator(".dwr [data-chn='2']").fill("Lav rec"); pg.locator(".dwr [data-chn='2']").press("Tab"); pg.wait_for_timeout(1200)
    ok("real-recorder-scope-rename", [c for c in D()["clips"] if c["key"] == snd["key"]][0]["channels"][2]["name"] == "Lav rec" and not [e for e in errs if "400" in e], (pg.locator(".ln-chmsg").inner_text(), errs))
    ok("real-preview-read-only", pg.locator(".ln-pv video, .ln-pv audio, .ln-pv img").count() >= 1)
    pg.keyboard.press("Escape"); pg.wait_for_timeout(400)
    pg.locator("#theme").click(); pg.locator("[data-theme-set=light]").click(); pg.wait_for_timeout(600)
    ok("real-theme-saved-in-the-service", call("GET", "/sp/settings").get("theme") == "light", call("GET", "/sp/settings"))
    ok("real-frame-never-moved", not [k for k in a if any(abs(p - q) > .6 for p, q in zip(a[k], boxes(pg, F)[k]))], [(k, a[k], boxes(pg, F)[k]) for k in a])

    # export: preview, then a real export to a temp folder
    pg.locator("[data-act=export]").click(); pg.wait_for_timeout(1200)
    wr = pg.locator("[data-writes]").inner_text() if pg.locator("[data-writes]").count() else ""      # the Where section: "Writes: <the timeline file>" (only the timeline file, no side files)
    ok("real-preview-files", wr.startswith("Writes: ") and wr.rstrip().endswith((".xml", ".fcpxml")) and not any(x in wr for x in (".json", ".py")), wr)
    ok("real-preview-warnings-listed", pg.locator(".ex-w li").count() >= 1, pg.locator(".ex-w li").all_inner_texts())
    pg.locator("[data-browse]").first.click(); pg.wait_for_timeout(300)
    ok("real-browse-granted-folder", pg.locator("#ex-folder").input_value() == out, pg.locator("#ex-folder").input_value())
    pg.locator("[data-go]").click()
    for _ in range(90):
        if pg.locator("[data-reveal]").count() or pg.locator(".dw-body .dwr-n.bad").count(): break
        pg.wait_for_timeout(500)
    ok("real-export-result", pg.locator("[data-reveal]").count() == 1, pg.locator(".dw-body").inner_text()[:300])      # a plain export writes only the timeline file
    files = sorted(os.listdir(out)); xml = [f for f in files if f.endswith(".xml")]
    ok("real-export-files-on-disk", xml and not any(f.endswith((".json", ".py")) for f in files), files)
    if xml:
        text = open(os.path.join(out, xml[0]), encoding="utf-8").read()
        ok("real-xml-track-names-on-video-and-audio", text.count("MZ.TrackName") >= 3, text.count("MZ.TrackName"))
        ok("real-xml-start-timecode", "01:00:00:00" in text or "<string>01:00:00:00</string>" in text or "<frame>90000</frame>" in text, "no 01:00:00:00 / frame 90000")
    pg.locator("[data-reveal]").first.click(); pg.wait_for_timeout(150)
    ok("real-reveal-through-shell-with-a-written-path", any(c[0] == "Reveal" and c[1].startswith(out) for c in pg.evaluate("window.__spCalls")), pg.evaluate("window.__spCalls"))
    ok("real-result-recheck-line", "re-checked" in pg.locator(".dw-body").inner_text() or "re-check" in pg.locator(".dw-body").inner_text().lower(), pg.locator(".dw-body").inner_text()[:200])
    pg.keyboard.press("Escape"); pg.wait_for_timeout(400)

    ok("real-no-native-dialogs-no-errors", not [e for e in errs if "NATIVE" in e or "pageerror" in e], errs)
    ok("real-no-console-errors-end", not errs, errs)
    ok("real-source-media-untouched", listing(MEDIA) == before, set(listing(MEDIA).items()) ^ set(before.items()))
finally:
    n = 1 if browser else 0
    try:
        if browser: browser.close()
        if pw: pw.stop()
    finally:
        srv.terminate()
        try: srv.wait(10)
        except Exception: srv.kill()
        shutil.rmtree(out, ignore_errors=True)
    print("browser instances launched: %d" % n)
sys.exit(C.summary())
