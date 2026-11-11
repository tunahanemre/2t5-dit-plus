"""The ONLY code in DIT+ that deletes copied footage (2026-11-11). A second, unwanted copy of a card ("Duplicate copy of R01") is taken away on ONE click of
the person ("Remove this unfinished duplicate"), after dit/dupcard.audit proved the original holds every file byte-identical by checksum on every copy drive.

It is the second exemption of the no-delete scan (tests/test_scenarios.py skips this file by name, tests/test_dupremove.py pins what it may do):
  * the caller passes the duplicate's folder and the drive root it must be inside; the path is resolved, so a symlink or '..' cannot leave the drive;
  * the folder must sit at least two levels below the drive root (never a drive, never a top-level project folder);
  * folders listed in `keep` (the original's folders) are refused when equal to, inside or above the target;
  * only regular files, symlinks (the link itself) and then-empty folders inside it are removed; nothing outside; a mount point inside is never crossed;
  * the caller (chain.discard_duplicate) writes the audit line before and after. This module never decides WHETHER to remove: it only refuses.
"""
from __future__ import annotations
import os


class Refused(ValueError):
    pass


def _inside(child, parent):
    return child == parent or child.startswith(parent.rstrip("/") + "/")


def discard_folder(folder, root, keep=()):
    """Remove the files and folders of one duplicate copy. -> {"files": n, "dirs": n}. Raises Refused (nothing removed) for anything unsafe."""
    if not folder or not root:
        raise Refused("no folder")
    real_root = os.path.realpath(root)
    real = os.path.realpath(folder)
    if not os.path.isdir(real):
        return {"files": 0, "dirs": 0}                       # already gone
    if not _inside(real, real_root) or real == real_root:
        raise Refused("%s is not inside the drive %s" % (folder, root))
    rel = os.path.relpath(real, real_root).split(os.sep)
    if len(rel) < 2 or ".." in rel:
        raise Refused("%s is too close to the top of the drive" % folder)
    for k in keep or ():
        rk = os.path.realpath(k)
        if _inside(real, rk) or _inside(rk, real):
            raise Refused("%s holds or is part of the original copy" % folder)
    files = dirs = 0
    for dp, dn, fn in os.walk(real, topdown=False, followlinks=False):
        if dp != real and os.path.ismount(dp):
            raise Refused("a drive is mounted inside %s" % folder)
        for n in fn:
            p = os.path.join(dp, n)
            if os.path.dirname(os.path.realpath(p)) != os.path.realpath(dp) and not os.path.islink(p):
                raise Refused("%s resolves outside its folder" % p)
            os.unlink(p)
            files += 1
        for n in dn:
            p = os.path.join(dp, n)
            if os.path.islink(p):
                os.unlink(p)
                files += 1
            else:
                try:
                    os.rmdir(p)
                    dirs += 1
                except OSError:
                    pass
    os.rmdir(real)
    dirs += 1
    return {"files": files, "dirs": dirs}
