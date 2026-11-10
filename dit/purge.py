"""Permanent PURGE of projects (feat/purge-projects, 2026-11-10).

The soft-deleted projects (Settings > Setup > "Deleted (can be restored)"), then every project
including the real first offload, are removed for good on each Mac, with everything tied to them: days, cameras, cards, drive assignments, jobs, destinations, files, clips, proxies, sync links,
slates, events, reports, collections, folder trees, alerts, and the stale `drive` rows of earlier builds and tests. NOTHING on any drive is touched: the copied media stays where it is.

HOW IT STAYS REMOVED (same method as dit/cleanslate.py, identity not bare ids):
  1. FIRST the setting `purge_spec` is written (project identities id+created, job identities, drive identities id+first_seen, the alert cut), and dual.apply_items refuses every peer row that
     belongs to it (dual.is_purged), so a Mac that still holds the rows (not yet upgraded, or catching up) can never send them back;
  2. a DB restore point is taken (VACUUM INTO), every removed row is written in full to `purge-projects-removed-<time>.json` next to the database (plus the media folders that still exist on mounted
     drives), the audit log gets one line per table;
  3. the rows are deleted with the sync triggers silenced and their node_chg / row_hist entries purged, so this Mac ships nothing about them;
  4. the id high-water mark is raised to every removed id, so no id is ever handed out again (a new project can never be mistaken for a purged one).
It never touches: settings, camera catalogue / lenses / gear, folder templates, drive roles (drive_choice), the Telegram tier, the disk index, any file on any drive.
RESTORE: INSERT the rows of the json (each key under "removed" is a table name) with the sync triggers silenced, delete the project ids from `purge_spec`, restart. Or restore the .db restore point.

Entry points: `after_upgrade_purge()` (once at start, the identities in BAKED below: those are the 15 projects of 2026-11-10; a project created later is never matched) and the door verb
`project.purge` (explicit ids; a project that is not soft-deleted needs `include_live: true`)."""
from __future__ import annotations
import json, logging, os, time
from . import audit, config, db, dual

log = logging.getLogger("dit.purge")
FLAG = "purge_all_20261110"
SPEC_KEY = "purge_spec"
# The projects of the 2026-11-10 clean-app order, id -> created (the identity). Read from the live mini; the MacBook holds the same rows (projects replicate).
BAKED = {
    1: "2026-11-07T17:38:24", 2: "2026-11-07T17:40:08", 3: "2026-11-07T19:03:03", 4: "2026-11-07T21:32:15", 5: "2026-11-08T01:22:30", 6: "2026-11-08T13:47:09", 7: "2026-11-08T18:05:50",
    1099511627776: "2026-11-08T01:21:40", 1099511627777: "2026-11-08T02:43:32", 1099511627778: "2026-11-08T13:38:45", 1099511627779: "2026-11-08T13:41:37", 1099511627780: "2026-11-08T13:47:13",
    1099511627781: "2026-11-08T18:06:19", 1099511627782: "2026-11-10T13:08:55", 1099511627783: "2026-11-10T18:19:25",
}

# children first. {P} project ids, {J} job ids, {D} stale drive ids, {A} "alerts": ALL or tied.
PLAN = [
    ("alert", "{ALERTS}"),
    ("event", "job_id IN ({J})"),
    ("pjob", "id IN (SELECT pjob FROM pjob_clip WHERE job_id IN ({J})) AND NOT EXISTS (SELECT 1 FROM pjob_clip x WHERE x.pjob=pjob.id AND x.job_id NOT IN ({J}))"),
    ("pjob_clip", "job_id IN ({J})"),
    ("av_sync", "vjob IN ({J})"),
    ("slate_scan", "job_id IN ({J})"),
    ("locate_fail", "run_id IN (SELECT run_id FROM locate_run WHERE job_id IN ({J}))"),
    ("locate_frame", "job_id IN ({J})"),
    ("locate_run", "job_id IN ({J})"),
    ("locate_tag", "job_id IN ({J})"),
    ("locate_clip", "job_id IN ({J})"),
    ("locate_queue", "job_id IN ({J})"),
    ("locate_clip_fail", "job_id IN ({J})"),
    ("locate_project_opt", "project_id IN ({P})"),
    ("card_clearance", "job_id IN ({J})"),
    ("copy_erased", "job_id IN ({J})"),
    ("format_clear", "job_id IN ({J})"),
    ("clip", "job_id IN ({J})"),
    ("job_file_dest", "job_id IN ({J})"),
    ("job_file", "job_id IN ({J})"),
    ("job_dest", "job_id IN ({J})"),
    ("report", "project_id IN ({P})"),
    ("collection", "project_id IN ({P})"),
    ("job", "id IN ({J})"),
    ("drive_assign", "project_id IN ({P})"),
    ("card", "project_id IN ({P})"),
    ("camera_lens", "camera_id IN (SELECT id FROM camera WHERE project_id IN ({P}))"),
    ("camera", "project_id IN ({P})"),
    ("shoot_day", "project_id IN ({P})"),
    ("gap_note", "project_id IN ({P})"),
    ("track_name", "project_id IN ({P})"),
    ("project_delivery", "project_id IN ({P})"),
    ("project_tree", "project_id IN ({P})"),
    ("project", "id IN ({P})"),
    ("drive", "id IN ({D})"),
]


def _ids(xs):
    return ",".join(str(int(x)) for x in xs) or "0"


def _is_deleted(p):
    return dual.is_deleted(p)


def resolve(identities, include_live=False):
    """{id: created} -> the projects that exist HERE with exactly that identity. A project that is not soft-deleted is skipped unless include_live. Returns (rows, skipped_live)."""
    rows, live = [], []
    for pid, created in identities.items():
        p = db.one("SELECT * FROM project WHERE id=?", (int(pid),))
        if not p or (created and p["created"] != created):
            continue
        if not include_live and not _is_deleted(p):
            live.append(p)
            continue
        rows.append(p)
    return rows, live


def _stale_drives(P, J):
    """drive rows that back no drive role (drive_choice by volume uuid or serial) and that nothing which survives uses."""
    return [r["id"] for r in db.q(
        "SELECT id FROM drive WHERE NOT (UPPER(IFNULL(volume_uuid,'')) IN (SELECT UPPER(volume_uuid) FROM drive_choice WHERE volume_uuid IS NOT NULL) "
        "OR (hw_serial IS NOT NULL AND hw_serial IN (SELECT serial FROM drive_choice WHERE serial IS NOT NULL))) "
        "AND id NOT IN (SELECT drive_id FROM job_dest WHERE drive_id IS NOT NULL AND job_id NOT IN (%s)) "
        "AND id NOT IN (SELECT drive_id FROM drive_assign WHERE project_id NOT IN (%s))" % (_ids(J), _ids(P)))]


def _sql(where, P, J, D, alerts_all):
    alerts = "1" if alerts_all else "job_id IN (%s) OR project_id IN (%s) OR card_key IN (SELECT source_name FROM job WHERE id IN (%s))" % (_ids(J), _ids(P), _ids(J))
    return where.format(P=_ids(P), J=_ids(J), D=_ids(D), ALERTS=alerts)


def _pk_text(table, row):
    cols = dual.PK.get(table)
    return (chr(31)).join(str(row[c]) for c in cols) if cols else None


def media_folders(P, J):
    """READ ONLY: where the copies of these jobs live, and which of those folders still exist on a mounted drive. A path is only stat'ed when its volume is mounted (a different device than
    `/`); A001 and anything that is not under /Volumes is never looked at. Nothing is listed, read or changed on a drive."""
    out, seen = [], set()
    root_dev = os.stat("/").st_dev
    names = {r["id"]: r["name"] for r in db.q("SELECT id, name FROM project WHERE id IN (%s)" % _ids(P))}
    for d in db.q("SELECT j.id job, j.project_id, d.role, d.root, d.rel_dir FROM job_dest d JOIN job j ON j.id=d.job_id WHERE j.id IN (%s) AND d.root IS NOT NULL" % _ids(J)):
        root, rel = d["root"], (d["rel_dir"] or "").strip("/")
        base = os.path.join(root, rel)
        pname = names.get(d["project_id"]) or ""
        parts = rel.split("/") if rel else []
        top = os.path.join(root, *parts[:parts.index(pname) + 1]) if pname in parts else None      # the project's own folder (the one an agent would archive)
        for path, kind in ((top, "project folder"), (base, "offload folder")):
            if not path or (path, d["job"]) in seen:
                continue
            seen.add((path, d["job"]))
            exists, why = None, None
            segs = root.split("/")
            if len(segs) < 3 or segs[1] != "Volumes" or segs[2].upper() == "A001":
                why = "not looked at (not a mounted copy drive)"
            else:
                mount = "/".join(segs[:3])
                try:
                    if os.stat(mount).st_dev == root_dev:
                        why = "volume not mounted"
                    else:
                        exists = os.path.isdir(path)
                except OSError:
                    why = "volume not mounted"
            out.append({"job": d["job"], "project": pname, "role": d["role"], "kind": kind, "path": path, "exists": exists, "note": why})
    return out


def _busy(hub, J):
    if hub is not None and any(j in getattr(hub, "running", {}) for j in J):
        return True
    return False


def purge(identities, hub=None, include_live=False, alerts_all=False, drives=False, flag=None):
    """Purge the projects of `identities` ({id: created or None}) from THIS Mac. -> {"removed": {table: n}, "projects": [...], "media_folders": [...], "skipped": reason|None, ...}.
    Idempotent: a project that is no longer here is simply absent. Nothing is removed while a copy of one of these jobs runs."""
    ident = {int(k): v for k, v in identities.items()}
    for k in list(ident):
        if ident[k] is None:
            r = db.one("SELECT created FROM project WHERE id=?", (k,))
            if r:
                ident[k] = r["created"]
    prow, live = resolve(ident, include_live)
    P = [p["id"] for p in prow]
    jobs = db.q("SELECT id, created FROM job WHERE project_id IN (%s)" % _ids(P)) if P else []
    J = [j["id"] for j in jobs]
    if _busy(hub, J):
        return {"removed": {}, "projects": [], "media_folders": [], "skipped": "a copy of one of these projects is running: nothing is removed while one runs (the next start tries again)"}
    D = _stale_drives(P, J) if drives else []
    if not P and not D:
        if flag:
            db.set_setting(flag, db.now())
        return {"removed": {}, "projects": [], "media_folders": [], "skipped": None, "live_skipped": [p["id"] for p in live]}
    drows = {r["id"]: r["first_seen"] for r in db.q("SELECT id, first_seen FROM drive WHERE id IN (%s)" % _ids(D))} if D else {}
    cut = time.strftime("%Y-%m-%dT%H:%M:%S")                                  # alert.created is local time
    # 1. FIRST: from now on the sync refuses every peer row of these identities
    spec = db.get_setting(SPEC_KEY, None) or {"v": 1, "projects": {}, "jobs": {}, "drives": {}}
    spec["projects"] = {**(spec.get("projects") or {}), **{str(p["id"]): p["created"] for p in prow}}
    spec["jobs"] = {**(spec.get("jobs") or {}), **{str(j["id"]): j["created"] for j in jobs}}
    spec["drives"] = {**(spec.get("drives") or {}), **{str(k): v for k, v in drows.items()}}
    if alerts_all:
        spec["alerts_before"] = cut
    db.set_setting(SPEC_KEY, spec)
    # 2. what would go (read only), the media folders, the restore point and the restore file
    plan = {}
    for t, where in PLAN:
        try:
            rows = db.q("SELECT * FROM %s WHERE %s" % (t, _sql(where, P, J, D, alerts_all)))
        except Exception as e:
            log.warning("purge: %s skipped (%s)", t, e)
            continue
        if rows:
            plan[t] = rows
    media = media_folders(P, J)
    state_dir = os.path.dirname(config.db_path())
    stamp = time.strftime("%Y%m%d-%H%M%S")
    try:
        restore = os.path.join(state_dir, "pre-purge-projects-%s.db" % stamp)
        dual.backup_to(restore)
        audit.log("purge_restore_point", path=restore)
    except Exception:
        log.exception("purge: restore point failed; nothing was removed")
        return {"removed": {}, "projects": [], "media_folders": [], "skipped": "the restore point could not be taken"}
    out_json = os.path.join(state_dir, "purge-projects-removed-%s.json" % stamp)
    with open(out_json, "w") as f:
        json.dump({"purged_at": db.now(), "projects": [{"id": p["id"], "name": p["name"], "created": p["created"]} for p in prow], "removed": plan, "media_folders": media}, f, default=str, indent=1)
    # 3. the id marks first, then the delete (sync triggers silenced, the queued log of the rows purged)
    db.ensure_id_hwm()
    for t, rows in plan.items():
        if t in dual.ID_TABLES:
            for r in rows:
                if isinstance(r.get("id"), int):
                    db.bump_id_hwm(t, r["id"] >> 40, r["id"])
    removed = {}
    try:
        act_id = int(db.get_setting("active_project_id", None))
    except (TypeError, ValueError):
        act_id = None
    c = db.conn()
    with db._wlock, dual.applying():
        c.execute("BEGIN IMMEDIATE")
        try:
            have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('node_chg','row_hist')")}
            for t, where in PLAN:
                rows = plan.get(t) or []
                if not rows:
                    continue
                removed[t] = c.execute("DELETE FROM %s WHERE %s" % (t, _sql(where, P, J, D, alerts_all))).rowcount
                for r in rows:
                    pk = _pk_text(t, r)
                    if pk is not None:
                        for side in have:
                            c.execute("DELETE FROM %s WHERE tbl=? AND pk=?" % side, (t, pk))
            if P and act_id is not None and act_id in P:
                c.execute("DELETE FROM setting WHERE key='active_project_id'")
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
    for t, n in removed.items():
        audit.log("purge_removed", table=t, n=n, pks=[_pk_text(t, r) or r.get("id") or r.get("job_id") for r in plan[t]][:60], restore_file=out_json)
    audit.log("purge_done", projects=[{"id": p["id"], "name": p["name"]} for p in prow], removed=removed, media_folders=len(media), restore_file=out_json)
    try:
        from . import choice
        choice.refresh_registry()
    except Exception:
        log.exception("purge: refreshing the drive registry")
    if flag:
        db.set_setting(flag, db.now())
    return {"removed": removed, "projects": [{"id": p["id"], "name": p["name"]} for p in prow], "media_folders": media, "skipped": None, "restore_file": out_json, "restore_point": restore,
            "live_skipped": [p["id"] for p in live]}


def after_upgrade_purge(hub=None):
    """Start-up, once: the 15 projects of the clean-app order (identities in BAKED), the old alerts, the stale drive rows. Database rows only; no volume is touched. The flag is set only when it went
    through (a running copy of one of them, or a failed restore point, leaves it unset so the next start tries again)."""
    if db.get_setting(FLAG, None):
        return {"removed": {}, "skipped": "already done"}
    r = purge(BAKED, hub=hub, include_live=True, alerts_all=True, drives=True, flag=None)
    if not r.get("skipped"):
        db.set_setting(FLAG, db.now())
    return r
