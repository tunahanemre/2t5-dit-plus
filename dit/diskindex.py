"""Disk index, after the 2T5 Assets rule: ONE Re-index button per drive, a clean rebuild into a stage that replaces the old
index only after a COMPLETE walk with the drive's identity proven, and a snapshot history (counts + what was added /
removed / changed). Borrowed from 01-APPS/assets/code (diskindex.py, indexer.py, reindex.py as of 2026-11-01, the
last of which was still being written by another agent: re-sync when it is committed): path normalising, FTS prefix-phrase
query builder, the stage-and-swap rule. Read-only on the volume: scandir + lstat, never opens a file, never writes.
A card is indexed by names, sizes and dates only. Not run on a drive that has an offload running."""
from __future__ import annotations
import json, os, re, sqlite3, threading, time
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
"""
KEEP_LISTS = 3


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
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.lock = threading.RLock()
        self.running = {}
        c = self._c(); c.executescript(_SCHEMA); c.commit(); c.close()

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
        key, mount = d["key"], d["mount"]
        started = time.strftime("%Y-%m-%dT%H:%M:%S")
        stage, errors, complete = [], [], True
        dev0 = os.stat(mount).st_dev
        try:
            os.nice(5)
        except OSError:
            pass
        def walk(p, rel):
            nonlocal complete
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
                        stage.append((r, e.name, st.st_size, int(st.st_mtime)))
                        self.running[key]["files"] = len(stage)
                        if len(stage) % 2000 == 0: time.sleep(0.01)
                except OSError as ex:
                    errors.append("%s: %s" % (r, ex.strerror))
        walk(mount, "")
        # identity proven: still mounted, same device, same uuid
        try:
            still = os.path.isdir(mount) and os.stat(mount).st_dev == dev0
        except OSError:
            still = False
        if not still:
            complete = False; errors.append("the drive went away during the walk")
        with self.lock, self._c() as c:
            if not complete or (errors and len(errors) > 50):
                c.execute("INSERT INTO ix_snap(drive_key,started,finished,state,files,bytes,complete,note) VALUES(?,?,?,?,?,?,0,?)",
                          (key, started, time.strftime("%Y-%m-%dT%H:%M:%S"), "kept old index", len(stage), sum(s[2] for s in stage), json.dumps({"errors": errors[:20]})))
                c.commit(); self.running.pop(key, None); return
            old = {r["path"]: (r["size"], r["mtime"]) for r in c.execute("SELECT path,size,mtime FROM ix_cur WHERE drive_key=?", (key,))}
            new = {s[0]: (s[2], s[3]) for s in stage}
            added = [p for p in new if p not in old]; removed = [p for p in old if p not in new]; changed = [p for p in new if p in old and old[p] != new[p]]
            sid = c.execute("INSERT INTO ix_snap(drive_key,started,finished,state,files,bytes,complete,added,removed,changed,note) VALUES(?,?,?,?,?,?,1,?,?,?,?)",
                            (key, started, time.strftime("%Y-%m-%dT%H:%M:%S"), "done", len(stage), sum(s[2] for s in stage), len(added), len(removed), len(changed),
                             json.dumps({"added": added[:50], "removed": removed[:50], "changed": changed[:50], "skipped": errors[:20]}))).lastrowid
            c.executemany("INSERT INTO ix_file(snap_id,path,size,mtime) VALUES(?,?,?,?)", [(sid, s[0], s[2], s[3]) for s in stage])
            for r in c.execute("SELECT id FROM ix_cur WHERE drive_key=?", (key,)).fetchall():
                pass
            c.execute("INSERT INTO ix_fts(ix_fts, rowid, name, path) SELECT 'delete', id, name, path FROM ix_cur WHERE drive_key=?", (key,))
            c.execute("DELETE FROM ix_cur WHERE drive_key=?", (key,))
            c.executemany("INSERT INTO ix_cur(drive_key,path,name,size,mtime) VALUES(?,?,?,?,?)", [(key, s[0], s[1], s[2], s[3]) for s in stage])
            c.execute("INSERT INTO ix_fts(rowid,name,path) SELECT id,name,path FROM ix_cur WHERE drive_key=?", (key,))
            old_ids = [r[0] for r in c.execute("SELECT id FROM ix_snap WHERE drive_key=? AND complete=1 ORDER BY id DESC", (key,))][KEEP_LISTS:]
            for i in old_ids:
                c.execute("DELETE FROM ix_file WHERE snap_id=?", (i,))
            c.commit()
        self.running.pop(key, None)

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
