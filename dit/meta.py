"""Clip metadata + thumbnails (ffprobe / ffmpeg / exiftool when present). Anything unreadable says so; it is never blank
and never fails a copy."""
from __future__ import annotations
import json, os, re, shutil, subprocess, hashlib
from . import config

BIN = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]
MEDIA_EXT = {".mov", ".mp4", ".mxf", ".avi", ".mts", ".m2ts", ".r3d", ".braw", ".arx", ".ari", ".crm", ".mkv", ".mp3", ".wav", ".aac", ".m4a",
             ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".dng", ".cr3", ".arw", ".nef", ".exr", ".dpx", ".bwf"}
STILL_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".dng", ".cr3", ".arw", ".nef", ".exr", ".dpx"}
NEEDS_TOOL = {".r3d": "RED (REDline / exiftool)", ".braw": "Blackmagic RAW SDK", ".arx": "ARRI tool", ".ari": "ARRI tool", ".crm": "Canon tool"}


def tool(name):
    for d in BIN:
        p = os.path.join(d, name)
        if os.access(p, os.X_OK):
            return p
    return shutil.which(name)


def _run(cmd, timeout=30):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else None
    except (subprocess.TimeoutExpired, OSError):
        return None


def is_media(rel):
    return os.path.splitext(rel)[1].lower() in MEDIA_EXT


def _fps(s):
    try:
        a, b = s.split("/")
        return round(float(a) / float(b), 3) if float(b) else None
    except Exception:
        return None


def _bits(v):
    try:
        if v.get("bits_per_raw_sample"):
            return int(v["bits_per_raw_sample"])
    except (TypeError, ValueError):
        pass
    pf = v.get("pix_fmt") or ""
    return 10 if "10" in pf else 12 if "12" in pf else 8 if pf else None


def _vfr(v):
    """True when the average frame rate differs from the nominal one by more than 1 %: a phone in auto-fps / Cinematic, or a screen recording."""
    a, r = _fps(v.get("avg_frame_rate") or "0/0"), _fps(v.get("r_frame_rate") or "0/0")
    return bool(a and r and abs(a - r) / r > 0.01)


def probe(path):
    ext = os.path.splitext(path)[1].lower()
    m = {"name": os.path.basename(path), "size": None, "readable": False}
    try:
        m["size"] = os.path.getsize(path)
    except OSError:
        pass
    ff = tool("ffprobe")
    data = None
    if ff and ext not in (".r3d", ".braw", ".arx", ".ari", ".crm"):
        out = _run([ff, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path])
        if out:
            try: data = json.loads(out)
            except ValueError: data = None
    if data:
        v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
        a = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
        fmt = data.get("format", {})
        tags = {**{k.lower(): v_ for k, v_ in fmt.get("tags", {}).items()}, **({k.lower(): v_ for k, v_ in (v or {}).get("tags", {}).items()} if v else {})}
        m.update(readable=True, duration=float(fmt["duration"]) if fmt.get("duration") else None, container=fmt.get("format_name"),
                 codec=(v or a or {}).get("codec_name"), width=(v or {}).get("width"), height=(v or {}).get("height"),
                 fps=_fps((v or {}).get("avg_frame_rate") or (v or {}).get("r_frame_rate") or "0/0") if v else None,
                 timecode=tags.get("timecode"), audio=("%s %s ch" % (a.get("codec_name"), a.get("channels"))) if a else None,
                 camera=tags.get("com.apple.proapps.manufacturer") or tags.get("encoder"), lens=None,
                 date=tags.get("creation_time"), reel=tags.get("reel_name"))
        # device fields for the settings checks (iPhone, GoPro, Insta360 ...): all from the ffprobe JSON already read, no extra I/O
        if v:
            m.update(profile=v.get("profile"), pix_fmt=v.get("pix_fmt"), bit_depth=_bits(v), transfer=v.get("color_transfer"), primaries=v.get("color_primaries"),
                     video_bps=int(v["bit_rate"]) if str(v.get("bit_rate") or "").isdigit() else None, vfr=_vfr(v))
        for k_out, keys in (("make", ("com.apple.quicktime.make", "make")), ("model", ("com.apple.quicktime.model", "model")), ("software", ("com.apple.quicktime.software", "software", "encoder")),
                            ("firmware", ("firmware", "com.gopro.firmware")), ("location", ("com.apple.quicktime.location.iso6709", "location"))):
            val = next((tags[k] for k in keys if tags.get(k)), None)
            if val:
                m[k_out] = val
        if m.get("fps") and m.get("duration") and m["timecode"]:
            m["tc_out"] = tc_add(m["timecode"], m["duration"], m["fps"])
        m["fps_flag"] = bool(m.get("fps") and abs(m["fps"] - float(config.DEFAULTS["fps_standard"])) > 0.01)
    ex = tool("exiftool")
    if ex and (not data or ext in NEEDS_TOOL):
        out = _run([ex, "-j", "-n", "-Make", "-Model", "-LensModel", "-SerialNumber", "-InternalSerialNumber", "-FrameRate", "-ImageWidth",
                    "-ImageHeight", "-Duration", "-CompressorID", "-TimeCode", path])
        if out:
            try:
                e = json.loads(out)[0]
                m.update(readable=True, camera=" ".join(x for x in (e.get("Make"), e.get("Model")) if x) or m.get("camera"),
                         lens=e.get("LensModel"), width=e.get("ImageWidth"), height=e.get("ImageHeight"),
                         fps=e.get("FrameRate"), duration=e.get("Duration"), codec=e.get("CompressorID") or m.get("codec"),
                         timecode=e.get("TimeCode") or m.get("timecode"), body_serial=e.get("SerialNumber") or e.get("InternalSerialNumber"))
                if m.get("fps"):
                    m["fps_flag"] = abs(float(m["fps"]) - float(config.DEFAULTS["fps_standard"])) > 0.01
            except Exception:
                pass
    if not m["readable"]:
        m["note"] = "not readable" + ((": needs " + NEEDS_TOOL[ext]) if ext in NEEDS_TOOL else " (no metadata tool understood this file)")
    return m


def tc_add(tc, seconds, fps):
    try:
        h, mi, s, f = [int(x) for x in re.split(r"[:;]", tc)]
        fr = round(fps)
        total = ((h * 60 + mi) * 60 + s) * fr + f + round(seconds * fps)
        f2 = total % fr; t = total // fr
        return "%02d:%02d:%02d:%02d" % ((t // 3600) % 24, (t // 60) % 60, t % 60, f2)
    except Exception:
        return None


def thumbnail(path, outdir, key, size=320):
    ext = os.path.splitext(path)[1].lower()
    ff = tool("ffmpeg")
    if not ff or ext in NEEDS_TOOL or ext in (".mp3", ".wav", ".aac", ".m4a", ".bwf", ".dng", ".cr3", ".arw", ".nef"):
        return None
    os.makedirs(outdir, exist_ok=True)
    out = os.path.join(outdir, hashlib.sha1(key.encode()).hexdigest()[:16] + ".jpg")
    args = [ff, "-v", "error", "-y"] + ([] if ext in STILL_EXT else ["-ss", "0.5"]) + ["-i", path, "-frames:v", "1", "-vf", "scale=%d:-2" % size, "-q:v", "5", out]
    if _run(args, 40) is None or not os.path.isfile(out):
        return None
    return out


SONY_SERIAL = re.compile(r'serialNo="([^"]+)"')

def body_serial(mount, limit=40):
    """Camera body serial from the first clip: Sony sidecar XML first, then exiftool. None when unreadable."""
    try:
        for root, dirs, files in os.walk(mount):
            dirs[:] = [d for d in dirs if d not in config.SKIP_NAMES]
            for f in sorted(files)[:limit]:
                if f.upper().endswith(".XML") and "M01" in f.upper():
                    try:
                        mm = SONY_SERIAL.search(open(os.path.join(root, f), errors="ignore").read(65536))
                        if mm: return mm.group(1)
                    except OSError:
                        pass
        ex = tool("exiftool")
        if ex:
            for root, dirs, files in os.walk(mount):
                dirs[:] = [d for d in dirs if d not in config.SKIP_NAMES]
                for f in sorted(files):
                    if os.path.splitext(f)[1].lower() in MEDIA_EXT and not f.startswith("._"):
                        out = _run([ex, "-j", "-SerialNumber", "-InternalSerialNumber", "-CameraSerialNumber", os.path.join(root, f)], 20)
                        if out:
                            e = json.loads(out)[0]
                            return str(e.get("SerialNumber") or e.get("InternalSerialNumber") or e.get("CameraSerialNumber") or "") or None
                        return None
    except Exception:
        return None
    return None
