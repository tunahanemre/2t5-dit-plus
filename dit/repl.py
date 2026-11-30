"""Replication: the primary Mac (primary) -> the standby Mac (standby). Media is never replicated: database rows, report files, thumbnails,
the disk index and the audit log only.

PRIMARY side (cheap, read-only, isolated from the offload path)
  * SQLite triggers write ONE small row per changed row into `repl_chg` (INSERT OR REPLACE: the log stays as small as the number of
    distinct rows, the sequence number keeps rising). That is the whole write-path footprint; the served side below only READS.
  * `changes()`, `file_bytes()`, the index and audit readers use their own query_only connections, a 2 s busy timeout and a two-request
    semaphore. Nothing here waits on the standby, calls it, or holds a lock the copier needs. Every endpoint needs the shared token.
STANDBY side (`Replicator`, a daemon thread; the process has no Hub, no watcher, no copier, no Telegram)
  * polls the primary's status every few seconds (a GET, writes nothing), applies changes in one transaction at most every ~30 s and only
    when something changed (the data volume may be mirrored to another device: batches, never per tick), then fetches new report / thumbnail files
    (.partial + sha256 check + rename), re-pulls a drive's index when its snapshot changed, appends the primary's audit log.
  * It NEVER deletes: a row the primary deleted is only flagged in `repl_flag`. (The one exception is the disk index, which mirrors the
    primary's own stage-and-swap re-index: a drive's index is replaced as a whole, only after the complete new copy has arrived.)
  * Refuses a primary at a different VERSION (banner, nothing applied), a primary with a lower epoch, and a different database lineage.
"""
from __future__ import annotations
import hashlib, json, logging, os, sqlite3, threading, time, urllib.error, urllib.parse, urllib.request, uuid
from . import config, db, role, audit, guard, VERSION

log = logging.getLogger("dit.repl")

# table, primary-key columns. `setting` (machine local) is not replicated.
TABLES = [
    ("project", ["id"]), ("shoot_day", ["id"]), ("camera", ["id"]), ("camera_lens", ["camera_id", "gear_uid"]), ("gear", ["uid"]),
    ("card", ["id"]), ("drive", ["id"]), ("drive_assign", ["project_id", "role"]), ("job", ["id"]), ("job_dest", ["job_id", "role"]),
    ("job_file", ["job_id", "rel"]), ("job_file_dest", ["job_id", "rel", "role"]), ("clip", ["job_id", "rel"]), ("report", ["id"]),
    ("alert", ["id"]), ("event", ["id"]),
]
PK = dict(TABLES)
SEP = "\x1f"
CHG_SCHEMA = """
CREATE TABLE IF NOT EXISTS repl_chg(seq INTEGER PRIMARY KEY AUTOINCREMENT, tbl TEXT NOT NULL, pk TEXT NOT NULL, op TEXT NOT NULL, UNIQUE(tbl,pk));
CREATE TABLE IF NOT EXISTS repl_meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS repl_flag(tbl TEXT NOT NULL, pk TEXT NOT NULL, op TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(tbl,pk));
"""
BATCH = 400
MAX_FILE = 64 * 1024 * 1024
SYNC_EVERY = float(os.environ.get("DIT_SYNC_EVERY", "30"))     # seconds between apply cycles (a poll is cheaper and more frequent)
POLL_EVERY = float(os.environ.get("DIT_POLL_EVERY", "8"))
IDLE_AFTER = 5                                # this many ticks in a row with nothing new ...
IDLE_POLL_EVERY = float(os.environ.get("DIT_IDLE_POLL_EVERY", "30"))   # ... and on battery: look every 30 s instead (a local write or a kick still wakes it at once)


class AuthError(Exception):
    pass


class Busy(Exception):
    pass


class PeerDown(Exception):
    pass


class Refused(Exception):
    pass


# ======================================================================================================================
# meta helpers (either machine)
# ======================================================================================================================
def meta_get(k, default=None):
    r = db.one("SELECT v FROM repl_meta WHERE k=?", (k,))
    return r["v"] if r else default


def meta_set(k, v):
    db.run("INSERT INTO repl_meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, None if v is None else str(v)))


def _pkexpr(prefix, cols):
    return (" || char(31) || ").join("CAST(%s.%s AS TEXT)" % (prefix, c) for c in cols)


# ======================================================================================================================
# PRIMARY: change tracking
# ======================================================================================================================
def install_triggers(reseed=False):
    """Create the change log + triggers (idempotent). reseed=True starts a NEW lineage: new db_id, log emptied and re-filled with every
    existing row (first install on a live database, and after a promotion)."""
    c = db.conn()
    with db._wlock:
        c.executescript(CHG_SCHEMA)
        for (n,) in c.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'repl\\_%' ESCAPE '\\'").fetchall():
            c.execute("DROP TRIGGER IF EXISTS %s" % n)
        for t, pk in TABLES:
            for suf, ev, ref in (("i", "INSERT", "NEW"), ("u", "UPDATE", "NEW"), ("d", "DELETE", "OLD")):
                op = "d" if suf == "d" else "u"
                # DELETE + INSERT, not INSERT OR REPLACE: the firing statement's own conflict clause overrides a trigger's, and a UNIQUE clash
                # inside the trigger would fail the copier's write. Two plain statements cannot clash.
                pe = _pkexpr(ref, pk)
                c.execute("CREATE TRIGGER IF NOT EXISTS repl_%s_%s AFTER %s ON %s BEGIN DELETE FROM repl_chg WHERE tbl='%s' AND pk=%s; "
                          "INSERT INTO repl_chg(tbl,pk,op) VALUES('%s', %s, '%s'); END" % (t, suf, ev, t, t, pe, t, pe, op))
        if reseed or not meta_get("db_id"):
            c.execute("BEGIN IMMEDIATE")
            try:
                c.execute("DELETE FROM repl_chg")
                for t, pk in TABLES:
                    c.execute("INSERT OR IGNORE INTO repl_chg(tbl,pk,op) SELECT '%s', %s, 'u' FROM %s" % (t, _pkexpr(t, pk), t))
                c.execute("INSERT INTO repl_meta(k,v) VALUES('db_id',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (uuid.uuid4().hex,))
                c.execute("DELETE FROM repl_meta WHERE k IN ('applied_seq','last_sync')")
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise


def drop_triggers():
    c = db.conn()
    with db._wlock:
        c.executescript(CHG_SCHEMA)
        for (n,) in c.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'repl\\_%' ESCAPE '\\'").fetchall():
            c.execute("DROP TRIGGER IF EXISTS %s" % n)


def prepare_for_role(mode, epoch):
    """Called at boot, after db.init(). primary: triggers on (new lineage when the epoch changed). anything else: triggers off."""
    c = db.conn()
    with db._wlock:
        c.executescript(CHG_SCHEMA)
    if mode == "primary":
        reseed = meta_get("lineage_epoch") != str(epoch)
        install_triggers(reseed=reseed)
        meta_set("lineage_epoch", epoch)
    else:
        drop_triggers()


def _ro_conn(path):
    c = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(path), uri=True, timeout=2)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA query_only=1")
    c.execute("PRAGMA busy_timeout=2000")
    return c


_sem = threading.BoundedSemaphore(2)
PULL = {"at": None, "node": None, "after": 0}          # in memory only: when the standby last asked, and where it is


def serve_guard(fn):
    """Run a primary-side read under the request semaphore. Never blocks the caller for long, never raises into the offload path."""
    if not _sem.acquire(blocking=False):
        raise Busy("replication is busy")
    try:
        return fn()
    finally:
        _sem.release()


def check_token(headers):
    tok = role.token()
    if not tok:
        raise AuthError("replication is not set up on this machine (no token)")
    got = (headers.get("Authorization") or "")
    import hmac
    if not got.startswith("Bearer ") or not hmac.compare_digest(got[7:].strip().encode("utf-8", "replace"), str(tok).encode("utf-8", "replace")):
        raise AuthError("bad token")


def note_pull(headers, after=None):
    PULL["at"], PULL["node"] = time.time(), headers.get("X-DIT-Node")
    a = headers.get("X-DIT-Applied")
    if a and a.isdigit():
        PULL["after"] = int(a)
    elif after is not None:
        PULL["after"] = after


def schema_sig():
    c = db.conn()
    h = hashlib.sha256()
    for t, _ in TABLES:
        h.update(t.encode())
        for r in c.execute("PRAGMA table_info(%s)" % t).fetchall():
            h.update(("%s:%s;" % (r[1], r[2])).encode())
    return h.hexdigest()[:12]


def index_sig():
    """Cheap fingerprint of the disk index (newest snapshot id + number of drives) so the standby notices a re-index without pulling anything."""
    p = config.path("index", "index.db")
    if not os.path.isfile(p):
        return ""
    try:
        c = _ro_conn(p)
        try:
            cols = {r[1] for r in c.execute("PRAGMA table_info(ix_drive)")}
            st = c.execute("SELECT COALESCE(MAX(removed_at),''), COALESCE(MAX(restored_at),'') FROM ix_drive").fetchone() if {"removed_at", "restored_at"} <= cols else ("", "")
            return "%s|%s|%s|%s" % (c.execute("SELECT COALESCE(MAX(id),0) FROM ix_snap").fetchone()[0], c.execute("SELECT COUNT(*) FROM ix_drive").fetchone()[0], st[0], st[1])      # a remove / restore changes it too
        finally:
            c.close()
    except sqlite3.Error:
        return ""


def status(hub=None):
    r = role.get()
    seq_max = (db.one("SELECT COALESCE(MAX(seq),0) m FROM repl_chg") or {"m": 0})["m"] if _has_chg() else 0
    aud = os.path.join(config.DATA, "logs", "audit.jsonl")
    try:
        asz = os.path.getsize(aud)
    except OSError:
        asz = 0
    return {"role": r["role"], "epoch": r.get("epoch", 0), "node": role.node_id(), "version": VERSION, "schema": schema_sig(), "db_id": meta_get("db_id"),
            "seq_max": seq_max, "audit_size": asz, "index_sig": index_sig(), "running": len(getattr(hub, "running", {}) or {}), "now": db.now(),
            "active_project_id": db.get_setting("active_project_id"), "fenced_by": r.get("fenced_by")}


def _has_chg():
    return bool(db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='repl_chg'"))


def _peer_path(rel):
    """A primary's _rel -> the local path to store, or None when it points outside reports/ and thumbs/."""
    if not rel:
        return None
    from . import dual
    try:
        dual._safe_dest(rel)
    except ValueError:
        log.warning("refused a primary file path outside reports/ and thumbs/: %r", rel)
        return None
    return os.path.join(config.DATA, rel)


def _rel_under(path, sub):
    """path relative to DATA when it sits in DATA/<sub>/..., else None."""
    if not path:
        return None
    try:
        rp, base = os.path.realpath(path), os.path.realpath(os.path.join(config.DATA, sub))
        if rp.startswith(base + os.sep):
            return os.path.relpath(rp, os.path.realpath(config.DATA))
    except OSError:
        pass
    return None


def changes(after, limit=BATCH):
    """-> {db_id, seq_max, upto, more, items:[{seq,tbl,pk,op,row}]} read in ONE snapshot."""
    def go():
        c = _ro_conn(db._path)
        try:
            c.execute("BEGIN")
            m = c.execute("SELECT v FROM repl_meta WHERE k='db_id'").fetchone()
            seq_max = c.execute("SELECT COALESCE(MAX(seq),0) FROM repl_chg").fetchone()[0]
            rows = c.execute("SELECT seq,tbl,pk,op FROM repl_chg WHERE seq>? ORDER BY seq LIMIT ?", (after, limit + 1)).fetchall()
            more = len(rows) > limit
            rows = rows[:limit]
            items = []
            for seq, tbl, pk, op in rows:
                cols = PK.get(tbl)
                if cols is None:
                    continue
                row = None
                if op != "d":
                    parts = pk.split(SEP)
                    row = c.execute("SELECT * FROM %s WHERE %s" % (tbl, " AND ".join("%s=?" % k for k in cols)), parts).fetchone()
                if row is None:
                    items.append({"seq": seq, "tbl": tbl, "pk": pk, "op": "d", "row": None})
                    continue
                d = dict(row)
                if tbl == "report":
                    d["_rel"] = _rel_under(d.get("path"), "reports"); d["path"] = None
                elif tbl == "clip":
                    d["_rel"] = _rel_under(d.get("thumb"), "thumbs"); d["thumb"] = None
                items.append({"seq": seq, "tbl": tbl, "pk": pk, "op": "u", "row": d})
            upto = items[-1]["seq"] if (items and more) else (seq_max if not more else after)
            return {"db_id": m[0] if m else None, "seq_max": seq_max, "upto": upto, "more": more, "items": items}
        finally:
            c.close()
    return serve_guard(go)


def file_bytes(rel):
    """A report or thumbnail by its DATA-relative path. Nothing else is ever served: no media, no '..', no symlink escapes."""
    parts = [p for p in (rel or "").split("/") if p not in ("", ".")]
    if not parts or ".." in parts or parts[0] not in ("reports", "thumbs"):
        raise ValueError("not a replicable file")
    base = os.path.realpath(config.DATA)
    p = os.path.realpath(os.path.join(base, *parts))
    if not p.startswith(os.path.join(base, parts[0]) + os.sep) or not os.path.isfile(p):
        raise FileNotFoundError(rel)
    if os.path.getsize(p) > MAX_FILE:
        raise ValueError("file too large to replicate")
    def go():
        with open(p, "rb") as f:
            b = f.read()
        return b, hashlib.sha256(b).hexdigest()
    return serve_guard(go)


def index_manifest():
    def go():
        p = config.path("index", "index.db")
        if not os.path.isfile(p):
            return {"drives": []}
        c = _ro_conn(p)
        try:
            out = []
            for d in c.execute("SELECT * FROM ix_drive").fetchall():
                s = c.execute("SELECT id,finished,files FROM ix_snap WHERE drive_key=? AND complete=1 ORDER BY id DESC LIMIT 1", (d["key"],)).fetchone()
                n = c.execute("SELECT COUNT(*) FROM ix_cur WHERE drive_key=?", (d["key"],)).fetchone()[0]
                out.append({"key": d["key"], "sig": "%s|%s|%s" % (s[0] if s else 0, s[1] if s else "", n), "drive": dict(d)})
            return {"drives": out}
        finally:
            c.close()
    return serve_guard(go)


def index_page(key, offset, limit, sig):
    def go():
        c = _ro_conn(config.path("index", "index.db"))
        try:
            c.execute("BEGIN")
            s = c.execute("SELECT id,finished FROM ix_snap WHERE drive_key=? AND complete=1 ORDER BY id DESC LIMIT 1", (key,)).fetchone()
            n = c.execute("SELECT COUNT(*) FROM ix_cur WHERE drive_key=?", (key,)).fetchone()[0]
            cur = "%s|%s|%s" % (s[0] if s else 0, s[1] if s else "", n)
            if sig and cur != sig:
                return {"changed": True, "sig": cur}
            rows = [list(r) for r in c.execute("SELECT path,name,size,mtime FROM ix_cur WHERE drive_key=? ORDER BY id LIMIT ? OFFSET ?", (key, limit, offset))]
            snaps = [dict(r) for r in c.execute("SELECT * FROM ix_snap WHERE drive_key=? ORDER BY id DESC LIMIT 30", (key,))] if offset == 0 else None
            return {"sig": cur, "rows": rows, "snaps": snaps, "total": n}
        finally:
            c.close()
    return serve_guard(go)


def audit_chunk(offset, limit=512 * 1024):
    p = os.path.join(config.DATA, "logs", "audit.jsonl")
    def go():
        try:
            with open(p, "rb") as f:
                f.seek(0, 2); size = f.tell()
                if offset > size:
                    return b"", size
                f.seek(offset); b = f.read(limit)
        except OSError:
            return b"", 0
        if len(b) == limit or offset + len(b) < size:
            k = b.rfind(b"\n")
            b = b[:k + 1] if k >= 0 else b""
        return b, size
    return serve_guard(go)


# ======================================================================================================================
# client side (standby pulls, primary checks / fences)
# ======================================================================================================================
def peer_call(base, method, path, body=None, timeout=4.0, raw=False):
    tok = role.token()
    if not base or not tok:
        raise PeerDown("no peer or token configured")
    data = json.dumps(body).encode() if body is not None else None
    hdr = {"Authorization": "Bearer " + tok, "X-DIT-Node": role.node_id(), "Content-Type": "application/json"}
    if role.role() == "standby":
        try:
            hdr["X-DIT-Applied"] = str(int(meta_get("applied_seq", 0) or 0))          # lets the primary show "behind by N" without a pull
        except Exception:
            pass
    req = urllib.request.Request(base.rstrip("/") + path, data=data, method=method, headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            b = r.read()
            return r.status, (b if raw else json.loads(b.decode() or "{}")), dict(r.headers)
    except urllib.error.HTTPError as e:
        b = e.read()
        try:
            return e.code, (b if raw else json.loads(b.decode() or "{}")), dict(e.headers)
        except ValueError:
            return e.code, {"error": b[:200].decode("utf8", "replace")}, dict(e.headers)
    except (urllib.error.URLError, OSError, TimeoutError, ValueError) as e:
        raise PeerDown(str(getattr(e, "reason", e)))


def peer_status(base=None, timeout=3.0):
    code, j, _ = peer_call(base or role.get().get("peer") or config.PEER, "GET", "/api/repl/status", timeout=timeout)
    if code != 200:
        raise PeerDown("status %s: %s" % (code, j.get("error") if isinstance(j, dict) else ""))
    return j


# ======================================================================================================================
# STANDBY: the replicator
# ======================================================================================================================
def init_standby_schema():
    c = db.conn()
    with db._wlock:
        c.executescript(CHG_SCHEMA)


class Replicator(threading.Thread):
    def __init__(self, peer_url):
        super().__init__(daemon=True, name="dit-replicator")
        self.peer = peer_url
        self.stop = threading.Event()
        self.kick = threading.Event()
        self.lock = threading.RLock()
        self.st = {"state": "starting", "detail": "", "primary": None, "last_ok": None, "first_fail": None, "last_apply": 0.0, "files_pending": 0,
                   "applied": int(meta_get("applied_seq", 0) or 0), "primary_seq": None, "last_error": None, "syncing": False}
        self.files_dirty = True
        self.idle_ticks = 0
        self.last_index_sig = None
        self.active_project_id = None

    # ---- loop -------------------------------------------------------------------------------------------------
    def run(self):
        while not self.stop.is_set():
            before = (self.st.get("applied"), self.st.get("files_pending"))
            try:
                self.tick()
            except Exception as e:
                log.exception("replicator tick")
                self._set(state="error", detail="%s: %s" % (type(e).__name__, e), last_error=str(e))
            idle = (self.st.get("applied"), self.st.get("files_pending")) == before and not self.st.get("files_pending") and self.st.get("state") not in ("error", "offline")
            self.idle_ticks = self.idle_ticks + 1 if idle else 0
            self.kick.wait(self.wait_s())
            self.kick.clear()

    def wait_s(self):
        """Seconds to the next look at the peer: POLL_EVERY normally; on battery and after IDLE_AFTER ticks with nothing new, IDLE_POLL_EVERY (a kick still wakes it at once)."""
        if self.idle_ticks < IDLE_AFTER:
            return POLL_EVERY
        try:
            from . import power
            r = power.read()
            if r["has_battery"] and not r["ac"] and not r["charging"]:
                return max(POLL_EVERY, IDLE_POLL_EVERY)
        except Exception:
            pass
        return POLL_EVERY

    def _set(self, **kw):
        with self.lock:
            self.st.update(kw)

    def volume_ok(self):
        if config.DATA_GUARD:
            why = guard.prove_data(config.DATA_GUARD)
            if why:
                self._set(state="volume", detail="data volume %s: %s" % (config.DATA_GUARD, why))
                return False
        return True

    BROKEN_AFTER_S = 30 * 60                      # sync broken for more than this long = a big fail (Telegram); shorter hiccups stay silent
    BROKEN_STATES = ("offline", "version", "primary_gone", "stale_primary", "reseed", "error", "volume")

    def tick(self):
        try:
            self._tick()
        finally:
            self._broken_watch()

    def _broken_watch(self, now=None):
        """One alert when the link has been broken (primary unreachable or not applying) for more than 30 minutes; resolved when it is healthy again."""
        try:
            from . import notify
            now = time.time() if now is None else now
            st = self.st["state"]
            if st in self.BROKEN_STATES:
                since = getattr(self, "_broken_since", None) or now
                self._broken_since = since
                if now - since >= self.BROKEN_AFTER_S and not getattr(self, "_broken_alerted", False):
                    kind = "server_down" if st == "offline" else "sync_broken"
                    text = ("The primary DIT server has not answered for %d min (%s)." % ((now - since) // 60, self.st.get("detail") or "no answer")) if st == "offline" else \
                           ("Sync with the primary has been broken for %d min: %s" % ((now - since) // 60, self.st.get("detail") or st))
                    notify.alert(kind, text, card_key="Sync", level="bad", dedupe="syncbroken")
                    self._broken_alerted = True
            else:
                self._broken_since = None
                if getattr(self, "_broken_alerted", False):
                    notify.resolve("syncbroken")
                    self._broken_alerted = False
        except Exception:
            log.exception("sync broken watch")

    def _tick(self):
        if not self.volume_ok():
            return
        try:
            ps = peer_status(self.peer)
        except PeerDown as e:
            ff = self.st["first_fail"] or time.time()
            if self.st["state"] not in ("offline",):
                meta_set("last_contact", self._last_contact_iso())
            self._set(state="offline", detail=str(e), first_fail=ff)
            return
        now = time.time()
        self._set(last_ok=now, first_fail=None, primary=ps, primary_seq=ps.get("seq_max"))
        self.active_project_id = ps.get("active_project_id")
        mine = role.get()
        if ps.get("version") != VERSION:
            self._set(state="version", detail="primary is at version %s, this standby is %s: nothing is applied until both match" % (ps.get("version"), VERSION))
            return
        if ps.get("role") != "primary":
            self._set(state="primary_gone", detail="the other machine says it is %s (epoch %s)" % (ps.get("role"), ps.get("epoch")))
            return
        if ps.get("epoch", 0) < mine.get("epoch", 0):
            self._set(state="stale_primary", detail="the primary has a lower epoch than this machine")
            return
        if mine.get("epoch", 0) != ps.get("epoch", 0):
            role.update(epoch=ps.get("epoch"))
        known = meta_get("primary_db_id")
        if known and ps.get("db_id") and known != ps["db_id"]:
            self._set(state="reseed", detail="the primary's database is a different lineage than the one this standby holds; re-seed from the primary")
            return
        applied = int(meta_get("applied_seq", 0) or 0)
        self._set(applied=applied, schema_diff=(ps.get("schema") != schema_sig()))
        behind = (ps.get("seq_max") or 0) - applied
        due = (now - self.st["last_apply"]) >= SYNC_EVERY or self.st["last_apply"] == 0
        need_idx = ps.get("index_sig", "") != self.last_index_sig
        need_aud = self._audit_behind(ps)
        if behind <= 0 and not self.files_dirty and not need_idx and not need_aud:
            self._set(state="up_to_date", detail="", synced_at=now)
            return
        if not due:
            self._set(state="behind" if behind > 0 else self.st["state"], detail="")
            return
        self._set(state="syncing", syncing=True)
        try:
            self.sync_cycle(ps)
        finally:
            self._set(syncing=False)
            self.st["last_apply"] = time.time()

    def _last_contact_iso(self):
        t = self.st.get("last_ok")
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t)) if t else None

    # ---- one apply cycle ----------------------------------------------------------------------------------------
    def sync_cycle(self, ps):
        applied = int(meta_get("applied_seq", 0) or 0)
        batches = 0
        while not self.stop.is_set():
            code, j, _ = peer_call(self.peer, "GET", "/api/repl/changes?after=%d&limit=%d" % (applied, BATCH), timeout=20)
            if code == 429:
                self._set(state="behind", detail="primary busy, will retry"); return
            if code != 200:
                raise PeerDown("changes: %s %s" % (code, j.get("error") if isinstance(j, dict) else ""))
            if j.get("db_id") and not meta_get("primary_db_id") and applied > 0:
                pass
            self.apply(j)
            applied = j["upto"]
            batches += 1
            if not j["more"]:
                break
            if batches >= 50:
                break
        self.sync_files()
        sig = (self.st.get("primary") or {}).get("index_sig", "")
        self.sync_index()
        self.last_index_sig = sig
        self.sync_audit(peer_status(self.peer))
        ps2 = self.st.get("primary") or {}
        left = (ps2.get("seq_max") or 0) - int(meta_get("applied_seq", 0) or 0)
        self._set(state="up_to_date" if left <= 0 and not self.files_dirty else "behind", synced_at=time.time(), applied=int(meta_get("applied_seq", 0) or 0))

    def apply(self, j):
        items = j["items"]
        cols = {}
        def colsof(c, t):
            if t not in cols:
                cols[t] = [r[1] for r in c.execute("PRAGMA table_info(%s)" % t).fetchall()]
            return cols[t]
        touched_files = False
        def f(c):
            nonlocal touched_files
            for it in items:
                t = it["tbl"]
                if t not in PK:
                    continue
                if it["op"] == "d":
                    c.execute("INSERT OR REPLACE INTO repl_flag(tbl,pk,op,at) VALUES(?,?,?,?)", (t, it["pk"], "deleted-on-primary", db.now()))
                    continue
                row = dict(it["row"])
                if t == "report":
                    rel = row.pop("_rel", None); row["path"] = _peer_path(rel) or ""
                    touched_files = True
                elif t == "clip":
                    rel = row.pop("_rel", None); row["thumb"] = _peer_path(rel) or None
                    touched_files = True
                elif t == "alert" and row.get("tg_state") == "pending":
                    row["tg_state"] = "replica"             # never sent from here; a promotion turns these into 'skipped'
                cl = [k for k in colsof(c, t) if k in row]
                c.execute("INSERT OR REPLACE INTO %s(%s) VALUES(%s)" % (t, ",".join(cl), ",".join("?" * len(cl))), [row[k] for k in cl])
            for k, v in (("applied_seq", j["upto"]), ("primary_db_id", j.get("db_id")), ("last_sync", db.now())):
                if v is not None:
                    c.execute("INSERT INTO repl_meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))
        if items or j["upto"] != int(meta_get("applied_seq", 0) or 0):
            db.tx(f)
        if touched_files:
            self.files_dirty = True

    # ---- files ----------------------------------------------------------------------------------------------------
    def _todo_files(self):
        out = []
        base = os.path.realpath(config.DATA)
        for r in db.q("SELECT path, sha256 FROM report WHERE path IS NOT NULL AND path != ''"):
            if not os.path.isfile(r["path"]):
                out.append((os.path.relpath(r["path"], config.DATA), r["sha256"]))
        for r in db.q("SELECT thumb FROM clip WHERE thumb IS NOT NULL AND thumb != ''"):
            if not os.path.isfile(r["thumb"]):
                out.append((os.path.relpath(r["thumb"], config.DATA), None))
        return out

    def sync_files(self):
        todo = self._todo_files()
        self._set(files_pending=len(todo))
        failed = 0
        for rel, sha in todo:
            if self.stop.is_set():
                break
            try:
                self.fetch_file(rel, sha)
            except PeerDown:
                raise
            except Exception as e:
                failed += 1
                log.warning("file %s not fetched: %s", rel, e)
        self.files_dirty = failed > 0
        self._set(files_pending=failed)

    def fetch_file(self, rel, sha):
        code, b, h = peer_call(self.peer, "GET", "/api/repl/file?rel=" + urllib.parse.quote(rel), timeout=30, raw=True)
        if code == 404:
            raise FileNotFoundError("primary has no %s" % rel)       # e.g. a thumbnail purged on the primary: not an error to retry hard
        if code != 200:
            raise PeerDown("file %s: %s" % (rel, code))
        got = hashlib.sha256(b).hexdigest()
        want = sha or h.get("X-Sha256")
        if want and got != want:
            raise ValueError("checksum mismatch for %s" % rel)
        from . import dual
        dest = dual._safe_dest(rel)                          # a name from the primary never leaves DATA/reports and DATA/thumbs
        if len(b) > dual.MAX_REPL_FILE:
            raise ValueError("refused %s: too large" % rel)
        config.makedirs(os.path.dirname(dest))
        if config.DATA_GUARD:
            why = guard.prove_data(config.DATA_GUARD)
            if why:
                raise OSError(why)
        tmp = dest + ".partial"
        with open(tmp, "wb") as f:
            f.write(b); f.flush(); os.fsync(f.fileno())
        os.rename(tmp, dest)

    # ---- disk index -----------------------------------------------------------------------------------------------
    def _index_conn(self):
        from . import diskindex
        diskindex.DiskIndex()             # schema
        c = sqlite3.connect(config.path("index", "index.db"), timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE IF NOT EXISTS ix_repl_sig(key TEXT PRIMARY KEY, sig TEXT)")
        return c

    def sync_index(self):
        code, man, _ = peer_call(self.peer, "GET", "/api/repl/index/manifest", timeout=15)
        if code != 200:
            raise PeerDown("index manifest %s" % code)
        c = self._index_conn()
        try:
            have = {r["key"]: r["sig"] for r in c.execute("SELECT key,sig FROM ix_repl_sig")}
            for d in man["drives"]:
                if have.get(d["key"]) == d["sig"]:
                    self._merge_stamps(c, d["key"], d.get("drive") or {})        # files unchanged, but a remove / restore made on the primary still travels
                    continue
                self._pull_drive(c, d)
        finally:
            c.close()

    @staticmethod
    def _merge_stamps(c, key, dr):
        """Remove / restore stamps: the larger (newer) of the two sides wins, same rule as the dual-active merge, so a removal made on either Mac is never undone by the copy."""
        ra, rs = dr.get("removed_at"), dr.get("restored_at")
        if not ra and not rs:
            return
        c.execute("UPDATE ix_drive SET removed_at = CASE WHEN ?1 IS NOT NULL AND (removed_at IS NULL OR ?1 > removed_at) THEN ?1 ELSE removed_at END, "
                  "restored_at = CASE WHEN ?2 IS NOT NULL AND (restored_at IS NULL OR ?2 > restored_at) THEN ?2 ELSE restored_at END WHERE key=?3", (ra, rs, key))

    def _pull_drive(self, c, d, page=20000):
        key, sig, rows, snaps, off = d["key"], d["sig"], [], None, 0
        while True:
            code, j, _ = peer_call(self.peer, "GET", "/api/repl/index/drive?key=%s&offset=%d&limit=%d&sig=%s" % (urllib.parse.quote(key), off, page, urllib.parse.quote(sig)), timeout=60)
            if code != 200:
                raise PeerDown("index drive %s" % code)
            if j.get("changed"):
                self.last_index_sig = None; return               # the primary re-indexed meanwhile: try again next cycle
            rows += j["rows"]
            if j.get("snaps") is not None:
                snaps = j["snaps"]
            off += len(j["rows"])
            if off >= j["total"] or not j["rows"]:
                break
        dr = d["drive"]
        c.execute("BEGIN")
        try:
            c.execute("INSERT INTO ix_drive(key,name,serial,uuid,capacity,kind,last_seen,attached,mount) VALUES(?,?,?,?,?,?,?,0,NULL) ON CONFLICT(key) DO UPDATE SET "
                      "name=excluded.name, serial=excluded.serial, uuid=excluded.uuid, capacity=excluded.capacity, kind=excluded.kind, last_seen=excluded.last_seen, attached=0, mount=NULL",
                      (key, dr["name"], dr["serial"], dr["uuid"], dr["capacity"], dr["kind"], dr["last_seen"]))
            self._merge_stamps(c, key, dr)
            c.execute("INSERT INTO ix_fts(ix_fts, rowid, name, path) SELECT 'delete', id, name, path FROM ix_cur WHERE drive_key=?", (key,))
            c.execute("DELETE FROM ix_cur WHERE drive_key=?", (key,))
            c.executemany("INSERT INTO ix_cur(drive_key,path,name,size,mtime) VALUES(?,?,?,?,?)", [(key, r[0], r[1], r[2], r[3]) for r in rows])
            c.execute("INSERT INTO ix_fts(rowid,name,path) SELECT id,name,path FROM ix_cur WHERE drive_key=?", (key,))
            if snaps is not None:
                c.execute("DELETE FROM ix_snap WHERE drive_key=?", (key,))
                for s in snaps:
                    cl = [k for k in ("id", "drive_key", "started", "finished", "state", "files", "bytes", "complete", "added", "removed", "changed", "moved", "renamed", "note") if k in s]
                    c.execute("INSERT INTO ix_snap(%s) VALUES(%s)" % (",".join(cl), ",".join("?" * len(cl))), [s[k] for k in cl])
            c.execute("INSERT INTO ix_repl_sig(key,sig) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET sig=excluded.sig", (key, sig))
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise

    # ---- audit log ------------------------------------------------------------------------------------------------
    def _audit_local(self):
        return os.path.join(config.DATA, "logs", "primary-audit.jsonl")

    def _audit_behind(self, ps):
        try:
            have = os.path.getsize(self._audit_local())
        except OSError:
            have = 0
        return (ps.get("audit_size") or 0) > have

    def sync_audit(self, ps):
        p = self._audit_local()
        for _ in range(20):
            try:
                have = os.path.getsize(p)
            except OSError:
                have = 0
            if (ps.get("audit_size") or 0) <= have:
                return
            code, b, h = peer_call(self.peer, "GET", "/api/repl/audit?offset=%d" % have, timeout=20, raw=True)
            if code != 200 or not b:
                return
            config.makedirs(os.path.dirname(p))
            with open(p, "ab") as f:
                f.write(b); f.flush(); os.fsync(f.fileno())
            ps = dict(ps, audit_size=int(h.get("X-Total", 0)))

    # ---- what the page shows --------------------------------------------------------------------------------------
    def info(self):
        s = dict(self.st)
        now = time.time()
        last_sync = meta_get("last_sync")
        applied = int(meta_get("applied_seq", 0) or 0)
        pseq = s.get("primary_seq")
        behind = max(0, (pseq or 0) - applied) if pseq is not None else None
        age = int(now - s["synced_at"]) if s.get("synced_at") else None
        st = s["state"]
        if st == "up_to_date":
            text = "Linked, standby up to date (%s)" % ("%d s" % age if age is not None else "just now")
        elif st in ("behind", "syncing"):
            text = "Linked, standby behind by %d change%s%s" % (behind or 0, "" if behind == 1 else "s", " (syncing)" if st == "syncing" else "")
        elif st == "offline":
            since = time.strftime("%H:%M", time.localtime(s["first_fail"])) if s.get("first_fail") else "start"
            text = "Standby offline since %s (last synced %s)" % (since, (last_sync or "never").replace("T", " "))
        elif st == "version":
            text = "Primary at a different version: nothing applied. " + s["detail"]
        elif st == "volume":
            text = "Data volume not available: " + s["detail"]
        elif st == "reseed":
            text = "Primary database changed: re-seed needed"
        elif st == "primary_gone":
            text = "Primary is not primary any more: " + s["detail"]
        elif st == "stale_primary":
            text = "Primary has a lower epoch: ignored"
        elif st == "error":
            text = "Replication error: " + s["detail"]
        else:
            text = "Starting"
        return {"role": "standby", "state": st, "text": text, "behind": behind, "applied_seq": applied, "primary_seq": pseq, "last_sync": last_sync,
                "age_s": age, "files_pending": s.get("files_pending"), "primary": s.get("primary"), "peer": self.peer, "epoch": role.get().get("epoch"),
                "schema_diff": s.get("schema_diff", False), "node": role.node_id(), "index_sig": self.last_index_sig}


REPLICATOR = None


# ======================================================================================================================
# the page's link state, both roles
# ======================================================================================================================
def link_info(hub=None):
    r = role.get()
    base = {"role": r["role"], "epoch": r.get("epoch"), "node": role.node_id(), "peer": r.get("peer") or config.PEER}
    if r["role"] == "node":                                  # dual-active (dit/dual.py): there is no primary / standby here, so say what the REAL link says (never "No role set ... read-only")
        try:
            from . import dual
            real = dual.link_info(hub) or {}
        except Exception:
            real = {}
        return {**base, **real, "role": "node", "text": real.get("text") or "Dual-active: both Macs can offload. The link status is on /api/node/link."}
    if r["role"] == "standby" and REPLICATOR is not None:
        return {**base, **REPLICATOR.info()}
    if r["role"] == "primary":
        p = PULL
        behind = None
        try:
            if _has_chg():
                behind = max(0, db.one("SELECT COALESCE(MAX(seq),0) m FROM repl_chg")["m"] - (p["after"] or 0)) if p["at"] else None
        except Exception:
            pass
        if not p["at"]:
            text = "Primary. No standby has connected since this server started"
        else:
            age = int(time.time() - p["at"])
            text = ("Primary. Standby linked%s (%d s)" % (", up to date" if behind == 0 else ", behind by %d changes" % (behind or 0), age)) if age < 90 else \
                   "Primary. Standby not seen since %s" % time.strftime("%H:%M", time.localtime(p["at"]))
        return {**base, "text": text, "behind": behind, "standby_last_seen": p["at"], "standby_node": p["node"], "fence_pending": r.get("fence_pending")}
    if r["role"] == "fenced":
        fb = r.get("fenced_by") or {}
        return {**base, "text": "FENCED: the other machine holds epoch %s (%s). No new offload starts here." % (fb.get("epoch"), fb.get("reason")), "fenced_by": fb}
    return {**base, "text": "No role set on this machine: read-only. Nothing is offloaded until the install sets primary or standby."}


# ======================================================================================================================
# promotion, fencing, hand-over
# ======================================================================================================================
def promote_plan():
    r = role.get()
    if r["role"] != "standby":
        return {"allowed": False, "why": "this machine is %s, not a standby" % r["role"]}
    applied = int(meta_get("applied_seq", 0) or 0)
    try:
        ps = peer_status(r.get("peer") or config.PEER, timeout=3.0)
    except PeerDown as e:
        return {"allowed": True, "mode": "lost", "needs_attest": True, "peer": "unreachable", "applied_seq": applied, "behind": None,
                "text": "The other Mac cannot be reached. Promote only if it is switched off or lost: while they cannot talk, nothing can stop it also offloading.",
                "button": "Promote to primary (other Mac is lost)"}
    behind = max(0, (ps.get("seq_max") or 0) - applied)
    if ps.get("role") == "primary":
        return {"allowed": True, "mode": "take_over", "needs_attest": False, "peer": "primary", "peer_epoch": ps.get("epoch"), "applied_seq": applied, "behind": behind, "running": ps.get("running"),
                "text": "The other Mac is up and is the primary. It will be asked to step down first (it refuses while a copy is running); only then is this machine promoted.",
                "button": "Take over from the other Mac"}
    return {"allowed": True, "mode": "handed_over", "needs_attest": False, "peer": ps.get("role"), "peer_epoch": ps.get("epoch"), "applied_seq": applied, "behind": behind,
            "text": "The other Mac is %s and cannot offload. This machine can be promoted." % ps.get("role"), "button": "Promote to primary"}


def promote(attest_lost=False, take_over=False, restart=None):
    """The one owner action. Raises Refused with the reason when the old primary could still be primary."""
    plan = promote_plan()
    if not plan.get("allowed"):
        raise Refused(plan["why"])
    r = role.get()
    peer = r.get("peer") or config.PEER
    peer_epoch = plan.get("peer_epoch") or 0
    if plan["mode"] == "lost" and not attest_lost:
        raise Refused("the other Mac cannot be reached: confirm that it is switched off or lost")
    if plan["mode"] == "take_over":
        if not take_over:
            raise Refused("the other Mac is up and primary: use 'Take over' so it steps down first")
        try:
            code, j, _ = peer_call(peer, "POST", "/api/repl/stepdown", {"epoch": max(r.get("epoch", 0), peer_epoch) + 1, "node": role.node_id(), "url": self_url()}, timeout=8)
        except PeerDown as e:
            raise Refused("the other Mac stopped answering while stepping down: %s. Nothing changed." % e)
        if code != 200:
            raise Refused("the other Mac did not step down: %s" % (j.get("error") if isinstance(j, dict) else code))
    new_epoch = max(r.get("epoch", 0), r.get("known_epoch") or 0, peer_epoch) + 1
    applied = int(meta_get("applied_seq", 0) or 0)
    ap = REPLICATOR.active_project_id if REPLICATOR else None
    if REPLICATOR:
        REPLICATOR.stop.set()
    role.promote(new_epoch, applied, plan["mode"], plan["mode"] == "lost")
    if ap:
        db.set_setting("active_project_id", ap)
    meta_set("promoting_from_applied_seq", applied)
    if restart:
        restart()
    return {"ok": True, "epoch": new_epoch, "mode": plan["mode"], "applied_seq": applied, "restarting": True}


def stepdown(epoch, node, url, hub):
    """Primary side of a take-over: refuse while a copy is running, else fence ourselves at the requested epoch."""
    r = role.get()
    if r["role"] != "primary":
        return {"ok": True, "role": r["role"]}
    if hub is not None and (hub.copying() if callable(getattr(hub, "copying", None)) else getattr(hub, "running", None)):
        raise Refused("a copy is running here; wait for it to finish")        # a job that is only finishing thumbnails and reports (already verified and safe) does not block it
    role.update(role="fenced", fenced_by={"epoch": epoch, "node": node, "url": url, "reason": "handed over", "at": role.now()}, was_epoch=r["epoch"])
    role.audit("stepdown", to=node, epoch=epoch)
    return {"ok": True, "role": "fenced"}


def self_url():
    u = os.environ.get("DIT_SELF_URL")
    if u:
        return u
    return None


class FenceNotifier(threading.Thread):
    """After a promotion: keep telling the old primary until it acknowledges. Own thread, own timeouts."""
    def __init__(self, interval=None):
        interval = interval or float(os.environ.get("DIT_FENCE_EVERY", "30"))
        super().__init__(daemon=True, name="dit-fence")
        self.stop = threading.Event()
        self.interval = interval

    def run(self):
        while not self.stop.wait(1.0):
            try:
                r = role.get()
                fp = r.get("fence_pending")
                if r["role"] != "primary" or not fp:
                    return
                peer = r.get("peer") or config.PEER
                code, j, _ = peer_call(peer, "POST", "/api/repl/fence", {"epoch": r["epoch"], "node": role.node_id(), "url": self_url(), "reason": "promoted"}, timeout=5)
                if code == 200:
                    role.fence_acked(); return
            except PeerDown:
                pass
            except Exception:
                log.exception("fence notifier")
            if self.stop.wait(self.interval):
                return


class PeerWatch(threading.Thread):
    """Primary side, own thread: if the peer proves a higher epoch (or the same one, as primary), fence ourselves. If the peer is a
    primary with a LOWER epoch, tell it. Never in the offload path; a failure is silence."""
    def __init__(self, interval=None):
        interval = interval or float(os.environ.get("DIT_PEERWATCH_EVERY", "60"))
        super().__init__(daemon=True, name="dit-peerwatch")
        self.stop = threading.Event()
        self.interval = interval

    def run(self):
        while not self.stop.wait(self.interval):
            self.once()

    def once(self, timeout=3.0):
        try:
            r = role.get()
            peer = r.get("peer") or config.PEER
            if r["role"] != "primary" or not peer or not role.token():
                return
            ps = peer_status(peer, timeout=timeout)
            if ps.get("role") != "primary":
                return
            if ps["epoch"] > r["epoch"]:
                role.fence(ps["epoch"], ps.get("node"), peer, "peer-higher-epoch")
            elif ps["epoch"] == r["epoch"]:
                role.fence(ps["epoch"], ps.get("node"), peer, "conflict")
            else:
                peer_call(peer, "POST", "/api/repl/fence", {"epoch": r["epoch"], "node": role.node_id(), "url": self_url(), "reason": "peer-lower-epoch"}, timeout=4)
        except PeerDown:
            return
        except Exception:
            log.exception("peer watch")


def on_promoted_boot():
    """First boot as primary after a promotion: copies that were in flight on the lost primary cannot be resumed here (no card)."""
    n = db.run("UPDATE job SET state='attention', reason='interrupted when the primary was lost: this machine never held the card; offload the card again' "
               "WHERE state IN ('running','queued','paused','waiting')")
    db.run("UPDATE alert SET tg_state='skipped' WHERE tg_state IN ('replica','pending')")
    audit.log("promoted_boot", note="in-flight jobs marked attention; replicated alerts skipped")


def archive_database(tag):
    """Rename (never delete) the SQLite files and the index so a fresh standby can start. Returns the new names."""
    out = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    paths = [config.db_path() + x for x in ("", "-wal", "-shm")] + [os.path.join(config.DATA, "index", "index.db" + x) for x in ("", "-wal", "-shm")]
    for p in paths:
        if os.path.exists(p):
            n = "%s.%s-%s" % (p, tag, stamp)
            os.rename(p, n); out.append(n)
    return out
