"""Disk index, after the 2T5 Assets rule: ONE Re-index button per drive, a clean rebuild into a stage that replaces the old
index only after a COMPLETE walk with the drive's identity proven, and a snapshot history (counts + what was added /
removed / changed). Borrowed from 01-APPS/assets/code (diskindex.py, indexer.py and reindex.py as they stood at the re-sync of 2026-11-01,
copies; the Assets repo still had uncommitted edits then, see docs/BORROWED.md): path normalising, FTS prefix-phrase query builder, and
the stage-and-swap Re-index (scan into a stage database, snapshot of the old index, diff with moved / renamed, one-transaction swap up to
150,000 changed rows or chunked behind a crash marker). Read-only on the volume: scandir + lstat, never opens a file, never writes.
A card is indexed by names, sizes and dates only. Not run on a drive that has an offload running."""
from __future__ import annotations
import gzip, json, os, re, sqlite3, threading, time
from . import config, engine

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ix_drive(key TEXT PRIMARY KEY, name TEXT, serial TEXT, uuid TEXT, capacity INTEGER, kind TEXT, last_seen TEXT, attached INTEGER NOT NULL DEFAULT 0, mount TEXT);
CREATE TABLE IF NOT EXISTS ix_snap(id INTEGER PRIMARY KEY, drive_key TEXT NOT NULL, started TEXT, finished TEXT, state TEXT, files INTEGER, bytes INTEGER, complete INTEGER, added INTEGER, removed INTEGER, changed INTEGER, note TEXT);
CREATE TABLE IF NOT EXISTS ix_file(snap_id INTEGER, path TEXT, size INTEGER, mtime INTEGER);
CREATE INDEX IF NOT EXISTS ix_file_snap ON ix_file(snap_id);
CREATE TABLE IF NOT EXISTS ix_cur(id INTEGER PRIMARY KEY, drive_key TEXT NOT NULL, path TEXT NOT NULL, name TEXT NOT NULL, size INTEGER, mtime INTEGER);
CREATE INDEX IF NOT EXISTS ix_cur_drive ON ix_cur(drive_key, path);
CREATE INDEX IF NOT EXISTS ix_cur_ns ON ix_cur(name, size);
CREATE VIRTUAL TABLE IF NOT EXISTS ix_fts USING fts5(name, path, content='ix_cur', content_rowid='id', tokenize="unicode61 remove_diacritics 2 tokenchars '-:./_'", prefix='2 3');
CREATE TABLE IF NOT EXISTS px_drive(slot INTEGER NOT NULL, key TEXT NOT NULL, peer TEXT, name TEXT, serial TEXT, uuid TEXT, capacity INTEGER, kind TEXT, last_seen TEXT, attached INTEGER, files INTEGER, snap_id INTEGER, snap_finished TEXT, pulled TEXT, PRIMARY KEY(slot,key));
CREATE TABLE IF NOT EXISTS px_cur(slot INTEGER NOT NULL, drive_key TEXT NOT NULL, path TEXT NOT NULL, name TEXT NOT NULL, size INTEGER, mtime INTEGER, PRIMARY KEY(slot,drive_key,path)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS px_stage(slot INTEGER NOT NULL, drive_key TEXT NOT NULL, path TEXT NOT NULL, name TEXT NOT NULL, size INTEGER, mtime INTEGER);
CREATE TABLE IF NOT EXISTS ix_swap_pending(drive_key TEXT PRIMARY KEY, ts TEXT NOT NULL, snap_path TEXT);
"""
# a chunked swap (too big for one transaction) leaves ix_swap_pending behind if it dies: the saved snapshot is then put back at the next start
_NEW_SNAP_COLS = (("moved", "INTEGER"), ("renamed", "INTEGER"), ("snap_path", "TEXT"), ("changes_path", "TEXT"))      # 2026-11-01, from Assets' index_history
STAGE_SCHEMA = "CREATE TABLE files_stage(path TEXT PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL DEFAULT 0, mtime INTEGER) WITHOUT ROWID"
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
        c.commit(); c.close()
        self.recover_pending()

    def _c(self):
        c = sqlite3.connect(self.path, timeout=30)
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
        return key

    def gone(self, mount):
        with self.lock, self._c() as c:
            c.execute("UPDATE ix_drive SET attached=0 WHERE mount=?", (mount,))

    def drives(self):
        with self._c() as c:
            rows = [dict(r) for r in c.execute("SELECT * FROM ix_drive ORDER BY name")]
            for r in rows:
                s = c.execute("SELECT * FROM ix_snap WHERE drive_key=? AND complete=1 ORDER BY id DESC LIMIT 1", (r["key"],)).fetchone()
                r["last"] = dict(s) if s else None
                r["running"] = r["key"] in self.running
                r["files"] = c.execute("SELECT COUNT(*) FROM ix_cur WHERE drive_key=?", (r["key"],)).fetchone()[0]
        return rows

    # ---- re-index: stage, then swap ---------------------------------------
    def reindex(self, key, busy=lambda mount: False, wait=False):
        with self.lock, self._c() as c:
            d = c.execute("SELECT * FROM ix_drive WHERE key=?", (key,)).fetchone()
            if not d: return {"ok": False, "error": "unknown drive"}
            if key in self.running: return {"ok": False, "error": "already indexing"}
            if not d["attached"] or not d["mount"] or not os.path.isdir(d["mount"]): return {"ok": False, "error": "drive not attached"}
            if busy(d["mount"]): return {"ok": False, "error": "an offload is running on this drive; the index waits for it"}
            self.running[key] = {"files": 0}
        t = threading.Thread(target=self._run, args=(dict(d),), daemon=True)
        t.start()
        if wait: t.join()
        return {"ok": True}

    def _run(self, d):
        """Scan into a STAGE database (never the live index), then swap it in with `apply_stage` (rule and SQL after Assets' reindex.py)."""
        key, mount = d["key"], d["mount"]
        started = time.strftime("%Y-%m-%dT%H:%M:%S")
        errors, complete, nfiles, nbytes = [], True, 0, 0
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
                self.apply_stage(key, started, errors)
        except Exception as ex:
            with self.lock, self._c() as c:
                c.execute("INSERT INTO ix_snap(drive_key,started,finished,state,files,bytes,complete,note) VALUES(?,?,?,?,?,?,0,?)",
                          (key, started, time.strftime("%Y-%m-%dT%H:%M:%S"), "kept old index", nfiles, nbytes, json.dumps({"errors": ["%s: %s" % (type(ex).__name__, ex)]})))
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

    def apply_stage(self, key, started, errors):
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
                note = json.dumps({"added": sample("SELECT path FROM ad"), "removed": sample("SELECT p FROM rm"), "changed": sample("SELECT pp FROM up"), "skipped": errors[:20]})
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

    def browse(self, key, path="", limit=500):
        path = normalize_path(path); pre = path + "/" if path else ""
        with self._c() as c:
            rows = c.execute("SELECT path,size,mtime FROM ix_cur WHERE drive_key=? AND path>=? AND path<?", (key, pre, pre + "\U0010ffff")).fetchall()
        folders, files = {}, []
        for r in rows:
            rest = r["path"][len(pre):]
            if "/" in rest:
                f = folders.setdefault(rest.split("/")[0], {"name": rest.split("/")[0], "files": 0, "bytes": 0}); f["files"] += 1; f["bytes"] += r["size"]
            else:
                files.append({"name": rest, "size": r["size"], "mtime": r["mtime"]})
        return {"path": path, "folders": sorted(folders.values(), key=lambda x: x["name"])[:limit], "files": sorted(files, key=lambda x: x["name"])[:limit]}

    def search(self, q, limit=100):
        fq = build_fts_query(q)
        if not fq: return []
        with self._c() as c:
            return [dict(r) for r in c.execute("SELECT c.drive_key, d.name drive, c.path, c.size, c.mtime FROM ix_fts f JOIN ix_cur c ON c.id=f.rowid JOIN ix_drive d ON d.key=c.drive_key WHERE ix_fts MATCH ? LIMIT ?", (fq, limit))]

    def holders(self, name, size):
        with self._c() as c:
            return [dict(r) for r in c.execute("SELECT d.name drive, d.attached, c.path FROM ix_cur c JOIN ix_drive d ON d.key=c.drive_key WHERE c.name=? AND c.size=?", (name, size))]

    # ---- the other Mac's disk index (pulled over the node link; derived data, replaced whole per drive, never written to a drive) ----
    def serve_summary(self):
        """What this Mac offers a peer: its drives with the last complete snapshot marker. Names, sizes and dates only."""
        out = []
        for d in self.drives():
            last = d.get("last") or {}
            out.append({"key": d["key"], "name": d["name"], "serial": d["serial"], "uuid": d["uuid"], "capacity": d["capacity"], "kind": d["kind"], "last_seen": d["last_seen"],
                        "attached": d["attached"], "files": d["files"], "snap_id": last.get("id"), "snap_finished": last.get("finished")})
        return out

    def serve_rows(self, key, after=0, limit=5000):
        with self._c() as c:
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
                c.execute("INSERT OR REPLACE INTO px_drive(slot,key,peer,name,serial,uuid,capacity,kind,last_seen,attached,files,snap_id,snap_finished,pulled) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (int(slot), d["key"], peer, d["name"], d["serial"], d["uuid"], d["capacity"], d["kind"], d["last_seen"], d["attached"], d["files"], d["snap_id"], d["snap_finished"], time.strftime("%Y-%m-%dT%H:%M:%S")))
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK"); raise

    def peer_touch(self, slot, d):
        """Metadata-only refresh (attached / last seen) when the file list did not change."""
        with self.lock, self._c() as c:
            c.execute("UPDATE px_drive SET attached=?, last_seen=? WHERE slot=? AND key=?", (d["attached"], d["last_seen"], int(slot), d["key"]))

    def peer_drives(self):
        with self._c() as c:
            return [dict(r) for r in c.execute("SELECT * FROM px_drive ORDER BY slot,name")]

    def peer_search(self, q, limit=100):
        q = (q or "").strip()
        if not q:
            return []
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with self._c() as c:
            return [dict(r) for r in c.execute("SELECT c.slot, d.peer, d.name drive, d.attached, c.path, c.size, c.mtime FROM px_cur c JOIN px_drive d ON d.slot=c.slot AND d.key=c.drive_key "
                                               "WHERE c.path LIKE ? ESCAPE '\\' ORDER BY c.path LIMIT ?", (like, int(limit)))]
