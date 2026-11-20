"""PROOF VIDEO from a REAL sync, camera WITHOUT usable timecode: the REAL sync-only DIT+ service (headless, DIT_NO_GUI_OPEN=1) on synthetic demo footage (tests/proof_real_media_dslr.py: camera A with a good clock,
a DSLR with NO timecode and a creation time hours away, one recorder), the real page, ONE headless Playwright Chromium (record_video). Nothing in the payload is faked; only the Go shell is a stand-in.
WHAT THE REAL SERVICE DOES (found by running it, see the report): the DSLR clips are placed by their own creation time and are NOT moved by the sync; it is the RECORDER clip that is repositioned (to its first linked
picture), so the clip that slides on Sync is S001.WAV. Story: cameras added with reorder off -> tracks renamed -> sound added -> Sync options (camera + sound reorder on) -> Sync -> S001.WAV slides to the DSLR clips.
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
MEDIA = SB + "/_tmp/sp-real-media/dslr2"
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
    for k in ("video", "sound"): call("POST", "/sp/track", {"session": sid, "action": "sync_option", "option": "sync_reorders", "kind": k, "value": False})
    print("cameras:", add(sid, [MEDIA + "/CARD_A", MEDIA + "/CARD_C"]).get("message"))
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

    click("[data-act=fit]", 300); pg.wait_for_timeout(700)                          # the DSLR's creation time is hours from camera A's clock: Fit shows the whole span
    for old, new in (("CARD_A", "A cam"), ("CARD_C", "DSLR")):
        x, y = center('.ln-h[data-track="video|%s"] .ln-tn' % old); pg.mouse.move(x, y, steps=12); pg.wait_for_timeout(150)
        pg.locator('.ln-h[data-track="video|%s"] .ln-tn' % old).dblclick(); pg.wait_for_timeout(300); pg.keyboard.type(new, delay=60); pg.keyboard.press("Enter"); pg.wait_for_timeout(700)
    print("sound:", add(sid, [MEDIA + "/SOUND"]).get("message")); pg.wait_for_timeout(2200)
    pg.screenshot(path=os.path.join(OUT, "still-real-dslr-before-sync.png"))
    for kind_i in (0, 1):
        click("[data-act=syncopt]"); pg.wait_for_timeout(500)
        x, y = center(".ln-mc >> nth=%d" % kind_i); pg.mouse.move(x, y, steps=8); pg.wait_for_timeout(200); pg.mouse.click(x, y); pg.wait_for_timeout(450)
    click("[data-act=sync]"); slid = []
    for _ in range(14):
        pg.wait_for_timeout(60); slid = slid or pg.evaluate("[...document.querySelectorAll('.blk[data-key]')].filter(b => b.getAnimations().length).map(b => b.dataset.key)")
    pg.wait_for_timeout(2400)
    pg.screenshot(path=os.path.join(OUT, "still-real-dslr-after-sync.png"))
    pg.mouse.move(640, 640); pg.wait_for_timeout(700)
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
