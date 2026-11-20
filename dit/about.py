"""About card data: GET /api/about and GET /api/about/notice?name=.
Read-only, answers the same in DIT+, Sync+ and Player+ (the three apps share the page, ui/about.js). Notice files are read ONLY from Contents/Resources/Notices of the running bundle
(or the folder DIT_NOTICES_DIR names, for tests): a name that is not exactly one of the listed files is a 404, so no path ever reaches the disk from the page."""
import os
import platform
import re
import subprocess
import threading

from . import config, decoders, meta
from . import VERSION

MAX_NOTICE = 1024 * 1024
_lock = threading.Lock()
_cache = {}


def app_id():
    if getattr(config, "PLAYER_ONLY", False):
        return "player-plus"
    if config.SYNC_ONLY:
        return "sync-plus"
    return "dit-plus"


def _root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _build():
    try:
        with open(os.path.join(_root(), "BUILD"), encoding="utf-8") as f:
            return f.read().strip()[:120]
    except OSError:
        return ""


def notices_dir():
    env = os.environ.get("DIT_NOTICES_DIR")
    if env:
        return env if os.path.isdir(env) else None
    p = _root()
    for _ in range(8):                                     # the service runs inside Contents/Resources/... of the app: walk up to the Resources folder that holds Notices
        cand = os.path.join(p, "Notices")
        if os.path.basename(p) == "Resources" and os.path.basename(os.path.dirname(p)) == "Contents" and os.path.isdir(cand):
            return cand
        up = os.path.dirname(p)
        if up == p:
            break
        p = up
    return None


def notices():
    d = notices_dir()
    out = []
    if not d:
        return out
    try:
        for n in sorted(os.listdir(d)):
            fp = os.path.join(d, n)
            if n.startswith(".") or not os.path.isfile(fp) or os.path.islink(fp):
                continue
            out.append({"name": os.path.splitext(n)[0].replace("-", " "), "file": n})
    except OSError:
        pass
    return out


_RTF_CTRL = re.compile(r"\\'([0-9a-fA-F]{2})|\\([a-zA-Z]+)-?\d* ?|\\(.)|[{}]")


def _rtf_text(s):
    """A plain-text reading of an RTF licence file (control words dropped, paragraph breaks kept)."""
    s = re.sub(r"\{\\\*[^{}]*\}", "", s)
    s = re.sub(r"\{\\(?:fonttbl|colortbl|stylesheet|info)(?:[^{}]|\{[^{}]*\})*\}", "", s)

    def sub(m):
        if m.group(1):
            try:
                return bytes.fromhex(m.group(1)).decode("cp1252")
            except ValueError:
                return ""
        w = m.group(2)
        if w in ("par", "line"):
            return "\n"
        if w == "tab":
            return "\t"
        if m.group(3) in ("\\", "{", "}"):
            return m.group(3)
        return ""
    t = _RTF_CTRL.sub(sub, s)
    return re.sub(r"\n{3,}", "\n\n", t).strip() + "\n"


def notice_text(name):
    """The text of one bundled notice, or None. `name` is the listed name (or its file name); nothing else is looked up."""
    d = notices_dir()
    if not d or not isinstance(name, str) or not name or len(name) > 200 or "/" in name or "\\" in name or "\x00" in name:
        return None
    for n in notices():
        if name in (n["name"], n["file"]):
            fp = os.path.join(d, n["file"])
            if os.path.realpath(os.path.dirname(fp)) != os.path.realpath(d):
                return None
            try:
                with open(fp, "rb") as f:
                    raw = f.read(MAX_NOTICE + 1)
            except OSError:
                return None
            txt = raw[:MAX_NOTICE].decode("utf-8", "replace")
            if n["file"].lower().endswith(".rtf") or txt.lstrip().startswith("{\\rtf"):
                txt = _rtf_text(txt)
            return txt
    return None


def _ffmpeg_version():
    try:
        p = meta.tool("ffmpeg")
        if not p:
            return ""
        r = subprocess.run([p, "-version"], capture_output=True, text=True, timeout=10)
        m = re.match(r"ffmpeg version (\S+)", (r.stdout or "").strip())
        return m.group(1) if m else ""
    except Exception:
        return ""


def components():
    with _lock:
        if "c" in _cache:
            return _cache["c"]
    out = [{"name": "Python", "version": platform.python_version()}]
    out.append({"name": "ffmpeg", "version": _ffmpeg_version()})
    try:
        d = decoders.braw_lib()
        v = decoders._fw_version(d) if d else None
    except Exception:
        v = None
    out.append({"name": "Blackmagic RAW", "version": v or ""})
    with _lock:
        _cache["c"] = out
    return out


def info():
    b = _build()
    m = re.search(r"commit=([0-9a-f]{4,40})", b)
    return {"app": app_id(), "version": VERSION, "build": b, "commit": m.group(1) if m else "", "components": components(), "notices": notices()}
