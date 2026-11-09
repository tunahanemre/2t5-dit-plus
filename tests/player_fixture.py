"""TEST FIXTURE ONLY (never shipped): stands in for the player API (GET /api/clips/<id>/play, /frame, POST /proxy, GET /api/luts, the proxy / queue routes) until the backend branch is merged.
Media is made with ffmpeg + Pillow into a scratch folder: a procedural scene (grey patches for every false-colour band, a skin ellipse, a moving box), a VP9 webm (Playwright's bundled Chromium has no H.264;
the real proxies are H.264 mp4), a recorder WAV and a contrast-warm .cube LUT. install(ctx, ST) answers the routes from the dict ST (ST['scenario'] picks the state)."""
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
    out = {"video": os.path.join(dir_, "clip.webm"), "wav": os.path.join(dir_, "rec.wav"), "cube": os.path.join(dir_, "look.cube")}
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
        n = 17; lines = ["TITLE contrast-warm", "LUT_3D_SIZE %d" % n]
        sc = lambda x: min(1.0, max(0.0, .5 + 1.55 * (x - .42)))                                     # flat log picture -> contrast, warm balance (a clearly visible, harmless look)
        for b in range(n):
            for g in range(n):
                for r in range(n):
                    lines.append("%.6f %.6f %.6f" % (min(1, sc(r / (n - 1)) * 1.05), sc(g / (n - 1)), sc(b / (n - 1)) * .92))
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
        base = {"fps": FPS, "tc_start": "10:00:12:09", "duration_frames": N, "width": W, "height": H, "codec": "XAVC-I", "camera_log": ST.get("log"), "view_lut": {"id": "look", "name": "Contrast warm (test)", "url": "/api/_fxlut/look.cube", "dim": 3}, "clip_id": "9~x", "location": "here", "on_other_mac": False, "can_build_proxy": False, "view_lut_baked": False, "kind": "proxy",
                "audio": [{"label": "A001_C003.mov", "kind": "camera", "src": "/api/_fx/clip.webm"}] + ([] if sc == "norec" else [rec]), "chapters": ST.get("chapters", []), "decoder_note": None}
        if sc in ("ready", "norec"): base.update(status="ready", src="/api/_fx/clip.webm")
        elif sc == "building": base.update(status="building", src=None, progress=ST.get("progress", .42), codec="BRAW", kind="native")
        elif sc == "needs_decoder": base.update(status="needs_decoder", src=None, codec="REDCODE RAW", decoder_note="REDCODE RAW needs the RED decoder (REDline), which is not installed on this Mac. The frames below come from the camera's own thumbnail track.", signup={"url": "https://www.red.com/downloads", "what": "RED SDK download", "asks": "a free account"})
        elif sc == "unsupported": base.update(status="unsupported", src=None, decoder_note="This file format cannot be read by the player.", can_build_proxy=True)
        elif sc == "other_mac": base.update(status="unsupported", src=None, on_other_mac=True, location="other_mac")
        base.update(ST.get("extra") or {})                              # e.g. {"needs": {...}} from the first-run check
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

    def filmstrip(route):
        """MOCK of GET /api/clip/<id>/filmstrip?n= (contract of feature/ui2-api): ST['film'] = ready|building|off; 'building' gives the first half, then ready."""
        n = int((re.search(r"[?&]n=(\d+)", route.request.url) or [0, 12])[1]); st = ST.get("film", "ready"); calls.append(("filmstrip", n, st))
        cid = route.request.url.split("/clip/")[1].split("/filmstrip")[0]; total = ST.get("extra", {}).get("duration_frames", N)
        have = range(n) if st == "ready" else range(n // 2) if st == "building" else []
        if st == "building": ST["film"] = "ready"
        body(route, {"state": st, "frames": [] if st == "off" else [{"i": i, "t": round(i / n * total / FPS, 2), "url": "/api/clips/%s/frame?f=%d&w=160" % (cid, min(N - 1, int(i / n * N)))} for i in have]})

    def proxy(route): calls.append(("proxy", route.request.method)); ST["scenario"] = ST.get("after_build", "building"); body(route, {"ok": True})
    ctx.route(re.compile(r".*/api/clips/[^/]+/play(\?.*)?$"), play)
    ctx.route(re.compile(r".*/api/clips/[^/]+/frame\?.*"), frame)
    ctx.route(re.compile(r".*/api/clips/[^/]+/proxy$"), proxy)
    if not ST.get("real_film"): ctx.route(re.compile(r".*/api/clip/[^/]+/filmstrip\?.*"), filmstrip)      # real_film: the REAL server answers (feature/ui2-api merged)
    ctx.route(re.compile(r".*/api/_fx/.*"), fx)
    ST.setdefault("queue", []); ST.setdefault("hold", False); ST.setdefault("offload", False); ST.setdefault("power", {"battery": {"has_battery": True, "pct": 80, "ac": True, "charging": True, "minutes_remaining": None}, "low_power_mode": False, "power_saver": {"on": False, "auto": True, "floor_pct": 30}, "power_saver_active": False, "active_because": ""})
    WHYS = {"decoder_missing": "The decoder for this camera format is not installed on this Mac.", "no_space": "The drive is full."}

    def qjob(i, name, state, done, total, **kw):
        """A job in the shape of docs/player-api.md (GET /api/queue)."""
        clips = [{"clip_id": "9~x%%2F%d" % n, "rel": "x/A001_C%03d.mov" % n, "state": "done" if n < done else "running" if n == done and state == "running" else "queued",
                  "verify": {"ok": True, "checks": {k: {"ok": True} for k in ("name", "fps", "tc", "reel", "frames", "audio")}} if n < done else None} for n in range(total)]
        j = {"id": i, "name": name, "kind": "dailies", "state": state, "pos": i, "preset": {"name": "Review dailies", "codec": "h264"}, "dest": {"mode": "default"}, "clips_total": total, "clips_done": done, "clips_ok": done, "clips_failed": 0,
             "bytes_out": 0, "elapsed": 0, "eta_s": None, "frames_done": done * 100, "frames_total": total * 100, "pct": round(done / total, 4), "free_bytes": None, "waiting": None, "energy": None, "current": None, "clips": clips}
        if state == "running": j.update(pct=round((done + .4) / total, 4), bytes_out=734003200, elapsed=61, eta_s=95, free_bytes=412_000_000_000, current={"rel": "x/A001_C%03d.mov" % done, "frames_done": 40, "frames_total": 100, "encode_fps": 48.3, "speed": 3.2, "pct": .4, "suspended": False})
        for c in kw.pop("failed_clips", []):
            clips[c[0]].update(state="failed", reason=WHYS.get(c[1], c[1]), verify=None); j["clips_failed"] += 1
        j.update(kw); return j

    def queue_get(route): body(route, {"jobs": ST["queue"], "hold": ST["hold"], "paused": False, "parallel": 1, "offload_running": ST["offload"], "worker": True, "power": {}})

    def proxies_post(route):
        d = json.loads(route.request.post_data or "{}"); calls.append(("proxies", d)); n = 1 + max([j["id"] for j in ST["queue"]] or [0])
        j = qjob(n, "Review dailies · 3 clips", "running" if d.get("top") else "queued", 1 if d.get("top") else 0, 3); ST["queue"].append(j); body(route, {"ok": True, "job": {"id": n}, "skipped_other_mac": []})

    def qaction(route):
        m = re.search(r"/api/queue/([^/]+?)(?:/(\w[\w-]*))?$", route.request.url); jid, act = m.group(1), m.group(2); d = json.loads(route.request.post_data or "{}"); Q = ST["queue"]
        if act is None: jid, act = "all", jid
        calls.append(("queue", jid, act, d))
        if jid == "all":
            ST["hold"] = act in ("stop-all", "pause-all")
            if act == "stop-all":
                for j in Q:
                    if j["state"] == "running": j["state"] = "stopped"; j["current"] = None
            return body(route, {"ok": True})
        j = next((x for x in Q if str(x["id"]) == jid), None)
        if act == "move":
            Q.remove(j); Q.insert(0 if d.get("to") == "top" else int(d["to"]), j)
        elif act == "pause": j["state"] = "paused"
        elif act in ("resume", "start-now"): j["state"] = "running"; j["waiting"] = None
        elif act == "stop": j["state"] = "stopped"; j["current"] = None
        elif act == "cancel": j["state"] = "cancelled"
        elif act == "retry":
            j["state"] = "queued"
            for c in j["clips"]:
                if c["state"] == "failed": c["state"] = "queued"
        body(route, {"ok": True})
    ST["qjob"] = qjob

    def power(route):
        if route.request.method == "POST":
            d = json.loads(route.request.post_data or "{}"); ps = d.get("power_saver", d); P = ST["power"]; calls.append(("power", ps))
            P["power_saver"].update({k: v for k, v in ps.items() if k in ("on", "auto", "floor_pct")}); P["power_saver_active"] = bool(P["power_saver"]["on"] or (P["power_saver"]["auto"] and not P["battery"]["ac"])); P["active_because"] = "on battery" if (not P["battery"]["ac"] and not P["power_saver"]["on"]) else ("switched on" if P["power_saver"]["on"] else "")
        body(route, ST["power"])
    ctx.route(re.compile(r".*/api/queue$"), queue_get); ctx.route(re.compile(r".*/api/queue/[^/?]+(/[\w-]+)?$"), qaction); ctx.route(re.compile(r".*/api/proxies$"), proxies_post); ctx.route(re.compile(r".*/api/power$"), power)
    PRE = lambda id_, name, **kw: dict({"id": id_, "name": name, "codec": "h264", "res": {"mode": "width", "value": 1920}, "audio": "camera", "lut": {"on": False}, "tc_track": {"mode": "source"}, "tc_burn": {"mode": "off"}, "watermark": {"on": False, "items": []}}, **kw)
    ctx.route(re.compile(r".*/api/proxy-presets$"), lambda r: (calls.append(("preset-save", json.loads(r.request.post_data or "{}"))), body(r, {"ok": True, "preset": PRE("custom-x", json.loads(r.request.post_data or "{}").get("name", "x"))}))[1] if r.request.method == "POST" else body(r, {"presets": [
        PRE("edit", "Edit proxies", codec="prores_proxy", res={"mode": "half"}, avid=False), PRE("avid", "Avid proxies", codec="dnxhr_lb", res={"mode": "half"}, avid=True, ale=True),
        PRE("dailies", "Review dailies", audio="synced", lut={"on": True, "source": "auto"}, tc_burn={"mode": "source", "x_pct": 50, "y_pct": 97, "anchor": "bc", "scale_pct": 4, "text_opacity": 80, "bg": "box", "bg_opacity": 60},
            watermark={"on": True, "items": [{"field": "clip_name", "x_pct": 50, "y_pct": 91, "anchor": "bc", "scale_pct": 4, "text_opacity": 80, "bg": "box", "bg_opacity": 60}]}),
        PRE("custom-social", "Social 1080p", res={"mode": "width", "value": 1280}, lut={"on": True, "source": "auto"})]}))
    ctx.route(re.compile(r".*/api/luts$"), lambda r: body(r, {"luts": [{"id": "look", "name": "Contrast warm (test)", "group": "Test", "dim": 3, "size": 17, "url": "/api/_fxlut/look.cube", "default_for": []}, {"id": "neutral", "name": "Neutral (test)", "group": "Test", "dim": 3, "size": 17, "url": "/api/_fxlut/look.cube"}], "by_log": {}, "gaps": {}}))
    ctx.route(re.compile(r".*/api/_fxlut/look\.cube$"), lambda r: body(r, open(media["cube"]).read(), "text/plain"))
