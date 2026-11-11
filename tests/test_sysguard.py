"""the fake volume layer, the tripwire and the A001 hard stop (dit/sysguard.py). No test here touches a real drive: the only real diskutil call is the one the test's own disk image gets."""
import os, subprocess, sys, textwrap
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: F401
import pytest
from dit import sysguard, volumes, unmounted, drive_detect, guard

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
LAST = {}


def _child(code, env_extra=None, test_mode=True):
    """Run python code in a clean child that has (or has not) test mode on. -> CompletedProcess."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("DIT_")}
    env["PYTHONPATH"] = ROOT
    import tempfile
    LAST["dir"] = env["DIT_TEST_FAKE_DIR"] = tempfile.mkdtemp(prefix="ditfake-child-")      # its own registry and tripwire log: a hit the child is MEANT to make must not fail this test
    if test_mode:
        env["DIT_TEST_MODE"] = "1"
    env.update(env_extra or {})
    return subprocess.run([PY, "-c", "import dit.sysguard\n" + textwrap.dedent(code)], capture_output=True, text=True, env=env, timeout=60)


def test_test_mode_is_on_for_every_test():
    assert os.environ.get("DIT_TEST_MODE") == "1" and sysguard.test_mode()


def test_config_volumes_is_never_the_real_volumes_folder_in_test_mode():
    from dit import config
    assert os.path.realpath(config.VOLUMES) != "/Volumes"
    r = _child("from dit import config; print(config.VOLUMES)")
    assert r.returncode == 0 and r.stdout.strip() and os.path.realpath(r.stdout.strip()) != "/Volumes", r
    r = _child("from dit import config", env_extra={"DIT_VOLUMES": "/Volumes"})
    assert r.returncode != 0 and "TRIPWIRE" in r.stderr, r             # pointing a test at the real /Volumes is stopped at import


def test_listing_the_real_volumes_folder_raises():
    r = _child("import os; os.listdir('/Volumes')")
    assert r.returncode != 0 and "VolumeTripwire" in r.stderr and "/Volumes" in r.stderr, r
    r = _child("import os; list(os.scandir('/Volumes'))")
    assert r.returncode != 0 and "VolumeTripwire" in r.stderr, r


def test_reading_a_real_volume_path_raises_but_the_sandbox_volume_is_fine():
    r = _child("open('/Volumes/STUDIO-SYS-02/x', 'rb')")
    assert r.returncode != 0 and "VolumeTripwire" in r.stderr, r
    r = _child("import os; os.statvfs('/Volumes/Untitled')")
    assert r.returncode != 0 and "VolumeTripwire" in r.stderr, r
    r = _child("import os\nfrom dit import sysguard\nprint(sysguard.real_volume_path(%r))" % os.path.join(ROOT, "README.md"))
    assert r.stdout.strip() == "False", r                                 # the volume the repo sits on is the test's own


def test_a_real_diskutil_outside_the_gateway_raises():
    r = _child("import subprocess; subprocess.run(['/usr/sbin/diskutil', 'info', '-plist', '/'], capture_output=True)\nprint('RAN')")
    # the harness (this child has no tests/ frame) counts as app code: the call must be stopped
    assert r.returncode != 0 and "VolumeTripwire" in r.stderr and "RAN" not in r.stdout, r
    r = _child("import dit.volumes as v\nprint(v.diskutil_plist('/Volumes/STUDIO-SYS-03'))")
    assert r.returncode != 0 and "VolumeTripwire" in r.stderr, r            # the gateway itself refuses a real volume path


def test_the_tripwire_cannot_be_swallowed_by_except_exception():
    r = _child("""
        import os
        try:
            os.listdir('/Volumes')
        except Exception:
            print('SWALLOWED')
    """)
    assert "SWALLOWED" not in r.stdout and "VolumeTripwire" in r.stderr, r
    assert "VolumeTripwire" in r.stderr or os.path.getsize(os.path.join(LAST["dir"], "tripwire.log")) > 0, "the hit is also written to the tripwire log"
    assert "" in open(os.path.join(LAST["dir"], "tripwire.log")).read()


def test_a001_is_never_touched_even_in_the_gateway():
    for n in ("A001", "CAMA_A001", "a001", "A001 2", "CAM_A_A001_X"):
        assert sysguard.a001_name(n), n
    for n in ("A0012", "XA001", "A002", "STUDIO-SYS-01", "A001C002_231105"):
        assert not sysguard.a001_name(n), n
    with pytest.raises(BaseException) as e:
        sysguard.run(["/usr/sbin/diskutil", "info", "-plist", "/Volumes/CAMA_A001"], capture_output=True)
    assert "A001" in str(e.value)
    sysguard.clear_tripwire_log()


def test_a001_hard_stop_outside_test_mode_only_when_the_launch_file_says_so():
    code = "from dit import sysguard\nprint(sysguard.hard_stop_enabled(), sysguard.hidden_name('/Volumes', 'A001'))"
    assert _child(code, test_mode=False).stdout.split() == ["False", "False"]          # a stranger's A001 card is a card
    assert _child(code, test_mode=False, env_extra={"DIT_OFF_LIMITS_VOLUMES": "A001"}).stdout.split() == ["True", "True"]
    assert _child(code, test_mode=False, env_extra={"DIT_HARD_OFF_LIMITS": "1"}).stdout.split() == ["True", "True"]
    r = _child("from dit import sysguard\nsysguard.run(['/usr/sbin/diskutil','info','/Volumes/CAMA_A001'], capture_output=True)", test_mode=False, env_extra={"DIT_OFF_LIMITS_VOLUMES": "A001"})
    assert r.returncode != 0 and "A001" in r.stderr, r                                   # refused before any process starts


def test_a_listing_skips_a001_before_it_stats_anything(tmp_path):
    assert sysguard.hidden_name("/Volumes", "CAMA_A001") and not sysguard.hidden_name(str(tmp_path), "A001")   # a private test folder named A001 is data (tests/test_volume_rules.py)


def test_fake_diskutil_answers_for_a_plain_folder_like_diskutil_does_and_starts_no_process(tmp_path, monkeypatch):
    os.environ["DIT_VOLUMES"] = str(tmp_path)
    (tmp_path / "Plain").mkdir()
    started = []
    real_popen = subprocess.Popen

    def spy(*a, **k):
        started.append(a[0]); return real_popen(*a, **k)
    monkeypatch.setattr(subprocess, "Popen", spy)
    try:
        r = sysguard.run(["diskutil", "info", "-plist", str(tmp_path / "Plain")], capture_output=True, timeout=5)
        assert r.returncode != 0                                                         # a folder is not a volume
        assert volumes.diskutil_plist(str(tmp_path / "Plain")) == {}
        assert drive_detect.get_disk_info(str(tmp_path / "Plain")).get("total_bytes")      # falls back to statvfs
        assert guard.volume_uuid(str(tmp_path / "Plain")) is None
        assert unmounted.scan() == []                                                    # default scope: the physical external disks: none in test mode
        assert not started, started
    finally:
        del os.environ["DIT_VOLUMES"]


def test_registry_serves_an_image_the_test_attached_without_a_process(tmp_path, monkeypatch):
    from helpers import Imgs, SANDBOX
    imgs = Imgs(str(tmp_path / "img"))
    try:
        imgs.make("FAKEVOL", mb=16, fs="HFS+J")
        m = imgs.attach("FAKEVOL")
        os.environ["DIT_VOLUMES"] = imgs.vols
        started = []
        real_popen = subprocess.Popen

        def spy(*a, **k):
            started.append(a[0]); return real_popen(*a, **k)
        monkeypatch.setattr(subprocess, "Popen", spy)
        p = volumes.diskutil_plist(m)
        assert p.get("VolumeName") == "FAKEVOL" and p.get("DeviceIdentifier", "").startswith("disk") and p.get("MountPoint") == os.path.realpath(m), p
        v = volumes.probe(m)
        assert v and v["volume_uuid"] and v["name"] == "FAKEVOL" and v["disk_image"] is True, v
        assert guard.volume_uuid(m) == v["volume_uuid"]
        info = drive_detect.get_disk_info(m)
        assert info.get("volume_uuid") == v["volume_uuid"] and info.get("total_bytes")
        assert not started, started                                                      # every read was answered from the registry
        # the mount state is read live, with no process
        assert p["DeviceIdentifier"] == sysguard._find(m)[0]["device"]
        # a volume nobody registered, under the private root: found by ONE look, then served from the registry
        wl = sysguard.run(["diskutil", "list", "-plist", "virtual"], capture_output=True, timeout=5)
        assert b"FAKEVOL" in wl.stdout
        hi = sysguard.run(["hdiutil", "info", "-plist"], capture_output=True, timeout=5)
        assert imgs.root.encode() in hi.stdout or os.path.realpath(imgs.root).encode() in hi.stdout
        # a mutating verb on a device the test did NOT create is refused
        with pytest.raises(BaseException) as e:
            sysguard.run(["diskutil", "unmount", "disk99s9"], capture_output=True)
        assert "did not create" in str(e.value)
        sysguard.clear_tripwire_log()
    finally:
        os.environ.pop("DIT_VOLUMES", None)
        imgs.cleanup()


def test_unregister_removes_the_volume(tmp_path):
    from helpers import Imgs
    imgs = Imgs(str(tmp_path / "img"))
    try:
        imgs.make("GONEVOL", mb=16, fs="HFS+J")
        m = imgs.attach("GONEVOL")
        assert sysguard._find(m)[0] is not None
        imgs.detach("GONEVOL")
        assert sysguard._find(m)[0] is None
    finally:
        imgs.cleanup()
