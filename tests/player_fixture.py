"""TEST FIXTURE ONLY (never shipped): stands in for the player API (GET /api/clips/<id>/play, /frame, POST /proxy, GET /api/luts, the proxy / queue routes) until the backend branch is merged.
Media is made with ffmpeg + Pillow into a scratch folder: a procedural scene (grey patches for every false-colour band, a skin ellipse, a moving box), a VP9 webm (Playwright's bundled Chromium has no H.264;
the real proxies are H.264 mp4), a recorder WAV and a swap-red-blue .cube LUT. install(ctx, ST) answers the routes from the dict ST (ST['scenario'] picks the state)."""
import json, math, os, re, struct, subprocess, wave
from PIL import Image, ImageDraw

W, H, FPS, N = 640, 360, 25, 100
PATCHES = [(.05, "purple"), (.14, "blue"), (.41, "green"), (.56, "pink"), (.75, "grey"), (.92, "yellow"), (.995, "red")]


def scene(f, w=W, h=H):
    im = Image.new("RGB", (W, H)); d = ImageDraw.Draw(im)
    for y in range(H):                                                    # a soft backdrop, 0.22 -> 0.34
        v = int(255 * (.22 + .12 * y / H)); d.line([(0, y), (W, y)], fill=(v, v, v))
    pw = W // len(PATCHES)
    for i, (v, _) in enumerate(PATCHES):
        c = int(255 * v); d.rectangle([i * pw, H - 70, (i + 1) * pw - 2, H - 4], fill=(c, c, c))
    sk = int(255 * .56); d.ellipse([W // 2 - 60, 60, W // 2 + 60, 190], fill=(sk, int(sk * .93), int(sk * .88)))
    x = 20 + (f * 5) % (W - 120); d.rectangle([x, 30, x + 60, 70], fill=(250, 250, 250))
    d.line([(0, 200), (W, 200)], fill=(0, 0, 0), width=1)
    d.text((10, 8), "F%03d" % f, fill=(255, 255, 255))
    return im if (w, h) == (W, H) else im.resize((w, h))


def make_media(dir_):
    os.makedirs(dir_, exist_ok=True); fr = os.path.join(dir_, "frames"); os.makedirs(fr, exist_ok=True)
    out = {"video": os.path.join(dir_, "clip.webm"), "wav": os.path.join(dir_, "rec.wav"), "cube": os.path.join(dir_, "swap.cube")}
    if not os.path.exists(out["video"]):
        for f in range(N):
            scene(f).save(os.path.join(fr, "f%03d.png" % f))
        sr = 48000
        with wave.open(os.path.join(dir_, "cam.wav"), "w") as w_:
            w_.setnchannels(1); w_.setsampwidth(2); w_.setframerate(sr)
            w_.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * 440 * i / sr))) for i in range(sr * 4)))
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", os.path.join(fr, "f%03d.png"), "-i", os.path.join(dir_, "cam.wav"), "-c:v", "libvpx-vp9", "-b:v", "1M", "-g", "5", "-pix_fmt", "yuv420p", "-c:a", "libopus", "-shortest", out["video"]], check=True)
    if not os.path.exists(out["wav"]):
        sr = 48000
        with wave.open(out["wav"], "w") as w_:
            w_.setnchannels(2); w_.setsampwidth(2); w_.setframerate(sr)
            w_.writeframes(b"".join(struct.pack("<hh", int(9000 * math.sin(2 * math.pi * 880 * i / sr)), 0) for i in range(sr * 6)))
    if not os.path.exists(out["cube"]):
        n = 9; lines = ["TITLE swap", "LUT_3D_SIZE %d" % n]
        for b in range(n):
            for g in range(n):
                for r in range(n):
                    lines.append("%.6f %.6f %.6f" % (b / (n - 1), g / (n - 1), r / (n - 1)))      # R and B swapped: blue-tinted skin, an obvious change
        open(out["cube"], "w").write("\n".join(lines) + "\n")
    return out


def jpeg(f, w):
    import io
    b = io.BytesIO(); scene(f, w, int(w * H / W)).save(b, "JPEG", quality=92); return b.getvalue()


def install(ctx, ST, media):
    """ST keys: scenario (ready|building|needs_decoder|unsupported|other_mac|norec), log (camera_log text), calls (list, appended), jobs / queue (progress fixtures, see ui_player.py)."""
    calls = ST.setdefault("calls", [])
    rec = {"label": "SND_0001.wav", "kind": "recorder", "src": "/api/_fx/rec.wav", "offset_samples": 24000, "sample_rate": 48000, "channels": 2, "method": "timecode+waveform"}

    def body(route, data, ct="application/json", status=200, headers=None):
        route.fulfill(status=status, body=data if isinstance(data, (bytes, str)) else json.dumps(data), content_type=ct, headers=headers or {})

    def play(route):
        sc = ST.get("scenario", "ready")
        base = {"fps": FPS, "tc_start": "10:00:12:09", "duration_frames": N, "width": W, "height": H, "codec": "XAVC-I", "camera_log": ST.get("log"), "view_lut": "swap", "kind": "proxy",
                "audio": [{"label": "A001_C003.mov", "kind": "camera", "src": "/api/_fx/clip.webm"}] + ([] if sc == "norec" else [rec]), "chapters": ST.get("chapters", []), "decoder_note": None}
        if sc in ("ready", "norec"): base.update(status="ready", src="/api/_fx/clip.webm")
        elif sc == "building": base.update(status="building", src=None, progress=ST.get("progress", .42), codec="BRAW", kind="native")
        elif sc == "needs_decoder": base.update(status="needs_decoder", src=None, codec="REDCODE RAW", decoder_note="REDCODE RAW needs the RED decoder (REDline), which is not installed on this Mac. The frames below come from the camera's own thumbnail track.")
        elif sc == "unsupported": base.update(status="unsupported", src=None, decoder_note="This file format cannot be read by the player.")
        elif sc == "other_mac": base.update(status="other_mac", src=None, peer="the MacBook")
        calls.append(("play", sc)); body(route, base)

    def frame(route):
        q = re.search(r"[?&]f=(\d+)", route.request.url); w = re.search(r"[?&]w=(\d+)", route.request.url)
        f = int(q.group(1)) if q else 0; calls.append(("frame", f)); body(route, jpeg(f, int(w.group(1)) if w else 320), "image/jpeg")

    def fx(route):
        name = route.request.url.rsplit("/", 1)[-1]; path = {"clip.webm": media["video"], "rec.wav": media["wav"]}.get(name)
        if not path: return route.fulfill(status=404, body="no")
        data = open(path, "rb").read(); ct = "video/webm" if name.endswith("webm") else "audio/wav"; rng = route.request.headers.get("range"); tot = len(data)
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng); a = int(m.group(1) or 0); b = int(m.group(2)) if m.group(2) else tot - 1; b = min(b, tot - 1)
            return route.fulfill(status=206, body=data[a:b + 1], headers={"Content-Type": ct, "Content-Range": "bytes %d-%d/%d" % (a, b, tot), "Accept-Ranges": "bytes"})
        route.fulfill(status=200, body=data, headers={"Content-Type": ct, "Accept-Ranges": "bytes"})

    def proxy(route): calls.append(("proxy", route.request.method)); ST["scenario"] = ST.get("after_build", "building"); body(route, {"ok": True})
    ctx.route(re.compile(r".*/api/clips/[^/]+/play(\?.*)?$"), play)
    ctx.route(re.compile(r".*/api/clips/[^/]+/frame\?.*"), frame)
    ctx.route(re.compile(r".*/api/clips/[^/]+/proxy$"), proxy)
    ctx.route(re.compile(r".*/api/_fx/.*"), fx)
    ctx.route(re.compile(r".*/api/luts$"), lambda r: body(r, {"luts": [{"id": "swap", "name": "Swap R-B (test)", "url": "/api/_fxlut/swap.cube", "default_for": []}, {"id": "neutral", "name": "Neutral (test)", "url": "/api/_fxlut/swap.cube"}], "by_log": {}}))
    ctx.route(re.compile(r".*/api/_fxlut/swap\.cube$"), lambda r: body(r, open(media["cube"]).read(), "text/plain"))
