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


def drop_empty_dir(path):
    """Remove an EMPTY `dit-px-*` / `dit-frame-*` folder of ours (a non-empty one is left alone)."""
    if not re.search(r"/dit-(px|frame)-[^/]+$", os.path.abspath(str(path))):
        raise ValueError("refusing to remove %s: not one of our own scratch folders" % path)
    try:
        os.rmdir(path)
    except OSError:
        pass
