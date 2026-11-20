"""PROOF VIDEO for records the SYNC+ lanes view on demo data (Playwright record_video, headless, ONE Chromium through the machine-wide slot), with a fake Sync result so clips visibly slide into their tracks.
Story (about 18 s): Sync options (camera reorder on, sound reorder off) -> press Sync: camera clips slide to their synced spots and between tracks, one clip turns red in place, the sound clip does NOT slide (reorder off) ->
the overlap note -> a FOLDER drag: the ghost track "Add a new track: <folder>" opens under the hovered track, follows the drag to the next track, the drop on it makes a track named after the folder, its clips land.
Then one still of the settled lanes in Dark and in Light. The mock service is a page-level double (tests/spmock.py); nothing real is touched. Output: mp4 (ffmpeg of the repo, vendor/ffmpeg) + stills.
usage: ~/.pyenv/versions/3.10.12/bin/python3 -I tests/proof_sync_visual.py [OUTDIR]"""
import os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from spenv import Env, INIT_COMMON
from spmock import Service, SHELL_JS, blk

WT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[1] if len(sys.argv) > 1 else __import__("tempfile").gettempdir() + "/dit-sandbox/dit-sync-visual-proof"
os.makedirs(OUT, exist_ok=True)
T1, T2, T3 = "video|A cam", "video|B cam", "sound|Rec 1"
CURSOR = """
(() => { const mk = () => { const c = document.createElement('div'); c.id = 'vs-cur'; c.style.cssText = 'position:fixed;left:-30px;top:-30px;width:16px;height:16px;border:2px solid var(--accent);background:color-mix(in srgb,var(--accent) 35%,transparent);z-index:99999;pointer-events:none;transform:translate(-8px,-8px)'; document.documentElement.append(c);
  addEventListener('mousemove', (e) => { c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; }, true); }; if (document.documentElement) mk(); else addEventListener('DOMContentLoaded', mk); })();
"""


def demo():
    """Demo data: before the Sync the camera clips sit a little off; the fake Sync result settles them."""
    s = Service()
    s.clips = [
        blk("A001C001", "video", T1, 36000, 40, group="g1", tc="10:00:00:00"),
        blk("A001C002", "video", T1, 36062, 45, "locked", hand=True),
        blk("A001C003", "video", T1, 36128, 30, "candidates"),
        blk("B001C001", "video", T2, 36002, 40, group="g1"),
        blk("B001C002", "video", T2, 36150, 44, "candidates"),
        blk("B001C003", "video", T2, 36230, 30),
        blk("R0001.wav", "sound", T3, 36000, 100), blk("R0002.wav", "sound", T3, 36120, 60, "candidates"),
        blk("C0099", "video", None, 36300, 25, "not_synced"),
    ]
    s.groups = [{"gid": "g1", "name": "Scene 4 take 2", "members": ["1|A001C001", "1|B001C001"], "span_s": 40, "locked": False}]
    return s


def run_sync(s):
    s.c("A001C003").update(track=T2, t=36110.0, state="matched")               # A -> B, to its synced spot
    s.c("B001C002").update(track=T1, t=36090.0, state="matched")               # B -> A (it now overlaps A001C002: the note)
    s.c("B001C001").update(t=36012.0)
    s.c("A001C002").update(state="no_match", reason="weak match (best 0.31, needs 0.50)", hand=False)       # cannot be synced: red, in place
    s.c("R0002.wav").update(t=36175.0, state="matched")                        # sound: reorder is OFF, it stays where it was (only its state changes)
    return [{"key": "1|A001C003", "from_track": T1, "to_track": T2, "from_start_s": 36128.0, "to_start_s": 36110.0, "from_state": "candidates", "to_state": "matched"}]


def goto(env, svc, ctx, theme):
    pg = ctx.new_page(); pg.svc = svc; pg.errs = []
    pg.on("console", lambda m: m.type == "error" and pg.errs.append(m.text)); pg.on("pageerror", lambda e: pg.errs.append("pageerror: " + str(e)))
    pg.add_init_script(INIT_COMMON % theme + SHELL_JS + CURSOR)
    pg.route("**/api/sp/**", svc.handler)
    pg.goto("http://127.0.0.1:%d/sync-plus.html" % env.port); pg.wait_for_selector(".ln-tb", timeout=20000); pg.wait_for_timeout(500)
    return pg


def emit(pg, name, data=None): pg.evaluate("(a) => dispatchEvent(new CustomEvent('sp-event', {detail: {name: a[0], data: a[1]}}))", [name, data])


def glide(pg, x, y, steps=18): pg.mouse.move(x, y, steps=steps)


def center(pg, sel):
    b = pg.locator(sel).first.bounding_box(); return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2


env = Env(os.environ.get("SP_PORT", 2823))
n_browsers = 0
try:
    env.ctx().close(); n_browsers = env.browsers                                  # starts the ONE browser
    vdir = os.path.join(OUT, "_rec"); os.makedirs(vdir, exist_ok=True)
    ctx = env.browser.new_context(viewport={"width": 1280, "height": 720}, color_scheme="dark", reduced_motion="no-preference", record_video_dir=vdir, record_video_size={"width": 1280, "height": 720})
    svc = demo(); pg = goto(env, svc, ctx, "dark")
    svc.on_sync = lambda: run_sync(svc)
    pg.mouse.move(640, 300); pg.wait_for_timeout(1300)
    # 1. Sync options: camera reorder on, sound reorder off
    x, y = center(pg, "[data-act=syncopt]"); glide(pg, x, y); pg.wait_for_timeout(250); pg.mouse.click(x, y); pg.wait_for_timeout(900)
    x, y = center(pg, ".ln-mc >> nth=1"); glide(pg, x, y, 10); pg.wait_for_timeout(300); pg.mouse.click(x, y); pg.wait_for_timeout(1100)
    # 2. press Sync
    x, y = center(pg, "[data-act=sync]"); glide(pg, x, y); pg.wait_for_timeout(250); pg.mouse.click(x, y); pg.wait_for_timeout(2900)
    pg.screenshot(path=os.path.join(OUT, "still-after-sync-dark.png"))
    # 3. dismiss the overlap note
    nb = pg.locator("[data-notex]"); x, y = center(pg, "[data-notex]"); glide(pg, x, y, 12); pg.wait_for_timeout(250); pg.mouse.click(x, y); pg.wait_for_timeout(500)
    # 4. a folder drag: the ghost track
    F = {"name": "Cam C Roll 1", "nVideo": 3, "nSound": 0}
    A = pg.locator('[data-lane="video|A cam"]').bounding_box(); glide(pg, 700, A["y"] + 90, 8)
    for yy in range(int(A["y"] + 90), int(A["y"] + 24), -12): pg.mouse.move(700, yy); emit(pg, "sync:dragover", {"x": 700, "y": yy, "folder": F}); pg.wait_for_timeout(40)
    pg.wait_for_timeout(1100)
    Bl = pg.locator('[data-lane="video|B cam"]').bounding_box()
    for yy in range(int(A["y"] + 24), int(Bl["y"] + 30), 10): pg.mouse.move(700, yy); emit(pg, "sync:dragover", {"x": 700, "y": yy, "folder": F}); pg.wait_for_timeout(40)
    pg.wait_for_timeout(1000)
    g = pg.locator(".ln-gtrk").bounding_box()
    for yy in range(int(Bl["y"] + 30), int(g["y"] + 18), 8): pg.mouse.move(700, yy); emit(pg, "sync:dragover", {"x": 700, "y": yy, "folder": F}); pg.wait_for_timeout(40)
    pg.wait_for_timeout(1000)
    pg.screenshot(path=os.path.join(OUT, "still-folder-ghost-dark.png"))
    g = pg.locator(".ln-gtrk").bounding_box()
    emit(pg, "sync:drop", {"dropId": "d1", "x": 700, "y": g["y"] + 16, "nVideo": 3, "nSound": 0, "nFolder": 1, "folder": F})
    # the service makes the track under B cam, named after the folder, with its clips
    nt = {"id": "video|Cam C Roll 1", "kind": "video", "label": "Cam C Roll 1", "name": "Cam C Roll 1", "added": True}
    svc.tracks.insert(next(i for i, t in enumerate(svc.tracks) if t["id"] == T2) + 1, nt)
    for i, t in enumerate((36020.0, 36075.0, 36140.0)): svc.clips.append(blk("CAMC00%d" % (i + 1), "video", nt["id"], t, 40))
    pg.evaluate("SYNCPLUS.state().lanes.load()"); pg.wait_for_timeout(2600)
    pg.mouse.move(640, 640); pg.wait_for_timeout(900)
    page_video = pg.video; ctx.close()
    webm = page_video.path()
    mp4 = os.path.join(OUT, "sync-plus-visual-sync.mp4")
    ff = os.path.join(WT, "vendor", "ffmpeg", "ffmpeg")
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", webm, "-t", "19.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-r", "25", "-movflags", "+faststart", mp4], check=True)
    print("video:", mp4)
    # stills of the settled lanes in two themes (no recording)
    for theme in ("dark", "light"):
        ctx2 = env.browser.new_context(viewport={"width": 1280, "height": 720}, color_scheme=theme, reduced_motion="reduce")
        s2 = demo(); p2 = goto(env, s2, ctx2, theme); run_sync(s2); p2.evaluate("SYNCPLUS.state().lanes.load()"); p2.wait_for_timeout(500)
        p2.screenshot(path=os.path.join(OUT, "still-after-slide-%s.png" % theme)); print("still:", os.path.join(OUT, "still-after-slide-%s.png" % theme)); ctx2.close()
    print("page errors:", pg.errs)
finally:
    env.close()
    print("browser instances launched:", env.browsers)
