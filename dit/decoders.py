"""Decoders for the built-in player: what can turn a camera file into pictures on THIS Mac, free and offline (2026-11-08).

  ffmpeg   ProRes, H.264, HEVC, XAVC, MXF, GoPro / iPhone ...  always (Homebrew build)
  braw     Blackmagic RAW through Blackmagic's own free SDK (BlackmagicRawAPI.framework, installed with the Blackmagic RAW Player / Resolve). The SDK has no
           command line, so `tools/braw2raw.cpp` (ours, ~250 lines) is compiled once with the Command Line Tools clang and then decodes frames to a pipe,
           RAW-to-Rec.709 by the SDK itself.
  r3d      RED: REDline (ships inside REDCINE-X PRO; there is no standalone Mac build). x86_64 only, runs under Rosetta. Installed WITHOUT the installer into the app-owned
           vendor folder (see below) with its Qt frameworks next to it (tools/relocate_redline.py rewrites the absolute /Library/Application Support/red/... paths).
  arri     ARRIRAW (MXF/ARRIRAW, .ari): ARRI Reference Tool CMD (`art-cmd`, universal binary, Metal). Plain folder bin/ lib/ doc/, no installer needed.
           ARRI ProRes MXF and ARRICORE need no extra tool when ffmpeg reads them.

Where the two tools live (checksum-pinned by vendor/decoders/MANIFEST.json, fetched by bin/fetch-decoders.sh, never in git): `$DIT_DECODERS_DIR`, else `<app>/vendor/decoders`,
else the installer's `decoders` folder in Application Support (outside the app folder, so a redeploy keeps it). Offline-safe: nothing is fetched at run time.

Resolve itself is never started as a decoder (a project is open in it); only its framework FILE can be chosen as the Blackmagic RAW runtime (setting braw_runtime_dir, off by default). Nothing here signs up for anything: a missing decoder is reported with the page to get it from."""
from __future__ import annotations
import glob, hashlib, json, os, re, shutil, subprocess, tempfile, threading
from fractions import Fraction
from . import config, meta, scratch

SDK_ROOTS = ["/Applications/Blackmagic RAW/Blackmagic RAW SDK/Mac"]
LIB_CANDIDATES = [r + "/Libraries" for r in SDK_ROOTS] + ["/Applications/Blackmagic RAW/Blackmagic RAW Player.app/Contents/Frameworks", "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Frameworks",
                                                         "/Library/Application Support/Blackmagic Design/Blackmagic RAW"]
_APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DECODER_DIRS = [os.path.join(_APP, "vendor", "decoders"), os.path.join(os.path.expanduser("~"), "Library", "Application Support", "2T5-DIT", "decoders"),
               os.path.join(os.path.expanduser("~"), ".2t5-dit", "vendor", "decoders")]      # the second is the installer's own folder (dit/installer.py); the third is where Macs installed before 2026-11-10 keep them (searched, never required)
REDLINE_REL = os.path.join("redline", "REDline")
ARTCMD_REL = os.path.join("art-cmd", "bin", "art-cmd")
# a system install is still found (REDCINE-X PRO / ART CMD installed the normal way), but only when no vendored copy exists
REDLINE_CANDIDATES = ["/Applications/REDCINE-X PRO/REDline", "/Applications/REDCINE-X PRO.app/Contents/MacOS/REDline", "/Applications/REDCINE-X PRO/REDCINE-X PRO.app/Contents/MacOS/REDline",
                      "/usr/local/bin/REDline", "/opt/homebrew/bin/REDline"]
ARTCMD_CANDIDATES = ["/Applications/ARRI Reference Tool/art-cmd", "/Applications/art-cmd/art-cmd", "/usr/local/bin/art-cmd", "/opt/homebrew/bin/art-cmd",
                     "/Applications/ARRI/ART CMD/art-cmd"]
SRC_BRAW = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "braw2raw.cpp")

# where to get a missing decoder: shown to the maintainer, never followed by the code (no sign-up is ever done by the server or a builder)
SIGNUPS = {
    "r3d": {"url": "https://www.reddigitalcinema.com/download/redcine-x-pro-mac", "what": "REDCINE-X PRO for macOS (REDline is inside it; there is no standalone Mac REDline)",
            "asks": "the installer link is public (a click-through terms box on the page); samples and the R3D SDK need a free RED account. On a Mac install it with bin/fetch-decoders.sh, no admin rights"},
    "arri": {"url": "https://www.arri.com/en/learn-help/learn-help-camera-system/tools/arri-reference-tool", "what": "ART CMD for macOS (the `art-cmd` command line tool)",
             "asks": "no form or login on the page (the file is served from arri.canto.de). On a Mac install it with bin/fetch-decoders.sh, no admin rights"},
}

_lock = threading.Lock()
_cache = {}


def _which(cands, name=None):
    for p in cands:
        if os.access(p, os.X_OK) and os.path.isfile(p):
            return p
    return shutil.which(name) if name else None


def ffmpeg():
    return meta.tool("ffmpeg")


def ffprobe():
    return meta.tool("ffprobe")


# ---------------------------------------------------------------------------------------------------------------- Blackmagic RAW
_BRAW_NAMES = [("sdk", "Blackmagic RAW SDK", SDK_ROOTS[0] + "/Libraries"),
               ("player", "Blackmagic RAW Player", "/Applications/Blackmagic RAW/Blackmagic RAW Player.app/Contents/Frameworks"),
               ("resolve", "DaVinci Resolve", "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Frameworks")]


def _fw_version(d):
    """Version string of the BlackmagicRawAPI.framework in folder d (its Info.plist), or None."""
    try:
        import plistlib
        with open(os.path.join(d, "BlackmagicRawAPI.framework", "Resources", "Info.plist"), "rb") as f:
            return str(plistlib.load(f).get("CFBundleShortVersionString") or "") or None
    except Exception:
        return None


def _major(v):
    m = re.match(r"(\d+)", v or "")
    return int(m.group(1)) if m else None


def braw_helper_major():
    """The major version of the Blackmagic RAW SDK our two helpers were compiled against (the build writes it to data/braw-sdk-version.txt; on a Mac that builds them on demand it is the installed SDK).
    A framework of ANOTHER major version has a different interface and crashes a helper built for this one, so it is never used. None = unknown (nothing is ruled out)."""
    try:
        with open(os.path.join(_APP, "data", "braw-sdk-version.txt")) as f:
            return _major(f.read().strip())
    except OSError:
        pass
    return _major(_fw_version(SDK_ROOTS[0] + "/Libraries"))


def braw_runtimes():
    """Every BlackmagicRawAPI.framework this Mac can use, in the order they are tried: [{id, label, dir, version, compatible, why}]. 'bundled' is the unmodified copy inside the app (DIT_BRAW_LIB, set
    by the installer); the others are the copies Blackmagic's own apps keep. Reading a framework file is all that happens: no other app is started."""
    out, seen = [], set()
    env = os.environ.get("DIT_BRAW_LIB")
    hm = braw_helper_major()
    for rid, label, d in ([("bundled", "The copy inside this app", env)] if env else []) + _BRAW_NAMES:
        if d and d not in seen and os.path.isdir(os.path.join(d, "BlackmagicRawAPI.framework")):
            seen.add(d)
            v = _fw_version(d)
            ok = hm is None or _major(v) in (None, hm)
            out.append({"id": rid, "label": label, "dir": d, "version": v, "compatible": ok,
                        "why": None if ok else "version %s is newer than the reader built into this app (version %s)" % (v, hm)})
    return out


def braw_override():
    """The folder the owner chose with 'Use a newer Blackmagic RAW from...' (setting braw_runtime_dir), only while it is still one of the detected, compatible copies; else None (off by default)."""
    try:
        from . import db
        want = db.get_setting("braw_runtime_dir", "") or ""
    except Exception:
        return None
    if want and any(r["dir"] == want and r["compatible"] for r in braw_runtimes()):
        return want
    return None


def braw_lib():
    """The folder that holds BlackmagicRawAPI.framework, or None. Order: the owner's choice, the copy bundled in the app, then the compatible copies Blackmagic's own apps keep."""
    ov = braw_override()
    if ov:
        return ov
    env = os.environ.get("DIT_BRAW_LIB")
    if env and os.path.isdir(os.path.join(env, "BlackmagicRawAPI.framework")):
        return env
    for r in braw_runtimes():
        if r["compatible"] and r["dir"] != env:
            return r["dir"]
    for d in LIB_CANDIDATES:                         # a folder the table above does not name (a system-wide install)
        if os.path.isdir(os.path.join(d, "BlackmagicRawAPI.framework")) and braw_helper_major() in (None, _major(_fw_version(d))):
            return d
    return None


def _sdk_include():
    for r in SDK_ROOTS:
        if os.path.isfile(r + "/Include/BlackmagicRawAPI.h") and os.path.isfile(r + "/Include/BlackmagicRawAPIDispatch.cpp"):
            return r + "/Include"
    return None


def braw_bin(build=True):
    """Path of the braw2raw helper; compiled on first use (needs the SDK headers and clang). None when it cannot exist here. DIT_BRAW2RAW points to a prebuilt one."""
    env = os.environ.get("DIT_BRAW2RAW")
    if env:
        return env if os.access(env, os.X_OK) else None
    if not braw_lib():
        return None
    out = config.path("bin", "braw2raw")
    if os.path.isfile(out) and os.path.isfile(SRC_BRAW) and os.path.getmtime(out) >= os.path.getmtime(SRC_BRAW):
        return out
    if not build:
        return out if os.path.isfile(out) else None
    inc, cxx = _sdk_include(), shutil.which("clang++") or ("/usr/bin/clang++" if os.access("/usr/bin/clang++", os.X_OK) else None)
    if not inc or not cxx or not os.path.isfile(SRC_BRAW):
        return None
    with _lock:
        if os.path.isfile(out) and os.path.getmtime(out) >= os.path.getmtime(SRC_BRAW):
            return out
        try:
            config.makedirs(os.path.dirname(out))
            tmp = out + ".%d.tmp" % os.getpid()
            r = subprocess.run([cxx, "-std=c++17", "-O2"] + (["-DDIT_BRAW6"] if (_major(_fw_version(SDK_ROOTS[0] + "/Libraries")) or 0) >= 6 else []) + ["-I" + inc, SRC_BRAW, inc + "/BlackmagicRawAPIDispatch.cpp", "-framework", "CoreFoundation", "-o", tmp],
                               capture_output=True, timeout=240)
            if r.returncode != 0 or not os.path.isfile(tmp):
                return None
            os.rename(tmp, out)
            return out
        except (OSError, subprocess.SubprocessError):
            return None


def braw_info(path):
    """{width,height,fps,frames,timecode,camera_type,scales{...}} read by the SDK, or None."""
    exe = braw_bin()
    if not exe:
        return None
    key = ("braw_info", path, _mtime(path))
    if key in _cache:
        return _cache[key]
    try:
        r = subprocess.run([exe, "info", path, braw_lib() or ""], capture_output=True, timeout=30)
        import json
        v = json.loads(r.stdout.decode() or "null") if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        v = None
    _cache[key] = v
    return v


def _mtime(p):
    try:
        return os.path.getmtime(p)
    except OSError:
        return 0


def braw_scale(info, want_w):
    """Smallest SDK scale whose width is still >= want_w (the picture is decoded no bigger than needed). -> (name, w, h)."""
    sc = (info or {}).get("scales") or {}
    best = None
    for name in ("eighth", "quarter", "half", "full"):
        if name in sc and sc[name][0] >= want_w:
            best = (name, sc[name][0], sc[name][1])
            break
    if best is None and "full" in sc:
        best = ("full", sc["full"][0], sc["full"][1])
    return best or ("full", (info or {}).get("width"), (info or {}).get("height"))


def braw_pipe_cmd(path, start, count, scale):
    return [braw_bin(), "frames", path, str(int(start)), str(int(count)), scale, braw_lib()]


# ---------------------------------------------------------------------------------------------------------------- RED / ARRI vendor tools
MANIFEST = os.path.join(_APP, "vendor", "decoders", "MANIFEST.json")
_sha_cache = {}


def decoder_dirs():
    env = os.environ.get("DIT_DECODERS_DIR")
    return ([env] if env else []) + DECODER_DIRS


def _manifest():
    try:
        return json.load(open(MANIFEST)).get("files") or {}
    except (OSError, ValueError):
        return {}


def _sha256(path):
    st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size)
    if key not in _sha_cache:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for blk in iter(lambda: f.read(1 << 20), b""):
                h.update(blk)
        _sha_cache[key] = h.hexdigest()
    return _sha_cache[key]


def vendored(rel):
    """-> (path, state) of a vendored tool: state 'ok' (checksum equals vendor/decoders/MANIFEST.json), 'mismatch', 'unpinned' (no manifest entry) or 'missing'. Like the bundled ffmpeg, a
    copy whose checksum differs is NOT used."""
    want = (_manifest().get(rel) or {}).get("sha256")
    seen = None
    for d in decoder_dirs():
        p = os.path.join(d, rel)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            if not want:
                return p, "unpinned"
            try:
                if _sha256(p) == want:
                    return p, "ok"
            except OSError:
                pass
            seen = p
    return (seen, "mismatch") if seen else (None, "missing")


def redline():
    env = os.environ.get("DIT_REDLINE")
    if env:
        return env if os.access(env, os.X_OK) else None
    p, st = vendored(REDLINE_REL)
    if st in ("ok", "unpinned"):
        return p
    return _which(REDLINE_CANDIDATES)


def art_cmd():
    env = os.environ.get("DIT_ARTCMD")
    if env:
        return env if os.access(env, os.X_OK) else None
    p, st = vendored(ARTCMD_REL)
    if st in ("ok", "unpinned"):
        return p
    return _which(ARTCMD_CANDIDATES)


def tool_version(fam):
    """Version text of an installed RAW tool (cached), or None."""
    key = ("ver", fam, redline() if fam == "r3d" else art_cmd())
    if key in _cache:
        return _cache[key]
    v = None
    try:
        if fam == "arri" and key[2]:
            r = subprocess.run([key[2], "--version", "--logpath", ""], capture_output=True, timeout=20, cwd=_scratch())
            m = re.search(r"artcmd:\s*([\d.]+)", r.stdout.decode(errors="ignore"))
            v = m.group(1) if m else None
        elif fam == "r3d" and key[2]:
            v = _redline_version(key[2])
    except (OSError, subprocess.SubprocessError):
        v = None
    _cache[key] = v
    return v


def _redline_version(exe):
    try:
        mf = json.load(open(MANIFEST)).get("versions") or {}
    except (OSError, ValueError):
        mf = {}
    return mf.get("r3d")


def _scratch_dir(prefix):
    return tempfile.mkdtemp(prefix=prefix, dir=_scratch())


def _drop_dir(d):
    for f in glob.glob(os.path.join(d, "*")):
        try:
            scratch.drop(f)
        except (OSError, ValueError):
            pass
    try:
        scratch.drop_empty_dir(d)
    except (OSError, ValueError):
        pass


# ---- RED: REDline
PRCODEC = {"hq": 0, "422": 1, "lt": 2, "proxy": 3}          # REDline --PRcodec values


def r3d_info(path):
    """{width,height,fps,record_fps,frames,timecode,camera_type,serial,lens,reel,clip,scene,shot,take,audio_channels,segments,date} from `REDline --printMeta 1` (header only, nothing is
    decoded), or None. `timecode` is the clip's Abs TC (the time-of-day / external timecode REDCINE-X shows), not the edge code."""
    exe = redline()
    if not exe:
        return None
    key = ("r3d_info", path, _mtime(path))
    if key in _cache:
        return _cache[key]
    v = None
    try:
        r = subprocess.run([exe, "--i", path, "--printMeta", "1"], capture_output=True, timeout=60, cwd=_scratch())
        v = _parse_redline_meta(r.stdout.decode(errors="ignore"))        # --printMeta exits 1 even when it printed everything: judge by what it printed
    except (OSError, subprocess.SubprocessError):
        v = None
    _cache[key] = v
    return v


def _parse_redline_meta(text):
    kv = {}
    for ln in text.splitlines():
        k, sep, val = ln.partition(":\t")
        if sep and k.strip() and k.strip() not in kv:
            kv[k.strip()] = val.strip()

    def num(k, cast=float):
        try:
            return cast(kv[k])
        except (KeyError, ValueError):
            return None
    w, h, fps, n = num("Frame Width", int), num("Frame Height", int), num("FPS"), num("Total Frames", int)
    if not (w and h and fps and n):
        return None
    d = kv.get("Date") or ""
    return {"width": w, "height": h, "fps": round(fps, 3), "record_fps": round(num("Record FPS") or fps, 3), "frames": n, "timecode": kv.get("Abs TC") or None, "edge_tc": kv.get("Edge TC") or None,
            "camera_type": kv.get("Camera Model") or None, "serial": kv.get("Camera PIN") or None, "lens": kv.get("Lens Name") or kv.get("Lens") or None, "reel": kv.get("ReelID") or None,
            "clip": os.path.splitext(kv.get("Clip Name") or "")[0] or None, "scene": kv.get("Scene") or None, "shot": kv.get("Shot") or None, "take": kv.get("Take") or None,
            "audio_channels": num("Camera Audio Channels", int) or 0, "segments": num("File Segments", int) or 1, "codec": "REDCODE",
            "date": "%s-%s-%s" % (d[:4], d[4:6], d[6:8]) if len(d) == 8 else None}


def _even(x):
    return max(2, int(round(x / 2.0)) * 2)


def _redline_argv(exe, path, outdir, width, start, count, mode, quality="lt"):
    """REDline command: mode 'stills' (TIFF per frame start..start+count-1, named f.<frame, 6 digits>.tif by REDline) or 'prores' (the whole clip as one ProRes .mov named inter.mov). REDline's
    own default look is the Rec.709 monitoring picture (IPP2, default roll-off); `--useMeta` would apply the camera's saved look (often a flat log) so it is NOT used."""
    info = r3d_info(path) or {}
    fw, fh = info.get("width"), info.get("height")
    w = min(int(width), fw) if fw else int(width)
    # --enableGpuDecode: the REDCODE decompression runs on the GPU instead of the (Rosetta) CPU: the SAME picture (MAE 0.0 against the CPU decode, measured) at ~5x less CPU time
    argv = [exe, "--i", path, "--outDir", outdir, "--enableGpuDecode", "--silent"]
    if fw and fh:
        argv += ["--resizeX", str(_even(w)), "--resizeY", str(_even(w * fh / float(fw)))]
    if mode == "stills":
        argv += ["--o", "f", "--format", "1", "--start", str(int(start)), "--end", str(int(start) + int(count) - 1)]
    else:
        argv += ["--o", "inter", "--format", "201", "--PRcodec", str(PRCODEC.get(quality, 2))]
    return argv


# ---- ARRI: art-cmd
ARRI_709 = "Rec.709/D65/BT.1886"


def arri_info(path):
    """{width,height,fps,frames,timecode,drop,camera_type,lens,reel,clip,scene,take,serial,codec} from `art-cmd export` (metadata only, nothing is decoded), or None."""
    exe = art_cmd()
    if not exe:
        return None
    key = ("arri_info", path, _mtime(path))
    if key in _cache:
        return _cache[key]
    d = _scratch_dir("dit-frame-")
    v = None
    try:
        out = os.path.join(d, "meta.json")
        r = subprocess.run([exe, "export", "--input", path, "--output", out, "--skip-audio", "--logpath", ""], capture_output=True, timeout=120, cwd=d)
        if r.returncode == 0 and os.path.isfile(out):
            v = _parse_arri_meta(json.load(open(out)))
    except (OSError, subprocess.SubprocessError, ValueError):
        v = None
    finally:
        _drop_dir(d)
    _cache[key] = v
    return v


def _parse_arri_meta(doc):
    sets = {s.get("metadataSetName"): s.get("metadataSetPayload") or {} for s in doc.get("clipBasedMetadataSets") or []}
    desc = {s.get("metadataSetName"): s.get("metadataSetPayload") or {} for s in doc.get("descriptiveMetadataSets") or []}
    frames = (doc.get("frameBasedMetadata") or {}).get("frames") or []
    ci, im, pr = sets.get("Clip Info") or {}, sets.get("Image Size") or {}, sets.get("Project Rate") or {}
    try:
        rate = Fraction(str(pr.get("timebase") or "0/1"))
    except (ValueError, ZeroDivisionError):
        rate = Fraction(0)
    n = int(ci.get("clipDuration") or len(frames) or 0)
    rect = im.get("displayRect") or im.get("storedSize") or {}
    cam, lens, slate = desc.get("Camera Device") or {}, desc.get("Lens Device") or {}, desc.get("Slate Info") or {}
    tc = frames[0].get("timecode") if frames else None
    if not (rate and n and rect.get("width")):
        return None
    return {"width": int(rect["width"]), "height": int(rect["height"]), "fps": float(rate), "rate": [rate.numerator, rate.denominator], "frames": n, "timecode": tc, "drop": bool(pr.get("dropframe")),
            "camera_type": cam.get("cameraModel"), "serial": cam.get("cameraSerialNumber"), "lens": lens.get("lensModel"), "reel": slate.get("reelName"), "clip": slate.get("clipName"),
            "scene": slate.get("scene"), "take": slate.get("take"), "codec": ci.get("videoCodec") or "ARRIRAW", "date": ci.get("clipCreationTime")}


def family(path, tech=None):
    """braw | r3d | arri | canon_raw | still_raw | ffmpeg"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".braw":
        return "braw"
    if ext == ".r3d":
        return "r3d"
    if ext in (".ari", ".arx"):
        return "arri"
    if ext == ".crm":
        return "canon_raw"
    if ext in (".dng", ".cr3", ".arw", ".nef"):
        return "still_raw"
    if ext == ".mxf" and tech is not None and (tech.get("raw_family") == "arri" or tech.get("codec") == "arriraw" or not tech.get("readable")
                                              or (tech.get("codec") in (None, "unknown") and not tech.get("width"))):
        return "arri"                                   # an MXF whose picture ffprobe cannot decode (no codec, 0x0: real ARRIRAW) is ARRIRAW; ARRI ProRes MXF is read by ffmpeg
    return "ffmpeg"


def status():
    """One row per decoder family: installed, tool, works-for, and where to get it when missing. Cheap (no build)."""
    ff = ffmpeg()
    bl, bb = braw_lib(), braw_bin(build=False)
    rl, ac = redline(), art_cmd()
    return {
        "ffmpeg": {"installed": bool(ff), "tool": ff, "formats": "ProRes, H.264, HEVC, XAVC, MXF, GoPro, iPhone, DNxHD", "signup": None},
        "braw": {"installed": bool(bl), "tool": bb, "library": bl, "buildable": bool(bl and _sdk_include() and shutil.which("clang++")), "ready": bool(bb),
                 "formats": "Blackmagic RAW (.braw)", "note": "Blackmagic RAW SDK (free, installed with the Blackmagic RAW Player); our helper braw2raw is compiled on first use", "signup": None},
        "r3d": {"installed": bool(rl), "tool": rl, "ready": bool(rl), "version": tool_version("r3d") if rl else None, "pin": vendored(REDLINE_REL)[1], "formats": "RED R3D",
                "note": "REDline from REDCINE-X PRO (x86_64, runs under Rosetta), vendored with its Qt frameworks", "signup": None if rl else SIGNUPS["r3d"]},
        "arri": {"installed": bool(ac), "tool": ac, "ready": bool(ac), "version": tool_version("arri") if ac else None, "pin": vendored(ARTCMD_REL)[1], "formats": "ARRIRAW (MXF/ARRIRAW, .ari)",
                 "note": "ARRI Reference Tool CMD (art-cmd), decodes on the GPU (Metal)", "signup": None if ac else SIGNUPS["arri"]},
    }


def can_decode(fam):
    """True when a still can be cut from this family right now."""
    if fam == "ffmpeg":
        return bool(ffmpeg())
    if fam == "braw":
        return bool(braw_bin())
    if fam == "r3d":
        return bool(redline())
    if fam == "arri":
        return bool(art_cmd())
    return False


def note_for(fam):
    """The decoder_note for a family that cannot be played."""
    if fam == "braw":
        return "Blackmagic RAW needs the Blackmagic RAW SDK (installed with the Blackmagic RAW Player or DaVinci Resolve); it was not found or the helper could not be built."
    if fam == "r3d":
        why = {"mismatch": "the vendored REDline does not match its pinned checksum", "missing": "REDline is not installed"}.get(vendored(REDLINE_REL)[1], "REDline is not usable")
        return "RED R3D: %s (run bin/fetch-decoders.sh; REDline comes with REDCINE-X PRO: %s)" % (why, SIGNUPS["r3d"]["url"])
    if fam == "arri":
        why = {"mismatch": "the vendored art-cmd does not match its pinned checksum", "missing": "art-cmd is not installed"}.get(vendored(ARTCMD_REL)[1], "art-cmd is not usable")
        return "ARRIRAW: %s (run bin/fetch-decoders.sh; ARRI Reference Tool CMD: %s)" % (why, SIGNUPS["arri"]["url"])
    if fam == "canon_raw":
        return "Canon Cinema RAW Light has no free command line decoder on this Mac."
    if fam == "still_raw":
        return "Camera still RAW files are not played."
    return "No decoder for this file."


# ---------------------------------------------------------------------------------------------------------------- RAW -> still image sequences (r3d, arri)
def render_stills(fam, path, start, count, width, outdir):
    """RED / ARRI: frames start .. start+count-1 (0-based) through the vendor tool, into outdir. -> (file list, error text).
    RED: one TIFF per frame (REDline names them f.<frame>.tif); the list is sorted, so files[i] is frame start+i.
    ARRI: ONE ProRes MXF holding those frames (art-cmd's own TIFFs carry RowsPerStrip 0, which ffmpeg refuses); ffmpeg reads its frame i as frame start+i."""
    os.makedirs(outdir, exist_ok=True)
    if fam == "r3d":
        exe = redline()
        if not exe:
            return [], note_for("r3d")
        argv = _redline_argv(exe, path, outdir, width, start, count, "stills")
        pat = ("*.tif", "*.tiff")
    elif fam == "arri":
        exe = art_cmd()
        if not exe:
            return [], note_for("arri")
        info = arri_info(path) or {}
        w = min(int(width), info.get("width") or int(width))
        argv = [exe, "process", "--input", path, "--start", str(int(start)), "--duration", str(int(count)), "--target-colorspace", ARRI_709, "--output-width", str(w),
                "--video-codec", "prores422hq", "--output", os.path.join(outdir, "frames.mxf"), "--logpath", ""]
        pat = ("frames.mxf",)
    else:
        return [], note_for(fam)
    try:
        r = subprocess.run(argv, capture_output=True, timeout=max(120, count * 4), cwd=outdir)
    except (OSError, subprocess.SubprocessError) as e:
        return [], "%s failed: %s" % (os.path.basename(exe), e)
    files = sorted(f for p in pat for f in glob.glob(os.path.join(outdir, p)))
    if not files:
        return [], "%s made no pictures (%s)" % (os.path.basename(exe), (r.stderr or r.stdout or b"").decode(errors="ignore")[-200:])
    return files, None


def intermediate_cmd(fam, path, width, outdir, quality="lt"):
    """The whole clip through the vendor decoder as ONE ProRes file (Rec.709, `width` px wide at most, camera audio included when the tool carries it): what the proxy / dailies
    encode reads. Disk use stays at ProRes rate instead of one uncompressed TIFF per frame. -> (argv, output file, env, error text)."""
    if fam == "arri":
        exe = art_cmd()
        if not exe:
            return None, None, None, note_for("arri")
        info = arri_info(path) or {}
        w = min(int(width), info.get("width") or int(width))
        out = os.path.join(outdir, "inter.mxf")
        codec = {"proxy": "prores422proxy", "lt": "prores422lt", "hq": "prores422hq"}.get(quality, "prores422lt")
        return [exe, "process", "--input", path, "--target-colorspace", ARRI_709, "--output-width", str(w), "--video-codec", codec, "--output", out, "--logpath", ""], out, {}, None
    if fam == "r3d":
        exe = redline()
        if not exe:
            return None, None, None, note_for("r3d")
        return _redline_argv(exe, path, outdir, width, 0, None, "prores", quality), os.path.join(outdir, "inter.mov"), {}, None
    return None, None, None, note_for(fam)


# ---------------------------------------------------------------------------------------------------------------- one frame as JPEG
def frame_jpeg(path, tech, frame, width, fam=None, timeout=60, pre=None):
    """The exact frame number `frame` (0 = first frame of `path`) as a JPEG `width` px wide. -> (bytes, error). Any family. `pre`: filters applied BEFORE the scaling (a LUT)."""
    fam = fam or family(path, tech)
    ff = ffmpeg()
    if not ff:
        return None, "the bundled ffmpeg is missing or failed its checksum"
    width = max(16, min(int(width or 640), 4096))
    vfs = (pre + "," if pre else "") + "scale=%d:-2" % width
    fps = float((tech or {}).get("fps") or 25)
    if fam == "ffmpeg":
        from . import tc as tcm
        t = max(0.0, frame / tcm.exact(fps) - 0.25 / tcm.exact(fps))        # a quarter frame early: the first frame at or after it is exactly `frame`
        argv = [ff, "-v", "error", "-ss", "%.5f" % t, "-i", path, "-frames:v", "1", "-vf", vfs, "-q:v", "3", "-f", "image2pipe", "-c:v", "mjpeg", "-"]
        r = _run(argv, timeout)
        return (r, None) if r else (None, "could not read that frame")
    if fam == "braw":
        info = braw_info(path)
        if not info:
            return None, note_for("braw")
        scale, w, h = braw_scale(info, width)
        try:
            p = subprocess.run(braw_pipe_cmd(path, frame, 1, scale), capture_output=True, timeout=timeout, env={**os.environ, **({"BRAW_LOOK": "film"} if pre else {})})
        except (OSError, subprocess.SubprocessError) as e:
            return None, "braw decoder failed: %s" % e
        if p.returncode != 0 or not p.stdout:
            return None, "braw decoder: %s" % (p.stderr.decode(errors="ignore").strip()[-160:] or "no picture")
        r = _run([ff, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", "%dx%d" % (w, h), "-i", "-", "-frames:v", "1", "-vf", vfs, "-q:v", "3", "-f", "image2pipe",
                  "-c:v", "mjpeg", "-"], timeout, stdin=p.stdout)
        return (r, None) if r else (None, "could not encode the decoded frame")
    if fam in ("r3d", "arri"):
        d = tempfile.mkdtemp(prefix="dit-frame-", dir=_scratch())
        try:
            files, err = render_stills(fam, path, frame, 1, width, d)
            if not files:
                return None, err
            r = _run([ff, "-v", "error", "-i", files[0], "-frames:v", "1", "-vf", vfs, "-q:v", "3", "-f", "image2pipe", "-c:v", "mjpeg", "-"], timeout)
            return (r, None) if r else (None, "could not encode the decoded frame")
        finally:
            for f in glob.glob(os.path.join(d, "*")):
                try:
                    scratch.drop(f)
                except OSError:
                    pass
            try:
                scratch.drop_empty_dir(d)
            except OSError:
                pass
    return None, note_for(fam)


def _scratch():
    """A small temp folder on the internal disk (frames only: a few MB at a time)."""
    d = config.path("tmp")
    config.makedirs(d)
    return d


def _run(argv, timeout, stdin=None):
    try:
        r = subprocess.run(argv, capture_output=True, timeout=timeout, input=stdin)
        return r.stdout if r.returncode == 0 and r.stdout else None
    except (OSError, subprocess.SubprocessError):
        return None


def key_of(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]
