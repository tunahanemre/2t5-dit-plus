"""Shared rig for the object finder tests (no disk images, no hub): a scratch database, a copy folder with real tiny clips made by the vendored ffmpeg, the stub model worker and an engine
whose clock, memory sampler, copy test and lock client are all injectable.  Everything lives under the shared sandbox; the real ~/.2t5-locate-model.* files are never touched."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from helpers import SANDBOX                                                   # noqa: E402
from dit import config, db, guard, node, power, activity, decoders, locate, locate_lock as LL, locate_store as S   # noqa: E402

STUB = os.path.join(HERE, "locate_stub_worker.py")


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class LW:
    """The world of one test."""
    pass


def make_clip_file(path, dur=6.0, size="320x180", fps=12, src="testsrc"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ff = decoders.ffmpeg()
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "%s=size=%s:rate=%d:duration=%s" % (src, size, fps, dur), "-c:v", "libx264", "-preset", "ultrafast", "-g", "12", "-pix_fmt", "yuv420p", path],
                   check=True, timeout=120)


@pytest.fixture
def lw(monkeypatch):
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="loc-", dir=SANDBOX)
    w = LW()
    w.root = root
    monkeypatch.setenv("LOCATE_MODEL_LOCK", os.path.join(root, "m.lock"))
    monkeypatch.setenv("LOCATE_MODEL_WANT", os.path.join(root, "m.want"))
    monkeypatch.setenv("STUB_CTL", os.path.join(root, "stub-ctl.json"))
    monkeypatch.setenv("STUB_LOG", os.path.join(root, "stub.log"))
    config.DATA = os.path.join(root, "data")
    config.STATE_DIR = os.path.join(root, "state")
    node.reset_cache()
    guard.set_registry({}, {})
    config.ensure_dirs()
    db._path = None
    db._local = threading.local()
    db.init(os.path.join(config.DATA, "dit.db"))
    model = os.path.join(root, "model")
    os.makedirs(model)
    for n in ("config.json", "weights.bin"):
        open(os.path.join(model, n), "w").write(n * 10)
    for k, v in {"locate_on": True, "locate_model_dir": model, "locate_worker_cmd": [sys.executable, STUB], "locate_schedule": "any", "locate_idle_unload_min": 3}.items():
        db.set_setting(k, v)
    power.FAKE = {}                                                           # mains
    activity._last.clear()
    w.model = model
    w.ident = locate.pin_model(model)
    w.clock = Clock()
    w.mem_level = {"level": 1, "avail_gb": 50.0}
    w.busy = [False]
    w.next_job = [1]
    w.ctl = lambda **kw: open(os.environ["STUB_CTL"], "w").write(json.dumps(kw))
    w.calls = lambda: [json.loads(l) for l in open(os.environ["STUB_LOG"])] if os.path.exists(os.environ["STUB_LOG"]) else []
    w.engine = lambda **kw: make_engine(w, **kw)
    w.add_clip = lambda *a, **kw: add_clip(w, *a, **kw)
    w.engines = []
    try:
        yield w
    finally:
        for e in w.engines:
            try:
                e._unload("test end")
            except Exception:                                                  # noqa: BLE001
                pass
        power.FAKE = None
        locate.ENGINE = None
        guard.set_registry({}, {})
        activity._last.clear()
        shutil.rmtree(root, ignore_errors=True)


def make_engine(w, **kw):
    mem = locate.MemGate(lambda: dict(w.mem_level), w.clock)
    e = locate.Engine(clock=w.clock, sleep=w.clock.sleep, mem=mem, copy_busy=lambda: w.busy[0], foreign=lambda: [], **kw)
    activity.clock = w.clock
    locate.ENGINE = e
    w.engines.append(e)
    return e


def add_clip(w, rel="B001/C001.mp4", dur=6.0, job_id=None, files=True, state="complete", tech=None, project_id=1):
    """A finished job with one clip on a connected copy folder.  -> (job_id, rel)."""
    if job_id is None:
        job_id = w.next_job[0]
        w.next_job[0] += 1
    dest = os.path.join(w.root, "dest")
    rel_dir = "job%d" % job_id
    if not db.one("SELECT 1 FROM job WHERE id=?", (job_id,)):
        db.run("INSERT INTO job(id,project_id,day_id,state,created) VALUES(?,?,?,?,?)", (job_id, project_id, 1, "done", db.now()))
        db.run("INSERT INTO job_dest(job_id,role,root,state,rel_dir) VALUES(?,?,?,?,?)", (job_id, "A", dest, state, rel_dir))
    path = os.path.join(dest, rel_dir, rel)
    if files:
        make_clip_file(path, dur)
    db.run("INSERT OR IGNORE INTO job_file(job_id,rel,size) VALUES(?,?,?)", (job_id, rel, os.path.getsize(path) if files else 1))
    t = {"duration": dur, "width": 320, "height": 180, "fps": 12, "codec": "h264", "pix_fmt": "yuv420p"}
    t.update(tech or {})
    db.run("INSERT OR REPLACE INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (job_id, rel, json.dumps({"technical": t, "size": 1})))
    return job_id, rel


def drive(e, n=400):
    """Step the engine until it has nothing to do (or n steps)."""
    out = []
    for _ in range(n):
        r = e.step()
        out.append(r)
        if r != "worked":
            break
    return out
