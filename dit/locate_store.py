"""The object finder's tables (spec 2.5): runs, units, the machine-local queue, the derived tag index and the shown-run rule.

Rows are authored by the Mac that analyzed (its slot is in every row) and live OUTSIDE dual.PK: no triggers, no protocol change, `schema_sig()` unchanged.  Writes are INSERT OR IGNORE
(a unit is written once; the same unit written by both Macs is harmless).  `seq` = max(last own seq + 1, clock in microseconds), allocated inside the inserting transaction.
Nothing here deletes a row of locate_run or locate_frame; only the derived `locate_tag` index and the machine-local queue tables are rewritten (SQL DELETE on those)."""
from __future__ import annotations
import json
import math
import secrets
import time

from . import db, node, locate_vocab as V

KINDS = ("analyzed", "same", "blank", "error")
STAGES = ("S1", "S2", "S3")
STAR = "*"


def my_slot() -> int:
    return max(node.slot(), 0)


def new_run_id() -> str:
    return secrets.token_hex(8)


def next_seq(c, slot: int) -> int:
    """Inside the writer's transaction: never below the clock, never below an earlier own row (a wiped Mac starts above its old numbers)."""
    a = c.execute("SELECT MAX(seq) FROM locate_frame WHERE slot=?", (slot,)).fetchone()[0] or 0
    b = c.execute("SELECT MAX(seq) FROM locate_run WHERE slot=?", (slot,)).fetchone()[0] or 0
    return max(max(a, b) + 1, int(time.time() * 1e6))


# ------------------------------------------------------------------------------------------------ sample times (pure)
def grid(dur_s: float, every_s: float, cap: int = 900):
    """-> (N, [t_ms of every sample time]).  N = min(max(1, round(D / every)), cap); t_k = (k + 0.5) x D / N (the middle of N equal intervals: every time lies inside the clip)."""
    d = max(float(dur_s or 0.0), 0.001)
    n = min(max(1, int(round(d / max(every_s, 0.001)))), max(1, int(cap)))
    return n, [int(round((k + 0.5) * d / n * 1000.0)) for k in range(n)]


def head_idx(n: int):
    """The first, the middle and the last sample time (all of them when N < 3): never skipped."""
    return sorted({0, n // 2, n - 1}) if n >= 3 else list(range(n))


def times_of(run: dict):
    """(all sample times, head times) of a stored run, recomputed from its stored duration and grid size."""
    d, n = (run.get("dur_ms") or 1) / 1000.0, int(run.get("n_all") or run.get("frames_total") or 1)
    ts = [int(round((k + 0.5) * d / n * 1000.0)) for k in range(n)]
    return ts, [ts[i] for i in head_idx(n)]


# ------------------------------------------------------------------------------------------------ runs and units
def start_run(job_id, rel, opts, engine, dur_s, n_all, quick=False, explicit=0, slot=None) -> str:
    """Writes the run's start row (at START, never changed).  frames_total = the number of sample times of the run (the head only for a Quick run)."""
    slot = my_slot() if slot is None else slot
    o = V.normalize(opts)
    n = min(int(n_all), 3) if quick else int(n_all)
    head = len(head_idx(int(n_all)))
    rid = new_run_id()

    def go(c):
        seq = next_seq(c, slot)
        c.execute("INSERT INTO locate_run(run_id,job_id,rel,slot,engine,opts,quick,explicit,frames_total,dur_ms,n_all,ts,seq) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (rid, job_id, rel, slot, engine, json.dumps(o, sort_keys=True), 1 if quick else 0, int(explicit), head if quick else n, int(round(dur_s * 1000)), int(n_all), db.now(), seq))
    db.tx(go)
    return rid


def get_run(run_id):
    return db.one("SELECT * FROM locate_run WHERE run_id=?", (run_id,))


def runs_of(job_id, rel):
    return db.q("SELECT * FROM locate_run WHERE job_id=? AND rel=? ORDER BY ts, seq", (job_id, rel))


def put_unit(run_id, job_id, rel, t_ms, grp, kind, boxes=None, ref_ms=None, tries=None, err=None, seconds=None, slot=None) -> bool:
    """One unit = one prompt on one frame, one transaction.  A skipped frame is ONE row (t, '*') kind 'same'; a blank frame (t, '*') kind 'blank'.  -> True when written."""
    assert kind in KINDS
    slot = my_slot() if slot is None else slot
    out = []

    def go(c):
        seq = next_seq(c, slot)
        cur = c.execute("INSERT OR IGNORE INTO locate_frame(run_id,t_ms,grp,job_id,rel,slot,kind,ref_ms,boxes,tries,err,seconds,seq) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (run_id, int(t_ms), grp, job_id, rel, slot, kind, ref_ms, None if boxes is None else json.dumps(boxes), tries, err, seconds, seq))
        out.append(cur.rowcount == 1)
    db.tx(go)
    return out[0]


def put_units(run_id, job_id, rel, rows, slot=None) -> int:
    """Several skipped/blank rows of S0 in ONE transaction: rows = [(t_ms, kind, ref_ms)] (group '*')."""
    slot = my_slot() if slot is None else slot
    n = []

    def go(c):
        seq = next_seq(c, slot)
        k = 0
        for t, kind, ref in rows:
            k += c.execute("INSERT OR IGNORE INTO locate_frame(run_id,t_ms,grp,job_id,rel,slot,kind,ref_ms,boxes,seq) VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (run_id, int(t), STAR, job_id, rel, slot, kind, ref, "[]", seq + k)).rowcount
        n.append(k)
    db.tx(go)
    return n[0]


def unit_rows(run_id):
    return db.q("SELECT t_ms,grp,kind,ref_ms,boxes,slot,tries,err,seconds FROM locate_frame WHERE run_id=?", (run_id,))


def required_units(run: dict):
    """{t_ms: set(groups the run asks at that time)}: head times ask profile + B, the others only the profile; a Quick run has only the head times."""
    o = json.loads(run["opts"] or "{}")
    ts, head = times_of(run)
    hs = set(head)
    prof, hg = set(V.group_ids(o)), set(V.head_groups(o))
    if run.get("quick"):
        return {t: set(hg) for t in head}
    return {t: (set(hg) if t in hs else set(prof)) for t in ts}


def stats(run: dict, rows=None):
    """Coverage and state facts of one run.  Error rows are outside coverage and outside support; a run with no non-error row is `failed`, never `complete`."""
    rows = unit_rows(run["run_id"]) if rows is None else rows
    req = required_units(run)
    ts, head = times_of(run)
    have, star, star_ref, err = {}, {}, {}, 0
    err_times = set()
    nonerr = 0
    for r in rows:
        if r["kind"] == "error":
            err += 1
            err_times.add(r["t_ms"])
            continue
        nonerr += 1
        if r["grp"] == STAR:
            star[r["t_ms"]] = r["kind"]
            star_ref[r["t_ms"]] = r.get("ref_ms")
        else:
            have.setdefault(r["t_ms"], set()).add(r["grp"])

    def _bad_same(t):
        if star.get(t) != "same":
            return False
        ref = star_ref.get(t)
        return ref is not None and ref in err_times and not have.get(ref) and ref not in star

    valid_star = {t: k for t, k in star.items() if not _bad_same(t)}
    bad_same_n = len(star) - len(valid_star)
    valid_nonerr = max(0, nonerr - bad_same_n)
    done_any = {(r["t_ms"], r["grp"]) for r in rows}                      # a unit counts as done for RESUME when ANY row exists (error rows included)
    covered = sum(1 for t, g in req.items() if t in valid_star or g <= have.get(t, set()))
    units_total = sum(len(g) for t, g in req.items() if t not in star)
    units_done = sum(1 for t, g in req.items() if t not in star for gg in g if (t, gg) in done_any)
    head_done = all((t in valid_star) or all((t, g) in done_any for g in req[t]) for t in head if t in req)
    pending = [(t, gg) for t, g in req.items() if t not in star for gg in sorted(g) if (t, gg) not in done_any]
    total = max(int(run["frames_total"] or 1), 1)
    failed = err > 0 and valid_nonerr == 0
    same = sum(1 for k in valid_star.values() if k == "same")
    blank = sum(1 for k in valid_star.values() if k == "blank")
    return {"skipped": same, "blank": blank, "skip_pct": round(100.0 * same / total, 1), "covered": covered, "frames_total": total, "pct": round(100.0 * covered / total, 2), "errors": err, "non_error": valid_nonerr, "head_done": head_done, "pending": len(pending),
            "complete": (not pending) and not failed, "failed": failed, "units_done": units_done, "units_total": units_total}


def pending_units(run: dict, stage: str):
    """The (t_ms, group) units of one stage that have no row yet, in time order.  S1 = group B on the head times; S2 = the other groups on the head times;
    S3 = every group of the profile on the other times that S0 did not skip or blank."""
    o = json.loads(run["opts"] or "{}")
    ts, head = times_of(run)
    hs = set(head)
    rows = unit_rows(run["run_id"])
    done = {(r["t_ms"], r["grp"]) for r in rows}
    star = {r["t_ms"] for r in rows if r["grp"] == STAR}
    prof = V.group_ids(o)
    out = []
    if stage == "S1":
        out = [(t, V.SLATE_GROUP) for t in head if t not in star and (t, V.SLATE_GROUP) not in done]
    elif stage == "S2":
        out = [(t, g) for t in head if t not in star for g in prof if g != V.SLATE_GROUP and (t, g) not in done]
    elif stage == "S3" and not run.get("quick"):
        out = [(t, g) for t in ts if t not in hs and t not in star for g in prof if (t, g) not in done]
    return out


def analyzed_times(run_id):
    return sorted({r["t_ms"] for r in unit_rows(run_id) if r["grp"] != STAR and r["kind"] == "analyzed"})


# ------------------------------------------------------------------------------------------------ the shown run
def _rank_key(run, st):
    return (-st["pct"], run["ts"] or "", run["slot"])


def runs_with_stats(job_id, rel):
    return [(r, stats(r)) for r in runs_of(job_id, rel)]


def shown_run(job_id, rel, rws=None):
    """(run, stats) that chips, find, filter and reports read, or None.  Rule (spec 2.5): the newest explicit run that qualifies (`explicit` 1 once its head is finished; 2 once its
    coverage % reaches the coverage % of the run it would replace, or that run is failed); else the non-failed run with the highest coverage % (ties: older, then lower slot);
    a failed run only when nothing else exists."""
    rws = runs_with_stats(job_id, rel) if rws is None else rws
    if not rws:
        return None
    ok = [(r, s) for r, s in rws if not s["failed"]]
    for r, s in sorted(rws, key=lambda x: (x[0]["ts"] or "", x[0]["seq"]), reverse=True):
        if not r["explicit"] or s["failed"]:
            continue
        if r["explicit"] == 1:
            if s["head_done"]:
                return r, s
            continue
        older = [(rr, ss) for rr, ss in ok if rr["run_id"] != r["run_id"] and (rr["ts"] or "") < (r["ts"] or "")]
        if not older:
            return r, s
        base = sorted(older, key=lambda x: _rank_key(*x))[0]
        if s["pct"] >= base[1]["pct"]:
            return r, s
    if ok:
        return sorted(ok, key=lambda x: _rank_key(*x))[0]
    return sorted(rws, key=lambda x: (x[0]["ts"] or "", x[0]["slot"]))[-1]


def has_usable_run(job_id, rel) -> bool:
    """Any run of any slot that is not failed (a run that arrived from the other Mac counts)."""
    return any(not s["failed"] for _r, s in runs_with_stats(job_id, rel))


def stale_partial(job_id, rel, stale_s, now=None):
    """A partial run started by the OTHER Mac whose newest row is older than `stale_s` (judged from the clock-based seq), when no run of the clip is complete: this Mac may finish it."""
    now_us = (time.time() if now is None else now) * 1e6
    mine = my_slot()
    rws = runs_with_stats(job_id, rel)
    if any(s["complete"] for _r, s in rws):
        return None
    for r, s in rws:
        if r["slot"] != mine and not s["failed"] and not s["complete"]:
            last = max(r["seq"] or 0, (db.one("SELECT MAX(seq) m FROM locate_frame WHERE run_id=?", (r["run_id"],)) or {}).get("m") or 0)
            if now_us - last > stale_s * 1e6:
                return r
    return None


def resumable_partial(job_id, rel):
    """This Mac's own newest run of a clip when it is partial (not complete, not failed) and nothing is queued for it: after a database restore or a lost queue it is resumed in place."""
    mine = my_slot()
    mine_runs = [(r, s) for r, s in runs_with_stats(job_id, rel) if r["slot"] == mine]
    if not mine_runs:
        return None
    r, s = max(mine_runs, key=lambda x: (x[0]["ts"] or "", x[0]["seq"]))
    return r if (not s["complete"] and not s["failed"]) else None


def run_state(run, st=None, rws=None):
    """The one meaning each (spec 2.5): failed | complete | replaced | partial.  `stopped`, running and waiting are queue facts of this Mac (see queue_state)."""
    st = st or stats(run)
    if st["failed"]:
        return "failed"
    mine = [r for r in runs_of(run["job_id"], run["rel"]) if r["slot"] == run["slot"] and ((r["ts"] or "", r["seq"]) > (run["ts"] or "", run["seq"]))]
    if mine:
        return "replaced"
    return "complete" if st["complete"] else "partial"


# ------------------------------------------------------------------------------------------------ derived tags
def parse_boxes(raw, strict=False):
    """Parse and canonicalize stored boxes -> [[label, x1, y1, x2, y2]] on 0..1000, dropping OFF_LABELS and invalid entries."""
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            b = json.loads(raw or "[]")
        except ValueError:
            if strict:
                raise ValueError("invalid boxes json")
            return []
    else:
        b = raw
    if not isinstance(b, list):
        if strict:
            raise ValueError("boxes must be a list")
        return []
    out = []
    for item in b:
        if not isinstance(item, (list, tuple)) or len(item) != 5 or not isinstance(item[0], str):
            if strict:
                raise ValueError("malformed box entry")
            continue
        lab = V.norm_label(item[0])
        if not lab or lab in V.OFF_LABELS:
            continue
        try:
            coords = []
            for v in item[1:]:
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
                    raise ValueError("non-finite box coord")
                if strict and not (0.0 <= float(v) <= 1000.0):
                    raise ValueError("box coord out of range")
                coords.append(max(0, min(1000, int(round(float(v))))))
        except (TypeError, ValueError):
            if strict:
                raise ValueError("invalid box coordinates")
            continue
        x1, y1, x2, y2 = coords
        if x2 - x1 < 2 or y2 - y1 < 2:
            continue
        out.append([lab, x1, y1, x2, y2])
    return out[:80]


def _labels_of_boxes(boxes_json):
    return [x[0] for x in parse_boxes(boxes_json)]


def rebuild_tags(job_id, rel):
    """locate_tag(label, frames, of_frames, max_count) from the SHOWN run: frames in which the label was found / covered frames.  Same frames count as their reference frame."""
    sh = shown_run(job_id, rel)

    def go(c):
        c.execute("DELETE FROM locate_tag WHERE job_id=? AND rel=?", (job_id, rel))
        c.execute("DELETE FROM locate_clip WHERE job_id=? AND rel=?", (job_id, rel))
        if not sh or sh[1]["failed"]:
            if sh:
                c.execute("INSERT INTO locate_clip(job_id,rel,run_id,state,pct,covered,frames_total,skip_pct,looked,ts) VALUES(?,?,?,?,?,?,?,?,?,?)", (job_id, rel, sh[0]["run_id"], "failed", 0, 0, sh[1]["frames_total"], 0, 0, db.now()))
            return 0
        run, st = sh
        c.execute("INSERT INTO locate_clip(job_id,rel,run_id,state,pct,covered,frames_total,skip_pct,looked,ts) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (job_id, rel, run["run_id"], "complete" if st["complete"] else "partial", st["pct"], st["covered"], st["frames_total"], st["skip_pct"], st["covered"], db.now()))
        rows = unit_rows(run["run_id"])
        per_t, analyzed_t, err_t = {}, set(), set()
        for r in rows:
            if r["kind"] == "error":
                err_t.add(r["t_ms"])
            elif r["kind"] == "analyzed" and r["grp"] != STAR:
                analyzed_t.add(r["t_ms"])
                per_t.setdefault(r["t_ms"], []).extend(_labels_of_boxes(r["boxes"]))
        for r in rows:
            if r["kind"] == "same" and r["ref_ms"] in per_t:
                per_t.setdefault(r["t_ms"], []).extend(per_t[r["ref_ms"]])
        frames, mx = {}, {}
        for t, labs in per_t.items():
            seen = {}
            for l in labs:
                seen[l] = seen.get(l, 0) + 1
            for l, n in seen.items():
                frames[l] = frames.get(l, 0) + 1
                mx[l] = max(mx.get(l, 0), n)
        looked = set(analyzed_t)
        for r in rows:
            if r["kind"] == "same":
                ref = r.get("ref_ms")
                if ref is None or ref in analyzed_t or ref not in err_t:
                    looked.add(r["t_ms"])
        cov = len(looked)
        for l, n in frames.items():
            c.execute("INSERT INTO locate_tag(job_id,rel,label,frames,of_frames,max_count) VALUES(?,?,?,?,?,?)", (job_id, rel, l, n, max(cov, n), mx[l]))
        return len(frames)
    return db.tx(go)


def tags_of(job_id, rel):
    return db.q("SELECT label,frames,of_frames,max_count FROM locate_tag WHERE job_id=? AND rel=? ORDER BY frames DESC, label", (job_id, rel))


def clip_ids(any_labels=(), none_labels=(), min_objects=0):
    """The set of clip identities (job_id, rel) the object filter keeps: any of `any_labels` (if given), none of `none_labels`, at least `min_objects` distinct labels."""
    sql, args = ["SELECT job_id, rel FROM locate_tag"], []
    conds = []
    if any_labels:
        conds.append("label IN (%s)" % ",".join("?" * len(any_labels)))
        args += [V.norm_label(x) or x for x in any_labels]
    if conds:
        sql.append("WHERE " + " AND ".join(conds))
    sql.append("GROUP BY job_id, rel")
    if min_objects:
        sql.append("HAVING COUNT(DISTINCT label) >= %d" % int(min_objects))
    got = {(r["job_id"], r["rel"]) for r in db.q(" ".join(sql), args)}
    if none_labels:
        bad = {(r["job_id"], r["rel"]) for r in db.q("SELECT job_id, rel FROM locate_tag WHERE label IN (%s)" % ",".join("?" * len(none_labels)), [V.norm_label(x) or x for x in none_labels])}
        got -= bad
    return got


# ------------------------------------------------------------------------------------------------ the machine-local queue
def enqueue(job_id, rel, stages=STAGES, run_id="", prio=None, ord_=None, explicit=0, opts=None, quick=False):
    """One row per stage.  Automatic entries: prio = the stage number (every clip gets S1 and S2 before any S3), newest job first; run_id '' until the run starts.
    Explicit entries (the user's Analyze): prio 0, order of selection, all stages of one clip before the next."""
    rows = []
    for stg in stages:
        p = prio if prio is not None else int(stg[1])
        o = ord_ if ord_ is not None else -int(job_id)
        rows.append((run_id, job_id, rel, stg, p, o, explicit, json.dumps(V.normalize(opts), sort_keys=True) if opts else None, 1 if quick else 0))
    db.many("INSERT OR IGNORE INTO locate_queue(run_id,job_id,rel,stage,prio,ord,state,explicit,opts,quick) VALUES(?,?,?,?,?,?,'queued',?,?,?)", rows)


def attach_run(job_id, rel, run_id):
    """The entries of a clip that had no run get the run that just started (an entry belongs to the newest active run of its clip on this Mac)."""
    db.run("UPDATE OR IGNORE locate_queue SET run_id=? WHERE job_id=? AND rel=? AND run_id=''", (run_id, job_id, rel))


def next_entries(limit=40):
    """The next queue entries in order (the engine takes the first it can work on and skips the ones whose source is not there)."""
    return db.q("SELECT * FROM locate_queue WHERE state IN ('queued','running') ORDER BY prio, CASE WHEN prio=0 AND ord<0 THEN stage ELSE '' END, ord, rel, stage LIMIT ?", (int(limit),))


def next_entry():
    r = next_entries(1)
    return r[0] if r else None


def entries_of(job_id, rel):
    return db.q("SELECT * FROM locate_queue WHERE job_id=? AND rel=? ORDER BY stage", (job_id, rel))


def set_entry(e, state):
    if state in ("done", "failed", "running"):
        db.run("UPDATE locate_queue SET state=? WHERE run_id=? AND job_id=? AND rel=? AND stage=? AND state IN ('queued','running')", (state, e["run_id"], e["job_id"], e["rel"], e["stage"]))
    else:
        db.run("UPDATE locate_queue SET state=? WHERE run_id=? AND job_id=? AND rel=? AND stage=?", (state, e["run_id"], e["job_id"], e["rel"], e["stage"]))


def queued_clip_keys():
    return {(r["job_id"], r["rel"]) for r in db.q("SELECT DISTINCT job_id, rel FROM locate_queue WHERE state IN ('queued','running','stopped')")}


def stop_entries(job_id=None, rel=None):
    if job_id is None:
        db.run("UPDATE locate_queue SET state='stopped' WHERE state IN ('queued','running')")
    else:
        db.run("UPDATE locate_queue SET state='stopped' WHERE job_id=? AND rel=? AND state IN ('queued','running')", (job_id, rel))


def resume_entries():
    db.run("UPDATE locate_queue SET state='queued' WHERE state='stopped'")


def entries_open(job_id, rel):
    return bool(db.one("SELECT 1 FROM locate_queue WHERE job_id=? AND rel=? AND state IN ('queued','running')", (job_id, rel)))


def finish_clip_entries(job_id, rel, run_id):
    db.run("UPDATE locate_queue SET state='done' WHERE job_id=? AND rel=? AND run_id=? AND state IN ('queued','running')", (job_id, rel, run_id))


# ------------------------------------------------------------------------------------------------ errors with a limit (machine-local)
def fail_get(run_id, t_ms, grp):
    return db.one("SELECT * FROM locate_fail WHERE run_id=? AND t_ms=? AND grp=?", (run_id, int(t_ms), grp))


def fail_bump(run_id, t_ms, grp, err, next_ts=None):
    db.run("INSERT INTO locate_fail(run_id,t_ms,grp,tries,last_err,next_try_ts) VALUES(?,?,?,1,?,?) ON CONFLICT(run_id,t_ms,grp) DO UPDATE SET tries=tries+1,last_err=excluded.last_err,next_try_ts=excluded.next_try_ts",
           (run_id, int(t_ms), grp, str(err)[:300], next_ts))
    return fail_get(run_id, t_ms, grp)["tries"]


CLIP_BACKOFF_S = (3600, 6 * 3600, 24 * 3600)           # 1 hour, 6 hours, 24 hours, then daily


def clip_fail_bump(job_id, rel, now=None):
    now = time.time() if now is None else now
    r = db.one("SELECT tries FROM locate_clip_fail WHERE job_id=? AND rel=?", (job_id, rel))
    n = (r["tries"] if r else 0) + 1
    wait = CLIP_BACKOFF_S[min(n - 1, len(CLIP_BACKOFF_S) - 1)] if n <= len(CLIP_BACKOFF_S) else 24 * 3600
    db.run("INSERT INTO locate_clip_fail(job_id,rel,tries,next_try_ts) VALUES(?,?,?,?) ON CONFLICT(job_id,rel) DO UPDATE SET tries=excluded.tries,next_try_ts=excluded.next_try_ts", (job_id, rel, n, now + wait))
    return n, now + wait


def clip_fail_due(job_id, rel, now=None):
    now = time.time() if now is None else now
    r = db.one("SELECT next_try_ts FROM locate_clip_fail WHERE job_id=? AND rel=?", (job_id, rel))
    return r is None or (r["next_try_ts"] or 0) <= now


def clip_fail_clear(job_id, rel):
    db.run("DELETE FROM locate_clip_fail WHERE job_id=? AND rel=?", (job_id, rel))


def counters():
    q = lambda s: (db.one(s) or {}).get("n", 0)
    return {"clips_queued": q("SELECT COUNT(DISTINCT job_id||'|'||rel) n FROM locate_queue WHERE state IN ('queued','running')"),
            "runs": q("SELECT COUNT(*) n FROM locate_run"), "units": q("SELECT COUNT(*) n FROM locate_frame")}
