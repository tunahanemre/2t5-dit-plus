"""The interactive-governor signal (spec 4.1.4): when the player or the filmstrip served a request, optional GPU work (the object finder) pauses between prompts.
`touch(kind)` is called from the player and filmstrip routes; `idle_for(kind=None)` says how long it has been quiet.  `clock` is replaceable (tests drive it with a fake clock)."""
from __future__ import annotations
import threading
import time

clock = time.time
_last = {}
_lk = threading.Lock()


def touch(kind="player"):
    with _lk:
        _last[kind] = clock()


def idle_for(kind=None):
    """Seconds since the last touch (of one kind, or of any); a very large number when there was none."""
    with _lk:
        ts = [_last[kind]] if kind else list(_last.values())
    return min((clock() - t for t in ts), default=1e9)
