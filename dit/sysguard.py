"""The ONE gateway for drive tools (diskutil, hdiutil, the USB walk of ioreg) and the fake volume layer of test mode (2026-11-11).

Why: with the live servers making zero diskutil calls, about 1,200 diskutil processes (470 a minute) still came from DIT+ test servers. They probed REAL volumes
(/Volumes/STUDIO-SYS-02, STUDIO-SYS-03, Untitled, STUDIO-ARCHIVE-A), drove macOS storagekitd over 100 % CPU and the load average to about 140. A test server that is started without a
private volumes folder reads the real /Volumes, and even with one it asked the real `diskutil` about plain test folders.

Three parts, all in this file:

1. FAKE VOLUME SOURCE (test mode only: env DIT_TEST_MODE=1, set by tests/testenv.py, inherited by every server a test starts).
   In test mode a call to diskutil / hdiutil / the ioreg USB walk is ANSWERED FROM A REGISTRY, never run. The registry is a folder of small plist files (env DIT_TEST_FAKE_DIR),
   one per volume the TEST attached (tests/helpers.py Imgs.attach records it: the test process asks the real diskutil ONCE about its own image, a server never does).
   Mount state, read-only flag and free space are read live (os.path.ismount, os.statvfs: no process). A volume nobody registered but that sits under a private mount root of the
   test is described by ONE call the first time it is seen (logged as `discover`), then served from the registry. Anything else is not a volume (diskutil's own answer for a folder).
   The mutating verbs (mount, unmount, eject, eraseVolume) still run for real, but ONLY against a volume or device the test created; they are logged as `real` in calls.log.

2. TRIPWIRE (test mode only). Any call that reaches a real /Volumes path (a volume that is not the one the test sandbox itself sits on) or a diskutil / hdiutil / mdutil
   that does not come through this gateway raises VolumeTripwire at once. VolumeTripwire is a BaseException on purpose: no `except Exception` in the app can swallow it. It is also
   appended to DIT_TEST_FAKE_DIR/tripwire.log, which tests/conftest.py and tests/helpers.py turn into a failed test with the message below. Implemented as a Python audit hook
   (listdir, scandir, open, subprocess) plus guards on os.statvfs and shutil.disk_usage; frames of the test harness (tests/) are exempt for subprocess (the harness attaches images).

3. A001 HARD STOP (test mode ALWAYS; outside test mode when the launch file says so: DIT_HARD_OFF_LIMITS=1, or DIT_OFF_LIMITS_VOLUMES names A001). A volume named like A001 or
   CAMA_A001 (the name has the token A001 between non-alphanumerics) is never listed, read, probed, scanned or described through this gateway.
   Production on a stranger's Mac does not hard-code a card name: a stranger's A001 card is a card (see dit/config.py).

Production behaviour: outside test mode `run()` is subprocess.run with the A001 check in front, nothing else.
"""
from __future__ import annotations
import hashlib, os, plistlib, re, subprocess, sys, tempfile, threading, time

_THIS = os.path.abspath(__file__)
_PKG_DIR = os.path.dirname(_THIS) + os.sep
_ROOT = os.path.dirname(os.path.dirname(_THIS))
_TESTS_DIR = os.path.join(_ROOT, "tests") + os.sep
_SERVER_PY = os.path.join(_ROOT, "server.py")

_A001 = re.compile(r"(?i)(^|[^a-z0-9])a001([^a-z0-9]|$)")
DRIVE_TOOLS = ("diskutil", "hdiutil", "mdutil", "tmutil", "system_profiler")
READ_VERBS = ("info", "list", "activity", "apfs")
MUTATING = ("mount", "unmount", "unmountdisk", "mountdisk", "eject", "erasevolume", "erasedisk", "partitiondisk", "reformat", "repairvolume", "enableownership", "rename", "umount")
BOOT = {"DeviceIdentifier": "disk3s1s1", "DeviceNode": "/dev/disk3s1s1", "VolumeName": "Macintosh HD", "MountPoint": "/", "Internal": True, "OSInternalMedia": True,
        "VolumeUUID": "00000000-0000-0000-0000-00000000B007", "APFSPhysicalStores": [{"APFSPhysicalStore": "disk0s2"}], "FilesystemType": "apfs", "FilesystemName": "APFS",
        "WritableVolume": True, "Writable": True, "TotalSize": 500000000000, "VolumeTotalSpace": 500000000000, "BusProtocol": "Apple Fabric", "Ejectable": False, "Removable": False}
STATS = {"fake": 0, "real": 0, "discover": 0, "refresh": 0, "tripwire": 0}
_local = threading.local()
_cache = {"key": None, "recs": []}
_cache_lock = threading.Lock()
_installed = False
_mount_inflight = [0]            # real `diskutil mount` calls of this process that have not returned: a volume that appears meanwhile is registered by them, not discovered


class VolumeTripwire(BaseException):
    """A test (or a test's server) reached a real volume or a real diskutil. BaseException: `except Exception` in the app cannot hide it."""


def test_mode():
    return os.environ.get("DIT_TEST_MODE") == "1"


def _extra_test_roots():
    """More folders where a test may mount its own disk image: one path per line in `<private dir>/test_roots.txt` (the studio's sandbox; no file = none). Read here, not through dit.config: config imports this module."""
    d = os.environ.get("DIT_PRIVATE_DIR") or os.path.join(os.environ.get("DIT_STATE_DIR") or os.path.join(os.path.expanduser("~"), "Library", "Application Support", "2T5-DIT-state"), "private")
    try:
        with open(os.path.join(d, "test_roots.txt"), encoding="utf-8") as f:
            return [x.strip() for x in f if x.strip() and not x.lstrip().startswith("#")]
    except OSError:
        return []


# ---- A001 -------------------------------------------------------------------------------------------------------------------------------------------------
def hard_stop_enabled():
    if test_mode() or os.environ.get("DIT_HARD_OFF_LIMITS") == "1":
        return True
    return any(x.strip().lower() == "a001" for x in os.environ.get("DIT_OFF_LIMITS_VOLUMES", "").split(","))


def a001_name(name):
    """A volume NAME with the token A001 (A001, CAMA_A001, A001 2). Clip and folder names deeper in a path (A001C002_..., A001_C002) are not volume names: callers pass names of volumes only."""
    return bool(name) and bool(_A001.search(str(name)))


def hard_off_limits(name):
    """True when this volume name is never touched (see the module text for when the stop is on)."""
    return hard_stop_enabled() and a001_name(name)


def volume_of(path):
    """The volume name of a path under /Volumes ('/Volumes/A001/x' -> 'A001'), else None."""
    p = str(path)
    if p.startswith("/Volumes/"):
        return p[len("/Volumes/"):].split("/", 1)[0] or None
    return None


def _a001_in_args(argv):
    """An argument that is a path under /Volumes/<name> with an A001 name (a test image named A001 under a private mount root is data, not the real card)."""
    for a in argv:
        v = volume_of(a)
        if v and a001_name(v):
            return str(a)
    return None


def hidden_name(volumes_dir, name):
    """A volume folder the listing code skips before it stats, reads or asks about it: an A001 name directly under the real /Volumes (when the stop is on)."""
    try:
        return hard_stop_enabled() and a001_name(name) and os.path.realpath(volumes_dir) == "/Volumes"
    except OSError:
        return False


def refuse_a001(argv):
    hit = _a001_in_args(argv)
    if hit and hard_stop_enabled():
        _violation("A001 is off limits: a volume named like A001 is never read, listed, scanned or described (%s)" % hit, argv)


# ---- test-mode plumbing ------------------------------------------------------------------------------------------------------------------------------------
def fake_dir():
    d = os.environ.get("DIT_TEST_FAKE_DIR")
    if not d:
        d = os.path.join(tempfile.gettempdir(), "dit-fake-volumes-%d" % os.getppid())
    os.makedirs(d, exist_ok=True)
    return d


def _log(kind, text):
    try:
        with open(os.path.join(fake_dir(), "calls.log"), "a") as f:
            f.write("%s\t%d\t%s\t%s\n" % (time.strftime("%H:%M:%S"), os.getpid(), kind, text[:300].replace("\n", " ")))
    except OSError:
        pass


def _violation(msg, argv=None):
    STATS["tripwire"] += 1
    full = "DIT+ TEST TRIPWIRE: %s%s. In test mode a test sees ONLY the volumes it attached itself (tests/helpers.py Imgs, DIT_VOLUMES, DIT_TEST_FAKE_DIR); never the real /Volumes, never a real diskutil." % (
        msg, (" [" + " ".join(map(str, argv))[:200] + "]") if argv else "")
    try:
        with open(os.path.join(fake_dir(), "tripwire.log"), "a") as f:
            f.write("%s pid=%d %s\n" % (time.strftime("%H:%M:%S"), os.getpid(), full))
    except OSError:
        pass
    raise VolumeTripwire(full)


def tripwire_log():
    """-> list of lines the tripwire wrote in this test run (the harness fails the test when it is not empty)."""
    try:
        with open(os.path.join(fake_dir(), "tripwire.log")) as f:
            return [x.rstrip("\n") for x in f if x.strip()]
    except OSError:
        return []


def clear_tripwire_log():
    try:
        os.remove(os.path.join(fake_dir(), "tripwire.log"))
    except OSError:
        pass


def calls_log():
    try:
        with open(os.path.join(fake_dir(), "calls.log")) as f:
            return [x.rstrip("\n") for x in f if x.strip()]
    except OSError:
        return []


def _vol_root(path):
    """The sandbox-side volumes: names under /Volumes that hold the repo, the temp dir, the test root, the state and data folders, the cwd. A real-volume check is 'a /Volumes/<X> where X is not one of these'."""
    out = set()
    cands = [_ROOT, tempfile.gettempdir(), os.environ.get("DIT_TEST_ROOT", ""), os.environ.get("DIT_STATE_DIR", ""), os.environ.get("DIT_DATA", ""), os.environ.get("HOME", ""),
             os.environ.get("DIT_VOLUMES", ""), os.environ.get("DIT_MOUNT_ROOT", ""), os.environ.get("DIT_TEST_VOLUMES", ""), os.environ.get("DIT_FS_VOLUMES_DIR", ""), os.getcwd()]
    for c in cands:
        if not c:
            continue
        for p in (c, os.path.realpath(c)):
            v = volume_of(p)
            if v:
                out.add(v)
    out.update(("Macintosh HD", "Macintosh HD - Data"))
    return out


_own_vols = {"at": 0.0, "set": set()}


def _own():
    now = time.monotonic()
    if now - _own_vols["at"] > 5.0 or not _own_vols["set"]:
        _own_vols["set"], _own_vols["at"] = _vol_root(None), now
    return _own_vols["set"]


def real_volume_path(path):
    """True when `path` is under a real /Volumes/<X> that the test sandbox does not itself sit on (or is /Volumes itself)."""
    try:
        p = os.fspath(path)
    except TypeError:
        return False
    if isinstance(p, bytes):
        try:
            p = p.decode()
        except UnicodeDecodeError:
            return False
    if p.rstrip("/") == "/Volumes":
        return True
    v = volume_of(p)
    if v is None:
        return False
    if a001_name(v):
        return True
    return v not in _own()


def check_path(path, what="read"):
    """Raise VolumeTripwire when the path is a real volume (test mode); always raise for an A001 volume when the hard stop is on."""
    if test_mode():
        if real_volume_path(path):
            _violation("%s of the real volume path %s" % (what, path))
    elif hard_stop_enabled():
        v = volume_of(os.fspath(path)) if path else None
        if v and a001_name(v):
            _violation("%s of an A001 volume (%s)" % (what, path))


# ---- registry ----------------------------------------------------------------------------------------------------------------------------------------------
def _key(mount):
    return hashlib.sha1(os.path.realpath(mount).encode()).hexdigest()[:16]


def _recs():
    d = fake_dir()
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".plist"))
        key = tuple((n, os.stat(os.path.join(d, n)).st_mtime_ns) for n in names)
    except OSError:
        return []
    with _cache_lock:
        if _cache["key"] == key:
            return _cache["recs"]
    recs = []
    for n in names:
        try:
            with open(os.path.join(d, n), "rb") as f:
                r = plistlib.load(f)
            r["_file"] = n
            recs.append(r)
        except Exception:
            continue
    with _cache_lock:
        _cache["key"], _cache["recs"] = key, recs
    return recs


def _real(argv, timeout=60):
    """The only place in test mode that starts a drive tool for real. Marks the thread so the audit hook lets it through."""
    _local.gw = getattr(_local, "gw", 0) + 1
    try:
        return subprocess.run(list(argv), capture_output=True, timeout=timeout)
    finally:
        _local.gw -= 1


def _whole(dev):
    m = re.match(r"(?:/dev/)?(disk\d+)", dev or "")
    return m.group(1) if m else None


def _plist_of(argv, timeout=30):
    r = _real(argv, timeout)
    if r.returncode != 0 or not r.stdout:
        return {}
    try:
        p = plistlib.loads(r.stdout)
        return p if isinstance(p, dict) else {}
    except Exception:
        return {}


def register_attached(mount, dev_entry=None, image=None):
    """Record a volume the TEST created. Called by the test process after its own `hdiutil attach` (tests/helpers.py Imgs.attach). ONE real look at the test's own image: this is the
    only place a diskutil process is started for a volume in test mode, and it belongs to the test, not to a server. No-op outside test mode."""
    if not test_mode():
        return None
    mount = os.path.realpath(mount)
    info = _plist_of(["diskutil", "info", "-plist", mount])
    dev = _whole_dev = (dev_entry or "").replace("/dev/", "") or info.get("DeviceIdentifier") or ""
    whole = _whole(dev) or _whole(info.get("DeviceIdentifier"))
    t = _real(["diskutil", "info", mount])
    rec = {"mount": mount, "device": info.get("DeviceIdentifier") or dev, "whole": whole, "image": image or "", "info": info, "text": t.stdout.decode("utf-8", "replace") if t.returncode == 0 else "",
           "at": time.time()}
    if whole:
        rec["winfo"] = _plist_of(["diskutil", "info", "-plist", whole])
        wt = _real(["diskutil", "info", whole])
        rec["wtext"] = wt.stdout.decode("utf-8", "replace") if wt.returncode == 0 else ""
        rec["wlist"] = _plist_of(["diskutil", "list", "-plist", whole])
    pw = _whole(((info.get("APFSPhysicalStores") or [{}])[0] or {}).get("APFSPhysicalStore"))
    if pw and pw != whole:                                       # an APFS image: the volume sits in a synthesized container (disk5), the image itself is another disk (disk4): the code under test asks about both
        rec["pwhole"] = pw
        rec["pwinfo"] = _plist_of(["diskutil", "info", "-plist", pw])
        pt = _real(["diskutil", "info", pw])
        rec["pwtext"] = pt.stdout.decode("utf-8", "replace") if pt.returncode == 0 else ""
        rec["pwlist"] = _plist_of(["diskutil", "list", "-plist", pw])
    _write(rec)
    _log("register", "%s %s" % (mount, rec["device"]))
    return rec


def _write(rec):
    rec = {k: v for k, v in rec.items() if k != "_file"}
    path = os.path.join(fake_dir(), _key(rec["mount"]) + ".plist")
    tmp = path + ".tmp%d.%d" % (os.getpid(), threading.get_ident())      # per thread: two threads writing one record must not share a temp file
    with open(tmp, "wb") as f:
        plistlib.dump(rec, f)
    os.replace(tmp, path)


def unregister(mount):
    try:
        os.remove(os.path.join(fake_dir(), _key(mount) + ".plist"))
    except OSError:
        pass


def register_unmounted_image(whole, image=""):
    """A test attached an image with -nomount (connected, not mounted): `diskutil list virtual` must see it, and a mount of it must be allowed. Real look once, by the test."""
    if not test_mode():
        return None
    whole = _whole(whole)
    wlist = _plist_of(["diskutil", "list", "-plist", whole])
    rec = {"mount": "nomount:" + whole, "device": whole, "whole": whole, "image": image, "info": {}, "text": "", "winfo": _plist_of(["diskutil", "info", "-plist", whole]), "wtext": "", "wlist": wlist,
           "unmounted": True, "at": time.time(), "parts": {}}
    for disk in wlist.get("AllDisksAndPartitions", []):                                  # `diskutil info` of each partition of the not-mounted image, taken once by the test
        for p in list(disk.get("Partitions", [])) + list(disk.get("APFSVolumes", [])):
            dv = p.get("DeviceIdentifier")
            if dv and re.fullmatch(r"disk\d+s\d+", dv):
                rec["parts"][dv] = _plist_of(["diskutil", "info", "-plist", dv])
    path = os.path.join(fake_dir(), hashlib.sha1(rec["mount"].encode()).hexdigest()[:16] + ".plist")
    with open(path, "wb") as f:
        plistlib.dump(rec, f)
    _log("register", "nomount %s" % whole)
    return rec


def _find(target):
    """The registered record for a mount path (or a path inside it), a device id (disk5s2 or /dev/disk5s2) or a whole disk; (record, 'vol'|'whole') or (None, None)."""
    t = str(target)
    recs = _recs()
    if t.startswith("/dev/"):
        t = t[5:]
    if re.fullmatch(r"disk\d+(s\d+)*", t):
        for r in recs:
            if t == r.get("device"):
                return r, "vol"
        for r in recs:
            if t == r.get("whole"):
                return r, "whole"
        for r in recs:
            if t == r.get("pwhole"):                     # the disk image under an APFS container
                return r, "pwhole"
        for r in recs:                                   # another partition of a registered image
            if _whole(t) == r.get("whole"):
                return r, "part"
        return None, None
    try:
        real = os.path.realpath(t)
    except OSError:
        return None, None
    best = None
    for r in recs:
        m = r.get("mount") or ""
        if real == m or real.startswith(m.rstrip("/") + "/"):
            if best is None or len(m) > len(best.get("mount", "")):
                best = r
    return best, ("vol" if best else None)


def _under_private_root(path):
    """A path under a folder that only the test's own mounts live in (DIT_VOLUMES, DIT_MOUNT_ROOT, DIT_TEST_VOLUMES), never the real /Volumes."""
    try:
        real = os.path.realpath(str(path))
    except OSError:
        return False
    if real == "/" or real == "/Volumes" or real.startswith("/Volumes/") and volume_of(real) not in _own():
        return False
    for k in ("DIT_VOLUMES", "DIT_MOUNT_ROOT", "DIT_TEST_VOLUMES", "DIT_FS_VOLUMES_DIR"):
        r = os.environ.get(k)
        if r and os.path.realpath(r) not in ("/", "/Volumes") and (real == os.path.realpath(r) or real.startswith(os.path.realpath(r).rstrip("/") + "/")):
            return True
    for base in (tempfile.gettempdir(), os.environ.get("DIT_TEST_ROOT", "")) + tuple(_extra_test_roots()):      # a test mounts its own image anywhere in its temp / sandbox folders (hdiutil -mountpoint)
        if base:
            b = os.path.realpath(base).rstrip("/")
            if b and real.startswith(b + "/"):
                return True
    return False


def discover(mount):
    """A mount point under a private test root that nobody registered: ONE real look, recorded. -> record or None."""
    mount = os.path.realpath(mount)
    top = mount
    for k in ("DIT_VOLUMES", "DIT_MOUNT_ROOT", "DIT_TEST_VOLUMES", "DIT_FS_VOLUMES_DIR"):                  # the mount is the first folder below the private root
        r = os.environ.get(k)
        if r:
            r = os.path.realpath(r).rstrip("/")
            if mount.startswith(r + "/"):
                top = os.path.join(r, mount[len(r) + 1:].split("/", 1)[0])
                break
    if not os.path.ismount(top):                              # a mount point somewhere in the test's temp / sandbox folders: the nearest mounted folder above the path
        up = mount
        while up not in ("/", "") and not os.path.ismount(up):
            up = os.path.dirname(up)
        if up in ("/", "") or not _under_private_root(up):
            return None
        top = up
    t_end = time.time() + 3
    while True:                                               # the test registers its own image right after `hdiutil attach` returns (about 0.5 s), and the app's own mount registers it when diskutil mount ends (up to 40 s on a busy Mac): wait for that, do not ask diskutil
        rec, _k = _find(top)
        if rec is not None:
            return rec
        if time.time() > t_end and not _mount_inflight[0]:
            break
        if time.time() > t_end + 90:
            break
        time.sleep(0.05)
    STATS["discover"] += 1
    _log("discover", top)
    return register_attached(top)


def _live(rec, d):
    d = dict(d)
    m = rec.get("mount", "")
    mounted = (not rec.get("unmounted")) and os.path.ismount(m)
    if not mounted and rec.get("moved_to") and "MountPoint" in d:
        d["MountPoint"] = rec["moved_to"]                    # an erase mounted the new volume under /Volumes: reported, never opened (no statvfs)
        return d
    if "MountPoint" in d or mounted:
        d["MountPoint"] = m if mounted else ""
    if mounted:
        try:
            st = os.statvfs(m)
            ro = bool(st.f_flag & os.ST_RDONLY)
            d["WritableVolume"], d["Writable"] = (not ro), (not ro)
            for k in ("VolumeFreeSpace", "FreeSpace"):
                if k in d:
                    d[k] = st.f_bavail * st.f_frsize
        except OSError:
            pass
    return d


def _mounted_map():
    """device id -> mount point, for every registered volume that is mounted RIGHT NOW (os.path.ismount: no process)."""
    m = {}
    for r in _recs():
        if not r.get("unmounted") and os.path.ismount(r.get("mount", "")):
            m[r.get("device")] = r["mount"]
    return m


def _live_list(rec, mm=None):
    mm = _mounted_map() if mm is None else mm
    out = plistlib.loads(plistlib.dumps(rec.get("wlist") or {"AllDisksAndPartitions": []}))
    for disk in out.get("AllDisksAndPartitions", []):
        for p in list(disk.get("Partitions", [])) + list(disk.get("APFSVolumes", [])):
            if p.get("DeviceIdentifier") in mm:
                p["MountPoint"] = mm[p["DeviceIdentifier"]]
            else:
                p.pop("MountPoint", None)
    return out


def unregister_unmounted_image(whole):
    whole = _whole(whole)
    try:
        os.remove(os.path.join(fake_dir(), hashlib.sha1(("nomount:" + str(whole)).encode()).hexdigest()[:16] + ".plist"))
    except OSError:
        pass


# ---- the fake diskutil / hdiutil ----------------------------------------------------------------------------------------------------------------------------
def _done(argv, rc=0, out=b"", err=b""):
    return subprocess.CompletedProcess(list(argv), rc, out, err)


def _flags_target(args):
    flags = [a for a in args if a.startswith("-")]
    rest = [a for a in args if not a.startswith("-")]
    return flags, rest


def _fake_diskutil(argv, timeout):
    args = [str(a) for a in argv[1:]]
    verb = (args[0] if args else "").lower()
    rest = args[1:]
    if verb in READ_VERBS:
        STATS["fake"] += 1
        flags, tgt = _flags_target(rest)
        plist = "-plist" in flags
        if verb == "info":
            if not tgt:
                return _done(argv, 1, b"", b"Could not find disk\n")
            t = tgt[-1]
            if t == "/":
                return _done(argv, 0, plistlib.dumps(BOOT) if plist else b"   Device Identifier:         disk3s1s1\n   Device Node:               /dev/disk3s1s1\n   Volume Name:               Macintosh HD\n   Mount Point:               /\n")
            v = volume_of(t)
            if v and a001_name(v):
                _violation("diskutil info of an A001 volume (%s)" % t, argv)
            if t.startswith("/") and real_volume_path(t):
                _violation("diskutil info of the real volume path %s" % t, argv)
            rec, kind = _find(t)
            if rec is None and t.startswith("/") and _under_private_root(t):
                rec = discover(t)
                kind = "vol" if rec else None
            if rec is not None and rec.get("stale") and os.path.ismount(rec.get("mount", "")):
                STATS["refresh"] += 1
                _log("refresh", rec["mount"])
                rec = register_attached(rec["mount"], rec.get("device"), rec.get("image")) or rec
            elif rec is not None and rec.get("stale"):
                rec = _refresh_stale_by_device(rec) or rec           # an erase remounted the volume elsewhere (see _refresh_stale_by_device)
                kind = "vol" if t.replace("/dev/", "") == rec.get("device") else kind
            if rec is None:
                _log("fake-miss", "info %s" % t)
                return _done(argv, 1, b"", b"Could not find disk: %s\n" % t.encode())
            if kind == "pwhole":
                d, txt = rec.get("pwinfo") or {}, rec.get("pwtext") or ""
            elif kind == "whole":
                d, txt = rec.get("winfo") or {}, rec.get("wtext") or ""
            elif kind == "part" and t.replace("/dev/", "") in (rec.get("parts") or {}):
                d, txt = dict(rec["parts"][t.replace("/dev/", "")]), ""
                mm = _mounted_map()
                if "MountPoint" in d or d.get("DeviceIdentifier") in mm:
                    d["MountPoint"] = mm.get(d.get("DeviceIdentifier"), "")
            elif kind == "part":
                d, txt = {}, ""
            else:
                d, txt = _live(rec, rec.get("info") or {}), rec.get("text") or ""
            if not d and not txt:
                return _done(argv, 1, b"", b"Could not find disk: %s\n" % t.encode())
            return _done(argv, 0, plistlib.dumps(d) if plist else txt.encode())
        if verb == "list":
            wanted = [x for x in tgt]
            recs = _recs()
            disks = []
            if wanted and re.fullmatch(r"disk\d+", wanted[0].replace("/dev/", "")):
                w = _whole(wanted[0])
                for r in recs:
                    if r.get("whole") == w:
                        if r.get("stale") and not os.path.ismount(r.get("mount", "")):
                            r = _refresh_stale_by_device(r) or r      # the post-erase check lists the disk first: it must see the new volume name
                        disks = _live_list(r).get("AllDisksAndPartitions", [])
                        break
                    if r.get("pwhole") == w:
                        disks = (r.get("pwlist") or {}).get("AllDisksAndPartitions", [])
                        break
                else:
                    return _done(argv, 1, b"", b"Could not find disk: %s\n" % wanted[0].encode())
            elif "virtual" in [x.lower() for x in wanted]:
                seen = set()
                for r in recs:
                    for dsk in _live_list(r).get("AllDisksAndPartitions", []):
                        if dsk.get("DeviceIdentifier") not in seen:
                            seen.add(dsk.get("DeviceIdentifier")); disks.append(dsk)
            out = {"AllDisks": [x.get("DeviceIdentifier") for x in disks], "AllDisksAndPartitions": disks, "VolumesFromDisks": [], "WholeDisks": [x.get("DeviceIdentifier") for x in disks]}
            return _done(argv, 0, plistlib.dumps(out) if plist else b"")
        return _done(argv, 0, plistlib.dumps({}) if "-plist" in rest else b"")
    if verb in MUTATING:
        flags, tgt = _flags_target(rest)
        dev_or_path = tgt[-1] if tgt else ""
        ok = False
        if dev_or_path:
            rec, _k = _find(dev_or_path)
            if rec is None and dev_or_path.startswith("/") and _under_private_root(dev_or_path) and os.path.ismount(os.path.realpath(dev_or_path)):
                rec = discover(dev_or_path)
            ok = rec is not None
        if verb == "mount" and "-mountPoint" in rest:                              # mounting a registered device onto a private mount folder
            i = rest.index("-mountPoint")
            ok = ok and i + 1 < len(rest) and not real_volume_path(rest[i + 1]) and os.path.realpath(rest[i + 1]) not in ("/", "/Volumes")
        if not ok:
            _violation("diskutil %s of a device or path the test did not create (%s)" % (verb, dev_or_path), argv)
        _log("real", " ".join(args))
        STATS["real"] += 1
        if verb == "mount":
            _mount_inflight[0] += 1
        try:
            return _real(argv, timeout)
        finally:                                                                      # also when diskutil timed out
            if verb in ("erasevolume", "erasedisk", "rename", "reformat", "partitiondisk"):
                _mark_stale(dev_or_path)
            if verb == "mount" and "-mountPoint" in rest:                           # a connected-not-mounted test image was just mounted by the app: it is the test's own, describe it now
                mp = rest[rest.index("-mountPoint") + 1]
                for _ in range(40):                                                   # the mount shows up a moment after diskutil exits
                    if os.path.ismount(os.path.realpath(mp)):
                        break
                    time.sleep(0.1)
                if _find(mp)[0] is None and os.path.ismount(os.path.realpath(mp)):
                    prev, _k = _find(dev_or_path)
                    if not _register_from_parts(prev, mp, dev_or_path):
                        register_attached(mp, dev_or_path, (prev or {}).get("image"))
            if verb == "mount":
                _mount_inflight[0] -= 1                                               # only now: a volume the watcher sees meanwhile waits for the registration above
    _violation("diskutil %s is not a verb DIT+ uses in a test" % verb, argv)


def _synth_text(info):
    """The few lines of `diskutil info` text that dit/drive_detect.parse_diskutil_info reads, rebuilt from the plist (no process)."""
    L = ["   Device Identifier:         %s" % info.get("DeviceIdentifier", ""), "   Volume Name:               %s" % info.get("VolumeName", ""),
         "   File System Personality:   %s" % (info.get("FilesystemName") or info.get("FilesystemType") or ""), "   Volume UUID:               %s" % info.get("VolumeUUID", "")]
    sz = info.get("TotalSize") or info.get("VolumeTotalSpace")
    if sz:
        L.append("   Disk Size:                 %.1f MB (%d Bytes)" % (sz / 1e6, sz))
    return "\n".join(L) + "\n"


def _register_from_parts(prev, mount, dev):
    """A test image that was attached with -nomount and has just been mounted by the app: its facts are in the record the test made (`parts`), so no diskutil process is needed. -> True when done."""
    d = _whole(dev) if dev else None
    part = ((prev or {}).get("parts") or {}).get(str(dev).replace("/dev/", ""))
    if not prev or not part:
        return False
    info = dict(part); info["MountPoint"] = os.path.realpath(mount)
    _write({"mount": os.path.realpath(mount), "device": info.get("DeviceIdentifier") or dev, "whole": d, "image": prev.get("image", ""), "info": info, "text": _synth_text(info),
            "winfo": prev.get("winfo") or {}, "wtext": "", "wlist": prev.get("wlist") or {}, "at": time.time()})
    _log("register-synth", mount)
    return True


def _mark_stale(target):
    """After an erase / rename the registry copy is stale (new name, new UUID): the next read of that volume looks again, once. mount / unmount / eject change nothing static (the live view covers them)."""
    rec, _k = _find(target)
    if rec:
        rec = dict(rec); rec["stale"] = True
        _write(rec)


def _refresh_stale_by_device(rec):
    """An erase makes diskutil mount the NEW volume under /Volumes/<new name>, so the old private mount path is no longer a mount and the stale record (old name, old UUID) could never be refreshed
    through that path: the app read the pre-erase facts for ever and reported "the new volume was not found". Look again, once, by the device the TEST created (read-only `diskutil info` / `list`
    of that device), and refresh the record IN PLACE (same key, same private mount). Where diskutil mounted the volume is kept as `moved_to` and only REPORTED (as the MountPoint); the tripwire
    never lets anything open that /Volumes path, so the app's own `rehome` (unmount, mount back under the private root) is what brings the volume home. Disk IMAGES only; -> the record or None."""
    dev = rec.get("device") or ""
    if not rec.get("image") or not re.fullmatch(r"disk\d+s\d+", dev):
        return None
    info = _plist_of(["diskutil", "info", "-plist", dev])
    if not info or info.get("DeviceIdentifier") != dev or info.get("BusProtocol") != "Disk Image":
        return None
    whole = rec.get("whole") or _whole(dev)
    new = dict(rec)
    new.pop("stale", None)
    new["info"] = info
    t = _real(["diskutil", "info", dev])
    new["text"] = t.stdout.decode("utf-8", "replace") if t.returncode == 0 else ""
    if whole:
        new["winfo"] = _plist_of(["diskutil", "info", "-plist", whole])
        new["wlist"] = _plist_of(["diskutil", "list", "-plist", whole])
    mp = info.get("MountPoint") or ""
    if mp and os.path.realpath(mp) != os.path.realpath(rec.get("mount", "")):
        new["moved_to"] = mp
    else:
        new.pop("moved_to", None)
    new["at"] = time.time()
    STATS["refresh"] += 1
    _log("refresh-by-device", "%s %s" % (dev, mp))
    _write(new)
    return new


def _fake_hdiutil(argv, timeout):
    args = [str(a) for a in argv[1:]]
    verb = (args[0] if args else "").lower()
    if verb == "info":
        STATS["fake"] += 1
        images = {}
        for r in _recs():
            im = images.setdefault(r.get("image") or r.get("mount"), {"image-path": r.get("image") or "", "system-entities": [], "_w": set()})
            if r.get("whole") and r["whole"] not in im["_w"]:
                im["_w"].add(r["whole"]); im["system-entities"].append({"dev-entry": "/dev/" + r["whole"]})
            if not r.get("unmounted") and os.path.ismount(r.get("mount", "")):
                im["system-entities"].append({"dev-entry": "/dev/" + (r.get("device") or ""), "mount-point": r["mount"]})
        out = {"images": [{k: v for k, v in im.items() if k != "_w"} for im in images.values()]}
        return _done(argv, 0, plistlib.dumps(out))
    img = next((a for a in args if a.endswith((".dmg", ".sparseimage", ".sparsebundle"))), None)
    mroot = args[args.index("-mountroot") + 1] if "-mountroot" in args and args.index("-mountroot") + 1 < len(args) else None
    if verb in ("attach", "create", "detach"):
        if verb == "detach":                                                          # a detach of a disk that is not registered is refused (it could be a real image of his)
            tgt = [x for x in args[1:] if not x.startswith("-")]
            ok = bool(tgt) and _find(tgt[0])[0] is not None
        else:
            ok = bool(img) and not real_volume_path(img) and not (mroot and real_volume_path(mroot))
        if not ok:
            _violation("hdiutil %s of something the test did not create (%s)" % (verb, " ".join(args)[:120]), argv)
        _log("real", "hdiutil " + " ".join(args))
        STATS["real"] += 1
        return _real(argv, timeout)
    _violation("hdiutil %s is not a verb DIT+ uses in a test" % verb, argv)


def run(argv, timeout=None, **kw):
    """subprocess.run for a drive tool. Outside test mode: the A001 check, then subprocess.run. In test mode: the fake volume layer (see the module text)."""
    argv = [str(a) for a in argv]
    prog = os.path.basename(argv[0]) if argv else ""
    refuse_a001(argv)
    if not test_mode():
        return subprocess.run(argv, timeout=timeout, **kw)
    if prog == "diskutil":
        return _fake_diskutil(argv, timeout or 60)
    if prog == "hdiutil":
        return _fake_hdiutil(argv, timeout or 60)
    if prog == "ioreg" and any("IOUSBHostDevice" in a or "IOMedia" in a for a in argv):
        STATS["fake"] += 1
        return _done(argv, 1, b"", b"")                                               # a disk image has no USB serial; real USB hardware is never asked in a test
    if prog in DRIVE_TOOLS:
        _violation("%s in a test" % prog, argv)
    return subprocess.run(argv, timeout=timeout, **kw)


def popen(argv, **kw):
    """subprocess.Popen for the one call that cannot be a run(): the erase (caffeinate -i -- diskutil eraseVolume ...). In test mode only against a volume or device the test created."""
    argv = [str(a) for a in argv]
    refuse_a001(argv)
    if test_mode() and any(os.path.basename(a) == "diskutil" for a in argv):
        i = [os.path.basename(a) for a in argv].index("diskutil")
        verb, rest = (argv[i + 1].lower() if len(argv) > i + 1 else ""), argv[i + 2:]
        tgt = [a for a in rest if not a.startswith("-")]
        dev = tgt[-1] if tgt else ""
        rec, _k = _find(dev) if dev else (None, None)
        if verb not in MUTATING or rec is None:
            _violation("diskutil %s of a device the test did not create (%s)" % (verb, dev), argv)
        _log("real", " ".join(argv[i:]))
        STATS["real"] += 1
        _mark_stale(dev)
        _local.gw = getattr(_local, "gw", 0) + 1
        try:
            return subprocess.Popen(argv, **kw)
        finally:
            _local.gw -= 1
    return subprocess.Popen(argv, **kw)


# ---- the audit hook -----------------------------------------------------------------------------------------------------------------------------------------
def _caller_is_server():
    """True when the call is NOT allowed. Walk up from the audited call: a gateway frame (run / _real / popen) or the first frame in tests/ means allowed (the harness attaches its own images);
    the first frame in dit/ or server.py means app code outside the gateway; no marker at all means a script that is not ours."""
    f = sys._getframe(2)
    while f is not None:
        fn = f.f_code.co_filename
        if fn == _THIS and f.f_code.co_name in ("_real", "popen"):
            return False
        if fn.startswith(_PKG_DIR) and fn != _THIS or fn == _SERVER_PY:
            return True
        if fn.startswith(_TESTS_DIR):
            return False
        f = f.f_back
    return True                                    # neither the gateway nor the test harness is anywhere on the stack: a script, a thread of its own, a plugin: not allowed to start a drive tool


def _audit(event, args):
    if event not in ("subprocess.Popen", "open", "os.listdir", "os.scandir") or getattr(_local, "in_audit", False):
        return
    _local.in_audit = True
    try:
        _audit_one(event, args)
    finally:
        _local.in_audit = False


def _audit_one(event, args):
    try:
        if event == "subprocess.Popen":
            argv = args[1] if len(args) > 1 else None
            if not isinstance(argv, (list, tuple)):
                return
            names = [os.path.basename(str(a)) for a in argv[:4]]
            if any(n in DRIVE_TOOLS for n in names) and not getattr(_local, "gw", 0) and _caller_is_server():
                _violation("%s started outside the test volume gateway (dit/sysguard.py run/popen)" % names, argv)
            hit = _a001_in_args(argv[1:])
            if hit:
                _violation("A001 is off limits: %s" % hit, argv)
        elif event in ("open", "os.listdir", "os.scandir"):
            p = args[0]
            if isinstance(p, int) or p is None:
                return
            s = os.fspath(p) if not isinstance(p, (bytes, bytearray)) else bytes(p).decode("utf-8", "replace")
            if s.startswith("/Volumes") and real_volume_path(s):
                _violation("%s of the real volume path %s" % (event.replace("os.", ""), s))
    except VolumeTripwire:
        raise
    except Exception:
        return


def install():
    """Test mode only: the audit hook and the guards on statvfs / disk_usage. Idempotent. No-op outside test mode (and when the A001 stop is off)."""
    global _installed
    if _installed or not test_mode():
        return False
    _installed = True
    tempfile.gettempdir(); _own()                                                      # first use creates files / reads env: do it before the hook is live
    sys.addaudithook(_audit)
    import shutil
    _statvfs, _du = os.statvfs, shutil.disk_usage

    def statvfs(path):
        if isinstance(path, (str, bytes, os.PathLike)):
            check_path(path, "statvfs")
        return _statvfs(path)

    def disk_usage(path):
        check_path(path, "disk_usage")
        return _du(path)
    os.statvfs, shutil.disk_usage = statvfs, disk_usage
    return True


def private_volumes_default():
    """What config.VOLUMES is in test mode when the test did not give a private folder: an EMPTY folder, never the real /Volumes."""
    d = os.path.join(fake_dir(), "volumes-empty")
    os.makedirs(d, exist_ok=True)
    return d


if test_mode():
    install()
