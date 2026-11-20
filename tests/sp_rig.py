"""Shared rig for the SYNC+ tests: a private sync-only database (NO role seeded), sandbox media from tests/avsynth.py, and helpers that add files and wait for the batch.
Media goes under the sandbox (a read-only SOURCE); exports go to a temp folder on the internal disk (STUDIO-SYS-01 is an excluded volume: never an export target)."""
import json, os, shutil, tempfile, threading, time
import numpy as np
import pytest
import avsynth as S
from dit import config, db, role, node, syncplus, synclanes, syncexport, avsync, names

SP_SANDBOX = __import__("tempfile").gettempdir() + "/dit-sandbox/_tmp/sync-plus"
R = 48000


def mic(x, seed=5, gain=0.6):
    rng = np.random.default_rng(seed)
    y = np.convolve(x, np.ones(4) / 4, mode="same") * gain + rng.standard_normal(len(x)).astype(np.float32) * 0.01
    return y.astype(np.float32)


class Rig:
    pass


@pytest.fixture
def sp(monkeypatch):
    os.makedirs(SP_SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="t-", dir=SP_SANDBOX)
    out = tempfile.mkdtemp(prefix="sp-out-")
    data = os.path.join(root, "2T5 SYNC+")
    monkeypatch.setenv("DIT_STANDALONE_DIR", data)
    monkeypatch.setattr(config, "SYNC_ONLY", True)
    monkeypatch.setattr(config, "DATA", data)
    monkeypatch.setattr(config, "STATE_DIR", os.path.join(data, "state"))
    monkeypatch.setattr(config, "DATA_GUARD", None)
    monkeypatch.setenv("DIT_DB_PATH", os.path.join(data, "sync-plus.db"))
    role.reset_cache(); node.reset_cache()                        # NO role is seeded: the service has none
    config.ensure_dirs()
    db._path = None; db._local = threading.local()
    db.init(os.path.join(data, "sync-plus.db"))
    syncplus.init_schema()
    syncexport.install()
    from dit import gaps
    gaps.reset()
    r = Rig()
    r.root, r.data, r.out, r.media = root, data, out, os.path.join(root, "media")
    os.makedirs(r.media, exist_ok=True)
    monkeypatch.setenv("DIT_SYNC_TRACKS", "legacy")               # the tests of the older model (one automatic track per device); the tests of the new default say fixed (tests/test_sync_tracks.py)
    r.session = syncplus.new_session("Test session")["id"]
    yield r
    from dit import nle
    nle.FOLDER_CHECK = None
    shutil.rmtree(root, ignore_errors=True)
    shutil.rmtree(out, ignore_errors=True)


def wait_batch(b, timeout=240):
    bid = b["batch"]
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = syncplus.batch_doc(bid)
        if d["finished"]:
            return d
        time.sleep(0.2)
    raise AssertionError("batch did not finish: %s" % syncplus.batch_doc(bid))


def add(r, paths, target="auto", **kw):
    b = syncplus.add(r.session, paths if isinstance(paths, list) else [paths], target, **kw)
    if "batch" not in b:
        return b
    return wait_batch(b)


def sweep(pid=None, n=6):
    """Run the sync sweeps until nothing changes (the worker thread is not running in the tests)."""
    from dit import multicam
    for _ in range(n):
        clips = avsync.load_clips(pid)
        a = avsync.sweep(pid, audio_ok=True, limit=500, clips=clips)
        multicam.sweep(pid, audio_ok=True, clips=avsync.load_clips(pid))
        if not a:
            break


def tree(path):
    """name, size, mtime_ns, inode, xattrs of every entry: before / after must be identical (S1)."""
    out = {}
    for dp, dn, fn in os.walk(path):
        for n in dn + fn:
            p = os.path.join(dp, n)
            st = os.lstat(p)
            try:
                xa = sorted(os.listxattr(p, follow_symlinks=False))
            except (OSError, AttributeError):
                xa = []
            out[os.path.relpath(p, path)] = (st.st_size, st.st_mtime_ns, st.st_ino, xa)
    return out


def make_set(r, serial="SN100"):
    """Two cameras + one recorder, one scene: A cam jam-synced by timecode, B cam by waveform only. Returns dict of paths."""
    x = S.speech(40, R, 1)
    cam_a = S.make_video(os.path.join(r.media, "CARD_A", "A001C001.mov"), mic(x[:R * 6], 5), R, 25, "10:00:12:00", "2026-11-07T10:00:12Z")
    cam_b = S.make_video(os.path.join(r.media, "CARD_B", "B001C001.mov"), mic(x[R * 3:R * 9], 6), R, 25, "10:00:15:00", "2026-11-07T10:00:15Z")
    d = os.path.join(r.media, "SOUND")
    data = np.stack([x] + [mic(x, 10 + i, 0.3) for i in range(3)], axis=1)
    snd = S.write_wav(os.path.join(d, "S001.WAV"), data, R, 24, tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Sound Devices 833", originator_ref="USSDV" + serial,
                      ixml={"SCENE": "5", "TAPE": "R1", "NOTE": "boom", "USER": {"SERIAL": serial}, "TIMECODE_RATE": "25/1"}, tracks=["Boom", "Lav1", "Lav2", "Mix"], date="2026-11-07", time="10:00:00")
    return {"cam_a": cam_a, "cam_b": cam_b, "snd": snd, "x": x}
