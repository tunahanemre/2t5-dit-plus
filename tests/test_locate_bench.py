"""The dev bench runs through the shared model lock: with the stub worker it waits for a holder, measures, and releases the want (rewritten, never deleted)."""
import fcntl
import json
import os
import sys
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "bench"))
import locate_bench as B                                         # noqa: E402
from dit import locate_lock as LL                                # noqa: E402

STUB = os.path.join(HERE, "locate_stub_worker.py")


def test_bench_waits_for_the_lock_measures_and_releases(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCATE_MODEL_LOCK", str(tmp_path / "m.lock"))
    monkeypatch.setenv("LOCATE_MODEL_WANT", str(tmp_path / "m.want"))
    monkeypatch.setenv("DIT_LOCATE_PY", sys.executable)
    monkeypatch.setenv("DIT_LOCATE_WORKER", STUB)
    monkeypatch.setenv("DIT_LOCATE_MODEL", str(tmp_path))
    frame = tmp_path / "f.jpg"
    frame.write_bytes(b"x")
    out = tmp_path / "r.json"
    fd = os.open(LL.lock_path(), os.O_RDWR | os.O_CREAT, 0o644)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)                 # another program holds the model
    threading.Timer(4.0, lambda: os.close(fd)).start()
    t0 = time.time()
    rc = B.main(["measure", "--frames", str(frame), "--prompts", "1,3", "--out", str(out)])
    assert rc == 0 and time.time() - t0 >= 3.5                     # it waited for the holder
    j = json.load(open(out))
    assert set(j["by_prompts"]) == {"1", "3"} and j["by_prompts"]["3"]["units"] == 3
    assert j["waited_for_model_s"] >= 3
    assert json.load(open(LL.want_path()))["state"] == "released"
    rc = B.main(["repeat", "--frames", str(frame), "--times", "3", "--out", str(out)])
    assert rc == 0 and json.load(open(out))["identical_rate"] == 1.0
