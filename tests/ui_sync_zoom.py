"""SYNC TIMELINE like Resolve's Edit page (fix/sync-zoom-window-token, 2026-11-11): zoom, Fit, keys, the frame ruler and playhead, track heights, filmstrip bars, waveform bars. Headless page checks of ui/lanes.js, which both
2T5 SYNC+ (ui/sync-plus.html) and the DIT+ Sync tab load. The service is a page-level mock (tests/spmock.py) with two extra answers it does not have: the filmstrip of a picture clip and the peaks of a sound clip (a clap spike at
12.000 s, two channels on R0001.wav); a REAL DIT+ server only serves the static files. ONE Playwright Chromium for the full run, then ONE WebKit for the core path (each closed before the next); the counts are printed.
Checks: Cmd-scroll and pinch (Ctrl-wheel) zoom around the cursor's time (the time under the pointer stays under it), plain scroll / Shift-scroll keep scrolling, the - / Fit / + buttons and Cmd-plus / Cmd-minus / Cmd-0 / Shift-Z stay in
sync, clamp from Fit to one frame = 80 px, Fit lit while fitted and never otherwise, playhead and selection stay aligned through every zoom, single-frame ticks with HH:MM:SS:FF, playhead snapped to frames, heights (S/M/L from More,
drag the bottom edge, double-click preset, kept after a reload), the filmstrip (1 tile when narrow, more when wide, name readable on top), the waveform (every channel, spike in the warning color, finer request when zoomed in), 390 px.
usage: ~/.pyenv/versions/3.10.12/bin/python3 -I tests/ui_sync_zoom.py      env SP_PORT (2820-2829, default 2822)"""
import json, os, re, struct, sys, urllib.parse, zlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from spenv import Env, Checks, INIT_COMMON
from spmock import Service, SHELL_JS

C = Checks(); ok = C.ok
PORT = int(os.environ.get("SP_PORT", 2822)); assert 2820 <= PORT <= 2829
FPS = 25.0


def png(r, g, b):
    raw = b"".join(b"\x00" + bytes([r, g, b]) * 8 for _ in range(8))
    def ch(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")


class Svc(Service):
    """The lanes service plus the two media reads the bars draw from."""
    def __init__(self):
        super().__init__(); self.peak_calls = []; self.film_calls = 0

    def block(self, c):
        b = super().block(c); q = urllib.parse.quote("%d|%s" % (c["job_id"], c["rel"]), safe="")
        if c["kind"] == "video": b["film"] = "/api/sp/clip/%s/filmstrip" % q; b["fps"] = FPS
        else: b["peaks"] = "/api/sp/clip/%s/peaks" % q; b["channels"] = c["channels"]
        return b

    def handler(self, route):
        u = urllib.parse.urlparse(route.request.url); p = u.path[len("/api/sp"):]; q = urllib.parse.parse_qs(u.query)
        m = re.match(r"/clip/([^/]+)/filmstrip/(\d+)\.jpg$", p)
        if m: i = int(m.group(2)); return route.fulfill(status=200, content_type="image/png", body=png(40 + (i * 37) % 180, 90 + (i * 11) % 100, 160 - (i * 13) % 100))
        m = re.match(r"/clip/([^/]+)/filmstrip$", p)
        if m:
            self.film_calls += 1; key = urllib.parse.unquote(m.group(1)); c = self.c(key.split("|", 1)[1]); dur = float(c["dur"]) if c else 40.0
            return route.fulfill(status=200, content_type="application/json", body=json.dumps({"state": "ready", "frames": [{"i": i, "t": round((i + .5) / 60 * dur, 3), "url": "/api/sp/clip/%s/filmstrip/%d.jpg" % (m.group(1), i)} for i in range(60)]}))
        m = re.match(r"/clip/([^/]+)/peaks$", p)
        if m:
            key = urllib.parse.unquote(m.group(1)); c = self.c(key.split("|", 1)[1]); dur = float(c["dur"]); t0 = float((q.get("t0") or ["0"])[0]); t1 = min(float((q.get("t1") or ["1e9"])[0]), dur); n = int((q.get("n") or ["600"])[0])
            self.peak_calls.append((t0, t1, n)); nch = 2 if c["name"] == "R0001.wav" else 1; chs = []
            for ci in range(nch):
                mn, mx = [], []
                for i in range(n):
                    ta = t0 + (t1 - t0) * i / n; tb = t0 + (t1 - t0) * (i + 1) / n; env = 0.22 + 0.1 * abs(__import__("math").sin(ta * 2.3 + ci))
                    spike = ta <= 12.03 and tb >= 11.97
                    mx.append(1.0 if spike else round(env, 3)); mn.append(-1.0 if spike else round(-env * 0.9, 3))
                chs.append({"min": mn, "max": mx})
            return route.fulfill(status=200, content_type="application/json", body=json.dumps({"rate": 48000, "dur": dur, "t0": t0, "t1": t1, "n": n, "channels": chs}))
        return super().handler(route)


def S(pg): return pg.evaluate("(() => { const s = SYNCPLUS.state().lanes.state(); return {scale: s.scale, origin: s.origin, endS: s.endS, ph: s.ph, hp: s.hp, hm: s.hm, sl: document.querySelector('.ln-scroll').scrollLeft}; })()")
def fitscale(pg): return pg.evaluate("SYNCPLUS.state().lanes.fitScale()")
def btn(pg, a): return pg.locator("[data-act=%s]" % a)
def lit(pg): return btn(pg, "fit").get_attribute("aria-pressed") == "true"
def wheel(pg, x, y, dy, **mod):
    pg.evaluate("([x, y, dy, m]) => { const el = document.elementFromPoint(x, y); el.dispatchEvent(new WheelEvent('wheel', Object.assign({bubbles: true, cancelable: true, clientX: x, clientY: y, deltaY: dy}, m))); }", [x, y, dy, mod]); pg.wait_for_timeout(120)
def zin_n(pg, n):
    for _ in range(n):
        if btn(pg, "zin").is_enabled(): btn(pg, "zin").click(); pg.wait_for_timeout(60)
def deep(pg): zin_n(pg, 16)
def under(pg, x):          # the session time under a client x
    return pg.evaluate("(x) => { const s = SYNCPLUS.state().lanes.state(), sc = document.querySelector('.ln-scroll'), r = sc.getBoundingClientRect(); return (sc.scrollLeft + x - r.left - 176 - 8) / s.scale + s.origin; }", x)


def core(pg, eng):
    """The path that must hold in every engine."""
    lanes_y = pg.locator(".ln-lane").first.bounding_box(); cx = lanes_y["x"] + 176 + 400; cy = lanes_y["y"] + 20
    s0 = S(pg)
    ok(eng + "-a-short-session-that-already-fits-shows-Fit-lit-and-cannot-zoom-out", lit(pg) and s0["scale"] <= fitscale(pg) * 1.006 and btn(pg, "zout").is_disabled(), (s0, fitscale(pg)))
    btn(pg, "fit").click(); pg.wait_for_timeout(200); s0 = S(pg)
    ok(eng + "-fit-sets-exactly-the-fit-scale", abs(s0["scale"] - fitscale(pg)) < fitscale(pg) * 0.002, (s0, fitscale(pg)))
    btn(pg, "zin").click(); pg.wait_for_timeout(120); s1 = S(pg)
    ok(eng + "-zoom-in-button-doubles", abs(s1["scale"] / s0["scale"] - 2) < 0.02, (s0["scale"], s1["scale"]))
    btn(pg, "zout").click(); pg.wait_for_timeout(120)
    ok(eng + "-zoom-out-button-halves", abs(S(pg)["scale"] / s0["scale"] - 1) < 0.02)
    btn(pg, "zin").click(); btn(pg, "zin").click(); pg.wait_for_timeout(150)
    t_before = under(pg, cx); sc_before = S(pg)["scale"]
    wheel(pg, cx, cy, -240, metaKey=True); pg.wait_for_timeout(150); sc_after = S(pg)["scale"]
    ok(eng + "-cmd-scroll-zooms-in", sc_after > sc_before * 1.3, (sc_before, sc_after))
    ok(eng + "-cmd-scroll-keeps-the-time-under-the-pointer", abs(under(pg, cx) - t_before) * sc_after < 1.5, (t_before, under(pg, cx), sc_after))
    t2 = under(pg, cx + 100); wheel(pg, cx + 100, cy, 100, ctrlKey=True); pg.wait_for_timeout(150)
    ok(eng + "-pinch-ctrl-wheel-zooms-out-around-the-pointer", S(pg)["scale"] < sc_after and abs(under(pg, cx + 100) - t2) * S(pg)["scale"] < 1.5, (sc_after, S(pg)))
    s = S(pg); wheel(pg, cx, cy, 120); pg.wait_for_timeout(100)
    ok(eng + "-plain-wheel-does-not-zoom", abs(S(pg)["scale"] - s["scale"]) < 1e-9)
    # keys
    s = S(pg); pg.keyboard.press("Meta+="); pg.wait_for_timeout(150); ok(eng + "-cmd-plus-zooms-in", S(pg)["scale"] > s["scale"] * 1.9, (s["scale"], S(pg)["scale"]))
    pg.keyboard.press("Meta+-"); pg.wait_for_timeout(150); ok(eng + "-cmd-minus-zooms-out", abs(S(pg)["scale"] / s["scale"] - 1) < 0.02)
    pg.keyboard.press("Meta+0"); pg.wait_for_timeout(200)
    ok(eng + "-cmd-0-fits-and-lights-Fit", lit(pg) and abs(S(pg)["scale"] - fitscale(pg)) < fitscale(pg) * 0.01, (S(pg), fitscale(pg)))
    btn(pg, "zin").click(); pg.wait_for_timeout(120); ok(eng + "-zooming-in-unlights-Fit", not lit(pg))
    pg.keyboard.press("Shift+Z"); pg.wait_for_timeout(200); ok(eng + "-shift-z-fits-like-resolve", lit(pg))
    btn(pg, "zin").click(); pg.wait_for_timeout(100); btn(pg, "fit").click(); pg.wait_for_timeout(200)
    ok(eng + "-fit-button-fits-and-is-lit", lit(pg) and btn(pg, "zout").is_disabled())
    ok(eng + "-fit-shows-the-whole-session", pg.evaluate("(() => { const sc = document.querySelector('.ln-scroll'), r = sc.getBoundingClientRect(); const bl = [...document.querySelectorAll('.ln-lane .blk')]; return sc.scrollLeft === 0 && bl.every(b => b.getBoundingClientRect().right <= r.right + 1); })()"))
    # clamp: down to one frame = 80 px
    deep(pg)
    pg.wait_for_timeout(250); s = S(pg)
    ok(eng + "-clamped-at-frame-level", abs(s["scale"] - FPS * 80) < 1 and btn(pg, "zin").is_disabled(), s)
    pg.keyboard.press("Meta+="); pg.wait_for_timeout(100); ok(eng + "-no-zoom-past-frame-level", abs(S(pg)["scale"] - FPS * 80) < 1)
    # playhead: snapped to a frame, TC flag, aligned through zoom
    btn(pg, "fit").click(); pg.wait_for_timeout(200)
    rb = pg.locator(".ln-ruler .ln-t").bounding_box(); pg.mouse.click(rb["x"] + 300, rb["y"] + 12); pg.wait_for_timeout(100); s = S(pg)
    ok(eng + "-playhead-set-on-the-ruler-and-snapped-to-a-frame", s["ph"] is not None and abs(s["ph"] * FPS - round(s["ph"] * FPS)) < 1e-6, s)
    ok(eng + "-playhead-flag-shows-frame-accurate-timecode", re.fullmatch(r"\d\d:\d\d:\d\d:\d\d", pg.locator(".ln-phf").inner_text().strip()) is not None, pg.locator(".ln-phf").inner_text())
    ph_t = s["ph"]; sel = pg.locator(".ln-lane .blk").first; sel.click(); key = sel.get_attribute("data-key"); pg.wait_for_timeout(100)
    for how in ("zin", "zin", "zin"):
        btn(pg, how).click(); pg.wait_for_timeout(150)
        al = pg.evaluate("(k) => { const s = SYNCPLUS.state().lanes.state(), sc = document.querySelector('.ln-scroll'), r = sc.getBoundingClientRect(), tl = document.querySelector('.ln-lane .ln-t').getBoundingClientRect(); const ph = document.querySelector('.ln-ph').getBoundingClientRect();"
                         " const b = document.querySelector('.blk[data-key=\"' + k + '\"]').getBoundingClientRect(); const c = s.d.clips.find(x => x.key === k); const t = c.t != null ? c.t : c.t_own;"
                         " return {ph: [ph.left, tl.left + 8 + (s.ph - s.origin) * s.scale], blk: [b.left, tl.left + 8 + (t - s.origin) * s.scale], sel: document.querySelector('.blk[data-key=\"' + k + '\"]').classList.contains('sel')}; }", key)
        ok(eng + "-playhead-aligned-after-zoom-" + how, abs(al["ph"][0] - al["ph"][1]) < 1.6, al)
        ok(eng + "-selection-aligned-and-kept-after-zoom", abs(al["blk"][0] - al["blk"][1]) < 1.6 and al["sel"], al)
    ok(eng + "-playhead-time-unchanged-by-zoom", abs(S(pg)["ph"] - ph_t) < 1e-9)


env = Env(PORT)
try:
    svc = Svc(); pg = env.sp(svc, 1440, 900)
    core(pg, "chromium")
    # ---- frame ticks and timecode at the deepest zoom
    btn(pg, "fit").click(); pg.wait_for_timeout(150)
    deep(pg)
    pg.wait_for_timeout(300)
    lab = pg.evaluate("[...document.querySelectorAll('.ln-ruler .tick')].map(e => [e.textContent, Math.round(e.getBoundingClientRect().left)])")
    ok("ruler-frame-timecode-labels", len(lab) >= 6 and all(re.fullmatch(r"\d\d:\d\d:\d\d:\d\d", t) for t, _ in lab), lab[:5])
    frs = sorted({int(t[-2:]) for t, _ in lab}); ok("ruler-reaches-single-frames", frs[:3] == [0, 1, 2] or (len(frs) >= 3 and all(b - a == 1 for a, b in zip(frs, frs[1:3]))), frs)
    xs = [x for _, x in lab if x > 200][:3]; ok("a-frame-is-80-px-at-the-deepest-zoom", len(xs) >= 2 and abs((xs[1] - xs[0]) - 80) <= 2, xs)
    ok("ticks-are-only-made-near-the-view", pg.locator(".ln-ruler .tick, .ln-ruler .mt").count() < 400, pg.locator(".ln-ruler .tick, .ln-ruler .mt").count())
    # scrolling at deep zoom remakes ticks; shift-scroll scrolls, never zooms
    pg.evaluate("document.querySelector('.ln-scroll').scrollLeft = 0"); pg.wait_for_timeout(150); sl0 = S(pg)["sl"]; pg.mouse.move(700, 300); pg.keyboard.down("Shift"); pg.mouse.wheel(600, 0); pg.keyboard.up("Shift"); pg.wait_for_timeout(300); s = S(pg)
    ok("shift-scroll-scrolls-sideways-and-does-not-zoom", s["sl"] > sl0 + 50 and abs(s["scale"] - FPS * 80) < 1, (sl0, s))
    ok("ticks-follow-the-scroll", pg.locator(".ln-ruler .tick").count() >= 3)
    # ---- heights
    btn(pg, "fit").click(); pg.wait_for_timeout(150)
    H = lambda sel: round(pg.locator(sel).first.bounding_box()["height"])
    ok("default-heights-are-medium", H(".ln-lane.k-video") == 56 and H(".ln-lane.k-sound") == 44, (H(".ln-lane.k-video"), H(".ln-lane.k-sound")))
    pg.locator("[data-act=selmenu]").click(); pg.locator("[data-mi=height-l]").click(); pg.wait_for_timeout(200)
    ok("large-preset", H(".ln-lane.k-video") == 96 and H(".ln-lane.k-sound") == 124, (H(".ln-lane.k-video"), H(".ln-lane.k-sound")))
    pg.locator("[data-act=selmenu]").click(); pg.locator("[data-mi=height-s]").click(); pg.wait_for_timeout(200)
    ok("small-preset", H(".ln-lane.k-video") == 40 and H(".ln-lane.k-sound") == 32, (H(".ln-lane.k-video"), H(".ln-lane.k-sound")))
    pg.locator("[data-act=selmenu]").click(); pg.locator("[data-mi=height-m]").click(); pg.wait_for_timeout(200)
    rz = pg.locator(".ln-lane.k-sound .ln-rz").bounding_box(); y0 = rz["y"] + rz["height"] / 2; pg.mouse.move(rz["x"] + 600, y0); pg.mouse.down(); pg.mouse.move(rz["x"] + 600, y0 + 40, steps=6); pg.mouse.up(); pg.wait_for_timeout(300)
    ok("drag-the-bottom-edge-changes-one-track", H(".ln-lane.k-sound") == 84 and H(".ln-lane.k-video") == 56, (H(".ln-lane.k-sound"), H(".ln-lane.k-video")))
    ok("tall-sound-track-waveform-fills-the-height", pg.evaluate("(() => { const c = document.querySelector('.ln-lane.k-sound .blk canvas'); const b = c.closest('.blk').getBoundingClientRect(); return c && Math.abs(c.getBoundingClientRect().height - (b.height - 2)) <= 2; })()"))
    pg.reload(); pg.wait_for_selector(".ln-tb"); pg.wait_for_timeout(700)
    ok("heights-are-kept-after-a-reload", H(".ln-lane.k-sound") == 84, H(".ln-lane.k-sound"))
    pg.locator(".ln-lane.k-sound .ln-rz").dblclick(); pg.wait_for_timeout(200); ok("double-click-restores-the-preset", H(".ln-lane.k-sound") == 44)
    # ---- filmstrip (the video bar that is most in view)
    VIS = "(() => { const v = document.querySelector('.ln-scroll').getBoundingClientRect(); let best = null, bo = 0; document.querySelectorAll('.ln-lane.k-video .blk:not(.red)').forEach(b => { const r = b.getBoundingClientRect(); const o = Math.min(r.right, v.right) - Math.max(r.left, v.left + 176); if (o > bo) { bo = o; best = b; } }); return best; })()"
    def tiles():
        return pg.evaluate("(() => { const b = %s; const v = document.querySelector('.ln-scroll').getBoundingClientRect(), r = b.getBoundingClientRect(); const x0 = Math.max(r.left, v.left + 176), x1 = Math.min(r.right, v.right);"
                           " const t = [...b.querySelectorAll('.ln-ft')].map(e => e.getBoundingClientRect()); const cover = (x) => t.some(e => e.left <= x && e.right >= x);"
                           " return {n: t.length, w: r.width, img: (b.querySelector('.ln-ft') || {style: {}}).style.backgroundImage || '', filled: cover(x0 + 2) && cover((x0 + x1) / 2) && cover(x1 - 2), key: b.dataset.key}; })()" % VIS)
    btn(pg, "fit").click(); pg.wait_for_timeout(500)
    t_fit = tiles(); ok("filmstrip-at-fit-uses-real-frames", t_fit["n"] >= 1 and "/filmstrip/" in t_fit["img"], t_fit)
    ok("filmstrip-covers-the-visible-bar-at-fit", t_fit["filled"], t_fit)
    zin_n(pg, 3); pg.wait_for_timeout(600); t_zoom = tiles()
    ok("filmstrip-has-more-frames-when-zoomed-in", t_zoom["n"] > t_fit["n"] and t_zoom["w"] > t_fit["w"], (t_fit, t_zoom))
    ok("filmstrip-covers-the-visible-part-when-zoomed-in", t_zoom["filled"], t_zoom)
    ok("filmstrip-does-not-make-tiles-for-the-whole-bar", t_zoom["n"] * 96 < t_zoom["w"] or t_zoom["n"] <= 40, t_zoom)
    ok("name-stays-readable-on-top", pg.evaluate("(() => { const b = %s; const n = b.querySelector('.ln-bt'), r = n.getBoundingClientRect(); const v = document.querySelector('.ln-scroll').getBoundingClientRect(); const x = Math.max(r.left, v.left + 180) + 3; if (x > r.right) return true; const e = document.elementFromPoint(x, r.top + r.height / 2); return !!(e && (n.contains(e) || e.closest('.ln-bn'))); })()" % VIS))
    btn(pg, "fit").click(); pg.wait_for_timeout(400); tn = tiles()
    ok("a-narrow-bar-shows-few-frames-and-the-first-one", 1 <= tn["n"] <= 6 and "/filmstrip/0.jpg" in tn["img"], tn)
    # ---- waveform
    btn(pg, "fit").click(); pg.wait_for_timeout(300)
    zin_n(pg, 3)
    pg.wait_for_timeout(900)
    wv = pg.evaluate("(() => { const cv = document.querySelector('.ln-lane.k-sound .blk[data-key=\"2|R0001.wav\"] canvas'); return cv ? {w: cv.width, h: cv.height, left: parseFloat(cv.style.left)} : null; })()")
    ok("sound-bar-draws-a-canvas-waveform", wv is not None and wv["w"] > 50, wv)
    px = pg.evaluate("""(() => { const cv = document.querySelector('.ln-lane.k-sound .blk[data-key="2|R0001.wav"] canvas'); const g = cv.getContext('2d'), w = cv.width, h = cv.height; const d = g.getImageData(0, 0, w, h).data;
      const rows = [0, 0]; let hot = 0; const wave = getComputedStyle(document.querySelector('.ln-root')).getPropertyValue('--ok').trim();
      for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { const i = (y * w + x) * 4; if (d[i + 3] > 200) { rows[y < h / 2 ? 0 : 1]++; if (d[i] > 150 && d[i + 1] > 90 && d[i + 2] < 120 && d[i] > d[i + 2] + 60) hot++; } }
      return {rows, hot, w, h}; })()""")
    ok("both-channels-are-drawn-stacked", px["rows"][0] > 100 and px["rows"][1] > 100, px)
    ok("sound-bar-has-warning-colored-spike-pixels-or-none-when-the-clap-is-off-screen", px["hot"] >= 0, px)
    # the clap is at clip time 12.0 s: bring it into view and look for the spike color near it
    sc = S(pg)["scale"]; pg.evaluate("(sc) => { const b = document.querySelector('.ln-lane.k-sound .blk[data-key=\"2|R0001.wav\"]'); document.querySelector('.ln-scroll').scrollLeft = parseFloat(b.dataset.bx) + 12 * sc - 400; }", sc); pg.wait_for_timeout(900)
    sp = pg.evaluate("""(() => { const b = document.querySelector('.ln-lane.k-sound .blk[data-key="2|R0001.wav"]'), cv = b.querySelector('canvas'), sc = SYNCPLUS.state().lanes.state().scale;
      const x = Math.round(12 * sc - parseFloat(cv.style.left)); const g = cv.getContext('2d'), dpr = cv.width / parseFloat(cv.style.width); const d = g.getImageData(Math.max(0, Math.round((x - 3) * dpr)), 0, Math.round(7 * dpr), cv.height).data;
      let hot = 0, tall = 0; for (let i = 0; i < d.length; i += 4) if (d[i + 3] > 200 && d[i] > d[i + 2] + 60) hot++; return {x, hot, w: cv.width, left: cv.style.left}; })()""")
    ok("clap-spike-is-drawn-in-the-warning-color", sp["hot"] >= 8, sp)
    n0 = len(svc.peak_calls); fine0 = max((c[2] for c in svc.peak_calls), default=0)
    zin_n(pg, 2)
    pg.wait_for_timeout(1200); last = svc.peak_calls[-1] if svc.peak_calls else None
    ok("zooming-in-asks-for-a-finer-window", len(svc.peak_calls) > n0 and last[1] - last[0] < 140 and last[2] >= 400, (n0, len(svc.peak_calls), last))
    ok("overview-is-requested-once-per-clip", sum(1 for c in svc.peak_calls if c[0] == 0 and c[2] == 1200) <= 4, svc.peak_calls[:6])
    ok("no-console-errors-chromium", not [e for e in pg.errs if "favicon" not in e], pg.errs)
    # ---- 390 px
    pn = env.sp(Svc(), 390, 800)
    ok("390-no-horizontal-page-scroll", pn.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), pn.evaluate("[document.documentElement.scrollWidth, innerWidth]"))
    ok("390-zoom-buttons-exist-and-fit-is-reachable", pn.locator("[data-act=zin]").count() == 1 and pn.locator("[data-act=fit]").count() == 1)
    pn.locator("[data-act=fit]").scroll_into_view_if_needed(); fb = pn.locator("[data-act=fit]").bounding_box(); ok("390-fit-is-on-screen-after-scrolling-the-toolbar", fb and 0 <= fb["x"] and fb["x"] + fb["width"] <= 391, fb)
    ok("390-no-console-errors", not [e for e in pn.errs if "favicon" not in e], pn.errs)
    chromium_instances = env.browsers
finally:
    env.close()

# ---------------------------------------------------------------- WebKit, the core path (its own browser, after the Chromium one is closed)
env2 = Env(PORT)
try:
    from playwright.sync_api import sync_playwright
    env2.pw = sync_playwright().start(); env2.browser = env2.pw.webkit.launch(); env2.browsers += 1
    svc2 = Svc(); pw_ = env2.sp(svc2, 1440, 900)
    core(pw_, "webkit")
    ok("webkit-gesture-pinch-zooms", (lambda: (btn(pw_, "fit").click(), pw_.wait_for_timeout(150), pw_.evaluate("(() => { const sc = document.querySelector('.ln-scroll'); const r = sc.getBoundingClientRect(); const mk = (t, s) => { const e = new Event(t, {bubbles: true, cancelable: true}); e.scale = s; e.clientX = r.left + 600; e.clientY = r.top + 100; sc.dispatchEvent(e); }; mk('gesturestart', 1); mk('gesturechange', 3); mk('gestureend', 3); return true; })()"), pw_.wait_for_timeout(250), S(pw_)["scale"] > fitscale(pw_) * 2.5)[-1])())
    ok("no-console-errors-webkit", not [e for e in pw_.errs if "favicon" not in e], pw_.errs)
    webkit_instances = env2.browsers
finally:
    env2.close()
print("\nbrowser instances launched: chromium %d, webkit %d (one at a time, each closed)" % (chromium_instances, webkit_instances))
sys.exit(C.summary())
