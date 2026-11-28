"""SYNC+ clip colors and the SYNC band (headless page checks on the mock service; ONE Playwright Chromium, closed at the end).
Colors: a clip no Sync run has tried is NEUTRAL GREY, tried and no match is RED, synced is GREEN; the words match ("Not synced yet" vs "No match" / "Not synced").
SYNC: one big filled button at the bottom center in its own band; no copy in the toolbar; it does not overlap the lanes; disabled with nothing to sync; busy while syncing; focus visible.
Screenshots at 1280x800 and 1920x1080 go to the folder in env SHOTS_DIR (default: the temp folder; the path is printed).
usage: ~/.pyenv/versions/3.10.12/bin/python3 -I tests/ui_syncplus_colors.py      env SP_PORT (2820-2829, default 2820)"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from spenv import Env, Checks
from spmock import Service, blk

C = Checks(); ok = C.ok
CAM, SND = "video", "sound"
A, R = "video|A cam", "sound|Rec 1"
SHOTS = os.environ.get("SHOTS_DIR") or os.path.join(os.environ.get("TMPDIR", "/tmp"), "syncplus-shots")
os.makedirs(SHOTS, exist_ok=True)


def clips_for(svc):
    svc.clips = [
        blk("A001C001", CAM, A, 36000, 40),                                                                    # synced -> green
        blk("A001C002", CAM, A, 36060, 45, "no_match", reason="weak match", attempted=True),                  # tried, failed -> red
        blk("A001C003", CAM, A, 36130, 30, "no_match", attempted=False),                                       # never tried -> grey
        blk("R0002.wav", SND, R, 36120, 60, "not_synced", attempted=False),                                    # never tried -> grey
        blk("R0003.wav", SND, R, 36200, 60, "not_synced", attempted=True),                                     # tried -> red
    ]


def cls(pg, name): return pg.evaluate("(n) => { const b = [...document.querySelectorAll('.blk')].find(x => (x.getAttribute('title') || '').startsWith(n)); return b ? b.className : null }", name)


def title(pg, name): return pg.evaluate("(n) => { const b = [...document.querySelectorAll('.blk')].find(x => (x.getAttribute('title') || '').startsWith(n)); return b ? b.getAttribute('title') : null }", name)


def rect(pg, sel): return pg.evaluate("(s) => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height, r: r.right, b: r.bottom} }", sel)


env = Env()
try:
    svc = Service(empty=True); clips_for(svc)
    svc.tracks = [{"id": A, "kind": CAM, "label": "A cam", "name": "A cam", "added": False}, {"id": R, "kind": SND, "label": "Rec 1", "name": "Rec 1", "added": False}]
    pg = env.sp(svc)
    # ---------------------------------------------------------------- colors
    ok("green: a synced clip", " green" in (cls(pg, "A001C001") or ""), cls(pg, "A001C001"))
    ok("red: tried and no match", " red" in (cls(pg, "A001C002") or "") and " grey" not in (cls(pg, "A001C002") or ""), cls(pg, "A001C002"))
    ok("grey: a picture clip never tried", " grey" in (cls(pg, "A001C003") or "") and " red" not in (cls(pg, "A001C003") or ""), cls(pg, "A001C003"))
    ok("grey: a sound clip never tried", " grey" in (cls(pg, "R0002.wav") or ""), cls(pg, "R0002.wav"))
    ok("red: a sound clip tried", " red" in (cls(pg, "R0003.wav") or ""), cls(pg, "R0003.wav"))
    ok("words: grey says Not synced yet", "Not synced yet" in (title(pg, "A001C003") or "") and "Not synced yet" in (title(pg, "R0002.wav") or ""), title(pg, "A001C003"))
    ok("words: red keeps its words", "No match" in (title(pg, "A001C002") or "") and "Not synced yet" not in (title(pg, "A001C002") or "") and "Not synced" in (title(pg, "R0003.wav") or ""), title(pg, "A001C002"))
    bg = pg.evaluate("(n) => { const b = [...document.querySelectorAll('.blk')].find(x => (x.getAttribute('title') || '').startsWith(n)); return getComputedStyle(b).backgroundColor }", "A001C003")
    rd = pg.evaluate("(n) => { const b = [...document.querySelectorAll('.blk')].find(x => (x.getAttribute('title') || '').startsWith(n)); return getComputedStyle(b).backgroundColor }", "A001C002")
    ok("grey and red are different colors", bg != rd and bg not in ("rgba(0, 0, 0, 0)", ""), (bg, rd))
    # ---------------------------------------------------------------- the SYNC band
    ok("one SYNC: none in the toolbar", pg.locator(".ln-tb [data-act=sync]").count() == 0 and pg.locator("[data-act=sync]").count() == 1)
    ok("SYNC options caret is attached", pg.locator(".ln-sync-g [data-act=syncopt]").count() == 1)
    pg.keyboard.press("Tab")
    # clicking SYNC: the mock marks every clip as tried (as the service does); the grey clips turn red
    def on_sync():
        for c in svc.clips: c["attempted"] = True
        return []
    svc.on_sync = on_sync
    pg.locator("[data-act=sync]").click(); pg.wait_for_timeout(500)
    pg.evaluate("SYNCPLUS.state().lanes.load()"); pg.wait_for_timeout(400)
    ok("after SYNC: the grey clips are red", " red" in (cls(pg, "A001C003") or "") and " red" in (cls(pg, "R0002.wav") or "") and " grey" not in (cls(pg, "A001C003") or ""), (cls(pg, "A001C003"), cls(pg, "R0002.wav")))
    ok("after SYNC: the synced clip stays green", " green" in (cls(pg, "A001C001") or ""))
    pg.close()
    # ---------------------------------------------------------------- the band at two window sizes, with screenshots
    for (w, h) in ((1280, 800), (1920, 1080)):
        svc = Service(empty=True); clips_for(svc)
        svc.tracks = [{"id": A, "kind": CAM, "label": "A cam", "name": "A cam", "added": False}, {"id": R, "kind": SND, "label": "Rec 1", "name": "Rec 1", "added": False}]
        pg = env.sp(svc, w=w, h=h)
        b, wrap, bar = rect(pg, ".ln-sync"), rect(pg, ".ln-wrap"), rect(pg, ".ln-syncbar")
        g = rect(pg, ".ln-sync-g")
        cx = (g["x"] + g["w"] / 2); vis = pg.locator(".ln-sync").is_visible()
        ok("%dx%d: SYNC is visible and big" % (w, h), vis and b["h"] >= 44 and g["w"] >= 200, (b, g))
        ok("%dx%d: SYNC is at the bottom center" % (w, h), abs(cx - w / 2) <= 4 and g["y"] > h * 0.8, (cx, g))
        ok("%dx%d: SYNC does not overlap the lanes" % (w, h), bar["y"] >= wrap["b"] - 0.5 and g["y"] >= wrap["b"] - 0.5, (bar, wrap))
        ok("%dx%d: SYNC is filled with the accent" % (w, h), pg.evaluate("(() => { const p = document.createElement('i'); p.style.background = 'var(--accent)'; document.body.append(p); const a = getComputedStyle(p).backgroundColor; p.remove(); return getComputedStyle(document.querySelector('.ln-sync')).backgroundColor === a && a !== 'rgba(0, 0, 0, 0)'; })()"))
        pg.focus(".ln-sync"); pg.wait_for_timeout(100)
        ok("%dx%d: focus ring is visible" % (w, h), pg.evaluate("getComputedStyle(document.querySelector('.ln-sync')).outlineStyle") != "none")
        ok("%dx%d: no console errors" % (w, h), not pg.errs, pg.errs[:3])
        pg.evaluate("document.activeElement.blur()")
        pg.screenshot(path=os.path.join(SHOTS, "sync-band-%dx%d.png" % (w, h)))
        pg.close()
    # ---------------------------------------------------------------- nothing to sync -> disabled
    svc = Service(empty=True); pg = env.sp(svc)
    ok("disabled when there is nothing to sync", pg.locator(".ln-sync").is_disabled(), pg.locator(".ln-sync").get_attribute("class"))
    pg.close()
    print("screenshots:", SHOTS)
finally:
    n = env.browsers
    env.close()
    print("browser instances launched:", n)
sys.exit(C.summary())
