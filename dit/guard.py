"""Mount guards and safe folder creation. Nothing here deletes anything.

Rule (offload-safety rules 1+2): a destination is writable only if its device differs from `/` AND a sentinel file
exists on it. A folder is created one level at a time and only BELOW a proven mount root: an unmounted mount point is
a plain directory on the boot disk, which is how 162 GB once filled the internal SSD.
"""
from __future__ import annotations
import os, shutil
from . import config


class GuardError(Exception):
    pass


def dev(p):
    return os.stat(p).st_dev


def is_mount_root(p):
    """True when p is the root of a mounted filesystem (its device differs from its parent)."""
    try:
        return dev(p) != dev(os.path.dirname(os.path.abspath(p)) or "/")
    except OSError:
        return False


def sentinel_of(root):
    for n in (config.DRIVE_SENTINEL,) + tuple(config.OTHER_SENTINELS):
        if os.path.isfile(os.path.join(root, n)):
            return n
    return None


def prove(root):
    """Return None when `root` is a proven, mounted, non-boot destination, else the reason."""
    try:
        if not os.path.isdir(root):
            return "not mounted"
        if dev(root) == dev("/"):
            return "on the internal disk (refused as a destination)"
        if not is_mount_root(root):
            return "not a mount point"
        if sentinel_of(root) is None:
            return "no drive sentinel (not prepared)"
    except OSError as e:
        return "unreadable (%s)" % e.strerror
    return None


def free_bytes(p):
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return 0


def safe_mkdirs(root, rel):
    """Create rel (posix, no '..') below root, one level at a time. Refuses when root is not the mount root it was proven as."""
    parts = [s for s in rel.split("/") if s not in ("", ".")]
    if any(s == ".." for s in parts):
        raise GuardError("'..' in path")
    base_dev = dev(root)
    cur = root
    for s in parts:
        cur = os.path.join(cur, s)
        if not os.path.isdir(cur):
            if dev(os.path.dirname(cur)) != base_dev:
                raise GuardError("device changed under %s" % root)
            os.mkdir(cur)
        elif dev(cur) != base_dev:
            raise GuardError("nested mount at %s" % cur)
    return cur


def same_physical_disk(a, b, physical_disk):
    da, db_ = physical_disk(a), physical_disk(b)
    return bool(da) and da == db_
