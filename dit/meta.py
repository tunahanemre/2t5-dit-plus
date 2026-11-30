"""Clip metadata + thumbnails (ffprobe / ffmpeg / exiftool when present). Anything unreadable says so; it is never blank
and never fails a copy."""
from __future__ import annotations
import json, os, re, shutil, subprocess, hashlib
from . import config

BIN = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]
MEDIA_EXT = {".mov", ".mp4", ".mxf", ".avi", ".mts", ".m2ts", ".r3d", ".braw", ".arx", ".ari", ".crm", ".mkv", ".mp3", ".wav", ".aac", ".m4a",
             ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".dng", ".cr3", ".arw", ".nef", ".exr", ".dpx", ".bwf",
             ".insv", ".360", ".insp", ".glv", ".flac", ".aif", ".aiff", ".caf"}            # the last four: sound masters (the match engine reads them: soundqc.CODED_EXT)
STILL_EXT = {".insp", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".dng", ".cr3", ".arw", ".nef", ".exr", ".dpx"}
NEEDS_TOOL = {".r3d": "RED (REDline / exiftool)", ".braw": "Blackmagic RAW SDK", ".arx": "ARRI tool", ".ari": "ARRI tool", ".crm": "Canon tool"}


def _fps_off(fps, rate=None):
    """True when a clip's rate differs from the rate it is checked against: `rate`, else DIT_FPS_STANDARD, else nothing is checked (expect.annotate then applies the project's own rate)."""
    rate = rate or config.flag_fps()
    try:
        return bool(fps and rate and abs(float(fps) - float(rate)) > 0.01)
    except (TypeError, ValueError):
        return False


def db_get(key, default):
    try:
        from . import db
        return db.get_setting(key, default)
    except Exception:
        return default


VENDOR = os.environ.get("DIT_VENDOR_FFMPEG") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor", "ffmpeg")
_vendor_ok = {}


def vendor_status():
    """The bundled ffmpeg / ffprobe: {name: {path, ok, sha256, expected}}; checked once per process against vendor/ffmpeg/MANIFEST.json."""
    if _vendor_ok:
        return _vendor_ok
    import hashlib
    try:
        want = json.load(open(os.path.join(VENDOR, "MANIFEST.json")))["files"]
    except (OSError, ValueError, KeyError):
        want = {}
    for n in ("ffmpeg", "ffprobe"):
        p = os.path.join(VENDOR, n)
        got = None
        if os.access(p, os.X_OK):
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for blk in iter(lambda: f.read(1 << 20), b""):
                    h.update(blk)
            got = h.hexdigest()
        _vendor_ok[n] = {"path": p, "ok": bool(got and got == (want.get(n) or {}).get("sha256")), "sha256": got, "expected": (want.get(n) or {}).get("sha256")}
    return _vendor_ok


def tool(name):
    """ffmpeg / ffprobe are ONLY the bundled, checksum-verified copies (vendor/ffmpeg): no PATH, no Homebrew. Anything else (exiftool ...) is looked up as before."""
    if name in ("ffmpeg", "ffprobe"):
        v = vendor_status()[name]
        return v["path"] if v["ok"] else None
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


def _run_err(cmd, timeout=30):
    """Like _run, but -> (stdout or None, first stderr line). The stderr line is why a probe failed ("Invalid data found when processing input")."""
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        err = r.stderr.decode(errors="ignore").strip().splitlines()
        return (r.stdout if r.returncode == 0 else None), (err[0] if err else "")
    except subprocess.TimeoutExpired:
        return None, "no answer in time"
    except OSError as e:
        return None, str(e)


_PJ = {}
_PJ_LOCK = __import__("threading").Lock()
PROBE_ARGS = ["-v", "error", "-print_format", "json", "-show_format", "-show_streams"]


def ffprobe_json(path, timeout=30):
    """-> (ffprobe's JSON text or None, first stderr line). ONE ffprobe run per file as it is on disk (path, size, mtime): adding a clip asks twice (the quick look that splits a drop into
    days, then the clip record), and each run reads the container header (1 to 10 MB of a camera file), so the second answer comes from the first run."""
    ff = tool("ffprobe")
    if not ff:
        return None, "the media reader is not installed"
    try:
        st = os.stat(path)
        key = (path, st.st_size, st.st_mtime_ns)
    except OSError:
        key = None
    if key:
        with _PJ_LOCK:
            if key in _PJ:
                return _PJ[key], ""
    out, err = _run_err([ff] + PROBE_ARGS + [path], timeout)
    if out is not None and key:
        with _PJ_LOCK:
            if len(_PJ) >= 32:
                _PJ.pop(next(iter(_PJ)))
            _PJ[key] = out
    return out, err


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


PCM_NAMES = {"pcm_s16le": "Linear PCM", "pcm_s24le": "Linear PCM", "pcm_s32le": "Linear PCM", "pcm_f32le": "Linear PCM", "pcm_s16be": "Linear PCM", "pcm_s24be": "Linear PCM",
             "aac": "AAC", "mp3": "MP3", "ac3": "AC-3", "alac": "ALAC", "flac": "FLAC", "opus": "Opus"}
GENERIC_TRACK_NAMES = {"", "soundhandler", "sound media handler", "sound handler", "audio", "audiohandler", "core media audio"}


def pixel_aspect(sar):
    """ffprobe's sample_aspect_ratio ("4:3", "1:1", "0:1" = unknown) -> the pixel aspect as a number, or None when it is not given. 1.0 = square pixels."""
    try:
        n, d = str(sar).replace("/", ":").split(":")
        n, d = float(n), float(d)
        return round(n / d, 4) if n > 0 and d > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def squeeze_fields(tech):
    """{pixel_aspect, squeeze} for a clip payload: pixel_aspect is the stored SAR as a number (null if ffprobe gave none); squeeze is the desqueeze factor
    to apply to the width (1.0 for square pixels, e.g. 1.3333 for 4:3 anamorphic pixels)."""
    pa = pixel_aspect((tech or {}).get("sar"))
    return {"pixel_aspect": pa, "squeeze": pa if pa and abs(pa - 1.0) > 0.01 else (1.0 if pa else None)}


def audio_info(streams):
    """Audio metadata from the ffprobe audio streams: a one-line description, track count, channels, sample rate, bit depth and track names (only real names)."""
    if not streams:
        return {}
    a = streams[0]
    ch = sum(int(x.get("channels") or 0) for x in streams)
    name = PCM_NAMES.get(a.get("codec_name")) or a.get("codec_long_name") or a.get("codec_name") or "audio"
    rate = int(a["sample_rate"]) if str(a.get("sample_rate") or "").isdigit() else None
    names = []
    for i, x in enumerate(streams):
        t = {k.lower(): v for k, v in (x.get("tags") or {}).items()}
        nm = (t.get("title") or t.get("handler_name") or "").strip()
        names.append(nm if nm.lower() not in GENERIC_TRACK_NAMES else "Int %d" % (i + 1))
    bits = a.get("bits_per_sample") or a.get("bits_per_raw_sample")
    return {"audio_text": "%d ch, %s%s" % (ch, name, (", %d Hz" % rate) if rate else ""), "audio_tracks": len(streams), "audio_channels": ch, "audio_rate": rate,
            "audio_bits": int(bits) if str(bits or "").isdigit() and int(bits) else None, "audio_names": names}


# exiftool tag candidates per normalised field, first present wins (cameras name these differently); numeric ones come back as numbers with -n
EXIF_MAP = {"asa": ("ISO", "ExposureIndex", "ISOSpeed", "ASA", "CameraISO"), "fstop": ("FNumber", "Aperture", "LensFNumber", "IrisFNumber"),
            "shutter_angle": ("ShutterAngle",), "wb_kelvin": ("ColorTemperature", "WhiteBalanceKelvin", "WhitePointKelvin", "KelvinTemperature"), "tint": ("Tint", "WhiteBalanceTint"),
            "look": ("LookName", "LutName", "Look", "LookFileName"), "sensor_fps": ("SensorFrameRate", "CaptureFrameRate", "SensorFPS", "SensorFps"),
            "lens_model": ("LensModel", "LensType", "Lens"), "focus_distance": ("FocusDistance", "FocusDistance2", "SubjectDistance"), "nd": ("NDFilter", "NDFilterValue"),
            "gps": ("GPSPosition",), "scene": ("Scene", "SceneNumber"), "shot": ("Shot", "ShotNumber"), "take": ("Take", "TakeNumber"), "episode": ("Episode",),
            "recorder_model": ("RecorderModel",), "camera_orientation": ("CameraOrientation",)}
EXIF_TAGS = sorted({t for v in EXIF_MAP.values() for t in v} | {"ExposureTime", "ShutterSpeed"})


def exposure_from_exif(e, fps=None):
    """Normalise exiftool output (-j -n) into our exposure / camera fields. Only what the file really carries; nothing is guessed.
    Shutter angle: the tag when present, else 360 x fps x exposure time (a 1/50 s shutter at 25 fps is 180 degrees)."""
    out = {}
    for field, tags in EXIF_MAP.items():
        for t in tags:
            v = e.get(t)
            if v not in (None, "", 0, "0", "undef"):
                out[field] = v
                break
    if "shutter_angle" not in out and fps:
        try:
            et = float(e.get("ExposureTime") or e.get("ShutterSpeed") or 0)
            if et > 0:
                out["shutter_angle"] = round(360.0 * float(fps) * et, 1)
        except (TypeError, ValueError):
            pass
    for k in ("asa", "wb_kelvin", "sensor_fps"):
        if k in out:
            try:
                out[k] = round(float(out[k]), 3) if k == "sensor_fps" else int(round(float(out[k])))
            except (TypeError, ValueError):
                out.pop(k)
    if "fstop" in out:
        try:
            out["fstop"] = round(float(out["fstop"]), 2)
        except (TypeError, ValueError):
            out.pop("fstop")
    return out


def _exif_extra(path, fps):
    ex = tool("exiftool")
    if not ex:
        return {}
    out = _run([ex, "-j", "-n"] + ["-" + t for t in EXIF_TAGS] + [path], 20)
    if not out:
        return {}
    try:
        return exposure_from_exif(json.loads(out)[0], fps)
    except Exception:
        return {}


_BODY_MAKE = ("com.apple.quicktime.make", "make", "manufacturer", "encoder_device_manufacturer", "com.apple.proapps.manufacturer")
_BODY_MODEL = ("com.apple.quicktime.model", "model", "camera_type", "com.blackmagic-design.cameratype")
_BODY_SERIAL = ("serial_number", "serialnumber", "camera_serial_number", "body_serial_number", "com.apple.quicktime.serialnumber", "com.blackmagic-design.camera.serialnumber")
_BODY_UUID = ("camera_id", "com.blackmagic-design.cinemacamera.uuid")
_COMMENT_CAMERA = re.compile(r"^\s*(\S+)\s+(?:digital\s+)?camera\s+(\S.*?)\s*$", re.I)           # "FUJIFILM DIGITAL CAMERA X-T4"


def body_tags(tags):
    """The camera BODY the container header names, from the ffprobe format + stream tags already read (lower-cased keys): {'body_make', 'body_model', 'body_serial', 'body_uuid'} with only the
    ones the file carries. Make and model from the QuickTime / BRAW / Resolve-proxy keys, the maker's own comment ("FUJIFILM DIGITAL CAMERA X-T4") when nothing else says; a serial or the
    camera's own UUID (Blackmagic) makes it THIS body and not just this model. Nothing is read from the file besides the tags."""
    def first(keys):
        for k in keys:
            v = str(tags.get(k) or "").strip()
            if v:
                return v
        return ""
    out = {"body_make": first(_BODY_MAKE), "body_model": first(_BODY_MODEL), "body_serial": first(_BODY_SERIAL), "body_uuid": first(_BODY_UUID)}
    if not (out["body_make"] and out["body_model"]):
        mt = _COMMENT_CAMERA.match(str(tags.get("comment") or "").strip()[:256])        # a maker's comment is one short line: the cap keeps a hostile tag (tens of KB of blanks) from stalling the match
        if mt:
            out["body_make"], out["body_model"] = out["body_make"] or mt.group(1), out["body_model"] or mt.group(2)
    return {k: v for k, v in out.items() if v}


def probe(path):
    ext = os.path.splitext(path)[1].lower()
    m = {"name": os.path.basename(path), "size": None, "readable": False}
    try:
        m["size"] = os.path.getsize(path)
    except OSError:
        pass
    ff = tool("ffprobe")
    data = None
    if ff and ext not in (".r3d", ".arx", ".ari", ".crm"):
        out, perr = ffprobe_json(path)
        if not out and perr:
            m["probe_error"] = perr[:300]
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
            m.update(sar=v.get("sample_aspect_ratio"), dar=v.get("display_aspect_ratio"))          # pixel shape from ffprobe ("4:3" = anamorphic), for the player's auto-desqueeze
            m.update(profile=v.get("profile"), pix_fmt=v.get("pix_fmt"), bit_depth=_bits(v), transfer=v.get("color_transfer"), primaries=v.get("color_primaries"),
                     video_bps=int(v["bit_rate"]) if str(v.get("bit_rate") or "").isdigit() else None, vfr=_vfr(v))
        for k_out, keys in (("make", ("com.apple.quicktime.make", "make")), ("model", ("com.apple.quicktime.model", "model")), ("software", ("com.apple.quicktime.software", "software", "encoder")),
                            ("firmware", ("firmware", "com.gopro.firmware")), ("location", ("com.apple.quicktime.location.iso6709", "location"))):
            val = next((tags[k] for k in keys if tags.get(k)), None)
            if val:
                m[k_out] = val
        m.update(body_tags(tags))                                                   # which body made the file (make, model, serial / camera UUID), for telling cameras apart
        m.update(audio_info([x for x in data.get("streams", []) if x.get("codec_type") == "audio"]))
        if db_get("exif_extra", True):
            m.update(_exif_extra(path, m.get("fps")))
        if m.get("fps") and m.get("duration") and m["timecode"]:
            m["tc_out"] = tc_add(m["timecode"], m["duration"], m["fps"])
        m["fps_flag"] = _fps_off(m.get("fps"))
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
                         timecode=e.get("TimeCode") or m.get("timecode"), body_serial=e.get("SerialNumber") or e.get("InternalSerialNumber") or m.get("body_serial"))
                for k_, v_ in (("body_make", e.get("Make")), ("body_model", e.get("Model"))):
                    if v_ and not m.get(k_):
                        m[k_] = str(v_).strip()
                if m.get("fps"):
                    m["fps_flag"] = _fps_off(m["fps"])
            except Exception:
                pass
    if ext == ".braw":                                       # Blackmagic RAW: ffprobe reads the container (audio, timecode); the SDK (our braw2raw helper) gives the exact frame count, rate and size
        try:
            from . import decoders
            bi = decoders.braw_info(path)
        except Exception:
            bi = None
        if bi and bi.get("fps"):
            m.update(readable=True, codec="braw", width=bi["width"], height=bi["height"], fps=round(float(bi["fps"]), 3), duration=bi["frames"] / float(bi["fps"]), timecode=bi.get("timecode") or m.get("timecode"),
                     camera=bi.get("camera_type") or m.get("camera"))
            m["fps_flag"] = _fps_off(m["fps"])
            if m.get("timecode"):
                m["tc_out"] = tc_add(m["timecode"], m["duration"], m["fps"])
        elif data:
            m["codec"] = "braw"
    if ext == ".r3d" or ext in (".ari", ".arx") or (ext == ".mxf" and data and not m.get("width") and m.get("codec") in (None, "unknown")):
        try:                                                 # RED / ARRIRAW: the vendor tool reads the exact frame count, rate, size, camera and timecode from the header (nothing is decoded)
            from . import decoders
            fam = "r3d" if ext == ".r3d" else "arri"
            ri = decoders.r3d_info(path) if fam == "r3d" else decoders.arri_info(path)
        except Exception:
            fam, ri = None, None
        if ri and ri.get("fps"):
            m.update(readable=True, codec="r3d" if fam == "r3d" else "arriraw", raw_family=fam, width=ri["width"], height=ri["height"], fps=round(float(ri["fps"]), 3),
                     duration=ri["frames"] / float(ri["fps"]), timecode=ri.get("timecode") or m.get("timecode"), camera=ri.get("camera_type") or m.get("camera"), lens=ri.get("lens") or m.get("lens"),
                     reel=ri.get("reel") or m.get("reel"), date=ri.get("date") or m.get("date"), body_serial=ri.get("serial") or m.get("body_serial"))
            m["fps_flag"] = _fps_off(m["fps"])
            if m.get("timecode"):
                m["tc_out"] = tc_add(m["timecode"], m["duration"], m["fps"])
        elif fam == "arri" and data:
            m["raw_family"] = "arri"
    if not m["readable"]:
        m["note"] = "not readable" + ((": needs " + NEEDS_TOOL[ext]) if ext in NEEDS_TOOL else " (no metadata tool understood this file)")
    return m


def tc_add(tc, seconds, fps):
    """Start label + duration -> end label, drop-frame aware (the label's own ';' decides), via the pure dit/tc.py."""
    try:
        from . import tc as _tc
        drop = _tc.is_drop(tc)
        n = _tc.label_to_frames(tc, fps, drop)
        if n is None:
            return None
        return _tc.frames_to_label(n + int(round(float(seconds) * _tc.exact(fps))), fps, drop)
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


def _selftest():
    """`python -m dit.meta --selftest`: the bundled ffmpeg and ffprobe must RESOLVE through tool() (checksum matches vendor/ffmpeg/MANIFEST.json), not merely run. Exit 1 if either is None."""
    import sys
    bad = 0
    for n in ("ffmpeg", "ffprobe"):
        p = tool(n)
        v = vendor_status()[n]
        print("%s: %s  (sha256 %s, manifest %s)" % (n, p or "NONE", (v["sha256"] or "-")[:16], (v["expected"] or "-")[:16]))
        bad += p is None
    return 1 if bad else 0


if __name__ == "__main__" and "--selftest" in __import__("sys").argv:
    raise SystemExit(_selftest())
