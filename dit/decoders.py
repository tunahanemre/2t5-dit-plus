"""Decoders for the built-in player: what can turn a camera file into pictures on THIS Mac, free and offline (2026-11-08).

  ffmpeg   ProRes, H.264, HEVC, XAVC, MXF, GoPro / iPhone ...  always (Homebrew build)
  braw     Blackmagic RAW through Blackmagic's own free SDK (BlackmagicRawAPI.framework, installed with the Blackmagic RAW Player / Resolve). The SDK has no
           command line, so `tools/braw2raw.cpp` (ours, ~250 lines) is compiled once with the Command Line Tools clang and then decodes frames to a pipe,
           RAW-to-Rec.709 by the SDK itself.
  r3d      RED: REDline (ships with REDCINE-X PRO). NOT installed here. Adapter written from RED's REDline guide, untested until the tool exists.
  arri     ARRIRAW (MXF/ARRIRAW, .ari): ARRI Reference Tool CMD (`art-cmd`). NOT installed here. Adapter written from ARRI's art-cmd manual, untested until
           the tool exists. ARRI ProRes MXF and ARRICORE need no extra tool when ffmpeg reads them.

Resolve itself is never used as a decoder (a project is open in it). Nothing here signs up for anything: a missing decoder is reported with the page to get it from."""
from __future__ import annotations
import glob, hashlib, os, shutil, subprocess, tempfile, threading
from . import config, meta, scratch

SDK_ROOTS = ["/Applications/Blackmagic RAW/Blackmagic RAW SDK/Mac"]
LIB_CANDIDATES = [r + "/Libraries" for r in SDK_ROOTS] + ["/Applications/Blackmagic RAW/Blackmagic RAW Player.app/Contents/Frameworks",
                                                         "/Library/Application Support/Blackmagic Design/Blackmagic RAW"]
REDLINE_CANDIDATES = ["/Applications/REDCINE-X PRO/REDline", "/Applications/REDCINE-X PRO.app/Contents/MacOS/REDline", "/Applications/REDCINE-X PRO/REDCINE-X PRO.app/Contents/MacOS/REDline",
                      "/usr/local/bin/REDline", "/opt/homebrew/bin/REDline"]
ARTCMD_CANDIDATES = ["/Applications/ARRI Reference Tool/art-cmd", "/Applications/art-cmd/art-cmd", "/usr/local/bin/art-cmd", "/opt/homebrew/bin/art-cmd",
                     "/Applications/ARRI/ART CMD/art-cmd"]
SRC_BRAW = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "braw2raw.cpp")

# where to get a missing decoder: shown to the maintainer, never followed by the code (no sign-up is ever done by the server or a builder)
SIGNUPS = {
    "r3d": {"url": "https://www.reddigitalcinema.com/downloads", "what": "REDCINE-X PRO (includes the REDline command line tool) or the R3D SDK, Mac build",
            "asks": "the page does not say whether the download needs a RED account or a licence click-through; nothing was opened past the page"},
    "arri": {"url": "https://www.arri.com/en/learn-help/learn-help-camera-system/tools/arri-reference-tool", "what": "ART CMD 1.1.1 for macOS (the `art-cmd` command line tool)",
             "asks": "no form or login on the page (the file is served from arri.canto.de); the package carries an EULA.txt that is accepted at install"},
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
def braw_lib():
    """The folder that holds BlackmagicRawAPI.framework, or None."""
    env = os.environ.get("DIT_BRAW_LIB")
    for d in ([env] if env else []) + LIB_CANDIDATES:
        if d and os.path.isdir(os.path.join(d, "BlackmagicRawAPI.framework")):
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
            r = subprocess.run([cxx, "-std=c++17", "-O2", "-I" + inc, SRC_BRAW, inc + "/BlackmagicRawAPIDispatch.cpp", "-framework", "CoreFoundation", "-o", tmp],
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


# ---------------------------------------------------------------------------------------------------------------- RED / ARRI (adapters, tool not installed here)
def redline():
    return _which(([os.environ["DIT_REDLINE"]] if os.environ.get("DIT_REDLINE") else []) + REDLINE_CANDIDATES, "REDline")


def art_cmd():
    return _which(([os.environ["DIT_ARTCMD"]] if os.environ.get("DIT_ARTCMD") else []) + ARTCMD_CANDIDATES, "art-cmd")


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
    if ext == ".mxf" and tech is not None and not tech.get("readable"):
        return "arri"                                   # an MXF ffprobe cannot open is ARRIRAW (ARRI ProRes / ARRICORE... are read by ffmpeg or art-cmd)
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
        "r3d": {"installed": bool(rl), "tool": rl, "ready": bool(rl), "formats": "RED R3D", "note": "REDline adapter written from RED's guide, untested until the tool is installed", "signup": None if rl else SIGNUPS["r3d"]},
        "arri": {"installed": bool(ac), "tool": ac, "ready": bool(ac), "formats": "ARRIRAW (MXF/ARRIRAW, .ari)", "note": "art-cmd adapter written from ARRI's manual, untested until the tool is installed",
                 "signup": None if ac else SIGNUPS["arri"]},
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
        return "RED R3D needs REDline (REDCINE-X PRO) or the R3D SDK: %s" % SIGNUPS["r3d"]["url"]
    if fam == "arri":
        return "ARRIRAW needs the ARRI Reference Tool CMD (art-cmd): %s" % SIGNUPS["arri"]["url"]
    if fam == "canon_raw":
        return "Canon Cinema RAW Light has no free command line decoder on this Mac."
    if fam == "still_raw":
        return "Camera still RAW files are not played."
    return "No decoder for this file."


# ---------------------------------------------------------------------------------------------------------------- RAW -> still image sequences (r3d, arri)
def render_stills(fam, path, start, count, width, outdir):
    """RED / ARRI: write frames start .. start+count-1 as TIFF into outdir through the vendor tool. -> (sorted file list, error text)."""
    os.makedirs(outdir, exist_ok=True)
    if fam == "r3d":
        exe = redline()
        if not exe:
            return [], note_for("r3d")
        argv = [exe, "--i", path, "--outDir", outdir, "--o", "f", "--format", "1", "--start", str(start), "--end", str(start + count - 1), "--resizeX", str(int(width)), "--silent"]
    elif fam == "arri":
        exe = art_cmd()
        if not exe:
            return [], note_for("arri")
        argv = [exe, "process", "--input", path, "--start", str(start), "--duration", str(count), "--target-colorspace", "Rec.709/D65/BT.1886", "--output-width", str(int(width)),
                "--output", os.path.join(outdir, "%07d.tif")]
    else:
        return [], note_for(fam)
    try:
        r = subprocess.run(argv, capture_output=True, timeout=max(120, count * 4))
    except (OSError, subprocess.SubprocessError) as e:
        return [], "%s failed: %s" % (os.path.basename(exe), e)
    files = sorted(glob.glob(os.path.join(outdir, "*.tif")) + glob.glob(os.path.join(outdir, "*.tiff")))
    if not files:
        return [], "%s made no pictures (%s)" % (os.path.basename(exe), (r.stderr or r.stdout or b"").decode(errors="ignore")[-200:])
    return files, None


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
