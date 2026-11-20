"""PROOF VIDEO from a REAL sync, camera WITHOUT usable timecode: the REAL sync-only DIT+ service (headless, DIT_NO_GUI_OPEN=1) on synthetic demo footage (tests/proof_real_media_dslr.py: camera A with a good clock,
a DSLR with NO timecode and a creation time hours away, one recorder), the real page, ONE headless Playwright Chromium (record_video). Nothing in the payload is faked; only the Go shell is a stand-in.
With the engine of cut-20261120-212717 clips without trusted timecode are placed by their best audio link (DSLR -> recorder -> TC camera): after the sync the DSLR clips sit at their true moment, hours from their own clock.
Story: cameras added with reorder off (the DSLR is hours away on its own clock, shown at Fit) -> sound added -> Sync options (camera + sound reorder on) -> Sync -> the DSLR clips and the recorder slide to the synced spot.
(The first version of this script, on the older engine, showed nothing moving: the recording was kept as ...-nothing-moves.mp4.) Clips are 40 s long: camera-to-camera sync needs about 10 s or more of shared audio.
usage: DIT_VENDOR_FFMPEG=<vendor/ffmpeg> ~/.pyenv/versions/3.10.12/bin/python3 -I tests/proof_real_sync_dslr.py [OUTDIR]"""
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
MEDIA = SB + "/_tmp/sp-real-media/dslr3"
if not os.path.isdir(MEDIA + "/CARD_C"):
    subprocess.run([PY, os.path.join(HERE, "proof_real_media_dslr.py"), MEDIA], check=True, env=dict(os.environ, PYTHONPATH=WT, DIT_VENDOR_FFMPEG=WT + "/vendor/ffmpeg"))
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


def add(sid, paths):
    b = call("POST", "/sp/add", {"session": sid, "paths": paths, "target": "auto"})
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
    sid = call("POST", "/sp/sessions", {"name": "DSLR day"})["id"]
    print("camera A:", add(sid, [MEDIA + "/CARD_A"]).get("message"))                    # the session starts with the timecode camera only; the DSLR and the recorder arrive while the page is open
    for _ in range(40):
        if call("GET", "/sp/lanes?session=%s" % sid)["counts"].get("pending", 0) == 0: break
        time.sleep(0.5)
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start(); browser = pw.chromium.launch(headless=True)
    vdir = os.path.join(OUT, "_rec2"); os.makedirs(vdir, exist_ok=True)
    ctx = browser.new_context(viewport={"width": 1280, "height": 720}, color_scheme="dark", reduced_motion="no-preference", record_video_dir=vdir, record_video_size={"width": 1280, "height": 720}, extra_http_headers={"X-DIT-Standalone": TOKEN})
    pg = ctx.new_page(); errs = []
    pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
    pg.add_init_script(INIT_COMMON % "dark" + SHELL_JS + CURSOR)
    pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".ln-tb", timeout=30000); pg.wait_for_timeout(1400)

    def center(sel):
        b = pg.locator(sel).first.bounding_box(); return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2

    def click(sel, pause=220):
        x, y = center(sel); pg.mouse.move(x, y, steps=14); pg.wait_for_timeout(pause); pg.mouse.click(x, y)

    pg.evaluate("""() => { window.__an = {}; window.__marks = []; (function tick() { document.querySelectorAll('.blk[data-key]').forEach((b) => { if (b.getAnimations().length) (window.__an[b.dataset.key] = window.__an[b.dataset.key] || []).push(Math.round(performance.now())); }); requestAnimationFrame(tick); })(); }""")
    mark = lambda n: pg.evaluate("(n) => window.__marks.push([n, Math.round(performance.now())])", n)
    pos = lambda: {c["name"]: c.get("start_s") for k in ("video", "sound") for t in call("GET", "/sp/lanes?session=%s" % sid)["tracks"][k] for c in t["clips"]}
    print("server positions, cameras only:", pos())
    pg.wait_for_timeout(700)
    mark("dslr-added"); print("DSLR:", add(sid, [MEDIA + "/CARD_C"]).get("message")); print("recorder:", add(sid, [MEDIA + "/SOUND"]).get("message"))
    print("server positions right after the adds:", pos())
    pg.wait_for_timeout(700); click("[data-act=fit]", 200); pg.wait_for_timeout(900)    # the DSLR's creation time is hours from camera A's clock: Fit shows the whole span
    pg.screenshot(path=os.path.join(OUT, "still-real-dslr-before-sync.png"))            # BEFORE: where the DSLR clips are right now
    mark("sync-pressed"); click("[data-act=sync]"); slid = []; t_click = time.time()
    while not slid and time.time() - t_click < 12:                                       # the real Sync takes a moment on the service: watch for the slide itself
        pg.wait_for_timeout(40); slid = pg.evaluate("[...document.querySelectorAll('.blk[data-key]')].filter(b => b.getAnimations().length).map(b => b.dataset.key)")
    print("slide started %.1f s after the Sync press:" % (time.time() - t_click), slid)
    pg.screenshot(path=os.path.join(OUT, "still-real-dslr-mid-slide.png"))               # taken the moment the slide is seen starting
    pg.wait_for_timeout(1900)
    pg.screenshot(path=os.path.join(OUT, "still-real-dslr-after-sync.png"))              # AFTER: every clip at its synced spot
    pg.mouse.move(640, 640); pg.wait_for_timeout(600)
    print("server positions, after Sync:", pos())
    print("marks (ms on the page clock):", pg.evaluate("window.__marks"))
    print("animation windows (first/last ms) per clip:", {k: [v[0], v[-1]] for k, v in pg.evaluate("window.__an").items()})
    page_video = pg.video; ctx.close(); webm = page_video.path()
    mp4 = os.path.join(OUT, "sync-plus-real-sync-dslr.mp4")
    subprocess.run([WT + "/vendor/ffmpeg/ffmpeg", "-y", "-loglevel", "error", "-i", webm, "-t", "19.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-r", "25", "-movflags", "+faststart", mp4], check=True)
    d = subprocess.run([WT + "/vendor/ffmpeg/ffmpeg", "-i", mp4], capture_output=True, text=True).stderr
    print("video:", mp4, [l.strip() for l in d.splitlines() if "Duration" in l]); print("sliding right after Sync:", slid)
    lz = call("GET", "/sp/lanes?session=%s" % sid)
    for k in ("video", "sound"):
        for t in lz["tracks"][k]: print(k, t["id"], [(c["name"], c["state"], c.get("start_s")) for c in t["clips"]])
    print("page errors:", errs)
finally:
    if browser: browser.close()
    if pw: pw.stop()
    srv.terminate()
