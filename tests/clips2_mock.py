"""Mock data for the Clips round 2 page checks (tests/ui_clips2.py): a Clips library with realistic clip names, sound files linked and not, collections,
and NLE icons - served to the page with Playwright routes until feature/ui2-api exists. Pictures are synthetic (PIL), never a real card."""
import colorsys, hashlib, io, json, re, urllib.parse
from PIL import Image, ImageDraw

TS = "2026-11-09T09:00:00.000Z"


def _sound(rate=48000, bits=24, ch=4, names=("BOOM", "LAV 1", "LAV 2", "MIX"), dur=94, tc="10:23:07:12", rec="Zoom F6"):
    return {"rate": rate, "bits": bits, "channels": ch, "track_names": list(names), "duration": dur, "tc_label": tc,
            "recorder": {"make": rec.split()[0], "model": rec.split()[1]}, "tracks": [{"ch": i + 1, "name": n, "peak_db": -6.2, "rms_db": -21.0, "lufs": -23.0, "dead": False, "clipped": False} for i, n in enumerate(names)], "chips": [], "flags": {}}


def _link(other, conf, group, method="timecode+waveform", off=0.0, drift=False):
    return {"state": "linked", "locked": False, "cands": [], "links": [{"pair": group, "group": group, "other": {"job_id": other[0], "rel": other[1], "name": other[2]}, "method": method, "confidence": conf, "offset_frames": off, "offset_samples": 0, "lane": 1, "seq": 1, "gap_s": None, "seg": [0, 90], "drift_frames": 1.4 if drift else 0.0, "drift_flag": drift, "locked": False, "notes": []}]}


NONE_V = {"state": "unmatched", "locked": False, "links": [], "cands": []}
NONE_S = {"state": "unmatched", "locked": False, "links": [], "cands": []}


def build():
    V = [  # name, cam, card, job, day, dur, audio, sound index, conf, extra
        ("DW0001C021_251020_132307_a1I7H.mxf", "Cam A", "A001", 1, 3, 94, True, 0, .95, {"flag": True, "rating": 4, "scene": "12A", "take": "3"}),
        ("DW0001C022_251020_132911_b3K9M.mxf", "Cam A", "A001", 1, 3, 71, True, 1, .91, {"rating": 3, "scene": "12A", "take": "4"}),
        ("DW0001C023_251020_133522_c5N2P.mxf", "Cam A", "A001", 1, 3, 118, True, None, 0, {"rating": 2, "scene": "12B"}),
        ("DW0001C024_251020_134107_d7Q4R.mxf", "Cam A", "A001", 1, 3, 63, False, None, 0, {"scene": "14"}),
        ("DW0001C025_251020_140233_e9S6T.mxf", "Cam A", "A001", 1, 3, 157, True, 2, .88, {"drift": True, "scene": "14", "take": "1"}),
        ("DW0002C001_251020_142005_f2U8V.mxf", "Cam B", "B001", 2, 3, 84, True, "cand", 0, {"scene": "14", "take": "2"}),
        ("A007_C042_1108AB_001.mov", "Cam B", "B001", 2, 3, 49, True, None, 0, {"rating": 5}),
        ("A007_C043_1108AB_002.mov", "Cam B", "B001", 2, 3, 52, False, None, 0, {"flag": True}),
        ("C0184.MP4", "Cam B", "B001", 2, 3, 38, True, None, 0, {"rating": 1, "scene": "15"}),
        ("DW0002C002_251020_143310_g4W1X_proxy_v02_final.mxf", "Cam B", "B001", 2, 3, 201, True, 3, .97, {"rating": 4, "scene": "15", "take": "2"}),
        ("DW0002C003_251020_144422_h6Y3Z.mxf", "Cam B", "B001", 2, 3, 77, True, None, 0, {}),
        ("DW0002C004_251020_145118_j8A5B.mxf", "Cam B", "B001", 2, 3, 66, False, None, 0, {"scene": "16"}),
    ]
    S = [("S01_T012.WAV", 1, 94, "Zoom F6"), ("S01_T013.WAV", 1, 71, "Zoom F6"), ("S01_T014.WAV", 1, 157, "Zoom F6"), ("S02_T001.WAV", 2, 201, "Zoom F6"), ("260226_0042.WAV", 2, 55, "Sound Devices MixPre")]
    snds = []
    for i, (n, job, dur, rec) in enumerate(S):
        snds.append({"job_id": job, "rel": "SOUND/" + n, "name": n, "kind": "sound", "camera": None, "card": "S0%d" % job, "codec": "PCM 24", "res": None, "fps": None, "duration": dur, "tc": "10:23:%02d:00" % (7 + i),
                     "thumb": True, "copies": {"A": "verified", "B": "verified"}, "user": {}, "slate": None, "parts": 1, "link": dict(NONE_S), "sound": _sound(dur=dur, rec=rec, names=("BOOM", "LAV 1", "LAV 2", "MIX") if i != 4 else ("MIX L", "MIX R"), ch=4 if i != 4 else 2),
                     "project_id": 1, "day": 3, "size": 4_000_000, "checksum": "x" + str(i), "take_flags": [], "sidecars": None, "circled": False, "clip_id": "%d~SOUND%%2F%s" % (job, n), "suggestion": None, "slate_read": None})
    snds[4]["sound"]["ixml"] = {"scene": "12C", "take": "2"}
    vids = []
    for i, (n, cam, card, job, day, dur, audio, si, conf, ex) in enumerate(V):
        user = {}
        for f in ("scene", "take"):
            if ex.get(f):
                user[f] = {"v": ex[f], "ts": TS, "by": 0}
        if ex.get("rating"):
            user["rating"] = {"v": ex["rating"], "ts": TS, "by": 0}
        if ex.get("flag"):
            user["flag"] = {"v": True, "ts": TS, "by": 0}
        c = {"job_id": job, "rel": "CLIPS/" + n, "name": n, "kind": "video", "camera": cam, "card": card, "codec": "XAVC-I" if n.endswith("mxf") else "ProRes 422", "res": "3840x2160" if cam == "Cam A" else "4096x2160", "fps": 25, "duration": dur,
             "tc": "10:%02d:07:12" % (20 + i), "thumb": True, "copies": {"A": "verified", "B": "verified" if i != 7 else "pending"}, "user": user, "slate": None, "parts": 1, "link": dict(NONE_V), "has_audio": audio,
             "project_id": 1, "day": day, "size": 800_000_000, "checksum": "c" + str(i), "take_flags": [], "sidecars": None, "circled": False, "clip_id": "%d~CLIPS%%2F%s" % (job, n), "suggestion": None, "slate_read": None, "sound": None}
        if isinstance(si, int):
            s = snds[si]
            c["link"] = _link((s["job_id"], s["rel"], s["name"]), conf, "g%d" % si, drift=ex.get("drift", False), off=1.0 if si else 0.0)
            s["link"] = _link((job, c["rel"], n), conf, "g%d" % si, drift=ex.get("drift", False))
        elif si == "cand":
            c["link"] = {"state": "candidates", "locked": False, "links": [], "cands": [{"other": {"job_id": 2, "rel": "SOUND/260226_0042.WAV", "name": "260226_0042.WAV"}, "score": .62, "method": "waveform"}]}
        vids.append(c)
    return vids, snds


def thumb_png(seed, wave=False, w=640, h=360):
    hsh = int(hashlib.md5(seed.encode()).hexdigest(), 16)
    im = Image.new("RGBA" if wave else "RGB", (w, h), (0, 0, 0, 0) if wave else (0, 0, 0))
    d = ImageDraw.Draw(im)
    if wave:
        import math
        a = 0.35 + (hsh % 50) / 100.0
        for x in range(0, w, 6):
            amp = (0.15 + 0.85 * abs(math.sin(x / 37.0 + (hsh % 7)) * math.sin(x / 11.0 + 1))) * a * (h * 0.46)
            d.rectangle([x, h / 2 - amp, x + 3, h / 2 + amp], fill=(53, 208, 255, 235))
        d.line([0, h / 2, w, h / 2], fill=(53, 208, 255, 120), width=1)
    else:
        hue = (hsh % 360) / 360.0
        top = tuple(int(255 * v) for v in colorsys.hsv_to_rgb(hue, .35, .55)); bot = tuple(int(255 * v) for v in colorsys.hsv_to_rgb((hue + .08) % 1, .5, .2))
        for y in range(h):
            t = y / h; d.line([0, y, w, y], fill=tuple(int(top[i] * (1 - t) + bot[i] * t) for i in range(3)))
        hz = int(h * (.55 + (hsh >> 8) % 20 / 100)); d.rectangle([0, hz, w, h], fill=tuple(int(v * .5) for v in bot))
        cx = int(w * (.25 + ((hsh >> 16) % 50) / 100)); d.ellipse([cx - 36, hz - 120, cx + 36, hz - 48], fill=(214, 190, 170)); d.rectangle([cx - 46, hz - 48, cx + 46, hz + 60], fill=tuple(int(v * 1.3) % 255 for v in top))
    b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()


class Mock:
    def __init__(self):
        self.reset()

    def reset(self):
        self.vids, self.snds = build()
        self.calls = []
        self.cols = [
            {"id": 1, "name": "Report: D03 Clips 2026-11-08", "kind": "report", "source": {"report_id": 11}, "created_at": TS},
            {"id": 2, "name": "Report: Card A001", "kind": "report", "source": {"report_id": 12}, "created_at": TS},
            {"id": 3, "name": "Report: Card B001", "kind": "report", "source": {"report_id": 13}, "created_at": TS},
            {"id": 4, "name": "Scene 12A", "kind": "smart", "source": {"filter": {"scene": "12A"}}, "created_at": TS},
            {"id": 5, "name": "Scene 14", "kind": "smart", "source": {"filter": {"scene": "14"}}, "created_at": TS},
            {"id": 6, "name": "Camera A", "kind": "smart", "source": {"filter": {"camera": "A"}}, "created_at": TS},
            {"id": 7, "name": "4 stars and up", "kind": "smart", "source": {"filter": {"rating": 4}}, "created_at": TS},
        ]
        self.deleted = {}
        self.next = 100

    def all(self):
        return self.vids + self.snds

    def find(self, job, rel):
        return next(c for c in self.all() if c["job_id"] == job and c["rel"] == rel)

    def match(self, col):
        f = (col.get("source") or {}).get("filter") or {}
        rid = (col.get("source") or {}).get("report_id")
        out = []
        for c in self.vids:
            u = lambda k: (c["user"].get(k) or {}).get("v")
            ok = True
            if rid:
                ok = {11: True, 12: c["card"] == "A001", 13: c["card"] == "B001"}.get(rid, True)
            if "scene" in f: ok = ok and str(u("scene") or "").lower() == str(f["scene"]).lower()
            if "camera" in f: ok = ok and (c["camera"] or "").endswith(f["camera"])
            if "card" in f: ok = ok and c["card"] == f["card"]
            if "day" in f: ok = ok and str(c["day"]) == str(f["day"])
            if "rating" in f: ok = ok and (u("rating") or 0) >= f["rating"]
            if "synced" in f: ok = ok and bool(c["link"]["links"]) == bool(f["synced"])
            if "label" in f: ok = ok and u("label") == f["label"]
            if ok:
                out.append(c)
        return out

    def col_view(self, col):
        d = dict(col); d["count"] = len(self.match(col)); return d

    # ---- the page routes ----
    def install(self, pg, icon_dir):
        def jr(route, body, status=200):
            route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

        def lib(route):
            self.calls.append(("GET", "/library"))
            jr(route, {"clips": self.vids + self.snds, "total": len(self.vids) + len(self.snds), "offset": 0, "limit": 300, "truncated": False})

        def thumb(route):
            u = urllib.parse.unquote(route.request.url.split("/api/thumb/")[1])
            route.fulfill(status=200, content_type="image/png", body=thumb_png(u, wave=u.split("/")[1].startswith("SOUND") if "/" in u else False))

        def fields(route):
            b = json.loads(route.request.post_data or "{}"); self.calls.append(("POST", "/clip/fields", b))
            c = self.find(b["job_id"], b["rel"])
            for k, v in b["fields"].items():
                if v in ("", None, False, 0) and k != "flag":
                    c["user"].pop(k, None)
                elif k == "flag" and not v:
                    c["user"].pop(k, None)
                else:
                    c["user"][k] = {"v": v, "ts": TS, "by": 0}
            jr(route, {"user": c["user"], "note": ""})

        def bulk(route):
            b = json.loads(route.request.post_data or "{}"); self.calls.append(("POST", "/clip/fields/bulk", b))
            users = []
            for x in b["clips"]:
                c = self.find(x["job_id"], x["rel"])
                for k, v in b["fields"].items():
                    if v in ("", None, 0) and k != "flag":
                        c["user"].pop(k, None)
                    elif k == "flag" and not v:
                        c["user"].pop(k, None)
                    else:
                        c["user"][k] = {"v": v, "ts": TS, "by": 0}
                users.append(c["user"])
            jr(route, {"users": users, "n": len(users), "note": ""})

        def cols(route):
            req = route.request; path = req.url.split("/api/collections", 1)[1].split("?")[0]; m = req.method
            body = json.loads(req.post_data) if req.post_data else {}
            self.calls.append((m, "/collections" + path, body))
            if path in ("", "/") and m == "GET":
                return jr(route, [self.col_view(c) for c in self.cols])
            if path in ("", "/") and m == "POST":
                self.next += 1; col = {"id": self.next, "name": body["name"], "kind": "smart", "source": {"filter": body["filter"]}, "created_at": TS}; self.cols.append(col); return jr(route, self.col_view(col))
            if path == "/per":
                by = body["by"]; made = []
                key = {"scene": lambda c: (c["user"].get("scene") or {}).get("v"), "camera": lambda c: (c["camera"] or "").split()[-1], "day": lambda c: c["day"], "card": lambda c: c["card"]}[by]
                for v in sorted({key(c) for c in self.vids if key(c)}, key=str):
                    f = {by: v}
                    if any((x.get("source") or {}).get("filter") == f for x in self.cols):
                        continue
                    self.next += 1; nc = {"id": self.next, "name": "%s %s" % (by.capitalize(), v), "kind": "smart", "source": {"filter": f}, "created_at": TS}; self.cols.append(nc); made.append(self.col_view(nc))
                return jr(route, {"created": made, "skipped": 0})
            mm = re.match(r"/([^/]+)/(clips|delete|restore)$", path)
            if mm:
                cid, act = mm.groups(); cid = int(cid); col = next((c for c in self.cols if c["id"] == cid), None)
                if act == "clips":
                    qs = urllib.parse.parse_qs(urllib.parse.urlparse(req.url).query); q = (qs.get("q") or [""])[0].lower(); sel = [c for c in self.match(col) if all(t in json.dumps([c["name"], c["camera"], c["card"], c["user"]]).lower() for t in q.split())]; return jr(route, {"collection": self.col_view(col), "clips": sel, "total": len(sel), "offset": 0, "limit": 300})
                if act == "delete":
                    self.cols.remove(col); self.deleted[cid] = col; return jr(route, {"ok": True, "undo": "/api/collections/%d/restore" % cid})
                if act == "restore":
                    self.cols.append(self.deleted.pop(cid)); return jr(route, {"ok": True})
            jr(route, {"error": "x"}, 404)

        def nle(route):
            jr(route, {"resolve": "/__mock/ic-resolve.png", "premiere": "/__mock/ic-premiere.png", "avid": None, "fcp": None})

        def icon(route):
            n = route.request.url.rsplit("/", 1)[1]
            route.fulfill(status=200, content_type="image/png", body=open(icon_dir + "/" + n, "rb").read())

        def tg(route):
            jr(route, {"targets": [], "options": [], "aaf": False})
        def audio(route):
            import wave
            b = io.BytesIO(); w = wave.open(b, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000); w.writeframes(b"\x00\x00" * 8000 * 3); w.close()
            route.fulfill(status=200, content_type="audio/wav", body=b.getvalue())
        def pair(route):
            b = json.loads(route.request.post_data or "{}"); self.calls.append(("POST", "/sync/pair", b))
            v = self.find(b["vjob"], b["vrel"]); s = self.find(b["ajob"], b["arel"])
            v["link"] = _link((s["job_id"], s["rel"], s["name"]), 1.0, "gm", method="manual"); s["link"] = _link((v["job_id"], v["rel"], v["name"]), 1.0, "gm", method="manual")
            v["link"]["locked"] = s["link"]["locked"] = True
            jr(route, {"ok": True})

        def unpair(route):
            b = json.loads(route.request.post_data or "{}"); self.calls.append(("POST", "/sync/unpair", b))
            v = self.find(b["vjob"], b["vrel"]); s = self.find(b["ajob"], b["arel"]); v["link"] = dict(NONE_V); s["link"] = dict(NONE_S)
            jr(route, {"ok": True, "links": []})
        pg.route(re.compile(r"/api/sync/pair$"), pair)
        pg.route(re.compile(r"/api/sync/unpair$"), unpair)
        pg.route(re.compile(r"/api/audio/"), audio)
        pg.route(re.compile(r"/api/library(\?|$)"), lib)
        pg.route(re.compile(r"/api/thumb/"), thumb)
        pg.route(re.compile(r"/api/clip/fields$"), fields)
        pg.route(re.compile(r"/api/clip/fields/bulk$"), bulk)
        pg.route(re.compile(r"/api/collections"), cols)
        pg.route(re.compile(r"/api/nle/icons$"), nle)
        pg.route(re.compile(r"/__mock/ic-"), icon)
        pg.route(re.compile(r"/api/export/nle/targets"), tg)
