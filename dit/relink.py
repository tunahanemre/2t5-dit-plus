"""Relink Media (2026-11-11): a clip whose file is no longer where DIT+ recorded it (moved, renamed or deleted outside the app, or its drive is unplugged)
shows "Media Offline" with the reason, and can be relinked the way DaVinci Resolve's Relink Media does it.

  Requirement: relink clips that cannot be found or were moved outside the app, like a video editor's relink.
           An offline clip shows an offline thumbnail; there is no change-source-folder function.

What is stored: NOTHING on disk is ever moved, renamed or changed. The recorded copy path (job_dest root + rel_dir + rel) is kept as it was (it is what the MHL, the reports
and the other Mac know). A relink adds a link row on THIS Mac only (never replicated: mount paths differ per Mac):
  * clip_link(job_id, rel, path)         one clip found somewhere else (Relink Selected Clips / Relink Clips ...)
  * dest_link(job_id, role, root, rel_dir) the whole folder of a copy answers at another place (a known drive came back at another mount path or the layout changed)
  * relink_log                           every change with its old and new value; Undo puts the old value back (batch id)
`locate(job_id, rel)` is THE resolver: avsync.media_path (Player, Sync, Dailies, proxies, SYNC+) calls it, so every view uses the same relinked path.

Matching (stricter than Resolve): file name + size find the candidates, the checksum on record (the xxh64 of the offload) CONFIRMS them. Only candidates whose size (and
name) match are hashed. A renamed file with the same content is found by its checksum. Two different files that both match = ambiguous: the person picks.
"""
from __future__ import annotations
import json, logging, os, threading, time, uuid as _uuid
from . import audit, config, db, engine

log = logging.getLogger("dit.relink")
TTL = 0.0                                              # no answer is kept: a stat is microseconds, and a plugged-in drive or a finished copy must show at once
_lock = threading.RLock()
_fcache: dict = {}
_rcache: dict = {}
MAX_RENAME_CANDIDATES = 12                             # same size, other name: hashed at most this many per clip
SKIP_DIRS = {"$RECYCLE.BIN", "System Volume Information", ".Trashes", ".Spotlight-V100", ".fseventsd", ".TemporaryItems", ".DocumentRevisions-V100"}


def clear_cache():
    with _lock:
        _fcache.clear()
        _rcache.clear()


def _isfile(p):
    now = time.monotonic()
    with _lock:
        c = _fcache.get(p)
        if c and now - c[0] < TTL:
            return c[1]
    try:
        v = os.path.isfile(p)
    except OSError:
        v = False
    with _lock:
        if len(_fcache) > 20000:
            _fcache.clear()
        _fcache[p] = (now, v)
    return v


def mounted(root):
    """Is this copy's drive really there? A folder under /Volumes that is only an empty leftover on the boot disk is NOT a plugged-in drive."""
    now = time.monotonic()
    with _lock:
        c = _rcache.get(root)
        if c and now - c[0] < TTL:
            return c[1]
    try:
        ok = os.path.isdir(root)
        if ok and root.startswith(config.VOLUMES.rstrip("/") + "/") and os.stat(root).st_dev == os.stat("/").st_dev:
            ok = False
    except OSError:
        ok = False
    with _lock:
        _rcache[root] = (now, ok)
    return ok


# ---------------------------------------------------------------------------------------------------------------- where a clip is
def _safe_rel(rel):
    return isinstance(rel, str) and rel and not os.path.isabs(rel) and "\0" not in rel and ".." not in rel.replace("\\", "/").split("/")


def bases(job_id):
    """[(role, root, rel_dir, linked)] every place the copies of a job answer: the recorded ones first, then the dest_link ones."""
    out, links = [], {r["role"]: r for r in db.q("SELECT role, root, rel_dir FROM dest_link WHERE job_id=?", (job_id,))}
    for d in db.q("SELECT role, root, rel_dir FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL ORDER BY role", (job_id,)):
        out.append((d["role"], d["root"], d["rel_dir"] or "", False))
    for d in db.q("SELECT role, root, rel_dir FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL ORDER BY role", (job_id,)):
        l = links.get(d["role"])
        if l:
            out.append((d["role"], l["root"], l["rel_dir"] or "", True))
    return out


def locate(job_id, rel):
    """The file of a clip: the recorded copy, then a folder link, then a single-clip link. None when it is not there."""
    if not _safe_rel(rel):
        return None
    for _role, root, rd, _l in bases(job_id):
        base = os.path.realpath(os.path.join(root, rd))
        p = os.path.realpath(os.path.join(base, rel))
        if os.path.commonpath([base, p]) == base and _isfile(p):
            return p
    l = db.one("SELECT path FROM clip_link WHERE job_id=? AND rel=?", (job_id, rel))
    if l and _isfile(l["path"]):
        return l["path"]
    return None


def _drive_name(d):
    return d.get("name") or os.path.basename((d.get("root") or "").rstrip("/")) or "the drive"


def info(job_id, rel):
    """{state: online|offline, path | (kind, reason, drive, expected)}. kind: drive (not plugged in) | file (drive there, file not) | nocopy."""
    p = locate(job_id, rel)
    if p:
        return {"state": "online", "path": p}
    dests = db.q("SELECT d.role, d.root, d.rel_dir, dr.name FROM job_dest d LEFT JOIN drive dr ON dr.id=d.drive_id WHERE d.job_id=? AND d.state='complete' AND d.root IS NOT NULL ORDER BY d.role", (job_id,))
    if not dests:
        return {"state": "offline", "kind": "nocopy", "reason": "No copy of this clip is on record", "drive": None, "expected": None}
    unplugged, there = [], None
    for d in dests:
        if not mounted(d["root"]):
            n = _drive_name(d)
            if n not in unplugged:
                unplugged.append(n)
        elif there is None:
            there = d
    if there is not None:
        exp = os.path.join(there["root"], there["rel_dir"] or "", rel)
        return {"state": "offline", "kind": "file", "reason": "File not found at %s" % exp, "drive": _drive_name(there), "expected": exp}
    if len(unplugged) == 1:
        why = "Drive %s not plugged in" % unplugged[0]
    else:
        why = "Drives %s and %s not plugged in" % (", ".join(unplugged[:-1]), unplugged[-1])
    d0 = dests[0]
    return {"state": "offline", "kind": "drive", "reason": why, "drive": unplugged[0], "expected": os.path.join(d0["root"], d0["rel_dir"] or "", rel)}


def is_offline(job_id, rel):
    return locate(job_id, rel) is None


def flags(job_id, rels):
    """For the clips page: None when the first file of the take is there, else {reason, kind, drive, missing: [rel, ...]} (every member that is not there)."""
    first = rels[0]
    if locate(job_id, first) is not None and all(locate(job_id, r) is not None for r in rels[1:]):
        return None
    miss = [r for r in rels if locate(job_id, r) is None]
    i = info(job_id, miss[0])
    return {"reason": i["reason"], "kind": i["kind"], "drive": i.get("drive"), "missing": miss, "expected": i.get("expected")}


# ---------------------------------------------------------------------------------------------------------------- targets
def target(job_id, rel):
    """What is on record about a clip file: name, size, checksum (+ its algorithm)."""
    f = db.one("SELECT f.size, f.src_hash, j.algo FROM job_file f JOIN job j ON j.id=f.job_id WHERE f.job_id=? AND f.rel=?", (job_id, rel))
    algo, size, h = (f["algo"], f["size"], f["src_hash"]) if f else ("xxh64", None, None)
    c = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (job_id, rel))
    if c:
        try:
            m = json.loads(c["meta_json"] or "{}")
        except ValueError:
            m = {}
        size = size if size else m.get("size")
        ck = (m.get("checksum") or {})
        if not h and ck.get("value"):
            h, algo = ck["value"], ck.get("algo") or algo
    if not f and not c:
        return None
    return {"job_id": job_id, "rel": rel, "name": os.path.basename(rel), "size": int(size) if size else None, "hash": (h or "").lower() or None, "algo": algo or "xxh64"}


def missing_clips(project_id=None, job_id=None):
    """Every clip file whose copy is not there: [{job_id, rel, name, size, reason, kind, drive, expected}]. Files of takes (sidecars) included: a sidecar is a file too."""
    sql = "SELECT f.job_id, f.rel FROM job_file f JOIN job j ON j.id=f.job_id WHERE EXISTS (SELECT 1 FROM job_dest d WHERE d.job_id=f.job_id AND d.state='complete' AND d.root IS NOT NULL)"
    args = []
    if project_id is not None:
        sql += " AND j.project_id=?"
        args.append(int(project_id))
    if job_id is not None:
        sql += " AND f.job_id=?"
        args.append(int(job_id))
    from . import visible
    sql += " AND %s ORDER BY f.job_id, f.rel" % visible.live_job_sql("j")
    out = []
    for r in db.q(sql, tuple(args)):
        if r["rel"].upper().endswith("MISC/VERSION.TXT"):
            continue
        if locate(r["job_id"], r["rel"]) is None:
            i = info(r["job_id"], r["rel"])
            t = target(r["job_id"], r["rel"]) or {}
            out.append({"job_id": r["job_id"], "rel": r["rel"], "name": os.path.basename(r["rel"]), "size": t.get("size"), "kind": i["kind"], "reason": i["reason"], "drive": i.get("drive"), "expected": i.get("expected")})
    return out


# ---------------------------------------------------------------------------------------------------------------- the search
def _hash(path, algo, stop=None):
    return engine.hash_file(path, algo, stop=stop).lower()


class Search(threading.Thread):
    """Walks a folder (recursively), keeps the files whose size is one of the wanted sizes, hashes only those, and pairs them with the missing clips."""

    def __init__(self, sid, folders, targets, mode="folder"):
        super().__init__(daemon=True, name="relink-search")
        self.sid, self.folders, self.targets, self.mode = sid, folders, targets, mode
        self.state, self.error = "scanning", None
        self.scanned = self.hashed = self.hash_total = 0
        self.stop_ev = threading.Event()
        self.results: list = []
        self.started = time.time()
        self.finished = None
        self.applied = None

    def _walk(self, want):
        by_size = {}
        stack = list(self.folders)
        while stack and not self.stop_ev.is_set():
            d = stack.pop()
            try:
                with os.scandir(d) as it:
                    for e in it:
                        n = e.name
                        if n.startswith("._") or n in config.SKIP_NAMES:
                            continue
                        try:
                            if e.is_dir(follow_symlinks=False):
                                if n not in SKIP_DIRS and not n.startswith("."):
                                    stack.append(e.path)
                                continue
                            if not e.is_file(follow_symlinks=False):
                                continue
                            sz = e.stat(follow_symlinks=False).st_size
                        except OSError:
                            continue
                        self.scanned += 1
                        if sz in want:
                            by_size.setdefault(sz, []).append((e.path, n))
            except OSError:
                continue
        return by_size

    def run(self):
        try:
            want = {t["size"] for t in self.targets if t.get("size")}
            by_size = self._walk(want)
            if self.stop_ev.is_set():
                self.state = "cancelled"
                return
            self.state = "matching"
            hcache: dict = {}
            plan = []
            for t in self.targets:
                c = by_size.get(t.get("size")) or []
                same = [p for p, n in c if n == t["name"]] or [p for p, n in c if n.casefold() == t["name"].casefold()]
                other = [p for p, n in c if p not in same]
                plan.append((t, same, other[:MAX_RENAME_CANDIDATES], len(other) > MAX_RENAME_CANDIDATES))
            self.hash_total = len({p for _t, s, o, _x in plan for p in (s + (o if _t.get("hash") else []))})
            self.state = "hashing"
            for t, same, other, capped in plan:
                if self.stop_ev.is_set():
                    self.state = "cancelled"
                    return
                self.results.append(self._decide(t, same, other, capped, hcache))
            self.state = "done"
        except Exception as e:                                                   # never leaves the page waiting
            log.exception("relink search")
            self.state, self.error = "error", str(e)
        finally:
            self.finished = time.time()

    def _h(self, p, algo, cache):
        k = (p, algo)
        if k not in cache:
            cache[k] = _hash(p, algo, self.stop_ev)
            self.hashed += 1
        return cache[k]

    def _decide(self, t, same, other, capped, cache):
        base = {"job_id": t["job_id"], "rel": t["rel"], "name": t["name"], "size": t["size"], "choices": [], "note": None}
        if not t.get("size"):
            return {**base, "status": "notfound", "note": "No size on record for this clip"}
        if not t.get("hash"):                                                    # nothing to confirm with: name + size only, the person must say yes
            if len(same) == 1:
                return {**base, "status": "unverified", "path": same[0], "quality": "name+size", "choices": [{"path": same[0], "quality": "name+size"}], "note": "No checksum on record: same name and size only"}
            if len(same) > 1:
                return {**base, "status": "ambiguous", "choices": [{"path": p, "quality": "name+size"} for p in same], "note": "No checksum on record and %d files match" % len(same)}
            return {**base, "status": "notfound"}
        confirmed, differ = [], 0
        for p in same:
            try:
                if self._h(p, t["algo"], cache) == t["hash"]:
                    confirmed.append({"path": p, "quality": "name+size+checksum"})
                else:
                    differ += 1
            except OSError:
                continue
        if not confirmed:                                                        # renamed: the same bytes under another name
            for p in other:
                try:
                    if self._h(p, t["algo"], cache) == t["hash"]:
                        confirmed.append({"path": p, "quality": "checksum (renamed)"})
                except OSError:
                    continue
        note = ("%d file(s) with the same name and size have different content" % differ) if differ and not confirmed else ("more same-size files than were checked" if capped and not confirmed else None)
        if len(confirmed) == 1:
            return {**base, "status": "found", "path": confirmed[0]["path"], "quality": confirmed[0]["quality"], "choices": confirmed}
        if len(confirmed) > 1:
            return {**base, "status": "ambiguous", "choices": confirmed, "note": "%d files have this clip's checksum: pick one" % len(confirmed)}
        return {**base, "status": "notfound", "note": note}

    def view(self, full=True):
        r = [x for x in self.results]
        counts = {}
        for x in r:
            counts[x["status"]] = counts.get(x["status"], 0) + 1
        return {"id": self.sid, "state": self.state, "error": self.error, "mode": self.mode, "folders": self.folders, "scanned": self.scanned, "hashed": self.hashed, "hash_total": self.hash_total,
                "total": len(self.targets), "counts": counts, "results": r if full else [], "applied": self.applied, "seconds": round((self.finished or time.time()) - self.started, 1)}


SEARCHES: dict = {}


def _prune():
    for k in [k for k, s in SEARCHES.items() if s.finished and time.time() - s.finished > 1800][:50]:
        SEARCHES.pop(k, None)


def _check_folder(p):
    from . import fsbrowse
    return fsbrowse._check(p)                                                    # raises Protected / FileNotFoundError / ValueError


def start_search(folder, pairs=None, all_missing=False, project_id=None, mode="folder"):
    """pairs = [(job_id, rel)] (Relink Selected Clips / Relink Clips ...) or all_missing. -> the search id (poll with get())."""
    path = _check_folder(folder)
    if all_missing:
        pairs = [(m["job_id"], m["rel"]) for m in missing_clips(project_id)]
    targets, seen = [], set()
    for jid, rel in pairs or []:
        if (int(jid), rel) in seen or not _safe_rel(rel):
            continue
        seen.add((int(jid), rel))
        if locate(int(jid), rel) is not None:
            continue                                                             # it is there: nothing to relink
        t = target(int(jid), rel)
        if t:
            targets.append(t)
    if not targets:
        raise ValueError("no missing clip to look for")
    sid = _uuid.uuid4().hex[:12]
    s = Search(sid, [path], targets, mode)
    with _lock:
        _prune()
        SEARCHES[sid] = s
    s.start()
    return sid


def get(sid):
    s = SEARCHES.get(sid)
    if not s:
        raise KeyError("no such search")
    return s.view()


def cancel(sid):
    s = SEARCHES.get(sid)
    if not s:
        raise KeyError("no such search")
    s.stop_ev.set()
    return s.view(False)


# ---------------------------------------------------------------------------------------------------------------- apply + undo
def _log(batch, kind, job_id, role, rel, old, new, quality=None):
    db.run("INSERT INTO relink_log(batch,ts,kind,job_id,role,rel,old_json,new_json,quality) VALUES(?,?,?,?,?,?,?,?,?)",
           (batch, db.now(), kind, job_id, role, rel, json.dumps(old), json.dumps(new), quality))


def apply(picks, kind="manual", who="page"):
    """picks = [{job_id, rel, path}]. Each path is checked again (exists, same size, checksum when one is on record); nothing on disk changes. -> {batch, done, refused}."""
    batch = _uuid.uuid4().hex[:10]
    done, refused = [], []
    for p in picks or []:
        try:
            jid, rel, path = int(p["job_id"]), p["rel"], os.path.realpath(p["path"])
        except (KeyError, TypeError, ValueError):
            refused.append({"rel": (p or {}).get("rel"), "why": "bad pick"})
            continue
        t = target(jid, rel)
        if not t or not _safe_rel(rel):
            refused.append({"job_id": jid, "rel": rel, "why": "no such clip"})
            continue
        try:
            _check_folder(os.path.dirname(path))
            st = os.stat(path)
        except Exception:
            refused.append({"job_id": jid, "rel": rel, "why": "that file is not there"})
            continue
        if not os.path.isfile(path) or (t["size"] and st.st_size != t["size"]):
            refused.append({"job_id": jid, "rel": rel, "why": "the size is not the clip's size"})
            continue
        quality = p.get("quality") or "name+size"
        if t["hash"]:
            try:
                ok = _hash(path, t["algo"]) == t["hash"]
            except OSError:
                ok = False
            if not ok:
                refused.append({"job_id": jid, "rel": rel, "why": "the checksum is not the one recorded at the offload"})
                continue
            quality = "name+size+checksum" if os.path.basename(path) == t["name"] else "checksum (renamed)"
        old = db.one("SELECT path FROM clip_link WHERE job_id=? AND rel=?", (jid, rel))
        db.run("INSERT INTO clip_link(job_id,rel,path,quality,batch,ts) VALUES(?,?,?,?,?,?) ON CONFLICT(job_id,rel) DO UPDATE SET path=excluded.path, quality=excluded.quality, batch=excluded.batch, ts=excluded.ts",
               (jid, rel, path, quality, batch, db.now()))
        _log(batch, kind, jid, None, rel, {"path": old["path"] if old else None}, {"path": path}, quality)
        done.append({"job_id": jid, "rel": rel, "path": path, "quality": quality})
    clear_cache()
    if done:
        audit.log("relink", batch=batch, kind=kind, who=who, clips=len(done), first=done[0]["rel"], note="database paths only: no media moved or changed")
        db.event("relink", "Relinked %d clip file(s) (%s)" % (len(done), kind))
    return {"batch": batch if done else None, "done": done, "refused": refused}


def apply_search(sid, picks=None):
    """Apply a finished search: every confirmed (`found`) result, plus the explicit picks (ambiguous / unverified ones the person chose)."""
    s = SEARCHES.get(sid)
    if not s:
        raise KeyError("no such search")
    chosen = {(int(p["job_id"]), p["rel"]): p["path"] for p in (picks or [])}
    allow = {(r["job_id"], r["rel"]): r for r in s.results}
    out = []
    for k, r in allow.items():
        if k in chosen:
            if chosen[k] in [c["path"] for c in r["choices"]]:                  # only a path the search itself found
                out.append({"job_id": k[0], "rel": k[1], "path": chosen[k], "quality": next((c["quality"] for c in r["choices"] if c["path"] == chosen[k]), None)})
        elif r["status"] == "found":
            out.append({"job_id": k[0], "rel": k[1], "path": r["path"], "quality": r["quality"]})
    res = apply(out, kind="manual")
    s.applied = {"batch": res["batch"], "done": len(res["done"]), "refused": res["refused"]}
    return res


def undo(batch):
    rows = db.q("SELECT * FROM relink_log WHERE batch=? AND undone=0 ORDER BY id DESC", (batch,))
    if not rows:
        raise KeyError("nothing to undo for that batch")
    n = 0
    for r in rows:
        old = json.loads(r["old_json"] or "{}")
        if r["rel"] is not None:
            if old.get("path"):
                db.run("INSERT INTO clip_link(job_id,rel,path,quality,batch,ts) VALUES(?,?,?,?,?,?) ON CONFLICT(job_id,rel) DO UPDATE SET path=excluded.path, batch=excluded.batch, ts=excluded.ts",
                       (r["job_id"], r["rel"], old["path"], "undo", batch, db.now()))
            else:
                db.run("DELETE FROM clip_link WHERE job_id=? AND rel=?", (r["job_id"], r["rel"]))
        else:
            if old.get("root"):
                db.run("INSERT INTO dest_link(job_id,role,root,rel_dir,batch,ts) VALUES(?,?,?,?,?,?) ON CONFLICT(job_id,role) DO UPDATE SET root=excluded.root, rel_dir=excluded.rel_dir, batch=excluded.batch, ts=excluded.ts",
                       (r["job_id"], r["role"], old["root"], old.get("rel_dir") or "", batch, db.now()))
            else:
                db.run("DELETE FROM dest_link WHERE job_id=? AND role=?", (r["job_id"], r["role"]))
        db.run("UPDATE relink_log SET undone=1 WHERE id=?", (r["id"],))
        n += 1
    clear_cache()
    audit.log("relink-undo", batch=batch, entries=n, note="database paths only")
    return {"undone": n}


def history(limit=50):
    rows = db.q("SELECT batch, MIN(ts) ts, MIN(kind) kind, COUNT(*) n, MIN(undone) undone FROM relink_log GROUP BY batch ORDER BY MAX(id) DESC LIMIT ?", (int(limit),))
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------------------------------------------- a known drive comes back
def _off_limits(name):
    return str(name).lower() in config.OFF_LIMITS_VOLUMES


def all_mounts():
    """[{mount, name, uuid}] every mounted volume under /Volumes (system and backup volumes included: a clip can live on one), never an off-limits drive, never a symlink."""
    from . import guard
    vd = config.VOLUMES
    out = []
    try:
        names = sorted(os.listdir(vd))
    except OSError:
        return out
    for n in names:
        p = os.path.join(vd, n)
        if n.startswith(".") or _off_limits(n):
            continue
        try:
            if os.path.islink(p) or not os.path.isdir(p) or not guard.ismount(p):
                continue
        except OSError:
            continue
        out.append({"mount": p, "name": n, "uuid": (guard.volume_uuid(p) or "").upper() or None})
    return out


def _layout_alternatives(rel_dir):
    """The same folder under the old and the new project layout: with and without the system-volume folder in front (_DIT-OFFLOADS/<project>/... <-> <project>/...)."""
    pre = (db.get_setting("system_volume_folder", "_DIT-OFFLOADS") or "_DIT-OFFLOADS").strip("/")
    alts = [rel_dir]
    if pre and rel_dir.startswith(pre + "/"):
        alts.append(rel_dir[len(pre) + 1:])
    elif pre:
        alts.append(pre + "/" + rel_dir)
    return alts


def auto(mounts=None, who="auto"):
    """A drive that is known (same volume UUID as the one a copy was written to) is plugged in, maybe at another mount path or under another name: every copy of it whose
    recorded folder is not there answers at the new mount (dest_link). The old _DIT-OFFLOADS layout and the new project-folder layout are both tried.
    Returns the batch summary or None. Writes the database only."""
    mounts = mounts if mounts is not None else all_mounts()
    by_uuid = {m["uuid"]: m for m in mounts if m.get("uuid")}
    if not by_uuid:
        return None
    batch, n = _uuid.uuid4().hex[:10], 0
    rows = db.q("SELECT d.job_id, d.role, d.root, d.rel_dir, dr.volume_uuid uuid, dr.name FROM job_dest d JOIN drive dr ON dr.id=d.drive_id WHERE d.state='complete' AND d.root IS NOT NULL AND dr.volume_uuid IS NOT NULL")
    seen = {}
    for r in rows:
        u = (r["uuid"] or "").upper()
        m = by_uuid.get(u)
        if not m:
            continue
        rd = r["rel_dir"] or ""
        if os.path.isdir(os.path.join(r["root"], rd)) and mounted(r["root"]):
            continue                                                             # the recorded place works: nothing to do
        key = (m["mount"], rd)
        if key not in seen:
            seen[key] = next((a for a in _layout_alternatives(rd) if os.path.isdir(os.path.join(m["mount"], a))), None)
        a = seen[key]
        if a is None:
            continue
        cur = db.one("SELECT root, rel_dir FROM dest_link WHERE job_id=? AND role=?", (r["job_id"], r["role"]))
        if cur and cur["root"] == m["mount"] and (cur["rel_dir"] or "") == a:
            continue
        db.run("INSERT INTO dest_link(job_id,role,root,rel_dir,batch,ts) VALUES(?,?,?,?,?,?) ON CONFLICT(job_id,role) DO UPDATE SET root=excluded.root, rel_dir=excluded.rel_dir, batch=excluded.batch, ts=excluded.ts",
               (r["job_id"], r["role"], m["mount"], a, batch, db.now()))
        _log(batch, "auto", r["job_id"], r["role"], None, {"root": cur["root"], "rel_dir": cur["rel_dir"]} if cur else {}, {"root": m["mount"], "rel_dir": a}, "same volume")
        n += 1
    clear_cache()
    if not n:
        return None
    audit.log("relink-auto", batch=batch, who=who, copies=n, note="a known drive is back at another path or layout; database paths only")
    db.event("relink", "A known drive is back: %d copy(ies) relinked automatically" % n)
    return {"batch": batch, "copies": n}


def drives_with_missing():
    """The plugged-in drives that hold at least one missing clip's recorded copy: [{mount, name, missing}] (for 'Find moved files on this drive')."""
    miss = missing_clips()
    if not miss:
        return []
    by_job = {}
    for m in miss:
        by_job.setdefault(m["job_id"], 0)
        by_job[m["job_id"]] += 1
    out = {}
    mounts = all_mounts()
    for jid, cnt in by_job.items():
        for d in db.q("SELECT d.root, dr.volume_uuid uuid, dr.name FROM job_dest d LEFT JOIN drive dr ON dr.id=d.drive_id WHERE d.job_id=? AND d.state='complete' AND d.root IS NOT NULL", (jid,)):
            mt = next((m for m in mounts if m["mount"] == d["root"] or (d["uuid"] and m["uuid"] == (d["uuid"] or "").upper())), None)
            if mt:
                e = out.setdefault(mt["mount"], {"mount": mt["mount"], "name": mt["name"], "missing": 0})
                e["missing"] += cnt
    return sorted(out.values(), key=lambda e: e["name"])


def start_find_moved(mount):
    """'Find moved files on this drive': the missing clips recorded on this drive are looked for on the whole drive; the checksum decides."""
    path = _check_folder(mount)
    mt = next((m for m in all_mounts() if os.path.realpath(m["mount"]) == path), None)
    pairs = []
    for m in missing_clips():
        for d in db.q("SELECT d.root, dr.volume_uuid uuid FROM job_dest d LEFT JOIN drive dr ON dr.id=d.drive_id WHERE d.job_id=? AND d.state='complete' AND d.root IS NOT NULL", (m["job_id"],)):
            if os.path.realpath(d["root"]) == path or (mt and mt.get("uuid") and (d["uuid"] or "").upper() == mt["uuid"]):
                pairs.append((m["job_id"], m["rel"]))
                break
    if not pairs:
        raise ValueError("no missing clip is recorded on this drive")
    return start_search(path, pairs, mode="moved")


def apply_confirmed(sid):
    """For 'Find moved files': relink what the checksum confirmed (one match each); ambiguous and unverified ones are left for the person."""
    s = SEARCHES.get(sid)
    if not s:
        raise KeyError("no such search")
    return apply_search(sid, None)


def recover_path(path):
    """A path that no longer exists but was a recorded copy of a clip: the relinked file of that clip (the standalone Player opens old paths this way), else None."""
    if not isinstance(path, str) or not path.startswith("/"):
        return None
    for d in db.q("SELECT job_id, root, rel_dir FROM job_dest WHERE root IS NOT NULL AND state='complete'"):
        base = os.path.join(d["root"], d["rel_dir"] or "")
        if path.startswith(base.rstrip("/") + "/"):
            rel = path[len(base.rstrip("/")) + 1:]
            p = locate(d["job_id"], rel)
            if p:
                return p
    return None


# ---------------------------------------------------------------------------------------------------------------- Media Offline picture
OFFLINE_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 180" preserveAspectRatio="xMidYMid slice" role="img" aria-label="Media Offline">'
               '<rect width="320" height="180" fill="#b3261e"/><path d="M0 0L320 180M320 0L0 180" stroke="#7d1914" stroke-width="2" opacity=".55"/>'
               '<rect x="40" y="66" width="240" height="48" rx="4" fill="#7d1914" opacity=".85"/>'
               '<text x="160" y="98" text-anchor="middle" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="22" font-weight="700" fill="#ffffff" letter-spacing="1">Media Offline</text></svg>')


def offline_svg(reason=None):
    return OFFLINE_SVG.encode()
