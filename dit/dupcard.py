"""Already-copied guard

A card that was fully offloaded and verified in a project is never copied into the SAME project again by any path (his click on "Copy this card", the automatic
start, the re-plug / restart path, the limbo restart, the door). The copy STOPS and the card tile says so. "Copy again" is a deliberate second step with a typed
reason (chain.copy_again). A card that has NEW files beyond an earlier offload copies only the new ones as the next roll. The same card in ANOTHER project is allowed
(a test, a second delivery): the guard is per project.

Identity of an already-offloaded card: volume UUID (or reader serial + label when a UUID is missing on either side), the file list with sizes and modified times as
the earlier job recorded it, and the checksums on record (every file verified on both copies). Pure reads: nothing here writes a file or deletes anything.

Duplicate marking (duplicate_info / duplicate_audit): a later job of the same card whose files an earlier verified job already holds, made without a recorded
"Copy again" reason, is shown as "Duplicate copy of R01 (job ...)" or, when it never finished, "Unfinished duplicate copy of R01 (job ...)". Taking such a copy away
is the one button "Remove this unfinished duplicate": chain.discard_duplicate, only on his click, only after audit() proves the original holds every file
byte-identical by checksum on every copy drive. The file removal itself lives in dit/dupremove.py (the single exemption of the no-delete scan).
"""
from __future__ import annotations
import json
import logging
import os
import re
import time

from . import db, engine

log = logging.getLogger("dit.dupcard")

LISTING_DEADLINE_S = 25          # a card that cannot be walked in this time is judged by identity alone (the safe side: stop and warn)
GUESS_AGAIN = "copy_again_reason"


def _base(n):
    return re.sub(r" \d+$", "", n or "")


def _stamp(s):
    """'2026-11-11T14:38:16' -> '11 Nov 14:38' (plain words for the tile)."""
    try:
        t = time.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S")
        return time.strftime("%d %b %H:%M", t).lstrip("0")
    except Exception:
        return str(s or "an earlier time")


def same_card_sql(uuid, serial, name):
    """(sql fragment on alias j, args) selecting the jobs of this physical card: the volume UUID is authoritative; without one on both sides, reader serial + label."""
    if uuid:
        return "(j.source_uuid=?)", [uuid]
    if serial and name:
        return "(j.source_uuid IS NULL AND j.source_serial=? AND (j.source_name=? OR j.source_name=?))", [serial, name, _base(name)]
    return None, []


def matching_jobs(project_id, uuid, serial, name, states=("done",)):
    frag, args = same_card_sql(uuid, serial, name)
    if not frag or not project_id:
        return []
    return db.q("SELECT j.* FROM job j WHERE j.project_id=? AND %s AND j.state IN (%s) ORDER BY j.id DESC" % (frag, ",".join("?" * len(states))), [project_id] + args + list(states))


def drives_of(job_id):
    """{'A': drive name, 'B': drive name} of a job's copies."""
    out = {}
    for r in db.q("SELECT d.role, COALESCE(dr.name, d.root) nm FROM job_dest d LEFT JOIN drive dr ON dr.id=d.drive_id WHERE d.job_id=? AND d.role IN ('A','B')", (job_id,)):
        out[r["role"]] = r["nm"]
    return out


def _verified_by_checksum(job):
    """True when the job is a COMPLETE offload on both copies: state done, A and B complete, and every file is checksummed and verified on A and on B (or knowingly skipped)."""
    jid = job["id"]
    if job["state"] != "done":
        return False
    roles = {r["role"] for r in db.q("SELECT role FROM job_dest WHERE job_id=? AND state='complete' AND role IN ('A','B')", (jid,))}
    if roles != {"A", "B"}:
        return False
    files = db.q("SELECT rel, src_hash, state FROM job_file WHERE job_id=?", (jid,))
    if not files:
        return False
    for f in files:
        if f["state"] == "skipped":
            continue
        if not f["src_hash"]:
            return False
        for role in ("A", "B"):
            if not db.one("SELECT 1 FROM job_file_dest WHERE job_id=? AND rel=? AND role=? AND state='verified' AND hash=?", (jid, f["rel"], role, f["src_hash"])):
                return False
    return True


def message(job):
    d = drives_of(job["id"])
    return ("This card is already copied (%s) to Copy A %s and Copy B %s, verified. Nothing was copied."
            % (_stamp(job.get("finished")), d.get("A") or "?", d.get("B") or "?"))


def check(project_id, v):
    """What the guard says about the card `v` (a hub volume dict) in project `project_id`.
    None                      : no earlier verified offload of this card in this project (or its content is not covered): carry on as before.
    {"kind": "already", ...}  : every file on the card is in an earlier complete, checksum-verified offload: STOP.
    {"kind": "new_files", ...}: some files are covered by an earlier offload and others are new: copy only the new ones (the next roll).
    Never raises: a failure to compare means 'already' when an earlier offload of the same card exists (stop, warn, Copy again stays possible)."""
    try:
        prior = [j for j in matching_jobs(project_id, v.get("volume_uuid"), v.get("hw_serial"), v.get("name")) if _verified_by_checksum(j)]
        if not prior:
            return None
        mount = v.get("mount")
        covered_any, compared = None, True
        for j in prior:
            try:
                ch = engine.card_changes(j["id"], mount, deadline=time.time() + LISTING_DEADLINE_S)       # engine deadlines are time.time() values
            except (engine.ListUnfinished, engine.SourceLost, OSError):
                compared = False
                ch = None
            if ch is None:
                return _already(j, compared=False)
            if ch["changed"]:
                continue                                   # the same names with another size or time: a card shot again after a format, not this offload
            if not ch["new"]:
                return _already(j, compared=True)
            if len(ch["new"]) < ch["n_card"]:
                covered_any = covered_any or {"kind": "new_files", "job_id": j["id"], "roll": j.get("roll"), "new": len(ch["new"]), "n_card": ch["n_card"],
                                              "text": "%d new file(s) on this card since %s (%s): only those are copied, as the next roll."
                                                      % (len(ch["new"]), _stamp(j.get("finished")), j.get("roll") or "job %s" % j["id"])}
        return covered_any
    except Exception:
        log.exception("already-copied check")
        return None


def _already(j, compared):
    d = drives_of(j["id"])
    return {"kind": "already", "job_id": j["id"], "roll": j.get("roll"), "finished": j.get("finished"), "copy_a": d.get("A"), "copy_b": d.get("B"),
            "compared": compared, "text": message(j)}


# ---- duplicates already made (marking) ----------------------------------------------------------------------------------------------------

def _files(job_id):
    return {r["rel"]: (r["size"], r["mtime_ns"], r["src_hash"]) for r in db.q("SELECT rel,size,mtime_ns,src_hash FROM job_file WHERE job_id=?", (job_id,))}


def _intended(job):
    try:
        g = json.loads(job.get("guess_json") or "{}")
    except Exception:
        g = {}
    return bool(g.get(GUESS_AGAIN)), g


_DUP_CACHE = {}
_DUP_TTL = 20.0                 # /api/state is polled: a job's duplicate verdict is kept for a few seconds per (job, state, files, reason)


def duplicate_info(job):
    """Cached front of _duplicate_info (the page polls)."""
    if not job:
        return None
    k = (job["id"], job.get("state"), job.get("total_files"), job.get("reason"), job.get("guess_json") and len(job["guess_json"]))
    t = time.monotonic()
    hit = _DUP_CACHE.get(k)
    if hit and t - hit[0] < _DUP_TTL:
        return hit[1]
    if len(_DUP_CACHE) > 400:
        _DUP_CACHE.clear()
    r = _duplicate_info(job)
    _DUP_CACHE[k] = (t, r)
    return r


def _duplicate_info(job):
    """None, or {"of_job", "of_roll", "unfinished", "running", "text"} when `job` re-copies files an earlier VERIFIED job of the same card and project already holds, with no
    recorded "Copy again" reason. Removed duplicates and jobs that copy only new files are never marked."""
    try:
        if not job or str(job.get("reason") or "").startswith("Removed duplicate"):
            return None
        intended, g = _intended(job)
        if intended or g.get("partial_of"):
            return None
        mine = _files(job["id"])
        if not mine:
            return None
        frag, args = same_card_sql(job.get("source_uuid"), job.get("source_serial"), job.get("source_name"))
        if not frag:
            return None
        for p in db.q("SELECT j.* FROM job j WHERE j.project_id=? AND j.id<? AND %s AND j.state='done' ORDER BY j.id DESC" % frag, [job["project_id"], job["id"]] + args):
            if not _verified_by_checksum(p):
                continue
            theirs = _files(p["id"])
            if all(r in theirs and theirs[r][0] == s for r, (s, _m, _h) in mine.items()):
                running = job["state"] in ("running", "queued")
                unfinished = job["state"] != "done"
                roll = p.get("roll") or ("job %s" % p["id"])
                lab = "%s of %s (job %s)" % ("Unfinished duplicate copy" if unfinished else "Duplicate copy", roll, p["id"])
                return {"of_job": p["id"], "of_roll": p.get("roll"), "unfinished": unfinished, "running": running,
                        "text": lab + (" - still copying" if running else ""),
                        "can_discard": not running}
        return None
    except Exception:
        log.exception("duplicate info")
        return None


def dest_dir(hub, job_id, role):
    """(absolute folder, drive name, drive mount) of a job's copy on role's drive RIGHT NOW: the drive's current mount + the job's rel_dir from the DB (folders move, so the
    stored root is not trusted). (None, name, None) when the drive is not connected, (None, None, None) when the job has no folder for that role."""
    d = db.one("SELECT * FROM job_dest WHERE job_id=? AND role=?", (job_id, role))
    if not d or not d.get("rel_dir") or not d.get("drive_id"):
        return None, None, None
    row = db.one("SELECT * FROM drive WHERE id=?", (d["drive_id"],))
    v = hub.vol_of_drive(row) if row else None
    if not v:
        return None, (row or {}).get("name") or role, None
    return os.path.join(v["mount"], d["rel_dir"]), v["name"], v["mount"]


def audit(hub, dup_job, orig_job):
    """Prove the original holds every file of the duplicate, byte-identical by checksum, on every copy drive. -> (ok, [problems]). Reads and hashes only.
    For every file the duplicate has: the original has the same name and size, its recorded checksum equals the duplicate's recorded checksum when the duplicate has one,
    and the original's file on disk (A and B) hashes to that recorded checksum now."""
    probs = []
    theirs, mine = _files(orig_job["id"]), _files(dup_job["id"])
    algo = orig_job.get("algo") or "xxh64"
    paths = {}
    for role in ("A", "B"):
        base, nm, _root = dest_dir(hub, orig_job["id"], role)
        if not base or not os.path.isdir(base):
            probs.append("Copy %s of the original (%s) is not connected: connect it so its files can be checked." % (role, nm or role))
        paths[role] = base
    if probs:
        return False, probs
    for rel, (size, _mt, h) in sorted(mine.items()):
        t = theirs.get(rel)
        if t is None or t[0] != size:
            probs.append("%s is not in the original with the same size." % rel)
            continue
        if not t[2]:
            probs.append("%s has no checksum on record in the original." % rel)
            continue
        if h and h != t[2]:
            probs.append("%s differs from the original (checksums disagree)." % rel)
            continue
        for role in ("A", "B"):
            p = os.path.join(paths[role], rel)
            try:
                got = engine.hash_file(p, algo)
            except OSError as e:
                probs.append("%s is missing or unreadable on the original's Copy %s: %s" % (rel, role, e.strerror or e))
                continue
            if got != t[2]:
                probs.append("%s on the original's Copy %s does not match its checksum." % (rel, role))
    return (not probs), probs
