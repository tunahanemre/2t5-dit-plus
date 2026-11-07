"""What is plugged in: detect, classify (card / backup drive / other), identify, and watch.

Everything here only READS the volume list and `diskutil info`. The two things it can DO to a volume, both on explicit
paths: remount a CARD read-only (so macOS cannot add .Spotlight/.fseventsd), and write the drive sentinel / card id file
when the user clicks Prepare / Register-with-ID-file.
"""
from __future__ import annotations
import os, plistlib, re, select, subprocess, threading, time, logging
from . import config, guard, drive_detect

log = logging.getLogger("dit.volumes")
DISKUTIL = "/usr/sbin/diskutil"

CAMERA_MARKERS = [  # (relative path, family)
    ("PRIVATE/M4ROOT", "Sony XAVC"), ("PRIVATE/XDROOT", "Sony XDCAM"), ("XDROOT", "Sony XDCAM"), ("M4ROOT", "Sony XAVC"),
    ("DCIM", "DCIM (stills / DSLR / action)"), ("CONTENTS", "Canon / Panasonic"), ("BPAV", "Panasonic P2/AVCHD"),
    ("CLIP", "Sony / BRAW clip folder"), ("PRIVATE/AVCHD", "AVCHD"), ("AVF_INFO", "Panasonic"),
    ("ARRI", "ARRI"), ("RED", "RED"), ("Blackmagic", "Blackmagic"),
]
CAMERA_NAME_RE = re.compile(r"(^[A-Z]\d{3}[A-Z]?\d{0,3}(_\d+)?(\.RDM|\.RDC)?$)|\.RDM$|\.RDC$|\.R3D$|\.braw$", re.I)


def _run(cmd, timeout=15):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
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


def camera_family(mount):
    for rel, fam in CAMERA_MARKERS:
        if os.path.isdir(os.path.join(mount, rel)):
            return fam
    try:
        for n in os.listdir(mount)[:200]:
            if n not in config.SKIP_NAMES and CAMERA_NAME_RE.search(n):
                return "RED / ARRI roll folder"
    except OSError:
        pass
    return sound_family(mount)


def sound_family(mount, depth=3, limit=300):
    """A field recorder's card (Sound Devices, Zoom, Tascam, Zaxcom ...): no camera folders, but Broadcast WAV files (bext / iXML header) within three levels. A plain music
    stick with ordinary WAVs is NOT a card: the header has to be a recorder's."""
    from . import bwf
    seen = 0
    base = mount.rstrip("/").count("/")
    try:
        for root, dirs, files in os.walk(mount):
            dirs[:] = sorted(d for d in dirs if d not in config.SKIP_NAMES and not d.startswith("."))
            if root.count("/") - base >= depth:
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


def classify(v):
    """-> (kind, why). kind: 'system' | 'drive' | 'card' | 'unclassified'."""
    m = v["mount"]
    if guard.excluded_name(v.get("name"), v.get("volume_name"), os.path.basename(m.rstrip("/"))):
        return "system", "excluded volume (never a card, never a target)"
    if guard.excluded_uuid(v.get("volume_uuid")):
        return "system", "excluded volume (never a card, never a target)"
    try:
        if os.path.realpath(m) == "/" or guard.dev(m) == guard.dev("/"):
            return "system", "boot volume"
    except OSError:
        return "system", "unreadable"
    if v["internal"] and not v.get("disk_image"):
        return "system", "internal disk"
    if guard.system_volume_name(v.get("name"), v.get("volume_name")):       # STUDIO-SYS-02/03: never a card, and the top level is not scanned; a destination only after an explicit Prepare
        if guard.sentinel_of(m):
            return "drive", "system volume with a drive sentinel (written only under its dedicated folder)"
        return "unclassified", "system volume: never a card; Prepare it as a destination to use it"
    if guard.sentinel_of(m):
        return "drive", "has a drive sentinel"
    fam = camera_family(m)
    if os.path.isfile(os.path.join(m, config.CARD_ID_FILE)):
        return "card", "card id file"
    if fam:
        v["family"] = fam
        return "card", fam
    return "unclassified", "no camera folders and no drive sentinel"


def read_card_id(mount):
    try:
        with open(os.path.join(mount, config.CARD_ID_FILE)) as f:
            return f.read().strip()[:80] or None
    except OSError:
        return None


def prepare_drive(mount, token):
    """Write the drive sentinel ONCE, on the user's click. Refuses the boot disk."""
    if guard.dev(mount) == guard.dev("/"):
        raise guard.GuardError("refusing the internal disk")
    if guard.excluded_name(os.path.basename(mount.rstrip("/"))) or guard.excluded_uuid(guard.volume_uuid(mount)):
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


def remount_readonly(v):
    """Unmount then mount the SAME device read-only. Returns (ok, note). If the read-only mount fails the card is mounted
    again as it was, so a failure never leaves a card unmounted."""
    if v.get("readonly_mount"):
        return True, "already read-only"
    dev_id = v.get("device")
    if not dev_id:
        return False, "no device id"
    r = subprocess.run([DISKUTIL, "unmount", v["mount"]], capture_output=True, timeout=60)
    if r.returncode != 0:
        return False, "could not unmount: " + (r.stderr or r.stdout).decode("utf-8", "replace").strip()[:120]
    r = subprocess.run(_mount_cmd("ro", dev_id, v["mount"]), capture_output=True, timeout=60)
    if r.returncode != 0:
        why = (r.stderr or r.stdout).decode("utf-8", "replace").strip()[:120]
        subprocess.run(_mount_cmd("rw", dev_id, v["mount"]), capture_output=True, timeout=60)
        subprocess.run([DISKUTIL, "mount", dev_id], capture_output=True, timeout=60)
        return False, "could not mount read-only: " + why
    return True, "remounted read-only"


def eject(mount):
    """Eject a volume (unmount + power down the disk). Never erases: `diskutil eject` only. The caller (door.py) has already refused while a copy runs."""
    r = subprocess.run([DISKUTIL, "eject", mount], capture_output=True, timeout=90)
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
        if n.startswith(".") or drive_detect.is_system_volume(n):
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
