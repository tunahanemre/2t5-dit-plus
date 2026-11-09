"""Display filter: jobs (and proxy / dailies jobs) of a soft-deleted project do not show on the Offload page, in the day counter, in alerts or in the queue.

A DISPLAY filter only (post-deploy 2026-11-09): no row is deleted or changed, so replication is unaffected, and restoring the project brings every job back.
A job with NO project row, or a live project, is never hidden here. Same rule as projects.is_deleted / dual.LIVE: deleted_at set and not restored after it.

project.deleted_at / restored_at exist only on a database the dual-active migration has run on (dit/dual.py); on a plain database nothing can be soft-deleted, so every
fragment below then says "nothing is hidden" and no query touches a missing column.
"""
from __future__ import annotations
from . import db

def has_stamps():
    """True when project has the deleted_at / restored_at columns. Asked every time (one tiny PRAGMA): a database can be swapped or migrated while the server runs."""
    try:
        cols = {r["name"] for r in db.q("PRAGMA table_info(project)")}
    except Exception:
        return False
    return {"deleted_at", "restored_at"} <= cols


DELETED = "(%(a)s.deleted_at IS NOT NULL AND (%(a)s.restored_at IS NULL OR %(a)s.restored_at < %(a)s.deleted_at))"


def project_deleted_sql(alias):
    return DELETED % {"a": alias}


def live_job_sql(job_alias="j"):
    """WHERE fragment: the job's project is not a soft-deleted one (a missing project counts as visible)."""
    if not has_stamps():
        return "1=1"
    return "NOT EXISTS (SELECT 1 FROM project dp WHERE dp.id=%s.project_id AND %s)" % (job_alias, project_deleted_sql("dp"))


def live_alert_sql(alert_alias="alert"):
    """WHERE fragment for the alert table: not tied (by project_id, or through its job) to a soft-deleted project."""
    if not has_stamps():
        return "1=1"
    a = alert_alias
    return ("NOT EXISTS (SELECT 1 FROM project dp WHERE %s AND (dp.id=%s.project_id OR dp.id=(SELECT jj.project_id FROM job jj WHERE jj.id=%s.job_id)))"
            % (project_deleted_sql("dp"), a, a))


def hidden_pjob_sql(pjob_alias="pjob"):
    """WHERE fragment that is TRUE for a proxy/dailies job to hide: it has clips of deleted-project jobs and no clip of a visible (or unknown) job."""
    if not has_stamps():
        return "0"
    p = pjob_alias
    return ("(EXISTS (SELECT 1 FROM pjob_clip x JOIN job xj ON xj.id=x.job_id JOIN project xp ON xp.id=xj.project_id WHERE x.pjob=%s.id AND %s)"
            " AND NOT EXISTS (SELECT 1 FROM pjob_clip y LEFT JOIN job yj ON yj.id=y.job_id WHERE y.pjob=%s.id AND (yj.id IS NULL OR %s)))"
            % (p, project_deleted_sql("xp"), p, live_job_sql("yj")))
