"""One-shot FULL CLEAN SLATE for the first offload (2026-11-10, branch feat/clean-slate-reset).

A project, six drive roles and one real offload of the card "Untitled" were set up
for him by mistake. This module forgets exactly those things, on each Mac, once, keyed to the EXACT ids below (nothing is found by pattern except the rows that hang off those ids):

  * project 1099511627783 (+ its day, drive assignments, reports, collections), jobs 1099511627797 and 1099511627796 (+ destinations, files, clips, proxies, sync links, slate scans, events)
  * every alert about the card "Untitled" or about those jobs / that project
  * the role rows of the six drives he was made to answer for (STUDIO-SYS-03, STUDIO-SYS-04, STUDIO-ARCHIVE-A, STUDIO-ARCHIVE-B, STUDIO-VAULT-A, STUDIO-VAULT-B) and of the card, so the New-drive popup asks again; the seeded defaults
    (STUDIO-SYS-01 Ignore, STUDIO-SYS-02 Ignore, A001 Off limits) are NOT touched
  * the `drive` rows made today for those drives (the three prepared on 2026-11-07 stay), the active-project setting
  * the card's index entry is hidden through the index's own forget (restorable); nothing on any drive or card is read, written or deleted

HOW IT STAYS REMOVED ACROSS THE SYNC. Deletes are not replicated (only the project / report soft-delete stamps are), so every Mac runs this itself, and:
  1. the rows are deleted with the sync triggers silenced and the queued log entries for them (node_chg, row_hist) are purged, so this Mac ships nothing about them;
  2. the exact ids are written to the local setting `forget_spec`, and dual.apply_items REFUSES any peer row that belongs to them (dual.is_forgotten), so a Mac that still holds them
     (not yet upgraded, or catching up) can never bring them back;
  3. a flag (`clean_slate_20261110`) makes it run once.
RESTORE: every removed row is written, in full, to `clean-slate-20261110-removed.json` next to the database and summarised in the audit log (action clean_slate_removed); a restore point of the
whole database is taken first (`pre-clean-slate-code-<time>.db`). To bring it back: INSERT the rows of the json (each key is a table name) with the sync triggers silenced, delete the
`forget_spec` setting and the flag, and restart.
"""
from __future__ import annotations
import json, logging, os, time
from . import audit, config, db, dual

log = logging.getLogger("dit.cleanslate")
FLAG = "clean_slate_20261110"
SPEC = {
    "projects": [1099511627783],
    "jobs": [1099511627797, 1099511627796],
    "card_name": "Untitled",
    "card_uuid": "00000000-0000-0000-0000-000000000007",
    "role_uuids": [
        "00000000-0000-0000-0000-000000000008",      # STUDIO-SYS-03
        "00000000-0000-0000-0000-000000000009",      # STUDIO-SYS-04
        "00000000-0000-0000-0000-000000000003",      # STUDIO-ARCHIVE-A
        "00000000-0000-0000-0000-000000000006",      # STUDIO-ARCHIVE-B
        "00000000-0000-0000-0000-000000000005",      # STUDIO-VAULT-A
        "00000000-0000-0000-0000-000000000004",      # STUDIO-VAULT-B
        "00000000-0000-0000-0000-000000000007",      # the card
    ],
    "keep_drive_ids": [1649267441664, 1649267441665, 1649267441666],      # drive rows prepared on 2026-11-07: they stay
    "drive_rows_since": "2026-11-10",
}
# tables in deletion order: children first. (sql, kind) with {P} {J} placeholders for the id lists.
PLAN = [
    ("alert", "card_key=:card OR job_id IN ({J}) OR project_id IN ({P})"),
    ("event", "job_id IN ({J})"),
    ("pjob", "id IN (SELECT pjob FROM pjob_clip WHERE job_id IN ({J})) AND NOT EXISTS (SELECT 1 FROM pjob_clip x WHERE x.pjob=pjob.id AND x.job_id NOT IN ({J}))"),      # before its clips: it is found through them
    ("pjob_clip", "job_id IN ({J})"),
    ("av_sync", "vjob IN ({J})"),
    ("slate_scan", "job_id IN ({J})"),
    ("clip", "job_id IN ({J})"),
    ("job_file_dest", "job_id IN ({J})"),
    ("job_file", "job_id IN ({J})"),
    ("job_dest", "job_id IN ({J})"),
    ("report", "project_id IN ({P}) OR {R}"),
    ("collection", "project_id IN ({P})"),
    ("job", "id IN ({J})"),
    ("drive_assign", "project_id IN ({P})"),
    ("card", "project_id IN ({P})"),
    ("camera", "project_id IN ({P})"),
    ("shoot_day", "project_id IN ({P})"),
    ("project", "id IN ({P})"),
    ("drive_choice", "volume_uuid IN ({U})"),
    ("drive", "volume_uuid IN ({U}) AND first_seen>=:since AND id NOT IN ({K})"),
]


def _sql(where):
    ph = lambda xs: ",".join(str(int(x)) for x in xs)
    R = " OR ".join("ref LIKE 'job%d%%'" % int(j) for j in SPEC["jobs"]) or "0"
    return where.format(P=ph(SPEC["projects"]) or "0", J=ph(SPEC["jobs"]) or "0", U=",".join("'%s'" % u for u in SPEC["role_uuids"]) or "''", K=ph(SPEC["keep_drive_ids"]) or "0", R=R)


def _pk_text(table, row):
    cols = dual.PK.get(table)
    return (chr(31)).join(str(row[c]) for c in cols) if cols else None


def collect():
    """{table: [row dicts]} of everything this clean slate would remove on this Mac (read only)."""
    out = {}
    for t, where in PLAN:
        try:
            rows = db.q("SELECT * FROM %s WHERE %s" % (t, _sql(where)), {"card": SPEC["card_name"], "since": SPEC["drive_rows_since"]} if ":" in where else ())
        except Exception as e:
            log.warning("clean slate: %s skipped (%s)", t, e)
            continue
        if rows:
            out[t] = rows
    return out


def _busy(hub):
    if hub is not None and getattr(hub, "running", None):
        return True
    return bool(db.one("SELECT 1 FROM job WHERE state='running' AND id IN (%s)" % ",".join(str(int(j)) for j in SPEC["jobs"])))


def run(hub=None, force=False):
    """-> {"removed": {table: n}, "skipped": reason|None}. Idempotent; the flag is set only when everything went through."""
    if db.get_setting(FLAG, None) and not force:
        return {"removed": {}, "skipped": "already done"}
    if _busy(hub):
        return {"removed": {}, "skipped": "a copy is running: nothing is removed while one runs (the next start tries again)"}
    # FIRST: from now on the sync refuses any peer row that belongs to these ids. Role rows of the six drives are refused only while OLDER than this moment (the answers he gives from
    # now on must replicate); projects and jobs are refused for good (their ids are never reused).
    db.set_setting("forget_spec", {"projects": SPEC["projects"], "jobs": SPEC["jobs"], "roles": SPEC["role_uuids"], "before": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + ".000Z"})
    plan = collect()
    state_dir = os.path.dirname(config.db_path())
    stamp = time.strftime("%Y%m%d-%H%M%S")
    removed = {}
    if plan:
        try:
            restore = os.path.join(state_dir, "pre-clean-slate-code-%s.db" % stamp)
            dual.backup_to(restore)                               # a consistent copy of the whole database first (VACUUM INTO)
            audit.log("clean_slate_restore_point", path=restore)
        except Exception:
            log.exception("clean slate: restore point failed; nothing was removed")
            return {"removed": {}, "skipped": "the restore point could not be taken"}
        out_json = os.path.join(state_dir, "clean-slate-20261110-removed-%s.json" % stamp)
        with open(out_json, "w") as f:
            json.dump(plan, f, default=str, indent=1)             # every removed row in full: this is the restore file
        c = db.conn()
        with db._wlock, dual.applying():
            c.execute("BEGIN IMMEDIATE")
            try:
                have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('node_chg','row_hist')")}
                for t, where in PLAN:
                    rows = plan.get(t) or []
                    if not rows:
                        continue
                    n = c.execute("DELETE FROM %s WHERE %s" % (t, _sql(where)), {"card": SPEC["card_name"], "since": SPEC["drive_rows_since"]} if ":" in where else ()).rowcount
                    removed[t] = n
                    for r in rows:
                        pk = _pk_text(t, r)
                        if pk is not None:
                            for side in have:
                                c.execute("DELETE FROM %s WHERE tbl=? AND pk=?" % side, (t, pk))
                c.execute("DELETE FROM setting WHERE key='active_project_id'")
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise
        for t, n in removed.items():
            audit.log("clean_slate_removed", table=t, n=n, pks=[_pk_text(t, r) or r.get("id") or r.get("job_id") for r in plan[t]][:60], restore_file=out_json)
    try:
        from . import choice, diskindex
        choice.refresh_registry()
        ix = diskindex.DiskIndex()
        r = ix.forget([SPEC["card_uuid"]])                       # the card's index entry: hidden by the index's own forget (restorable); nothing on any drive is touched
        audit.log("clean_slate_index", removed=[x["key"] for x in r.get("removed", [])], refused=r.get("refused"), missing=r.get("missing"))
    except Exception:
        log.exception("clean slate: the index entry could not be hidden (the next start tries again)")
        return {"removed": removed, "skipped": "index step failed"}
    db.set_setting(FLAG, db.now())
    audit.log("clean_slate_done", removed=removed)
    return {"removed": removed, "skipped": None}
