"""Mount guards and safe folder creation. Nothing here deletes anything.

Rule (offload-safety rules 1+2): a destination is writable only if its device differs from `/` AND a sentinel file
exists on it. A folder is created one level at a time and only BELOW a proven mount root: an unmounted mount point is
a plain directory on the boot disk, which is how 162 GB once filled the internal SSD.
"""
from __future__ import annotations
import os, re, shutil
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


def base_name(n):
    """macOS names a re-plugged volume 'NAME 1', 'NAME 2' when the old mount point lingers; the volume is still NAME."""
    return re.sub(r" \d+$", "", n or "")


def excluded_name(*names):
    """True when any of the names (mount-point basename, VolumeName) is an excluded volume, ignoring the ' N' suffix (audit C2)."""
    return any(base_name(n) in config.EXCLUDED_VOLUMES or n in config.EXCLUDED_VOLUMES for n in names if n)


def system_volume_name(*names):
    return any(base_name(n) in config.SYSTEM_VOLUMES or n in config.SYSTEM_VOLUMES for n in names if n)


def system_sentinel(root):
    """The sentinel of a 2T5 system volume (STUDIO-SYS-01, STUDIO-SYS-04, STUDIO-VAULT-A), or None. Such a volume is never a copy target, whatever it is called."""
    for n in config.OTHER_SENTINELS:
        if os.path.isfile(os.path.join(root, n)):
            return n
    return None


def sentinel_of(root):
    """Only the DIT drive sentinel makes a volume a drive. The 2T5 system sentinels do NOT (they are a reason to refuse)."""
    p = os.path.join(root, config.DRIVE_SENTINEL)
    return config.DRIVE_SENTINEL if os.path.isfile(p) else None


def _mounted(root):
    """Shared part: a real, mounted, non-boot filesystem root. -> reason or None."""
    if not os.path.isdir(root):
        return "not mounted"
    if dev(root) == dev("/"):
        return "on the internal disk (refused as a destination)"
    if not is_mount_root(root):
        return "not a mount point"
    return None


def prove(root):
    """Return None when `root` is a proven COPY TARGET (a DIT-prepared drive), else the reason. A 2T5 system volume (STUDIO-SYS-01, STUDIO-SYS-04, STUDIO-VAULT-A) never is."""
    try:
        why = _mounted(root)
        if why:
            return why
        if excluded_name(os.path.basename(root.rstrip("/"))):
            return "excluded volume (never a card, never a target)"
        if system_sentinel(root):
            return "a 2T5 system volume (it carries %s): never a copy target" % system_sentinel(root)
        if sentinel_of(root) is None:
            return "no drive sentinel (not prepared)"
    except OSError as e:
        return "unreadable (%s)" % e.strerror
    return None


def prove_data(root):
    """Return None when `root` is a proven mounted volume to keep the server's OWN data on (the mini: STUDIO-SYS-01). Mounted, not the boot disk, and carrying a
    sentinel of either kind. This is the data guard, never a copy-target check."""
    try:
        why = _mounted(root)
        if why:
            return why
        if sentinel_of(root) is None and system_sentinel(root) is None:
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
