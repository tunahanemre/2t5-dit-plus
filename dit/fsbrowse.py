"""Folder browse for every "Browse..." button.

  * GET /api/fs/browse?path=  an in-page folder list for a plain browser: {path, parent, dirs:[{name,path}], volumes:[{name,path}]}. Folders only (never a file name, never a
    file's content); hidden (dot) folders are left out; symbolic links are not followed. `volumes` are the MOUNTED volumes a person may pick from (plus Home): a system volume, an
    excluded volume (config.EXCLUDED_VOLUMES / UUIDs) and the drive-copy volume are not listed AND cannot be browsed into by typing their path (403), so the page can never show
    their contents. The list is read-only: nothing is created, written, opened or deleted.
  * POST /api/fs/choose {start}  the NATIVE macOS folder chooser. The chooser belongs to the app window (the Wails shell answers this route itself and shows the dialog);
    a request that reaches this server instead is a plain browser: 501 {unavailable:true}, and the page opens the in-page browser. With DIT_NO_GUI_OPEN=1 (tests, sandboxes)
    no dialog is ever shown: the answer is a mock path (DIT_FS_CHOOSE_MOCK, or `cancel` to answer {cancelled:true})."""
from __future__ import annotations
import os, tempfile
from . import config, guard

MAX_DIRS = 2000


class Protected(Exception):
    pass


def volumes_dir():
    return os.environ.get("DIT_FS_VOLUMES_DIR") or "/Volumes"


def home():
    return os.environ.get("DIT_FS_HOME") or os.path.expanduser("~")


def _hidden_volume(name, path):
    """True for the volumes a person must never reach from here."""
    if str(name).lower() in config.OFF_LIMITS_VOLUMES or os.path.basename(path.rstrip("/")).lower() in config.OFF_LIMITS_VOLUMES:
        return True
    uuid = guard.volume_uuid(path) if config.EXCLUDED_UUIDS else None
    return bool(guard.silent_system(name, os.path.basename(path.rstrip("/")), uuid=uuid))


def volumes():
    """Mounted volumes that may be browsed: mount roots under /Volumes, no symlinks (the boot disk shows up there as a link), no system / excluded / drive-copy volume."""
    out = []
    vd = volumes_dir()
    try:
        names = sorted(os.listdir(vd), key=str.casefold)
    except OSError:
        return out
    for n in names:
        if n.startswith("."):
            continue
        p = os.path.join(vd, n)
        if n.lower() in config.OFF_LIMITS_VOLUMES:                  # off limits: never even stat'ed
            continue
        if os.path.islink(p) or not os.path.isdir(p) or not guard.ismount(p):
            continue
        if _hidden_volume(n, p):
            continue
        out.append({"name": n, "path": p})
    return out


def _check(path):
    """realpath of an allowed folder, or Protected / ValueError / FileNotFoundError."""
    if not isinstance(path, str) or "\0" in path:
        raise ValueError("path is a folder path")
    p = os.path.realpath(os.path.expanduser(path)) if path else os.path.realpath(home())
    if not os.path.isdir(p):
        raise FileNotFoundError("that folder does not exist")
    vd = os.path.realpath(volumes_dir())
    if p == vd:
        return p
    if p.startswith(vd + os.sep):
        name = p[len(vd) + 1:].split(os.sep)[0]
        root = os.path.join(vd, name)
        if _hidden_volume(name, root):
            raise Protected("this drive is protected: its folders are not shown here")
    return p


def browse(path=""):
    p = _check(path)
    vd = os.path.realpath(volumes_dir())
    dirs = []
    if p == vd:
        dirs = [{"name": v["name"], "path": v["path"]} for v in volumes()]
    else:
        try:
            with os.scandir(p) as it:
                for e in it:
                    if e.name.startswith("."):
                        continue
                    try:
                        if e.is_dir(follow_symlinks=False):
                            dirs.append({"name": e.name, "path": e.path})
                    except OSError:
                        continue
        except PermissionError:
            raise Protected("this folder can not be opened (no permission)")
        dirs.sort(key=lambda d: d["name"].casefold())
    parent = os.path.dirname(p) if p != "/" else None
    if parent and p.startswith(vd + os.sep) and parent == vd:
        parent = vd                                               # a volume's parent is the volume list
    vols = [{"name": "Home", "path": os.path.realpath(home())}] + volumes()
    return {"path": p, "parent": parent, "dirs": dirs[:MAX_DIRS], "truncated": len(dirs) > MAX_DIRS, "volumes": vols}


def choose(start=""):
    """-> (status, body)."""
    if os.environ.get("DIT_NO_GUI_OPEN"):
        m = os.environ.get("DIT_FS_CHOOSE_MOCK") or os.path.join(tempfile.gettempdir(), "dit-chosen-folder")
        if m == "cancel":
            return 200, {"cancelled": True, "mock": True}
        return 200, {"path": m, "mock": True}
    return 501, {"error": "The folder chooser belongs to the 2T5 DIT+ window. In a browser, use the folder list instead.", "unavailable": True}
