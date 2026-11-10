"""Clip sets = the "Collections" of UI round 2 (2026-11-09; file is not named collections.py so it can never shadow the standard library): named groups of clips that never touch media.

  * kind 'report'  one per made report (level + ref), created by the Mac that authored the report, so the two Macs never both create it. The clips are the report's scope
                   (job<N> = that card, day<N> = that shooting day, project<N> = that project).
  * kind 'smart'   a saved filter (scene, take, camera, day, card, rating, label, flag, circled, synced, kind, project_id) that fills itself: evaluated live, never stored as a list.
  * kind 'manual'  an explicit list of clip ids.
Rows are replicated like reports (dual.py: owned table, class 1; the only change after creation is the two delete stamps, merged as the maximum of each; never a physical delete).
A delete is soft with an Undo (`restore`). Smart and report collections store no clip ids: a clip that appears later is in them, a clip that is gone is not."""
from __future__ import annotations
import json, re, threading, time
from . import api, db, dual, node

FILTER_KEYS = ("scene", "take", "camera", "day", "card", "rating", "label", "flag", "circled", "synced", "kind", "project_id", "object", "objects_min")
PER = {"scene": "scene", "camera": "camera", "day": "day", "card": "card", "object": "object"}
_cache = {"at": 0.0, "key": None, "rows": None}
_clock = threading.Lock()
TTL = 2.0


def reset_cache():
    with _clock:
        _cache.update(at=0.0, key=None, rows=None)


# ---------------------------------------------------------------------------------------------------------------- the clip rows everything is evaluated on
def rows():
    """Every take of the library in the Clips-library shape (api.library_page rows), cached for 2 seconds so a list of 30 collections costs one pass."""
    key = db._path
    with _clock:
        if _cache["rows"] is not None and _cache["key"] == key and time.time() - _cache["at"] < TTL:
            return _cache["rows"]
    out = api.library_page(None, 20000, 0)["clips"]
    with _clock:
        _cache.update(at=time.time(), key=key, rows=out)
    return out


def _norm(v):
    return re.sub(r"\s+", "", str(v if v is not None else "").strip().lower())


def _normday(v):
    s = _norm(v)
    s = re.sub(r"^d", "", s)
    return re.sub(r"^0+(?=\d)", "", s)


def _normid(v):
    s = _norm(v)
    return re.sub(r"(?<=\D)0+(?=\d)", "", re.sub(r"^0+(?=\d)", "", s))


def _user(r, f):
    e = (r.get("user") or {}).get(f)
    return (e or {}).get("v") if isinstance(e, dict) else None


def _any(want, have, norm):
    ws = want if isinstance(want, (list, tuple)) else [want]
    h = norm(have)
    return any(norm(w) == h for w in ws)


def build_ctx(f):
    """What a filter needs from the database, fetched ONCE per evaluation (matches() itself stays DB-free): the clip identities the object filter keeps.
    `object` is a label or a list of labels (any of them; a leading '-' excludes it); `objects_min` is a number of distinct labels."""
    ctx = {}
    if f.get("object") or f.get("objects_min"):
        from . import locate_store
        want = f.get("object") or []
        want = [want] if isinstance(want, str) else list(want)
        ctx["object_ids"] = locate_store.clip_ids([x for x in want if not str(x).startswith("-")], [str(x)[1:] for x in want if str(x).startswith("-")], int(f.get("objects_min") or 0))
    return ctx


def matches(f, r, ctx=None):
    """Does the clip row `r` pass the filter dict `f`? Every given key must pass. Unknown keys are refused when the collection is made, never silently ignored here.
    `ctx` (from build_ctx) carries the prefetched object sets; without it the object keys are not applied (today's behavior)."""
    oc = (ctx or {}).get("object_ids")
    if oc is not None and (r.get("job_id"), r.get("rel")) not in oc:
        return False
    for k, want in f.items():
        if want in (None, "", []):
            continue
        if k == "scene" and not _any(want, _user(r, "scene"), _normid):
            return False
        if k == "take" and not _any(want, _user(r, "take"), _normid):
            return False
        if k == "camera" and not _any(want, r.get("camera"), _norm):
            return False
        if k == "day" and not _any(want, r.get("day"), _normday):
            return False
        if k == "card" and not _any(want, r.get("card"), _norm):
            return False
        if k == "label" and not _any(want, _user(r, "label"), _norm):
            return False
        if k == "kind" and not _any(want, r.get("kind"), _norm):
            return False
        if k == "project_id" and int(want) != int(r.get("project_id") or 0):
            return False
        if k == "rating":
            try:
                if int(_user(r, "rating") or 0) < int(want):
                    return False
            except (TypeError, ValueError):
                return False
        if k == "flag" and bool(_user(r, "flag")) != bool(want):
            return False
        if k == "circled" and bool(r.get("circled")) != bool(want):
            return False
        if k == "synced":
            st = (r.get("link") or {}).get("state")
            if (st == "matched") != bool(want):
                return False
    return True


def clean_filter(f):
    if not isinstance(f, dict) or not f:
        raise ValueError("a smart collection needs a filter, for example {\"scene\": \"12\"}")
    bad = [k for k in f if k not in FILTER_KEYS]
    if bad:
        raise ValueError("unknown filter: %s (use %s)" % (", ".join(bad), ", ".join(FILTER_KEYS)))
    out = {}
    for k, v in f.items():
        if v in (None, "", []):
            continue
        if k == "objects_min":
            try:
                v = int(v)
            except (TypeError, ValueError):
                raise ValueError("objects_min is a whole number, 1 or more")
            if v < 1:
                raise ValueError("objects_min is a whole number, 1 or more")
        elif k in ("rating", "project_id"):
            if isinstance(v, bool):
                raise ValueError("%s is a whole number" % k)
            try:
                v = int(v)
            except (TypeError, ValueError):
                raise ValueError("%s is a whole number" % k)
            if k == "rating" and not 0 <= v <= 5:
                raise ValueError("rating is 0 to 5")
        elif k in ("flag", "circled", "synced"):
            v = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes")
        elif isinstance(v, list):
            v = [str(x) for x in v][:50]
        else:
            v = str(v)[:200]
        out[k] = v
    if not out:
        raise ValueError("the filter is empty")
    return out


# ---------------------------------------------------------------------------------------------------------------- report scope
def report_jobs(level, ref):
    """The job ids a report is about, from its ref (job<N>[-layout] | day<N> | project<N>). [] when the ref names no clips (a drive report)."""
    ref = str(ref or "")
    m = re.match(r"^job(\d+)(?:-.+)?$", ref)
    if m:
        return [int(m.group(1))]
    m = re.match(r"^day(\d+)$", ref)
    if m:
        return [r["id"] for r in db.q("SELECT id FROM job WHERE day_id=?", (int(m.group(1)),))]
    m = re.match(r"^project(\d+)$", ref)
    if m:
        return [r["id"] for r in db.q("SELECT id FROM job WHERE project_id=?", (int(m.group(1)),))]
    return []


def _has_col(table, col):
    return any(r[1] == col for r in db.conn().execute("PRAGMA table_info(%s)" % table))


def ensure_report_collections():
    """One collection per made report (level + ref), for the reports THIS Mac authored. A deleted report collection is not made again. -> number created.
    The check and the insert run under the one write lock (the page asks twice at load, on separate threads); a second live collection of one report that an
    earlier build already made is delete-stamped (the lowest id stays, nothing is physically removed, Undo works)."""
    with db._wlock:
        return _ensure_report_collections()


def _ensure_report_collections():
    me = max(node.slot(), 0)
    made = 0
    slotcol = "rslot" if _has_col("report", "rslot") else "0"            # a Mac that is not a dual-active node has no author column on reports: every report is its own
    groups = db.q("SELECT level, ref, %s rslot, MIN(id) first_id, MAX(created) created, MAX(project_id) project_id FROM report GROUP BY level, ref%s" % (slotcol, ", rslot" if slotcol == "rslot" else ""))
    have = {r["ckey"] for r in db.q("SELECT ckey FROM collection WHERE kind='report'")}
    seen = {}
    for r in db.q("SELECT id, ckey, deleted_at, restored_at FROM collection WHERE kind='report' AND ckey LIKE ? ORDER BY id", ("%%:%d" % me,)):
        if dual.is_deleted(r):
            continue
        if r["ckey"] in seen:                                              # a duplicate left by two racing list calls: hide it with the normal delete stamp
            db.run("UPDATE collection SET deleted_at=? WHERE id=?", (dual.stamp(dual.max_stamp(r["deleted_at"], r["restored_at"])), r["id"]))
        else:
            seen[r["ckey"]] = r["id"]
    for g in groups:
        if node.slot() >= 0 and g["rslot"] != me:
            continue
        ck = "report:%s:%s:%d" % (g["level"], g["ref"], g["rslot"])
        if ck in have:
            continue
        name = api.report_title(g["level"], g["ref"])
        db.run("INSERT INTO collection(name,kind,source_json,project_id,ckey,created) VALUES(?,?,?,?,?,?)",
               (name, "report", json.dumps({"report_id": g["first_id"], "level": g["level"], "ref": g["ref"]}), g["project_id"], ck, db.now()))
        made += 1
    return made


# ---------------------------------------------------------------------------------------------------------------- reading
def _live(r):
    return not dual.is_deleted(r)


def _source(r):
    s = json.loads(r["source_json"] or "{}")
    if r["kind"] == "report":
        live = dual.LIVE if _has_col("report", "deleted_at") else "1"
        sel = db.q("SELECT id FROM report WHERE level=? AND ref=? AND %s ORDER BY rev DESC, id DESC LIMIT 1" % live, (s.get("level"), s.get("ref")))
        return {"report_id": sel[0]["id"] if sel else s.get("report_id"), "level": s.get("level"), "ref": s.get("ref")}
    if r["kind"] == "manual":
        return {"clips": s.get("clips") or []}
    return {"filter": s.get("filter") or {}}


def clip_rows(r, rs=None):
    """The clip rows of collection row `r`."""
    rs = rs if rs is not None else rows()
    s = json.loads(r["source_json"] or "{}")
    if r["kind"] == "report":
        jobs = set(report_jobs(s.get("level"), s.get("ref")))
        return [x for x in rs if x["job_id"] in jobs]
    if r["kind"] == "manual":
        ids = set(s.get("clips") or [])
        return [x for x in rs if x.get("clip_id") in ids]
    f = s.get("filter") or {}
    ctx = build_ctx(f)                                   # once per evaluation
    return [x for x in rs if matches(f, x, ctx)]


def _public(r, n):
    return {"id": r["id"], "name": r["name"], "kind": r["kind"], "source": _source(r), "count": n, "created_at": r["created"], "project_id": r["project_id"]}


def list_collections(include_deleted=False):
    ensure_report_collections()
    rs = rows()
    out = []
    seen = set()
    from . import visible
    dead = visible.deleted_project_ids()                         # a collection of a soft-deleted project is hidden with it (its clips are not in the library either)
    for r in db.q("SELECT * FROM collection ORDER BY id DESC"):
        if not include_deleted and not _live(r):
            continue
        if r["project_id"] is not None and r["project_id"] in dead:
            continue
        if r["kind"] == "smart":                                  # the same filter made on both Macs lists once
            sig = (r["project_id"], r["name"], r["source_json"])
            if sig in seen:
                continue
            seen.add(sig)
        d = _public(r, len(clip_rows(r, rs)))
        if include_deleted:
            d["deleted"] = not _live(r)
        out.append(d)
    return out


def get(cid):
    r = db.one("SELECT * FROM collection WHERE id=?", (int(cid),))
    if not r:
        raise LookupError("no such collection")
    return r


def clips(cid, limit=300, offset=0, q=None):
    """-> {collection, clips, total, offset, limit}: the Clips-library page shape, limited to this collection."""
    r = get(cid)
    if not _live(r):
        raise LookupError("this collection was deleted (Undo brings it back)")
    limit = max(1, min(int(limit), 20000))
    offset = max(0, int(offset))
    rs = rows()
    if q:                                                         # text search: the library's own search decides, then the collection keeps its members
        ids = {x["clip_id"] for x in api.library_page(q, 20000, 0)["clips"]}
        rs = [x for x in rs if x["clip_id"] in ids]
    sel = clip_rows(r, rs)
    return {"collection": _public(r, len(sel)), "clips": sel[offset:offset + limit], "total": len(sel), "offset": offset, "limit": limit, "truncated": False}


# ---------------------------------------------------------------------------------------------------------------- making
def _name(v):
    n = re.sub(r"\s+", " ", str(v or "")).strip()
    if not n:
        raise ValueError("a collection needs a name")
    if len(n) > 120:
        raise ValueError("the name is 120 characters at most")
    return n


def create_smart(name, flt, project_id=None):
    flt = clean_filter(flt)
    pid = flt.get("project_id") if project_id is None else project_id
    if pid is not None:
        pid = int(pid)
        if not db.one("SELECT 1 FROM project WHERE id=?", (pid,)):
            raise ValueError("unknown project")
        flt["project_id"] = pid
    cid = db.run("INSERT INTO collection(name,kind,source_json,project_id,ckey,created) VALUES(?,?,?,?,?,?)", (_name(name), "smart", json.dumps({"filter": flt}), pid, None, db.now()))
    return _public(get(cid), len(clip_rows(get(cid))))


def create_manual(name, clip_ids):
    if not isinstance(clip_ids, list) or not clip_ids:
        raise ValueError("clips is a list of clip ids")
    ids = []
    for c in clip_ids:
        if not isinstance(c, str) or not re.match(r"^\d+[~:].+", c):
            raise ValueError("a clip id looks like <job_id>~<url-encoded rel>")
        ids.append(c)
    cid = db.run("INSERT INTO collection(name,kind,source_json,project_id,ckey,created) VALUES(?,?,?,?,?,?)", (_name(name), "manual", json.dumps({"clips": list(dict.fromkeys(ids))}), None, None, db.now()))
    return _public(get(cid), len(clip_rows(get(cid))))


def per_values(by, project_id=None):
    if by not in PER:
        raise ValueError("by is one of: " + ", ".join(PER))
    if by == "object":
        return _object_values(project_id)
    key = PER[by]
    vals = {}
    for x in rows():
        if project_id is not None and int(x.get("project_id") or 0) != int(project_id):
            continue
        v = _user(x, "scene") if key == "scene" else x.get(key)
        if v in (None, ""):
            continue
        vals.setdefault(_normday(v) if key == "day" else _normid(v) if key == "scene" else _norm(v), str(v))
    return sorted(vals.values(), key=lambda s: (len(s), s))


def _object_values(project_id=None, limit=40):
    """The labels the object finder found (on at least one clip), most clips first; with a project, only in that project's clips.  None found yet -> a plain refusal with the next step."""
    from . import locate_vocab as V, visible
    dead = visible.deleted_project_ids()
    rs = db.q("SELECT t.label, j.project_id FROM locate_tag t JOIN job j ON j.id=t.job_id %s"
              % ("WHERE j.project_id=?" if project_id is not None else ""), ((int(project_id),) if project_id is not None else ()))
    counts = {}
    for r in rs:
        if r["project_id"] in dead or r["label"] in V.OFF_LABELS:
            continue
        counts[r["label"]] = counts.get(r["label"], 0) + 1
    if not counts:
        raise ValueError("no objects found yet. Press Find objects first; the collections can be made as soon as the first clips have results")
    return [lab for lab, _n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]]


def create_per(by, project_id=None):
    """One smart collection per distinct value of scene | camera | day | card | object. A value that already has a live collection with the same filter is skipped.
    -> {"created": [...], "skipped": n}"""
    from . import locate_vocab as V
    if by not in PER:
        raise ValueError("by is one of: " + ", ".join(PER))
    if project_id not in (None, ""):
        project_id = int(project_id)
        if not db.one("SELECT 1 FROM project WHERE id=?", (project_id,)):
            raise ValueError("unknown project")
    else:
        project_id = None
    label = {"scene": "Scene", "camera": "Camera", "day": "Day", "card": "Card", "object": "Object"}[by]
    live_existing = {(r["project_id"], r["source_json"]) for r in db.q("SELECT * FROM collection WHERE kind='smart'") if _live(r)}
    created, skipped = [], 0
    for v in per_values(by, project_id):
        flt = {by: v}
        if project_id is not None:
            flt["project_id"] = project_id
        src = json.dumps({"filter": flt})
        if (project_id, src) in live_existing:
            skipped += 1
            continue
        suffix = " (possible)" if by == "object" and V.DISPLAY_GATE.get(str(v)) == "possible" else ""
        nm = ("%s %s%s" % (label, v, suffix)) if by != "day" or not str(v).upper().startswith("D") else str(v)
        cid = db.run("INSERT INTO collection(name,kind,source_json,project_id,ckey,created) VALUES(?,?,?,?,?,?)", (_name(nm), "smart", src, project_id, None, db.now()))
        created.append(_public(get(cid), len(clip_rows(get(cid)))))
        live_existing.add((project_id, src))
    return {"created": created, "skipped": skipped}


# ---------------------------------------------------------------------------------------------------------------- delete and Undo (two stamps)
def delete(cid):
    r = get(cid)
    db.run("UPDATE collection SET deleted_at=? WHERE id=?", (dual.stamp(dual.max_stamp(r.get("deleted_at"), r.get("restored_at"))), r["id"]))
    from . import audit
    audit.log("collection_deleted", collection_id=r["id"])


def restore(cid):
    r = get(cid)
    db.run("UPDATE collection SET restored_at=? WHERE id=?", (dual.stamp(dual.max_stamp(r.get("deleted_at"), r.get("restored_at"))), r["id"]))
    from . import audit
    audit.log("collection_restored", collection_id=r["id"])
