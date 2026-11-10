"""Mount guards and safe folder creation. Nothing here deletes anything.

Rule (offload-safety rules 1+2): a destination is writable only if its device differs from `/` AND a sentinel file
exists on it. A folder is created one level at a time and only BELOW a proven mount root: an unmounted mount point is
a plain directory on the boot disk, which is how 162 GB once filled the internal SSD.
"""
from __future__ import annotations
import os, re, shutil, unicodedata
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


def _norm(n):
    """Comparison form of a volume name (2026-11-09, review sec-3/cd-3, sec-7): Unicode NFKC, case-folded, trimmed, and every trailing macOS duplicate-mount suffix' 1'..' 99'
    removed ('Drive 1 2' is still 'Drive'). Used ONLY to compare against the configured lists; base_name stays the display form."""
    s = unicodedata.normalize("NFKC", n or "").casefold().strip()
    while True:
        t = re.sub(r" ([1-9]\d?)$", "", s)
        if t == s:
            return s
        s = t


def _in_list(n, lst):
    return bool(n) and _norm(n) in {_norm(x) for x in lst}


# ---- ROLES ARE HIS, NOT A LIST (feat/drive-roles-in-app, 2026-11-10) ------------------------------------------------------------------------------------
# No env or code list decides what a drive is any more. Each drive's role is set by him in the app window
# (Camera card / Backup drive / Ignore / Off limits), stored in drive_choice and replicated to the other Mac. The registry below is that table, loaded into memory by
# choice.refresh_registry(): role 'ignore' and 'off_limits' make a drive "excluded" (never a card, never a target, not browsed or exported to); only 'off_limits' means "never even read".
# The env lists (DIT_EXCLUDED_*, DIT_OFF_LIMITS_VOLUMES, DIT_DRIVE_COPY_VOLUME) are read ONCE, by choice.seed_roles(), to give the first defaults; DIT_SYSTEM_VOLUMES and the legacy_* functions
# below are kept only for FORMAT protection and the dedicated-folder rule, which stay independent of roles.
_REG = {"names": {}, "uuids": {}}          # normalised name -> role ; UPPER uuid -> role   (roles: ignore | off_limits)


def set_registry(names, uuids):
    """names / uuids map to (role, is_drive_copy). The Drive-copy volume keeps its OWN lock (drive_copy_enabled, role D): its seeded Ignore row is shown, but the lock decides, so it is never 'excluded' here."""
    _REG["names"], _REG["uuids"] = dict(names), dict(uuids)


def role_of(uuid=None, *names):
    """The excluding role ('ignore' / 'off_limits') the registry holds for this volume, by UUID first, else by name; None when he has not excluded it."""
    u = (uuid or "").upper()
    if u and u in _REG["uuids"]:
        return _REG["uuids"][u][0]
    for n in names:
        if n and _norm(n) in _REG["names"]:
            return _REG["names"][_norm(n)][0]
    return None


def excluded_name(*names, include_ignore=True):
    """True when any of the names (mount-point basename, VolumeName) is a volume he set to Ignore or Off limits (ignoring case, Unicode form and the ' N' suffix). include_ignore=False:
    only Off limits (used by the click that changes a role: an Ignore row must not block the very click that makes it a backup drive)."""
    for n in names:
        if n:
            r = _REG["names"].get(_norm(n))
            if r and not r[1] and (r[0] == "off_limits" or include_ignore):
                return True
    return False


def legacy_excluded_name(*names):
    """The OLD env list, kept ONLY for format protection (driveformat). Never decides a role."""
    return any(_in_list(n, config.EXCLUDED_VOLUMES) for n in names if n)


def system_volume_name(*names):
    """The old DIT_SYSTEM_VOLUMES list: now ONLY the 'never a camera card' rule, the dedicated-folder rule and format protection. It no longer makes a drive a system drive or a non-backup."""
    return any(_in_list(n, config.SYSTEM_VOLUMES) for n in names if n)


SYSTEM_DRIVE_TEXT = "%s is this Mac's system disk or a drive you set to Ignore / Off limits: it is not used as a backup drive. Change its role in the Drives list first."       # Prepare refuses it with this


def drive_copy_enabled():
    """The Drive-copy lock (setting drive_copy_enabled). Unreadable (no database yet) counts as LOCKED."""
    try:
        from . import db
        return bool(db.get_setting("drive_copy_enabled", False))
    except Exception:
        return False


DRIVE_COPY_LOCKED_TEXT = "Drive copy (%s) is off, so this is not a backup drive."


def silent_why(*names, uuid=None):
    """Which list silences this volume: 'system_list', 'excluded_list', 'drive_copy' or 'excluded_uuid', else None. Names and a UUID the caller already has: nothing is read from the volume."""
    if excluded_name(*names):
        return "excluded_list"                      # a drive he set to Off limits (or the seeded Ignore of STUDIO-SYS-01 / STUDIO-SYS-02): kept under the old reason names so audit lines and tests keep their words
    if any(is_drive_copy(n) for n in names if n):
        return "drive_copy"
    if excluded_uuid(uuid):
        return "excluded_uuid"
    return None


def silent_system(*names, uuid=None):
    """True for a volume the app classifies as a system drive WITHOUT ever asking (2026-11-09, post-deploy): a name on the system list, on the excluded list, the
    Drive-copy volume, or an excluded UUID. Name matching is the normalised one (_norm). Independent of drive_choice rows: an answer given earlier changes nothing here."""
    return silent_why(*names, uuid=uuid) is not None


def _is_boot(root):
    """True when root is on the boot disk (its device is the device of /). Names of the macOS system volumes are refused as well."""
    if not root:
        return False
    try:
        return os.path.realpath(root) == "/" or dev(root) == dev("/")
    except OSError:
        return False


def system_refusal(root, *names, uuid=None):
    """The refusal text when this volume is one of the system drives (by any of its names, or by a 2T5 system sentinel at its root), else None.
    The Drive-copy volume (role D) is a backup drive ONLY while its own lock (drive_copy_enabled) is off the table: while the lock is on it is refused with the
    locked text (so target_allowed is False before the click, not an error after it); once switched on it is None and Prepare works as before."""
    dc = next((n for n in names if n and is_drive_copy(n)), None)
    if dc:
        return None if drive_copy_enabled() else DRIVE_COPY_LOCKED_TEXT % base_name(dc)
    if root and not uuid and any(r[0] == "off_limits" for r in _REG["uuids"].values()):
        uuid = volume_uuid(root)
    hit = excluded_name(*names, include_ignore=False) or excluded_uuid(uuid, include_ignore=False) or _is_boot(root)          # Off limits and the boot / internal disk only: Ignore is changed by his click, a 2T5 name or marker is NOT a reason
    if not hit:
        return None
    shown = next((n for n in names if n), None) or os.path.basename((root or "").rstrip("/")) or "This volume"
    return SYSTEM_DRIVE_TEXT % base_name(shown)


def ismount(p):
    """os.path.ismount, as a seam: the tests fake volumes as plain directories and replace this."""
    try:
        return os.path.ismount(p)
    except OSError:
        return False

PROTECTED_DRIVE_TEXT = "This drive is protected on this Mac: nothing is written to it from here"       # the one wording every refusal for the Drive-copy volume uses (no drive names)


def is_drive_copy(name):
    """True for the Drive-copy volume (DIT_DRIVE_COPY_VOLUME), ignoring the ' N' suffix macOS adds when an old mount point lingers (the same name with ' 1' is still that volume)."""
    return bool(name) and bool(config.DRIVE_COPY_VOLUME) and _in_list(name, [config.DRIVE_COPY_VOLUME])


def never_card_reason(root, *names):
    """Why this volume can NEVER be a camera/recorder card (a text), or None. Name patterns (2T5-*, 4TE##/4TEX##), the configured system volumes, and any 2T5 marker file
    at the root (.2t5-dit-drive, .2t5-volume ...; only our own .2t5-card-id is not one). Reads the root listing only."""
    for n in names:
        b = base_name(n)
        if n and config.never_card_name(n, b):
            return "named drive %s" % b
    if system_volume_name(*names):
        return "system volume"
    try:
        for n in os.listdir(root):
            if n.lower().startswith(".2t5-") and n != config.CARD_ID_FILE:
                return "carries the marker %s" % n
    except OSError:
        pass
    return None


def system_sentinel(root):
    """The sentinel file of a 2T5 system volume (any configured system volume), or None. It is NOT a reason to refuse anything by itself (system volumes are refused by Prepare itself, by name; the data volume is refused by name and UUID). Only `.2t5-dit-drive` makes a drive."""
    for n in config.OTHER_SENTINELS:
        if os.path.isfile(os.path.join(root, n)):
            return n
    return None


def volume_uuid(root):
    """The volume UUID of a mounted path, asked from diskutil EVERY time (never cached by device number: a replaced drive can get the same st_dev, audit N2)."""
    try:
        import plistlib, subprocess
        out = subprocess.run(["/usr/sbin/diskutil", "info", "-plist", root], capture_output=True, timeout=10).stdout
        return (plistlib.loads(out).get("VolumeUUID") or "").upper() or None
    except Exception:
        return None


def excluded_uuid(uuid, include_ignore=True):
    r = _REG["uuids"].get((uuid or "").upper())
    return bool(r and not r[1] and (r[0] == "off_limits" or include_ignore))


def legacy_excluded_uuid(uuid):
    """The OLD env list, kept ONLY for format protection (driveformat)."""
    return bool(uuid) and uuid.upper() in config.EXCLUDED_UUIDS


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


def prove(root, uuid_check=True):
    """Return None when `root` is a proven COPY TARGET (a DIT-prepared drive: `.2t5-dit-drive`), else the reason. a system or protected volume (by name or UUID) and the boot disk never are."""
    try:
        why = _mounted(root)
        if why:
            return why
        if excluded_name(os.path.basename(root.rstrip("/"))):
            return "excluded volume (never a card, never a target)"
        if sentinel_of(root) is None:
            return "no drive sentinel (not prepared)"
        if uuid_check and excluded_uuid(volume_uuid(root)):          # uuid_check=False only on the per-file hot path of a running copy (the device id is compared there instead)
            return "excluded volume (never a card, never a target)"
    except OSError as e:
        return "unreadable (%s)" % e.strerror
    return None


def prove_data(root):
    """Return None when `root` is a proven mounted volume to keep the server's OWN data on (a standby Mac's data volume). Mounted, not the boot disk, and carrying a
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


_DIRFLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


def friendly_oserror(e, shown):
    """The reason a folder could not be made, in the words the page shows."""
    import errno
    if e.errno == errno.EROFS:
        return "that drive is read-only"
    if e.errno == errno.ENOSPC:
        return "the drive is full"
    if e.errno in (errno.EACCES, errno.EPERM):
        return "this Mac is not allowed to write there"
    return "%s (%s)" % (shown, e.strerror or "error")


def strict_walk(fd, names, base_dev, shown, created=None):
    """Open (and make where missing) each name below the directory `fd`, one level at a time, with O_NOFOLLOW + O_DIRECTORY and mkdir(dir_fd=): a symlink or a plain file in the
    way is refused, never followed (no check-then-use gap). Existing folders are used as they are (no rename, no re-case). -> the fd of the last folder (the caller closes it)."""
    import errno
    cur = fd
    own = False
    try:
        for n in names:
            try:
                os.mkdir(n, 0o777, dir_fd=cur)
                if created is not None:
                    created.append("/".join(shown + [n]))
            except FileExistsError:
                pass
            except OSError as e:
                raise GuardError(friendly_oserror(e, "/".join(shown + [n])))
            try:
                nfd = os.open(n, _DIRFLAGS, dir_fd=cur)
            except OSError as e:
                try:
                    st = os.lstat(n, dir_fd=cur)
                    import stat as _st
                    if _st.S_ISLNK(st.st_mode):
                        raise GuardError("%s is a shortcut, not a folder" % "/".join(shown + [n]))
                    if not _st.S_ISDIR(st.st_mode):
                        raise GuardError("%s is a file, not a folder" % "/".join(shown + [n]))
                except OSError:
                    pass
                raise GuardError(friendly_oserror(e, "/".join(shown + [n])))
            if os.fstat(nfd).st_dev != base_dev:
                os.close(nfd)
                raise GuardError("%s is another volume, not a folder of this drive" % "/".join(shown + [n]))
            if own:
                os.close(cur)
            cur, own = nfd, True
            shown = shown + [n]
        return cur
    except BaseException:
        if own:
            os.close(cur)
        raise


def strict_mkdirs(root, rel):
    """safe_mkdirs for the folder structure builder: every component is checked without following links, root included. -> (path, [folders newly made])."""
    parts = [s for s in rel.split("/") if s not in ("", ".")]
    if any(s == ".." or "\\" in s or "\x00" in s for s in parts):
        raise GuardError("'..' or a separator in the path")
    try:
        fd = os.open(root, _DIRFLAGS)
    except OSError as e:
        raise GuardError("%s is not a folder this program may use (%s)" % (root, e.strerror))
    created = []
    try:
        last = strict_walk(fd, parts, os.fstat(fd).st_dev, [], created)
        if last != fd:
            os.close(last)
    finally:
        os.close(fd)
    return os.path.join(root, *parts), created


def safe_mkdirs(root, rel, strict=False):
    """Create rel (posix, no '..') below root, one level at a time. Refuses when root is not the mount root it was proven as. strict=True: no link is ever followed (see strict_mkdirs)."""
    if strict:
        return strict_mkdirs(root, rel)[0]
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
