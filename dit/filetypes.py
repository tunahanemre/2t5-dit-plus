"""Which app opens RAW files from Finder: the user's switch "Open RAW files with 2T5 DIT+ Player by default" (feature/finder-open). OFF by default, never set at install.

Only the RAW types are ever changed (never .mov / .mp4 / .mxf). Turning it on remembers the previous default handler of each type; turning it off puts it back. If no handler
was known (macOS had none), the Player's claim cannot be removed by an app: it is left and the answer says so (Finder > Get Info > Open with > Change All picks another app).
LaunchServices is called through ctypes (CoreServices); tests swap BACKEND for a fake, nothing in the tests touches the real handlers.
"""
from __future__ import annotations
import ctypes, json, os, plistlib, threading

PLAYER_ID = "com.2t5.dit-plus-player"
TYPES = [
    {"uti": "com.blackmagic-design.braw", "label": "Blackmagic RAW (.braw)", "ext": "braw", "fallback": "com.blackmagic-design.braw-player"},
    {"uti": "com.red.r3d", "label": "RED R3D (.r3d)", "ext": "r3d", "fallback": None},
    {"uti": "com.arri.ari", "label": "ARRIRAW (.ari)", "ext": "ari", "fallback": None},
    {"uti": "com.arri.arx", "label": "ARRIRAW (.arx)", "ext": "arx", "fallback": None},
]
ROLE_VIEWER = 0x2
ROLES_ALL = 0xFFFFFFFF
_lock = threading.Lock()


def _dir():
    return os.environ.get("DIT_STANDALONE_DIR") or os.path.join(os.path.expanduser("~"), "Library", "Application Support", "2T5 DIT+")


def _store():
    return os.path.join(_dir(), "finder-open.json")


def _load():
    try:
        with open(_store()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(d):
    os.makedirs(_dir(), exist_ok=True)
    tmp = _store() + ".tmp-%d" % os.getpid()
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1)
    os.rename(tmp, _store())                      # atomic overwrite on macOS (the package bans the replace call: no-delete scan)


class LaunchServices:
    """The real thing (CoreServices through ctypes)."""

    def __init__(self):
        self.cs = ctypes.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
        self.cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cf, cs = self.cf, self.cs
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cs.LSCopyDefaultRoleHandlerForContentType.restype = ctypes.c_void_p
        cs.LSCopyDefaultRoleHandlerForContentType.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        cs.LSSetDefaultRoleHandlerForContentType.restype = ctypes.c_int32
        cs.LSSetDefaultRoleHandlerForContentType.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]

    def _s(self, text):
        return self.cf.CFStringCreateWithCString(None, text.encode(), 0x08000100)

    def get(self, uti):
        s = self._s(uti)
        try:
            r = self.cs.LSCopyDefaultRoleHandlerForContentType(s, ROLE_VIEWER)
        finally:
            self.cf.CFRelease(s)
        if not r:
            return None
        buf = ctypes.create_string_buffer(512)
        ok = self.cf.CFStringGetCString(r, buf, 512, 0x08000100)
        self.cf.CFRelease(r)
        return buf.value.decode() if ok else None

    def set(self, uti, bundle_id):
        s, b = self._s(uti), self._s(bundle_id)
        try:
            return int(self.cs.LSSetDefaultRoleHandlerForContentType(s, ROLE_VIEWER, b))   # the viewer role only: get() reads that role, so restore gives back what was taken
        finally:
            self.cf.CFRelease(s)
            self.cf.CFRelease(b)


BACKEND = None


def backend():
    global BACKEND
    if BACKEND is None:
        BACKEND = LaunchServices()
    return BACKEND


def player_app():
    """Path of the installed 2T5 DIT+ Player.app, or None."""
    cands = [os.environ.get("DIT_PLAYER_APP"), "/Applications/2T5 DIT+ Player.app", os.path.join(os.path.expanduser("~"), "Applications", "2T5 DIT+ Player.app"),
             "/Applications/2T5 DIT+.app/Contents/Resources/2T5 DIT+ Player.app"]
    for p in cands:
        if p and os.path.isfile(os.path.join(p, "Contents", "Info.plist")):
            return p
    return None


def player_bundle_id(app=None):
    app = app or player_app()
    try:
        with open(os.path.join(app, "Contents", "Info.plist"), "rb") as f:
            return plistlib.load(f).get("CFBundleIdentifier") or PLAYER_ID
    except (OSError, TypeError, plistlib.InvalidFileException):
        return PLAYER_ID


def state():
    st = _load()
    app = player_app()
    be = backend()
    rows = []
    for t in TYPES:
        try:
            cur = be.get(t["uti"])
        except Exception:
            cur = None
        rows.append({"uti": t["uti"], "label": t["label"], "handler": cur, "previous": (st.get("previous") or {}).get(t["uti"])})
    for r in rows:
        r["is_player"] = r["handler"] == PLAYER_ID
    held = sum(1 for r in rows if r["is_player"])
    on = bool(st.get("enabled")) and held > 0                      # partly taken back by the user still counts as on, so the next click turns it OFF (not on again)
    return {"enabled": on, "partial": on and held < len(rows), "types": rows, "player_installed": bool(app), "player_bundle_id": PLAYER_ID, "player_app": app, "note": st.get("note")}


def set_enabled(on):
    """-> state() plus {ok, changed}. Raises ValueError (409-style text) when the Player is not installed."""
    with _lock:
        be = backend()
        st = _load()
        if on:
            app = player_app()
            if not app:
                raise ValueError("2T5 DIT+ Player is not installed on this Mac, so it cannot be made the default")
            prev = dict(st.get("previous") or {})
            for t in TYPES:
                cur = be.get(t["uti"])
                if cur not in (None, PLAYER_ID):
                    prev[t["uti"]] = cur                              # whatever the user has now (even if they changed it since last time) is what OFF gives back
                elif t["uti"] not in prev:
                    prev[t["uti"]] = None
                rc = be.set(t["uti"], PLAYER_ID)
                if rc != 0:
                    raise ValueError("macOS refused to set the default for %s (error %d)" % (t["label"], rc))
            _save({"enabled": True, "previous": prev, "note": None})
        else:
            notes = []
            prev = st.get("previous") or {}
            for t in TYPES:
                if be.get(t["uti"]) != PLAYER_ID:
                    continue                                          # somebody else is the default now: not ours to change
                back = prev.get(t["uti"]) or t.get("fallback")
                if back and be.set(t["uti"], back) == 0:
                    continue
                notes.append("%s: no earlier app was known, so macOS keeps the Player; pick another app in Finder (Get Info, Open with, Change All)" % t["label"])
            _save({"enabled": False, "previous": {}, "note": "; ".join(notes) or None})
    return {**state(), "ok": True}
