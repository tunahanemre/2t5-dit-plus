"""Camera / codec data-rate library and calculator, built in (works offline; the data is versioned JSON in `data/codecs/`, travels with the app).

Library rows (one JSON file per source/maker): codec x resolution x fps x setting, with
  mbps (video), w, h, fps, bit_depth, chroma, ffprobe (codec_name aliases), profile, scales (["pixels","fps"] when the rate is proportional),
  method ("published" = the maker's own number for exactly this row), rank (1 = maker's official tool/data, 2 = maker's document, 3 = web/third party),
  evidence ("official doc" | "official tool" | "sample file" | "unverified"), verified (true only when it matches the maker's official tool/page),
  source (URL).  A row that is scaled from a published one is returned with method "estimated" and verified false.
Units: decimal (1 GB = 1000 MB), like card makers. GB/min = Mbps * 60 / 8 / 1000.
"""
from __future__ import annotations
import glob, json, math, os, re

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB_DIR = os.environ.get("DIT_CODEC_DIR") or os.path.join(HERE, "data", "codecs")
AUDIO_MBPS_PER_CH = 48000 * 24 / 1e6          # 24-bit 48 kHz PCM per channel (1.152 Mbps)
USABLE = 0.95                                  # share of a card's marketed capacity assumed usable (shown on the page, changeable)
_cache = {"mt": None, "lib": None}


def load():
    files = sorted(glob.glob(os.path.join(LIB_DIR, "*.json")))
    mt = tuple((f, os.path.getmtime(f)) for f in files)
    if _cache["mt"] == mt and _cache["lib"]:
        return _cache["lib"]
    entries, libs = [], []
    for f in files:
        try:
            d = json.load(open(f))
        except (OSError, ValueError):
            continue
        libs.append({"library": d.get("library"), "version": d.get("version"), "updated": d.get("updated"), "rows": len(d.get("entries", []))})
        for e in d.get("entries", []):
            e.setdefault("rank", 3); e.setdefault("verified", False); e.setdefault("method", "published")
            entries.append(e)
    lib = {"libraries": libs, "entries": entries, "version": "+".join("%s@%s" % (l["library"], l["version"]) for l in libs)}
    _cache.update(mt=mt, lib=lib)
    return lib


def entry(eid):
    return next((e for e in load()["entries"] if e["id"] == eid), None)


def video_mbps(setup):
    """setup: {"entry": id, optional "w","h","fps"} or {"mbps": x} for a manual number. -> (mbps, method, verified, source, note)"""
    if setup.get("mbps") is not None:
        return float(setup["mbps"]), "manual", False, None, "typed in"
    e = entry(setup.get("entry"))
    if not e:
        raise ValueError("unknown library row: %s" % setup.get("entry"))
    if not (e.get("w") and e.get("h") and e.get("fps")):          # a row without a size / rate (web rows): published as it is, never scaled
        asked = [setup.get(k) for k in ("w", "h", "fps") if setup.get(k)]
        if asked and not setup.get("allow_unscaled"):
            pass                                                   # sizes typed on top of a row that has none are ignored, the row's number stands
        return float(e["mbps"]), e["method"], bool(e["verified"]), e.get("source"), e.get("note")
    w, h, fps = int(setup.get("w") or e["w"]), int(setup.get("h") or e["h"]), float(setup.get("fps") or e["fps"])
    if (w, h, abs(fps - e["fps"]) < 0.005) == (e["w"], e["h"], True):
        return float(e["mbps"]), e["method"], bool(e["verified"]), e.get("source"), e.get("note")
    sc = e.get("scales") or []
    if not sc:
        raise ValueError("%s has a published rate only for %dx%d at %s fps" % (e["codec"], e["w"], e["h"], e["fps"]))
    f = ((w * h) / (e["w"] * e["h"]) if "pixels" in sc else 1.0) * (fps / e["fps"] if "fps" in sc else 1.0)
    return float(e["mbps"]) * f, "estimated", False, e.get("source"), "scaled from %dx%d @ %s fps by %s" % (e["w"], e["h"], e["fps"], " and ".join(sc))


def camera_rate(cam):
    v, method, verified, src, note = video_mbps(cam)
    a = float(cam.get("audio_ch") or 0) * AUDIO_MBPS_PER_CH
    tot = v + a
    return {"label": cam.get("label"), "video_mbps": round(v, 2), "audio_mbps": round(a, 3), "mbps": round(tot, 2), "MB_s": round(tot / 8, 2),
            "GB_min": round(tot * 60 / 8 / 1000, 3), "GB_hour": round(tot * 3600 / 8 / 1000, 1), "method": method, "verified": verified, "source": src, "note": note}


def plan(cameras, hours_per_day=1.0, card_gb=512, copies=2, drive_mbs=None, usable=USABLE, days=1):
    """The calculator. Headline: predicted GB per minute of recording per camera, plus the total across all cameras."""
    rows, tot_gbmin = [], 0.0
    for c in cameras:
        r = camera_rate(c)
        hrs = float(c.get("hours", hours_per_day))
        r["hours_day"] = hrs
        r["GB_day"] = round(r["GB_hour"] * hrs, 1)
        r["card_minutes"] = round(card_gb * usable / r["GB_min"], 1) if r["GB_min"] else None
        r["cards_day"] = math.ceil(r["GB_day"] / (card_gb * usable)) if r["GB_day"] else 0
        rows.append(r); tot_gbmin += r["GB_min"]
    day_gb = sum(r["GB_day"] for r in rows)
    out = {"cameras": rows, "total_GB_min": round(tot_gbmin, 3), "total_GB_hour": round(tot_gbmin * 60, 1), "total_GB_day": round(day_gb, 1),
           "total_GB_shoot": round(day_gb * days, 1), "days": days, "card_gb": card_gb, "usable": usable, "copies": copies,
           "space_needed_GB": round(day_gb * days * copies, 1), "library": load()["version"]}
    if drive_mbs:
        out["offload_minutes_day"] = round(day_gb * 1000 / float(drive_mbs) / 60, 1)
        out["drive_mbs"] = float(drive_mbs)
    out["unverified_rows"] = sum(1 for r in rows if not r["verified"])
    return out


# ---- settings check (information only, never blocks a copy) ------------------------------------------------------------------------------
def _norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def check_settings(tech, expected, label=""):
    """Compare a clip's real metadata with the expected camera settings. -> list of short sentences. Empty list = matches or nothing expected."""
    if not expected:
        return []
    out, who = [], (label + ": " if label else "")
    fps = tech.get("fps")
    if expected.get("fps") and fps and abs(float(fps) - float(expected["fps"])) > 0.01:
        out.append("%s%s fps, expected %s" % (who, ("%.3f" % float(fps)).rstrip("0").rstrip("."), ("%s" % expected["fps"])))
    if expected.get("w") and tech.get("width") and (int(tech["width"]) != int(expected["w"]) or int(tech.get("height") or 0) != int(expected.get("h") or tech.get("height") or 0)):
        out.append("%s%sx%s, expected %sx%s" % (who, tech.get("width"), tech.get("height"), expected["w"], expected.get("h") or "?"))
    if expected.get("codec") and tech.get("codec"):
        tok = lambda x: set(re.findall(r"[a-z]+|\d+", str(x or "").lower()))
        et, ct, pt = tok(expected["codec"]), tok(tech.get("codec")), tok(tech.get("profile"))
        words = {"proxy", "lt", "hq", "422", "4444", "xq", "444", "raw", "ra"}
        bad = not ct <= et or (pt and (et & words) and not pt <= et)
        if bad:
            out.append("%s%s, expected %s" % (who, ((tech.get("codec") or "") + (" " + tech["profile"] if tech.get("profile") else "")).strip(), expected["codec"]))
    if expected.get("audio_ch") is not None and tech.get("audio"):
        m = re.search(r"(\d+) ch", tech["audio"])
        if m and int(m.group(1)) != int(expected["audio_ch"]):
            out.append("%s%s audio channels, expected %s" % (who, m.group(1), expected["audio_ch"]))
    if expected.get("transfer") and tech.get("transfer"):
        want = {"hlg": "arib-std-b67", "pq": "smpte2084", "sdr": "bt709", "log": "unspecified"}.get(str(expected["transfer"]).lower(), str(expected["transfer"]).lower())
        if _norm(want) != _norm(tech["transfer"]) and not (str(expected["transfer"]).lower() == "sdr" and _norm(tech["transfer"]) in ("bt709", "iec6196621", "unspecified")):
            out.append("%scolor transfer %s, expected %s" % (who, tech["transfer"], expected["transfer"]))
    if expected.get("bit_depth") and tech.get("bit_depth") and int(tech["bit_depth"]) != int(expected["bit_depth"]):
        out.append("%s%s-bit, expected %s-bit" % (who, tech["bit_depth"], expected["bit_depth"]))
    if tech.get("vfr") and expected.get("cfr", bool(expected.get("fps"))):
        out.append("%svariable frame rate (average differs from nominal): a phone in auto-fps or Cinematic mode, or a screen recording" % who)
    if expected.get("make") and tech.get("make") and _norm(expected["make"]) not in _norm(tech["make"]):
        out.append("%smade by %s, expected %s" % (who, tech["make"], expected["make"]))
    if expected.get("timecode") is True and not tech.get("timecode"):
        out.append("%sno timecode, expected timecode" % who)
    return out


def merge_expected(*levels):
    """project -> day -> camera: later levels override earlier ones. Nothing is assumed: a frame rate is expected only when a level sets one."""
    out = {}
    for l in levels:
        if l:
            out.update({k: v for k, v in l.items() if v not in (None, "")})
    return out


def measured_rate(rows):
    """Actual GB per recorded minute from offloaded clips: rows = [{size, duration}] -> {GB_min, minutes, GB}."""
    size = sum(r["size"] or 0 for r in rows if r.get("duration"))
    sec = sum(r["duration"] or 0 for r in rows if r.get("duration"))
    return {"GB_min": round(size / 1e9 / (sec / 60), 3) if sec else None, "minutes": round(sec / 60, 2), "GB": round(size / 1e9, 2)}


# ---- the agent door: library queries used by the local API and by bin/dit-calc ---------------------------------------------------------------
def _res(s):
    m = re.match(r"^\s*(\d+)\s*[x*]\s*(\d+)\s*$", str(s or "")) if s else None
    return (int(m.group(1)), int(m.group(2))) if m else None


def cameras():
    seen = {}
    for e in load()["entries"]:
        k = (e["maker"], e.get("family") or e["codec"])
        d = seen.setdefault(k, {"maker": k[0], "family": k[1], "models": set(), "rows": 0, "verified_rows": 0})
        d["models"].update(e.get("cameras") or []); d["rows"] += 1; d["verified_rows"] += 1 if e["verified"] else 0
    return [{**d, "models": sorted(d["models"])} for d in sorted(seen.values(), key=lambda x: (x["maker"], x["family"]))]


def formats(camera=None):
    """Library rows for a camera. The name is matched case-insensitively and as part of a maker, family or camera model ("alexa 35" finds "ARRI ALEXA 35"). No camera = everything."""
    c = _norm(camera) if camera else None
    rows = load()["entries"]
    if c:
        # A name that is exactly one family ("ARRI ALEXA 35") gives that family's rows only, not the longer family that contains it ("ARRI ALEXA 35 Xtreme").
        exact = [e for e in rows if _norm(e.get("family") or e["codec"]) == c]
        rows = exact or [e for e in rows if any(c in n for n in {_norm(e["maker"]), _norm(e.get("family")), *(_norm(m) for m in (e.get("cameras") or []))} if n)]
    return [{k: e.get(k) for k in ("id", "maker", "family", "codec", "profile", "resolution", "w", "h", "fps", "setting", "bit_depth", "chroma", "mbps", "method", "rank", "evidence", "verified", "source", "note", "cameras")} for e in rows]


def suggest(camera, n=6):
    """Close camera names for a name that matched nothing: every maker / family / model that shares a word with it. Used for the 'did you mean' line."""
    words = [w for w in re.split(r"[^a-z0-9]+", str(camera or "").lower()) if len(w) > 1]
    names = set()
    for e in load()["entries"]:
        names.update(x for x in (e["maker"], e.get("family"), *(e.get("cameras") or [])) if x)
    scored = sorted(((sum(1 for w in words if w in _norm(x)), x) for x in names), key=lambda t: (-t[0], t[1]))
    return [x for s, x in scored if s][:n]


def _res_label(w, h):
    """The resolution word the library's web rows use ('2.7K 16:9') for a frame size, or None."""
    try:
        w, h = int(w), int(h)
    except (TypeError, ValueError):
        return None
    k = "1080p" if w <= 2000 else "2.7K" if w <= 2900 else "4K" if w <= 4200 else "5K" if w <= 5200 else "5.3K" if w <= 5500 else "8K" if w >= 7000 else None
    asp = "16:9" if abs(w / h - 16 / 9) < 0.08 else "4:3" if abs(w / h - 4 / 3) < 0.06 else None
    return (k, asp) if k and asp else None


def ceiling_for(camera, w, h, fps=None, codec=None):
    """The library's bitrate CEILING for a camera at a frame size (rows that carry only a resolution word, e.g. GoPro). The maker publishes one ceiling per size, the same at
    every frame rate, so a rate the library does not list (50 fps) still has the ceiling of its size. -> {mbps, GB_min, family, resolution, fps_listed, fps_exact, source, method} or None."""
    rl = _res_label(w, h)
    if not rl or not camera:
        return None
    rows = []
    for e in formats(camera):
        if e.get("w") or not e.get("resolution"):
            continue                                                     # rows with real sizes are the scaled ones, handled by rate()
        if e["resolution"].split()[:2] != [rl[0], rl[1]]:
            continue
        cd = _norm(e.get("codec"))
        if codec and not (("264" in cd and "264" in _norm(codec)) or (("265" in cd or "hevc" in cd) and ("265" in _norm(codec) or "hevc" in _norm(codec)))):
            continue
        rows.append(e)
    if not rows:
        return None
    exact = [e for e in rows if fps and e.get("fps") and abs(float(fps) - e["fps"]) < 0.005]
    pick = (exact or sorted(rows, key=lambda e: (abs(float(fps or 0) - (e.get("fps") or 0)), e["rank"])))[0]
    listed = sorted({e["fps"] for e in rows if e.get("fps")})
    mb = float(pick["mbps"])
    return {"mbps": mb, "GB_min": round(mb * 60 / 8 / 1000, 4), "family": pick.get("family"), "resolution": pick["resolution"], "fps_listed": listed, "fps_exact": bool(exact),
            "source": pick.get("source"), "method": pick.get("method"), "ceiling": "ceiling" in str(pick.get("note", "")).lower()}


def rate(camera=None, codec=None, res=None, fps=None, setting=None, audio_ch=0):
    """One setup -> Mbps, MB/s, GB per recorded minute and hour, source, rank. Prefers the maker's own published row; scales only where the row allows it."""
    def pool(partial):
        c = _norm(camera) if camera else None
        def hit(e):
            names = {_norm(e["maker"]), _norm(e.get("family")), *(_norm(m) for m in (e.get("cameras") or []))}
            return not c or (any(c in n for n in names if n) if partial else c in names)
        return [e for e in load()["entries"] if hit(e) and (not codec or _norm(codec) in _norm(e["codec"])) and (not setting or _norm(setting) in _norm(e.get("profile") or e["codec"]))]
    rows = pool(False) or pool(True)               # the full name first; then the same partial match `formats` accepts ("fx6" finds "Sony FX6")
    if not rows:
        near = suggest(camera) if camera else []
        raise ValueError("no library row for camera=%r codec=%r setting=%r%s" % (camera, codec, setting, ("; did you mean: " + ", ".join(near)) if near else ""))
    wh = _res(res)
    want_fps = float(fps) if fps else None

    def exact(e):
        return (not wh or wh == (e["w"], e["h"])) and (not want_fps or (e.get("fps") is not None and abs(want_fps - e["fps"]) < 0.005))
    pick = next((e for e in sorted(rows, key=lambda e: (e["rank"], not e["verified"])) if exact(e)), None) or next((e for e in sorted(rows, key=lambda e: e["rank"]) if e.get("scales")), None)
    if not pick:
        raise ValueError("the library has no row for that resolution / frame rate and the codec cannot be scaled (%s)" % ", ".join("%sx%s@%s" % (e["w"], e["h"], e["fps"]) for e in rows[:8]))
    r = camera_rate({"label": pick["codec"], "entry": pick["id"], "w": wh[0] if wh else None, "h": wh[1] if wh else None, "fps": want_fps, "audio_ch": audio_ch})
    return {**r, "id": pick["id"], "maker": pick["maker"], "codec": pick["codec"], "rank": pick["rank"], "evidence": pick["evidence"], "library": load()["version"]}
