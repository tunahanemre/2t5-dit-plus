"""T8 (stub worker, real Hub): the engine thread lives inside the Hub; while a card copy / verify is running no new prompt is sent (at most the one in flight), and it resumes after.
The throughput and player-time pass conditions need the real worker: that is T8r in wave 6."""
import json
import os
import sys
import threading
import time

import pytest

from helpers import wait_for
from locate_fix import add_clip, STUB
from dit import config, db, locate, locate_store as S


def test_engine_thread_runs_in_the_hub_and_never_prompts_while_a_copy_runs(w, monkeypatch):
    monkeypatch.setenv("LOCATE_MODEL_LOCK", os.path.join(w.root, "m.lock"))
    monkeypatch.setenv("LOCATE_MODEL_WANT", os.path.join(w.root, "m.want"))
    monkeypatch.setenv("STUB_LOG", os.path.join(w.root, "stub.log"))
    monkeypatch.setenv("STUB_CTL", os.path.join(w.root, "stub-ctl.json"))
    model = os.path.join(w.root, "model")
    os.makedirs(model)
    open(os.path.join(model, "w.bin"), "w").write("x")
    w.next_job = [1]
    j, r = add_clip(w, dur=12.0)
    for k, v in {"locate_on": True, "locate_model_dir": model, "locate_worker_cmd": [sys.executable, STUB], "locate_schedule": "any"}.items():
        db.set_setting(k, v)
    locate.pin_model(model)
    eng = w.hub.locate
    eng.mem = locate.MemGate(lambda: {"level": 1, "avail_gb": 50.0})                 # this Mac is loaded: the memory gate has its own tests
    eng.foreign = lambda: []                                                         # and a real Shots worker may be running on it
    assert locate.ENGINE is eng and w.hub.locate_thread.is_alive()                  # started by Hub.start, stopped by Hub.stop
    log_path = os.environ["STUB_LOG"]
    n = lambda: sum(1 for _ in open(log_path)) if os.path.exists(log_path) else 0
    eng.queue_scan()
    eng.wake.set()
    wait_for(lambda: n() >= 5, 40, what="the pass started")
    # a card copy / verify starts: no new prompt after the one in flight
    fake = {"stop": threading.Event()}
    w.hub.running[999] = fake
    try:
        time.sleep(1.5)                                                              # the prompt that was in flight finishes
        frozen = n()
        time.sleep(4.5)
        assert n() == frozen, "a prompt was sent while a copy was running"
        assert "card copy running" in eng.state()["text"]
    finally:
        w.hub.running.pop(999, None)
    eng.wake.set()
    wait_for(lambda: n() > frozen, 30, what="the pass resumed after the copy")      # resumes by itself
    wait_for(lambda: S.runs_of(j, r) and S.stats(S.runs_of(j, r)[0])["complete"], 120, what="the clip finished")
