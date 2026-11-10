"""Test disk images never stay attached.
A failing test still detaches its images; images attach with -nobrowse on a private mount root (never under /Volumes); the session-start sweep detaches only old, ownerless images under 00-SANDBOX/_tmp."""
import os, plistlib, subprocess, sys, tempfile, time
import pytest
from helpers import Imgs, SANDBOX, sweep_stale_images, sh

HERE = os.path.dirname(os.path.abspath(__file__))


def _images():
    return plistlib.loads(subprocess.run(["hdiutil", "info", "-plist"], capture_output=True).stdout).get("images", [])


def _mine(tag):
    return [i for i in _images() if tag in (i.get("image-path") or "")]


def test_a_failing_test_still_detaches_its_images():
    root = tempfile.mkdtemp(prefix="hyg-", dir=_sandbox())
    env = dict(os.environ, DIT_TEST_ROOT=root, DIT_NO_IMAGE_SWEEP="1")
    r = subprocess.run([sys.executable, "-m", "pytest", "-c", os.path.join(HERE, "..", "pytest.ini"), "--rootdir", os.path.join(HERE, ".."), os.path.join(HERE, "hyg_fail_case.py"), "-q", "-p", "no:cacheprovider"],
                       env=env, capture_output=True, text=True, timeout=300)
    assert "1 failed" in r.stdout, r.stdout[-600:]
    assert _mine(root) == [], "the failed test left an image attached: %s" % [i.get("image-path") for i in _mine(root)]


def _sandbox():
    os.makedirs(SANDBOX, exist_ok=True)
    return SANDBOX


def test_images_attach_nobrowse_on_a_private_mount_root_never_under_volumes():
    root = tempfile.mkdtemp(prefix="hyg2-", dir=_sandbox())
    im = Imgs(os.path.join(root, "img"))
    try:
        im.make("HYG_A", 16, "ExFAT")
        mp = im.attach("HYG_A")
        assert not mp.startswith("/Volumes/"), mp
        assert mp.startswith(im.vols)
        ent = [e for i in _mine(root) for e in i.get("system-entities", []) if e.get("mount-point")]
        assert ent and all(e["mount-point"].startswith(im.vols) for e in ent)
    finally:
        im.cleanup()
    assert _mine(root) == []


def test_the_sweep_detaches_old_ownerless_images_and_spares_a_live_owner():
    old = tempfile.mkdtemp(prefix="hyg3-", dir=_sandbox())
    live = tempfile.mkdtemp(prefix="hyg4-", dir=_sandbox())
    a, b = Imgs(os.path.join(old, "img")), Imgs(os.path.join(live, "img"))
    try:
        for im, nm in ((a, "HYG_OLD"), (b, "HYG_LIVE")):
            im.make(nm, 16, "ExFAT"); im.attach(nm)
        os.remove(os.path.join(old, "img", ".owner-pid"))                      # an earlier run that wrote no marker (or whose process is gone)
        past = time.time() - 40 * 60
        os.utime(os.path.join(old, "img"), (past, past))
        assert sweep_stale_images() >= 1
        assert _mine(old) == [] and len(_mine(live)) == 1, "old and ownerless: detached; owned by a live process: left"
        a.attached.clear()
    finally:
        b.cleanup(); a.cleanup()
    assert _mine(live) == []
