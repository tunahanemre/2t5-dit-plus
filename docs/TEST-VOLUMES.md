# Tests never touch a real drive (2026-11-11)

Incident: with the live DIT servers making zero diskutil calls, about 1,200 diskutil processes (about 470 a minute) still came from DIT+ pytest and page-script runs. They probed real volumes
(STUDIO-SYS-02, STUDIO-SYS-03, Untitled, STUDIO-ARCHIVE-A), drove macOS storagekitd over 100 % CPU and the load average to about 140, and could have read the A001 card whenever it was plugged in.

## The rule

In test mode a DIT+ process sees ONLY the volumes the test attached itself. One switch, `DIT_TEST_MODE=1`, set by `tests/testenv.py` (imported by `tests/conftest.py` and `tests/helpers.py`, so by
pytest and by every `tests/ui_*.py` page script). Every server a test starts inherits it. It cannot be switched off from a test: testenv forces it.

## Mechanism (all in `dit/sysguard.py`)

1. **Fake volume source.** `diskutil`, `hdiutil info` and the `ioreg` USB walk are not run in test mode: the one gateway `sysguard.run()` answers from a registry (a folder of small plist files,
   `DIT_TEST_FAKE_DIR`). `tests/helpers.py Imgs.attach()` records each image the test mounts (the test process asks the real diskutil once about its OWN image; a server never does).
   Mount state, read-only flag and free space are read live (`os.path.ismount`, `os.statvfs`), no process. A plain folder answers like diskutil does for a folder: not a volume.
   `diskutil list` shows nothing unless the scope is `virtual` (the test images), so the unmounted scan never sees real external disks.
   `config.VOLUMES` is an EMPTY private folder when a test gave none; pointing it at the real /Volumes stops at import.
   Mutating verbs (mount, unmount, eject, eraseVolume) still run for real, but only against a volume or device the test created (logged `real` in `calls.log`).
2. **Tripwire.** A Python audit hook (listdir, scandir, open, subprocess) plus guards on `os.statvfs` and `shutil.disk_usage`. A call that reaches a real `/Volumes/<X>` (X not the volume the sandbox
   itself sits on) or starts diskutil / hdiutil outside the gateway raises `VolumeTripwire`. It is a BaseException, so no `except Exception` in the app can hide it, and it is written to
   `tripwire.log`, which `tests/conftest.py` (per test) and `tests/testenv.py` (page scripts, exit code 97) turn into a failure with the message.
3. **A001 hard stop.** A volume named like A001 or CAMA_A001 (the token A001 between non-alphanumerics) is never listed, read, probed or described through the gateway or the volume listings.
   Always on in test mode; outside test mode on when the launch file names it (`DIT_OFF_LIMITS_VOLUMES` contains A001, set on both Macs, or `DIT_HARD_OFF_LIMITS=1`). A stranger's A001 card stays a card.

## Writing a test

* Attach with `Imgs.attach()` (registered for you). An image attached with `-nomount` calls `sysguard.register_unmounted_image(dev, img)` (see `tests/ui_copy_dropdowns.py`).
* A test that starts a server passes `DIT_VOLUMES=<its private folder>` as before. Forgetting it is safe now: the server gets an empty folder.
* `python tests/count_diskutil.py -- <command>` runs any command and counts the drive-tool processes of its own process tree by parent (server / harness): server must be 0.
* `tests/test_sysguard.py` pins all of this.
