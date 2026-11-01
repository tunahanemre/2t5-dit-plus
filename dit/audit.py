"""Append-only audit log: every copy, move, resolve, register, prepare, remount and re-verify, one JSON line each.
Each line carries the hash of the previous line, so an edit or removal in the middle is detectable (`verify_chain`).
The file is opened in append mode only; nothing in this program rewrites or truncates it."""
from __future__ import annotations
import hashlib, json, os, threading, time
from . import config

_lock = threading.Lock()
_last = {"h": None, "path": None}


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
    p = _path()
    with _lock:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if _last["path"] != p:
            _last["h"], _last["path"] = _tail_hash(p), p
        rec = {"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "a": action, **kw, "prev": _last["h"]}
        body = json.dumps(rec, sort_keys=True, separators=(",", ":"))
        rec["h"] = hashlib.sha256(body.encode()).hexdigest()
        with open(p, "a") as f:
            f.write(json.dumps(rec, sort_keys=True, separators=(",", ":")) + "\n")
            f.flush()
        _last["h"] = rec["h"]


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
