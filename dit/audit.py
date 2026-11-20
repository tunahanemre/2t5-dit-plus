"""Append-only audit log: every copy, move, resolve, register, prepare, remount and re-verify, one JSON line each.
Each line carries the hash of the previous line, so an edit or removal in the middle is detectable (`verify_chain`).
The file is opened in append mode only; nothing in this program rewrites or truncates it."""
from __future__ import annotations
import hashlib, json, os, threading, time
from . import config

_lock = threading.Lock()
_last = {"h": None, "path": None}
_actor = threading.local()          # who is acting on this thread: a paired phone sets it for the length of its request (dit/phone.py), so every line written meanwhile says via=phone


def actor():
    """{via, device, device_id} of the phone request running on this thread, else None."""
    return getattr(_actor, "v", None)


class via:
    """`with audit.via("phone", device="The maintainer's iPhone", device_id="ab12"):` stamps every audit line written on this thread inside the block with via= and device=. Nothing else changes."""
    def __init__(self, how, **info):
        self.how, self.info = how, info

    def __enter__(self):
        self.prev = getattr(_actor, "v", None)
        _actor.v = {"via": self.how, **{k: v for k, v in self.info.items() if v not in (None, "")}}
        return self

    def __exit__(self, *a):
        _actor.v = self.prev
        return False


def _path():
    return os.path.join(config.DATA, "logs", "audit.jsonl")


def _tail_hash(p):
    try:
        with open(p, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 8192))
            lines = f.read().splitlines()
        for ln in reversed(lines):
            try:
                return json.loads(ln)["h"]
            except Exception:
                continue
    except OSError:
        pass
    return "0" * 64


def log(action, **kw):
    """One line, chained to the line before it. The previous hash is read from the end of the FILE under an exclusive file lock on every write, so another process
    (bin/dit-door issue, a second server) that appended meanwhile cannot leave this process chaining to a stale hash (found live 2026-11-07)."""
    import fcntl
    p = _path()
    with _lock:
        config.makedirs(os.path.dirname(p))
        with open(p, "a+") as f:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            try:
                prev = _tail_hash(p)
                rec = {"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "a": action, **(getattr(_actor, "v", None) or {}), **kw, "prev": prev}
                body = json.dumps(rec, sort_keys=True, separators=(",", ":"))
                rec["h"] = hashlib.sha256(body.encode()).hexdigest()
                f.write(json.dumps(rec, sort_keys=True, separators=(",", ":")) + "\n")
                f.flush()
                _last["h"], _last["path"] = rec["h"], p
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def verify_chain():
    p = _path()
    prev = "0" * 64
    n = 0
    try:
        with open(p) as f:
            for ln in f:
                rec = json.loads(ln)
                h = rec.pop("h")
                if rec["prev"] != prev or hashlib.sha256(json.dumps(rec, sort_keys=True, separators=(",", ":")).encode()).hexdigest() != h:
                    return {"ok": False, "broken_at": n + 1, "lines": n}
                prev = h
                n += 1
    except FileNotFoundError:
        return {"ok": True, "lines": 0}
    return {"ok": True, "lines": n}


def tail(n=100):
    try:
        with open(_path()) as f:
            return [json.loads(x) for x in f.readlines()[-n:]]
    except OSError:
        return []
