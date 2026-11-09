"""A cheap "did anything change?" token (perf-07).

db_epoch() is SQLite's own `PRAGMA data_version` read on ONE dedicated connection that never writes. SQLite bumps it whenever ANY OTHER connection commits a write transaction
(every thread of this process, the replication apply, the sweeps, the routes, even another process), so no write path can be forgotten: there is no hook to add and none to miss.
touch() covers state that lives only in memory. A rolled-back transaction changes nothing.

Uses:
  * /api/state and the pure-database GET routes answer 304 BEFORE doing the work when the token the page last saw is still current (server.py);
  * the sound / multicam sweep worker skips a pass when nothing moved since the last one (avsync.Worker), with a forced pass every FORCE_S as a safety net.
"""
from __future__ import annotations
import hashlib, json, sqlite3, threading, time
from . import db

FORCE_S = 120.0                    # the sweep worker runs at least this often even when the token has not moved (a write racing its own last write would otherwise wait for the next change)
STATE_BUCKET_S = 5                 # the /api/state token also changes every few seconds: in-memory inputs nobody hooked can be at most this stale
_lock = threading.Lock()
_conn = None
_path = None
_manual = 0


def db_epoch():
    """(database path, data_version, manual touches). Equal values = no committed write since. None before the database is opened."""
    global _conn, _path
    p = db._path
    if not p:
        return None
    with _lock:
        if _conn is None or _path != p:
            if _conn is not None:
                try:
                    _conn.close()
                except Exception:
                    pass
            _conn = sqlite3.connect(p, timeout=5, isolation_level=None, check_same_thread=False)
            _path = p
        try:
            dv = _conn.execute("PRAGMA data_version").fetchone()[0]
        except sqlite3.Error:
            _conn = None
            return None
        return (p, dv, _manual)


def touch():
    """Something outside the database changed what a poll would answer."""
    global _manual
    with _lock:
        _manual += 1


def _h(x):
    return hashlib.md5(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:12]


def state_token(hub, extra=None):
    """The token of /api/state: every input of api.state() that is not a database row (volumes, the other Mac's link, gap warm-up, card re-checks) plus db_epoch. None while a copy
    runs (its progress changes every poll anyway, so the page gets the full answer)."""
    if getattr(hub, "running", None):
        return None
    ep = db_epoch()
    if ep is None:
        return None
    from . import clearance, dual, gaps, node, repl
    try:
        lk = (dual.link_info(hub) if node.configured() else repl.link_info(hub)) or {}
        lk = {k: v for k, v in lk.items() if k not in ("text", "synced_at", "checked_at", "last_ok", "at")}
    except Exception:
        return None
    with gaps._LOCK:
        gk = (gaps.GEN, sorted(gaps._CACHE), sorted(gaps._WARMING))
    with clearance._RLOCK:
        rk = sorted((k, v.get("at")) for k, v in clearance._RECHECK.items())
    keep = getattr(hub, "keep", None)
    return _h([ep, getattr(hub, "vols", {}), lk, gk, rk, getattr(keep, "active", None), getattr(hub, "last_wake", None), getattr(hub, "live", True), extra,
               int(time.time() // STATE_BUCKET_S)])
