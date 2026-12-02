"""What is plugged in: detect, classify (card / backup drive / other), identify, and watch.

Everything here only READS the volume list and `diskutil info`. The two things it can DO to a volume, both on explicit
paths: remount a CARD read-only (so macOS cannot add .Spotlight/.fseventsd), and write the drive sentinel / card id file
when the user clicks Prepare / Register-with-ID-file.
"""
from __future__ import annotations
import os, plistlib, re, select, subprocess, threading, time, logging
from . import config, guard, drive_detect, sysguard

log = logging.getLogger("dit.volumes")
DISKUTIL = "/usr/sbin/diskutil"

CAMERA_MARKERS = [  # (relative path, family)
    ("PRIVATE/M4ROOT", "Sony XAVC"), ("PRIVATE/XDROOT", "Sony XDCAM"), ("XDROOT", "Sony XDCAM"), ("M4ROOT", "Sony XAVC"),
    ("DCIM", "DCIM (stills / DSLR / action)"), ("CONTENTS", "Canon / Panasonic"), ("BPAV", "Panasonic P2/AVCHD"),
    ("CLIP", "Sony / BRAW clip folder"), ("PRIVATE/AVCHD", "AVCHD"), ("AVF_INFO", "Panasonic"),
    ("ARRI", "ARRI"), ("RED", "RED"), ("Blackmagic", "Blackmagic"),
]
WEAK_MARKERS = {"DCIM", "CLIP", "CONTENTS", "ARRI", "RED", "Blackmagic"}      # folder names an ordinary photo or work drive can have
WEAK_CARD_MAX = 1100 * 10**9          # a weak marker counts only on a volume up to about 1 TB ...
CARD_SIBLING_DIRS = {"dcim", "misc", "private", "clip", "contents", "arri", "red", "blackmagic", "avf_info", "bpav", "xdroot", "m4root", "mp_root", "sony", "canon", "avchd", "general", "thmbnl", "userdata"}


def _weak_marker_fits(mount, visible, capacity=None):
    """... and only when every other folder beside it is one a camera writes (a wedding or work folder next to DCIM means a drive, not a card)."""
    if not capacity:
        try:
            u = os.statvfs(mount)
            capacity = u.f_blocks * u.f_frsize
        except OSError:
            return False
    if capacity > WEAK_CARD_MAX:
        return False
    return all(n.lower() in CARD_SIBLING_DIRS for n in visible if os.path.isdir(os.path.join(mount, n)))


CAMERA_NAME_RE = re.compile(r"(^[A-Z]\d{3}[A-Z]?\d{0,3}(_\d+)?(\.RDM|\.RDC)?$)|\.RDM$|\.RDC$|\.R3D$|\.braw$", re.I)


def _run(cmd, timeout=15):
    try:
        r = sysguard.run(cmd, capture_output=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return r.stdout if r.returncode == 0 else None


def diskutil_plist(target):
    out = _run([DISKUTIL, "info", "-plist", target], timeout=15)
    if not out:
        return {}
    try:
        return plistlib.loads(out)
    except Exception:
        return {}


def physical_disk(mount):
    """Whole physical disk id for a mounted path ('disk5'); APFS volumes resolve through their physical store."""
    p = diskutil_plist(mount)
    stores = p.get("APFSPhysicalStores") or []
    if stores:
        return drive_detect.whole_disk(stores[0].get("APFSPhysicalStore"))
    return drive_detect.whole_disk(p.get("DeviceIdentifier"))


def probe(mount):
    """Identity + facts for one mounted volume."""
    p = diskutil_plist(mount)
    if not p:
        return None
    info = drive_detect.get_disk_info(mount)
    stores = p.get("APFSPhysicalStores") or []
    whole = drive_detect.whole_disk(stores[0].get("APFSPhysicalStore")) if stores else drive_detect.whole_disk(p.get("DeviceIdentifier"))
    try:
        usage = os.statvfs(mount)
        total, free = usage.f_blocks * usage.f_frsize, usage.f_bavail * usage.f_frsize
    except OSError:
        total = free = 0
    return {
        "name": os.path.basename(mount), "volume_name": p.get("VolumeName"), "mount": mount, "device": p.get("DeviceIdentifier"), "whole_disk": whole,
        "volume_uuid": drive_detect.clean_uuid(p.get("VolumeUUID")),
        "hw_serial": info.get("serial_number"), "serial_alt": info.get("serial_alt"),
        "model": info.get("device_model") or p.get("MediaName"), "fs": p.get("FilesystemName") or p.get("FilesystemType"),
        "capacity": p.get("VolumeTotalSpace") or p.get("TotalSize") or total, "free": free,
        "internal": bool(p.get("Internal")), "removable": bool(p.get("Removable") or p.get("RemovableMedia")),
        "ejectable": bool(p.get("Ejectable")), "bus": p.get("BusProtocol"), "writable": bool(p.get("WritableVolume", p.get("Writable", True))),
        "readonly_mount": not bool(p.get("WritableVolume", True)), "disk_image": (p.get("BusProtocol") == "Disk Image"),
    }


BMD_ROOT_CLIP_RE = re.compile(r"_C\d{3,4}(_\d+)?\.(mov|braw)$", re.I)      # Blackmagic clip names end in the clip counter: A001_11011530_C001.braw, Name_1_2023-01-06_1523_C0001.braw, 2T5-BMD6KPRO014_01250337_C001.mov


def camera_family(mount, capacity=None):
    """Positive evidence of a camera or recorder CARD LAYOUT at the root, else None. Hotfix 2026-11-08: never from media found deep inside a big drive (an archive drive with a
    sound bank three levels down was read as a recorder card and remounted read-only under a running ingest). A card's root is small: more than CARD_ROOT_MAX visible
    entries and it is a drive, not a card."""
    try:
        names = os.listdir(mount)
    except OSError:
        return None
    visible = [n for n in names if n not in config.SKIP_NAMES and not n.startswith(".")]
    if len(visible) > config.CARD_ROOT_MAX:
        return None
    for rel, fam in CAMERA_MARKERS:
        if os.path.isdir(os.path.join(mount, rel)):
            if rel in WEAK_MARKERS and not _weak_marker_fits(mount, visible, capacity):
                continue
            return fam
    for n in visible:
        if CAMERA_NAME_RE.search(n):
            return "RED / ARRI roll folder"
    if visible and all(BMD_ROOT_CLIP_RE.search(n) and os.path.isfile(os.path.join(mount, n)) for n in visible) and _weak_marker_fits(mount, visible, capacity):
        return "Blackmagic clips at the root"      # a Pocket / URSA card (or a Cloud proxy card) with its ProRes .mov / .braw clips straight in the root, no folder: every visible entry is a Blackmagic-named clip
    return sound_family(mount, depth=config.SOUND_CARD_DEPTH)


def is_card_root(root):
    """The one 'is this root a camera or recorder card' test every destination guard uses (offload side, Player export, dailies/proxy folders): our own card marker, or positive
    evidence of a camera layout at the root. A big drive that merely has a folder called Misc or Clip is a normal drive."""
    try:
        if os.path.exists(os.path.join(root, config.CARD_ID_FILE)):
            return True
        return camera_family(root) is not None
    except OSError:
        return False


def sound_family(mount, depth=config.SOUND_CARD_DEPTH, limit=300):
    """A field recorder's card (Sound Devices, Zoom, Tascam, Zaxcom ...): no camera folders, but Broadcast WAV files (bext / iXML header) in the root or one folder down
    (`depth` levels below the root; default 1). A plain music stick with ordinary WAVs is NOT a card: the header has to be a recorder's."""
    from . import bwf
    seen = 0
    base = mount.rstrip("/").count("/")
    try:
        for root, dirs, files in os.walk(mount):
            dirs[:] = sorted(d for d in dirs if d not in config.SKIP_NAMES and not d.startswith("."))
            if root.count("/") - base >= depth:         # files at this level are read; nothing below it is entered
                dirs[:] = []
            for n in sorted(files):
                if n.startswith("._") or os.path.splitext(n)[1].lower() not in (".wav", ".bwf"):
                    continue
                i = bwf.read(os.path.join(root, n))
                if i.get("ok") and (i.get("bext") or i.get("ixml")):
                    return "Sound recorder"
                seen += 1
                if seen >= 3:
                    return None
    except OSError:
        pass
    return None


def _disk_images_allowed():
    """Disk images are ignored by default (installers and updaters mount them). The test rig and anyone who really offloads from images turns them on:
    env DIT_ALLOW_DISK_IMAGES=1 or the setting allow_disk_images."""
    if os.environ.get("DIT_ALLOW_DISK_IMAGES"):
        return True
    try:
        from . import db
        return bool(db.get_setting("allow_disk_images", False))
    except Exception:
        return False


def classify(v):
    """-> (kind, why). kind: 'system' | 'drive' | 'card' | 'unclassified'."""
    m = v["mount"]
    if guard.excluded_name(v.get("name"), v.get("volume_name"), os.path.basename(m.rstrip("/"))):
        return "system", "excluded volume (never a card, never a target)"
    if guard.excluded_uuid(v.get("volume_uuid")):
        return "system", "excluded volume (never a card, never a target)"
    try:
        if os.path.realpath(m) == "/" or guard.dev(m) == guard.dev("/"):
            return "system", "this Mac's system disk"          # by device class: Macintosh HD, Data, Preboot, Recovery, VM share the boot device
    except OSError:
        return "system", "unreadable"
    if v["internal"] and not v.get("disk_image"):
        return "system", "this Mac's internal disk"
    if v.get("disk_image") and not _disk_images_allowed():
        return "system", "disk image (an installer or a mounted file), not a drive: ignored without asking"
    names = (v.get("name"), v.get("volume_name"), os.path.basename(m.rstrip("/")))
    if any(guard.is_drive_copy(n) for n in names if n):                    # the Drive-copy volume (role D) keeps its own lock and its own behaviour
        if not guard.drive_copy_enabled():                                  # locked: decided BEFORE any look at the volume (no sentinel stat on the Drive mirror), whatever it carries
            return "system", "Drive-copy volume while Drive copy is switched off: never a card or a backup drive, ignored without asking"
        if guard.sentinel_of(m):
            return "drive", "system volume with a drive sentinel (written only under its dedicated folder)"
        return "unclassified", "unknown drive: system volume, never a card; Prepare it as a destination to use it"      # switched on: reachable for Prepare (still never asked, see Hub._attach)
    # A 2T5- name, a vault marker or an old "system" list entry is NO reason any more (2026-11-10): the drive is a normal one and the popup asks what it is.
    if guard.sentinel_of(m):
        return "drive", "has a drive sentinel"
    never = guard.never_card_reason(m, v.get("name"), v.get("volume_name"), os.path.basename(m.rstrip("/")))
    if never:                                                              # his archive / system drives: never scanned for card layouts, nothing is done to them
        return "unclassified", "unknown drive: %s, never a card (nothing is done to it)" % never
    fam = camera_family(m, v.get("capacity"))
    if os.path.isfile(os.path.join(m, config.CARD_ID_FILE)):
        return "card", "card id file"
    if fam:
        v["family"] = fam
        return "card", fam
    return "unclassified", "unknown drive: no camera or recorder card layout at its root and no drive sentinel"


def read_card_id(mount):
    try:
        with open(os.path.join(mount, config.CARD_ID_FILE)) as f:
            return f.read().strip()[:80] or None
    except OSError:
        return None


def prepare_drive(mount, token):
    """Write the drive sentinel ONCE, on the user's click. Refuses the boot disk."""
    mount = os.path.realpath(mount)                                          # second lock (review sec-1): never trust the caller's path text
    if not guard.ismount(mount):
        raise guard.GuardError("not the root of a mounted drive: nothing written")
    why = guard.system_refusal(mount, os.path.basename(mount))
    if why:
        raise guard.GuardError(why)
    if guard.dev(mount) == guard.dev("/"):
        raise guard.GuardError("refusing the internal disk")
    if guard.excluded_name(os.path.basename(mount), include_ignore=False) or guard.excluded_uuid(guard.volume_uuid(mount), include_ignore=False):
        raise guard.GuardError("refusing an excluded volume")
    p = os.path.join(mount, config.DRIVE_SENTINEL)
    if os.path.exists(p):
        return open(p).read().strip()
    with open(p, "x") as f:
        f.write(token + "\n")
        f.flush(); os.fsync(f.fileno())
    return token


def write_card_id(mount, token):
    """The only write that can reach a card, and only on the user's explicit request."""
    p = os.path.join(mount, config.CARD_ID_FILE)
    if os.path.exists(p):
        return read_card_id(mount)
    with open(p, "x") as f:
        f.write(token + "\n")
        f.flush(); os.fsync(f.fileno())
    return token


def _mount_cmd(mode, dev_id, mount):
    """diskutil mount [readOnly] [-mountPoint M] dev. M is used only when it still exists or can be re-created by us (a private
    mount root); under /Volumes diskutil recreates the standard mount point itself."""
    cmd = [DISKUTIL, "mount"] + (["readOnly"] if mode == "ro" else [])
    parent = os.path.dirname(mount)
    if parent != "/Volumes" and os.access(parent, os.W_OK):
        try:
            os.makedirs(mount, exist_ok=True)
            cmd += ["-mountPoint", mount]
        except OSError:
            pass
    return cmd + [dev_id]


LSOF = "/usr/sbin/lsof"
_REMOUNT_LOCK = threading.Lock()


def open_by(mount):
    """Processes (other than this one) holding files open on the volume mounted at `mount`: -> (pids, problem). `problem` is set when the question could not be answered; the
    caller then treats the volume as busy (a remount is never done blind)."""
    if not os.path.exists(LSOF):
        return [], "could not check whether the volume is in use (lsof missing)"
    try:
        r = subprocess.run([LSOF, "-t", "--", mount], capture_output=True, timeout=30)
    except (subprocess.TimeoutExpired, OSError) as e:
        return [], "could not check whether the volume is in use (%s)" % type(e).__name__
    if r.returncode not in (0, 1):
        return [], "could not check whether the volume is in use (lsof exit %d)" % r.returncode
    me = os.getpid()
    return sorted({int(x) for x in r.stdout.decode("utf-8", "replace").split() if x.isdigit() and int(x) != me}), None


def remount_readonly(v):
    """Unmount then mount the SAME device read-only. Returns (ok, note). If the read-only mount fails the card is mounted
    again as it was, so a failure never leaves a card unmounted."""
    if v.get("readonly_mount"):
        return True, "already read-only"
    dev_id = v.get("device")
    if not dev_id:
        return False, "no device id"
    never = guard.never_card_reason(v["mount"], v.get("name"), v.get("volume_name"), os.path.basename(v["mount"].rstrip("/")))
    if never or guard.excluded_name(v.get("name"), v.get("volume_name")) or guard.excluded_uuid(v.get("volume_uuid")):          # last line of defence, whoever called
        return False, "refused: %s, not a card" % (never or "excluded volume")
    with _REMOUNT_LOCK:                              # one remount at a time: two attach events for the same card must not unmount/mount against each other
        pids, why = open_by(v["mount"])
        if pids or why:
            return False, "not remounted: " + ("a process has files open on it (pid %s)" % ",".join(map(str, pids[:6])) if pids else why)
        now = diskutil_plist(dev_id)                 # the other caller may have just done it: look again before touching anything
        if now and now.get("WritableVolume") is False:
            return True, "already read-only"
        return _remount_ro(v, dev_id)


def _remount_ro(v, dev_id):
    r = sysguard.run([DISKUTIL, "unmount", v["mount"]], capture_output=True, timeout=60)
    if r.returncode != 0:
        return False, "could not unmount: " + (r.stderr or r.stdout).decode("utf-8", "replace").strip()[:120]
    r = sysguard.run(_mount_cmd("ro", dev_id, v["mount"]), capture_output=True, timeout=60)
    if r.returncode != 0:
        why = (r.stderr or r.stdout).decode("utf-8", "replace").strip()[:120]
        sysguard.run(_mount_cmd("rw", dev_id, v["mount"]), capture_output=True, timeout=60)
        sysguard.run([DISKUTIL, "mount", dev_id], capture_output=True, timeout=60)
        return False, "could not mount read-only: " + why
    return True, "remounted read-only"


def eject(mount):
    """Eject a volume (unmount + power down the disk). Never erases: `diskutil eject` only. The caller (door.py) has already refused while a copy runs."""
    r = sysguard.run([DISKUTIL, "eject", mount], capture_output=True, timeout=90)
    if r.returncode != 0:
        return False, "could not eject: " + (r.stderr or r.stdout).decode("utf-8", "replace").strip()[:160]
    return True, "ejected"


def list_mounts(volumes=None):
    volumes = volumes or config.VOLUMES
    out = []
    try:
        names = sorted(os.listdir(volumes))
    except OSError:
        return out
    for n in names:
        if n.startswith(".") or drive_detect.is_system_volume(n) or sysguard.hidden_name(volumes, n):          # A001: never stat'ed (hard stop)
            continue
        m = os.path.join(volumes, n)
        try:
            if os.path.realpath(m) == "/" or not os.path.isdir(m):
                continue
        except OSError:
            continue
        out.append(m)
    return out


class Watcher(threading.Thread):
    """Event-driven: kqueue on the volumes directory wakes this thread the moment a volume appears or goes.
    A 4 s reconcile is only a safety net, and a wall-clock jump (sleep / wake) forces an immediate reconcile."""

    def __init__(self, on_change, volumes=None, tick=4.0):
        super().__init__(daemon=True, name="dit-watcher")
        self.on_change, self.volumes, self.tick = on_change, volumes or config.VOLUMES, tick
        self.stop = threading.Event()
        self.last_wall = time.time()
        self.woke_at = None
        self.known = None

    def run(self):
        kq = None
        fd = None
        try:
            fd = os.open(self.volumes, os.O_RDONLY)
            kq = select.kqueue()
            ev = select.kevent(fd, filter=select.KQ_FILTER_VNODE, flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                               fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_DELETE | select.KQ_NOTE_RENAME | select.KQ_NOTE_ATTRIB | select.KQ_NOTE_LINK)
            kq.control([ev], 0, 0)
        except Exception as e:
            log.warning("kqueue unavailable (%s): falling back to 1 s reconcile", e)
            kq = None
        self._reconcile("start")
        try:
            self._loop(kq)
        finally:
            for c in (kq,):
                try: c and c.close()
                except OSError: pass
            try: fd is not None and os.close(fd)
            except OSError: pass

    def _loop(self, kq):
        while not self.stop.is_set():
            try:
                if kq is not None:
                    got = kq.control(None, 8, 1.0 if self.stop.is_set() else self.tick)
                else:
                    time.sleep(1.0); got = []
                now = time.time()
                woke = (now - self.last_wall) > (self.tick * 3 + 10)
                self.last_wall = now
                if woke:
                    self.woke_at = now
                    time.sleep(1.5)                       # let the readers re-enumerate after wake
                if got:
                    time.sleep(0.4)                       # debounce: a mount fires several events
                self._reconcile("wake" if woke else ("event" if got else "tick"))
            except Exception:
                log.exception("watcher loop")
                time.sleep(1)

    def _reconcile(self, why):
        cur = set(list_mounts(self.volumes))
        if self.known is None or cur != self.known or why == "wake":
            prev = self.known or set()
            self.known = cur
            try:
                self.on_change(sorted(cur - prev), sorted(prev - cur), why)
            except Exception:
                log.exception("on_change")
