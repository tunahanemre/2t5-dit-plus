"""T28, DIT+ half: the shared object-model lock client (dit/locate_lock.py).  Scratch lock/want files; no model, no worker, no media."""
import fcntl
import importlib.util
import json
import os
import subprocess
import sys
import time

import pytest

from dit import locate_lock as ll

SHOTS_LOCK = os.environ.get("DIT_TEST_SHOTS_LOCK_PY", "/Volumes/STUDIO-SYS-01/01-APPS/shots/code/shotlib/locate_lock.py")


@pytest.fixture(autouse=True)
def files(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCATE_MODEL_LOCK", str(tmp_path / "m.lock"))
    monkeypatch.setenv("LOCATE_MODEL_WANT", str(tmp_path / "m.want"))
    return tmp_path


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def hold():
    fd = os.open(ll.lock_path(), os.O_RDWR | os.O_CREAT, 0o644)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


def test_want_then_release_rewrites_and_never_deletes():
    c = ll.Client()
    c.want()
    assert json.load(open(ll.want_path()))["state"] == "wanted"
    assert ll.want_fresh() is True
    c.release()
    assert os.path.exists(ll.want_path()) and json.load(open(ll.want_path()))["state"] == "released"
    assert ll.want_fresh() is False


def test_want_fresh_needs_state_mtime_and_live_pid():
    c = ll.Client()
    c.want()
    old = time.time() - ll.FRESH_S - 1
    os.utime(ll.want_path(), (old, old))
    assert ll.want_fresh() is False                                   # stale
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    json.dump({"holder": "dit-plus", "state": "wanted", "pid": p.pid, "ts": time.time()}, open(ll.want_path(), "w"))
    assert ll.want_fresh() is False                                   # dead pid
    open(ll.want_path(), "w").write("garbage")
    assert ll.want_fresh() is False and ll.read_want() is None


def test_acquire_waits_for_the_flock_then_succeeds_and_keeps_the_want_fresh():
    clk = Clock()
    c = ll.Client(clock=clk, sleep=clk.sleep)
    fd = hold()
    seen = []

    def on_wait(waited):
        seen.append(waited)
        if len(seen) == 5:
            os.close(fd)                                              # the other program's worker ends

    assert c.acquire(timeout=300, poll=2, on_wait=on_wait) is True
    c.stop_keepalive()
    assert len(seen) == 5 and json.load(open(ll.want_path()))["state"] == "wanted"
    clk.t += 31
    mt = os.stat(ll.want_path()).st_mtime
    time.sleep(0.01)
    c.tick()                                                          # 30 s passed: rewritten
    assert os.stat(ll.want_path()).st_mtime >= mt
    c.release()


def test_acquire_times_out_after_five_minutes_and_releases():
    clk = Clock()
    c = ll.Client(clock=clk, sleep=clk.sleep)
    fd = hold()
    try:
        assert c.acquire(timeout=300, poll=15) is False
        assert clk.t - 1000.0 >= 300
        assert json.load(open(ll.want_path()))["state"] == "released"      # a stuck holder never makes DIT+ spin: the want is given up
    finally:
        os.close(fd)


def test_a_late_keepalive_tick_never_overwrites_a_release():
    clk = Clock()
    c = ll.Client(clock=clk, sleep=clk.sleep)
    c.want()
    c.release()
    clk.t += 100
    c.tick()
    assert json.load(open(ll.want_path()))["state"] == "released"


def test_foreign_worker_scan_finds_other_programs_and_ignores_own(tmp_path):
    script = tmp_path / "locate_worker.py"
    script.write_text("import time\ntime.sleep(30)\n")
    p = subprocess.Popen([sys.executable, str(script)])
    try:
        time.sleep(0.4)
        assert p.pid in ll.foreign_workers()
        assert p.pid not in ll.foreign_workers(own_pids=[p.pid])
    finally:
        p.terminate()
        p.wait()


@pytest.mark.skipif(not os.path.exists(SHOTS_LOCK), reason="the Shots repo is not on this machine")
def test_both_sides_agree_on_the_files():
    """Two independent implementations (this one and the Shots one) read each other's want file and see the same flock."""
    spec = importlib.util.spec_from_file_location("shots_locate_lock", SHOTS_LOCK)
    sl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sl)
    c = ll.Client()
    c.want()
    assert sl.want_fresh() is True                                    # Shots sees DIT+'s want
    fd = hold()
    assert sl.lock_free() is False and ll.lock_free() is False        # both see the held flock
    os.close(fd)
    assert sl.lock_free() is True and ll.lock_free() is True
    c.release()
    assert sl.want_fresh() is False


@pytest.mark.skipif(not os.path.exists(SHOTS_LOCK), reason="the Shots repo is not on this machine")
def test_two_loaders_never_together_via_the_real_shots_worker_script():
    worker = os.path.join(os.path.dirname(SHOTS_LOCK), "locate_worker.py")
    fd = hold()
    try:
        r = subprocess.run([sys.executable, "-I", worker, "--model", "/nonexistent"], capture_output=True, text=True, timeout=60, env=dict(os.environ))
        assert r.returncode == 3 and "model busy" in r.stdout        # the loser exits 3 before touching torch
    finally:
        os.close(fd)
