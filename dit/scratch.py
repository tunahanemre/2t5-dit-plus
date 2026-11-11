"""The ONLY place in the package that removes anything (2026-11-08, proxies / dailies).

The package has no delete code on purpose (tests/test_scenarios.py scans for it): media is never erased. A proxy / dailies encode that is stopped or fails leaves a
half-written file of OUR OWN making, and the maintainer's rule for Stop is that it is removed. This module does exactly that and nothing else: it removes a path only when its name
says it is one of our own scratch files, and refuses every other path with a ValueError, whatever the caller asks for:
  * `<name>.part-<pid>.<mov|mp4|mxf>`     the half-written output of an encode (written next to its final name)
  * a file under a `_DIT-PROXIES/` folder ending .mp4 / .list.txt   a player proxy and its join scratch (the player proxy is rebuilt from the source at any time)
  * a file inside a `dit-px-*` / `dit-frame-*` folder   decoded stills for one clip / one frame (RED, ARRI)
  * the queue's pid file
An original, a copy, a report, a dailies output (<name>.mov / .mxf) can never be removed here."""
from __future__ import annotations
import os, re

OURS = (re.compile(r"\.part-\d+\.(mov|mp4|mxf)$"),
        re.compile(r"/_DIT-PROXIES/.+\.(mp4|list\.txt)$"),
        re.compile(r"/00-ASSETs/05-PROXIES/_player/.+\.(mp4|list\.txt)$"),
        re.compile(r"/dit-(px|frame)-[^/]+/[^/]+$"),
        re.compile(r"/queue-pids\.json$"))


def is_ours(path):
    p = os.path.abspath(str(path))
    return ".." not in str(path).split("/") and any(rx.search(p) for rx in OURS)


def drop(path):
    """Remove one scratch file of ours. ValueError for anything else. A missing file is fine."""
    if not is_ours(path):
        raise ValueError("refusing to remove %s: not one of our own scratch files" % path)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


EMPTY_OK = ("_UNRESOLVED", "_DIT-PROXIES", "_DIT-OFFLOADS", "05-PROXIES", "01-DOCs", "DIT-REPORTs", "DIT-HANDOVER")


def drop_empty_dirs(top, only_top=False):
    """Remove EMPTY folders only (2026-11-11, project root migration / _UNRESOLVED lifecycle): `top` (its name must be one of EMPTY_OK) and every empty folder below it, deepest first.
    A folder that holds any file (even a dot file) or a link is kept, and so is every folder above it. Links are never followed. -> the list of folders removed."""
    top = os.path.abspath(str(top))
    if os.path.basename(top) not in EMPTY_OK or os.path.islink(top):
        raise ValueError("refusing to remove folders under %s: not a folder of ours" % top)
    gone = []
    def walk(d, is_top):
        try:
            with os.scandir(d) as it:
                subs = [e.path for e in it if e.is_dir(follow_symlinks=False)]
        except OSError:
            return
        if not only_top:
            for s in sorted(subs):
                walk(s, False)
        try:
            os.rmdir(d)                       # fails (and is ignored) when anything is still inside
            gone.append(d)
        except OSError:
            pass
    walk(top, True)
    return gone


def drop_empty_one(path):
    """Remove ONE folder that is EMPTY and that the migration journal says we created (undo only). Never a link, never a non-empty folder."""
    p = os.path.abspath(str(path))
    if ".." in str(path).split("/") or os.path.islink(p) or not os.path.isdir(p):
        return False
    try:
        os.rmdir(p)
        return True
    except OSError:
        return False


def drop_empty_dir(path):
    """Remove an EMPTY `dit-px-*` / `dit-frame-*` folder of ours (a non-empty one is left alone)."""
    if not re.search(r"/dit-(px|frame)-[^/]+$", os.path.abspath(str(path))):
        raise ValueError("refusing to remove %s: not one of our own scratch folders" % path)
    try:
        os.rmdir(path)
    except OSError:
        pass
