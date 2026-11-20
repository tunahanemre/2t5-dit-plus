"""PROOF VIDEO from a REAL sync: the REAL sync-only DIT+ service (headless, DIT_NO_GUI_OPEN=1) on synthetic demo footage (tests/proof_real_media.py: cameras A and B, two recorders, one voice nobody recorded),
the real page, ONE headless Playwright Chromium (record_video). Nothing in the payload is faked; only the Go shell (window.__spShell) is a stand-in, and a Finder drop is played as the page's own events
(sync:dragover / sync:drop) followed by the REAL POST /api/sp/add the shell would make (target auto, after_track = the hovered track).
Story: cameras added with "Let Sync reorder clips" off (every clip red, not synced) -> double-click the track names to call them A cam / B cam -> the sound folder is added -> Sync options on -> press Sync (the service's own sentence)
-> a two-camera folder (DAY1) is dragged over the lanes: ghost rows "DAY1 A cam" / "DAY1 B cam" under the hovered track -> dropped: the two tracks appear under it. Then one still after the sync.
usage: DIT_VENDOR_FFMPEG=<vendor/ffmpeg> ~/.pyenv/versions/3.10.12/bin/python3 -I tests/proof_real_sync.py [OUTDIR]"""
import json, os, subprocess, sys, tempfile, time, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from spenv import INIT_COMMON
from spmock import SHELL_JS

SB = __import__("tempfile").gettempdir() + "/dit-sandbox"
WT = os.path.dirname(HERE)
OUT = sys.argv[1] if len(sys.argv) > 1 else SB + "/dit-sync-visual-proof"
os.makedirs(OUT, exist_ok=True)
PORT = int(os.environ.get("SP_PORT", 2828)); assert 2820 <= PORT <= 2829
PY = SB + "/dit-server/av-venv/bin/python"
MEDIA = SB + "/_tmp/sp-real-media/proof2"; DAY1 = MEDIA + "-day1/DAY1"
if not os.path.isdir(DAY1):
    subprocess.run(["/bin/rm", "-rf", MEDIA], check=False)
    subprocess.run([PY, os.path.join(HERE, "proof_real_media.py"), MEDIA], check=True, env=dict(os.environ, PYTHONPATH=WT, DIT_VENDOR_FFMPEG=WT + "/vendor/ffmpeg"))
root = tempfile.mkdtemp(prefix="sprealv-", dir=SB + "/_tmp/dit-server"); data = os.path.join(root, "2T5 SYNC+")
env = dict(os.environ, HOME=root, DIT_SYNC_ONLY="1", DIT_DATA=data, DIT_STATE_DIR=os.path.join(data, "state"), DIT_DB_PATH=os.path.join(data, "sync-plus.db"), DIT_STANDALONE_DIR=data, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0",
           DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1", DIT_PARENT_PID=str(os.getpid()), DIT_RESERVE_GB="0", DIT_VENDOR_FFMPEG=WT + "/vendor/ffmpeg")
os.makedirs(data, exist_ok=True)
srv = subprocess.Popen([PY, os.path.join(WT, "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
TOKEN = None
CURSOR = """(() => { const mk = () => { const c = document.createElement('div'); c.style.cssText = 'position:fixed;left:-30px;top:-30px;width:16px;height:16px;border:2px solid var(--accent);background:color-mix(in srgb,var(--accent) 35%,transparent);z-index:99999;pointer-events:none;transform:translate(-8px,-8px)'; document.documentElement.append(c);
  addEventListener('mousemove', (e) => { c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; }, true); }; if (document.documentElement) mk(); else addEventListener('DOMContentLoaded', mk); })();"""


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json", "X-DIT-Standalone": TOKEN or ""})
    return json.loads(urllib.request.urlopen(r, timeout=60).read().decode())


def add(sid, paths, **kw):
    b = call("POST", "/sp/add", dict({"session": sid, "paths": paths, "target": "auto"}, **kw))
    for _ in range(240):
        bd = call("GET", "/sp/batch/" + str(b["batch"]))
        if bd.get("finished"): return bd
        time.sleep(0.4)


pw = browser = None
try:
    t0 = time.time()
    while time.time() - t0 < 90:
        if srv.poll() is not None: raise RuntimeError("service exited: see %s/srv.log" % root)
        try:
            h = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=3).read().decode())
            if h.get("ok") and os.path.exists(os.path.join(data, "sync-plus.token")): break
        except Exception: time.sleep(0.4)
    TOKEN = open(os.path.join(data, "sync-plus.token")).read().strip()
    sid = call("POST", "/sp/sessions", {"name": "Demo day"})["id"]
    for k in ("video", "sound"): call("POST", "/sp/track", {"session": sid, "action": "sync_option", "option": "sync_reorders", "kind": k, "value": False})
    print("cameras:", add(sid, [MEDIA + "/CARD_A", MEDIA + "/CARD_B"]).get("message"))
    for _ in range(40):
        lz = call("GET", "/sp/lanes?session=%s" % sid)
        if lz["counts"].get("pending", 0) == 0: break
        time.sleep(0.5)
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start(); browser = pw.chromium.launch(headless=True)
    vdir = os.path.join(OUT, "_rec"); os.makedirs(vdir, exist_ok=True)
    ctx = browser.new_context(viewport={"width": 1280, "height": 720}, color_scheme="dark", reduced_motion="no-preference", record_video_dir=vdir, record_video_size={"width": 1280, "height": 720}, extra_http_headers={"X-DIT-Standalone": TOKEN})
    pg = ctx.new_page(); errs = []
    pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
    pg.add_init_script(INIT_COMMON % "dark" + SHELL_JS + CURSOR)
    pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".ln-tb", timeout=30000); pg.wait_for_timeout(1500)

    def emit(name, data=None): pg.evaluate("(a) => dispatchEvent(new CustomEvent('sp-event', {detail: {name: a[0], data: a[1]}}))", [name, data])

    def center(sel):
        b = pg.locator(sel).first.bounding_box(); return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2

    def click(sel, pause=250):
        x, y = center(sel); pg.mouse.move(x, y, steps=16); pg.wait_for_timeout(pause); pg.mouse.click(x, y)

    # 1. every camera clip is red (not synced); the tracks carry the card names: call them A cam and B cam
    pg.wait_for_timeout(900)
    for old, new in (("CARD_A", "A cam"), ("CARD_B", "B cam")):
        x, y = center('.ln-h[data-track="video|%s"] .ln-tn' % old); pg.mouse.move(x, y, steps=14); pg.wait_for_timeout(200)
        pg.locator('.ln-h[data-track="video|%s"] .ln-tn' % old).dblclick(); pg.wait_for_timeout(350); pg.keyboard.type(new, delay=70); pg.keyboard.press("Enter"); pg.wait_for_timeout(900)
    # 2. the sound folder is added (the shell's drop, played as the real add); the matching runs by itself
    print("sound:", add(sid, [MEDIA + "/SOUND"]).get("message")); pg.wait_for_timeout(2500)
    # 3. Sync options: Sync may reorder camera and sound clips, then press Sync
    for kind_i in (0, 1):
        click("[data-act=syncopt]"); pg.wait_for_timeout(700)
        x, y = center(".ln-mc >> nth=%d" % kind_i); pg.mouse.move(x, y, steps=8); pg.wait_for_timeout(250); pg.mouse.click(x, y); pg.wait_for_timeout(700)
    click("[data-act=sync]"); pg.wait_for_timeout(3800)
    pg.screenshot(path=os.path.join(OUT, "still-real-sync-after.png"))
    # 4. a two-camera folder dragged over the lanes: ghost rows under the hovered track, dropped
    F = {"name": "DAY1", "nVideo": 2, "nSound": 0, "devices": ["A cam", "B cam"]}
    A = pg.locator('.ln-lane.k-video').first.bounding_box(); y0 = int(A["y"] + 90)
    pg.mouse.move(640, y0, steps=6)
    for yy in range(y0, int(A["y"] + 24), -12): pg.mouse.move(700, yy); emit("sync:dragover", {"x": 700, "y": yy, "folder": F}); pg.wait_for_timeout(45)
    pg.wait_for_timeout(1500)
    pg.screenshot(path=os.path.join(OUT, "still-real-folder-ghost.png"))
    g = pg.locator(".ln-gwrap").bounding_box()
    for yy in range(int(A["y"] + 24), int(g["y"] + 24), 8): pg.mouse.move(700, yy); emit("sync:dragover", {"x": 700, "y": yy, "folder": F}); pg.wait_for_timeout(45)
    pg.wait_for_timeout(1000)
    g = pg.locator(".ln-gwrap").bounding_box(); after = pg.evaluate("SYNCPLUS.state().lanes.state().ghostAt")
    emit("sync:drop", {"dropId": "d1", "x": 700, "y": g["y"] + 20, "nVideo": 2, "nSound": 0, "nFolder": 1, "folder": F})
    print("day1:", add(sid, [DAY1], after_track=after).get("message"))                     # what the shell does with the drop: the real add, the new tracks under the hovered track
    pg.evaluate("SYNCPLUS.state().lanes.load()"); pg.wait_for_timeout(3200)
    pg.screenshot(path=os.path.join(OUT, "still-real-after-folder-drop.png"))
    pg.mouse.move(640, 650); pg.wait_for_timeout(800)
    page_video = pg.video; ctx.close(); webm = page_video.path()
    mp4 = os.path.join(OUT, "sync-plus-real-sync.mp4")
    subprocess.run([WT + "/vendor/ffmpeg/ffmpeg", "-y", "-loglevel", "error", "-i", webm, "-t", "24.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-r", "25", "-movflags", "+faststart", mp4], check=True)
    d = subprocess.run([WT + "/vendor/ffmpeg/ffmpeg", "-i", mp4], capture_output=True, text=True).stderr
    print("video:", mp4, [l.strip() for l in d.splitlines() if "Duration" in l])
    lz = call("GET", "/sp/lanes?session=%s" % sid)
    for k in ("video", "sound"):
        for t in lz["tracks"][k]: print(k, t["id"], [(c["name"], c["state"], c.get("unsynced")) for c in t["clips"]])
    print("page errors:", errs)
finally:
    if browser: browser.close()
    if pw: pw.stop()
    srv.terminate()
