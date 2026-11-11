"""Drives that are PHYSICALLY CONNECTED but NOT MOUNTED (feat/copy-dropdowns, 2026-11-11).

The maintainer keeps STUDIO-VAULT-A and STUDIO-ARCHIVE-B connected and unmounted unless he asks. DIT+ used to call them "not plugged in", which is wrong: the disk is there, macOS just has not
mounted the volume. This module sees them (read only) and, on HIS click in the app, mounts one.

Detection: `diskutil list -plist external physical` (the partition table only), then `diskutil info -plist <volume>` for each volume that has no mount point. NO SMART, no health call, no
read of the volume's files. A volume whose NAME is Off limits (or the system / Ignore list for system disks) is dropped from the plist BEFORE anything else is asked about it, and never
reaches the page (A001 is Off limits: it is never described, offered or mounted).

Matching to a known drive: volume UUID first, then the normalised name (alldrives.py does the matching).

Mount: `diskutil mount <volume>`, only from POST /api/drive/mount (the person at the keyboard, audit-logged), never automatically. Camera cards, Off limits drives and the system disk
are refused. Tests: env DIT_UNMOUNTED_SCOPE ("virtual" to see sandbox disk images) and DIT_MOUNT_ROOT (mount under a private folder instead of /Volumes).
"""
from __future__ import annotations
import logging, os, plistlib, re, subprocess, threading, time
from . import audit, guard

log = logging.getLogger("dit.unmounted")
DISKUTIL = "/usr/sbin/diskutil"
TTL = 12.0                                   # seconds between two scans; the page reads the cache, a scan runs in a background thread
_MOUNTABLE_CONTENT = ("Apple_HFS", "Apple_APFS", "Microsoft Basic Data", "Windows_NTFS", "DOS_FAT_32", "DOS_FAT_16", "Microsoft Reserved", "Apple_Boot")
_SKIP_CONTENT = ("EFI", "Apple_partition_map", "Apple_APFS_ISC", "Apple_APFS_Recovery", "Apple_Boot", "Microsoft Reserved", "Apple_Free")
_DEV = re.compile(r"^disk\d+s\d+$")
_cache = {"at": 0.0, "items": [], "busy": False}
_lock = threading.Lock()


def _scope():
    s = os.environ.get("DIT_UNMOUNTED_SCOPE", "external physical").split()
    return s or ["external", "physical"]


def _plist(args, timeout=45):
    try:
        r = subprocess.run([DISKUTIL] + list(args), capture_output=True, timeout=timeout)
        if r.returncode != 0:
            return None
        return plistlib.loads(r.stdout)
    except (subprocess.TimeoutExpired, OSError, ValueError, plistlib.InvalidFileException):
        return None


def _candidates(listing):
    """(device, name, content, size) of every volume in the partition table that has no mount point."""
    out = []
    for disk in (listing or {}).get("AllDisksAndPartitions", []):
        parts = [(p, p.get("Content") or "") for p in disk.get("Partitions", [])] + [(p, "APFS Volume") for p in disk.get("APFSVolumes", [])]
        for part, content in parts:
            dev = part.get("DeviceIdentifier") or ""
            if not _DEV.match(dev) or part.get("MountPoint") or content in _SKIP_CONTENT:
                continue
            if content == "Apple_APFS":                     # the container, not a volume (its volumes are listed under APFSVolumes)
                continue
            out.append((dev, part.get("VolumeName") or "", content, part.get("Size")))
    return out


def never_offer(name):
    """Off limits (never described), the system list, the Drive-copy volume and the STUDIO-SYS-* system drives: never listed, never offered, never mounted from here.
    A drive he set to Ignore is NOT in this list: he may choose it as a backup drive (that choice sets its role)."""
    if not name:
        return False
    return bool(guard.excluded_name(name, include_ignore=False) or guard.is_drive_copy(name) or re.match(r"(?i)^STUDIO-SYS-\d+", name.strip()))      # NOT guard.system_volume_name: that list is only the never-a-card rule and also holds the backup drives (STUDIO-VAULT-A, STUDIO-ARCHIVE-B...)


_blocked_name = never_offer


def scan():
    """Fresh scan -> [{device, name, uuid, fs, size}]. Read only."""
    lst = _plist(["list", "-plist"] + _scope())
    if lst is None:
        raise RuntimeError("diskutil list did not answer")        # NOT "nothing is connected": the caller keeps the last answer (a slow or busy diskutil must never flip a drive to Not plugged in)
    items = []
    for dev, name, content, size in _candidates(lst):
        if _blocked_name(name):                             # dropped before `diskutil info`: an Off limits drive is not even described
            continue
        info = _plist(["info", "-plist", dev], 30)
        if info is None:
            raise RuntimeError("diskutil info did not answer for " + dev)
        if info.get("MountPoint") or info.get("Internal") or info.get("OSInternalMedia"):
            continue
        name = info.get("VolumeName") or name
        if not name or _blocked_name(name) or guard.excluded_uuid(info.get("VolumeUUID"), include_ignore=False):
            continue
        if info.get("FilesystemType") in (None, "", "msdos") and content in ("Microsoft Basic Data",) and not info.get("VolumeUUID"):
            continue
        items.append({"device": dev, "name": name, "uuid": (info.get("VolumeUUID") or "").upper() or None, "fs": info.get("FilesystemType") or content, "size": info.get("TotalSize") or size})
    return items


def _refresh():
    try:
        items = scan()
    except Exception:
        log.exception("unmounted scan")
        items = None
    with _lock:
        if items is not None:
            _cache["items"] = items
        _cache["at"] = time.time()
        _cache["busy"] = False


def snapshot(wait=False):
    """The last scan. A stale cache starts a background scan (the state build never waits for diskutil); wait=True blocks for the first one (tests, the mount route)."""
    with _lock:
        stale = time.time() - _cache["at"] > TTL
        start = stale and not _cache["busy"]
        if start:
            _cache["busy"] = True
    if start:
        if wait:
            _refresh()
        else:
            threading.Thread(target=_refresh, daemon=True).start()
    with _lock:
        return [dict(x) for x in _cache["items"]]


def invalidate():
    with _lock:
        _cache["at"] = 0.0


def match(items, uuid=None, name=None):
    """The unmounted volume that is this known drive: UUID first, then the normalised name."""
    u = (uuid or "").upper()
    if u:
        for x in items:
            if x.get("uuid") == u:
                return x
    if name:
        n = guard._norm(name)
        hit = [x for x in items if guard._norm(x["name"]) == n]
        if len(hit) == 1:
            return hit[0]
    return None


def mount(device, expect_uuid=None, expect_name=None):
    """`diskutil mount <volume>` for a volume that a FRESH scan still shows as connected and unmounted, and whose UUID / name is still the one the person clicked.
    Returns (ok, text). Never called except from the person's click (POST /api/drive/mount)."""
    if not _DEV.match(device or ""):
        return False, "That is not a volume the app can mount."
    invalidate()
    items = None
    for _try in range(2):                                         # a busy Mac can be slow to list its disks: look twice before giving up
        try:
            items = scan(); break
        except RuntimeError:
            continue
    if items is None:
        return False, "macOS did not list the disks in time. Try Mount again."
    with _lock:
        _cache["items"], _cache["at"] = items, time.time()
    hit = next((x for x in items if x["device"] == device), None)
    if not hit:
        return False, "That drive is not waiting to be mounted any more (it is already mounted, or it was unplugged)."
    if expect_uuid and hit.get("uuid") and hit["uuid"] != expect_uuid.upper():
        return False, "The drive on that port changed. Reload the page and choose again."
    if expect_name and not expect_uuid and guard._norm(hit["name"]) != guard._norm(expect_name):
        return False, "The drive on that port changed. Reload the page and choose again."
    cmd = [DISKUTIL, "mount"]
    root = os.environ.get("DIT_MOUNT_ROOT")
    if root:
        mp = os.path.join(root, hit["name"])
        os.makedirs(mp, exist_ok=True)                      # test rig only (DIT_MOUNT_ROOT): diskutil wants the mount point folder to exist
        cmd += ["-mountPoint", mp]
    cmd.append(device)
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=30)
    except subprocess.TimeoutExpired as e:
        invalidate()                                                  # diskutil can be slow to exit while the volume is already up: look again before saying it failed
        try: still = any(x["device"] == device for x in scan())
        except RuntimeError: still = True
        audit.log("drive_mount", name=hit["name"], device=device, ok=not still, note="mounted (diskutil was slow to report)" if not still else str(e)[:120])
        invalidate()
        if still:
            return False, "macOS did not answer in time. Try Mount again."
        return True, "%s is mounted." % hit["name"]
    except OSError as e:
        audit.log("drive_mount", name=hit["name"], device=device, ok=False, note=str(e)[:120])
        return False, "macOS did not answer in time. Try Mount again."
    ok = r.returncode == 0
    note = (r.stderr or r.stdout).decode("utf-8", "replace").strip()[:200]
    audit.log("drive_mount", name=hit["name"], device=device, ok=ok, note=note if not ok else "mounted")
    invalidate()
    if not ok:
        return False, "macOS could not mount %s: %s" % (hit["name"], note or "no reason given")
    return True, "%s is mounted." % hit["name"]
