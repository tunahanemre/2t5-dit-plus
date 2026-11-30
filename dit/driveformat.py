"""Format a BACKUP DRIVE (never a card, unless the owner turned on the card switch). DIT+ spec v2, 2026-11-09 (the Format spec in the engineering specs folder).

CARDS: the setting `card_format_allowed` is OFF by default and then a card is refused exactly as
before. With it ON, a drive whose stored role is Camera card can be formatted ONLY when every gate in card_gates() holds (every clip has 2 checksum-verified copies on 2 different backup drives, the
job is done and safe, no copy is running, nothing new on the card, not protected, not boot/internal, never an Off-limits drive). Every gate is re-checked at arm and again immediately before diskutil.

Rule: a card is never formatted; a backup drive can be, with required warnings and safeguards. Both hold at once: a card is never formatted;
a backup drive can be, behind every safeguard below. The maintainer's binding decisions of 2026-11-09: erase only while 2 verified copies of every clip stay on 2 OTHER physical drives (proven by their
current index), or the project is marked Delivered/Archived with an attestation; a new drive macOS cannot write goes to Disk Utility (this module never erases a whole disk); only a
drive with the DIT+ sentinel or a remembered Backup answer is ever eligible.

THE ONE NARROW ALLOWANCE. This is the only file in the tree that may contain the volume-erase verb, in ONE function (_erase), and tests/test_never_format.py pins that: one
call, one file, one function, and nothing else of the erase family anywhere (whole-disk erase, partition, zero, secure erase, raw device writes). It refuses any camera card.

Order of work for every drive (3.0 of the spec):
  stage 0  facts only (diskutil list / info). A protected drive (the studio's own drives and the Drive copy, listed in the launch file) is recognised here and stopped: it is never opened,
           listed, scanned, stat-ed or indexed by this feature, not even to explain a refusal.
  stage 1  the allowlist (one dot-file name at the root; the remembered answer).
  stage 2  everything that reads: card tells, activity, the copy proof, the fresh index.
Every check is fail closed: an exception, a timeout or an empty read is the refusal check_failed:<name>.
"""
from __future__ import annotations
import hashlib, hmac, json, logging, os, plistlib, re, secrets, socket, subprocess, threading, time, unicodedata
from . import atomicfile, audit, choice, config, db, drive_detect, engine, guard, meta, notify, volumes, sysguard

log = logging.getLogger("dit.driveformat")

DISKUTIL = "/usr/sbin/diskutil"
CAFFEINATE = "/usr/bin/caffeinate"
HDIUTIL = "/usr/bin/hdiutil"
PS = "/bin/ps"
LSOF = "/usr/sbin/lsof"
VERBS_OK = ("info", "list", "unmount", "mount")           # the diskutil verbs used outside the one erase call (a test pins it; the erase call is in _erase and nowhere else)

# ---- what is protected: ALL names come from the launch file (deploy/dit-maintainer.env), none are in the code (public build) ------------------------------------
# DIT_FORMAT_PROTECTED_RE      one regex over drive names (case-insensitive), e.g. the studio families and the archive pattern
# DIT_FORMAT_PROTECTED_NAMES   exact names, comma separated        DIT_FORMAT_PROTECTED_UUIDS   volume UUIDs, comma separated
# DIT_FORMAT_PROTECTED_SERIALS serial prefixes, comma separated    DIT_FORMAT_REQUIRED_EXCLUDED / DIT_FORMAT_REQUIRED_SYSTEM  names the env lists of config must hold on a Mac that may format (R-24)
# They are added to config.EXCLUDED_VOLUMES / SYSTEM_VOLUMES / EXCLUDED_UUIDS / the Drive copy. With ALL of them empty the Mac has no protected list: Format stays OFF (lists_missing)
# and the generic checks (boot disk, internal disks, cards, eligibility) still refuse everything they always refuse.
def _env_list(key):
    return tuple(x.strip() for x in os.environ.get(key, "").split(",") if x.strip())


PROTECTED_NAME_RE = os.environ.get("DIT_FORMAT_PROTECTED_RE", "").strip()
REGEX_BAD = False
try:
    _PROTECTED_RES = [re.compile(PROTECTED_NAME_RE, re.I)] if PROTECTED_NAME_RE else []
except re.error:
    _PROTECTED_RES = []
    REGEX_BAD = True                       # a protected-name regex that does not compile must not silently drop that protection: lists_missing() turns Format off
    logging.getLogger("dit.driveformat").error("DIT_FORMAT_PROTECTED_RE does not compile; Format is OFF until the launch file is fixed")
PROTECTED_NAMES = _env_list("DIT_FORMAT_PROTECTED_NAMES")
PROTECTED_UUIDS = frozenset(x.upper() for x in _env_list("DIT_FORMAT_PROTECTED_UUIDS"))
PROTECTED_SERIAL_PREFIXES: tuple = _env_list("DIT_FORMAT_PROTECTED_SERIALS")
REQUIRED_EXCLUDED = _env_list("DIT_FORMAT_REQUIRED_EXCLUDED")
REQUIRED_SYSTEM = _env_list("DIT_FORMAT_REQUIRED_SYSTEM")

FREE_SLACK_BYTES = 8 * 1024 * 1024            # a GPT disk keeps ~2 MiB for its alignment and backup table; on a tiny sandbox image that is more than 2% of the disk
CARD_SIZE_TELL = 256 * 10**9                # open question 2: a drive this small is refused as "card-sized", sentinel or not
EXFAT_MAX_BYTES = 10 * 10**12                # exFAT is offered up to the size the sandbox runs proved (a 9.9 TB sparse image, B-2)
EXTERNAL_BUSES = ("USB", "Thunderbolt", "FireWire", "PCI-Express")
HELPER_CONTENT = ("EFI", "Apple_partition_map")
APFS_HELPER_VOLUMES = ("preboot", "recovery", "vm", "update", "xarts", "iscpreboot", "hardware")
HOUSEKEEPING = set(config.SKIP_NAMES) | {".Spotlight-V100", ".fseventsd", ".Trashes", ".TemporaryItems", ".DocumentRevisions-V100", ".apdisk", ".VolumeIcon.icns", ".DS_Store", ".com.apple.timemachine.donotpresent"}
HOUSEKEEPING_PREFIX = ("._", ".metadata_never_index")
DEFAULT_CARD_NAMES = {"no name", "untitled", "eos_digital", "canon", "sony", "lumix", "nikon", "gopro", "dji", "disk", "removable", "nonamefat"}
CARD_MEDIA_RE = re.compile(r"\b(SDXC|SDHC|SD card|CFexpress|CFast|CompactFlash|MMC|XQD|Secure Digital|card reader|SD/MMC)\b", re.I)
ERASE_WAIT_S = 900.0                          # past this DIT+ stops waiting (never kills diskutil) and reports "state unknown"
VERIFY_POLL_S = 30.0
FS_CODES = {"JHFS+": "Journaled HFS+", "APFS": "APFS", "ExFAT": "ExFAT"}
FS_WORDS = {"JHFS+": "HFS+ Journaled", "APFS": "APFS", "ExFAT": "exFAT"}
# B-2 (sandbox runs on disk images, 2026-11-09): the volume erase re-formats a data slice as Journaled HFS+ or ExFAT from HFS+, ExFAT or FAT32 on GPT, Apple-map and MBR disks (to 9.9 TB), and an
# APFS volume only as APFS (APFS to another format is refused by macOS, -69618). Any other format over a non-APFS slice (APFS) leaves an EMPTY container with no volume, so it is NOT offered.
# Anything this table does not list is not offered; there is no whole-disk fallback.
ALLOWED_COMBOS = {("GPT", "hfs"): ("JHFS+", "ExFAT"), ("GPT", "exfat"): ("JHFS+", "ExFAT"), ("GPT", "msdos"): ("JHFS+", "ExFAT"),
                  ("APM", "hfs"): ("JHFS+", "ExFAT"), ("APM", "exfat"): ("JHFS+", "ExFAT"), ("APM", "msdos"): ("JHFS+", "ExFAT"),
                  ("MBR", "hfs"): ("JHFS+", "ExFAT"), ("MBR", "exfat"): ("JHFS+", "ExFAT"), ("MBR", "msdos"): ("JHFS+", "ExFAT"),
                  ("GPT", "apfs"): ("APFS",)}
SCHEMES = {"GUID_partition_scheme": "GPT", "Apple_partition_scheme": "APM", "FDisk_partition_scheme": "MBR"}
FS_KINDS = {"hfs": "hfs", "exfat": "exfat", "msdos": "msdos", "apfs": "apfs"}
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,10}\Z")             # \Z, not $: "$" would accept a trailing newline
SUGGEST_RE = re.compile(r"^\d+TEX\d\d$")

# ---- the refusal texts (spec section 9; order: permanent first, then the ones that clear by waiting) ----------------------------------------------------
SYSTEM_TEXT = "This is one of your system drives. DIT+ never formats it."
TEXT = {
    "card_kind": "This looks like a camera card. DIT+ never formats a card. Format it in the camera.",
    "card_layout": "This drive has camera folders on it (%s). DIT+ never formats a camera card. Format it in the camera.",
    "card_remembered": "This drive was used as a camera card before. DIT+ never formats a card.",
    "card_media": "This is memory-card media. DIT+ never formats a card. Format it in the camera.",
    "card_sized": "This drive is as small as a memory card, so DIT+ will not format it. Use Disk Utility if it is a backup drive.",
    "kind_ignore": "You marked this drive Ignore. Change it to Backup drive first.",
    # camera cards, only with Settings -> "Allow formatting camera cards in the app" ON and the drive's role = Camera card (2026-11-10)
    "card_role": "Cards are normally formatted on the camera. To format this one here, mark it as a Camera card in Drives first.",
    "card_off_limits": "This drive is set to Off limits, so the app never reads or formats it. If that is wrong, change its role in Drives.",
    "card_id": "DIT+ cannot tell which card this is (it has no volume ID), so it cannot prove its clips are copied. Format it on the camera.",
    "card_never_copied": "This card has no finished offload in DIT+, so its clips are not backed up. Copy this card first (Offload page), then come back.",
    "card_job_not_done": "The offload of this card is not done and safe yet (%s). Open it on the Offload page and finish or retry it, then come back.",
    "card_copies": "%d clips on this card have fewer than 2 verified copies on 2 different backup drives (for example %s has %d). Plug in a second backup drive and copy this card again, then come back.",
    "card_new_files": "The card holds %d files that were not offloaded, or changed since (for example %s). Copy this card again, then come back.",
    "card_copy_running": "A copy is reading this card. Wait for it to finish, then check again.",
    "protected_name": SYSTEM_TEXT, "protected_uuid": SYSTEM_TEXT, "sentinel": SYSTEM_TEXT, "drive_copy": SYSTEM_TEXT,
    "sibling_protected": "This disk also holds a system volume. DIT+ never formats it.",
    "boot_internal": "This is an internal disk. DIT+ never formats it.",
    "not_external": "DIT+ only formats external drives.",
    "image_mode": "This is a disk image, not a drive.",
    "partition_model": "This disk has more than one partition, or free space DIT+ cannot account for. Format it in Disk Utility.",
    "no_partition_map": "A new drive macOS cannot write to. Initialize it in Disk Utility, then come back.",
    "not_mounted": "The drive is not mounted, or it is read-only or locked. Mount it, then try again.",
    "in_use_job": "A copy is using this drive. Wait for it to finish.",
    "in_use_index": "The drive is being read for its file list. Wait for it to finish.",
    "in_use_app": "%s is using this drive. Close it, then try again.",
    "peer_using": "The other Mac is using this drive. Eject it there first.",
    "project_open": "This drive holds copies for %s, which is not marked Delivered or Archived. Mark it, or finish the project, first.",
    "keep_two": "%d clips would have fewer than 2 copies. Copy them to another drive first, or mark the project Delivered/Archived.",
    "index_fresh": "DIT+ could not read the whole drive, so it cannot show what is on it. Try again.",
    "lists_missing": "Format is off on this Mac: the list of protected drives is not loaded. Ask the person who maintains DIT+.",
    "setting_off": "Format is turned off in Settings.",
    "fenced": "This Mac is fenced. Format on the active Mac.",
    "format_busy": "Another format is in progress.",
    "run_context": "Format cannot run on this Mac: macOS did not allow it.",
    "not_eligible": "Only a drive prepared as a DIT+ backup drive can be formatted here. Prepare it as a backup drive first, or use Disk Utility.",
    "check_failed": "DIT+ could not check %s, so it will not format this drive. Try again, or use Disk Utility.",
    "changed": "The drive changed while you were reviewing. Start again.",
    "archive_failed": "The file list could not be saved and checked, so nothing was erased. Try again.",
    "name_bad": "Use letters, numbers, - and _, up to 11 characters.", "name_taken": "That name is already used by another drive.", "name_protected": "That name belongs to a protected drive.",
    "stale": "Something changed while you were looking. Review again.", "early": "Countdown not finished.",
}
WAITING = {"in_use_job", "in_use_index", "in_use_app", "peer_using", "index_fresh", "format_busy", "card_copy_running"}
ORDER = ["card_kind", "card_layout", "card_remembered", "card_media", "card_sized", "kind_ignore", "card_role", "card_off_limits", "card_id", "card_never_copied", "card_job_not_done", "card_copies", "card_new_files", "sentinel", "not_mounted", "project_open", "keep_two",
         "in_use_job", "in_use_index", "peer_using", "index_fresh", "format_busy", "in_use_app"]


class CheckFailed(Exception):
    """A check could not run: the answer is a refusal (fail closed)."""

    def __init__(self, what):
        super().__init__(what)
        self.what = what


CARD_ALLOW_STEP = " If you want to format this card here: in Drives turn on “Allow formatting camera cards in the app” and mark the drive as a Camera card."
# The next step that fixes a refusal, as a button in the page: {"label", "go"} (go = the page to open). A refusal never leaves the person with a bare "no" (owner, 2026-11-10).
FIX = {"card_kind": ("Open Drives", "drives"), "card_layout": ("Open Drives", "drives"), "card_remembered": ("Open Drives", "drives"), "card_media": ("Open Drives", "drives"), "card_sized": ("Open Drives", "drives"),
       "card_role": ("Open Drives", "drives"), "kind_ignore": ("Open Drives", "drives"), "card_off_limits": ("Open Drives", "drives"),
       "card_never_copied": ("Open Offload", "offload"), "card_job_not_done": ("Open Offload", "offload"), "card_copies": ("Open Offload", "offload"), "card_new_files": ("Open Offload", "offload")}


def hit(code, arg=None, **extra):
    t = TEXT.get(code.split(":")[0], TEXT["check_failed"])
    if code.startswith("check_failed:"):
        t = TEXT["check_failed"] % code.split(":", 1)[1].replace("_", " ")
    elif "%" in t and arg is not None:
        try:
            t = t % arg
        except (TypeError, ValueError):
            t = t.replace("%s", str(arg)).replace("%d", str(arg))
    elif "%" in t:
        t = t.replace("%s", "Something").replace("%d", "Some")
    base = code.split(":")[0]
    if base in ("card_kind", "card_layout", "card_remembered", "card_media", "card_sized"):
        t += CARD_ALLOW_STEP
    fx = FIX.get(base)
    if fx:
        extra = {**extra, "fix": {"label": fx[0], "go": fx[1]}}
    return {"code": code, "text": t, "clears_by_waiting": code in WAITING, **extra}


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


# ---- modes -------------------------------------------------------------------------------------------------------------------------------------------
def images_only():
    """Images-only mode (tests): only a sandbox disk image is ever eligible. Real mode refuses disk images. The two exclude each other."""
    return os.environ.get("DIT_FORMAT_IMAGES_ONLY") == "1"


def sandbox_root():
    """The folder disk images must live in for images-only mode (tests set DIT_FORMAT_SANDBOX_ROOT). No default: with none, images-only mode accepts no image at all."""
    r = os.environ.get("DIT_FORMAT_SANDBOX_ROOT") or os.environ.get("DIT_TEST_ROOT")
    return os.path.realpath(r) if r else ""


# ---- diskutil / hdiutil seams (tests replace these with golden plists; nothing here ever erases) ------------------------------------------------------
def _dsk(verb, *args, timeout=30):
    """One read-only diskutil call (info / list) or the mount-state probe (unmount / mount). -> CompletedProcess or None."""
    try:
        return sysguard.run([DISKUTIL, verb, *args], capture_output=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None


def _plist(verb, target):
    r = None
    for attempt in range(3):                                     # diskutil can answer nothing for a moment while a disk is being (un)mounted: ask again; an empty answer still refuses
        r = _dsk(verb, "-plist", target)
        if r is not None and r.returncode == 0 and r.stdout:
            break
        time.sleep(0.5)
    if r is None or r.returncode != 0 or not r.stdout:
        return {}
    try:
        p = plistlib.loads(r.stdout)
    except Exception:
        return {}
    return p if isinstance(p, dict) else {}


def _diskutil_info(target):
    return _plist("info", target)


def _diskutil_list(whole):
    return _plist("list", whole)


def _hdiutil_images():
    """[{image-path, wholes}] of every attached disk image (hdiutil info). Only used to tell which file stands behind an image disk."""
    p = None
    for _ in range(3):                                           # hdiutil can be slow when many images are attached: ask again before giving up (giving up refuses, it never allows)
        try:
            r = sysguard.run([HDIUTIL, "info", "-plist"], capture_output=True, timeout=60)
            p = plistlib.loads(r.stdout)
            break
        except Exception:
            time.sleep(1)
    if p is None:
        return []
    out = []
    for im in p.get("images", []):
        wholes = set()
        for e in im.get("system-entities", []):
            m = re.match(r"/dev/(disk\d+)", e.get("dev-entry") or "")
            if m:
                wholes.add(m.group(1))
        out.append({"image-path": im.get("image-path") or "", "wholes": wholes})
    return out


def boot_wholes_from_info(info):
    """The physical whole disks behind the boot volume (every APFS physical store, not the first only)."""
    stores = info.get("APFSPhysicalStores") or []
    ws = {drive_detect.whole_disk(s.get("APFSPhysicalStore")) for s in stores}
    ws.add(drive_detect.whole_disk(info.get("DeviceIdentifier")))
    return {w for w in ws if w}


def _boot_disks():
    return boot_wholes_from_info(_diskutil_info("/"))


def _serial_of(mount):
    try:
        return drive_detect.get_disk_info(mount).get("serial_number")
    except Exception:
        return None


# ---- protected drives (stage 0a: names and UUIDs the Hub already holds; nothing is read) ------------------------------------------------------------------
def protected_name(*names):
    for n in names:
        if not n:
            continue
        s = guard._norm(n)
        if any(r.match(s) for r in _PROTECTED_RES) or s in {guard._norm(x) for x in PROTECTED_NAMES}:
            return True
        if guard.legacy_excluded_name(n) or guard.system_volume_name(n):
            return True
    return False


def protected_uuid(uuid, serial=None):
    if uuid and (uuid.upper() in PROTECTED_UUIDS or guard.legacy_excluded_uuid(uuid)):
        return True
    return bool(serial) and any(str(serial).upper().startswith(p.upper()) for p in PROTECTED_SERIAL_PREFIXES if p)


def is_drive_copy_volume(*names):
    return any(guard.is_drive_copy(n) for n in names if n)


def early_protected(names, uuid, serial=None):
    """-> hits. Names/UUID/serial only: no diskutil call, no file test. R-10 first (the most specific text), then R-7, R-8."""
    h = []
    if is_drive_copy_volume(*names):
        h.append(hit("drive_copy"))
    if protected_name(*names):
        h.append(hit("protected_name"))
    if protected_uuid(uuid, serial):
        h.append(hit("protected_uuid"))
    return h


def protected_list_empty():
    """True when this Mac has no protected drive list at all (no format list, no excluded / system / Drive-copy names, no UUIDs)."""
    return not (PROTECTED_NAMES or _PROTECTED_RES or PROTECTED_UUIDS or PROTECTED_SERIAL_PREFIXES or config.EXCLUDED_VOLUMES or config.SYSTEM_VOLUMES or config.EXCLUDED_UUIDS or config.DRIVE_COPY_VOLUME)


def lists_missing():
    """R-24: the protected lists are loaded and hold the NAMED entries the launch file requires. An EMPTY protected list (a public build, a launch file that was not loaded) is 'missing':
    Format stays off. Reading config only."""
    if protected_list_empty():
        return True
    if REGEX_BAD or (PROTECTED_NAME_RE and not _PROTECTED_RES):          # the regex was given but is not in force: fail closed
        return True
    if not (PROTECTED_NAMES or _PROTECTED_RES or PROTECTED_UUIDS or PROTECTED_SERIAL_PREFIXES):       # only the old config lists are filled: the format lists of the launch file are missing
        return True
    if not (REQUIRED_EXCLUDED and REQUIRED_SYSTEM):                       # a half-filled env (the required-name lists unset) must not pass as "all required names present"
        return True
    ex ={guard._norm(x) for x in config.EXCLUDED_VOLUMES}
    sy = {guard._norm(x) for x in config.SYSTEM_VOLUMES} | ex
    if not all(guard._norm(n) in ex for n in REQUIRED_EXCLUDED):
        return True
    if not all(guard._norm(n) in sy for n in REQUIRED_SYSTEM):
        return True
    # 2026-11-10: a protected UUID no longer has to be in an exclusion list (a drive can be a backup drive AND be format-protected). Fail closed on a malformed entry instead.
    return not all(re.fullmatch(r"[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}", u.upper()) for u in PROTECTED_UUIDS)


# ---- facts (stage 0b) -----------------------------------------------------------------------------------------------------------------------------------
def _entry_for(lst, whole):
    for e in lst.get("AllDisksAndPartitions", []) or []:
        if e.get("DeviceIdentifier") == whole:
            return e
    return None


def _norm_part(p):
    return {"id": p.get("DeviceIdentifier"), "content": p.get("Content") or "", "size": int(p.get("Size") or 0), "name": p.get("VolumeName"), "uuid": drive_detect.clean_uuid(p.get("VolumeUUID")), "mount": p.get("MountPoint")}


def facts_from_plists(v, info, winfos, lists, container_list, images, boot):
    """Pure: facts of one volume from the plists. v = the Hub's probe dict, info = diskutil info of the volume, winfos/lists = {physical whole: plist}, container_list = list of the APFS
    container (or None), images = _hdiutil_images(), boot = set of boot wholes. Golden-plist tests feed this directly."""
    dev = info.get("DeviceIdentifier")
    stores = info.get("APFSPhysicalStores") or []
    phys = []
    for s in stores:
        w = drive_detect.whole_disk(s.get("APFSPhysicalStore"))
        if w and w not in phys:
            phys.append(w)
    if not stores:
        w = drive_detect.whole_disk(dev)
        phys = [w] if w else []
    container = drive_detect.whole_disk(dev) if stores else None
    first = (winfos.get(phys[0]) if phys else None) or {}
    ent = _entry_for(lists.get(phys[0]) or {}, phys[0]) if phys else None
    scheme = SCHEMES.get(first.get("Content") or "")
    parts = [_norm_part(p) for p in (ent or {}).get("Partitions", []) or []]
    bare = bool(ent) and not parts
    cap = int(first.get("TotalSize") or (ent or {}).get("Size") or 0)
    bus = first.get("BusProtocol") or info.get("BusProtocol")
    disk_image = bus == "Disk Image"
    backing = None
    if disk_image:
        for im in images or []:
            if (set(phys) | ({container} if container else set())) & im["wholes"]:
                backing = im["image-path"]
    apfs_vols = []
    if container and container_list:
        ce = _entry_for(container_list, container) or {}
        apfs_vols = [{"id": x.get("DeviceIdentifier"), "name": x.get("VolumeName"), "uuid": drive_detect.clean_uuid(x.get("VolumeUUID"))} for x in ce.get("APFSVolumes", []) or []]
    other = []                                   # every slice on the physical disk(s) and every APFS volume: names/UUIDs for the sibling check
    for w in phys:
        e = _entry_for(lists.get(w) or {}, w) or {}
        for p in e.get("Partitions", []) or []:
            other.append(_norm_part(p))
        if e.get("VolumeName"):
            other.append({"id": w, "content": e.get("Content") or "", "size": int(e.get("Size") or 0), "name": e.get("VolumeName"), "uuid": None, "mount": e.get("MountPoint")})
    for x in apfs_vols:
        other.append({"id": x["id"], "content": "APFS Volume", "size": 0, "name": x["name"], "uuid": x["uuid"], "mount": None})
    fs_raw = (info.get("FilesystemType") or "").lower()
    boot_hit = bool(set(phys) & set(boot or ())) or (container is not None and container in set(boot or ()))
    mount = info.get("MountPoint") or v.get("mount")
    locked = bool(info.get("Locked") or (info.get("Encryption") and info.get("FileVault") and not info.get("MountPoint")))
    return {
        "mount": mount, "mount_hub": v.get("mount"), "name": v.get("name"), "volume_name": info.get("VolumeName") if info.get("VolumeName") is not None else v.get("volume_name"),
        "volume_uuid": drive_detect.clean_uuid(info.get("VolumeUUID")) or v.get("volume_uuid"), "serial": v.get("hw_serial"), "device": dev, "whole": phys[0] if phys else None, "wholes": phys, "container": container,
        "capacity": cap, "vol_size": int(info.get("TotalSize") or 0), "fs_name": info.get("FilesystemName"), "fs_kind": FS_KINDS.get(fs_raw), "fs_raw": fs_raw, "scheme": scheme, "scheme_raw": first.get("Content"),
        "bus": bus, "internal": bool(first.get("Internal", info.get("Internal"))), "removable": bool(first.get("Removable") or first.get("RemovableMedia") or info.get("Removable")),
        "ejectable": bool(first.get("Ejectable", info.get("Ejectable"))), "solid_state": first.get("SolidState", info.get("SolidState")), "media_name": first.get("MediaName") or info.get("MediaName") or "",
        "disk_image": disk_image, "image_backing": backing, "partitions": parts, "bare": bare, "apfs_volumes": apfs_vols, "other": other,
        "boot": boot_hit or (mount or "") == "/" or (mount or "").startswith("/System/Volumes"), "mounted": bool(info.get("MountPoint")), "writable": bool(info.get("WritableVolume", False)), "locked": locked,
        "free_beyond": max(0, cap - sum(p["size"] for p in parts)) if parts else 0,
    }


def read_facts(v):
    """Stage 0b: diskutil list/info only. Raises CheckFailed when the plists cannot be read."""
    target = v.get("device") or v.get("mount")
    info = _diskutil_info(target)
    if not info or not info.get("DeviceIdentifier"):
        raise CheckFailed("the drive information")
    stores = info.get("APFSPhysicalStores") or []
    phys = [drive_detect.whole_disk(s.get("APFSPhysicalStore")) for s in stores] or [drive_detect.whole_disk(info.get("DeviceIdentifier"))]
    phys = [p for p in dict.fromkeys(phys) if p]
    winfos, lists = {}, {}
    for w in phys:
        winfos[w], lists[w] = _diskutil_info(w), _diskutil_list(w)
        if not winfos[w] or not lists[w]:
            raise CheckFailed("the partition list")
    container_list = None
    if stores:
        cont = drive_detect.whole_disk(info.get("DeviceIdentifier"))
        container_list = _diskutil_list(cont)
        if not container_list:
            raise CheckFailed("the APFS volumes")
    is_img = info.get("BusProtocol") == "Disk Image" or winfos[phys[0]].get("BusProtocol") == "Disk Image"
    boot = _boot_disks()
    for attempt in range(3):
        f = facts_from_plists(v, info, winfos, lists, container_list, _hdiutil_images() if is_img else [], boot)
        if not (f["disk_image"] and not f["image_backing"]) or attempt == 2:
            break
        time.sleep(1)                                           # an image whose backing file is not listed yet: ask again (not finding it refuses, it never allows)
    f["serial"] = v.get("hw_serial") or _serial_of(f["mount"] or v.get("mount"))
    return f


def identity_of(f):
    """What must be the same at review, arm, run and inside the erase."""
    return {"device": f["device"], "volume_uuid": f["volume_uuid"], "serial": f["serial"], "capacity": f["capacity"], "wholes": list(f["wholes"]), "fs_raw": f["fs_raw"], "name": nfc(f["volume_name"]),
            "mount": f["mount"], "partitions": [(p["id"], p["content"], p["size"]) for p in f["partitions"]]}


# ---- stage 0b checks -------------------------------------------------------------------------------------------------------------------------------------
def settings_hits():
    h = []
    try:
        from . import role
        if lists_missing():
            h.append(hit("lists_missing"))
        if not db.get_setting("drive_format_enabled", True):
            h.append(hit("setting_off"))
        if role.role() == "fenced":
            h.append(hit("fenced"))
    except Exception:
        h.append(hit("check_failed:settings"))
    return h


def stage0b(f, card=False):
    """Facts-only checks after the early protected test passed. Order: R-11 before R-15 (the code is sibling_protected, not partition_model).
    card=True (a Camera-card role with the card switch ON): a card this app protected is mounted READ-ONLY, so "not writable" is not a refusal for it; unmounted and hardware-locked still are."""
    h = []
    for p in f["other"]:
        if p["id"] == f["device"]:
            continue
        nm, uid = p.get("name"), p.get("uuid")
        if is_drive_copy_volume(nm) or protected_name(nm) or protected_uuid(uid):
            h.append(hit("sibling_protected"))
            break
    if f["internal"] or f["boot"]:
        h.append(hit("boot_internal"))
    ext = (not f["internal"]) and (f["bus"] in EXTERNAL_BUSES or (images_only() and f["disk_image"] and f["bus"] == "Disk Image"))
    if not ext:
        h.append(hit("not_external"))
    if images_only():
        sr = sandbox_root()
        ok = bool(sr) and f["disk_image"] and f["image_backing"] and os.path.realpath(f["image_backing"]).startswith(sr + os.sep)
        if not ok:
            h.append(hit("image_mode"))
    elif f["disk_image"]:
        h.append(hit("image_mode"))
    h += _partition_hits(f)
    if not (f["mounted"] and (f["writable"] or card)) or f["locked"]:
        h.append(hit("not_mounted"))
    return h


def _partition_hits(f):
    if f["bare"] or f["scheme"] is None and not f["partitions"]:
        return [hit("no_partition_map")]
    data = [p for p in f["partitions"] if p["content"] not in HELPER_CONTENT]
    bad = False
    if len(data) != 1:
        bad = True
    else:
        p = data[0]
        if f["fs_kind"] == "apfs":
            users = [x for x in f["apfs_volumes"] if (x.get("name") or "").strip().lower() not in APFS_HELPER_VOLUMES]
            bad = p["content"] != "Apple_APFS" or len(users) != 1 or len(f["wholes"]) != 1 or (users and users[0]["id"] != f["device"])
        else:
            bad = p["id"] != f["device"] or p["content"] in ("Apple_CoreStorage", "Apple_RAID", "Apple_RAID_Offline", "Apple_APFS")
    if f["scheme"] is None or f["capacity"] <= 0 or f["free_beyond"] > max(0.02 * f["capacity"], FREE_SLACK_BYTES):      # more than 2% of the disk left over (the GPT's own alignment and backup table, a few MiB, is not "left over")
        bad = True
    return [hit("partition_model")] if bad else []


# ---- stage 1 + 2 reads (root of the drive) ----------------------------------------------------------------------------------------------------------------
class Reads:
    """Everything that looks INSIDE the drive. Only used after stage 0: the tests replace it with a spy to prove a protected drive is never touched."""

    def has(self, mount, name):
        return os.path.exists(os.path.join(mount, name))

    def root_names(self, mount):
        return os.listdir(mount)

    def dot2t5(self, mount):
        return [n for n in os.listdir(mount) if n.lower().startswith(".2t5-") and n not in (config.DRIVE_SENTINEL, config.CARD_ID_FILE)]

    def classify_kind(self, v):
        return volumes.classify(dict(v))[0]

    def card_layout(self, mount, deep):
        """Strict scan, no size escape: a camera folder at the root (one level deeper too when `deep`), a camera-roll name, or a field recorder's WAVs."""
        names = [n for n in os.listdir(mount) if n not in config.SKIP_NAMES and not n.startswith(".")]
        low = {n.lower(): n for n in names}
        subs = {}

        def sub(path_key, path):
            if path_key not in subs:
                try:
                    subs[path_key] = {s.lower(): s for s in os.listdir(path)}
                except OSError:
                    subs[path_key] = {}
            return subs[path_key]

        def marker_at(base_names, base_path):
            for rel, fam in volumes.CAMERA_MARKERS:
                parts = rel.split("/")
                if parts[0].lower() not in base_names:
                    continue
                if len(parts) == 1:
                    return base_names[parts[0].lower()]
                first = base_names[parts[0].lower()]
                inner = sub(os.path.join(base_path, first), os.path.join(base_path, first))
                if parts[1].lower() in inner:
                    return first + "/" + inner[parts[1].lower()]
            return None
        m = marker_at(low, mount)                              # no size escape: a camera folder at the root is a card layout whatever the drive's size
        if m:
            return m
        for n in names:
            if volumes.CAMERA_NAME_RE.search(n):
                return n
        if deep:
            for n in names:
                p = os.path.join(mount, n)
                if os.path.isdir(p):
                    m = marker_at(sub(p, p), p)
                    if m:
                        return n + "/" + m
        fam = volumes.sound_family(mount, depth=config.SOUND_CARD_DEPTH)
        return "recorder files" if fam else None

    def ismount(self, mount):
        return guard.ismount(mount)

    def unmount_probe(self, device, mount, ro=False):
        """R-19, the authoritative test: a NON-force unmount, 3 tries 2 s apart, then the same device is mounted again at once (read-only for a camera card, as the app had it).
        -> ('free'|'busy'|'failed', detail)."""
        last = ""
        mode = "ro" if ro else "rw"
        for i in range(3):
            r = _dsk("unmount", device, timeout=60)
            if r is None:
                return "failed", "diskutil did not answer"
            if r.returncode == 0:
                m = sysguard.run(volumes._mount_cmd(mode, device, mount), capture_output=True, timeout=60)
                if m.returncode != 0 or not guard.ismount(mount):
                    if ro:
                        _dsk("mount", "readOnly", device, timeout=60)
                    else:
                        _dsk("mount", device, timeout=60)
                    if not os.path.isdir(mount) or not guard.ismount(mount):
                        return "failed", "the drive could not be mounted again after the check"
                return "free", ""
            last = (r.stderr or r.stdout).decode("utf-8", "replace").strip()
            if i < 2:
                time.sleep(2)
        return "busy", last

    def apps_on(self, mount):
        """The advisory part of R-19: which app holds files open (lsof). A failure is a refusal. -> (names, problem)."""
        quiet = {"mds", "mds_stores", "mdworker", "mdworker_shared", "fseventsd", "diskarbitrationd", "fskitd", "quicklookuiservice", "distnoted", "sh"}
        try:
            r = subprocess.run([LSOF, "-F", "pc", "--", mount], capture_output=True, timeout=30)
        except (subprocess.TimeoutExpired, OSError) as e:
            return [], type(e).__name__
        if r.returncode not in (0, 1):
            return [], "lsof exit %d" % r.returncode
        me, names, pid = os.getpid(), [], None
        for ln in r.stdout.decode("utf-8", "replace").splitlines():
            if ln.startswith("p"):
                pid = int(ln[1:]) if ln[1:].isdigit() else None
            elif ln.startswith("c") and pid is not None:
                c = ln[1:]
                if c.lower().startswith("mdworker") or c.lower() in quiet:
                    continue
                names.append(("DIT+" if pid == me else c))
        return sorted(set(names)), None

    def scan_totals(self, mount):
        """A fresh walk, stat only, the way the indexer walks (same skips, same device rule). -> (files, bytes, errors)."""
        dev0 = os.stat(mount).st_dev
        n = nb = 0
        self.last_paths = []
        errs = []
        stack = [mount]
        while stack:
            p = stack.pop()
            try:
                with os.scandir(p) as it:
                    ents = list(it)
            except OSError as e:
                errs.append("%s: %s" % (p, e.strerror))
                continue
            for e in ents:
                if engine.skip(e.name):
                    continue
                try:
                    if e.is_symlink():
                        continue
                    st = e.stat(follow_symlinks=False)
                    if e.is_dir(follow_symlinks=False):
                        if st.st_dev == dev0:
                            stack.append(e.path)
                    else:
                        n += 1
                        self.last_paths.append(os.path.relpath(e.path, mount))
                        nb += st.st_size
                except OSError as ex:
                    errs.append("%s: %s" % (e.path, ex.strerror))
        return n, nb, errs


# ---- quarantine + marker (STATE_DIR on the internal disk, never on the drive being formatted; written with replace, nothing is ever removed) ---------------
def _state_file(name):
    return os.path.join(config.STATE_DIR, name)


def _read_json(name, default):
    try:
        with open(_state_file(name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(name, obj):
    """Atomic: temp file, fsync, rename over the target (dit/atomicfile.py). A failure raises (the caller stops: no marker, no erase)."""
    config.makedirs(config.STATE_DIR)
    atomicfile.write_json(_state_file(name), obj)


def marker():
    return _read_json("format-in-progress.json", {})


def quarantined():
    return [q for q in _read_json("format-quarantine.json", {"drives": []}).get("drives", []) if not q.get("resolved")]


def is_quarantined(uuid=None, serial=None):
    for q in quarantined():
        if (serial and choice.usable_serial(serial) and q.get("serial") == serial) or (uuid and q.get("uuid") == uuid):
            return True
    return False


def marker_unresolved():
    m = marker()
    return m.get("state") in ("started", "interrupted")


# ---- the delivery attestation (3.5) ------------------------------------------------------------------------------------------------------------------------
WHERE_KINDS = ("lto", "cloud", "post_house", "other")
WHERE_LABEL = {"lto": "LTO tape ID", "cloud": "Cloud location", "post_house": "Post-house receipt", "other": "Other"}


def delivery_of(project_id):
    """The newest non-withdrawn 'set' row of a project, or None."""
    rows = db.q("SELECT * FROM project_delivery WHERE project_id=? ORDER BY id", (project_id,))
    withdrawn = {r["ref_id"] for r in rows if r["kind"] == "withdraw" and r["ref_id"] is not None}
    live = [r for r in rows if r["kind"] == "set" and r["id"] not in withdrawn]
    return live[-1] if live else None


def delivery_line(r):
    return "DIT+ cannot check this copy. %s %s. %s %s. Entered by %s on %s." % ("Delivered" if r["state"] == "delivered" else "Archived", r.get("on_date") or "", WHERE_LABEL.get(r["where_kind"], r["where_kind"]),
                                                                                  r.get("ref") or "", r["who"], (r["ts"] or "")[:10])


def set_delivery(body, host=None):
    """POST /api/project/delivery. kind set | withdraw. -> the stored row. Raises ValueError with a plain message."""
    kind = body.get("kind") or "set"
    pid = int(body.get("project_id"))
    if not db.one("SELECT 1 FROM project WHERE id=?", (pid,)):
        raise ValueError("no such project")
    who = re.sub(r"\s+", " ", str(body.get("who") or "")).strip()
    if not 2 <= len(who) <= 60:
        raise ValueError("Say who is entering this (2 to 60 characters).")
    ts, ts_utc = db.now(), time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    host = host or socket.gethostname()
    if kind == "withdraw":
        cur = delivery_of(pid)
        if not cur:
            raise ValueError("There is no Delivered/Archived note to withdraw.")
        rid = db.run("INSERT INTO project_delivery(kind,project_id,who,ref_id,note,host,ts,ts_utc) VALUES(?,?,?,?,?,?,?,?)", ("withdraw", pid, who, cur["id"], str(body.get("note") or "")[:500], host, ts, ts_utc))
        audit.log("project_delivery_withdrawn", project_id=pid, ref_id=cur["id"], who=who)
        return db.one("SELECT * FROM project_delivery WHERE id=?", (rid,))
    if kind != "set":
        raise ValueError("kind is set or withdraw")
    state, wk = body.get("state"), body.get("where_kind")
    ref = re.sub(r"\s+", " ", str(body.get("ref") or "")).strip()
    note = str(body.get("note") or "")[:500]
    if state not in ("delivered", "archived"):
        raise ValueError("state is delivered or archived")
    if wk not in WHERE_KINDS:
        raise ValueError("Say where the other copy is: LTO tape ID, Cloud location, Post-house receipt or Other.")
    if not 3 <= len(ref) <= 200:
        raise ValueError("The reference (tape ID, URL or folder, receipt number) is 3 to 200 characters.")
    on_date = str(body.get("on_date") or time.strftime("%Y-%m-%d"))
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", on_date):
        raise ValueError("The date is YYYY-MM-DD.")
    rid = db.run("INSERT INTO project_delivery(kind,project_id,state,where_kind,ref,note,who,on_date,host,ts,ts_utc) VALUES(?,?,?,?,?,?,?,?,?,?,?)", ("set", pid, state, wk, ref, note, who, on_date, host, ts, ts_utc))
    audit.log("project_delivery_set", project_id=pid, state=state, where=wk, ref=ref, who=who, on_date=on_date)
    return db.one("SELECT * FROM project_delivery WHERE id=?", (rid,))


# ---- the ledger of this drive: jobs, copies, the 2-copies rule ---------------------------------------------------------------------------------------------
def drive_rows(f):
    out = []
    if f.get("volume_uuid"):
        out += db.q("SELECT * FROM drive WHERE volume_uuid=?", (f["volume_uuid"],))
    if f.get("serial") and choice.usable_serial(f["serial"]):
        out += [d for d in db.q("SELECT * FROM drive WHERE hw_serial=?", (f["serial"],)) if d["id"] not in {x["id"] for x in out}]
    return out


def ledger(f):
    """[{job, project_id, role, rel_dir, state, card_label, files:[(rel,size,mtime_ns,state)]}] for every job rooted on this drive."""
    from . import chain
    ids = [d["id"] for d in drive_rows(f)]
    if not ids:
        return []
    q = ",".join("?" * len(ids))
    rows = db.q("SELECT j.id job, j.project_id, j.state, j.card_label, jd.role, jd.rel_dir, jd.drive_id FROM job j JOIN job_dest jd ON jd.job_id=j.id WHERE jd.drive_id IN (%s) ORDER BY j.id" % q, ids)
    for r in rows:
        r["open"] = r["state"] in chain.OPEN_STATES
        r["files"] = [(x["rel"], x["size"], x["mtime_ns"], x["state"]) for x in db.q(
            "SELECT jfd.rel, jf.size, jf.mtime_ns, jfd.state FROM job_file_dest jfd JOIN job_file jf ON jf.job_id=jfd.job_id AND jf.rel=jfd.rel WHERE jfd.job_id=? AND jfd.role=?", (r["job"], r["role"]))]
    return rows


def erased_roles():
    return {(r["job_id"], r["role"]) for r in db.q("SELECT job_id, role FROM copy_erased")}


def effective_state(job_id, role, state):
    """The ledger state, unless a copy_erased row covers (job, role): then 'erased' (the table is append-only; the ledger row is never rewritten)."""
    return "erased" if state == "verified" and (job_id, role) in erased_roles() else state


def _wholes_of(v):
    return v.get("whole_disk")


def candidates(ctx, f):
    """Other plugged-in backup drives whose current index can prove a copy: kind drive, a different physical disk, never a protected, Drive-copy, card or quarantined drive."""
    out = []
    for m, v in list(ctx.hub.vols.items()):
        if v.get("kind") != "drive" or m == f["mount"] or m == f.get("mount_hub"):
            continue
        names = (v.get("name"), v.get("volume_name"), os.path.basename(m.rstrip("/")))
        if early_protected(names, v.get("volume_uuid"), v.get("hw_serial")) or guard.silent_system(*names, uuid=v.get("volume_uuid")):
            continue
        if _wholes_of(v) and _wholes_of(v) in f["wholes"]:
            continue
        if is_quarantined(v.get("volume_uuid"), v.get("hw_serial")):
            continue
        out.append({"v": v, "mount": m, "key": ctx.idx.drive_key_for(v), "name": v.get("name"), "whole": _wholes_of(v) or "?" + m, "uuid": v.get("volume_uuid"), "serial": v.get("hw_serial")})
    return out


def _mt_ok(a_ns, b_s):
    if a_ns is None or b_s is None:
        return True
    return abs(int(a_ns) // 10**9 - int(b_s)) <= 2


def find_copies(ctx, f, cands, rel_dir, rel, size, mtime_ns, job_id, erased):
    """The physical disks (other than this one) whose CURRENT index holds this file: same relative path, same size, same modified time. A ledger copy that is erased is not one."""
    have = {}
    base = os.path.basename(rel)
    suffix = "/" + rel
    for c in cands:
        ix = c.setdefault("_ix", None)
        if ix is None:
            ix = {}
            for (path, name, sz, mt) in ctx.idx.current_files(c["key"]):
                ix.setdefault((name, sz), []).append((path, mt))
            c["_ix"] = ix
        for (path, mt) in ix.get((base, size), []):
            if (path == rel or path.endswith(suffix)) and _mt_ok(mtime_ns, mt):
                have[c["whole"]] = c["name"]
                break
    return have


def keep_two(ctx, f, cands):
    """R-21, per project present on the drive. -> {ok, projects:[...], short:[...], copies:{drive name: n}, used_note:[...]}. Satisfied per project by (A) every ledger file having >= 2 counted copies on
    2 different other physical drives that are plugged in now, proven by their current index, or (B) a Delivered/Archived attestation."""
    led = ledger(f)
    erased = erased_roles()
    by_proj = {}
    for r in led:
        by_proj.setdefault(r["project_id"], []).append(r)
    out = {"ok": True, "projects": [], "short": [], "copies": {}, "notes": []}
    for pid, jobs in sorted(by_proj.items()):
        p = db.one("SELECT name FROM project WHERE id=?", (pid,)) or {"name": "project %s" % pid}
        att = delivery_of(pid)
        entry = {"project_id": pid, "project": p["name"], "jobs": len(jobs), "delivery": delivery_line(att) if att else None, "attested": bool(att), "files": 0, "short": 0}
        if att:
            out["notes"].append({"project_id": pid, "line": delivery_line(att), "row": att["id"]})
            out["projects"].append(entry)
            continue
        for r in jobs:
            # the ledger's own opinion of the OTHER copies of this job: a copy that is erased, skipped, pending or failed is not one, even if its drive is plugged in and holds a file of that name
            roles = {c["key"]: _role_of(r["job"], c) for c in cands}
            states = {role: {x["rel"]: x["state"] for x in db.q("SELECT rel, state FROM job_file_dest WHERE job_id=? AND role=?", (r["job"], role))} for role in set(roles.values()) if role}
            for (rel, size, mt_ns, st) in r["files"]:
                if effective_state(r["job"], r["role"], st) != "verified":
                    continue
                entry["files"] += 1
                path_rel = rel
                cs = [c for c in cands if not roles[c["key"]] or (effective_state(r["job"], roles[c["key"]], states[roles[c["key"]]].get(rel)) == "verified")]
                have = find_copies(ctx, f, cs, r["rel_dir"], path_rel, size, mt_ns, r["job"], erased)
                for w, nm in have.items():
                    out["copies"][nm] = out["copies"].get(nm, 0) + 1
                if len(have) < 2:
                    entry["short"] += 1
                    if len(out["short"]) < 50:
                        out["short"].append({"project": p["name"], "job": r["job"], "rel": rel, "copies": len(have), "on": sorted(have.values())})
        if entry["short"]:
            out["ok"] = False
        out["projects"].append(entry)
    out["short_total"] = sum(e["short"] for e in out["projects"])
    return out


def _role_of(job_id, cand):
    """The ledger role (A/B/D) of `job` on candidate drive `cand`, or None when the ledger has no such copy."""
    for d in db.q("SELECT jd.role, dr.volume_uuid, dr.hw_serial FROM job_dest jd JOIN drive dr ON dr.id=jd.drive_id WHERE jd.job_id=?", (job_id,)):
        if (cand.get("uuid") and d["volume_uuid"] == cand["uuid"]) or (cand.get("serial") and choice.usable_serial(cand["serial"]) and d["hw_serial"] == cand["serial"]):
            return d["role"]
    return None


def unknown_files(ctx, f, key):
    """Files on the drive (its fresh index) that lie under no offload folder DIT+ wrote there: no record, no copy. -> (count, bytes, samples)."""
    dirs = [(r["rel_dir"] or "").strip("/") for r in ledger(f) if r.get("rel_dir")]
    n = nb = 0
    samples = []
    for (path, name, sz, mt) in ctx.idx.current_files(key):
        base = path.rsplit("/", 1)[-1]
        if base == config.DRIVE_SENTINEL or base in HOUSEKEEPING or base.startswith(HOUSEKEEPING_PREFIX) or path.split("/", 1)[0] in HOUSEKEEPING or any(path == d or path.startswith(d + "/") for d in dirs if d):
            continue                                   # DIT+'s own drive marker is not footage
        n += 1
        nb += sz or 0
        if len(samples) < 10:
            samples.append(path)
    return n, nb, samples


# ---- the evaluation: stage 0 -> 1 -> 2 -------------------------------------------------------------------------------------------------------------------
def vol_names(v):
    return (v.get("name"), v.get("volume_name"), os.path.basename((v.get("mount") or "").rstrip("/")))


def _step(hits, name, fn):
    """Run one check; an exception, a timeout or an unreadable answer is the refusal check_failed:<name>."""
    try:
        r = fn()
    except Exception as e:                                      # fail closed: a check that cannot run refuses
        log.warning("format check %s failed: %s", name, e)
        hits.append(hit("check_failed:" + name))
        return None
    return r


def eligibility(v, f, rd, card=False):
    """Stage 1: the DIT+ sentinel (one dot-file name at the root), a remembered Backup answer, or a drive this app's own interrupted format quarantined. -> why, or None.
    card=True: the stored role is Camera card and the card switch is ON; that role IS the allowance (the gates come after)."""
    if card:
        return "card"
    if rd.has(f["mount"], config.DRIVE_SENTINEL):
        return "sentinel"
    row = choice.find({**v, "volume_uuid": f["volume_uuid"], "mount": f["mount"]})
    if row and row["role"] == "target":
        return "remembered"
    if is_quarantined(f["volume_uuid"], f["serial"]):
        return "quarantined"
    return None


def peer_state(ctx, f):
    """'none' (no other Mac), 'using' (fresh report: it has this drive in use), 'clear', or 'stale' (unreachable or older than 6 minutes)."""
    fn = getattr(ctx, "peer_override", None)
    if fn:
        return fn(f)
    try:
        from . import dual, node
        if node.slot() < 0 or dual.SYNC is None:
            return "none"
        rows = ctx.idx.peer_drives(include_removed=True)
    except Exception:
        return "stale"
    now = time.time()

    def age(r):
        try:
            return now - time.mktime(time.strptime(r["pulled"], "%Y-%m-%dT%H:%M:%S"))
        except Exception:
            return 10**9
    mine = [r for r in rows if (f["volume_uuid"] and r.get("uuid") == f["volume_uuid"]) or (f["serial"] and choice.usable_serial(f["serial"]) and r.get("serial") == f["serial"])]
    fresh = [r for r in (mine or rows) if age(r) <= 360]
    if mine and any(r.get("attached") for r in mine if age(r) <= 360):
        return "using"
    return "clear" if fresh else "stale"


def _in_use_job(ctx, f):
    from . import chain
    ids = [d["id"] for d in drive_rows(f)]
    states = chain.OPEN_STATES
    q_states = ",".join("?" * len(states))
    if ids:
        q = ",".join("?" * len(ids))
        if db.one("SELECT 1 FROM job j JOIN job_dest jd ON jd.job_id=j.id WHERE jd.drive_id IN (%s) AND j.state IN (%s) LIMIT 1" % (q, q_states), ids + list(states)):
            return True
        for jid in list(getattr(ctx.hub, "running", {})):
            if db.one("SELECT 1 FROM job_dest WHERE job_id=? AND drive_id IN (%s)" % q, [jid] + ids):
                return True
    if f["volume_uuid"] and db.one("SELECT 1 FROM job WHERE state IN (%s) AND source_uuid=? LIMIT 1" % q_states, list(states) + [f["volume_uuid"]]):
        return True
    if f["serial"] and choice.usable_serial(f["serial"]) and db.one("SELECT 1 FROM job WHERE state IN (%s) AND source_serial=? LIMIT 1" % q_states, list(states) + [f["serial"]]):
        return True
    names = {n for n in (f["volume_name"], f["name"], os.path.basename((f["mount"] or "").rstrip("/"))) if n}
    for pj in db.q("SELECT dest_json, preset_json FROM pjob WHERE state IN ('queued','running','paused')"):
        blob = (pj["dest_json"] or "") + (pj["preset_json"] or "")
        if f["mount"] and f["mount"] in blob or any("/Volumes/" + n in blob for n in names):
            return True
    return False


def _in_use_index(ctx, f, key, exempt):
    if not exempt and key in ctx.idx.running:
        return True
    with ctx.idx._c() as c:
        return c.execute("SELECT 1 FROM ix_swap_pending WHERE drive_key=?", (key,)).fetchone() is not None


def _index_fresh(ctx, key, since):
    last = ctx.idx.last_complete(key)
    if not last or not last.get("complete"):
        return False
    if since and (last.get("finished") or "") < since:
        return False
    try:
        note = json.loads(last.get("note") or "{}")
    except ValueError:
        return False
    return not note.get("skipped") and not note.get("errors")


def _card_remembered(v, f):
    row = choice.find({**v, "volume_uuid": f["volume_uuid"], "mount": f["mount"]})
    if row and row["role"] == "card":
        return True
    uid, ser = f["volume_uuid"], f["serial"]
    if uid and (db.one("SELECT 1 FROM drive_choice WHERE role='card' AND volume_uuid=?", (uid,)) or db.one("SELECT 1 FROM job WHERE source_uuid=? LIMIT 1", (uid,)) or db.one("SELECT 1 FROM card WHERE volume_uuid=? LIMIT 1", (uid,))):
        return True
    if ser and choice.usable_serial(ser) and (db.one("SELECT 1 FROM drive_choice WHERE role='card' AND serial=?", (ser,)) or db.one("SELECT 1 FROM job WHERE source_serial=? LIMIT 1", (ser,))):
        return True
    return False


def _card_media(f, sentinel):
    if f["removable"]:
        return True
    if CARD_MEDIA_RE.search(" ".join(x for x in (f["media_name"], f["bus"] or "") if x)):
        return True
    tells = 0
    nm = (f["volume_name"] or "").strip().lower()
    if nm in DEFAULT_CARD_NAMES:
        tells += 1
    if f["scheme"] == "MBR" and f["fs_kind"] in ("exfat", "msdos"):
        tells += 1
    if not sentinel:
        tells += 1
    return tells >= 2


# ---- camera cards: the opt-in (2026-11-10) -------------------------------------------------------------------------------------------------------------
CARD_LIVE_DEADLINE_S = 60.0                    # the live look at the card's files; past this the card is refused (never "probably fine")
CARD_LIVE_CAP = 300000
CARD_RUNNING = ("queued", "running", "paused")   # an offload of the card that is in motion; any other not-done state is "not done and safe"
CARD_COPY_ROLES = ("A", "B")                 # the two backup-drive copies; D is the Drive copy (cloud), which never counts here


def card_format_on():
    """The Settings switch "Allow formatting camera cards in the app". Anything but a real True (a missing key, a string, an unreadable setting) is OFF."""
    try:
        return db.get_setting("card_format_allowed", False) is True
    except Exception:
        return False


def card_mode_of(v, f):
    """(on, row): the switch is ON and the STORED role of this volume is Camera card. A role cannot be guessed from a look-alike; an unreadable answer is "not card mode", which refuses."""
    if not card_format_on():
        return False, None
    try:
        row = choice.find({**v, "volume_uuid": f["volume_uuid"], "mount": f["mount"]})
    except Exception:
        return False, None
    return bool(row and row["role"] == "card"), row


def _phys_key(d):
    """One key per physical backup drive: the reader/bridge serial when it names one drive, else the volume UUID, else the drive row."""
    ser = d.get("hw_serial")
    if ser and choice.usable_serial(ser):
        return "s:" + ser
    if d.get("volume_uuid"):
        return "u:" + str(d["volume_uuid"]).upper()
    return "d:%s" % d.get("did")


def _verified_copies(job_id, erased):
    """{rel: {physical drive key: drive name}} for one job: only a copy that is checksum-verified (state verified, a stored hash that equals the source hash when there is one),
    on a backup-drive row, role A or B, not flipped to erased, and not marked by a failed re-verify."""
    src = {r["rel"]: r["src_hash"] for r in db.q("SELECT rel, src_hash FROM job_file WHERE job_id=?", (job_id,))}
    out = {}
    for d in db.q("SELECT jfd.rel, jfd.role, jfd.hash, jd.reason, dr.id did, dr.name, dr.volume_uuid, dr.hw_serial FROM job_file_dest jfd "
                  "JOIN job_dest jd ON jd.job_id=jfd.job_id AND jd.role=jfd.role LEFT JOIN drive dr ON dr.id=jd.drive_id "
                  "WHERE jfd.job_id=? AND jfd.state='verified' AND jfd.role IN ('A','B')", (job_id,)):
        if d["role"] not in CARD_COPY_ROLES or (job_id, d["role"]) in erased or d["did"] is None or not d["hash"]:
            continue
        if (d["reason"] or "").startswith("re-verify found"):
            continue
        if src.get(d["rel"]) and src[d["rel"]] != d["hash"]:
            continue
        out.setdefault(d["rel"], {})[_phys_key(d)] = d["name"]
    return out


def card_gates(ctx, f, v, row, live):
    """The gates of a card format (all of them, never the first only). -> (perm_hits, wait_hits, info).
      role        the STORED role is Camera card (the caller; `row`)                                  card_role / kind_ignore
      off limits  never an Off-limits drive (the stored role, its UUID, or the launch-file list: that is where a studio's own private drives are named)              card_off_limits
      identity    the card has a volume UUID, so its offloads can be found                              card_id
      offloaded   at least one offload of this card exists                                               card_never_copied
      job safe    every offload of this card is done and not marked unsafe                               card_job_not_done
      not running no offload of this card is running                                                      card_copy_running (waiting)
      2 copies    every clip: >= 2 checksum-verified copies on 2 different backup drives                  card_copies
      nothing new `live`: the card as it is now holds no file the offloads do not cover                    card_new_files
    The protected lists, the boot/internal disks and the mount come from the callers (early_protected, stage0b)."""
    perm, wait = [], []
    info = {"volume": nfc(f["volume_name"] or ""), "uuid": f["volume_uuid"], "serial": f["serial"], "jobs": [], "card_ids": [], "clips": 0, "files": 0, "bytes": 0, "drives": [], "labels": [], "projects": []}
    names = [f["volume_name"], f["name"], os.path.basename((f["mount"] or "").rstrip("/")), v.get("name")]
    off = [nfc(n).strip().casefold() for n in names if n]
    listed = set(getattr(config, "OFF_LIMITS_VOLUMES", ()) or ())
    marked = False
    try:
        marked = bool(f["volume_uuid"] and db.one("SELECT 1 FROM drive_choice WHERE role='off_limits' AND volume_uuid=?", (f["volume_uuid"],)))
    except Exception:
        perm.append(hit("check_failed:off_limits"))
    if any(n in listed for n in off) or marked or (row and row["role"] == "off_limits"):
        perm.append(hit("card_off_limits"))
        return perm, wait, info                     # an off-limits drive is not read any further
    if not f["volume_uuid"]:
        perm.append(hit("card_id"))
        return perm, wait, info
    jobs = _step(perm, "card_jobs", lambda: db.q("SELECT * FROM job WHERE source_uuid=? ORDER BY id", (f["volume_uuid"],)))
    if jobs is None:
        return perm, wait, info
    jobs = [j for j in jobs if j["state"] not in ("cancelled", "canceled")]
    if not jobs:
        perm.append(hit("card_never_copied"))
        return perm, wait, info
    info["jobs"] = [j["id"] for j in jobs]
    info["card_ids"] = sorted({j["card_id"] for j in jobs if j.get("card_id")})
    info["labels"] = sorted({j["card_label"] for j in jobs if j.get("card_label")})
    run_ids = {j["id"] for j in jobs if j["state"] in CARD_RUNNING}
    run_ids |= {j["id"] for j in jobs if j["id"] in set(getattr(ctx.hub, "running", {}) or {})}
    if run_ids:
        wait.append(hit("card_copy_running"))
    bad = [j for j in jobs if j["id"] not in run_ids and (j["state"] != "done" or j.get("unsafe"))]
    if bad:
        perm.append(hit("card_job_not_done", "unsafe" if bad[0]["state"] == "done" else bad[0]["state"]))
    good = [j for j in jobs if j["state"] == "done" and not j.get("unsafe")]
    erased = erased_roles()
    cover = {}                                                    # rel -> [(size, mtime_ns, {drive key: name} for the best job)]
    for j in good:
        copies = _step(perm, "card_copies", lambda j=j: _verified_copies(j["id"], erased))
        if copies is None:
            return perm, wait, info
        for r in db.q("SELECT rel, size, mtime_ns FROM job_file WHERE job_id=?", (j["id"],)):
            cover.setdefault(r["rel"], []).append((r["size"], r["mtime_ns"], copies.get(r["rel"], {})))
        pj = db.one("SELECT name FROM project WHERE id=?", (j["project_id"],))
        if pj and pj["name"] not in info["projects"]:
            info["projects"].append(pj["name"])
    files = None
    if live:
        try:
            files = engine.list_source(f["mount"], [], deadline=time.time() + CARD_LIVE_DEADLINE_S, cap=CARD_LIVE_CAP)
        except (engine.ListUnfinished, engine.SourceLost, OSError) as e:
            perm.append(hit("check_failed:card_files"))
            log.warning("card files: %s", e)
            return perm, wait, info
    else:
        files = [(rel, c[0][0], c[0][1]) for rel, c in cover.items()]
    short, new, seen_drives = [], [], {}
    for rel, size, mt in files:
        mine = [c for c in cover.get(rel, []) if c[0] == size and (c[1] is None or mt is None or c[1] == mt)]
        if not mine:
            new.append(rel)
            continue
        best = max(mine, key=lambda c: len(c[2]))
        if len(best[2]) < 2:
            short.append({"rel": rel, "copies": len(best[2]), "on": sorted(best[2].values())})
        for k, nm in best[2].items():
            seen_drives[k] = nm
        info["bytes"] += size or 0
        info["files"] += 1
        if meta.is_media(rel):
            info["clips"] += 1
    info["drives"] = sorted(set(seen_drives.values()))
    if short:
        perm.append(hit("card_copies", (len(short), os.path.basename(short[0]["rel"]), short[0]["copies"]), short=short[:50]))
    if new and live:
        perm.append(hit("card_new_files", (len(new), os.path.basename(new[0])), new=new[:50]))
    return perm, wait, info


def evaluate(ctx, v, rd=None, *, probe_busy=False, since=None, exempt_index=False, session_id=None, with_index=True):
    """The whole decision for one volume. -> {stage, hits, facts, eligible, ticks, keep, key, peer}. `hits` is empty only when Format may be offered.
    Stage 0 (facts only) stops everything on a protected drive: nothing of that drive is read. Stage 2 collects every hit (the order is permanent first, then the ones that clear by waiting)."""
    rd = rd or Reads()
    out = {"stage": 0, "hits": [], "facts": None, "eligible": None, "ticks": [], "keep": None, "key": None, "peer": None}
    early = early_protected(vol_names(v), v.get("volume_uuid"), v.get("hw_serial"))
    if early:
        out["hits"] = early
        return out
    try:
        f = read_facts(v)
    except CheckFailed as e:
        out["hits"] = [hit("check_failed:" + e.what.replace(" ", "_"))]
        return out
    except Exception:
        out["hits"] = [hit("check_failed:the_drive_information")]
        return out
    out["facts"] = f
    again = early_protected((f["volume_name"], f["name"], os.path.basename((f["mount"] or "").rstrip("/"))), f["volume_uuid"], f["serial"])
    card_mode, card_row = card_mode_of(v, f)             # the switch is ON and the STORED role is Camera card; otherwise everything below is exactly what it was before cards were allowed
    out["card_mode"] = card_mode
    h0 = again + settings_hits() + stage0b(f, card=card_mode)
    if getattr(ctx, "selftest_blocks", None) and ctx.selftest_blocks():
        h0.append(hit("run_context"))
    if h0:
        out["hits"] = h0
        return out
    out["stage"] = 1
    hits = []
    elig = _step(hits, "eligibility", lambda: eligibility(v, f, rd, card=card_mode))
    if hits:
        out["hits"] = hits
        return out
    if not elig:
        crow = _step([], "choice", lambda: choice.find({**v, "volume_uuid": f["volume_uuid"], "mount": f["mount"]}))
        h = hit("not_eligible")                                         # the code stays as it was; a stored Camera card also gets the way to allow it
        if crow and crow["role"] == "card":
            h = {**h, "text": TEXT["card_remembered"] + CARD_ALLOW_STEP, "fix": {"label": "Open Drives", "go": "drives"}}
        out["hits"] = [h]
        return out
    out["eligible"] = elig
    out["stage"] = 2
    mount, key = f["mount"], ctx.idx.drive_key_for({**v, "volume_uuid": f["volume_uuid"] or v.get("volume_uuid")})
    out["key"] = key
    sentinel = elig == "sentinel"
    perm, wait = [], []
    # permanent: a camera card or look-alike, then the markers
    kind = (not card_mode) and _step(perm, "card_kind", lambda: rd.classify_kind({**v, "mount": mount, "volume_uuid": f["volume_uuid"], "capacity": f["capacity"], "internal": f["internal"], "disk_image": f["disk_image"]}) == "card" or rd.has(mount, config.CARD_ID_FILE))
    if kind:
        perm.append(hit("card_kind"))
    lay = None if card_mode else _step(perm, "card_layout", lambda: rd.card_layout(mount, deep=not sentinel))
    if lay:
        perm.append(hit("card_layout", lay))
    if not card_mode and _step(perm, "card_remembered", lambda: _card_remembered(v, f)):
        perm.append(hit("card_remembered"))
    if not f["disk_image"] and not card_mode:                    # an image has no bus / removable truth: those tells are covered by the golden-plist tests instead (10.0)
        if _step(perm, "card_media", lambda: _card_media(f, sentinel)):
            perm.append(hit("card_media"))
        if 0 < f["capacity"] <= CARD_SIZE_TELL and f["ejectable"]:
            perm.append(hit("card_sized"))
    row = _step(perm, "choice", lambda: choice.find({**v, "volume_uuid": f["volume_uuid"], "mount": mount}))
    if row and row["role"] in ("ignore", "off_limits"):
        perm.append(hit("kind_ignore"))
    if not card_mode and card_format_on() and row is None and any(h["code"] in ("card_kind", "card_layout", "card_remembered", "card_media", "card_sized") for h in perm):
        perm.append(hit("card_role"))                                  # the switch is ON but nobody said this is a card: say how
    sm = _step(perm, "system_marker", lambda: rd.dot2t5(mount))
    if sm or (card_mode and _step(perm, "system_marker", lambda: rd.has(mount, config.DRIVE_SENTINEL))):
        perm.append(hit("sentinel"))                                   # a DIT+ backup drive is never a card, whatever its stored role says
    if _step(perm, "mount_root", lambda: not rd.ismount(mount)):
        perm.append(hit("not_mounted"))
    # projects on it
    ids = [] if card_mode else [d["id"] for d in drive_rows(f)]      # a card holds no copies of anyone, so no project "is on" it
    def open_projects():
        if not ids:
            return []
        q = ",".join("?" * len(ids))
        return [r for r in db.q("SELECT DISTINCT p.id, p.name FROM drive_assign a JOIN project p ON p.id=a.project_id WHERE a.drive_id IN (%s)" % q, ids) if not delivery_of(r["id"])]
    for pr in _step(perm, "projects", open_projects) or []:
        perm.append(hit("project_open", pr["name"]))
    cands = [] if card_mode else (_step(perm, "other_drives", lambda: candidates(ctx, f)) or [])
    keep = None
    if with_index and not card_mode:
        keep = _step(perm, "copies", lambda: keep_two(ctx, f, cands))
        if keep and not keep["ok"]:
            perm.append(hit("keep_two", keep["short_total"], short=keep["short"]))
    out["keep"], out["cands"] = keep, cands
    out["card"] = None
    if card_mode:                                              # a card is judged by its own gates, never by the backup-drive copy rule
        cp, cw, cinfo = card_gates(ctx, f, v, card_row, live=with_index)
        perm += cp
        wait += cw
        out["card"] = cinfo
    # waiting
    if _step(wait, "jobs", lambda: _in_use_job(ctx, f)):
        wait.append(hit("in_use_job"))
    if _step(wait, "index_state", lambda: _in_use_index(ctx, f, key, exempt_index)):
        wait.append(hit("in_use_index"))
    ps = _step(wait, "other_mac", lambda: peer_state(ctx, f)) or "stale"
    out["peer"] = ps
    if ps == "using":
        wait.append(hit("peer_using"))
    if with_index and not _step(wait, "index", lambda: _index_fresh(ctx, key, since)):
        wait.append(hit("index_fresh"))
    busy = ctx.busy_for(session_id, f) if hasattr(ctx, "busy_for") else False
    if busy:
        wait.append(hit("format_busy"))
    if probe_busy and not perm and not wait:                  # a drive already known to be busy is reported, never probed with an unmount
        names, problem = _step(wait, "apps", lambda: rd.apps_on(mount)) or ([], "x")
        if problem:
            wait.append(hit("check_failed:apps"))
        else:
            probe = (lambda: rd.unmount_probe(f["device"], mount, ro=True)) if card_mode else (lambda: rd.unmount_probe(f["device"], mount))      # a card goes back READ-ONLY, as the app had it
            st, detail = _step(wait, "unmount", probe) or ("failed", "")
            if st == "busy":
                wait.append(hit("in_use_app", names[0] if names else "Something"))
            elif st == "failed":
                wait.append(hit("check_failed:unmount"))
    # ticks
    ticks = []
    if ps == "stale":
        ticks.append({"id": "peer_unknown", "n": 1, "text": "The other Mac cannot be reached. I checked that nobody uses this drive there."})
    if card_mode and out.get("card") and out["card"].get("jobs"):
        c = out["card"]
        ticks.append({"id": "card_clips", "n": 3, "clips": c["clips"], "files": c["files"], "text": "Erase card %s: %s%s. Each has 2 verified copies, on %s." % (
            c["volume"] or "Untitled", "%s clip%s" % (format(c["clips"], ","), "" if c["clips"] == 1 else "s"), "" if c["files"] == c["clips"] else " (%s files)" % format(c["files"], ","), " and ".join(c["drives"]) or "other drives")})
    if with_index and not card_mode:
        un = _step(wait, "unknown_files", lambda: unknown_files(ctx, f, key))
        if un and un[0]:
            out["unknown"] = {"files": un[0], "bytes": un[1], "samples": un[2]}
            txt = ("%s files here (%s) have no backup in DIT+. I know they will be gone." % (format(un[0], ","), human_bytes(un[1]))) if un[0] != 1 else \
                  ("1 file here (%s) has no backup in DIT+. I know it will be gone." % human_bytes(un[1]))
            ticks.append({"id": "unknown_files", "n": 2, "text": txt, "files": un[0], "bytes": un[1]})
    out["ticks"] = ticks
    perm.sort(key=lambda h: ORDER.index(h["code"]) if h["code"] in ORDER else 0)
    out["hits"] = perm + wait
    return out


def human_bytes(n):
    n = float(n or 0)
    for u in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1000 or u == "TB":
            return "%d %s" % (n, u) if u == "bytes" else ("%.2f %s" % (n, u) if n < 10 else "%.1f %s" % (n, u) if n < 100 else "%d %s" % (n, u))
        n /= 1000.0


# ---- names, choices ---------------------------------------------------------------------------------------------------------------------------------------
def taken_names(ctx, own=None):
    names = set()
    try:
        with ctx.idx._c() as c:
            for t, col in (("ix_drive", "name"), ("px_drive", "name"), ("ix_archive", "drive_name"), ("ix_format", "new_name"), ("px_format", "new_name")):
                names |= {r[0] for r in c.execute("SELECT %s FROM %s" % (col, t)) if r[0]}
    except Exception:
        pass
    names |= {r["name"] for r in db.q("SELECT name FROM drive WHERE name IS NOT NULL")}
    for v in list(ctx.hub.vols.values()):
        names |= {n for n in vol_names(v) if n}
    own_n = guard._norm(own) if own else None
    return {guard._norm(n) for n in names if n} - ({own_n} if own_n else set())


def project_guess(ctx, f):
    """Prefill for "This drive was used for:": the project of the newest job rooted on this drive, else the project it is assigned to, else the index's own guess (a copy that went to a volume of this name)."""
    led = ledger(f)
    if led:
        r = db.one("SELECT name FROM project WHERE id=?", (led[-1]["project_id"],))
        if r:
            return r["name"]
    ids = [d["id"] for d in drive_rows(f)]
    if ids:
        r = db.one("SELECT p.name FROM drive_assign a JOIN project p ON p.id=a.project_id WHERE a.drive_id IN (%s) ORDER BY a.created DESC LIMIT 1" % ",".join("?" * len(ids)), ids)
        if r:
            return r["name"]
    try:
        return ctx.idx.guess_project({"name": f["volume_name"] or f["name"]})
    except Exception:
        return None


def suggest_name(f, taken):
    """Keep a name that already follows his style (<TB>TEX<NN>); else round(physical disk size / 1 TB) + TEX + the next free NN. Below 0.9 TB: no suggestion."""
    cur = nfc(f["volume_name"] or "")
    if SUGGEST_RE.match(cur):
        return cur
    if f["capacity"] < 0.9 * 10**12:
        return None
    tb = int(round(f["capacity"] / 10**12))
    for n in range(1, 100):
        cand = "%dTEX%02d" % (tb, n)
        if guard._norm(cand) not in taken:
            return cand
    return None


def name_problem(name, f, taken):
    if not isinstance(name, str) or not NAME_RE.match(name):
        return "name_bad"
    if protected_name(name):
        return "name_protected"
    n = guard._norm(name)
    if n == "untitled" or n in taken:
        return "name_taken"
    return None


def choices_for(f, taken, card=False):
    kind, scheme = f["fs_kind"], f["scheme"]
    allowed = ALLOWED_COMBOS.get((scheme, kind), ())
    if card:
        allowed = tuple(c for c in allowed if c == "ExFAT")                  # a camera card is only offered exFAT (cameras do not read HFS+ or APFS)
    out = []
    rot = f.get("solid_state") is False
    for code, label, help_ in (("JHFS+", "HFS+ Journaled", "Mac OS Extended (Journaled). Mac only. Recommended: your standard for backup drives."),
                               ("APFS", "APFS", "APFS. Mac only. Not recommended for a spinning hard disk." if rot else "APFS. Mac only."),
                               ("ExFAT", "exFAT", "exFAT. Mac and Windows. No journal: a pulled cable can damage it.")):
        why = None
        if card and code != "ExFAT":
            why = "A camera card is formatted as exFAT here. Cameras do not read %s." % label
        elif code not in allowed:
            if kind == "apfs":
                why = "This is an APFS drive. macOS can only erase it as APFS without erasing the whole disk, which DIT+ never does. Change the format in Disk Utility."
            elif code == "APFS":
                why = "APFS can only replace an APFS volume. To change this drive to APFS, use Disk Utility."
            else:
                why = "DIT+ cannot erase this drive as %s." % label
        elif code == "ExFAT" and f["capacity"] > EXFAT_MAX_BYTES:
            why = "exFAT is not offered above %s on this build." % human_bytes(EXFAT_MAX_BYTES)
        out.append({"id": code, "label": label, "help": help_, "enabled": why is None, "why_disabled": why, "default": False, "warning": ("A spinning hard disk: APFS is not recommended." if code == "APFS" and rot and why is None else None)})
    en = [c for c in out if c["enabled"]]
    pick = next((c for c in en if c["id"] == "JHFS+"), en[0] if en else None)
    if pick:
        pick["default"] = True
    sug = suggest_name(f, taken)
    if card:
        cur = nfc(f["volume_name"] or "")
        sug = cur if NAME_RE.match(cur) and guard._norm(cur) != "untitled" and not protected_name(cur) else None      # a card keeps its name unless it cannot
    return {"formats": out, "name_protected_re": PROTECTED_NAME_RE or None, "suggested_name": sug, "name_pattern": "letters, numbers, - and _, up to 11 characters", "current_name": nfc(f["volume_name"] or "")}


# ---- review panel -------------------------------------------------------------------------------------------------------------------------------------------
def build_panel(ctx, f, res, since=None):
    key, led = res["key"], ledger(f)
    files = ctx.idx.current_files(key)
    tops = {}
    for (path, name, sz, mt) in files:
        top = path.split("/", 1)[0] if "/" in path else "(top level)"
        t = tops.setdefault(top, [0, 0])
        t[0] += 1
        t[1] += sz or 0
    top8 = [{"name": k, "files": a, "bytes": b} for k, (a, b) in sorted(tops.items(), key=lambda kv: -kv[1][1])[:8]]
    cand_by_whole = {c["whole"]: c for c in res.get("cands") or []}
    erased = erased_roles()
    jobs, others = [], []
    for r in led:
        j = db.one("SELECT j.*, p.name pname, d.date dday, c.label clabel FROM job j LEFT JOIN project p ON p.id=j.project_id LEFT JOIN shoot_day d ON d.id=j.day_id LEFT JOIN camera c ON c.id=j.camera_id WHERE j.id=?", (r["job"],)) or {}
        jobs.append({"job": r["job"], "project_id": r["project_id"], "project": j.get("pname"), "day": j.get("dday"), "camera": j.get("clabel"), "card_label": r["card_label"], "role": r["role"], "files": j.get("total_files"), "bytes": j.get("total_bytes"), "finished": j.get("finished"), "state": r["state"]})
        for d in db.q("SELECT jd.role, dr.name, dr.volume_uuid, dr.hw_serial FROM job_dest jd LEFT JOIN drive dr ON dr.id=jd.drive_id WHERE jd.job_id=? AND jd.role!=?", (r["job"], r["role"])):
            plugged = next((c for c in res.get("cands") or [] if (c["uuid"] and c["uuid"] == d["volume_uuid"]) or (c["serial"] and choice.usable_serial(c["serial"]) and c["serial"] == d["hw_serial"])), None)
            counted = bool(plugged) and d["role"] != "D" and (r["job"], d["role"]) not in erased
            txt = ("Copy on %s. Plugged in. Checked just now." % d["name"]) if plugged else ("Copy on %s. Not plugged in. It does not count." % (d["name"] or "another drive"))
            others.append({"job": r["job"], "role": d["role"], "drive": d["name"], "plugged_in": bool(plugged), "checked_just_now": bool(plugged), "counted": counted, "text": txt})
    projects = {}
    for jb in jobs:
        p = projects.setdefault(jb["project"], {"project_id": jb["project_id"], "project": jb["project"], "jobs": 0, "delivery": None})
        p["jobs"] += 1
    for e in (res.get("keep") or {}).get("projects", []):
        if e["project"] in projects:
            projects[e["project"]]["delivery"] = e["delivery"]
    ending = []
    ids = [d["id"] for d in drive_rows(f)]
    if ids:
        q = ",".join("?" * len(ids))
        for a in db.q("SELECT a.role, p.name FROM drive_assign a JOIN project p ON p.id=a.project_id WHERE a.drive_id IN (%s)" % q, ids):
            ending.append({"project": a["name"], "role": a["role"], "text": "It will stop being Copy %s for %s." % (a["role"], a["name"])})
    keep = res.get("keep") or {}
    if res["hits"]:
        verdict = {"ok": False, "text": "Cannot be formatted yet: " + (res["hits"][0]["text"] if res["hits"][0]["code"] != "keep_two" else "%d clips have fewer than 2 copies." % keep.get("short_total", 0))}
    elif res.get("card"):
        c = res["card"]
        verdict = {"ok": True, "text": "Can be formatted: %s clip%s on this card, each with 2 verified copies on %s." % (format(c["clips"], ","), "" if c["clips"] == 1 else "s", " and ".join(c["drives"]) or "2 backup drives")}
    else:
        verdict = {"ok": True, "text": "Can be formatted: every clip keeps 2 copies." if any(e["files"] for e in keep.get("projects", []) if not e["attested"]) else "Can be formatted."}
    return {"verdict": verdict,
            "header": {"name": nfc(f["volume_name"] or ""), "capacity": f["capacity"], "format": f["fs_name"], "bus": f["bus"], "scheme": f["scheme"], "serial": (f["serial"] or "")[-6:] or None, "mounted_at": f["mount"]},
            "on_drive": {"files": len(files), "bytes": sum(x[2] or 0 for x in files), "top_folders": top8, "show_all_cap": 50},
            "card": res.get("card"),
            "offloads": jobs, "projects": list(projects.values()), "other_copies": others, "unknown": res.get("unknown"), "ending": ending,
            "copies_counted": keep.get("copies", {}), "delivery_notes": keep.get("notes", []), "short": keep.get("short", [])}


# ---- identity token (HMAC, per launch) ----------------------------------------------------------------------------------------------------------------------
_SECRET = secrets.token_bytes(32)
TOKEN_TTL_S = 600


def _mac(f, session, issued, nonce):
    body = "|".join(str(x) for x in (f["device"], f["volume_uuid"], f["serial"], f["mount"], f["capacity"], f["fs_raw"], nfc(f["volume_name"] or ""), session, issued, nonce))
    return hmac.new(_SECRET, body.encode("utf-8"), hashlib.sha256).hexdigest()


def make_token(f, session):
    nonce, issued = secrets.token_hex(8), int(time.time())
    return "%s.%d.%s" % (nonce, issued, _mac(f, session, issued, nonce)[:40])


def check_token(f, session, token, used):
    """-> None when valid for THIS drive as it is NOW, else the reason. Single use (`used` is the session's set)."""
    try:
        nonce, issued, mac = str(token).split(".")
        issued = int(issued)
    except ValueError:
        return "token"
    if nonce in used:
        return "token_used"
    if time.time() - issued > TOKEN_TTL_S or issued > time.time() + 5:
        return "token_expired"
    if not hmac.compare_digest(str(mac).encode("utf-8", "replace"), str(_mac(f, session, issued, nonce)[:40]).encode("utf-8", "replace")):
        return "changed"
    return None


# ---- the erase: the ONE place --------------------------------------------------------------------------------------------------------------------------------
class Refused(Exception):
    def __init__(self, hits):
        super().__init__("; ".join(h["code"] for h in hits))
        self.hits = hits


class Changed(Exception):
    pass


def _other_diskutil_on(device):
    """A diskutil process already working on this device (ps; this process excluded). Fail closed."""
    try:
        r = subprocess.run([PS, "-axo", "pid=,command="], capture_output=True, timeout=15)
    except (subprocess.TimeoutExpired, OSError):
        raise CheckFailed("the running processes")
    me = os.getpid()
    for ln in r.stdout.decode("utf-8", "replace").splitlines():
        parts = ln.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isdigit() and int(parts[0]) != me and "diskutil" in parts[1] and re.search(r"(^|[\s/])%s($|\s)" % re.escape(device), parts[1]):
            return True
    return False


class StartFailed(Exception):
    """diskutil could not be started at all (nothing was erased)."""


def _erase(reviewed, fmt, new_name, before_start=None):
    """THE ONLY PLACE the volume-erase verb appears (the source-scan test pins one call, in this function, in this file). It starts the erase and returns the running process.
    Immediately before diskutil it runs its own minimal identity gate: the target device, volume UUID, serial, capacity, whole disk, the partition list and the cheap protected checks
    (R-7, R-8, R-10, R-11, R-12) are read again and must equal the reviewed values. The address is the device identifier (never a mount path), no force flag, no timeout kill.
    The residual race (a swap in the milliseconds between that read and diskutil starting) is stated, not hidden: the OS will not re-bind a device identifier to another disk while the
    volume is unmounted."""
    dev = reviewed["device"]
    if fmt not in FS_CODES or not NAME_RE.match(new_name or ""):
        raise Changed("format or name not allowed")
    v = {"device": dev, "mount": reviewed["mount"], "name": os.path.basename((reviewed["mount"] or "").rstrip("/"))}
    f = read_facts(v)
    now = identity_of(f)
    if now != reviewed:
        raise Changed("the drive is not the one that was reviewed")
    names = [f["volume_name"], f["name"], os.path.basename((f["mount"] or "").rstrip("/"))] + [p.get("name") for p in f["other"]]
    gate = early_protected(names, f["volume_uuid"], f["serial"])
    if any(is_drive_copy_volume(p.get("name")) or protected_name(p.get("name")) or protected_uuid(p.get("uuid")) for p in f["other"] if p["id"] != dev):
        gate.append(hit("sibling_protected"))
    if f["internal"] or f["boot"]:
        gate.append(hit("boot_internal"))
    if gate:
        raise Refused(gate)
    if fmt not in ALLOWED_COMBOS.get((f["scheme"], f["fs_kind"]), ()):
        raise Changed("this format is not allowed for this drive")
    if _other_diskutil_on(dev):
        raise Refused([hit("in_use_app", "Another diskutil")])
    argv = [CAFFEINATE, "-i", "--", DISKUTIL, "eraseVolume", fmt, new_name, dev]
    if before_start:
        before_start(argv)                    # the audit line and the in-progress marker are written HERE, after the gate and immediately before diskutil; if either write fails nothing is erased
    try:
        return sysguard.popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as e:
        raise StartFailed(str(e))


# ---- verify, failure judgement, bookkeeping -----------------------------------------------------------------------------------------------------------------
def _find_new_volume(f, name):
    """The new volume, found by physical disk + the new VolumeName (never by the old identifier). -> device identifier or None."""
    want = nfc(name).casefold()
    for w in list(f["wholes"]) + ([f["container"]] if f["container"] else []):
        lst = _diskutil_list(w)
        e = _entry_for(lst, w) or {}
        for p in list(e.get("Partitions") or []) + list(e.get("APFSVolumes") or []) + [e]:
            if nfc(p.get("VolumeName") or "").casefold() == want and p.get("DeviceIdentifier"):
                return p["DeviceIdentifier"]
    return None


def rehome(device, mount_dir):
    """Images-only mode: put the new volume back under the private mount root (diskutil mounts it under /Volumes) so it never shows beside a real drive."""
    _dsk("unmount", device, timeout=60)
    try:
        sysguard.run(volumes._mount_cmd("rw", device, mount_dir), capture_output=True, timeout=60)
    except (subprocess.TimeoutExpired, OSError):
        pass


def verify_new(f, fmt, name, old_top, poll_s=None):
    """Post-erase verify (5.2 step 6). Polls up to 30 s for the volume; compares VolumeName, file system and size, and the UUID only when both exist; emptiness = none of the old top-level names
    remain (macOS housekeeping files are allowed). 'Formatted but not mounted yet' is NOT an error. -> {ok, mounted, device, mount, uuid, reason}."""
    deadline = time.time() + (VERIFY_POLL_S if poll_s is None else poll_s)
    dev = info = None
    while True:
        dev = _find_new_volume(f, name)
        if dev:
            info = _diskutil_info(dev)
            if info and (info.get("MountPoint") or time.time() >= deadline):
                break
        if time.time() >= deadline:
            break
        time.sleep(1)
    if not dev or not info:
        return {"ok": False, "mounted": False, "reason": "the new volume was not found"}
    got_fs, got_name = info.get("FilesystemName"), nfc(info.get("VolumeName") or "")
    if got_fs != FS_CODES[fmt] or got_name.casefold() != nfc(name).casefold():
        return {"ok": False, "mounted": False, "reason": "the new volume is %s / %s, not %s / %s" % (got_fs, got_name, FS_CODES[fmt], name)}
    new_uuid = drive_detect.clean_uuid(info.get("VolumeUUID"))
    if new_uuid and f["volume_uuid"] and new_uuid == f["volume_uuid"]:
        return {"ok": False, "mounted": False, "reason": "the volume UUID did not change"}
    if fmt != "APFS" and f["vol_size"] and int(info.get("TotalSize") or 0) < 0.9 * f["vol_size"]:
        return {"ok": False, "mounted": False, "reason": "the new volume is smaller than the old one"}
    mount = info.get("MountPoint")
    if not mount:
        return {"ok": True, "mounted": False, "device": dev, "uuid": new_uuid, "mount": None, "name": got_name}
    if images_only() and mount.startswith("/Volumes/") and f.get("mount") and not f["mount"].startswith("/Volumes/"):
        rehome(dev, f["mount"])
        info = _diskutil_info(dev) or info
        mount = info.get("MountPoint") or mount
    try:
        left = [n for n in os.listdir(mount) if n not in HOUSEKEEPING and not n.startswith(HOUSEKEEPING_PREFIX) and nfc(n).casefold() in old_top]
    except OSError:
        return {"ok": False, "mounted": True, "device": dev, "mount": mount, "reason": "the new volume cannot be read"}
    if left:
        return {"ok": False, "mounted": True, "device": dev, "mount": mount, "reason": "old items remain: %s" % ", ".join(sorted(left)[:5])}
    return {"ok": True, "mounted": True, "device": dev, "uuid": new_uuid, "mount": mount, "name": got_name}


def flip_copies(f, reason, who, audit_ref):
    """copy_erased rows for every ledger copy rooted on this drive (append-only, replicated). Also used for an interrupted format: unknown content must not count as a copy."""
    ids = [d["id"] for d in drive_rows(f)]
    if not ids:
        return 0
    q = ",".join("?" * len(ids))
    rows = db.q("SELECT job_id, role FROM job_dest WHERE drive_id IN (%s)" % q, ids)
    have = erased_roles()
    ts, ts_utc, host = db.now(), time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), socket.gethostname()
    def go(c):
        n = 0
        for r in rows:
            if (r["job_id"], r["role"]) in have:
                continue
            c.execute(db._with_id("INSERT INTO copy_erased(job_id,role,drive_uuid,drive_serial,drive_name,reason,by_who,host,ts,ts_utc,audit_ref) VALUES(?,?,?,?,?,?,?,?,?,?,?)"),
                      (r["job_id"], r["role"], f.get("volume_uuid"), f.get("serial"), f.get("volume_name"), reason, who, host, ts, ts_utc, audit_ref))
            n += 1
        return n
    return db.tx(go)


def quarantine(f, why):
    q = _read_json("format-quarantine.json", {"drives": []})
    q.setdefault("drives", []).append({"serial": f.get("serial"), "uuid": f.get("volume_uuid"), "name": f.get("volume_name"), "since": db.now(), "why": why, "resolved": False})
    _write_json("format-quarantine.json", q)


def resolve_quarantine(uuid=None, serial=None):
    q = _read_json("format-quarantine.json", {"drives": []})
    n = 0
    for d in q.get("drives", []):
        if not d.get("resolved") and ((serial and choice.usable_serial(serial) and d.get("serial") == serial) or (uuid and d.get("uuid") == uuid)):
            d["resolved"] = True
            n += 1
    if n:
        _write_json("format-quarantine.json", q)
    return n


FAIL_TEXT = {"did_not_start": "Formatting did not start. Nothing was erased.",
             "partway": "Formatting stopped partway. The drive may be empty or unreadable. Do not use it as a backup until it is formatted again.",
             "lost": "DIT+ lost track of the format. Check the drive before you use it."}


class FormatError(Exception):
    def __init__(self, status, code, text=None, **extra):
        super().__init__(text or TEXT.get(code, code))
        self.status, self.code, self.text, self.extra = status, code, text or TEXT.get(code, code), extra


class Session:
    def __init__(self, ref, v):
        self.id = secrets.token_hex(16)
        self.ref, self.mount, self.key = ref, v["mount"], None
        self.drive_name = v.get("name")
        self.state, self.t0, self.t0_iso = "checking", time.time(), time.strftime("%Y-%m-%dT%H:%M:%S")
        self.facts = self.identity = self.panel = self.choices = self.armed = self.result = None
        self.hits, self.ticks, self.used = [], [], set()
        self.token = None
        self.cancel = threading.Event()
        self.counter = {"files": 0, "phase": ""}
        self.message = None
        self.step = None
        self.origin = None
        self.new_mount = None
        self.card_mode = False                 # reviewed as a Camera card (switch ON + stored role card)
        self.card_info = None


class Controller:
    """The format state machine: review -> (arm) -> run, one at a time, server-timed, restart-safe (marker + quarantine)."""

    def __init__(self, hub, idx, reads=None):
        self.hub, self.idx = hub, idx
        self.rd = reads or Reads()
        self.lock = threading.RLock()
        self.sessions = {}
        self.active = None
        self.peer_override = None
        self.selftest_blocks = None
        self._cache = (0, None)
        self.recover()

    # ---- start-up: an interrupted format is quarantined ----------------------------------------------------------------------------------
    def recover(self):
        m = marker()
        if m.get("state") != "started":
            return None
        f = {"volume_uuid": m.get("uuid"), "serial": m.get("serial"), "volume_name": m.get("name")}
        n = flip_copies(f, "interrupted format", m.get("who"), m.get("audit_ref"))
        quarantine(f, "interrupted")
        m["state"] = "interrupted"
        _write_json("format-in-progress.json", m)
        audit.log("drive_format_interrupted", drive=m.get("name"), uuid=m.get("uuid"), serial=m.get("serial"), copies_erased=n, started=m.get("started"), note="the server stopped during a format; the drive is quarantined")
        return m

    def checked(self, body):
        """The person says 'I checked this drive': the quarantine and the unresolved marker end (audited)."""
        with self.lock:
            if self.active is not None or any(x.state in ("running", "unknown") for x in self.sessions.values()):
                raise FormatError(409, "format_busy", TEXT["format_busy"])
        who = re.sub(r"\s+", " ", str(body.get("who") or "")).strip()
        if not 2 <= len(who) <= 60:
            raise FormatError(400, "who", "Say who checked this drive (2 to 60 characters).")
        m = marker()
        uuid, serial = body.get("uuid") or m.get("uuid"), body.get("serial") or m.get("serial")
        n = resolve_quarantine(uuid, serial)
        if m.get("state") in ("interrupted", "started"):
            m["state"] = "cleared"
            _write_json("format-in-progress.json", m)
        audit.log("drive_format_checked", uuid=uuid, serial=serial, by=str(body.get("who") or "")[:60], resolved=n)
        return {"ok": True, "resolved": n}

    # ---- helpers ------------------------------------------------------------------------------------------------------------------------
    def busy_for(self, session_id, f):
        with self.lock:
            if self.active is not None and self.active != session_id:
                return True
        m = marker()
        if m.get("state") in ("started", "interrupted"):
            same = (f.get("volume_uuid") and m.get("uuid") == f["volume_uuid"]) or (f.get("serial") and choice.usable_serial(f["serial"]) and m.get("serial") == f["serial"])
            if not same:
                return True
            if m.get("state") == "started":
                return True
        return False

    def _busy_mount(self, mount):
        return any(db.one("SELECT 1 FROM job_dest WHERE job_id=? AND root=?", (jid, mount)) for jid in list(getattr(self.hub, "running", {})))

    def resolve(self, ref):
        ref = str(ref or "")
        with self.hub.lock:
            vs = list(self.hub.vols.items())
        hit_ = [(m, v) for m, v in vs if ref and (m == ref or v.get("drive_key") == ref or v.get("volume_uuid") == ref or (v.get("hw_serial") and v.get("hw_serial") == ref) or ("name:" + str(v.get("name"))) == ref)]
        if not hit_:
            raise FormatError(404, "not_found", "That drive is not plugged in.")
        if len(hit_) > 1:
            raise FormatError(409, "ambiguous", "More than one drive matches. Pick it from the Drives tab.")
        m, v = hit_[0]
        return {**v, "mount": m}

    def countdown_s(self):
        try:
            c = float(db.get_setting("format_countdown_s", COUNTDOWN_FLOOR_S))
        except (TypeError, ValueError):
            c = COUNTDOWN_FLOOR_S
        return max(COUNTDOWN_FLOOR_S, c)

    def _get(self, sid):
        with self.lock:
            s = self.sessions.get(str(sid or ""))
        if not s:
            raise FormatError(404, "no_session", "This review has ended. Start again.")
        return s

    def public(self, s):
        arm, a = None, s.armed
        if a:
            now = time.monotonic()
            arm = {"go_after_ms": max(0, int((a["at"] + a["countdown"] - now) * 1000)), "expires_ms": max(0, int((a["at"] + a["countdown"] + RUN_WINDOW_S - now) * 1000)),
                   "countdown_s": a["countdown"], "name": a["name"], "fs": a["fs"]}
        return {"session": s.id, "state": s.state, "drive": s.drive_name, "mount": s.mount, "counter": dict(s.counter), "step": s.step, "message": s.message,
                "token": s.token if s.state == "ready" else None, "refusals": s.hits, "review": s.panel, "choices": s.choices, "ticks": s.ticks,
                "armed": arm, "result": s.result, "new_mount": s.new_mount}

    # ---- review ---------------------------------------------------------------------------------------------------------------------------
    def review(self, ref, origin=None):
        v = self.resolve(ref)
        s = Session(ref, v)
        s.origin = origin
        with self.lock:
            self.sessions[s.id] = s
            if len(self.sessions) > 20:
                for k in [k for k, x in self.sessions.items() if x.state in ("done", "failed", "canceled", "refused") and x.id != s.id][:10]:
                    self.sessions.pop(k, None)
        res = evaluate(self, v, self.rd, with_index=False, session_id=s.id)
        s.facts = res["facts"]
        s.card_mode = bool(res.get("card_mode"))
        if res["hits"]:
            return self._refuse(s, res)
        s.key = res["key"]
        s.state = "indexing"
        threading.Thread(target=self._review_worker, args=(s, v, res), daemon=True, name="dit-format-review").start()
        return self.public(s)

    def _refuse(self, s, res):
        s.hits, s.state = res["hits"], "refused"
        s.message = res["hits"][0]["text"]
        if res.get("facts") and res.get("key"):
            try:
                s.panel = build_panel(self, res["facts"], res, s.t0_iso)
            except Exception:
                log.exception("format review panel")
        audit.log("drive_format_refused", drive=s.drive_name, codes=[h["code"] for h in res["hits"]], checks=res["hits"], stage=res.get("stage"), session=s.id, origin=s.origin)
        return self.public(s)

    def _wait_index(self, s, keys, since_wait=6 * 3600):
        t0 = time.time()
        while time.time() - t0 < since_wait:
            if s.cancel.is_set():
                return False
            running = [k for k in keys if k in self.idx.running]
            s.counter = {"files": sum(int((self.idx.running.get(k) or {}).get("files", 0)) for k in keys), "phase": "reading %d drive(s)" % len(running)}
            if not running:
                return True
            time.sleep(0.2)
        return False

    def _review_worker(self, s, v, res):
        try:
            cands = res.get("cands") or []
            keys = [s.key]
            self.idx.see({**v, "volume_uuid": s.facts["volume_uuid"] or v.get("volume_uuid")}, "card" if s.card_mode else "drive")
            for c in cands:
                self.idx.see(c["v"], "drive")
                keys.append(c["key"])
            for k in keys:
                for _ in range(2):
                    r = self.idx.reindex(k, self._busy_mount, wait=False)
                    if r.get("ok"):
                        break
                    if "already indexing" in str(r.get("error")):
                        self._wait_index(s, [k])
                        continue
                    break
            ok = self._wait_index(s, keys)
            if s.cancel.is_set() or not ok:
                s.state, s.message = "canceled", "Canceled. Nothing was erased."
                audit.log("drive_format_cancelled", drive=s.drive_name, session=s.id, stage="review")
                return
            v2 = self.hub.vols.get(s.mount) or v
            res2 = evaluate(self, v2, self.rd, since=s.t0_iso, exempt_index=True, session_id=s.id)
            s.facts = res2["facts"] or s.facts
            if res2["hits"]:
                self._refuse(s, res2)
                return
            f = res2["facts"]
            if s.card_mode and not res2.get("card_mode"):
                raise CheckFailed("the card role")                                # the switch or the role changed during the review: nothing is offered
            s.card_info = res2.get("card")
            s.identity = identity_of(f)
            s.panel = build_panel(self, f, res2, s.t0_iso)
            taken = taken_names(self, own=f["volume_name"])
            s.choices = choices_for(f, taken, card=s.card_mode)
            s.choices["taken_names"] = sorted(taken)
            s.choices["project_guess"] = (s.card_info["projects"][0] if s.card_info and s.card_info.get("projects") else None) if s.card_mode else project_guess(self, f)
            s.ticks = res2["ticks"]
            s.token = make_token(f, s.id)
            s.state = "ready"
            audit.log("drive_format_review", drive=s.drive_name, session=s.id, files=s.panel["on_drive"]["files"], bytes=s.panel["on_drive"]["bytes"], origin=s.origin,
                      copies=res2["keep"]["copies"] if res2.get("keep") else None)
        except Exception as e:
            log.exception("format review")
            s.hits = [hit("check_failed:review")]
            s.state, s.message = "refused", TEXT["check_failed"] % "the review"
            audit.log("drive_format_refused", drive=s.drive_name, codes=["check_failed:review"], error=str(e)[:200], session=s.id)

    def get(self, session=None, ref=None):
        if session:
            return self.public(self._get(session))
        if ref:
            with self.lock:
                cand = [x for x in self.sessions.values() if x.mount == ref or x.ref == ref]
            if not cand:
                raise FormatError(404, "no_session", "This review has ended. Start again.")
            return self.public(max(cand, key=lambda x: x.t0))
        raise FormatError(400, "bad", "session or drive is required")

    # ---- arm / run / cancel ----------------------------------------------------------------------------------------------------------------
    def arm(self, body):
        s = self._get(body.get("session"))
        with self.lock:
            if s.state != "ready":
                raise FormatError(409, "stale", TEXT["stale"], state=s.state)
        v = self.hub.vols.get(s.mount)
        if not v:
            raise FormatError(409, "changed", TEXT["changed"])
        f = None
        try:
            f = read_facts({**v, "mount": s.mount})
        except Exception:
            raise FormatError(409, "changed", TEXT["changed"])
        bad = check_token(f, s.id, body.get("token"), s.used)
        if bad:
            raise FormatError(409, "changed" if bad == "changed" else "stale", TEXT["changed"] if bad == "changed" else TEXT["stale"], reason=bad)
        if identity_of(f) != s.identity:
            raise FormatError(409, "changed", TEXT["changed"])
        who = re.sub(r"\s+", " ", str(body.get("who") or "")).strip()
        if not 2 <= len(who) <= 60:
            raise FormatError(400, "who", "Say who is formatting this drive (2 to 60 characters).")
        fs = body.get("fs")
        enabled = {c["id"] for c in (s.choices or {}).get("formats", []) if c["enabled"]}
        if fs not in enabled:
            raise FormatError(400, "fs", "Choose one of the formats offered.")
        name = body.get("name")
        np_ = name_problem(name, f, taken_names(self, own=f["volume_name"]))
        if np_:
            raise FormatError(400, np_, TEXT[np_])
        files = s.panel["on_drive"]["files"] if s.panel else 0
        project = re.sub(r"\s+", " ", str(body.get("project") or "")).strip()
        if files and not 2 <= len(project) <= 80:
            raise FormatError(400, "project", "Say what this drive was used for (2 to 80 characters).")
        typed = nfc(str(body.get("typed") or "")).strip()
        if typed != (nfc(f["volume_name"]).strip() or "Untitled"):
            raise FormatError(400, "typed", "Type the current name exactly, including capital letters.")
        want = {t["id"] for t in s.ticks}
        given = body.get("ticks") or []
        if not isinstance(given, list) or any(not isinstance(x, str) for x in given):
            raise FormatError(400, "ticks", "ticks is a list of tick ids")
        known = {"peer_unknown", "unknown_files", "card_clips"}
        if any(x not in known for x in given):
            raise FormatError(409, "ticks", TEXT["stale"], missing=sorted(want))
        if want - set(given):
            raise FormatError(409, "ticks", "Tick every box to continue.", missing=sorted(want - set(given)), panel=self.public(s))
        h = self.hub.hold_format([f["mount"], f.get("mount_hub")], list(f["wholes"]) + ([f["container"]] if f["container"] else []))
        try:
            res = evaluate(self, {**v, "mount": s.mount}, self.rd, probe_busy=True, since=s.t0_iso, exempt_index=True, session_id=s.id)
        finally:
            self.hub.release_format(h)
        if res["hits"]:
            s.hits = res["hits"]
            audit.log("drive_format_refused", drive=s.drive_name, codes=[x["code"] for x in res["hits"]], checks=res["hits"], session=s.id, stage="arm")
            raise FormatError(409, res["hits"][0]["code"], res["hits"][0]["text"], refusals=res["hits"])
        if bool(res.get("card_mode")) != bool(s.card_mode):                           # the switch or the role changed since the review: start again
            raise FormatError(409, "changed", TEXT["changed"])
        if {t["id"] for t in res["ticks"]} - set(given):
            raise FormatError(409, "ticks", "Tick every box to continue.", missing=sorted({t["id"] for t in res["ticks"]} - set(given)))
        with self.lock:
            if self.active is not None and self.active != s.id:
                raise FormatError(409, "format_busy", TEXT["format_busy"])
            if marker_unresolved() and self.busy_for(s.id, f):
                raise FormatError(409, "format_busy", TEXT["format_busy"])
            if s.state != "ready" or str(body.get("token")).split(".")[0] in s.used:          # a second arm that finished late must not re-arm a session that is armed or running
                raise FormatError(409, "stale", TEXT["stale"], state=s.state)
            s.used.add(str(body.get("token")).split(".")[0])
            self.active = s.id
            cd = self.countdown_s()
            s.armed = {"id": secrets.token_hex(16), "at": time.monotonic(), "countdown": cd, "name": name, "fs": fs, "project": project, "who": who, "ticks": list(given), "used": False,
                       "files": files, "copies": res["keep"]["copies"] if res.get("keep") else {}, "notes": (res["keep"] or {}).get("notes", []) if res.get("keep") else [], "card": res.get("card")}
            s.state, s.message, s.token = "armed", None, None
        audit.log("drive_format_armed", drive=s.drive_name, session=s.id, name=name, fs=fs, who=who, countdown=cd, origin=s.origin, **({"card": True, "clips": res["card"]["clips"]} if res.get("card") else {}))
        return {"armed_id": s.armed["id"], "go_after_ms": int(cd * 1000), "expires_ms": int((cd + RUN_WINDOW_S) * 1000), "state": "armed"}

    def run(self, body):
        s = self._get(body.get("session"))
        with self.lock:
            if s.state != "armed" or not s.armed:
                raise FormatError(409, "stale", TEXT["stale"], state=s.state)
            if s.armed["used"] or not hmac.compare_digest(str(body.get("armed_id") or "").encode("utf-8", "replace"), str(s.armed["id"]).encode("utf-8", "replace")):
                raise FormatError(409, "stale", TEXT["stale"])
            now = time.monotonic()
            if now < s.armed["at"] + s.armed["countdown"]:
                raise FormatError(409, "early", TEXT["early"])
            if now > s.armed["at"] + s.armed["countdown"] + RUN_WINDOW_S:
                self._disarm(s, "The time to start ran out. Nothing was erased.")
                raise FormatError(409, "stale", TEXT["stale"])
            s.armed["used"] = True                                 # single use, consumed under the lock before anything runs
            s.state, s.step, s.message = "running", "starting", None
        t = threading.Thread(target=self._execute, args=(s,), daemon=True, name="dit-format-run")
        t.start()
        return {"state": "running", "session": s.id}

    def _disarm(self, s, message):
        s.state, s.message, s.armed = "ready", message, None
        f = None
        try:
            f = read_facts({**(self.hub.vols.get(s.mount) or {}), "mount": s.mount})
            s.token = make_token(f, s.id)
        except Exception:
            s.state, s.message = "refused", TEXT["changed"]
        if self.active == s.id:
            self.active = None

    def cancel(self, body):
        s = self._get(body.get("session"))
        with self.lock:
            if s.state == "running" or s.state == "unknown":
                raise FormatError(409, "running", "A format is running. It cannot be stopped.")
            if s.state in ("indexing", "checking"):
                s.cancel.set()
                s.state, s.message = "canceled", "Canceled. Nothing was erased."
            elif s.state == "armed":
                self._disarm(s, "Canceled. Nothing was erased." + (" " + str(body.get("reason")) if body.get("reason") else ""))
            else:
                return self.public(s)
        audit.log("drive_format_cancelled", drive=s.drive_name, session=s.id, reason=str(body.get("reason") or "")[:120], origin=s.origin)
        return self.public(s)

    def status(self, session=None):
        if session:
            return self.public(self._get(session))
        with self.lock:
            sid = self.active
            s = self.sessions.get(sid) if sid else None
            if not s and self.sessions:
                s = max(self.sessions.values(), key=lambda x: x.t0)
        out = self.public(s) if s else {"state": "idle"}
        m = marker()
        if m.get("state") in ("started", "interrupted") and (not s or s.state not in ("running", "unknown")):
            out = {**out, "interrupted": {"drive": m.get("name"), "since": m.get("started"), "text": "A format on this drive was interrupted. Do not trust it. Format it again, or use Disk Utility."}}
        return out

    # ---- the run -------------------------------------------------------------------------------------------------------------------------------
    def _execute(self, s):
        f0, v = s.facts, self.hub.vols.get(s.mount) or {}
        key, ctx = s.key, {"hold": None, "taken": False, "marker": False, "aid": None, "files": 0, "bytes": 0, "old_top": set()}
        try:
            ctx["hold"] = self.hub.hold_format([f0["mount"], f0.get("mount_hub")], list(f0["wholes"]) + ([f0["container"]] if f0["container"] else []))
            with self.idx.lock:
                if key in self.idx.running:
                    raise FormatError(409, "in_use_index", TEXT["in_use_index"])
                self.idx.running[key] = {"files": 0, "format": True}              # the hold: no re-index of this drive can start
                ctx["taken"] = True
            s.step = "checking the drive"
            res = evaluate(self, {**v, "mount": s.mount}, self.rd, probe_busy=True, since=s.t0_iso, exempt_index=True, session_id=s.id)
            if res["hits"]:
                raise Refused(res["hits"])
            if bool(res.get("card_mode")) != bool(s.card_mode):
                raise Changed("the card switch or role changed")
            ctx["card"] = res.get("card")
            f1 = res["facts"]
            if identity_of(f1) != s.identity:
                raise Changed("the drive changed")
            if {t["id"] for t in res["ticks"]} - set(s.armed["ticks"]):
                raise Changed("a new tick is needed")
            s.step = "saving the file list"
            files = self.idx.current_files(key)
            sn, sb, errs = self.rd.scan_totals(f1["mount"])                      # ALWAYS a live walk of the disk, even when the review-time index says empty
            if not files and (errs or sn):
                ctx["fail"] = "archive_failed"
                ctx["detail"] = {"list_files": 0, "list_bytes": 0, "scan_files": sn, "scan_bytes": sb, "scan_errors": errs[:5], "only_in_scan": sorted(self.rd.last_paths)[:8]}
                raise Changed("archive_failed")                                  # the drive was empty in the index but holds files now: nothing is erased
            if files:
                aid = self.idx.archive_for_format(key, nfc(f1["volume_name"]), s.armed["project"])
                an, ab = self.idx.archive_totals(aid)
                try:
                    u = os.statvfs(f1["mount"])
                    used = (u.f_blocks - u.f_bfree) * u.f_frsize
                except OSError:
                    used = 0
                if errs or sn != an or sb != ab or used < ab:
                    ctx["fail"] = "archive_failed"
                    ctx["detail"] = {"list_files": an, "list_bytes": ab, "scan_files": sn, "scan_bytes": sb, "used_bytes": used, "scan_errors": errs[:5],
                                     "only_in_scan": sorted(set(self.rd.last_paths) - {x[0] for x in files})[:8], "only_in_list": sorted({x[0] for x in files} - set(self.rd.last_paths))[:8]}
                    raise Changed("archive_failed")
                ctx.update(aid=aid, files=an, bytes=ab)
            ctx["old_top"] = {nfc(x).casefold() for x in os.listdir(f1["mount"]) if x not in HOUSEKEEPING and not x.startswith(HOUSEKEEPING_PREFIX)}
            ctx["f1"] = f1
            ref = "%s/%s" % (s.id[:8], time.strftime("%Y%m%dT%H%M%S"))
            ctx["ref"] = ref

            def started(argv):
                # the busy checks again, right before diskutil: the archive scan above can take minutes, and a copy may have started on this drive meanwhile
                if _in_use_job(self, f1) or self._busy_mount(f1["mount"]) or _in_use_index(self, f1, key, True):
                    raise Refused([hit("in_use_job")])
                if s.card_mode:
                    # a card: EVERY card gate once more, immediately before diskutil (the archive scan above can take minutes): the switch, the stored role, the offloads, both copies, the card itself
                    on, crow = card_mode_of({**v, "mount": s.mount}, f1)
                    if not on:
                        raise Refused([hit("card_role")])
                    cp, cw, cinfo = card_gates(self, f1, {**v, "mount": s.mount}, crow, live=True)
                    if cp or cw:
                        raise Refused(cp + cw)
                    ctx["card"] = cinfo
                    audit.log("card_format", phase="started", card_id=cinfo["card_ids"], card_label=cinfo["labels"], volume=nfc(f1["volume_name"]), uuid=f1["volume_uuid"], serial=f1["serial"], clips=cinfo["clips"], files=cinfo["files"],
                              copy_drives=cinfo["drives"], jobs=cinfo["jobs"], who=s.armed["who"], host=socket.gethostname(), session=s.id, origin=s.origin, audit_ref=ref)
                audit.log("drive_format_started", drive=nfc(f1["volume_name"]), new_name=s.armed["name"], fs_from=f1["fs_name"], fs_to=s.armed["fs"], capacity=f1["capacity"], serial=f1["serial"], uuid=f1["volume_uuid"],
                          device=f1["device"], whole=f1["whole"], files=ctx["files"], bytes=ctx["bytes"], archive=ctx["aid"], project=s.armed["project"], jobs=[(r["job"], r["role"]) for r in ledger(f1)],
                          copies=s.armed["copies"], delivery_notes=s.armed["notes"], ticks=s.armed["ticks"], who=s.armed["who"], host=socket.gethostname(), session=s.id, origin=s.origin, argv=argv, audit_ref=ref)
                _write_json("format-in-progress.json", {"state": "started", "device": f1["device"], "uuid": f1["volume_uuid"], "serial": f1["serial"], "name": nfc(f1["volume_name"]), "started": db.now(),
                                                        "archive_id": ctx["aid"], "host": socket.gethostname(), "pid": os.getpid(), "who": s.armed["who"], "audit_ref": ref, "new_name": s.armed["name"], "fs": s.armed["fs"]})
                ctx["marker"] = True
            s.step = "erasing"
            try:
                proc = _erase(s.identity, s.armed["fs"], s.armed["name"], before_start=started)
            except StartFailed:
                _write_json("format-in-progress.json", {"state": "cleared", "note": "diskutil could not be started"})
                ctx["marker"] = False
                raise Changed("diskutil could not be started")
            try:
                out, err = proc.communicate(timeout=ERASE_WAIT_S)
            except subprocess.TimeoutExpired:
                s.state, s.step, s.message = "unknown", "waiting for diskutil", "Still formatting after %d minutes. DIT+ keeps waiting; it does not stop diskutil." % int(ERASE_WAIT_S // 60)
                threading.Thread(target=self._late, args=(s, ctx, proc), daemon=True, name="dit-format-late").start()
                return
            self._after_erase(s, ctx, proc.returncode, out, err)
        except FormatError as e:
            self._fail_before(s, ctx, e.text, e.code, [h for h in e.extra.get("refusals", [])])
        except Refused as e:
            self._fail_before(s, ctx, e.hits[0]["text"], e.hits[0]["code"], e.hits)
        except Changed as e:
            code = "archive_failed" if ctx.get("fail") == "archive_failed" else "changed"
            self._fail_before(s, ctx, TEXT[code], code, [])
        except Exception as e:
            log.exception("format run")
            if ctx.get("marker"):
                self._judge(s, ctx, "lost")
            else:
                self._fail_before(s, ctx, TEXT["check_failed"] % "the drive", "check_failed", [])

    def _late(self, s, ctx, proc):
        try:
            out, err = proc.communicate()
            self._after_erase(s, ctx, proc.returncode, out, err)
        except Exception:
            log.exception("format late finish")
            self._judge(s, ctx, "lost")

    def _cleanup(self, s, ctx):
        with self.idx.lock:
            if ctx.get("taken"):
                self.idx.running.pop(s.key, None)
        if ctx.get("hold"):
            self.hub.release_format(ctx["hold"], grace=0.0 if s.state == "done" else 6.0)
        with self.lock:
            if self.active == s.id:
                self.active = None

    def _fail_before(self, s, ctx, text, code, hits):
        """Nothing was erased (the failure came before diskutil started)."""
        s.state, s.message, s.step = "failed", text + (" Nothing was erased." if "Nothing was erased" not in text else ""), None
        s.result = {"erased": False, "code": code, "text": s.message, "saved_list": ctx.get("aid"), "detail": ctx.get("detail")}
        audit.log("drive_format_failed", drive=s.drive_name, session=s.id, code=code, erased=False, refusals=[h["code"] for h in hits], text=text, detail=ctx.get("detail"))
        self._cleanup(s, ctx)

    def _judge(self, s, ctx, kind=None):
        """After a failed or unclear erase: look at the drive again and say honestly what happened (5.5)."""
        f1 = ctx.get("f1") or s.facts
        v = {"device": f1["device"], "mount": f1["mount"], "name": os.path.basename((f1["mount"] or "").rstrip("/"))}
        now = None
        if kind is None:
            try:
                if not os.path.isdir(f1["mount"] or "") or not guard.ismount(f1["mount"]):
                    sysguard.run(volumes._mount_cmd("ro" if s.card_mode else "rw", f1["device"], f1["mount"]), capture_output=True, timeout=60)
                now = read_facts(v)
            except Exception:
                now = None
            same = bool(now) and now["volume_uuid"] == f1["volume_uuid"] and now["fs_raw"] == f1["fs_raw"]
            if same and now["mount"]:
                try:
                    names = {nfc(x).casefold() for x in os.listdir(now["mount"])}
                    if ctx["old_top"] <= names:
                        kind = "did_not_start"
                except OSError:
                    pass
            kind = kind or ("partway" if now else "lost")
        text = FAIL_TEXT[kind]
        if kind == "did_not_start":
            _write_json("format-in-progress.json", {"state": "cleared", "note": "diskutil did not change the drive"})
            erased = False
        else:
            flip_copies(f1, "interrupted format", s.armed["who"], ctx.get("ref"))
            quarantine(f1, kind)
            m = marker()
            m["state"] = "interrupted"
            _write_json("format-in-progress.json", m)
            erased = True
        s.state, s.message, s.step = "failed", text, None
        s.result = {"erased": erased, "code": kind, "text": text, "saved_list": ctx.get("aid")}
        audit.log("drive_format_failed", drive=s.drive_name, session=s.id, code=kind, erased=erased, text=text)
        self._cleanup(s, ctx)

    def _after_erase(self, s, ctx, rc, out, err):
        f1, fmt, name = ctx["f1"], s.armed["fs"], s.armed["name"]
        if rc != 0:
            ctx["err"] = (err or out or b"").decode("utf-8", "replace").strip()[:300]
            return self._judge(s, ctx)
        s.state, s.step = "running", "checking the new volume"
        ver = verify_new(f1, fmt, name, ctx["old_top"])
        if not ver["ok"]:
            ctx["err"] = ver.get("reason")
            return self._judge(s, ctx, "partway" if ver.get("mounted") or ver.get("device") else None)
        self._finish(s, ctx, ver)

    def _finish(self, s, ctx, ver):
        f1, a = ctx["f1"], s.armed
        who, ref = a["who"], ctx["ref"]
        old_key = s.key
        new_uuid = ver.get("uuid")
        new_key = new_uuid or f1["serial"] or "name:" + ver["name"]
        if not new_uuid and f1["volume_uuid"] is None and f1["serial"]:
            new_key = f1["serial"]
        ids = [d["id"] for d in drive_rows(f1)]
        ended = []
        def go(c):
            if ids:
                q = ",".join("?" * len(ids))
                for r in c.execute("SELECT a.role, p.name FROM drive_assign a JOIN project p ON p.id=a.project_id WHERE a.drive_id IN (%s)" % q, ids).fetchall():
                    ended.append({"project": r[1], "role": r[0]})
                c.execute("DELETE FROM drive_assign WHERE drive_id IN (%s)" % q, ids)
            row = choice.find({"volume_uuid": f1["volume_uuid"], "hw_serial": f1["serial"], "name": f1["volume_name"], "capacity": f1["capacity"], "mount": f1["mount"]})
            if row and s.card_mode:
                # a card stays a Camera card under its new volume ID and name: the next plug-in does not ask again and does not treat the empty card as a stranger
                c.execute("UPDATE drive_choice SET volume_uuid=?, name=?, last_seen=? WHERE drive_key=?", (new_uuid or None, ver["name"], db.now(), row["drive_key"]))
            elif row:
                c.execute("DELETE FROM drive_choice WHERE drive_key=?", (row["drive_key"],))
        db.tx(go)
        n_erased = flip_copies(f1, "formatted", who, ref)
        fid = self.idx.retire_after_format(old_key, new_key, {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "host": socket.gethostname(), "serial": f1["serial"], "old_name": nfc(f1["volume_name"]), "new_name": ver["name"],
                                                               "fs_from": f1["fs_name"], "fs_to": FS_CODES[a["fs"]], "capacity": f1["capacity"], "archive_id": ctx["aid"], "files": ctx["files"], "bytes": ctx["bytes"],
                                                               "project": a["project"], "by_who": who, "audit_ref": ref})
        audit.log("drive_format_done", drive=nfc(f1["volume_name"]), new_name=ver["name"], new_uuid=new_uuid, fs=a["fs"], mounted=ver["mounted"], copies_erased=n_erased, ended=ended, archive=ctx["aid"], ix_format=fid, who=who, session=s.id, audit_ref=ref)
        _write_json("format-in-progress.json", {"state": "cleared", "done": db.now(), "audit_ref": ref})
        resolve_quarantine(f1["volume_uuid"], f1["serial"])
        resolve_quarantine(new_uuid, f1["serial"])
        mac = socket.gethostname().split(".")[0]
        try:
            if s.card_mode and ctx.get("card"):
                ci = ctx["card"]
                audit.log("card_format", phase="done", card_id=ci["card_ids"], card_label=ci["labels"], volume=nfc(f1["volume_name"]), new_name=ver["name"], uuid=f1["volume_uuid"], new_uuid=new_uuid, serial=f1["serial"], clips=ci["clips"],
                          files=ci["files"], copy_drives=ci["drives"], jobs=ci["jobs"], who=who, host=socket.gethostname(), session=s.id, audit_ref=ref)
                notify.alert("card_formatted", "Card %s (%s clip%s, verified on %s) was formatted on %s by %s." % (nfc(f1["volume_name"]) or "Untitled", format(ci["clips"], ","), "" if ci["clips"] == 1 else "s",
                             " and ".join(ci["drives"]) or "2 backup drives", mac, who), card_key=ver["name"], level="warn", dedupe="cardformat:%s" % ref, project_id=None)      # one Telegram line (telegram=True is the default)
            else:
                notify.alert("drive_formatted", "%s was formatted on %s by %s. Earlier file list kept." % (ver["name"], mac, who), card_key=ver["name"], level="warn", dedupe="format:%s" % ref, project_id=None)
        except Exception:
            log.exception("format alert")
        self.hub.format_notes[ver["name"].lower()] = "Formatted by DIT+ today"
        s.new_mount = ver.get("mount")
        s.state, s.step, s.message = "done", None, None
        s.result = {"erased": True, "mounted": ver["mounted"], "new_name": ver["name"], "new_mount": ver.get("mount"), "fs": a["fs"], "saved_list": ctx["aid"], "saved_list_files": ctx["files"],
                    "text": "Formatted. %s is empty. This is not a secure erase." % ver["name"] if ver["mounted"] else "Formatted. The drive has not mounted yet. This is not a secure erase.",
                    "list_text": ("File list saved as %s, as it was for %s." % (nfc(f1["volume_name"]), a["project"])) if ctx["aid"] else "Nothing to save: the drive was empty.", "ended": ended}
        self._cleanup(s, ctx)
        if ver.get("mount") and not s.card_mode:               # an emptied card is left for the normal plug-in watcher: it is not re-attached (and so not copied) from here
            try:
                threading.Thread(target=self.hub._safe, args=(self.hub._attach, ver["mount"]), daemon=True).start()
            except Exception:
                log.exception("attach after format")

    # ---- the Drives tab ----------------------------------------------------------------------------------------------------------------------
    HIDE = {"not_eligible", "protected_name", "protected_uuid", "drive_copy", "sentinel", "sibling_protected", "boot_internal", "not_external", "image_mode", "card_kind", "card_layout",
            "card_remembered", "card_media", "card_sized", "kind_ignore", "no_partition_map", "partition_model"}

    def eligible(self, refresh=False):
        """Per plugged-in drive: show | disabled (with the reason) | hidden. Facts and the root dot-file only; no index, no unmount probe. Cached 15 s."""
        t, cur = self._cache
        if cur is not None and not refresh and time.time() - t < 15:
            return cur
        out = []
        with self.hub.lock:
            vs = list(self.hub.vols.items())
        for m, v in vs:
            if v.get("kind") not in ("drive", "unclassified", "card", "needs_choice", "ignored"):
                continue
            try:
                res = evaluate(self, {**v, "mount": m}, self.rd, with_index=False)
            except Exception:
                continue
            codes = [h["code"] for h in res["hits"]]
            if any(c in self.HIDE for c in codes):
                continue                                                  # a card, a system or protected drive, an ignored / unclassified drive, a look-alike: no Format item at all
            q = is_quarantined(v.get("volume_uuid"), v.get("hw_serial"))
            out.append({"drive": v.get("drive_key") or m, "mount": m, "name": v.get("name"), "format": "show" if not codes else "disabled", "reason": res["hits"][0]["text"] if codes else None,
                        "code": codes[0] if codes else None, "quarantined": q, "quarantine_note": "A format on this drive was interrupted. Do not trust it. Format it again, or use Disk Utility." if q else None})
        self._cache = (time.time(), out)
        return out

    def disk_utility_rows(self):
        """External disks with no mountable, writable volume: one plain row each (facts only; nothing is opened). Images-only mode looks at sandbox images only."""
        out = []
        if images_only():
            sr = sandbox_root()
            wholes = [w for im in _hdiutil_images() if sr and os.path.realpath(im["image-path"]).startswith(sr + os.sep) for w in im["wholes"]]
        else:
            r = _dsk("list", "-plist", "external", "physical")
            try:
                wholes = plistlib.loads(r.stdout).get("WholeDisks", []) if r and r.returncode == 0 else []
            except Exception:
                wholes = []
        for w in wholes:
            lst, info = _diskutil_list(w), _diskutil_info(w)
            e = _entry_for(lst, w) or {}
            vols_ = [p for p in list(e.get("Partitions") or []) + [e] if p.get("VolumeName") or p.get("MountPoint")]
            names = [p.get("VolumeName") for p in vols_] + [w]
            if early_protected(names, None, None) or any(p.get("VolumeName") and (protected_name(p.get("VolumeName")) or is_drive_copy_volume(p.get("VolumeName"))) for p in vols_):
                continue
            if any(p.get("MountPoint") for p in vols_):
                continue
            out.append({"disk": w, "size": int(info.get("TotalSize") or 0), "text": TEXT["no_partition_map"]})
        return out


COUNTDOWN_FLOOR_S = 5
RUN_WINDOW_S = 10
