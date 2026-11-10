"""The DIT+ side of the shared object-model lock (spec 4.5).  One LocateAnything model load per Mac at a time, and DIT+ has priority over any other program that loads it.

Two small files on the INTERNAL disk (a flock on a network volume is not reliable):
  ~/.2t5-locate-model.lock  the process that has the model loaded holds an exclusive flock on it for its whole life (the worker takes it itself, above its torch import);
                            the kernel releases it when that process ends, so a crash never leaves it stuck.  This file is never deleted.
  ~/.2t5-locate-model.want  {"holder":"dit-plus","state":"wanted"|"released","pid":N,"ts":epoch}, rewritten (atomic rename) every 30 s while DIT+ waits for or holds the model.
                            Releasing REWRITES it to "released"; nothing in this package deletes it.
A program that sees a fresh `wanted` (mtime under 90 s, pid alive) closes its own worker at its next safe point and waits.

Env (tests and the dev bench only): LOCATE_MODEL_LOCK, LOCATE_MODEL_WANT move the two files.  No studio path is a default here.
"""
from __future__ import annotations
import fcntl
import json
import os
import subprocess
import threading
import time

from . import atomicfile

FRESH_S = 90.0                 # a want older than this is not a want
REFRESH_S = 30.0               # how often it is rewritten while waiting / holding
WAIT_TIMEOUT_S = 300.0         # 5 minutes, then released and tried again later (a stuck holder never makes DIT+ spin)
HOLDER = "dit-plus"


class ModelBusy(Exception):
    """Another program holds the model (the lock is taken or the worker exited 3).  A wait, never a failure."""


def lock_path() -> str:
    return os.environ.get("LOCATE_MODEL_LOCK") or os.path.join(os.path.expanduser("~"), ".2t5-locate-model.lock")


def want_path() -> str:
    return os.environ.get("LOCATE_MODEL_WANT") or os.path.join(os.path.expanduser("~"), ".2t5-locate-model.want")


def _alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def read_want() -> dict | None:
    try:
        with open(want_path()) as f:
            j = json.load(f)
        j["_mtime"] = os.stat(want_path()).st_mtime
        return j if isinstance(j, dict) else None
    except (OSError, ValueError):
        return None


def want_fresh(now: float | None = None) -> bool:
    """True only when state == "wanted", the file is under 90 s old and its pid is alive (the same rule the Shots side applies)."""
    j = read_want()
    if not j or j.get("state") != "wanted":
        return False
    now = time.time() if now is None else now
    return now - j["_mtime"] < FRESH_S and _alive(j.get("pid"))


def lock_free() -> bool:
    """Probe: take the flock without blocking and let go at once.  False = another process holds the model."""
    try:
        fd = os.open(lock_path(), os.O_RDWR | os.O_CREAT, 0o644)
    except OSError:
        return True                                     # an unreadable lock file is not ours to judge; the worker's own flock decides
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        fcntl.flock(fd, fcntl.LOCK_UN)
        return True
    finally:
        os.close(fd)


def lock_holder_pid() -> int | None:
    """The pid the holder wrote into the lock file (informational: the flock is the truth)."""
    try:
        with open(lock_path()) as f:
            return int((f.read().strip().split() or ["0"])[0]) or None
    except (OSError, ValueError):
        return None


def foreign_workers(own_pids=()) -> list[int]:
    """Fallback scan for a model worker we did not start (a program without the lock code): pids whose command line contains locate_worker.py.  DIT never kills one."""
    try:
        out = subprocess.run(["/bin/ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    own = {int(p) for p in own_pids if p} | {os.getpid()}
    res = []
    for ln in out.splitlines():
        parts = ln.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isdigit() and "locate_worker.py" in parts[1] and int(parts[0]) not in own:
            res.append(int(parts[0]))
    return res


class Client:
    """What the engine (and the bench) uses: want -> wait for the flock -> (the worker takes the lock) -> keep the want fresh -> release."""

    def __init__(self, clock=time.time, sleep=time.sleep):
        self.clock, self.sleep = clock, sleep
        self.state = "released"
        self._last = 0.0
        self._lk = threading.Lock()
        self._stop = threading.Event()
        self._thread = None

    # ---- the want file
    def _w(self, state: str):
        atomicfile.write_json(want_path(), {"holder": HOLDER, "state": state, "pid": os.getpid(), "ts": self.clock()})
        self.state, self._last = state, self.clock()

    def _write(self, state: str):
        with self._lk:
            self._w(state)

    def want(self):
        self._write("wanted")

    def release(self):
        """Rewrites the file to "released" (never deletes it) and stops the keep-alive."""
        self.stop_keepalive()
        self._write("released")

    def tick(self):
        """Rewrite `wanted` when 30 s have passed since the last write (call between prompts and inside waits)."""
        with self._lk:                                   # check and write under one lock: a late tick can never overwrite a release
            if self.state == "wanted" and self.clock() - self._last >= REFRESH_S:
                self._w("wanted")

    def start_keepalive(self):
        """A prompt can run up to 240 s and a wait up to 5 minutes: a small thread keeps the file fresh meanwhile."""
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop():
            while not self._stop.wait(REFRESH_S / 3):
                try:
                    self.tick()
                except OSError:
                    pass
        self._thread = threading.Thread(target=loop, name="locate-want-keepalive", daemon=True)
        self._thread.start()

    def stop_keepalive(self):
        self._stop.set()

    # ---- waiting for the model
    def acquire(self, timeout: float = WAIT_TIMEOUT_S, poll: float = 2.0, on_wait=None) -> bool:
        """Write `wanted`, then wait until the flock is free.  True = free now (start the worker at once; it takes the lock itself and may still answer exit 3, which is ModelBusy).
        False = timed out: the want is rewritten `released` and the caller says "another program has the object model" and tries again later."""
        self.want()
        self.start_keepalive()
        t0 = self.clock()
        while True:
            if lock_free():
                return True
            if on_wait:
                on_wait(self.clock() - t0)
            if self.clock() - t0 >= timeout:
                self.release()
                return False
            self.sleep(poll)
