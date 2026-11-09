"""Stored here (spec 17, item 4): the live database lives on the Mac's INTERNAL disk; the data volume only holds a BATCHED home copy.

* `db_path()` (config.db_path) decides where the live file is. On a standby Mac (DATA on the guarded volume) it is `<STATE_DIR>/dit.db`, internal;
  everywhere else it stays `<DATA>/dit.db`. `migrate_to_internal()` moves an existing the data volume database over ONCE: VACUUM INTO a consistent copy,
  integrity check + row counts compared, the old file RENAMED (never deleted) to `dit.db.moved-<stamp>`.
* `HomeCopy` writes a consistent snapshot (VACUUM INTO a temp file on the internal disk, then copied beside the final name and renamed) to
  `<DATA>/home/dit-home.db`, at most once per `every` seconds (default 600) and only when the database changed since the last copy.
  The previous home copy is kept as `dit-home.prev.db`. Nothing is written per tick; a tick only stats two files.
* the data volume may be mirrored to another device: so this is ONE file replaced at most every ten minutes, never a stream of writes.
"""
from __future__ import annotations
import hashlib, json, logging, os, shutil, sqlite3, threading, time
from . import config, db, guard

log = logging.getLogger("dit.homecopy")
EVERY = float(os.environ.get("DIT_HOME_COPY_EVERY", "600"))
TICK = float(os.environ.get("DIT_HOME_COPY_TICK", "30"))
NAME, PREV, INFO = "dit-home.db", "dit-home.prev.db", "home-copy.json"
HOME = None            # the running HomeCopy


def home_dir():
    d = os.environ.get("DIT_HOME_COPY_DIR")
    if d:
        return d
    return config.path("home") if config.DATA_GUARD else None


def migrate_to_internal():
    """Mini only (DATA_GUARD set): bring `<DATA>/dit.db` to the internal path. Idempotent. -> dict of what happened."""
    if not (config.DATA_GUARD and config.DB_INTERNAL) or os.environ.get("DIT_DB_PATH"):
        return {"moved": False, "why": "database already internal"}
    new, old = config.db_path(), config.path("dit.db")
    if os.path.exists(new) or not os.path.exists(old):
        return {"moved": False, "why": "nothing to move" if not os.path.exists(old) else "internal database already exists"}
    why = guard.prove_data(config.DATA_GUARD)
    if why:
        raise OSError("data volume not usable: %s" % why)
    os.makedirs(os.path.dirname(new), exist_ok=True)
    tmp = new + ".moving"
    if os.path.exists(tmp):
        os.rename(tmp, tmp + ".stale-%d" % time.time())
    src = sqlite3.connect("file:%s?mode=ro" % old, uri=True, timeout=30)
    try:
        tables = [r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        # a background worker (proxy queue, slate reader) may write a row between the copy and the count: the copy must hold a count between the one before and the one after
        before = {t: src.execute('SELECT COUNT(*) FROM "%s"' % t).fetchone()[0] for t in tables}
        src.execute("VACUUM INTO ?", (tmp,))
        counts = {t: (min(before[t], n), max(before[t], n)) for t, n in ((t, src.execute('SELECT COUNT(*) FROM "%s"' % t).fetchone()[0]) for t in tables)}
    finally:
        src.close()
    dst = sqlite3.connect(tmp)
    try:
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise OSError("integrity check failed on the internal copy; nothing was moved")
        for t, (lo, hi) in counts.items():
            if not lo <= dst.execute('SELECT COUNT(*) FROM "%s"' % t).fetchone()[0] <= hi:
                raise OSError("row count differs for %s; nothing was moved" % t)
    finally:
        dst.close()
    os.rename(tmp, new)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for ext in ("", "-wal", "-shm"):
        if os.path.exists(old + ext):
            os.rename(old + ext, "%s.moved-%s%s" % (old, stamp, ext))
    log.info("database moved to the internal disk: %s (old file kept as dit.db.moved-%s)", new, stamp)
    return {"moved": True, "to": new, "kept": "dit.db.moved-" + stamp, "tables": len(counts)}


QUIET_SETTINGS = ("gear_last_refresh", "last_verify_method", "machine_uuid")     # written by background refreshes, not by the owner


def _fp():
    """A cheap change counter, not a scan (audit N5/M2): the highest sequence number of the change log (every shared row, job, file, report, alert and event write
    bumps it through the triggers) plus a hash of the few owner settings. Polled signed requests (grp_member.last_seen), sync cursors (node_meta) and the
    gear refresh (gear table, setting.gear_last_refresh) change none of it, so the data volume gets a copy only when something real changed."""
    import hashlib
    try:
        try:
            seq = (db.one("SELECT COALESCE(MAX(seq),0) m FROM node_chg") or {}).get("m", 0)
        except Exception:                                                  # a database that is not a dual-active node yet has no change log
            seq = 0
        for t in ("project", "job", "report", "card", "camera"):          # rows that arrived from the other Mac are not in the local change log: their newest rowid is (O(1) each)
            seq = "%s.%s" % (seq, (db.one('SELECT COALESCE(MAX(rowid),0) m FROM "%s"' % t) or {}).get("m", 0))
        h = hashlib.sha256()
        for r in db.q("SELECT key,value FROM setting WHERE key NOT IN (%s) ORDER BY key" % ",".join("?" * len(QUIET_SETTINGS)), QUIET_SETTINGS):
            h.update(repr((r["key"], r["value"])).encode())
        return "%s|%s" % (seq, h.hexdigest()[:16])
    except Exception:
        return "err:%f" % time.time()


class HomeCopy(threading.Thread):
    def __init__(self, dest_dir, every=None, tick=None):
        super().__init__(daemon=True, name="dit-homecopy")
        self.dest, self.every, self.tick = dest_dir, EVERY if every is None else every, TICK if tick is None else tick
        self.stop_ev, self.kick = threading.Event(), threading.Event()
        self.last_fp, self.last_at, self.last_err, self.copies = None, 0.0, None, 0
        try:
            with open(os.path.join(dest_dir, INFO)) as f:
                j = json.load(f); self.last_fp = j.get("fingerprint")
        except (OSError, ValueError):
            pass

    def info(self):
        return {"dir": self.dest, "every_s": self.every, "last_at": self.last_at or None, "copies": self.copies, "error": self.last_err}

    def run(self):
        while not self.stop_ev.is_set():
            try:
                self.once()
            except Exception as e:
                self.last_err = "%s: %s" % (type(e).__name__, e); log.warning("home copy: %s", self.last_err)
            self.kick.wait(self.tick); self.kick.clear()

    def once(self, force=False):
        """One look: copy only if the interval has passed AND the database changed. -> True when a copy was written."""
        if not force:
            if time.time() - self.last_at < self.every:
                return False
            if _fp() == self.last_fp:
                return False
        return self.copy_now()

    def copy_now(self):
        if config.DATA_GUARD:
            why = guard.prove_data(config.DATA_GUARD)
            if why:
                self.last_err = "data volume not usable: %s" % why
                return False
        fp = _fp()
        tmpdir = os.path.join(config.STATE_DIR, "tmp"); os.makedirs(tmpdir, exist_ok=True)
        snap = os.path.join(tmpdir, "home-snap.db")           # one fixed internal scratch file, overwritten in place by the backup API (the package never deletes)
        with db._wlock:
            dst = sqlite3.connect(snap)
            try:
                db.conn().backup(dst)
            finally:
                dst.close()
        config.makedirs(self.dest)
        part = os.path.join(self.dest, NAME + ".partial")
        h = hashlib.sha256()
        with open(snap, "rb") as a, open(part, "wb") as b:
            for blk in iter(lambda: a.read(1 << 20), b""):
                b.write(blk); h.update(blk)
            b.flush(); os.fsync(b.fileno())
        final, prev = os.path.join(self.dest, NAME), os.path.join(self.dest, PREV)
        if os.path.exists(final):
            os.rename(final, prev)                           # the one previous copy; rename over it, never accumulating
        os.rename(part, final)
        info = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "fingerprint": fp, "bytes": os.path.getsize(final), "sha256": h.hexdigest(), "from": db._path}
        tmpi = os.path.join(self.dest, INFO + ".tmp")
        with open(tmpi, "w") as f:
            json.dump(info, f, indent=1)
        os.rename(tmpi, os.path.join(self.dest, INFO))
        self.last_fp, self.last_at, self.last_err = fp, time.time(), None
        self.copies += 1
        return True
