"""The real app icons of the NLEs for the export buttons (UI round 2, 2026-11-09): Resolve, Premiere, Avid, Final Cut.

Read from the installed .app bundles: Contents/Info.plist names the icon file, Contents/Resources/<icon>.icns is converted to a PNG with macOS's own `sips` (a command-line
image tool: no app is launched, nothing is opened on screen, nothing is written into the bundle). The PNG is cached under `<DATA>/nle-icons/` keyed by the bundle path and the
icon file's size + date, so it is cut once. An NLE that is not installed is null: the page keeps its glyph.
GET /api/nle/icons -> {resolve, premiere, avid, fcp}: "/api/nle/icons/<name>.png" or null.
Where to look: DIT_NLE_APP_DIRS (a path-separator list) if set, else /Applications and ~/Applications."""
from __future__ import annotations
import glob, hashlib, os, plistlib, subprocess, threading, time
from . import config

NAMES = ("resolve", "premiere", "avid", "fcp")
# name -> glob patterns relative to an Applications folder; the newest match (sorted) wins
PATTERNS = {
    "resolve": ("DaVinci Resolve/DaVinci Resolve.app", "DaVinci Resolve.app", "DaVinci Resolve Studio/DaVinci Resolve.app"),
    "premiere": ("Adobe Premiere Pro */Adobe Premiere Pro *.app", "Adobe Premiere Pro*.app"),
    "avid": ("Avid Media Composer*/Avid Media Composer*.app", "Avid Media Composer*.app", "Media Composer*.app", "Avid Media Composer*/Media Composer*.app"),
    "fcp": ("Final Cut Pro.app", "Final Cut Pro Trial.app"),
}
SIPS = "/usr/bin/sips"
_cache = {"at": 0.0, "key": None, "val": None}
_lock = threading.Lock()
TTL = 60.0


def roots():
    env = os.environ.get("DIT_NLE_APP_DIRS")
    if env:
        return [d for d in env.split(os.pathsep) if d]
    return ["/Applications", os.path.join(os.path.expanduser("~"), "Applications")]


def find_app(name):
    """The newest installed bundle of this NLE, or None."""
    hits = []
    for r in roots():
        for pat in PATTERNS[name]:
            hits += [p for p in glob.glob(os.path.join(glob.escape(r), pat)) if os.path.isdir(p)]
    return sorted(set(hits))[-1] if hits else None


def icon_file(app):
    """The .icns inside a bundle: the one Info.plist names, else the first .icns in Resources."""
    res = os.path.join(app, "Contents", "Resources")
    try:
        with open(os.path.join(app, "Contents", "Info.plist"), "rb") as f:
            pl = plistlib.load(f)
    except (OSError, ValueError, plistlib.InvalidFileException):
        pl = {}
    nm = pl.get("CFBundleIconFile")
    if nm:
        nm = nm if os.path.splitext(nm)[1] else nm + ".icns"
        p = os.path.join(res, os.path.basename(nm))                      # basename: a plist can not point outside Resources
        if os.path.isfile(p):
            return p
    try:
        found = sorted(x for x in os.listdir(res) if x.lower().endswith(".icns"))
    except OSError:
        return None
    return os.path.join(res, found[0]) if found else None


def _png(name, app):
    icns = icon_file(app)
    if not icns or not os.access(SIPS, os.X_OK):
        return None
    st = os.stat(icns)
    h = hashlib.sha1(("%s|%d|%d" % (app, st.st_size, st.st_mtime_ns)).encode()).hexdigest()[:12]
    out = config.path("nle-icons", "%s-%s.png" % (name, h))
    if os.path.isfile(out):
        return out
    config.makedirs(os.path.dirname(out))
    tmp = "%s.part-%d.png" % (out[:-4], os.getpid())
    try:
        r = subprocess.run([SIPS, "-s", "format", "png", "-Z", "256", icns, "--out", tmp], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0 or not os.path.isfile(tmp) or os.path.getsize(tmp) < 64:
        return None
    os.rename(tmp, out)
    return out


def files():
    """{name: path of the cached PNG or None}. Cached for a minute."""
    key = tuple(roots())
    with _lock:
        if _cache["val"] is not None and _cache["key"] == key and time.time() - _cache["at"] < TTL:
            return _cache["val"]
    out = {}
    for n in NAMES:
        app = find_app(n)
        out[n] = _png(n, app) if app else None
    with _lock:
        _cache.update(at=time.time(), key=key, val=out)
    return out


def reset():
    with _lock:
        _cache.update(at=0.0, key=None, val=None)


def listing():
    return {n: ("/api/nle/icons/%s.png" % n if p else None) for n, p in files().items()}


def file_for(name):
    if name not in NAMES:
        return None
    return files().get(name)
