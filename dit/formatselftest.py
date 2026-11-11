"""The run-context self-test of "Format a backup drive" (spec 5.6, last bullet).

At the first start of a build the server erases ONE tiny disk image of its own, from its real process and launch context (launchd / the Mac app), through the very same
dit.driveformat._erase (identity gate and all), and records pass or fail in <state dir>/format-selftest.json. If macOS does not let that process erase, Format stays disabled
("Format cannot run on this Mac: macOS did not allow it."). It never falls back to sudo and never asks for a password. It touches the self-test image only: it is created
in the state folder on the internal disk and is not a drive or a card. DIT_FORMAT_SELFTEST=0 turns it off (tests)."""
from __future__ import annotations
import json, logging, os, plistlib, re, subprocess, tempfile, threading, time
from . import audit, config, driveformat, sysguard

log = logging.getLogger("dit.formatselftest")
NAME = "format-selftest.json"
IMG_NAME = "selftest.dmg"
_lock = threading.Lock()
EMPTY_LIST_TEXT = "The list of protected drives is empty on this Mac, so Format is off."


def enabled():
    return os.environ.get("DIT_FORMAT_SELFTEST", "1") != "0"


def state():
    """-> {'ok': True|False|None, ...}. None = not run yet."""
    try:
        with open(os.path.join(config.STATE_DIR, NAME)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"ok": None}


def blocks():
    """True while Format must stay off: the self-test is on and has not passed. A pass is remembered per build."""
    if not enabled():
        return False
    from . import VERSION
    st = state()
    return not (st.get("ok") is True and st.get("version") == VERSION)


def run():
    """Run the self-test once (idempotent, one at a time). -> the recorded dict."""
    from . import VERSION
    with _lock:
        d = os.path.join(config.STATE_DIR, "selftest")
        config.makedirs(d)
        img = os.path.join(d, IMG_NAME)
        rec = {"ok": False, "version": VERSION, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "error": None, "protected_list": "empty" if driveformat.protected_list_empty() else "loaded"}
        if rec["protected_list"] == "empty":                       # a Mac with no protected-drive list (a public build, a launch file that was not loaded): say so, erase nothing, Format stays off
            rec["error"] = EMPTY_LIST_TEXT
            driveformat._write_json(NAME, rec)
            audit.log("drive_format_selftest", ok=False, error=rec["error"])
            return rec
        mnt = os.path.join(tempfile.gettempdir(), "ditselftest-mnt")    # a fixed mount root on the INTERNAL disk (hdiutil refuses one on an external volume); reused, so nothing to clean up
        os.makedirs(mnt, exist_ok=True)
        whole = None
        try:
            if not os.path.exists(img):
                r = sysguard.run([driveformat.HDIUTIL, "create", "-size", "24m", "-fs", "HFS+J", "-volname", "ZZSELFTEST", "-type", "UDIF", "-layout", "GPTSPUD", img], capture_output=True, timeout=120)
                if r.returncode != 0:
                    raise RuntimeError("could not create the test image: %s" % (r.stderr or r.stdout).decode("utf-8", "replace")[:120])
            r = sysguard.run([driveformat.HDIUTIL, "attach", "-nobrowse", "-mountroot", mnt, "-plist", img], capture_output=True, timeout=120)
            pl = plistlib.loads(r.stdout)
            ent = [e for e in pl["system-entities"] if e.get("mount-point")][0]
            dev = ent["dev-entry"].replace("/dev/", "")
            whole = re.match(r"(disk\d+)", dev).group(1)
            sysguard.register_attached(ent["mount-point"], ent["dev-entry"], img)          # test mode only (no-op in production): this image is the test's own, so the fake volume layer knows it
            f = driveformat.read_facts({"device": dev, "mount": ent["mount-point"], "name": os.path.basename(ent["mount-point"])})
            proc = driveformat._erase(driveformat.identity_of(f), "JHFS+", "ZZSELFTEST2")
            out, err = proc.communicate(timeout=180)
            if proc.returncode != 0:
                raise RuntimeError((err or out or b"").decode("utf-8", "replace").strip()[:160] or "diskutil failed")
            rec["ok"] = True
        except Exception as e:
            rec["error"] = "%s: %s" % (type(e).__name__, e)
            log.warning("format self-test failed: %s", rec["error"])
        finally:
            if whole:
                sysguard.run([driveformat.HDIUTIL, "detach", "/dev/" + whole, "-force"], capture_output=True, timeout=60)
        driveformat._write_json(NAME, rec)
        audit.log("drive_format_selftest", ok=rec["ok"], error=rec["error"])
        return rec


def start_in_background():
    if enabled() and blocks():
        threading.Thread(target=run, daemon=True, name="dit-format-selftest").start()
