"""Disk index, after the 2T5 Assets rule: ONE Re-index button per drive, a clean rebuild into a stage that replaces the old
index only after a COMPLETE walk with the drive's identity proven, and a snapshot history (counts + what was added /
removed / changed). Borrowed from 01-APPS/assets/code (diskindex.py, indexer.py and reindex.py as they stood at the re-sync of 2026-11-01,
copies; the Assets repo still had uncommitted edits then, see docs/BORROWED.md): path normalising, FTS prefix-phrase query builder, and
the stage-and-swap Re-index (scan into a stage database, snapshot of the old index, diff with moved / renamed, one-transaction swap up to
150,000 changed rows or chunked behind a crash marker). Read-only on the volume: scandir + lstat, never opens a file, never writes.
A card is indexed by names, sizes and dates only. Not run on a drive that has an offload running."""
from __future__ import annotations
import gzip, json, os, re, sqlite3, threading, time
from . import audit, choice, config, engine

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ix_drive(key TEXT PRIMARY KEY, name TEXT, serial TEXT, uuid TEXT, capacity INTEGER, kind TEXT, last_seen TEXT, attached INTEGER NOT NULL DEFAULT 0, mount TEXT);
CREATE TABLE IF NOT EXISTS ix_snap(id INTEGER PRIMARY KEY, drive_key TEXT NOT NULL, started TEXT, finished TEXT, state TEXT, files INTEGER, bytes INTEGER, complete INTEGER, added INTEGER, removed INTEGER, changed INTEGER, note TEXT);
CREATE TABLE IF NOT EXISTS ix_file(snap_id INTEGER, path TEXT, size INTEGER, mtime INTEGER);
CREATE INDEX IF NOT EXISTS ix_file_snap ON ix_file(snap_id);
CREATE TABLE IF NOT EXISTS ix_cur(id INTEGER PRIMARY KEY, drive_key TEXT NOT NULL, path TEXT NOT NULL, name TEXT NOT NULL, size INTEGER, mtime INTEGER);
CREATE INDEX IF NOT EXISTS ix_cur_drive ON ix_cur(drive_key, path);
CREATE INDEX IF NOT EXISTS ix_cur_ns ON ix_cur(name, size);
CREATE VIRTUAL TABLE IF NOT EXISTS ix_fts USING fts5(name, path, content='ix_cur', content_rowid='id', tokenize="unicode61 remove_diacritics 2 tokenchars '-:./_'", prefix='2 3');
CREATE TABLE IF NOT EXISTS ix_dir(drive_key TEXT NOT NULL, path TEXT NOT NULL, mtime INTEGER, user_created INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(drive_key, path)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS px_drive(slot INTEGER NOT NULL, key TEXT NOT NULL, peer TEXT, name TEXT, serial TEXT, uuid TEXT, capacity INTEGER, kind TEXT, last_seen TEXT, attached INTEGER, files INTEGER, snap_id INTEGER, snap_finished TEXT, pulled TEXT, PRIMARY KEY(slot,key));
CREATE TABLE IF NOT EXISTS px_cur(slot INTEGER NOT NULL, drive_key TEXT NOT NULL, path TEXT NOT NULL, name TEXT NOT NULL, size INTEGER, mtime INTEGER, PRIMARY KEY(slot,drive_key,path)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS px_stage(slot INTEGER NOT NULL, drive_key TEXT NOT NULL, path TEXT NOT NULL, name TEXT NOT NULL, size INTEGER, mtime INTEGER);
CREATE TABLE IF NOT EXISTS ix_swap_pending(drive_key TEXT PRIMARY KEY, ts TEXT NOT NULL, snap_path TEXT);
CREATE TABLE IF NOT EXISTS ix_archive(id INTEGER PRIMARY KEY, drive_key TEXT NOT NULL, drive_name TEXT, project TEXT NOT NULL, label TEXT NOT NULL, from_ts TEXT, to_ts TEXT, files INTEGER NOT NULL, bytes INTEGER NOT NULL, created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_archive_drive ON ix_archive(drive_key, id);
CREATE TABLE IF NOT EXISTS ix_acur(id INTEGER PRIMARY KEY, archive_id INTEGER NOT NULL, path TEXT NOT NULL, name TEXT NOT NULL, size INTEGER, mtime INTEGER);
CREATE INDEX IF NOT EXISTS ix_acur_path ON ix_acur(archive_id, path);
CREATE INDEX IF NOT EXISTS ix_acur_ns ON ix_acur(name, size);
CREATE VIRTUAL TABLE IF NOT EXISTS ix_afts USING fts5(name, path, content='ix_acur', content_rowid='id', tokenize="unicode61 remove_diacritics 2 tokenchars '-:./_'", prefix='2 3');
CREATE TRIGGER IF NOT EXISTS ix_acur_ro_u BEFORE UPDATE ON ix_acur BEGIN SELECT RAISE(ABORT,'an archived list is read-only'); END;
CREATE TRIGGER IF NOT EXISTS ix_acur_ro_d BEFORE DELETE ON ix_acur BEGIN SELECT RAISE(ABORT,'an archived list is read-only'); END;
CREATE TRIGGER IF NOT EXISTS ix_archive_ro_u BEFORE UPDATE ON ix_archive BEGIN SELECT RAISE(ABORT,'an archived list is read-only'); END;
CREATE TRIGGER IF NOT EXISTS ix_archive_ro_d BEFORE DELETE ON ix_archive BEGIN SELECT RAISE(ABORT,'an archived list is read-only'); END;
CREATE TABLE IF NOT EXISTS ix_format(
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, host TEXT NOT NULL, old_key TEXT NOT NULL, new_key TEXT, serial TEXT, old_name TEXT, new_name TEXT, fs_from TEXT, fs_to TEXT, capacity INTEGER,
  archive_id INTEGER, files INTEGER, bytes INTEGER, project TEXT, by_who TEXT, audit_ref TEXT);
CREATE TRIGGER IF NOT EXISTS ix_format_ro_u BEFORE UPDATE ON ix_format BEGIN SELECT RAISE(ABORT,'append-only'); END;
CREATE TRIGGER IF NOT EXISTS ix_format_ro_d BEFORE DELETE ON ix_format BEGIN SELECT RAISE(ABORT,'append-only'); END;
CREATE TABLE IF NOT EXISTS px_format(
  slot INTEGER NOT NULL, id INTEGER NOT NULL, ts TEXT, host TEXT, old_key TEXT, new_key TEXT, serial TEXT, old_name TEXT, new_name TEXT, fs_from TEXT, fs_to TEXT, capacity INTEGER,
  archive_id INTEGER, files INTEGER, bytes INTEGER, project TEXT, by_who TEXT, PRIMARY KEY(slot,id));
CREATE TABLE IF NOT EXISTS px_archive(
  slot INTEGER NOT NULL, id INTEGER NOT NULL, drive_key TEXT, drive_name TEXT, project TEXT, label TEXT, files INTEGER, bytes INTEGER, created TEXT, PRIMARY KEY(slot,id));
"""
# a chunked swap (too big for one transaction) leaves ix_swap_pending behind if it dies: the saved snapshot is then put back at the next start
_NEW_SNAP_COLS = (("moved", "INTEGER"), ("renamed", "INTEGER"), ("snap_path", "TEXT"), ("changes_path", "TEXT"))      # 2026-11-01, from Assets' index_history
# a soft remove is two stamps on the drive row (removed_at / restored_at, the same shape and the same maximum-merge as a deleted project or report);
# the file-index rows stay where they are, hidden, so Undo is instant. NOTHING here ever touches a drive or a file on it.
_DRIVE_COLS = (("removed_at", "TEXT"), ("restored_at", "TEXT"), ("removed_by", "TEXT"), ("project", "TEXT"))      # project (UI round 2): the project the drive's CURRENT list belongs to, when a person said so
_PX_COLS = (("removed_at", "TEXT"), ("restored_at", "TEXT"))
LIVE_D = "(d.removed_at IS NULL OR (d.restored_at IS NOT NULL AND d.restored_at >= d.removed_at))"       # SQL: the drive aliased d is not removed
KIND_LABELS = ("card", "backup drive", "ignored", "off limits", "unknown")
STAGE_SCHEMA ="CREATE TABLE files_stage(path TEXT PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL DEFAULT 0, mtime INTEGER) WITHOUT ROWID"
ATOMIC_MAX_ROWS = 150000          # a swap that changes at most this many rows runs as ONE transaction (all or nothing)


def _safe(key):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", key)[:80]


def _esc(v):
    s = "" if v is None else str(v)
    if "\\" in s or "\t" in s or "\n" in s or "\r" in s:
        s = s.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")
    return s


def _unesc(s):
    if "\\" not in s:
        return s
    out, i = [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            out.append({"t": "\t", "n": "\n", "r": "\r", "\\": "\\"}.get(s[i + 1], "\\" + s[i + 1])); i += 2
        else:
            out.append(s[i]); i += 1
    return "".join(out)


def _gz_w(path):
    return gzip.open(path, "wt", encoding="utf-8", errors="backslashreplace", newline="\n", compresslevel=4)


def _write_snapshot(c, key, path):
    """The drive's current index rows, sorted, into one gzip TSV (written beside, then renamed into place). Index data only."""
    config.makedirs(os.path.dirname(path))
    tmp = path + ".part"
    cur = c.execute("SELECT path,name,size,mtime FROM ix_cur WHERE drive_key=? ORDER BY path", (key,))
    with _gz_w(tmp) as g:
        while True:
            rows = cur.fetchmany(20000)
            if not rows:
                break
            g.write("".join("\t".join((_esc(r[0]), _esc(r[1]), str(r[2] or 0), "" if r[3] is None else str(r[3]))) + "\n" for r in rows))
    os.rename(tmp, path)


def _read_snapshot(path):
    with gzip.open(path, "rt", encoding="utf-8", errors="replace", newline="\n") as g:
        for line in g:
            f = line.rstrip("\n").split("\t")
            if len(f) >= 4:
                yield (_unesc(f[0]), _unesc(f[1]), int(f[2] or 0), int(f[3]) if f[3] else None)


def _write_changes(c, path):
    """Change list of the temp tables: a added, r removed, c changed, m moved, n renamed; each sorted by path."""
    config.makedirs(os.path.dirname(path))
    tmp = path + ".part"
    sqls = [("a", "SELECT path, size, '' FROM ad WHERE n NOT IN (SELECT anum FROM pairs)"),
            ("r", "SELECT p, sz, '' FROM rm WHERE id NOT IN (SELECT oid FROM pairs)"),
            ("c", "SELECT pp, nsz, osz||'>'||nsz||' '||COALESCE(omt,'')||'>'||COALESCE(nmt,'') FROM up"),
            ("m", "SELECT a.path, a.size, r.p FROM pairs x JOIN ad a ON a.n=x.anum JOIN rm r ON r.id=x.oid WHERE x.k='m'"),
            ("n", "SELECT a.path, a.size, r.p FROM pairs x JOIN ad a ON a.n=x.anum JOIN rm r ON r.id=x.oid WHERE x.k='n'")]
    with _gz_w(tmp) as g:
        for k, sql in sqls:
            rows = c.execute("SELECT * FROM (" + sql + ") ORDER BY 1")
            while True:
                batch = rows.fetchmany(20000)
                if not batch:
                    break
                g.write("".join("\t".join((k, _esc(r[0]), str(r[1] or 0), _esc(r[2]))) + "\n" for r in batch))
    os.rename(tmp, path)


def is_removed(r):
    """A drive row (or a peer row) that is currently removed from the index: removed_at is set and no restore is as new."""
    return bool(r.get("removed_at")) and (not r.get("restored_at") or r["restored_at"] < r["removed_at"])


def kind_label(row, role=None):
    """What the index card says the volume IS NOW: card / backup drive / ignored / off limits / unknown. `role` is the remembered ask-once answer (card, target, ignore, off_limits) when there is one;
    it wins over what the volume was when it was indexed. A 2T5-* / 4TE## name (or a system volume) can NEVER show 'card', whatever was stored then or chosen since."""
    blocked = choice.name_blocked(row.get("name"))
    role = role or remembered_role(row)                  # a remembered answer is used even where the caller did not look it up (peer rows, exports)
    if role == "off_limits":
        return "off limits"
    if role == "ignore":
        return "ignored"
    if role == "target":
        return "backup drive"
    if role == "card":
        return "unknown" if blocked else "card"
    k = row.get("kind")
    if blocked:
        return "backup drive" if k == "drive" else "unknown"
    return {"card": "card", "drive": "backup drive"}.get(k, "unknown")


def remembered_drive_key(row):
    """The drive_key in /api/drives/all for an indexed drive (drive_choice first, then a name-only choice row, then drive table d:<id>), or None. Never raises."""
    try:
        r = choice.find({"volume_uuid": row.get("uuid"), "hw_serial": row.get("serial"), "name": row.get("name"), "capacity": row.get("capacity")})
        if r and r.get("drive_key"):
            return r["drive_key"]
        from . import db as _db
        if row.get("name"):
            r2 = _db.one("SELECT drive_key FROM drive_choice WHERE volume_uuid IS NULL AND lower(name)=?", (choice._norm(row["name"]),))
            if r2 and r2.get("drive_key"):
                return r2["drive_key"]
        if row.get("uuid"):
            d = _db.one("SELECT id FROM drive WHERE upper(volume_uuid)=upper(?)", (row["uuid"],))
            if d:
                return "d:%s" % d["id"]
    except Exception:
        pass
    return None


def remembered_role(row):
    """The ask-once answer for an indexed drive (choice.find: UUID, else serial + same name, else name + capacity), or None. Never raises."""
    try:
        r = choice.find({"volume_uuid": row.get("uuid"), "hw_serial": row.get("serial"), "name": row.get("name"), "capacity": row.get("capacity")})
        return r["role"] if r else None
    except Exception:
        return None


def _days_since(ts, now=None):
    try:
        t = time.mktime(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError):
        return None
    return max(0, int(((now or time.time()) - t) // 86400))


class BadPath(ValueError):
    pass


def normalize_path(path):
    if path is None: return ""
    if not isinstance(path, str) or "\x00" in path or len(path) > 4096: raise BadPath("invalid path")
    parts = []
    for seg in path.split("/"):
        if seg in ("", "."): continue
        if seg == "..": raise BadPath("'..' is not allowed in a path")
        parts.append(seg)
    return "/".join(parts)


def build_fts_query(text):
    phrases = []
    for tok in (text or "").split():
        for piece in tok.split("/"):
            if piece and re.search(r"[A-Za-z0-9À-￿]", piece):
                phrases.append('"' + piece.replace('"', '""') + '"*')
    return " ".join(phrases) or None


class _ClosingConn(sqlite3.Connection):
    """`with conn:` commits or rolls back AND closes (the plain sqlite3 `with` leaves the file handle open until garbage collection)."""
    def __exit__(self, *a):
        try:
            return super().__exit__(*a)
        finally:
            self.close()


class DiskIndex:
    def __init__(self, path=None):
        self.path = path or config.path("index", "index.db")
        config.makedirs(os.path.dirname(self.path))
        self.lock = threading.RLock()
        self.running = {}
        self.stage_dir = os.path.join(os.path.dirname(self.path), "stage")
        self.hist_dir = os.path.join(os.path.dirname(self.path), "history")
        c = self._c(); c.executescript(_SCHEMA)
        have = {r[1] for r in c.execute("PRAGMA table_info(ix_snap)")}
        for col, ddl in _NEW_SNAP_COLS:
            if col not in have:
                c.execute("ALTER TABLE ix_snap ADD COLUMN %s %s" % (col, ddl))
        for tbl, cols in (("ix_drive", _DRIVE_COLS), ("px_drive", _PX_COLS)):
            have = {r[1] for r in c.execute("PRAGMA table_info(%s)" % tbl)}
            for col, ddl in cols:
                if col not in have:
                    c.execute("ALTER TABLE %s ADD COLUMN %s %s" % (tbl, col, ddl))
        c.commit(); c.close()
        self.role_lookup = remembered_role           # swappable (tests, a Mac whose ask-once table is elsewhere)
        self.recover_pending()

    def _c(self):
        c = sqlite3.connect(self.path, timeout=30, factory=_ClosingConn)      # `with self._c() as c` also CLOSES it (sqlite3's own `with` only commits: every call leaked a file handle, live 2026-11-10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        return c

    # ---- drives ----------------------------------------------------------
    def see(self, v, kind):
        key = v.get("volume_uuid") or v.get("hw_serial") or "name:" + v["name"]
        with self.lock, self._c() as c:
            c.execute("INSERT INTO ix_drive(key,name,serial,uuid,capacity,kind,last_seen,attached,mount) VALUES(?,?,?,?,?,?,?,1,?) ON CONFLICT(key) DO UPDATE SET "
                      "name=excluded.name, serial=COALESCE(excluded.serial,serial), uuid=COALESCE(excluded.uuid,uuid), capacity=excluded.capacity, kind=excluded.kind, last_seen=excluded.last_seen, attached=1, mount=excluded.mount",
                      (key, v["name"], v.get("hw_serial"), v.get("volume_uuid"), v.get("capacity"), kind, time.strftime("%Y-%m-%dT%H:%M:%S"), v["mount"]))
            cur = c.execute("SELECT removed_at, restored_at FROM ix_drive WHERE key=?", (key,)).fetchone()
            if cur and is_removed(dict(cur)):             # plugged in again = a new intent: it is indexed again like any drive (the remove is undone, audited)
                c.execute("UPDATE ix_drive SET restored_at=? WHERE key=?", (self._stamp(cur["removed_at"], cur["restored_at"]), key))
                audit.log("index_restored", drive=v["name"], key=key, why="plugged in again")
        return key

    def gone(self, mount):
        with self.lock, self._c() as c:
            c.execute("UPDATE ix_drive SET attached=0 WHERE mount=?", (mount,))

    @staticmethod
    def _stamp(*olds):
        """A stamp newer than any the other Mac may have written (dual.stamp: wall clock, never below the newest old stamp + 1 ms)."""
        from . import dual
        return dual.stamp(dual.max_stamp(*olds))

    def drives(self, show="live", kind=None, away_days=None, now=None):
        """The index cards. show: live (default) | removed | all. kind: one of KIND_LABELS. away_days: only drives NOT attached whose last sight is more than N days ago
        (never seen counts as long ago). Each row carries kind_label (the volume's role NOW), never_card, days_away, removed. `kind` stays what it was when indexed (history is not rewritten)."""
        if show not in ("live", "removed", "all"):
            raise ValueError("show is live, removed or all")
        if kind and kind not in KIND_LABELS:
            raise ValueError("kind is one of: " + ", ".join(KIND_LABELS))
        with self._c() as c:
            rows = [dict(r) for r in c.execute("SELECT * FROM ix_drive ORDER BY name COLLATE NOCASE, key")]
            out = []
            for r in rows:
                r["removed"] = is_removed(r)
                if (show == "live" and r["removed"]) or (show == "removed" and not r["removed"]):
                    continue
                role = self.role_lookup(r) if self.role_lookup else None
                r["role"] = role
                r["drive_key"] = remembered_drive_key(r) if self.role_lookup is remembered_role else None
                r["kind_label"] = kind_label(r, role)
                r["never_card"] = choice.name_blocked(r.get("name")) is not None
                r["days_away"] = None if r["attached"] else _days_since(r.get("last_seen"), now)
                if kind and r["kind_label"] != kind:
                    continue
                if away_days is not None and (r["attached"] or (r["days_away"] is not None and r["days_away"] <= int(away_days))):
                    continue
                s = c.execute("SELECT * FROM ix_snap WHERE drive_key=? AND complete=1 ORDER BY id DESC LIMIT 1", (r["key"],)).fetchone()
                r["last"] = dict(s) if s else None
                r["running"] = r["key"] in self.running
                r["files"] = c.execute("SELECT COUNT(*) FROM ix_cur WHERE drive_key=?", (r["key"],)).fetchone()[0]
                r["archives"] = c.execute("SELECT COUNT(*) FROM ix_archive WHERE drive_key=?", (r["key"],)).fetchone()[0]
                r["project_guessed"] = not r.get("project")
                if not r.get("project"):
                    r["project"] = self.guess_project(r)             # prefill for "New project: which project does the old list belong to?"
                out.append(r)
        return out

    @staticmethod
    def guess_project(d):
        """The project a drive most likely holds: the newest offload whose copy went to a volume of this name. Reads DIT+'s own database only; None when unknown."""
        try:
            from . import db as _db
            nm = (d.get("name") or "").strip()
            if not nm:
                return None
            r = _db.one("SELECT p.name FROM job j JOIN job_dest jd ON jd.job_id=j.id JOIN project p ON p.id=j.project_id WHERE jd.root=? OR jd.root LIKE ? ESCAPE '\\' ORDER BY j.id DESC LIMIT 1",
                        ("/Volumes/" + nm, "%/" + nm.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")))
            return r["name"] if r else None
        except Exception:
            return None

    # ---- remove from the index (soft) and Undo -----------------------------------------------------------------------
    def forget(self, keys, busy=lambda mount: False, by="user"):
        """Take drives / cards off the index page. Only index rows are hidden (a stamp on the drive row); nothing on any drive is read, written or deleted, and the
        file-index rows stay so Undo (restore) brings it all back. Refused for a drive that is being indexed, has a swap unfinished, or (attached) has a copy running.
        -> {"removed": [{key,name,files,removed_at}], "refused": [{key,name,reason}], "missing": [key]}"""
        out = {"removed": [], "refused": [], "missing": []}
        with self.lock, self._c() as c:
            for key in dict.fromkeys(keys):
                d = c.execute("SELECT * FROM ix_drive WHERE key=?", (key,)).fetchone()
                if not d:
                    out["missing"].append(key); continue
                d = dict(d)
                if is_removed(d):
                    continue                                              # already removed: nothing to do, not an error
                why = None
                if key in self.running:
                    why = "it is being indexed right now"
                elif c.execute("SELECT 1 FROM ix_swap_pending WHERE drive_key=?", (key,)).fetchone():
                    why = "an index update on it is unfinished"
                elif d["attached"] and d["mount"] and busy(d["mount"]):
                    why = "it is plugged in and a copy is running on it"
                if why:
                    out["refused"].append({"key": key, "name": d["name"], "reason": why}); continue
                at = self._stamp(d["removed_at"], d["restored_at"])
                c.execute("UPDATE ix_drive SET removed_at=?, removed_by=? WHERE key=?", (at, by, key))
                n = c.execute("SELECT COUNT(*) FROM ix_cur WHERE drive_key=?", (key,)).fetchone()[0]
                out["removed"].append({"key": key, "name": d["name"], "files": n, "removed_at": at})
        for r in out["removed"]:
            audit.log("index_removed", drive=r["name"], key=r["key"], files=r["files"], by=by, note="index rows hidden; nothing on the drive was touched")
        return out

    def restore(self, keys, by="user"):
        """Undo a remove: stamp restored_at newer than removed_at. -> {"restored": [{key,name}], "missing": [key]}"""
        out = {"restored": [], "missing": []}
        with self.lock, self._c() as c:
            for key in dict.fromkeys(keys):
                d = c.execute("SELECT * FROM ix_drive WHERE key=?", (key,)).fetchone()
                if not d:
                    out["missing"].append(key); continue
                d = dict(d)
                if not is_removed(d):
                    continue
                c.execute("UPDATE ix_drive SET restored_at=? WHERE key=?", (self._stamp(d["removed_at"], d["restored_at"]), key))
                out["restored"].append({"key": key, "name": d["name"]})
        for r in out["restored"]:
            audit.log("index_restored", drive=r["name"], key=r["key"], by=by)
        return out

    # ---- re-index: stage, then swap ---------------------------------------
    MODES = ("refresh", "new_project")

    def reindex(self, key, busy=lambda mount: False, wait=False, mode="refresh", project=None):
        """Re-index one drive. mode 'refresh' (today's button): same project, the list is read again and replaced, History keeps what changed. mode 'new_project': the drive starts a new project;
        after a COMPLETE scan the current list is saved as a read-only ARCHIVE of `project` (browsable and searchable, never changed or deleted) and the fresh list starts empty-then-full.
        Both only read the drive. `project` for refresh just records which project the list belongs to (optional); for new_project it names the project the OLD list belongs to (required)."""
        if mode not in self.MODES:
            return {"ok": False, "error": "mode is refresh or new_project"}
        project = re.sub(r"\s+", " ", str(project)).strip() if project not in (None, "") else None
        if project is not None and len(project) > 120:
            return {"ok": False, "error": "the project name is 120 characters at most"}
        with self.lock, self._c() as c:
            d = c.execute("SELECT * FROM ix_drive WHERE key=?", (key,)).fetchone()
            if not d: return {"ok": False, "error": "unknown drive"}
            if is_removed(dict(d)): return {"ok": False, "error": "it is removed from the index: restore it first"}
            if key in self.running: return {"ok": False, "error": "already indexing"}
            if not d["attached"] or not d["mount"] or not os.path.isdir(d["mount"]): return {"ok": False, "error": "drive not attached"}
            if busy(d["mount"]): return {"ok": False, "error": "an offload is running on this drive; the index waits for it"}
            if mode == "new_project":
                project = project or d["project"] or self.guess_project(dict(d))
                if not project:
                    return {"ok": False, "error": "say which project the old list belongs to: it is kept as an archive of that project"}
            elif project:
                c.execute("UPDATE ix_drive SET project=? WHERE key=?", (project, key))
            self.running[key] = {"files": 0}
        t = threading.Thread(target=self._run, args=(dict(d), mode, project), daemon=True)
        t.start()
        if wait: t.join()
        return {"ok": True, "mode": mode, "project": project}

    def _archive_current(self, key, d, project):
        """Save the drive's current list as a read-only archive and empty the current list, in ONE transaction. -> archive id, or None when there is no list. Index data only: nothing on any drive is touched."""
        c = self._c()
        c.isolation_level = None
        try:
            c.execute("BEGIN IMMEDIATE")
            n, nb = c.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM ix_cur WHERE drive_key=?", (key,)).fetchone()
            if not n:
                c.execute("ROLLBACK")
                return None
            prev = c.execute("SELECT COALESCE(MAX(created),'') FROM ix_archive WHERE drive_key=?", (key,)).fetchone()[0]
            frm, to = c.execute("SELECT MIN(started), MAX(finished) FROM ix_snap WHERE drive_key=? AND complete=1 AND finished>?", (key, prev)).fetchone()
            now = time.strftime("%Y-%m-%dT%H:%M:%S")
            name = d.get("name") or key
            label = "%s, as it was for %s, last indexed %s" % (name, project, (to or now)[:10])
            cur = c.execute("INSERT INTO ix_archive(drive_key,drive_name,project,label,from_ts,to_ts,files,bytes,created) VALUES(?,?,?,?,?,?,?,?,?)", (key, name, project, label, frm, to or now, n, nb, now))
            aid = cur.lastrowid
            c.execute("INSERT INTO ix_acur(archive_id,path,name,size,mtime) SELECT ?,path,name,size,mtime FROM ix_cur WHERE drive_key=?", (aid, key))
            c.execute("INSERT INTO ix_afts(rowid,name,path) SELECT id,name,path FROM ix_acur WHERE archive_id=?", (aid,))
            c.execute("INSERT INTO ix_fts(ix_fts,rowid,name,path) SELECT 'delete', id, name, path FROM ix_cur WHERE drive_key=?", (key,))
            c.execute("DELETE FROM ix_cur WHERE drive_key=?", (key,))
            c.execute("DELETE FROM ix_dir WHERE drive_key=?", (key,))
            c.execute("UPDATE ix_drive SET project=NULL WHERE key=?", (key,))
            c.execute("COMMIT")
        except BaseException:
            try: c.execute("ROLLBACK")
            except sqlite3.Error: pass
            raise
        finally:
            c.close()
        audit.log("index_archived", drive=d.get("name"), key=key, archive=aid, project=project, files=n, note="the old list was saved as a read-only archive; nothing on the drive was touched")
        return aid

    # ---- format of a backup drive (dit/driveformat.py): the file list is saved first, the old key is retired after ------------------------------------------
    def archive_for_format(self, key, drive_name, project, *, empty_current=False):
        """Copy the drive's current list into a read-only archive in ONE transaction (the same rows and label as a new-project archive). The live list stays until the format succeeded
        (empty_current=False). -> archive id, or None when the drive has no list (a 0-file drive: nothing to save). Index data only: nothing on any drive is touched."""
        c = self._c()
        c.isolation_level = None
        try:
            c.execute("BEGIN IMMEDIATE")
            n, nb = c.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM ix_cur WHERE drive_key=?", (key,)).fetchone()
            if not n:
                c.execute("ROLLBACK")
                return None
            prev = c.execute("SELECT COALESCE(MAX(created),'') FROM ix_archive WHERE drive_key=?", (key,)).fetchone()[0]
            frm, to = c.execute("SELECT MIN(started), MAX(finished) FROM ix_snap WHERE drive_key=? AND complete=1 AND finished>?", (key, prev)).fetchone()
            now = time.strftime("%Y-%m-%dT%H:%M:%S")
            name = drive_name or key
            label = "%s, as it was for %s, last indexed %s" % (name, project, (to or now)[:10])
            cur = c.execute("INSERT INTO ix_archive(drive_key,drive_name,project,label,from_ts,to_ts,files,bytes,created) VALUES(?,?,?,?,?,?,?,?,?)", (key, name, project, label, frm, to or now, n, nb, now))
            aid = cur.lastrowid
            c.execute("INSERT INTO ix_acur(archive_id,path,name,size,mtime) SELECT ?,path,name,size,mtime FROM ix_cur WHERE drive_key=?", (aid, key))
            c.execute("INSERT INTO ix_afts(rowid,name,path) SELECT id,name,path FROM ix_acur WHERE archive_id=?", (aid,))
            if empty_current:
                c.execute("INSERT INTO ix_fts(ix_fts,rowid,name,path) SELECT 'delete', id, name, path FROM ix_cur WHERE drive_key=?", (key,))
                c.execute("DELETE FROM ix_cur WHERE drive_key=?", (key,))
                c.execute("DELETE FROM ix_dir WHERE drive_key=?", (key,))
            c.execute("COMMIT")
        except BaseException:
            try: c.execute("ROLLBACK")
            except sqlite3.Error: pass
            raise
        finally:
            c.close()
        audit.log("index_archived", drive=name, key=key, archive=aid, project=project, files=n, note="the drive's list was saved as a read-only file list before a format; nothing on the drive was touched")
        return aid

    def archive_totals(self, aid):
        """(files, bytes) of a saved list, read from its rows (not from the header), for the proof against a fresh scan."""
        with self._c() as c:
            return tuple(c.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM ix_acur WHERE archive_id=?", (int(aid),)).fetchone())

    def retire_after_format(self, old_key, new_key, rec):
        """After a successful format, in ONE transaction: the old live list is emptied (its rows are in the saved list), the old drive row is soft-removed (removed_by='format') unless
        the new key equals the old one (a serial- or name-keyed drive keeps its key), and the append-only lineage row ix_format is written. rec: the ix_format fields. -> ix_format id."""
        with self.lock:
            c = self._c()
            c.isolation_level = None
            try:
                c.execute("BEGIN IMMEDIATE")
                c.execute("INSERT INTO ix_fts(ix_fts,rowid,name,path) SELECT 'delete', id, name, path FROM ix_cur WHERE drive_key=?", (old_key,))
                c.execute("DELETE FROM ix_cur WHERE drive_key=?", (old_key,))
                c.execute("DELETE FROM ix_dir WHERE drive_key=?", (old_key,))
                if new_key != old_key:
                    d = c.execute("SELECT removed_at, restored_at FROM ix_drive WHERE key=?", (old_key,)).fetchone()
                    if d is not None:
                        c.execute("UPDATE ix_drive SET removed_at=?, removed_by='format', attached=0 WHERE key=?", (self._stamp(d["removed_at"], d["restored_at"]), old_key))
                cur = c.execute("INSERT INTO ix_format(ts,host,old_key,new_key,serial,old_name,new_name,fs_from,fs_to,capacity,archive_id,files,bytes,project,by_who,audit_ref) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (rec.get("ts") or time.strftime("%Y-%m-%dT%H:%M:%S"), rec.get("host") or "", old_key, new_key, rec.get("serial"), rec.get("old_name"), rec.get("new_name"), rec.get("fs_from"), rec.get("fs_to"),
                                 rec.get("capacity"), rec.get("archive_id"), rec.get("files"), rec.get("bytes"), rec.get("project"), rec.get("by_who"), rec.get("audit_ref")))
                fid = cur.lastrowid
                c.execute("COMMIT")
            except BaseException:
                try: c.execute("ROLLBACK")
                except sqlite3.Error: pass
                raise
            finally:
                c.close()
        return fid

    def formats(self, key=None, limit=50):
        with self._c() as c:
            if key:
                return [dict(r) for r in c.execute("SELECT * FROM ix_format WHERE new_key=? OR old_key=? ORDER BY id DESC LIMIT ?", (key, key, int(limit)))]
            return [dict(r) for r in c.execute("SELECT * FROM ix_format ORDER BY id DESC LIMIT ?", (int(limit),))]

    def serve_formats(self, limit=50):
        """The last formats of this Mac, as a SIBLING key next to `drives` in the peer payload (serve_summary stays a list)."""
        return self.formats(None, limit)

    def serve_archive_summary(self, limit=200):
        """A summary of each saved file list (label, project, dates, counts). The file rows themselves are not served (serve_rows carries ix_cur only)."""
        with self._c() as c:
            return [dict(r) for r in c.execute("SELECT id, drive_key, drive_name, project, label, files, bytes, created FROM ix_archive ORDER BY id DESC LIMIT ?", (int(limit),))]

    def peer_set_formats(self, slot, formats, archives):
        """Replace the other Mac's format lineage and file-list summaries (derived data; an older peer that sends neither key leaves the lists empty)."""
        with self.lock, self._c() as c:
            c.execute("DELETE FROM px_format WHERE slot=?", (int(slot),))
            c.executemany("INSERT OR REPLACE INTO px_format(slot,id,ts,host,old_key,new_key,serial,old_name,new_name,fs_from,fs_to,capacity,archive_id,files,bytes,project,by_who) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          [(int(slot), r.get("id"), r.get("ts"), r.get("host"), r.get("old_key"), r.get("new_key"), r.get("serial"), r.get("old_name"), r.get("new_name"), r.get("fs_from"), r.get("fs_to"),
                            r.get("capacity"), r.get("archive_id"), r.get("files"), r.get("bytes"), r.get("project"), r.get("by_who")) for r in (formats or []) if isinstance(r, dict) and r.get("id") is not None])
            c.execute("DELETE FROM px_archive WHERE slot=?", (int(slot),))
            c.executemany("INSERT OR REPLACE INTO px_archive(slot,id,drive_key,drive_name,project,label,files,bytes,created) VALUES(?,?,?,?,?,?,?,?,?)",
                          [(int(slot), r.get("id"), r.get("drive_key"), r.get("drive_name"), r.get("project"), r.get("label"), r.get("files"), r.get("bytes"), r.get("created")) for r in (archives or [])
                           if isinstance(r, dict) and r.get("id") is not None])

    def peer_formats(self, include_all=True):
        with self._c() as c:
            return [dict(r) for r in c.execute("SELECT * FROM px_format ORDER BY slot, id DESC")]

    def peer_archives(self):
        with self._c() as c:
            return [dict(r) for r in c.execute("SELECT * FROM px_archive ORDER BY slot, id DESC")]

    def _run(self, d, mode="refresh", project=None):
        """Scan into a STAGE database (never the live index), then swap it in with `apply_stage` (rule and SQL after Assets' reindex.py).
        New project: after the scan is complete and the drive's identity proven, the old list is archived first (see _archive_current), then the stage becomes the fresh list."""
        key, mount = d["key"], d["mount"]
        started = time.strftime("%Y-%m-%dT%H:%M:%S")
        errors, complete, nfiles, nbytes = [], True, 0, 0
        archived = None
        dev0 = os.stat(mount).st_dev
        try:
            os.nice(5)
        except OSError:
            pass
        sc = self._open_stage(key)
        batch = []
        def flush():
            nonlocal batch
            if batch:
                sc.executemany("INSERT OR REPLACE INTO files_stage(path,name,size,mtime) VALUES(?,?,?,?)", batch); batch = []
        def walk(p, rel):
            nonlocal complete, nfiles, nbytes
            try:
                ents = list(os.scandir(p))
            except OSError as e:
                errors.append("%s: %s" % (rel or "/", e.strerror)); return
            for e in ents:
                if engine.skip(e.name): continue
                r = rel + e.name
                try:
                    st = e.stat(follow_symlinks=False)
                    if e.is_symlink(): continue
                    if e.is_dir(follow_symlinks=False):
                        if st.st_dev != dev0: continue
                        walk(e.path, r + "/")
                    else:
                        batch.append((r, e.name, st.st_size, int(st.st_mtime)))
                        nfiles += 1; nbytes += st.st_size
                        self.running[key]["files"] = nfiles
                        if len(batch) >= 20000: flush()
                        if nfiles % 2000 == 0: time.sleep(0.01)
                except OSError as ex:
                    errors.append("%s: %s" % (r, ex.strerror))
        try:
            walk(mount, "")
            flush(); sc.commit()
            try:
                still = os.path.isdir(mount) and os.stat(mount).st_dev == dev0     # identity proven: still mounted, same device
            except OSError:
                still = False
            if not still:
                complete = False; errors.append("the drive went away during the walk")
            if not complete or len(errors) > 50:
                with self.lock, self._c() as c:
                    c.execute("INSERT INTO ix_snap(drive_key,started,finished,state,files,bytes,complete,note) VALUES(?,?,?,?,?,?,0,?)",
                              (key, started, time.strftime("%Y-%m-%dT%H:%M:%S"), "kept old index", nfiles, nbytes, json.dumps({"errors": errors[:20]})))
                    c.commit()
                return
            sc.close(); sc = None
            with self.lock:
                if mode == "new_project":
                    archived = self._archive_current(key, d, project)
                self.apply_stage(key, started, errors, extra={"mode": mode, "project_archived": project, "archive_id": archived} if mode == "new_project" else None)
                self._prune_missing_dirs(key, mount)
        except Exception as ex:
            msg = "%s: %s" % (type(ex).__name__, ex)
            if archived:
                msg += " (the old list is safe as archive %d; run Refresh index to fill the new list)" % archived
            with self.lock, self._c() as c:
                c.execute("INSERT INTO ix_snap(drive_key,started,finished,state,files,bytes,complete,note) VALUES(?,?,?,?,?,?,0,?)",
                          (key, started, time.strftime("%Y-%m-%dT%H:%M:%S"), "kept old index" if not archived else "old list archived", nfiles, nbytes, json.dumps({"errors": [msg]})))
                c.commit()
        finally:
            if sc is not None:
                try: sc.close()
                except sqlite3.Error: pass
            self.running.pop(key, None)

    # ---- stage + swap ------------------------------------------------------
    def _stage_file(self, key):
        return os.path.join(self.stage_dir, _safe(key) + ".db")

    def _open_stage(self, key):
        """A fresh, empty stage database for one scan (the file is re-used: its table is dropped and rebuilt; nothing is ever deleted)."""
        config.makedirs(self.stage_dir)
        c = sqlite3.connect(self._stage_file(key), timeout=30, check_same_thread=False)
        c.execute("PRAGMA journal_mode=OFF"); c.execute("PRAGMA synchronous=OFF")
        c.execute("DROP TABLE IF EXISTS files_stage")
        c.execute(STAGE_SCHEMA)
        return c

    def apply_stage(self, key, started, errors, extra=None):
        """Swap the stage into the live index: save the old index as a compressed snapshot, diff (added / removed / changed / moved / renamed),
        apply as ONE transaction up to ATOMIC_MAX_ROWS (all or nothing), else in chunks behind a swap_pending marker (a crash puts the snapshot back)."""
        ts = time.strftime("%Y%m%d-%H%M%S")
        stage = self._stage_file(key)
        c = self._c()
        c.isolation_level = None
        try:
            c.execute("ATTACH DATABASE ? AS st", (stage,))
            for t in ("rm", "ad", "up", "pairs"):
                c.execute("DROP TABLE IF EXISTS temp.%s" % t)
            old_total = c.execute("SELECT COUNT(*) FROM ix_cur WHERE drive_key=?", (key,)).fetchone()[0]
            snap_rel = None
            if old_total > 0:
                snap_rel = os.path.join(_safe(key), ts + ".snapshot.tsv.gz")
                _write_snapshot(c, key, os.path.join(self.hist_dir, snap_rel))
            c.execute("CREATE TEMP TABLE rm AS SELECT f.id id, f.path p, f.name n, f.size sz, f.mtime mt FROM ix_cur f WHERE f.drive_key=? AND NOT EXISTS "
                      "(SELECT 1 FROM st.files_stage s WHERE s.path=f.path)", (key,))
            c.execute("CREATE TEMP TABLE ad (n INTEGER PRIMARY KEY, path, name, size, mtime)")
            c.execute("INSERT INTO ad(path,name,size,mtime) SELECT s.path,s.name,s.size,s.mtime FROM st.files_stage s WHERE NOT EXISTS "
                      "(SELECT 1 FROM ix_cur f WHERE f.drive_key=? AND f.path=s.path)", (key,))
            c.execute("CREATE TEMP TABLE up AS SELECT f.id id, f.path pp, f.size osz, s.size nsz, f.mtime omt, s.mtime nmt FROM ix_cur f "
                      "JOIN st.files_stage s ON s.path=f.path WHERE f.drive_key=? AND (f.size IS NOT s.size OR f.mtime IS NOT s.mtime)", (key,))
            c.execute("CREATE INDEX temp.i_rm_ns ON rm(n, sz)"); c.execute("CREATE INDEX temp.i_rm_ss ON rm(sz, mt)")
            c.execute("CREATE INDEX temp.i_ad_ns ON ad(name, size)"); c.execute("CREATE INDEX temp.i_ad_ss ON ad(size, mtime)")
            c.execute("CREATE TEMP TABLE pairs (oid INTEGER PRIMARY KEY, anum INTEGER UNIQUE, k TEXT)")
            # moved: same name and size, exactly one candidate on each side
            c.execute("INSERT OR IGNORE INTO pairs SELECT r.id, a.n, 'm' FROM rm r JOIN ad a ON a.name=r.n AND a.size=r.sz WHERE r.sz>0 AND "
                      "(SELECT COUNT(*) FROM rm r2 WHERE r2.n=r.n AND r2.sz=r.sz)=1 AND (SELECT COUNT(*) FROM ad a2 WHERE a2.name=a.name AND a2.size=a.size)=1")
            # renamed: same size and modified date, a different name, exactly one candidate on each side
            c.execute("INSERT OR IGNORE INTO pairs SELECT r.id, a.n, 'n' FROM rm r JOIN ad a ON a.size=r.sz AND a.mtime=r.mt AND a.name<>r.n "
                      "WHERE r.sz>0 AND r.mt IS NOT NULL AND r.id NOT IN (SELECT oid FROM pairs) AND a.n NOT IN (SELECT anum FROM pairs) AND "
                      "(SELECT COUNT(*) FROM rm r2 WHERE r2.sz=r.sz AND r2.mt=r.mt AND r2.id NOT IN (SELECT oid FROM pairs))=1 AND "
                      "(SELECT COUNT(*) FROM ad a2 WHERE a2.size=a.size AND a2.mtime=a.mtime AND a2.n NOT IN (SELECT anum FROM pairs))=1")
            one = lambda sql, *a: c.execute(sql, a).fetchone()[0]
            n_moved, n_renamed = one("SELECT COUNT(*) FROM pairs WHERE k='m'"), one("SELECT COUNT(*) FROM pairs WHERE k='n'")
            n_added = one("SELECT COUNT(*) FROM ad") - n_moved - n_renamed
            n_removed = one("SELECT COUNT(*) FROM rm") - n_moved - n_renamed
            n_changed = one("SELECT COUNT(*) FROM up")
            changes_rel = None
            if old_total > 0:
                changes_rel = os.path.join(_safe(key), ts + ".changes.tsv.gz")
                _write_changes(c, os.path.join(self.hist_dir, changes_rel))
            n_ad, n_rm, n_up = (one("SELECT COALESCE(MAX(n),0) FROM ad"), one("SELECT COALESCE(MAX(rowid),0) FROM rm"), one("SELECT COALESCE(MAX(rowid),0) FROM up"))
            atomic = (n_ad + n_rm + n_up) <= ATOMIC_MAX_ROWS
            if atomic:
                c.execute("BEGIN IMMEDIATE")
            else:
                c.execute("INSERT OR REPLACE INTO ix_swap_pending(drive_key,ts,snap_path) VALUES(?,?,?)", (key, ts, snap_rel))
            def chunks(hi):
                lo = 1
                while lo <= hi:
                    yield lo, min(lo + 19999, hi); lo += 20000
            def step():
                if not atomic:
                    c.execute("COMMIT"); c.execute("BEGIN IMMEDIATE")
            try:
                if not atomic:
                    c.execute("BEGIN IMMEDIATE")
                top = one("SELECT COALESCE(MAX(id),0) FROM ix_cur")
                for lo, hi in chunks(n_ad):
                    c.execute("INSERT INTO ix_cur(drive_key,path,name,size,mtime) SELECT ?,path,name,size,mtime FROM ad WHERE n BETWEEN ? AND ?", (key, lo, hi)); step()
                c.execute("INSERT INTO ix_fts(rowid,name,path) SELECT id,name,path FROM ix_cur WHERE drive_key=? AND id>?", (key, top))
                for lo, hi in chunks(n_rm):
                    c.execute("INSERT INTO ix_fts(ix_fts,rowid,name,path) SELECT 'delete', id, n, p FROM rm WHERE rowid BETWEEN ? AND ?", (lo, hi))
                    c.execute("DELETE FROM ix_cur WHERE id IN (SELECT id FROM rm WHERE rowid BETWEEN ? AND ?)", (lo, hi)); step()
                for lo, hi in chunks(n_up):
                    c.execute("UPDATE ix_cur SET size=u.nsz, mtime=u.nmt FROM up u WHERE ix_cur.id=u.id AND u.rowid BETWEEN ? AND ?", (lo, hi)); step()
                files, nbytes = c.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM ix_cur WHERE drive_key=?", (key,)).fetchone()
                sample = lambda sql: [r[0] for r in c.execute(sql + " LIMIT 50")]
                note = json.dumps({"added": sample("SELECT path FROM ad"), "removed": sample("SELECT p FROM rm"), "changed": sample("SELECT pp FROM up"), "skipped": errors[:20], **(extra or {})})
                c.execute("INSERT INTO ix_snap(drive_key,started,finished,state,files,bytes,complete,added,removed,changed,moved,renamed,snap_path,changes_path,note) VALUES(?,?,?,?,?,?,1,?,?,?,?,?,?,?,?)",
                          (key, started, time.strftime("%Y-%m-%dT%H:%M:%S"), "done", files, nbytes, n_added, n_removed, n_changed, n_moved, n_renamed, snap_rel, changes_rel, note))
                c.execute("DELETE FROM ix_swap_pending WHERE drive_key=?", (key,))
                c.execute("COMMIT")
            except BaseException:
                try: c.execute("ROLLBACK")
                except sqlite3.Error: pass
                raise
        finally:
            for t in ("rm", "ad", "up", "pairs"):
                try: c.execute("DROP TABLE IF EXISTS temp.%s" % t)
                except sqlite3.Error: pass
            try: c.execute("DETACH DATABASE st")
            except sqlite3.Error: pass
            c.close()
        try:                                              # the stage is scratch: empty it so the file stays small (the file itself is re-used)
            sc = sqlite3.connect(stage, timeout=30); sc.execute("DROP TABLE IF EXISTS files_stage"); sc.commit(); sc.execute("VACUUM"); sc.close()
        except sqlite3.Error:
            pass

    def recover_pending(self):
        """A chunked swap that did not finish (crash) leaves a marker: put the drive's index back as the saved snapshot had it."""
        with self.lock, self._c() as c:
            rows = c.execute("SELECT * FROM ix_swap_pending").fetchall()
        for r in rows:
            key, snap = r["drive_key"], os.path.join(self.hist_dir, r["snap_path"]) if r["snap_path"] else None
            sc = self._open_stage(key)
            if snap and os.path.isfile(snap):
                sc.executemany("INSERT OR REPLACE INTO files_stage(path,name,size,mtime) VALUES(?,?,?,?)", _read_snapshot(snap)); sc.commit()
            sc.close()
            with self.lock:
                self.apply_stage(key, time.strftime("%Y-%m-%dT%H:%M:%S"), ["put back after an interrupted swap"])
            with self.lock, self._c() as c:
                c.execute("DELETE FROM ix_swap_pending WHERE drive_key=?", (key,)); c.commit()

    # ---- read ------------------------------------------------------------
    def snapshots(self, key):
        with self._c() as c:
            return [dict(r) for r in c.execute("SELECT * FROM ix_snap WHERE drive_key=? ORDER BY id DESC LIMIT 30", (key,))]

    # ---- archives: read-only lists of a drive's earlier projects --------------------------------------------------------------
    def archives(self, key):
        """The drive's archived lists, newest first: [{id, label, project, from, to, files, bytes, created, drive_key, drive}]."""
        with self._c() as c:
            keys = {key}
            for r in c.execute("SELECT old_key FROM ix_format WHERE new_key=? OR (serial IS NOT NULL AND serial=(SELECT serial FROM ix_drive WHERE key=?))", (key, key)):
                keys.add(r[0])                          # the file lists of this drive's earlier lives (it was formatted: its UUID, so its index key, changed)
            return [self._arch_row(r) for r in c.execute("SELECT * FROM ix_archive WHERE drive_key IN (%s) ORDER BY id DESC" % ",".join("?" * len(keys)), tuple(keys))]

    @staticmethod
    def _arch_row(r):
        return {"id": r["id"], "label": r["label"], "project": r["project"], "from": r["from_ts"], "to": r["to_ts"], "files": r["files"], "bytes": r["bytes"], "created": r["created"],
                "drive_key": r["drive_key"], "drive": r["drive_name"]}

    def archive(self, aid):
        with self._c() as c:
            r = c.execute("SELECT * FROM ix_archive WHERE id=?", (int(aid),)).fetchone()
        if not r:
            raise LookupError("no such archive")
        return self._arch_row(r)

    # ---- facts, icon and where_now on file rows ---------------------------------------------------------------------------------
    def _decorate(self, rows):
        """Add icon, facts (only what DIT+ already knows: no drive is read), thumb and where_now to file rows {name,size,path,drive_key,drive,attached,archived}."""
        from . import mediafacts
        try:
            kn = mediafacts.known([(r["name"], r["size"]) for r in rows])
        except Exception:                                           # no DIT+ database (the index alone): the facts stay empty, the list still works
            kn = {}
        with self._c() as c:
            cache = {}
            for r in rows:
                k = (r["name"], r["size"])
                if k not in cache:
                    cache[k] = [dict(x) for x in c.execute("SELECT d.key drive_key, d.name drive, d.attached, c.path FROM ix_cur c JOIN ix_drive d ON d.key=c.drive_key WHERE c.name=? AND c.size=? AND " + LIVE_D + " LIMIT 20", k)]
                known = kn.get(k)
                r["icon"] = mediafacts.icon_for(r["name"])
                r["facts"] = known["facts"] if known else None
                r["thumb"] = known["thumb"] if known else None
                r["where_now"] = mediafacts.where_now(r, cache[k], known)
        return rows

    def file_detail(self, key, path, archive=None, probe=False):
        """One file's row with its facts. probe=True also reads the file's technical facts with ffprobe, but only when the file is on a plugged-in drive (read-only, one file)."""
        path = normalize_path(path)
        if not path:
            raise BadPath("a file path is needed")
        with self._c() as c:
            d = c.execute("SELECT * FROM ix_drive WHERE key=?", (key,)).fetchone()
            if not d:
                raise LookupError("unknown drive")
            if archive is not None:
                r = c.execute("SELECT path,name,size,mtime FROM ix_acur WHERE archive_id=? AND path=?", (int(archive), path)).fetchone()
            else:
                r = c.execute("SELECT path,name,size,mtime FROM ix_cur WHERE drive_key=? AND path=?", (key, path)).fetchone()
        if not r:
            raise LookupError("no such file in the list")
        row = {"drive_key": key, "drive": d["name"], "attached": bool(d["attached"]), "path": r["path"], "name": r["name"], "size": r["size"], "mtime": r["mtime"], "archived": archive is not None}
        if archive is not None:
            row["archive_id"] = int(archive)
        self._decorate([row])
        if probe and d["attached"] and d["mount"] and os.path.isdir(d["mount"]):
            from . import guard, mediafacts
            if guard.silent_system(d["name"], os.path.basename(d["mount"].rstrip("/"))):
                row["probe"] = {"error": "this drive is protected: nothing is read from it here"}
            else:
                base = os.path.realpath(d["mount"])
                p = os.path.realpath(os.path.join(base, r["path"]))
                row["probe"] = mediafacts.probe(p) if os.path.commonpath([base, p]) == base else {"error": "the file is outside the drive"}
                if row["probe"] and not row["probe"].get("error"):
                    row["facts"] = row["probe"]
        elif probe:
            row["probe"] = {"error": "the drive is not plugged in"}
        return row

    # ---- manual folders in the saved index (ix_dir) ------------------------------------------------------------------------------
    def add_folder(self, key, path, mtime=None, user_created=True):
        """Record an empty / manually created folder in the drive's saved index so `/api/index/browse` shows it right away (and while unplugged)."""
        rel = normalize_path(path)
        if not key or not rel:
            raise BadPath("a folder path inside the drive is required")
        ts = int(mtime if mtime is not None else time.time())
        with self.lock, self._c() as c:
            c.execute("INSERT INTO ix_dir(drive_key,path,mtime,user_created) VALUES(?,?,?,?) ON CONFLICT(drive_key,path) DO UPDATE SET "
                      "mtime=COALESCE(excluded.mtime,ix_dir.mtime), user_created=MAX(ix_dir.user_created,excluded.user_created)",
                      (key, rel, ts, 1 if user_created else 0))
        return {"drive_key": key, "path": rel, "name": rel.split("/")[-1], "mtime": ts, "user_created": bool(user_created)}

    def is_user_folder(self, key, path):
        """True when `path` on `key` was created manually in the browser (`ix_dir.user_created = 1`)."""
        rel = normalize_path(path)
        if not key or not rel:
            return False
        with self._c() as c:
            r = c.execute("SELECT user_created FROM ix_dir WHERE drive_key=? AND path=?", (key, rel)).fetchone()
        return bool(r and r["user_created"])

    def rename_folder(self, key, old_path, new_path, mtime=None):
        """Update `ix_dir` (and any nested saved folders) after a user-created folder is renamed."""
        old_rel, new_rel = normalize_path(old_path), normalize_path(new_path)
        if not key or not old_rel or not new_rel:
            raise BadPath("both folder paths are required")
        ts = int(mtime if mtime is not None else time.time())
        old_pre, new_pre = old_rel + "/", new_rel + "/"
        with self.lock, self._c() as c:
            c.execute("UPDATE ix_dir SET path=?, mtime=? WHERE drive_key=? AND path=?", (new_rel, ts, key, old_rel))
            subs = c.execute("SELECT path FROM ix_dir WHERE drive_key=? AND path>=? AND path<?", (key, old_pre, old_pre + "\U0010ffff")).fetchall()
            for r in subs:
                c.execute("UPDATE ix_dir SET path=? WHERE drive_key=? AND path=?", (new_pre + r["path"][len(old_pre):], key, r["path"]))

    def _prune_missing_dirs(self, key, mount):
        """During a refresh scan of an attached drive, keep saved `ix_dir` folders that still exist on disk (even if empty) and drop any that no longer exist."""
        if not mount or not os.path.isdir(mount):
            return
        with self.lock, self._c() as c:
            rows = c.execute("SELECT path FROM ix_dir WHERE drive_key=?", (key,)).fetchall()
            gone = [r["path"] for r in rows if not os.path.isdir(os.path.join(mount, r["path"]))]
            if gone:
                c.executemany("DELETE FROM ix_dir WHERE drive_key=? AND path=?", [(key, p) for p in gone])

    # ---- browse and search (live list, one archive, or both) ----------------------------------------------------------------------
    def browse(self, key, path="", limit=500, archive=None, include_archives=False):
        path = normalize_path(path); pre = path + "/" if path else ""
        arch = None
        dir_rows = ()
        with self._c() as c:
            if archive is not None:
                a = c.execute("SELECT * FROM ix_archive WHERE id=?", (int(archive),)).fetchone()
                if not a:
                    raise LookupError("no such archive")
                arch = self._arch_row(a)
                key = a["drive_key"]
                rows = c.execute("SELECT path,size,mtime FROM ix_acur WHERE archive_id=? AND path>=? AND path<?", (int(archive), pre, pre + "\U0010ffff")).fetchall()
            else:
                rows = c.execute("SELECT path,size,mtime FROM ix_cur WHERE drive_key=? AND path>=? AND path<?", (key, pre, pre + "\U0010ffff")).fetchall()
                dir_rows = c.execute("SELECT path,mtime,user_created FROM ix_dir WHERE drive_key=? AND path>=? AND path<?", (key, pre, pre + "\U0010ffff")).fetchall()
            d = c.execute("SELECT name, attached FROM ix_drive WHERE key=?", (key,)).fetchone()
        folders, files = {}, []
        for r in rows:
            rest = r["path"][len(pre):]
            if "/" in rest:
                f = folders.setdefault(rest.split("/")[0], {"name": rest.split("/")[0], "files": 0, "bytes": 0}); f["files"] += 1; f["bytes"] += r["size"]
            else:
                files.append({"name": rest, "size": r["size"], "mtime": r["mtime"], "path": r["path"], "drive_key": key, "drive": d["name"] if d else None, "attached": bool(d["attached"]) if d else False,
                              "archived": arch is not None, **({"archive_id": arch["id"]} if arch else {})})
        for r in dir_rows:
            rest = r["path"][len(pre):]
            if not rest:
                continue
            seg = rest.split("/")[0]
            f = folders.setdefault(seg, {"name": seg, "files": 0, "bytes": 0})
            if "/" not in rest:
                if r["mtime"] and not f.get("mtime"):
                    f["mtime"] = r["mtime"]
                if r["user_created"]:
                    f["user_created"] = True
        files = sorted(files, key=lambda x: x["name"])[:limit]
        out = {"path": path, "folders": sorted(folders.values(), key=lambda x: x["name"])[:limit], "files": self._decorate(files)}
        if arch:
            out["archive"] = arch
            out["note"] = "%s. Read-only: this is the list as it was, not what is on the drive now." % arch["label"]
        if include_archives:
            out["archives"] = self.archives(key)
        return out

    def search(self, q, limit=100, include_archives=False, archive=None):
        """Search the live lists; include_archives=True adds archived lists (each hit says it is archived); archive=<id> searches that one archive only."""
        fq = build_fts_query(q)
        if not fq: return []
        limit = max(1, min(int(limit), 1000))
        out = []
        with self._c() as c:
            if archive is None:
                for r in c.execute("SELECT c.drive_key, d.name drive, d.attached, c.name, c.path, c.size, c.mtime FROM ix_fts f JOIN ix_cur c ON c.id=f.rowid JOIN ix_drive d ON d.key=c.drive_key WHERE ix_fts MATCH ? AND " + LIVE_D + " LIMIT ?", (fq, limit)):
                    out.append({**dict(r), "attached": bool(r["attached"]), "archived": False})
            if archive is not None or include_archives:
                args = [fq] + ([int(archive)] if archive is not None else []) + [limit]
                for r in c.execute("SELECT ar.id archive_id, ar.label archive_label, ar.project archive_project, ar.drive_key, d.name drive, d.attached, ac.name, ac.path, ac.size, ac.mtime FROM ix_afts f "
                                   "JOIN ix_acur ac ON ac.id=f.rowid JOIN ix_archive ar ON ar.id=ac.archive_id JOIN ix_drive d ON d.key=ar.drive_key WHERE ix_afts MATCH ? AND (" + LIVE_D + " OR d.removed_by='format')" +
                                   (" AND ar.id=?" if archive is not None else "") + " LIMIT ?", args):
                    out.append({**dict(r), "attached": bool(r["attached"]), "archived": True})
        self._decorate(out)
        for r in out:
            if r["archived"]:
                r["note"] = "archived, no longer on the drive" if r["where_now"]["state"] in ("moved", "missing") else "archived (the file is still on the drive)"
        return out

    # ---- the file browser (docs/BROWSER-API.md): filtered, sorted, paged listing of the saved lists. Reads the index database ONLY, never a drive. ----
    FIND_SCAN_MAX = 400000
    FIND_SORTS = ("name", "size", "mtime", "kind", "path", "drive")

    def find(self, q="", drive=None, path="", archive=None, include_archives=False, kind=None, ext=None, min_size=None, max_size=None,
             mtime_from=None, mtime_to=None, sort="name", order="asc", limit=200, offset=0):
        """-> {total, rows, facets: {kind: [{value, count}], ext: [...]}, capped, offset, limit}.
        Scope: `archive` = that one archived list; else the live lists, narrowed to `drive` (a key) and to the folder `path` (everything below it); include_archives adds archived lists.
        q is the same prefix-phrase match as search(). kind = video|audio|image|doc|other; ext = one extension without the dot. Size in bytes, mtime as epoch seconds.
        Facets are worked out on the rows that pass the text, size and date filters (kind counts ignore the kind filter, ext counts ignore the ext filter), so a chip always shows what choosing it would give."""
        from . import mediafacts
        limit = max(1, min(int(limit), 1000)); offset = max(0, int(offset))
        sort = sort if sort in self.FIND_SORTS else "name"
        desc = str(order).lower() == "desc"
        path = normalize_path(path); pre = (path + "/") if path else ""
        fq = None
        if q and str(q).strip():
            fq = build_fts_query(str(q))
            if not fq:
                return {"total": 0, "rows": [], "facets": {"kind": [], "ext": []}, "capped": False, "offset": offset, "limit": limit}

        def extra(a, pfx, args):
            sql = ""
            if pre:
                sql += " AND %s.path>=? AND %s.path<?" % (a, a); args += [pre, pre + "\U0010ffff"]
            if min_size is not None:
                sql += " AND %s.size>=?" % a; args.append(int(min_size))
            if max_size is not None:
                sql += " AND %s.size<=?" % a; args.append(int(max_size))
            if mtime_from is not None:
                sql += " AND %s.mtime>=?" % a; args.append(int(mtime_from))
            if mtime_to is not None:
                sql += " AND %s.mtime<=?" % a; args.append(int(mtime_to))
            return sql

        rows, capped = [], False
        with self._c() as c:
            if archive is None:
                args = []
                sql = "SELECT c.drive_key, d.name drive, d.attached, c.path, c.name, c.size, c.mtime FROM ix_cur c JOIN ix_drive d ON d.key=c.drive_key" + (" JOIN ix_fts f ON f.rowid=c.id" if fq else "") + " WHERE " + LIVE_D
                if fq:
                    sql += " AND ix_fts MATCH ?"; args.append(fq)
                if drive:
                    sql += " AND c.drive_key=?"; args.append(drive)
                sql += extra("c", pre, args) + " LIMIT ?"; args.append(self.FIND_SCAN_MAX + 1)
                for r in c.execute(sql, args):
                    rows.append({**dict(r), "attached": bool(r["attached"]), "archived": False})
            if archive is not None or include_archives:
                args = []
                sql = "SELECT ar.id archive_id, ar.label archive_label, ar.project archive_project, ar.drive_key, d.name drive, d.attached, ac.path, ac.name, ac.size, ac.mtime FROM ix_acur ac JOIN ix_archive ar ON ar.id=ac.archive_id JOIN ix_drive d ON d.key=ar.drive_key" + (" JOIN ix_afts f ON f.rowid=ac.id" if fq else "") + " WHERE " + LIVE_D
                if fq:
                    sql += " AND ix_afts MATCH ?"; args.append(fq)
                if archive is not None:
                    sql += " AND ar.id=?"; args.append(int(archive))
                elif drive:
                    sql += " AND ar.drive_key=?"; args.append(drive)
                sql += extra("ac", pre, args) + " LIMIT ?"; args.append(self.FIND_SCAN_MAX + 1)
                for r in c.execute(sql, args):
                    rows.append({**dict(r), "attached": bool(r["attached"]), "archived": True})
        if len(rows) > self.FIND_SCAN_MAX:
            rows, capped = rows[:self.FIND_SCAN_MAX], True
        kc = {}

        def kind_of(name):
            e = os.path.splitext(name or "")[1].lower()
            k = kc.get(e)
            if k is None:
                cls = mediafacts.type_class_py(mediafacts.KIND_BY_EXT.get(e), e, False)
                k = kc[e] = {"video": "video", "raw": "video", "audio": "audio", "image": "image", "doc": "doc", "project": "doc"}.get(cls, "other")
            return k

        want_ext = (ext or "").lower().lstrip(".") or None
        for r in rows:
            r["kind"] = kind_of(r["name"])
            r["ext"] = os.path.splitext(r["name"])[1].lower().lstrip(".")
        by_kind, by_ext = {}, {}
        for r in rows:
            if not want_ext or r["ext"] == want_ext:
                by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
            if not kind or r["kind"] == kind:
                if r["ext"]:
                    by_ext[r["ext"]] = by_ext.get(r["ext"], 0) + 1
        if kind:
            rows = [r for r in rows if r["kind"] == kind]
        if want_ext:
            rows = [r for r in rows if r["ext"] == want_ext]
        keyf = {"name": lambda r: (r["name"].lower(), r["path"]), "size": lambda r: (r["size"] or 0, r["name"].lower()), "mtime": lambda r: (r["mtime"] or 0, r["name"].lower()),
                "kind": lambda r: (r["kind"], r["ext"], r["name"].lower()), "path": lambda r: r["path"].lower(), "drive": lambda r: ((r["drive"] or "").lower(), r["path"].lower())}[sort]
        rows.sort(key=keyf, reverse=desc)
        page = rows[offset:offset + limit]
        self._decorate(page)
        for r in page:
            if r["archived"]:
                r["note"] = "archived, no longer on the drive" if r["where_now"]["state"] in ("moved", "missing") else "archived (the file is still on the drive)"
        fk = sorted(({"value": k, "count": n} for k, n in by_kind.items()), key=lambda x: -x["count"])
        fe = sorted(({"value": k, "count": n} for k, n in by_ext.items()), key=lambda x: (-x["count"], x["value"]))[:16]
        return {"total": len(rows), "rows": page, "facets": {"kind": fk, "ext": fe}, "capped": capped, "offset": offset, "limit": limit}

    def holders(self, name, size):
        with self._c() as c:
            return [dict(r) for r in c.execute("SELECT d.name drive, d.attached, c.path FROM ix_cur c JOIN ix_drive d ON d.key=c.drive_key WHERE c.name=? AND c.size=? AND " + LIVE_D, (name, size))]

    def current_files(self, key):
        """[(path, name, size, mtime)] of a drive's current list (read-only, for the format proof of copies and the review)."""
        with self._c() as c:
            return [tuple(r) for r in c.execute("SELECT path,name,size,mtime FROM ix_cur WHERE drive_key=?", (key,))]

    def last_complete(self, key):
        with self._c() as c:
            r = c.execute("SELECT * FROM ix_snap WHERE drive_key=? ORDER BY id DESC LIMIT 1", (key,)).fetchone()
            return dict(r) if r else None

    def drive_key_for(self, v):
        """The index key `see` uses for a probed volume."""
        return v.get("volume_uuid") or v.get("hw_serial") or "name:" + v["name"]

    # ---- the other Mac's disk index (pulled over the node link; derived data, replaced whole per drive, never written to a drive) ----
    def serve_summary(self):
        """What this Mac offers a peer: its drives with the last complete snapshot marker. Names, sizes and dates only."""
        out = []
        for d in self.drives(show="all"):
            last = d.get("last") or {}
            out.append({"key": d["key"], "name": d["name"], "serial": d["serial"], "uuid": d["uuid"], "capacity": d["capacity"], "kind": d["kind"], "kind_label": d["kind_label"], "last_seen": d["last_seen"],
                        "attached": d["attached"], "files": d["files"], "snap_id": last.get("id"), "snap_finished": last.get("finished"),
                        "removed_at": d["removed_at"], "restored_at": d["restored_at"]})      # the remove travels as the two stamps: the other Mac hides / shows its copy by them
        return out

    def serve_rows(self, key, after=0, limit=5000):
        with self._c() as c:
            d = c.execute("SELECT removed_at, restored_at FROM ix_drive WHERE key=?", (key,)).fetchone()
            if d and is_removed(dict(d)):
                return {"rows": [], "upto": int(after), "more": False}
            rows = [dict(r) for r in c.execute("SELECT id,path,name,size,mtime FROM ix_cur WHERE drive_key=? AND id>? ORDER BY id LIMIT ?", (key, int(after), int(limit)))]
        return {"rows": rows, "upto": rows[-1]["id"] if rows else int(after), "more": len(rows) >= int(limit)}

    def peer_marker(self, slot, key):
        with self._c() as c:
            r = c.execute("SELECT snap_id,files,last_seen FROM px_drive WHERE slot=? AND key=?", (int(slot), key)).fetchone()
        return dict(r) if r else None

    def peer_stage_add(self, slot, key, rows):
        with self.lock, self._c() as c:
            c.executemany("INSERT INTO px_stage(slot,drive_key,path,name,size,mtime) VALUES(?,?,?,?,?,?)", [(int(slot), key, r["path"], r["name"], r["size"], r["mtime"]) for r in rows])

    def peer_stage_reset(self, slot, key):
        with self.lock, self._c() as c:
            c.execute("DELETE FROM px_stage WHERE slot=? AND drive_key=?", (int(slot), key))

    def peer_commit(self, slot, peer, d):
        """One transaction: the staged rows replace the drive's old peer rows, the drive record is stored."""
        with self.lock, self._c() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                c.execute("DELETE FROM px_cur WHERE slot=? AND drive_key=?", (int(slot), d["key"]))
                c.execute("INSERT OR REPLACE INTO px_cur(slot,drive_key,path,name,size,mtime) SELECT slot,drive_key,path,name,size,mtime FROM px_stage WHERE slot=? AND drive_key=?", (int(slot), d["key"]))
                c.execute("DELETE FROM px_stage WHERE slot=? AND drive_key=?", (int(slot), d["key"]))
                c.execute("INSERT OR REPLACE INTO px_drive(slot,key,peer,name,serial,uuid,capacity,kind,last_seen,attached,files,snap_id,snap_finished,pulled,removed_at,restored_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (int(slot), d["key"], peer, d["name"], d["serial"], d["uuid"], d["capacity"], d["kind"], d["last_seen"], d["attached"], d["files"], d["snap_id"], d["snap_finished"], time.strftime("%Y-%m-%dT%H:%M:%S"),
                           d.get("removed_at"), d.get("restored_at")))
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK"); raise

    def peer_touch(self, slot, d):
        """Metadata-only refresh (attached / last seen) when the file list did not change."""
        with self.lock, self._c() as c:
            c.execute("UPDATE px_drive SET attached=?, last_seen=? WHERE slot=? AND key=?", (d["attached"], d["last_seen"], int(slot), d["key"]))

    def peer_stamps(self, slot, d):
        """The other Mac's remove / restore stamps for one of its drives, merged as the maximum of each (a stamp never goes back). True when the drive is now removed.
        Nothing is deleted here: the pulled rows stay, hidden, so a restore on the other Mac shows them again without a second pull."""
        ra, rs = d.get("removed_at"), d.get("restored_at")
        with self.lock, self._c() as c:
            cur = c.execute("SELECT removed_at, restored_at FROM px_drive WHERE slot=? AND key=?", (int(slot), d["key"])).fetchone()
            ra = max([x for x in (ra, cur["removed_at"] if cur else None) if x] or [None], default=None)
            rs = max([x for x in (rs, cur["restored_at"] if cur else None) if x] or [None], default=None)
            if cur:
                c.execute("UPDATE px_drive SET removed_at=?, restored_at=? WHERE slot=? AND key=?", (ra, rs, int(slot), d["key"]))
        return is_removed({"removed_at": ra, "restored_at": rs})

    def peer_drives(self, include_removed=False):
        with self._c() as c:
            rows = [dict(r) for r in c.execute("SELECT * FROM px_drive ORDER BY slot,name")]
        out = []
        for r in rows:
            r["removed"] = is_removed(r)
            if r["removed"] and not include_removed:
                continue
            r["kind_label"] = kind_label(r)                      # the other Mac's own role answer is not known here; the name rule still applies (never 'card' for 2T5-* / 4TE##)
            out.append(r)
        return out

    def peer_search(self, q, limit=100):
        q = (q or "").strip()
        if not q:
            return []
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with self._c() as c:
            return [dict(r) for r in c.execute("SELECT c.slot, d.peer, d.name drive, d.attached, c.path, c.size, c.mtime FROM px_cur c JOIN px_drive d ON d.slot=c.slot AND d.key=c.drive_key "
                                               "WHERE c.path LIKE ? ESCAPE '\\' AND " + LIVE_D + " ORDER BY c.path LIMIT ?", (like, int(limit)))]
