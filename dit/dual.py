"""Dual-active: two Macs, both offload, both work offline, rows are synced whenever a link exists. Spec: the maintainer's design notes

The rule: every write adds a row, sync is the union. What can change an existing row:
  * a newer version of a SHARED row (project, day, camera, roster, drive, drive assignment): last write wins on the whole row
    (updated_at in UTC + slot tie-break). The version that loses is appended to the local `row_hist` table.
  * a delete: two stamps (deleted_at / restored_at) on a project or report row, merged as the maximum of each. Never a physical delete.
Everything else is authored by ONE Mac (its slot is in the id) and the other Mac only copies it.

Replication unit = the row itself. No second representation. A Mac serves only rows it authored (reseed and changes() both filter), so a row
can never travel back to its author. Applying uses upsert on the primary key only (never INSERT OR REPLACE: a REPLACE deletes other rows).
"""
from __future__ import annotations
import hashlib, json, logging, os, re, sqlite3, threading, time, urllib.error, urllib.parse, urllib.request
from . import config, db, node, role, audit, group, VERSION

log = logging.getLogger("dit.dual")

PROTOCOL = 5                                   # bump when the wire format or the replicated column set changes meaning (5, the release line: project_tree + folder_tpl (folders), collection (clips), copy_erased + project_delivery (format); the live Macs run 4, so an older Mac pauses sync cleanly)
SEP = "\x1f"
SKEW_LIMIT_S = 300                             # a peer row stamped more than this after the peer's own clock is quarantined
BATCH = 400
CHUNK = 1024 * 1024
SYNC_EVERY = float(os.environ.get("DIT_SYNC_EVERY", "30"))
POLL_EVERY = float(os.environ.get("DIT_POLL_EVERY", "8"))
IDLE_AFTER = 5                                # this many quiet ticks in a row ...
IDLE_POLL_EVERY = float(os.environ.get("DIT_IDLE_POLL_EVERY", "30"))   # ... on battery: look every 30 s instead of 8


def _on_battery():
    try:
        from . import power
        r = power.read()
        return bool(r["has_battery"] and not r["ac"] and not r["charging"])
    except Exception:
        return False

# table -> primary key columns
SHARED = {"project": ["id"], "shoot_day": ["id"], "camera": ["id"], "camera_lens": ["camera_id", "gear_uid"], "card": ["id"],
          "drive": ["id"], "drive_assign": ["project_id", "role"], "drive_choice": ["drive_key"]}      # drive_choice: the role of every drive (card / backup / ignore / off limits) is his and is the same on both Macs (2026-11-10)
OWNED = {"job": ["id"], "job_dest": ["job_id", "role"], "job_file": ["job_id", "rel"], "job_file_dest": ["job_id", "rel", "role"],
         "clip": ["job_id", "rel"], "report": ["id"], "alert": ["id"], "event": ["id"], "av_sync": ["id"], "card_clearance": ["id"], "gap_note": ["id"], "copy_erased": ["id"], "project_delivery": ["id"], "track_name": ["id"], "collection": ["id"], "project_tree": ["id"], "folder_tpl": ["id"]}
PK = {**SHARED, **OWNED}
OWNER_COL = {"job": "id", "job_dest": "job_id", "job_file": "job_id", "job_file_dest": "job_id", "clip": "job_id", "report": "id", "alert": "id", "event": "id", "av_sync": "id", "card_clearance": "id", "gap_note": "id", "copy_erased": "id", "project_delivery": "id", "track_name": "id", "collection": "id", "project_tree": "id", "folder_tpl": "id"}
CLS = {**{t: 0 for t in SHARED}, "job": 1, "report": 1, "alert": 1, "event": 1, "av_sync": 1, "card_clearance": 1, "gap_note": 1, "copy_erased": 1, "project_delivery": 1, "track_name": 1, "collection": 1, "project_tree": 1, "folder_tpl": 1, "job_dest": 2, "job_file": 2, "job_file_dest": 2, "clip": 2}
ID_TABLES = ("project", "shoot_day", "camera", "card", "drive", "job", "report", "alert", "event", "av_sync", "card_clearance", "gap_note", "copy_erased", "project_delivery", "track_name", "collection", "project_tree", "folder_tpl")
APPEND_ONLY = ("card_clearance", "gap_note", "copy_erased", "project_delivery")      # applied insert-or-ignore: a row that exists is never rewritten
STAMPED = ("project", "shoot_day", "camera", "camera_lens", "card", "drive", "drive_assign", "drive_choice")
DELETABLE = ("project", "report")
FK_PROJECT = ("shoot_day", "camera", "card", "job", "report", "alert", "drive_assign", "gap_note", "project_delivery", "track_name", "collection", "project_tree")
STAMP_ONLY = ("report", "collection")          # owned rows whose only change after creation is the two delete stamps; the other Mac may stamp them (it sends the row back, stamps are merged)
LIVE = "(deleted_at IS NULL OR (restored_at IS NOT NULL AND restored_at >= deleted_at))"


# ======================================================================================================================
# time: UTC stamps with milliseconds, strictly increasing per row
# ======================================================================================================================
def _fmt_ms(ms):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ms // 1000)) + ".%03dZ" % (ms % 1000)


def _to_ms(s):
    try:
        base, frac = s.rstrip("Z").split(".") if "." in s else (s.rstrip("Z"), "0")
        import calendar
        return calendar.timegm(time.strptime(base, "%Y-%m-%dT%H:%M:%S")) * 1000 + int((frac + "000")[:3])
    except (ValueError, AttributeError):
        return 0


def stamp(old=None):
    """The wall clock, but never lower than the row's current stamp + 1 ms (so an edit made right after seeing the peer's edit is newer
    even when this Mac's clock is a few seconds behind). This is why a hybrid logical clock is not needed."""
    now = int(time.time() * 1000)
    if old and old != "0":
        now = max(now, _to_ms(old) + 1)
    return _fmt_ms(now)


def max_stamp(*vals):
    """The newest of some stamps (None / '0' ignored): a delete or restore must be newer than whatever the other Mac stamped, whatever its clock says."""
    vs = [v for v in vals if v and v != "0"]
    return max(vs, key=_to_ms) if vs else None


def now_utc():
    return _fmt_ms(int(time.time() * 1000))


def register_functions(c, local):
    """SQL functions the triggers use. Per connection; `applying` is per thread = per connection (one connection per thread)."""
    c.create_function("dit_applying", 0, lambda: 1 if getattr(local, "applying", False) else 0)
    c.create_function("dit_slot", 0, lambda: node.slot())
    c.create_function("dit_stamp", 1, lambda old: stamp(old))


# ======================================================================================================================
# schema, migration, triggers
# ======================================================================================================================
EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS node_chg(seq INTEGER PRIMARY KEY AUTOINCREMENT, tbl TEXT NOT NULL, pk TEXT NOT NULL, cls INTEGER NOT NULL, UNIQUE(tbl,pk));
CREATE INDEX IF NOT EXISTS ix_node_chg ON node_chg(cls,seq);
CREATE TABLE IF NOT EXISTS node_meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS row_hist(id INTEGER PRIMARY KEY AUTOINCREMENT, tbl TEXT NOT NULL, pk TEXT NOT NULL, updated_at TEXT, wslot INTEGER, row TEXT NOT NULL, at TEXT);
CREATE INDEX IF NOT EXISTS ix_row_hist ON row_hist(tbl,pk);
CREATE TABLE IF NOT EXISTS quarantine(tbl TEXT NOT NULL, pk TEXT NOT NULL, peer_slot INTEGER NOT NULL, updated_at TEXT, row TEXT NOT NULL, since TEXT, PRIMARY KEY(tbl,pk));
CREATE TABLE IF NOT EXISTS alias(tbl TEXT NOT NULL, alias_id INTEGER NOT NULL, canon_id INTEGER NOT NULL, PRIMARY KEY(tbl,alias_id));
CREATE TABLE IF NOT EXISTS trash_moves(report_id INTEGER PRIMARY KEY, orig TEXT NOT NULL, trash TEXT NOT NULL, at TEXT);
"""
NEW_COLS = {
    **{t: [("updated_at", "TEXT"), ("wslot", "INTEGER")] for t in STAMPED},
    "project": [("updated_at", "TEXT"), ("wslot", "INTEGER"), ("deleted_at", "TEXT"), ("restored_at", "TEXT"), ("deleted_by", "INTEGER")],
    "report": [("deleted_at", "TEXT"), ("restored_at", "TEXT"), ("deleted_by", "INTEGER"), ("ckey", "TEXT"), ("rslot", "INTEGER NOT NULL DEFAULT 0")],
}


def meta_get(k, default=None):
    r = db.one("SELECT v FROM node_meta WHERE k=?", (k,))
    return r["v"] if r else default


def meta_set(k, v):
    db.run("INSERT INTO node_meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, None if v is None else str(v)))


def _cols(c, t):
    return [r[1] for r in c.execute("PRAGMA table_info(%s)" % t).fetchall()]


def _rebuild(c, t, fix):
    """Rebuild table t from its own DDL after `fix(sql)` (drop a UNIQUE, widen a CHECK). New name first, copy, drop, rename: renaming the
    OLD table would make SQLite rewrite other tables' REFERENCES clauses."""
    sql = c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0]
    new = fix(sql)
    if new == sql:
        return False
    new = re.sub(r"CREATE TABLE\s+(IF NOT EXISTS\s+)?%s\s*\(" % t, "CREATE TABLE %s_new(" % t, new, count=1)
    cols = _cols(c, t)
    c.execute("DROP TABLE IF EXISTS %s_new" % t)
    c.execute(new)
    common = [x for x in cols if x in _cols(c, t + "_new")]
    c.execute("INSERT INTO %s_new(%s) SELECT %s FROM %s" % (t, ",".join(common), ",".join(common), t))
    c.execute("DROP TABLE %s" % t)
    c.execute("ALTER TABLE %s_new RENAME TO %s" % (t, t))
    return True


def _unique_off(sql):
    sql = re.sub(r",\s*UNIQUE\s*\([^)]*\)", "", sql)
    return sql.replace("name TEXT UNIQUE NOT NULL", "name TEXT NOT NULL")


def _pkexpr(prefix, cols):
    return (" || char(31) || ").join("CAST(%s.%s AS TEXT)" % (prefix, c) for c in cols)


def backup_to(path):
    """A consistent copy of the live database (VACUUM INTO). Never a raw copy of a WAL database."""
    if os.path.exists(path):
        raise FileExistsError(path)
    c = db.conn()
    with db._wlock:
        c.execute("VACUUM INTO ?", (path,))
    return path


def migrate(backup_dir=None):
    """Idempotent: extra tables, new columns, rebuilds without the natural-key UNIQUEs, backfill of legacy rows, triggers, authored-only log.
    Returns a dict of what it did. With backup_dir and a non-empty database a VACUUM INTO copy is taken first."""
    done = {"rebuilt": [], "backup": None}
    c = db.conn()
    first = not db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='node_meta'") or not meta_get("db_id")
    if backup_dir and first and db.one("SELECT COUNT(*) n FROM project")["n"]:          # only at the FIRST migration, not at every boot
        os.makedirs(backup_dir, exist_ok=True)
        done["backup"] = backup_to(os.path.join(backup_dir, "dit.db.pre-dual-%s" % time.strftime("%Y%m%d-%H%M%S")))
    with db._wlock:
        c.executescript(EXTRA_SCHEMA)
        c.execute("BEGIN IMMEDIATE")
        try:
            for t, cols in NEW_COLS.items():
                have = set(_cols(c, t))
                for name, ddl in cols:
                    if name not in have:
                        c.execute("ALTER TABLE %s ADD COLUMN %s %s" % (t, name, ddl))
            for t, fix in (("project", _unique_off), ("shoot_day", _unique_off), ("camera", _unique_off), ("report", _unique_off),
                           ("drive_assign", lambda s: s.replace("CHECK(role IN ('A','B'))", "CHECK(role IN ('A','B','D'))"))):
                if _rebuild(c, t, fix):
                    done["rebuilt"].append(t)
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_report_key ON report(level,ref,rslot,rev,fmt)")
            # legacy rows: stamp '0' (any real edit wins), author = the slot in the id (deterministic on both Macs, nothing to ship)
            for t in ("project", "shoot_day", "camera", "card", "drive"):
                c.execute("UPDATE %s SET updated_at='0', wslot=(id>>40) WHERE updated_at IS NULL" % t)
            c.execute("UPDATE camera_lens SET updated_at='0', wslot=(camera_id>>40) WHERE updated_at IS NULL")
            c.execute("UPDATE drive_assign SET updated_at='0', wslot=(project_id>>40) WHERE updated_at IS NULL")
            c.execute("UPDATE drive_choice SET updated_at='0', wslot=0 WHERE updated_at IS NULL")          # roles that existed before: any real edit wins, on either Mac
            c.execute("UPDATE report SET rslot=(id>>40) WHERE rslot=0 AND id>>40>0")
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
    install_triggers()
    db.ensure_id_hwm()                                   # a table rebuild above drops its triggers: put the id high-water marks back
    if not meta_get("db_id"):
        reseed()
    return done


def install_triggers():
    c = db.conn()
    with db._wlock:
        c.executescript(EXTRA_SCHEMA)
        for (n,) in c.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND (name LIKE 'dual\\_%' ESCAPE '\\' OR name LIKE 'repl\\_%' ESCAPE '\\')").fetchall():
            c.execute("DROP TRIGGER IF EXISTS %s" % n)
        for t, pk in PK.items():
            for suf, ev in (("i", "INSERT"), ("u", "UPDATE")):
                pe = _pkexpr("NEW", pk)
                c.execute("CREATE TRIGGER dual_c%s_%s AFTER %s ON %s WHEN dit_applying()=0 BEGIN DELETE FROM node_chg WHERE tbl='%s' AND pk=%s; "
                          "INSERT INTO node_chg(tbl,pk,cls) VALUES('%s',%s,%d); END" % (suf, t, ev, t, t, pe, t, pe, CLS[t]))
        for t in ID_TABLES:
            c.execute("CREATE TRIGGER dual_as_%s BEFORE INSERT ON %s WHEN dit_applying()=0 AND dit_slot()>=0 AND (NEW.id IS NULL OR (NEW.id>>40) != dit_slot()) "
                      "BEGIN SELECT RAISE(ABORT,'id outside this Mac slot'); END" % (t, t))
        for t in STAMPED:
            cols = _cols(c, t)
            jo = ",".join("'%s',OLD.%s" % (x, x) for x in cols)
            pe = _pkexpr("OLD", PK[t])
            c.execute("CREATE TRIGGER dual_si_%s AFTER INSERT ON %s WHEN dit_applying()=0 AND NEW.updated_at IS NULL BEGIN "
                      "UPDATE %s SET updated_at=dit_stamp(NULL), wslot=dit_slot() WHERE rowid=NEW.rowid; END" % (t, t, t))
            c.execute("CREATE TRIGGER dual_sh_%s BEFORE UPDATE ON %s WHEN dit_applying()=0 AND NEW.updated_at IS OLD.updated_at BEGIN "
                      "INSERT INTO row_hist(tbl,pk,updated_at,wslot,row,at) VALUES('%s',%s,OLD.updated_at,OLD.wslot,json_object(%s),strftime('%%Y-%%m-%%dT%%H:%%M:%%SZ','now')); END" % (t, t, t, pe, jo))
            c.execute("CREATE TRIGGER dual_su_%s AFTER UPDATE ON %s WHEN dit_applying()=0 AND NEW.updated_at IS OLD.updated_at BEGIN "
                      "UPDATE %s SET updated_at=dit_stamp(OLD.updated_at), wslot=dit_slot() WHERE rowid=NEW.rowid; END" % (t, t, t))
        # a report is immutable; only its delete stamps change, and those must reach the author
        c.execute("CREATE TRIGGER dual_dr AFTER UPDATE OF deleted_at, restored_at ON report WHEN dit_applying()=0 BEGIN "
                  "UPDATE report SET deleted_by=dit_slot() WHERE id=NEW.id; END")
        c.execute("CREATE TRIGGER dual_dc AFTER UPDATE OF deleted_at, restored_at ON collection WHEN dit_applying()=0 BEGIN "
                  "UPDATE collection SET deleted_by=dit_slot() WHERE id=NEW.id; END")


def authored_sql(t, slot):
    if t == "report":
        return "(rslot=%d OR deleted_by=%d)" % (slot, slot)
    if t == "collection":
        return "((id>>40)=%d OR deleted_by=%d)" % (slot, slot)
    if t in OWNED:
        return "(%s>>40)=%d" % (OWNER_COL[t], slot)
    return "wslot=%d" % slot


def reseed():
    """New lineage: the log is emptied and refilled with the rows THIS Mac authored, nothing else (the peer's rows are never re-shipped)."""
    s = node.slot()
    c = db.conn()
    with db._wlock:
        c.execute("BEGIN IMMEDIATE")
        try:
            c.execute("DELETE FROM node_chg")
            for t, pk in PK.items():
                c.execute("INSERT OR IGNORE INTO node_chg(tbl,pk,cls) SELECT '%s', %s, %d FROM %s WHERE %s" % (t, _pkexpr(t, pk), CLS[t], t, authored_sql(t, s)))
            c.execute("INSERT INTO node_meta(k,v) VALUES('db_id',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (os.urandom(8).hex(),))
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise


def schema_sig():
    import hashlib
    c = db.conn()
    h = hashlib.sha256()
    for t in sorted(PK):
        h.update(t.encode())
        for r in sorted(c.execute("PRAGMA table_info(%s)" % t).fetchall(), key=lambda r: r[1]):      # by NAME: rows travel as dicts and apply with named columns, so only the set of (name, type) matters; a fresh database and one upgraded in place order added columns differently
            h.update(("%s:%s;" % (r[1], r[2])).encode())
    return h.hexdigest()[:12]


# ======================================================================================================================
# serving (the side the other Mac asks). Read-only connections, 2 s busy timeout, two-request semaphore: nothing here waits on the peer.
# ======================================================================================================================
def _ro():
    from . import repl
    return repl._ro_conn(db._path), repl


def _live_block():
    """The running jobs of THIS Mac in compact form, so the other Mac's page can show them read-only (never raises)."""
    try:
        from . import live
        return live.compact(live.HUB) if live.HUB is not None else []
    except Exception:
        return []


def status():
    c, repl = _ro()
    try:
        seq = {int(r[0]): r[1] for r in c.execute("SELECT cls, MAX(seq) FROM node_chg GROUP BY cls").fetchall()}
        dbid = (c.execute("SELECT v FROM node_meta WHERE k='db_id'").fetchone() or [None])[0]
    finally:
        c.close()
    aud = os.path.join(config.DATA, "logs", "audit.jsonl")
    n = node.get()
    return {"group_epoch": group.epoch() if group.enabled() else None, "mode": "node", "protocol": PROTOCOL, "schema": schema_sig(), "version": VERSION, "slot": n.get("slot"), "uuid": n.get("uuid"),
            "computer_name": node.computer_name(), "display_name": node.display_name(), "name_at": n.get("name_at"),      # additive: an older Mac sends none of these and is shown by its stored node name
            "name": n.get("name"), "hwid": n.get("hwid"), "now": now_utc(), "seq": seq, "db_id": dbid, "recovering": bool(n.get("recovering")),
            "audit_size": os.path.getsize(aud) if os.path.exists(aud) else 0, "running": 0, "live": _live_block()}


def _item(c, t, pk, op_row):
    d = dict(op_row)
    if t == "report":
        d["_rel"] = _rel_under(d.get("path"), "reports"); d["path"] = None
    elif t == "clip":
        d["_rel"] = _rel_under(d.get("thumb"), "thumbs"); d["thumb"] = None
    return d


def _rel_under(path, sub):
    from . import repl
    return repl._rel_under(path, sub)


def _authored(t, row, s):
    if t == "report":
        return row.get("rslot") == s or row.get("deleted_by") == s
    if t == "collection":
        return node.slot_of(row["id"]) == s or row.get("deleted_by") == s
    if t in OWNED:
        return node.slot_of(row[OWNER_COL[t]]) == s
    return row.get("wslot") == s


def changes(cls, after, limit=BATCH):
    from . import repl
    s = node.slot()

    def go():
        c = repl._ro_conn(db._path)
        try:
            c.execute("BEGIN")
            seq_max = c.execute("SELECT COALESCE(MAX(seq),0) FROM node_chg WHERE cls=?", (cls,)).fetchone()[0]
            m = c.execute("SELECT v FROM node_meta WHERE k='db_id'").fetchone()
            rows = c.execute("SELECT seq,tbl,pk FROM node_chg WHERE cls=? AND seq>? ORDER BY seq LIMIT ?", (cls, after, limit + 1)).fetchall()
            more = len(rows) > limit
            rows = rows[:limit]
            items = []
            for seq, t, pk in rows:
                cols = PK.get(t)
                if cols is None:
                    continue
                r = c.execute("SELECT * FROM %s WHERE %s" % (t, " AND ".join("%s=?" % k for k in cols)), pk.split(SEP)).fetchone()
                if r is None or not _authored(t, dict(r), s):          # second guard: never ship a row this Mac did not author
                    continue
                items.append({"seq": seq, "tbl": t, "pk": pk, "row": _item(c, t, pk, r)})
            upto = rows[-1][0] if (rows and more) else (seq_max if not more else after)
            return {"db_id": m[0] if m else None, "cls": cls, "seq_max": seq_max, "upto": upto, "more": more, "items": items}
        finally:
            c.close()
    return repl.serve_guard(go)


RECOVERY_ORDER = ["project", "shoot_day", "camera", "camera_lens", "card", "drive", "drive_assign", "drive_choice", "job", "report", "alert", "event", "job_dest", "job_file", "job_file_dest", "clip", "av_sync", "card_clearance", "gap_note", "copy_erased", "project_delivery", "track_name", "collection", "project_tree", "folder_tpl"]


def recovery_rows(t, after_rowid, slot, limit=BATCH):
    """Rows authored by `slot` in table t, by rowid. For a Mac that was wiped and asks for its own history back."""
    from . import repl
    if t not in PK:
        raise ValueError("unknown table")

    def go():
        c = repl._ro_conn(db._path)
        try:
            rs = c.execute("SELECT rowid AS _rid, * FROM %s WHERE rowid>? AND %s ORDER BY rowid LIMIT ?" % (t, authored_sql(t, int(slot))), (after_rowid, limit + 1)).fetchall()
            more = len(rs) > limit
            rs = rs[:limit]
            items = []
            for r in rs:
                d = dict(r); rid = d.pop("_rid")
                items.append({"rid": rid, "tbl": t, "row": _item(c, t, None, d)})
            return {"tbl": t, "more": more, "items": items, "upto": rs[-1]["_rid"] if rs else after_rowid}
        finally:
            c.close()
    return repl.serve_guard(go)


_shacache = {}


def file_meta(rel):
    from . import repl
    p = _safe_file(rel)

    def go():
        st = os.stat(p)
        k = (p, st.st_size, st.st_mtime_ns)
        if k not in _shacache:
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for b in iter(lambda: f.read(CHUNK), b""):
                    h.update(b)
            _shacache.clear(); _shacache[k] = h.hexdigest()
        return {"size": st.st_size, "sha256": _shacache[k]}
    return repl.serve_guard(go)


MAX_REPL_FILE = int(os.environ.get("DIT_MAX_REPL_FILE", str(512 * 1024 * 1024)))          # ceiling for one report / thumbnail a peer may send


def _safe_dest(rel):
    """Where a peer-named file may be written: only DATA/reports/... or DATA/thumbs/..., resolved, no symlink on the way. -> the real path, or ValueError.
    Receive-side twin of _safe_file: a paired Mac names the file, so nothing it sends may reach outside those two folders."""
    if not isinstance(rel, str) or not rel or "\x00" in rel or os.path.isabs(rel) or rel.startswith(("/", "\\")):
        raise ValueError("not a replicable file")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts) or len(parts) < 2 or parts[0] not in ("reports", "thumbs") or "_deleted" in parts:
        raise ValueError("not a replicable file")
    base = os.path.realpath(config.DATA)
    top = os.path.realpath(os.path.join(base, parts[0]))          # reports/ or thumbs/ may itself be a link to another volume (that is the owner's choice); anything below it may not leave it
    dest = os.path.join(base, *parts)
    real_dir = os.path.realpath(os.path.dirname(dest))
    if real_dir != top and not real_dir.startswith(top + os.sep):
        raise ValueError("not a replicable file")
    final = os.path.join(real_dir, parts[-1])
    if os.path.islink(final) or os.path.islink(final + ".partial"):
        raise ValueError("not a replicable file")
    return final


def _safe_file(rel):
    parts = [p for p in (rel or "").split("/") if p not in ("", ".")]
    if not parts or ".." in parts or parts[0] not in ("reports", "thumbs") or "_deleted" in parts:
        raise ValueError("not a replicable file")
    base = os.path.realpath(config.DATA)
    p = os.path.realpath(os.path.join(base, *parts))
    if not p.startswith(os.path.join(base, parts[0]) + os.sep) or not os.path.isfile(p):
        raise FileNotFoundError(rel)
    return p


def file_range(rel, off, length):
    from . import repl
    p = _safe_file(rel)
    length = max(1, min(int(length), 4 * CHUNK))

    def go():
        with open(p, "rb") as f:
            f.seek(int(off)); b = f.read(length)
        return b, os.path.getsize(p)
    return repl.serve_guard(go)


def audit_chunk(offset, of=None):
    from . import repl
    if of is None or int(of) == node.slot():
        return repl.audit_chunk(offset)
    p = os.path.join(config.DATA, "logs", "audit-peer-%d.jsonl" % int(of))

    def go():
        try:
            with open(p, "rb") as f:
                f.seek(0, 2); size = f.tell()
                if offset > size:
                    return b"", size
                f.seek(offset); b = f.read(512 * 1024)
        except OSError:
            return b"", 0
        k = b.rfind(b"\n")
        return (b[:k + 1] if k >= 0 else b""), size
    return repl.serve_guard(go)


NAME_PFX = "pct:"


def enc_name(name):
    """The node name as an ASCII-only header value (a name with ’ ı ş or an emoji cannot travel raw: http.client raises UnicodeEncodeError)."""
    return NAME_PFX + urllib.parse.quote(name or "", safe="")


def dec_name(v):
    """Inverse of enc_name; a value without the prefix is the old raw form from an older peer and is kept as it is."""
    if v is None:
        return None
    if v.startswith(NAME_PFX):
        try:
            return urllib.parse.unquote(v[len(NAME_PFX):], encoding="utf-8", errors="strict")[:200]
        except UnicodeDecodeError:
            return urllib.parse.unquote(v[len(NAME_PFX):], errors="replace")[:200]
    return v[:200]


_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def clean_name(v, cap=200):
    """A name a peer sent in a status body: only a str is kept (else None), a "pct:" value is decoded the way the header form is, control characters
    are removed, the ends trimmed, and it is capped at `cap` characters. Empty after cleaning -> None."""
    if not isinstance(v, str):
        return None
    if v.startswith(NAME_PFX):
        v = dec_name(v) or ""
    v = _CTRL.sub("", v).strip()[:cap].strip()
    return v or None


def note_peer(slot, uuid_, name):
    """Trust on first use of (slot -> uuid). Returns the verdict for the asker: accepted | slot_reuse | self."""
    name = dec_name(name)
    if slot is None or uuid_ is None:
        return "unknown"
    if int(slot) == node.slot():
        return "self"
    known = meta_get("peer_uuid:%s" % slot)
    if known is None:
        meta_set("peer_uuid:%s" % slot, uuid_); meta_set("peer_name:%s" % slot, name or "")
        return "accepted"
    if known == uuid_:
        return "accepted"
    return "slot_reuse"


def accept_peer(slot, uuid_):
    meta_set("peer_uuid:%s" % slot, uuid_)
    audit.log("peer_slot_accepted", slot=slot)


# ======================================================================================================================
# applying a peer's rows
# ======================================================================================================================
def is_forgotten(t, row, f=None):
    """True for a peer row that belongs to something this Mac was told to forget (dit/cleanslate.py, setting forget_spec): the sync must never bring it back. Matched by IDENTITY, never by a bare id
    (2026-11-10: ids were reused and his real project was refused as a removed one):
      * a project / job row is forgotten only when its id AND its created time equal what was removed;
      * a row that hangs off a project / job (day, camera, card, assignment, report, alert, job_dest, job_file, clip, event, sync link ...) is forgotten only when its parent is NOT here with a
        different created time: a parent present with another identity is a NEW row (accepted); a parent absent is the removed one (refused);
      * a role row of a listed drive only while it is older than the clean slate (the answers given afterwards replicate)."""
    f = f if f is not None else db.get_setting("forget_spec", None)
    if not f:
        return False
    if f.get("v") != 2:
        from . import cleanslate
        cleanslate.migrate_spec()
        f = db.get_setting("forget_spec", None) or {}
    if _family_forgotten(f, t, row):
        return True
    if t == "drive_choice":
        return (row.get("volume_uuid") or "").upper() in {u.upper() for u in f.get("roles") or []} and str(row.get("updated_at") or "") < str(f.get("before") or "")
    return False


def _family_forgotten(f, t, row, jobs_by_project=False):
    """The project / job identities of a forget spec ({id: created}) and everything that hangs off them (see is_forgotten). `jobs_by_project`: a job row is also refused when its project is a
    removed identity (the purge, dit/purge.py: every job of a purged project goes with it)."""
    P = {int(k): v for k, v in (f.get("projects") or {}).items()}
    J = {int(k): v for k, v in (f.get("jobs") or {}).items()}

    def parent_gone(table, pid, old):
        if pid not in old:
            return False
        cur = db.one("SELECT created FROM %s WHERE id=?" % table, (pid,))
        return cur is None or cur["created"] == old[pid]

    if t == "project":
        return row.get("id") in P and row.get("created") == P[row["id"]]
    if t == "job":
        return (row.get("id") in J and row.get("created") == J[row["id"]]) or (jobs_by_project and parent_gone("project", row.get("project_id"), P))
    if t in ("shoot_day", "camera", "card", "drive_assign", "collection", "project_tree", "project_delivery", "gap_note", "track_name", "report"):
        if t == "report" and any(str(row.get("ref") or "").startswith("job%d" % j) for j in J):
            return any(str(row.get("ref") or "").startswith("job%d" % j) and parent_gone("job", j, J) for j in J)
        return parent_gone("project", row.get("project_id"), P)
    if t in ("job_dest", "job_file", "job_file_dest", "clip", "slate_scan", "card_clearance", "copy_erased", "event"):
        return parent_gone("job", row.get("job_id"), J)
    if t == "av_sync":
        return parent_gone("job", row.get("vjob"), J)
    if t == "alert":
        return parent_gone("job", row.get("job_id"), J) or parent_gone("project", row.get("project_id"), P)
    return False


def is_purged(t, row, f=None):
    """True for a peer row that belongs to a project the PURGE removed on this Mac (setting purge_spec, dit/purge.py): by identity, never by a bare id. Besides the project / job family:
    a drive row by id AND first_seen, and any alert created before the purge cut (the old alerts went with it)."""
    f = f if f is not None else db.get_setting("purge_spec", None)
    if not f:
        return False
    if _family_forgotten(f, t, row, jobs_by_project=True):
        return True
    if t == "drive":
        D = {int(k): v for k, v in (f.get("drives") or {}).items()}
        return row.get("id") in D and row.get("first_seen") == D[row["id"]]
    if t == "alert":
        return bool(f.get("alerts_before")) and str(row.get("created") or "") < str(f["alerts_before"])
    return False


class applying:
    """Mark this thread's connection as the sync applier: the log / stamp / history triggers stay silent."""
    def __enter__(self):
        db._local.applying = True

    def __exit__(self, *a):
        db._local.applying = False


def _maxs(a, b):
    xs = [x for x in (a, b) if x]
    return max(xs) if xs else None


def _upsert(c, t, row, cols, exclude=()):
    pk = PK[t]
    cl = [k for k in cols if k in row]
    sets = [k for k in cl if k not in pk and k not in exclude]
    sql = "INSERT INTO %s(%s) VALUES(%s) ON CONFLICT(%s) DO UPDATE SET %s" % (t, ",".join(cl), ",".join("?" * len(cl)), ",".join(pk), ",".join("%s=excluded.%s" % (k, k) for k in sets) or "%s=%s" % (pk[0], pk[0]))
    c.execute(sql, [row[k] for k in cl])


def _insert_ignore(c, t, row, cols):
    """Append-only tables: an existing row is kept as it is. A duplicate delivery with other bytes is logged, never applied."""
    pk = PK[t]
    cl = [k for k in cols if k in row]
    cur = c.execute("SELECT %s FROM %s WHERE %s" % (",".join(cl), t, " AND ".join("%s=?" % k for k in pk)), [row[k] for k in pk]).fetchone()
    if cur is not None:
        if any(cur[i] != row[k] for i, k in enumerate(cl)):
            log.warning("dual_conflict: %s %s already exists with other content; local row kept", t, [row[k] for k in pk])
        return False
    c.execute("INSERT OR IGNORE INTO %s(%s) VALUES(%s)" % (t, ",".join(cl), ",".join("?" * len(cl))), [row[k] for k in cl])
    return True


def _merge_clip_user(c, row):
    """A clip record arrives from its author as a whole row. A slate field typed or edited on THIS Mac must not be lost to it, and a value read from a slate
    (entry "src": "slate") never beats a value a person set, whatever the stamps say; otherwise per field the newer stamp wins (same rule as dit/slate.py)."""
    cur = c.execute("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (row.get("job_id"), row.get("rel"))).fetchone()
    if not cur or not cur[0] or not row.get("meta_json"):
        return
    try:
        a, b = json.loads(cur[0]), json.loads(row["meta_json"])
    except ValueError:
        return
    ua, ub = a.get("user") or {}, b.get("user") or {}
    changed = False
    if ua:
        merged = dict(ub)
        for k, e in ua.items():
            o = merged.get(k)
            if o is None or entry_key(e) > entry_key(o):
                merged[k] = e
        if merged != ub:
            b["user"] = merged
            changed = True
    for k in AGENT_KEYS:                                  # the agent's suggestion / claim / checked mark: the newer stamp wins (a dismissed suggestion stays dismissed)
        ea, eb = a.get(k), b.get(k)
        if ea and (not eb or (ea.get("ts") or "") > (eb.get("ts") or "")):
            b[k] = ea
            changed = True
    if changed:
        row["meta_json"] = json.dumps(b)


AGENT_KEYS = ("slate_suggest", "slate_claim", "slate_agent")


def entry_rank(e):
    """Who set a clip field: 3 a person (typed, or cleared) · 2 the slate reader (src "slate") · 1 an agent's value that a person took back (src "agent-undone") · 0 an agent (src "agent:<name>")."""
    s = (e or {}).get("src")
    if not s:
        return 3
    if s == "slate":
        return 2
    return 1 if s == "agent-undone" else 0


def entry_key(e):
    """Which of two entries for one field wins (the larger key): rank first, then the newer stamp. Two AGENT values: the older stays (the Macs cannot flip-flop between two fills)."""
    r, ts, by = entry_rank(e), (e or {}).get("ts") or "", (e or {}).get("by") or 0
    return (r, -_to_ms(ts), -by) if r == 0 else (r, _to_ms(ts), by)


def _hist(c, t, row, cols):
    pk = SEP.join(str(row[k]) for k in PK[t])
    c.execute("INSERT INTO row_hist(tbl,pk,updated_at,wslot,row,at) VALUES(?,?,?,?,?,?)",
              (t, pk, row.get("updated_at"), row.get("wslot"), json.dumps({k: row.get(k) for k in cols}, default=str), now_utc()))


def _alias_map(c, t):
    return {r[0]: r[1] for r in c.execute("SELECT alias_id,canon_id FROM alias WHERE tbl=?", (t,)).fetchall()}


def _fix_fk(c, t, row):
    """Rows that arrive pointing at a project / day that was merged into another one are stored pointing at the canonical one."""
    pm = _alias_map(c, "project")
    if "project_id" in row and row["project_id"] in pm:
        row["project_id"] = pm[row["project_id"]]
    if t == "project":
        return
    if t == "job" and row.get("day_id") is not None:
        dm = _alias_map(c, "shoot_day")
        if row["day_id"] in dm:
            row["day_id"] = dm[row["day_id"]]


def _peer_dest(rel, cnt):
    """A peer's _rel -> the local path to store, or None (counted refused) when it points outside reports/ and thumbs/."""
    if not rel:
        return None
    try:
        _safe_dest(rel)
        return os.path.join(config.DATA, rel)                  # stored the way every local path is (DATA-relative to the configured DATA); fetch_file re-checks it
    except ValueError:
        cnt["refused"] += 1
        log.warning("refused a peer file path outside reports/ and thumbs/: %r", rel)
        return None


def apply_items(items, peer_slot, peer_now, recovering_rows=False):
    """One transaction. Returns counts. Rules in the module docstring."""
    cnt = {"applied": 0, "older": 0, "quarantined": 0, "refused": 0}
    me = node.slot()
    horizon = _fmt_ms(_to_ms(peer_now) + SKEW_LIMIT_S * 1000) if peer_now else None

    forget_spec = db.get_setting("forget_spec", None) or False          # read once per batch
    purge_spec = db.get_setting("purge_spec", None) or False

    peer_ao = {}                                              # append-only rows (clearances, gap notes) newly applied from the other Mac: one compact audit line per batch (id + digest)

    def f(c):
        colc = {}
        def cols(t):
            if t not in colc:
                colc[t] = _cols(c, t)
            return colc[t]
        touched = False
        for it in items:
            t = it["tbl"]
            if t not in PK:
                cnt["unknown"] = cnt.get("unknown", 0) + 1            # a table this build does not know (a newer peer): counted and shown, never silent (audit L6)
                continue
            row = dict(it["row"])
            if (forget_spec and is_forgotten(t, row, forget_spec)) or (purge_spec and is_purged(t, row, purge_spec)):
                cnt["forgotten"] = cnt.get("forgotten", 0) + 1          # a clean slate / a purge removed it on this Mac: it is never brought back (dit/cleanslate.py, dit/purge.py)
                continue
            lc = cols(t)
            if t == "report":
                rel = row.pop("_rel", None)
                row["path"] = _peer_dest(rel, cnt) or ""
            elif t == "clip":
                rel = row.pop("_rel", None)
                row["thumb"] = _peer_dest(rel, cnt) or None
            elif t == "alert" and row.get("tg_state") == "pending":
                row["tg_state"] = "replica"             # a peer's alert is sent by its author only
            _fix_fk(c, t, row)
            if t in ("project_tree", "folder_tpl"):               # a folder structure arrives only if it passes the same checks as a local save (a hostile or damaged one is refused)
                from . import foldertree
                if not foldertree.row_ok(t, row):
                    cnt["refused"] += 1
                    continue
            if t in OWNED:
                owner = node.slot_of(row[OWNER_COL[t]])
                if t in STAMP_ONLY and owner != peer_slot and not (recovering_rows and owner == me):     # a delete stamp on someone else's report / collection: stamps only (but a wiped Mac gets ITS OWN rows back whole)
                    cur = c.execute("SELECT deleted_at,restored_at,deleted_by FROM %s WHERE id=?" % t, (row["id"],)).fetchone()
                    if cur is not None:
                        _apply_stamps(c, t, row, cur)
                        cnt["applied"] += 1
                    else:
                        cnt["refused"] += 1
                        cnt.setdefault("retry", []).append(it)     # the parent row may simply not be here yet: the caller parks the stamp and tries again (never lost)
                    continue
                if owner != (me if recovering_rows else peer_slot):
                    cnt["refused"] += 1
                    continue
                if t in STAMP_ONLY:
                    cur = c.execute("SELECT deleted_at,restored_at,deleted_by FROM %s WHERE id=?" % t, (row["id"],)).fetchone()
                    if cur is None:
                        _upsert(c, t, row, lc)
                    else:
                        _apply_stamps(c, t, row, cur)
                    touched = touched or t == "report"
                elif t in APPEND_ONLY:
                    if _insert_ignore(c, t, row, lc):
                        peer_ao.setdefault(t, []).append((row["id"], hashlib.sha256(json.dumps({k: row.get(k) for k in sorted(lc)}, sort_keys=True, default=str).encode()).hexdigest()[:12]))
                else:
                    if t == "clip":
                        _merge_clip_user(c, row)
                    _upsert(c, t, row, lc)
                    if t == "clip":
                        touched = True
                cnt["applied"] += 1
                continue
            # ---- shared: last write wins on the whole row ----
            if horizon and (row.get("updated_at") or "0") > horizon:
                c.execute("INSERT INTO quarantine(tbl,pk,peer_slot,updated_at,row,since) VALUES(?,?,?,?,?,?) ON CONFLICT(tbl,pk) DO UPDATE SET row=excluded.row, updated_at=excluded.updated_at",
                          (t, SEP.join(str(row[k]) for k in PK[t]), peer_slot, row.get("updated_at"), json.dumps(row, default=str), now_utc()))
                cnt["quarantined"] += 1
                continue
            _lww(c, t, row, lc, cnt)
        if "project" in {i["tbl"] for i in items} or "shoot_day" in {i["tbl"] for i in items}:
            _merge_same(c)
            _renumber_all(c)
        return touched

    prior_final = _prior_final_jobs(items)                    # jobs of this batch that were already in a final state (a job that LEAVES a final state changes the gap report too)
    with db._wlock:
        with applying():
            res = cnt, db.tx(f)
    for tbl, items_ in peer_ao.items():
        try:
            audit.log("applied_from_peer", tbl=tbl, peer_slot=peer_slot, n=len(items_), rows=[[i, d] for i, d in items_[:200]])
        except Exception:
            log.exception("audit line for rows applied from the peer")
    try:
        if _changes_gap_report(items, prior_final):
            from . import gaps
            gaps.bump()                                      # the gap report is built from both Macs' finished jobs, files, notes and camera / day settings
    except Exception:
        log.exception("gap cache")
    return res


GAP_TABLES = ("gap_note", "camera", "shoot_day", "project", "clip")      # rows that always change what the gap report says (notes, camera / day settings, clip dates)


def _final_states():
    from . import gaps
    return gaps.FINAL_STATES


def _prior_final_jobs(items):
    ids = [i["row"].get("id") for i in items if i["tbl"] == "job" and i["row"].get("id") is not None]
    if not ids:
        return set()
    try:
        fs = _final_states()
        return {r["id"] for r in db.q("SELECT id FROM job WHERE id IN (%s) AND state IN (%s)" % (",".join("?" * len(ids)), ",".join("?" * len(fs))), list(ids) + list(fs))}
    except Exception:
        return set(ids)                                      # cannot tell: treat them all as final (bump)


def _changes_gap_report(items, prior_final):
    """Only a batch that can change the report clears it: a job reaching or leaving a final state, files of a job that is already final, a gap note, or a camera / day / project / clip row.
    The file rows of a card that is still being copied on the other Mac arrive in batches of 400 and change nothing the report reads."""
    fs = _final_states()
    file_jobs = set()
    for i in items:
        t, row = i["tbl"], i["row"]
        if t in GAP_TABLES:
            return True
        if t == "job" and (row.get("state") in fs or row.get("id") in prior_final):
            return True
        if t == "job_file" and row.get("job_id") is not None:
            file_jobs.add(row["job_id"])
    if file_jobs:
        ids = list(file_jobs)[:900]
        if db.one("SELECT 1 x FROM job WHERE id IN (%s) AND state IN (%s) LIMIT 1" % (",".join("?" * len(ids)), ",".join("?" * len(fs))), ids + list(fs)):
            return True
    return False


def _apply_stamps(c, t, row, cur):
    da, ra = _maxs(cur[0], row.get("deleted_at")), _maxs(cur[1], row.get("restored_at"))
    by = row.get("deleted_by") if (row.get("deleted_at") or "") >= (cur[0] or "") and row.get("deleted_at") else cur[2]
    key = "id=?" if t != "project" else "id=?"
    c.execute("UPDATE %s SET deleted_at=?, restored_at=?, deleted_by=? WHERE %s" % (t, key), (da, ra, by, row["id"]))


def _lww(c, t, row, lc, cnt):
    pk = PK[t]
    cur = c.execute("SELECT * FROM %s WHERE %s" % (t, " AND ".join("%s=?" % k for k in pk)), [row[k] for k in pk]).fetchone()
    if cur is None:
        _upsert(c, t, row, lc)
        cnt["applied"] += 1
        return
    cur = dict(zip(lc, cur))
    inc_key, cur_key = (row.get("updated_at") or "0", row.get("wslot") or 0), (cur.get("updated_at") or "0", cur.get("wslot") or 0)
    if t in DELETABLE:
        merged = {"deleted_at": _maxs(cur.get("deleted_at"), row.get("deleted_at")), "restored_at": _maxs(cur.get("restored_at"), row.get("restored_at"))}
        merged["deleted_by"] = row.get("deleted_by") if (row.get("deleted_at") or "") >= (cur.get("deleted_at") or "") and row.get("deleted_at") else cur.get("deleted_by")
    else:
        merged = {}
    if inc_key > cur_key:
        _hist(c, t, cur, lc)
        new = {**row, **merged}
        if t == "card":
            new["next_roll"] = max(int(cur.get("next_roll") or 1), int(row.get("next_roll") or 1))
        _upsert(c, t, new, lc)
        cnt["applied"] += 1
    else:
        if inc_key != cur_key:
            _hist(c, t, {k: row.get(k) for k in lc} | {"updated_at": row.get("updated_at"), "wslot": row.get("wslot")}, lc)
        if merged:
            c.execute("UPDATE %s SET deleted_at=?, restored_at=?, deleted_by=? WHERE id=?" % t, (merged["deleted_at"], merged["restored_at"], merged["deleted_by"], row["id"]))
        if t == "card" and int(row.get("next_roll") or 1) > int(cur.get("next_roll") or 1):
            c.execute("UPDATE card SET next_roll=? WHERE id=?", (int(row["next_roll"]), row["id"]))
        cnt["older"] += 1


PARK_MAX = 200
PARK_DAYS = 14


def _park(peer_uuid, items):
    """Rows the peer sent that were refused for a reason that can pass later (a delete stamp whose parent row is not here yet). Kept in node_meta, newest per (table, id)."""
    if not items:
        return
    key = "park:%s" % peer_uuid
    try: lst = json.loads(meta_get(key) or "[]")
    except ValueError: lst = []
    byid = {(p["it"]["tbl"], p["it"]["row"].get("id")): p for p in lst if isinstance(p, dict) and "it" in p}
    for it in items:
        byid[(it["tbl"], it["row"].get("id"))] = {"it": {"tbl": it["tbl"], "row": it["row"]}, "at": time.time()}
    lst = sorted(byid.values(), key=lambda p: p["at"])[-PARK_MAX:]
    meta_set(key, json.dumps(lst, default=str))


def retry_parked(peer_uuid, peer_slot, peer_now):
    """Apply the parked rows again; the ones whose parent is still missing stay parked (dropped after PARK_DAYS). Returns how many were applied."""
    key = "park:%s" % peer_uuid
    raw = meta_get(key)
    if not raw:
        return 0
    try: lst = json.loads(raw)
    except ValueError: lst = []
    lst = [p for p in lst if isinstance(p, dict) and "it" in p and time.time() - p.get("at", 0) < PARK_DAYS * 86400]
    if not lst:
        meta_set(key, None)
        return 0
    cnt, touched = apply_items([p["it"] for p in lst], peer_slot, peer_now)
    left = {(i["tbl"], i["row"].get("id")) for i in cnt.get("retry", [])}
    keep = [p for p in lst if (p["it"]["tbl"], p["it"]["row"].get("id")) in left]
    meta_set(key, json.dumps(keep, default=str) if keep else None)
    return cnt["applied"]


def release_quarantine(peer_now):
    """Re-test held rows against the peer's clock; apply the ones that are no longer in its future. No action from anybody."""
    held = db.q("SELECT * FROM quarantine")
    if not held:
        return 0
    horizon = _fmt_ms(_to_ms(peer_now) + SKEW_LIMIT_S * 1000)
    ready = [h for h in held if (h["updated_at"] or "0") <= horizon]
    if not ready:
        return 0
    by_peer = {}
    for h in ready:
        by_peer.setdefault(h["peer_slot"], []).append({"tbl": h["tbl"], "row": json.loads(h["row"])})
    for ps, items in by_peer.items():
        apply_items(items, ps, peer_now)
    with db._wlock:
        for h in ready:
            db.run("DELETE FROM quarantine WHERE tbl=? AND pk=?", (h["tbl"], h["pk"]))
    return len(ready)


# ---- same-name project / same-date day: one canonical row, derived from LIVE rows, rewritten one way ----------------------------
def _unmerge_renamed(c):
    """A project that was merged by name comes back when its name no longer matches the canonical one (a rename on either Mac).
    Its jobs stay where they are: nothing is moved or deleted, the project simply shows up again and can be used."""
    for aid, cid in c.execute("SELECT alias_id,canon_id FROM alias WHERE tbl='project'").fetchall():
        a = c.execute("SELECT name FROM project WHERE id=?", (aid,)).fetchone()
        k = c.execute("SELECT name FROM project WHERE id=?", (cid,)).fetchone()
        if a is None or k is None:
            continue
        if (a[0] or "").strip().upper() != (k[0] or "").strip().upper():
            c.execute("DELETE FROM alias WHERE tbl='project' AND alias_id=?", (aid,))


def row_history(tbl, pk):
    """Earlier versions of a row that lost a last-write-wins merge (newest first). Read only."""
    out = []
    for r in db.q("SELECT updated_at,wslot,row,at FROM row_hist WHERE tbl=? AND pk=? ORDER BY id DESC LIMIT 50", (tbl, str(pk))):
        try:
            data = json.loads(r["row"])
        except Exception:
            data = {}
        out.append({"updated_at": r["updated_at"], "wslot": r["wslot"], "kept_at": r["at"], "row": data})
    return out


def _merge_same(c):
    _unmerge_renamed(c)
    # projects with the same name
    live = c.execute("SELECT id,name FROM project WHERE %s AND id NOT IN (SELECT alias_id FROM alias WHERE tbl='project') ORDER BY id" % LIVE).fetchall()
    seen = {}
    for pid, name in live:
        k = (name or "").strip().upper()
        if k in seen:
            _alias(c, "project", pid, seen[k])
        else:
            seen[k] = pid
    days = c.execute("SELECT id,project_id,date FROM shoot_day WHERE id NOT IN (SELECT alias_id FROM alias WHERE tbl='shoot_day') ORDER BY id").fetchall()
    seen = {}
    for did, pid, d in days:
        k = (pid, d)
        if k in seen:
            _alias(c, "shoot_day", did, seen[k])
        else:
            seen[k] = did


def _alias(c, t, alias_id, canon_id):
    c.execute("INSERT OR IGNORE INTO alias(tbl,alias_id,canon_id) VALUES(?,?,?)", (t, alias_id, canon_id))
    if t == "project":
        for ft in FK_PROJECT:
            if ft == "drive_assign":                          # PK (project, role): the newer assignment wins, nothing is deleted (the loser stays on the hidden alias)
                for r in c.execute("SELECT drive_id,role,created,updated_at,wslot FROM drive_assign WHERE project_id=?", (alias_id,)).fetchall():
                    cur = c.execute("SELECT updated_at FROM drive_assign WHERE project_id=? AND role=?", (canon_id, r[1])).fetchone()
                    if cur is None:
                        c.execute("UPDATE drive_assign SET project_id=? WHERE project_id=? AND role=?", (canon_id, alias_id, r[1]))
                    elif (r[3] or "0") > (cur[0] or "0"):
                        c.execute("UPDATE drive_assign SET drive_id=?, created=?, updated_at=?, wslot=? WHERE project_id=? AND role=?", (r[0], r[2], r[3], r[4], canon_id, r[1]))
            else:
                c.execute("UPDATE %s SET project_id=? WHERE project_id=?" % ft, (canon_id, alias_id))
    else:
        c.execute("UPDATE job SET day_id=? WHERE day_id=?", (canon_id, alias_id))


def _renumber_all(c):
    """Day number = rank by date inside the project (derived, so two Macs that opened days offline agree)."""
    for (pid,) in c.execute("SELECT DISTINCT project_id FROM shoot_day").fetchall():
        rows = c.execute("SELECT id,date,n FROM shoot_day WHERE project_id=? AND id NOT IN (SELECT alias_id FROM alias WHERE tbl='shoot_day') ORDER BY date, id", (pid,)).fetchall()
        seen, n = {}, 0
        for did, d, cur in rows:
            if d not in seen:
                n += 1; seen[d] = n
            if cur != seen[d]:
                c.execute("UPDATE shoot_day SET n=? WHERE id=?", (seen[d], did))


def renumber_days(project_id=None):
    """After a local day was added (node mode): derive n again. Local derived value, not an edit."""
    if not node.configured():
        return
    with db._wlock:
        with applying():
            db.tx(lambda c: _renumber_all(c))


def hidden_project_ids():
    return {r["alias_id"] for r in db.q("SELECT alias_id FROM alias WHERE tbl='project'")}


# ======================================================================================================================
# deletes: two stamps, never a physical delete
# ======================================================================================================================
def is_deleted(row):
    return bool(row.get("deleted_at")) and (not row.get("restored_at") or row["restored_at"] < row["deleted_at"])


def delete_project(pid):
    if not db.one("SELECT 1 FROM project WHERE id=?", (pid,)):
        raise ValueError("unknown project")
    cur = db.one("SELECT deleted_at, restored_at FROM project WHERE id=?", (pid,))
    db.run("UPDATE project SET deleted_at=? WHERE id=?", (stamp(max_stamp(cur["deleted_at"], cur["restored_at"])), pid))        # never lower than the last stamp the other Mac may have written (audit M4)
    db.run("UPDATE project SET deleted_by=? WHERE id=?", (node.slot(), pid))
    audit.log("project_deleted", project_id=pid)


def restore_project(pid):
    cur = db.one("SELECT deleted_at, restored_at FROM project WHERE id=?", (pid,)) or {}
    db.run("UPDATE project SET restored_at=? WHERE id=?", (stamp(max_stamp(cur.get("deleted_at"), cur.get("restored_at"))), pid))
    audit.log("project_restored", project_id=pid)


def _report_group(rid):
    r = db.one("SELECT level,ref,rslot,rev FROM report WHERE id=?", (rid,))
    if not r:
        raise ValueError("unknown report")
    return db.q("SELECT * FROM report WHERE level=? AND ref=? AND rslot=? AND rev=?", (r["level"], r["ref"], r["rslot"], r["rev"]))


def delete_report(rid):
    """Hide the revision (all formats) on both Macs and move its local files to reports/_deleted/<date>/. Files on a copy drive (the Drive-copy volume included)
    are never touched: they were written once per job and are left alone."""
    for r in _report_group(rid):
        t = stamp(max_stamp(r.get("deleted_at"), r.get("restored_at")))
        db.run("UPDATE report SET deleted_at=? WHERE id=?", (t, r["id"]))
        trash_file(r)
    audit.log("report_deleted", report_id=rid)


def restore_report(rid):
    for r in _report_group(rid):
        t = stamp(max_stamp(r.get("deleted_at"), r.get("restored_at")))
        db.run("UPDATE report SET restored_at=? WHERE id=?", (t, r["id"]))
        untrash_file(r)
    audit.log("report_restored", report_id=rid)


def trash_file(r):
    """Move (rename inside the same volume, reversible) a report file to reports/_deleted/<date>/. Nothing is unlinked."""
    p = r.get("path")
    base = os.path.realpath(os.path.join(config.DATA, "reports"))
    try:
        if not p or not os.path.isfile(p) or not os.path.realpath(p).startswith(base + os.sep) or "/_deleted/" in p:
            return False
        dst_dir = os.path.join(base, "_deleted", time.strftime("%Y-%m-%d"))
        config.makedirs(dst_dir)
        dst = os.path.join(dst_dir, "%d_%s" % (r["id"], os.path.basename(p)))
        os.rename(p, dst)
        db.run("INSERT INTO trash_moves(report_id,orig,trash,at) VALUES(?,?,?,?) ON CONFLICT(report_id) DO UPDATE SET trash=excluded.trash, at=excluded.at", (r["id"], p, dst, now_utc()))
        return True
    except OSError as e:
        log.warning("trash %s: %s", p, e)
        return False


def untrash_file(r):
    m = db.one("SELECT * FROM trash_moves WHERE report_id=?", (r["id"],))
    try:
        if m and os.path.isfile(m["trash"]) and not os.path.exists(m["orig"]):
            os.rename(m["trash"], m["orig"])
    except OSError as e:
        log.warning("untrash: %s", e)


def sweep_tombstones():
    """Report rows that arrived deleted (or got deleted by the peer): move the local file. Idempotent, cheap."""
    n = 0
    for r in db.q("SELECT * FROM report WHERE deleted_at IS NOT NULL"):
        if is_deleted(r):
            n += 1 if trash_file(r) else 0
        else:
            untrash_file(r)
    return n


# ======================================================================================================================
# client: the sync thread
# ======================================================================================================================
class PeerDown(Exception):
    pass


class PeerMissing(PeerDown):
    """The peer answered 404 for a file: it does not have it (deleted there, or never made). Not a reason to ask again at once."""
    pass


MISS_TRIES = 3                  # a file the peer answers 404 for this many times in a row is marked missing ...
MISS_RETRY_S = float(os.environ.get("DIT_MISS_RETRY_S", "3600"))        # ... and asked for again only this often (the peer may get it later)


def _call(base, path, params=None, timeout=6, method="GET", body=None, raw=False):
    n = node.get()
    full = path + (("?" + urllib.parse.urlencode(params)) if params else "")
    data = json.dumps(body).encode() if body is not None else None
    hdr = {"X-DIT-Slot": str(n.get("slot")), "X-DIT-Uuid": n.get("uuid") or "", "X-DIT-Name": enc_name(n.get("name"))}
    if group.enabled():
        to = group.slot_of_url(base)
        hdr.update(group.sign(group.keeper_slot() if to is None else to, method, full, data or b""))          # a group: every request is signed with the pair key, no bearer secret travels
    else:
        tok = role.token()
        if not base or not tok:
            raise PeerDown("no peer address or token configured")
        hdr["Authorization"] = "Bearer " + tok                                         # single-machine pair set up by hand (rollback path)
    if not base:
        raise PeerDown("no peer address configured")
    url = base.rstrip("/") + full
    if data:
        hdr["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=hdr)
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


SYNC = None          # the running NodeSync
INDEX = None         # the DiskIndex of this process (set at boot): served to peers and filled from them
INDEX_EVERY = float(os.environ.get("DIT_INDEX_PULL_EVERY", "300"))


def serve_diskindex(drive=None, after=0, limit=5000):
    if INDEX is None:
        return {"drives": []}
    if drive:
        return INDEX.serve_rows(drive, after, max(1, min(int(limit), 20000)))
    return {"drives": INDEX.serve_summary(), "formats": INDEX.serve_formats(), "archives": INDEX.serve_archive_summary()}      # formats / archives: sibling keys (2026-11-09); an older build ignores them


class NodeSync(threading.Thread):
    def __init__(self, peers):
        super().__init__(daemon=True, name="dit-nodesync")
        self.peers = [p for p in (peers or []) if p]
        self.good = None
        self.stop = threading.Event()
        self.kick = threading.Event()
        self.lock = threading.RLock()
        self.st = {"state": "starting", "reason": "", "last_ok": None, "first_fail": None, "last_apply": 0.0, "peer": None, "left": None,
                   "skew_s": None, "held": 0, "files_pending": 0, "slot_choice": False, "applied_rows": 0}
        self.files_dirty = True
        self.files_missing = 0       # files the peer has no copy of (404 three times): asked again only once an hour, not counted as "pending"
        self.refused = None
        self.pinfo = {}              # address -> what is known about that Mac (see _note)
        self._reached = None

    def _set(self, **kw):
        with self.lock:
            self.st.update(kw)

    def info(self):
        with self.lock:
            return dict(self.st)

    def run(self):
        backoff = POLL_EVERY
        idle = 0
        while not self.stop.is_set():
            before = (self.st.get("applied_rows"), self.st.get("files_pending"))
            try:
                ok = self.tick_all()
                try: group.auto_rotate_due()
                except Exception: log.exception("scheduled group rotate")
                quiet = ok and (self.st.get("applied_rows"), self.st.get("files_pending")) == before and not self.st.get("files_pending")
                idle = idle + 1 if quiet else 0
                backoff = POLL_EVERY if ok else min(60.0, backoff * 1.5)
                if idle >= IDLE_AFTER and _on_battery():          # nothing new for a while and no charger: look less often (a kick still wakes it at once)
                    backoff = max(backoff, IDLE_POLL_EVERY)
            except Exception as e:
                log.exception("nodesync tick")
                self._set(state="not_syncing", code="paused", reason="internal error: %s: %s" % (type(e).__name__, e))
                backoff = min(60.0, backoff * 1.5)
            self.kick.wait(backoff)
            self.kick.clear()

    # ---- one look at the peer ----
    def tick_all(self):
        """Mesh: with several members every one of them is looked at in turn (each has its own cursor, keyed by its uuid, so catching up with one never
        disturbs another). With one peer this is exactly the old single tick. The page shows the worst state of the lot."""
        self.refresh_peers()
        if len(self.peers) <= 1:
            return self.tick()
        oks, per = [], {}
        for base in self.peers:
            self.good = base
            oks.append(self.tick(only=base))
            per[base] = dict(self.st)
        worst = next((v for v in per.values() if v["state"] != "synced"), None)
        with self.lock:
            self.st["mesh"] = {b: {"state": v["state"], "peer": v.get("peer"), "reason": v.get("reason")} for b, v in per.items()}
            if worst:
                self.st.update(state=worst["state"], reason=worst.get("reason", ""), peer=worst.get("peer"))
        return all(oks)

    def refresh_peers(self):
        """In a group the peers are the other members' addresses (kept current by the members list); DIT_PEERS stays for the hand-made pair."""
        if not group.enabled():
            return
        urls = group.peer_urls()
        with self.lock:
            keep = [p for p in self.peers if p in urls or not group.enabled()]
            self.peers = keep + [u for u in urls if u not in keep]

    def find_peer(self, only=None):
        order = [only] if only else ([self.good] if self.good else []) + [p for p in self.peers if p != self.good]
        last = None
        for base in order:
            try:
                t0 = time.monotonic(); code, j, _ = _call(base, "/api/node/status", timeout=3); self._rtt_ms = round((time.monotonic() - t0) * 1000)      # the status call sync already makes, timed: no extra probe
            except PeerDown as e:
                last = e; continue
            if code == 200:
                self.good = base
                self.refused = None
                return base, j
            if code in (401, 403):
                self.refused = "%s" % (j.get("error") if isinstance(j, dict) else code)
                if group.enabled() and isinstance(j, dict) and int(j.get("group_epoch") or 0) > group.epoch():       # this Mac missed a rotate: re-key from the keeper, then look again
                    try:
                        if group.rekey_from_keeper():
                            code, j, _ = _call(base, "/api/node/status", timeout=3)
                            if code == 200:
                                self.good = base; self.refused = None
                                return base, j
                    except (PeerDown, group.Refused, Exception) as e:
                        log.info("re-key: %s", e)
            last = PeerDown("status %s" % code)
        raise last or PeerDown("no peer address")

    def tick(self, only=None):
        self._reached = None
        ok = self._tick(only)
        try:
            self._note(only)
        except Exception:
            log.exception("peer note")
        return ok

    def _note(self, only):
        """Remember what is known about each Mac we look at (name, versions, when it was last seen, how the last sync went), for the header icons and the
        popup. One entry per address, so a team of any size has one row each. Persisted at most once a minute (and on a change), so a Mac that is away
        still shows its name and 'last seen' after this one restarts."""
        base = (self._reached[0] if self._reached else None) or only or (self.peers[0] if len(self.peers) == 1 else self.good)
        if not base:
            return
        with self.lock:
            st = dict(self.st)
        e = self.pinfo.get(base)
        if e is None:
            try: e = json.loads(meta_get("peer_seen:" + base) or "{}")
            except ValueError: e = {}
        was = (e.get("up"), e.get("display_name"), e.get("state"))
        if self._reached:
            ps = self._reached[1]
            e.update(up=True, rtt_ms=getattr(self, "_rtt_ms", None), last_seen=time.time(), uuid=ps.get("uuid"), slot=ps.get("slot"), name=clean_name(ps.get("name")), computer_name=clean_name(ps.get("computer_name")), display_name=clean_name(ps.get("display_name")),
                     name_at=ps.get("name_at"), version=ps.get("version"), protocol=ps.get("protocol"))
            if st.get("code") == "away":                    # status answers but the sync calls keep failing: the clock of "away" keeps running (the first failed tick started it)
                e.setdefault("down_since", time.time())
            else:
                e.pop("down_since", None)
        else:
            e["up"] = False; e["rtt_ms"] = None
            e.setdefault("down_since", time.time())        # the page raises the "Mac is away" alert only after this has lasted a minute (a one-poll blip is not an alert)
        e.update(base=base, state=st.get("state"), code=st.get("code") or {"synced": "ok", "catching_up": "catching_up", "starting": "catching_up"}.get(st.get("state"), "paused"), reason=st.get("reason"), left=st.get("left"), files_pending=st.get("files_pending"), synced_at=st.get("synced_at"))
        self.pinfo[base] = e
        if was != (e.get("up"), e.get("display_name"), e.get("state")) or time.time() - e.get("saved_at", 0) > 60:
            e["saved_at"] = time.time()
            meta_set("peer_seen:" + base, json.dumps(e))

    def _tick(self, only=None):
        try:
            base, ps = self.find_peer(only)
        except PeerDown as e:
            if self.refused:
                self._set(state="not_syncing", code="paused", reason="the other Mac does not accept this Mac: %s" % self.refused, peer=None)
                return False
            ff = self.st["first_fail"] or time.time()
            self._set(state="not_syncing", code="away", reason="the other Mac is not reachable since %s. Working on its own; syncs by itself when it is back" % time.strftime("%H:%M", time.localtime(ff)), first_fail=ff, peer=None)
            return False
        self._reached = (base, ps)
        self._set(last_ok=time.time(), first_fail=None, peer=(ps.get("display_name") if ps.get("name_at") else None) or ps.get("name"))      # a name the person typed in the app wins; otherwise the stored node name (the status body pins that, tests/test_sec_rel.py)
        from . import live
        live.note_peer(ps.get("live") or [])
        # --- handshake ---
        if ps.get("protocol") != PROTOCOL or ps.get("schema") != schema_sig():
            self._set(state="not_syncing", code="paused_version", reason="the other Mac is on a different version (protocol/schema): sync is paused, both keep working")
            return True
        if group.enabled():
            if int(ps.get("group_epoch") or 0) > group.epoch():          # this Mac missed a rotate: ask the keeper for its new keys
                try:
                    group.rekey_from_keeper()
                except (PeerDown, Exception) as e:
                    log.info("re-key: %s", e)
            try:
                code, j, _ = _call(base, "/api/group/members", timeout=10)
                if code == 200:
                    group.merge_members(j, int(ps.get("slot")))
            except PeerDown:
                pass
        verdict = ps.get("you")
        if verdict == "self":
            self._set(state="not_syncing", code="paused", reason="both Macs claim slot %s with the same identity (a copied data folder): choose 'this is a new install' on one of them" % node.slot())
            self._set(slot_choice=True)
            return True
        if verdict == "slot_reuse" and node.get().get("recovery") == "newinstall":
            try:                                              # "this is a new install" was chosen: tell the other Mac once, so it stops asking. Ids stay in the safe recovery sub-range.
                code, _j, _ = _call(base, "/api/node/accept", method="POST", body={}, timeout=10)
            except PeerDown as e:
                return self._lost(e)
            if code == 200:
                node.update(recovery="done")
                audit.log("new_install_accepted", peer=ps.get("name"))
                verdict = "accepted"
        if verdict == "slot_reuse":
            n = node.get()
            if n.get("recovery") in ("none", None):
                node.update(recovery="asked")
            if node.get().get("recovery") == "asked":
                self._set(state="not_syncing", code="paused", reason="this Mac says it is slot %s but its data is new: restore its history from the other Mac?" % node.slot(), slot_choice=True)
                return True
        if verdict == "accepted" and node.get().get("recovering") and node.get().get("recovery") in ("none", "asked", None):
            node.update(recovering=False, recovery="done")        # first contact settled: a new slot, ids from the recovery sub-range stay valid
        if node.get().get("recovery") == "restore":
            try:
                if not self.recover(base, ps):
                    return True
            except PeerDown as e:
                return self._lost(e)
        skew = (_to_ms(ps.get("now")) - _to_ms(now_utc())) / 1000.0
        self._set(skew_s=round(skew, 1), slot_choice=False)
        peer_uuid, peer_slot = ps["uuid"], ps["slot"]
        dbid_key = "peer_dbid:%s" % peer_uuid
        if meta_get(dbid_key) not in (None, ps.get("db_id")):
            for k in range(3):
                meta_set("cur:%s:%d" % (peer_uuid, k), 0)         # the peer re-seeded: start again, applying is idempotent
        meta_set(dbid_key, ps.get("db_id"))
        self.maybe_index(base, peer_slot, ps)
        left = 0
        for k in range(3):
            left += max(0, (ps["seq"].get(str(k)) or 0) - int(meta_get("cur:%s:%d" % (peer_uuid, k), 0) or 0))
        released = release_quarantine(ps.get("now"))
        try:
            if retry_parked(peer_uuid, peer_slot, ps.get("now")):
                self.files_dirty = True
        except Exception:
            log.exception("parked rows retry")
        held = db.one("SELECT COUNT(*) n FROM quarantine")["n"]
        self._set(left=left, held=held)
        due = (time.time() - self.st["last_apply"]) >= SYNC_EVERY or self.st["last_apply"] == 0
        need_aud = (ps.get("audit_size") or 0) > self._peer_audit_size(peer_slot)
        if left <= 0 and not self.files_dirty and not need_aud and released == 0:
            self.finish(held, skew)
            return True
        if not due:
            self._set(state="catching_up", code="catching_up", reason="")
            return True
        self._set(state="catching_up", code="catching_up", reason="")
        try:
            self.cycle(base, ps)
        except PeerDown as e:                                  # the link dropped mid-sync (sleep, Wi-Fi): the normal case for two Macs, said in plain words
            return self._lost(e)
        self.st["last_apply"] = time.time()
        self.finish(held, skew)
        return True

    def _lost(self, e):
        log.info("link lost during sync: %s", e)
        ff = self.st["first_fail"] or time.time()
        self._set(state="not_syncing", code="away", reason="the other Mac is not reachable since %s. Working on its own; syncs by itself when it is back" % time.strftime("%H:%M", time.localtime(ff)), first_fail=ff, peer=None)
        return False

    def finish(self, held, skew):
        sweep_tombstones()
        if abs(skew) > SKEW_LIMIT_S:
            self._set(state="not_syncing", code="clock", reason="the clock of the other Mac differs by %d min: the newest edit may be wrong" % round(abs(skew) / 60))
        elif held:
            self._set(state="not_syncing", code="held", reason="%d rows are held back because they are stamped in the future of the other Mac's clock" % held)
        else:
            self._set(state="synced", code="ok", reason="", synced_at=time.time())

    def cycle(self, base, ps):
        peer_uuid, peer_slot = ps["uuid"], ps["slot"]
        for k in range(3):                                   # parents first: shared rows, then jobs / reports, then their files
            cur = int(meta_get("cur:%s:%d" % (peer_uuid, k), 0) or 0)
            batches = 0
            while not self.stop.is_set():
                code, j, _ = _call(base, "/api/node/changes", {"cls": k, "after": cur, "limit": BATCH}, timeout=30)
                if code == 429:
                    return
                if code != 200:
                    raise PeerDown("changes: %s %s" % (code, j.get("error") if isinstance(j, dict) else ""))
                cnt, touched = apply_items(j["items"], peer_slot, ps.get("now"))
                _park(peer_uuid, cnt.get("retry"))                 # stored BEFORE the cursor moves past them
                cur = j["upto"]
                meta_set("cur:%s:%d" % (peer_uuid, k), cur)
                self._set(applied_rows=self.st["applied_rows"] + cnt["applied"])
                bad = cnt["refused"] + cnt.get("unknown", 0)
                if bad:                                  # shown for 10 minutes after the last refusal, then it clears by itself (audit N8)
                    fresh = time.time() - self.st.get("refused_at", 0) < 600
                    self._set(refused_rows=(self.st.get("refused_rows", 0) if fresh else 0) + bad, refused_at=time.time())
                if touched:
                    self.files_dirty = True
                    try:                                  # a peer's clip rows arrived (a card offloaded on the other Mac): the sound/video matching looks again
                        from . import avsync
                        avsync.kick()
                    except Exception:
                        pass
                batches += 1
                if not j["more"] or batches >= 60:
                    break
        self.sync_files(base)
        self.sync_audit(base, peer_slot)

    # ---- the other Mac's disk index: names, sizes and dates, pulled every few minutes, only for drives whose snapshot changed ----
    def maybe_index(self, base, peer_slot, ps):
        last = self.__dict__.setdefault("index_at", {})
        if INDEX is None or time.time() - last.get(peer_slot, 0) < INDEX_EVERY:
            return
        last[peer_slot] = time.time()
        try:
            self.sync_index(base, peer_slot, ps)
        except (PeerDown, OSError, ValueError, KeyError) as e:
            log.info("disk index pull: %s", e)

    def sync_index(self, base, peer_slot, ps):
        code, j, _ = _call(base, "/api/node/diskindex", timeout=30)
        if code != 200:
            raise PeerDown("diskindex %s" % code)
        try:
            INDEX.peer_set_formats(peer_slot, j.get("formats") or [], j.get("archives") or [])       # a build older than 2026-11-09 sends neither key: both lists stay empty
        except Exception:
            log.exception("peer format lineage")
        for d in j["drives"]:
            if INDEX.peer_stamps(peer_slot, d):               # removed from the index on the other Mac: hidden here too (rows kept, nothing pulled, Undo there shows them again)
                continue
            mk = INDEX.peer_marker(peer_slot, d["key"])
            if mk and mk["snap_id"] == d["snap_id"] and mk["files"] == d["files"]:
                INDEX.peer_touch(peer_slot, d)
                continue
            INDEX.peer_stage_reset(peer_slot, d["key"])
            after = 0
            while not self.stop.is_set():
                code, r, _ = _call(base, "/api/node/diskindex", {"drive": d["key"], "after": after, "limit": 5000}, timeout=60)
                if code != 200:
                    INDEX.peer_stage_reset(peer_slot, d["key"])
                    raise PeerDown("diskindex rows %s" % code)
                INDEX.peer_stage_add(peer_slot, d["key"], r["rows"])
                after = r["upto"]
                if not r["more"]:
                    INDEX.peer_commit(peer_slot, ps.get("name"), d)
                    break

    # ---- files: Range, resume, sha256 ----
    def sync_files(self, base):
        from . import visible
        dead = visible.deleted_project_ids()            # files of a soft-deleted project are not pulled (they are hidden everywhere); empty on a plain database
        jobdead = {}

        def job_dead(jid):
            if jid not in jobdead:
                j = db.one("SELECT project_id FROM job WHERE id=?", (jid,))
                jobdead[jid] = bool(j and j["project_id"] in dead)
            return jobdead[jid]
        todo = []
        for r in db.q("SELECT id,path,sha256,deleted_at,restored_at,project_id FROM report"):
            if r["path"] and not is_deleted(r) and r["project_id"] not in dead and not os.path.isfile(r["path"]) and not db.one("SELECT 1 FROM trash_moves WHERE report_id=?", (r["id"],)):
                todo.append((os.path.relpath(r["path"], config.DATA), r["sha256"]))
        for c in db.q("SELECT job_id,rel,thumb FROM clip WHERE thumb IS NOT NULL"):
            if c["thumb"] and not os.path.isfile(c["thumb"]) and not job_dead(c["job_id"]):
                todo.append((os.path.relpath(c["thumb"], config.DATA), None))
        for c in db.q("SELECT job_id, meta_json FROM clip WHERE meta_json LIKE '%\"slate_read\"%'"):          # the small frame a slate was read from travels with the record
            try:
                nm = (json.loads(c["meta_json"]).get("slate_read") or {}).get("thumb")
            except ValueError:
                continue
            if nm and os.path.basename(nm) == nm and not os.path.isfile(config.path("thumbs", str(c["job_id"]), nm)) and not job_dead(c["job_id"]):
                todo.append((os.path.join("thumbs", str(c["job_id"]), nm), None))
        now = time.time()
        miss = self.__dict__.setdefault("_miss", {})              # rel -> {"n": 404 answers in a row, "next": earliest next ask, "gave": marked missing}
        for rel in [k for k in miss if k not in {t[0] for t in todo}]:
            miss.pop(rel, None)                                   # the file arrived or is no longer wanted
        due = [t for t in todo if not (miss.get(t[0]) or {}).get("gave") or miss[t[0]]["next"] <= now]
        self._set(files_pending=len(due)); self.files_missing = len(todo) - len(due)          # kept off self.st: st is what the unauthenticated /api/node/link shows (test_sec_rel pins its fields)
        for rel, sha in due:
            if self.stop.is_set():
                return
            try:
                self.fetch_file(base, rel, sha)
            except PeerMissing as e:
                m = miss.setdefault(rel, {"n": 0, "next": 0.0, "gave": False})
                m["n"] += 1
                if m["gave"]:
                    m["next"] = now + MISS_RETRY_S                # asked again after the wait and still missing: wait again, say nothing
                elif m["n"] >= MISS_TRIES:
                    m["gave"], m["next"] = True, now + MISS_RETRY_S
                    log.warning("file %s: the peer has no such file (%s); marked missing, asked again every %d s", rel, e, int(MISS_RETRY_S))
                if m["gave"]:
                    self._set(files_pending=self.st["files_pending"] - 1); self.files_missing += 1
                continue
            except (PeerDown, OSError, ValueError) as e:
                log.info("file %s: %s", rel, e)
                continue
            miss.pop(rel, None)
            self._set(files_pending=self.st["files_pending"] - 1)
        self.files_dirty = bool(self.st["files_pending"] > 0)

    def fetch_file(self, base, rel, sha_row):
        code, meta, _ = _call(base, "/api/node/filemeta", {"rel": rel}, timeout=60)
        if code == 404:
            raise PeerMissing("filemeta 404")
        if code != 200:
            raise PeerDown("filemeta %s" % code)
        dest = _safe_dest(rel)                                 # ValueError before anything is created
        if not isinstance(meta, dict) or not isinstance(meta.get("size"), int) or isinstance(meta.get("size"), bool) or not 0 <= meta["size"] <= MAX_REPL_FILE \
                or not isinstance(meta.get("sha256"), str):
            raise ValueError("refused %s: bad size / checksum from the peer" % rel)
        config.makedirs(os.path.dirname(dest))
        tmp = dest + ".partial"
        have = os.path.getsize(tmp) if os.path.exists(tmp) else 0
        if have > meta["size"]:
            have = 0
        with open(tmp, "ab" if have else "wb") as f:
            while have < meta["size"]:
                code, b, _ = _call(base, "/api/node/file", {"rel": rel, "off": have, "len": CHUNK}, timeout=60, raw=True)
                if code != 200 or not b:
                    raise PeerDown("file chunk %s" % code)
                b = b[:meta["size"] - have]                 # a peer never gets to write past the size it announced
                f.write(b); f.flush(); have += len(b)
            os.fsync(f.fileno())
        h = hashlib.sha256()
        with open(tmp, "rb") as f:
            for b in iter(lambda: f.read(CHUNK), b""):
                h.update(b)
        if h.hexdigest() != meta["sha256"] or (sha_row and h.hexdigest() != sha_row):
            os.rename(tmp, tmp + ".bad")
            raise ValueError("sha256 mismatch for %s" % rel)
        os.rename(tmp, dest)

    def _peer_audit_path(self, slot):
        return os.path.join(config.DATA, "logs", "audit-peer-%d.jsonl" % slot)

    def _peer_audit_size(self, slot):
        try:
            return os.path.getsize(self._peer_audit_path(slot))
        except OSError:
            return 0

    def sync_audit(self, base, peer_slot):
        p = self._peer_audit_path(peer_slot)
        config.makedirs(os.path.dirname(p))
        for _ in range(40):
            off = self._peer_audit_size(peer_slot)
            code, b, hdr = _call(base, "/api/node/audit", {"offset": off}, timeout=30, raw=True)
            if code != 200 or not b:
                break
            with open(p, "ab") as f:
                f.write(b); f.flush()

    # ---- recovery: this Mac was wiped; the peer serves its own rows back ----
    def recover(self, base, ps):
        me = node.slot()
        refused = 0
        for t in RECOVERY_ORDER:
            cur = int(meta_get("recov:%s" % t, 0) or 0)
            while True:
                code, j, _ = _call(base, "/api/node/recovery", {"tbl": t, "after": cur, "slot": me}, timeout=30)
                if code != 200:
                    raise PeerDown("recovery: %s" % code)
                if j["items"]:
                    cnt, touched = apply_items(j["items"], ps["slot"], ps.get("now"), recovering_rows=True)
                    refused += cnt["refused"] + cnt.get("unknown", 0)
                    if touched:
                        self.files_dirty = True                # restored reports / clips: their files are pulled by the next cycle
                cur = j["upto"]; meta_set("recov:%s" % t, cur)
                if not j["more"]:
                    break
        # the audit chain of this Mac, if the peer kept it
        own = os.path.join(config.DATA, "logs", "audit.jsonl")
        if not os.path.exists(own):
            off = 0
            while True:
                code, b, _ = _call(base, "/api/node/audit", {"offset": off, "of": me}, timeout=30, raw=True)
                if code != 200 or not b:
                    break
                config.makedirs(os.path.dirname(own))
                with open(own, "ab") as f:
                    f.write(b)
                off += len(b)
        _call(base, "/api/node/accept", method="POST", body={}, timeout=10)
        node.update(recovering=False, recovery="done")
        audit.log("recovered_from_peer", peer=ps.get("name"), refused=refused)
        if refused:
            log.warning("recovery: %d row(s) from the other Mac were not accepted", refused)
            self._set(refused_rows=refused, refused_at=time.time())          # shown in the sync line like any other refusal
        return True


def choose(restore):
    """The one-time question after a reinstall (in-page, no dialog). restore=True pulls this Mac's rows back; False = a new, empty install."""
    n = node.get()
    if restore:
        node.update(recovery="restore")
    else:
        node.new_uuid()
        node.update(recovery="newinstall")
    if SYNC:
        SYNC.kick.set()
    return node.get()


PEER_READ = {}          # slot (as the peer sent it) -> when that Mac last read our hello: a rename is "synced" once this is newer than the edit
NAME_MAX = 32


def mac_entry(e):
    """One paired Mac as the header icons and the popup see it.
    state: connected (green; 'note' says Catching up when it is) | paused (red: reachable, sync stopped, e.g. another version) | away (red: not reachable from this Mac).
    cause: the plain-words reason for a red icon, two different texts."""
    up = bool(e.get("up")); stt = e.get("state"); reason = (e.get("reason") or ""); code = e.get("code")        # code: ok | catching_up | away | paused_version | clock | held | paused (set by NodeSync, never parsed from text)
    if not up: code = "away"
    if not up or code == "away":
        state, cause = "away", "Not reachable from this Mac"
    elif code == "clock":
        state, cause = "paused", "Clocks differ"
    elif code == "held":
        state, cause = "paused", "Some changes held"
    elif code == "paused_version":
        state, cause = "paused", "Different version, sync paused"
    elif code == "paused" or (code is None and stt == "not_syncing"):
        state, cause = "paused", (reason[:1].upper() + reason[1:] if reason else "Sync paused")
    else:
        state, cause = "connected", None
    nm = e.get("display_name") or e.get("computer_name") or e.get("name") or "Other Mac"
    return {"id": e.get("uuid") or e.get("base"), "self": False, "name": nm, "computer_name": e.get("computer_name") or e.get("name"), "state": state, "cause": cause,
            "note": "Catching up" if state == "connected" and code == "catching_up" else None, "peer_slot": e.get("slot"), "code": ("ok" if code in (None, "paused") and state == "connected" else code),
            "away_s": int(max(0, time.time() - e["down_since"])) if state == "away" and e.get("down_since") else 0, "rtt_ms": e.get("rtt_ms") if up else None,
            "last_seen": e.get("last_seen"), "url": e.get("base"), "slot": e.get("slot"), "version": e.get("version"), "protocol": e.get("protocol"), "sync_state": stt,
            "synced_at": e.get("synced_at"), "rows_waiting": e.get("left"), "files_waiting": e.get("files_pending")}


def macs_info():
    """The team as a LIST: this Mac first, then every other Mac this one looks at (one entry per address; works for any number). Additive field of link_info."""
    n = node.get()
    out = [{"id": n.get("uuid"), "self": True, "name": node.display_name(), "computer_name": node.computer_name() or n.get("name"), "state": "self", "cause": None, "note": None,
            "last_seen": None, "url": None, "slot": n.get("slot"), "version": VERSION, "protocol": PROTOCOL, "custom": bool((n.get("display_name") or "").strip()), "pending_for": []}]
    at = n.get("name_at") or 0
    for b in list(getattr(SYNC, "peers", None) or []):
        e = (SYNC.pinfo.get(b) if SYNC is not None else None)
        if e is None:
            try: e = json.loads(meta_get("peer_seen:" + b) or "{}")
            except Exception: e = {}
            e["base"] = b; e["up"] = False
        m = mac_entry(e)
        out.append(m)
        if out[0]["custom"] and at and PEER_READ.get(str(e.get("slot")), 0) < at:
            out[0]["pending_for"].append(m["name"])            # this Mac has not read the new name yet
    return out


def link_info(hub=None):
    """The link state, exactly its old fields (this route is served to every tailnet device). The team list is its own loopback-only route: /api/node/macs."""
    r = _link_info(hub)
    r.pop("code", None)             # the per-peer state code lives in macs_info() (loopback only); this route answers exactly the pinned fields (tests/test_sec_rel.py)
    return r


def _link_info(hub=None):
    n = node.get()
    base = {"mode": "node", "role": "node", "slot": n.get("slot"), "node": n.get("name"), "recovering": bool(n.get("recovering")), "recovery": n.get("recovery")}
    if SYNC is None:
        return {**base, "state": "not_syncing", "tone": "bad", "text": "Not syncing: sync is not running on this Mac.", "home": _home_info()}
    i = SYNC.info()
    if not getattr(SYNC, "peers", None) and not group.enabled():
        # one Mac, no other Mac set up: nothing is "away" (a first-run DoP has no second Mac). Neutral, no warning bar.
        return {**base, **i, "state": "single", "tone": "idle", "text": "This Mac only", "files_pending": None, "home": _home_info()}
    peer = i.get("peer") or "the other Mac"
    if i["state"] == "synced":
        ago = int(time.time() - (i.get("synced_at") or time.time()))
        text = "Synced with %s (%d s ago)" % (peer, ago)
    elif i["state"] == "catching_up":
        text = "Catching up with %s: %s changes left" % (peer, i.get("left") if i.get("left") is not None else "some")
    elif i["state"] == "starting":
        text = "Looking for the other Mac"
    else:
        text = "Not syncing: %s" % i.get("reason")
    tone = {"synced": "ok", "catching_up": "warn", "starting": "warn"}.get(i["state"], "bad")
    if i.get("refused_rows") and time.time() - i.get("refused_at", 0) < 600:
        text += " - %d row(s) from the other Mac were NOT applied (unknown table or wrong owner)" % i["refused_rows"]
        tone = "warn" if tone == "ok" else tone
    return {**base, **i, "tone": tone, "text": text, "files_pending": i.get("files_pending"), "home": _home_info()}


def _home_info():
    try:
        from . import homecopy
        return homecopy.HOME.info() if homecopy.HOME else None
    except Exception:
        return None


def unsynced_count():
    """Rows this Mac authored that the peer has not pulled yet is unknowable without asking; the page shows the log size instead."""
    try:
        return db.one("SELECT COUNT(*) n FROM node_chg")["n"]
    except Exception:
        return None
