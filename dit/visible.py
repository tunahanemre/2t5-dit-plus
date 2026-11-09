"""Display filter: SETTLED jobs (and proxy / dailies jobs, and their alerts) of a soft-deleted project do not show on the Offload page, in the day counter, in alerts or in the queue.

A DISPLAY filter only (post-deploy 2026-11-09): no row is deleted or changed, so replication is unaffected, and restoring the project brings every row back.
A row with NO project, or a live project, is never hidden here. Same rule as projects.is_deleted / dual.LIVE: deleted_at set and not restored after it.

SETTLED (the one predicate, reviews sec-1 / dp-1: a project deleted by mistake, here or on the other Mac, must never hide something that is still outstanding):
  * a job is settled when it is done, every copy A/B (job_dest) is complete, every job_file_dest row is verified (or skipped), and it has no ACTIVE bad/warn alert of its own;
    or when it is CANCELLED with no file copied (no job_file_dest row beyond pending/skipped) and no ACTIVE bad/warn alert of its own (its missing copies are then irrelevant).
    Clearance does NOT decide it (a card that was never cleared to format is a finished offload; the clearance row is its own record).
  * a proxy / dailies job (pjob) is settled when it is done, cancelled or failed.
  * an alert is settled when it is not a bad/warn one (info / ok), or is resolved, or its job is settled; a gap alert (kind gaps_open) is never settled by this.
ONLY settled rows of deleted projects are hidden. A running, queued, paused, blocked, waiting, attention, one_copy, failed or mhl_error job and every bad/warn alert stay visible, tagged
`project_deleted: true`, so the page can say where they come from.

TELEGRAM AND THE DOOR ARE NOT FILTERED: Telegram is the safety channel (a bad alert of a deleted project that is queued still goes out), and the door's alerts read lists every active alert
(its jobs / job reads only carry the project_deleted tag). Only `new_drive` rows of a silent system volume are dropped (api.hide_silent_new_drive).

project.deleted_at / restored_at exist only on a database the dual-active migration has run on (dit/dual.py); on a plain database nothing can be soft-deleted, so every fragment below then says
"nothing is hidden, nothing is tagged" and no query touches a missing column.
"""
from __future__ import annotations
import logging, os
from . import config, db

log = logging.getLogger("dit.visible")
_LAST = {}            # db file identity (path, st_dev, st_ino) -> last known-good answer of has_stamps
_LAST_ANY = [None]    # the last known-good answer whatever the file
_WARNED = set()


def _ident():
    p = config.db_path()
    try:
        st = os.stat(p)
        return (p, st.st_dev, st.st_ino)
    except OSError:
        return (p, None, None)


def has_stamps():
    """True when project has the deleted_at / restored_at columns. Asked every call (one tiny PRAGMA): repl.py can rebuild a plain database, so True is never cached for good. A
    FAILED check (a transient 'database is locked') logs once per file and returns the last known-good answer for this file, else the last known-good answer of any file; False only
    when no check has ever succeeded."""
    ident = _ident()
    try:
        cols = {r["name"] for r in db.q("PRAGMA table_info(project)")}
    except Exception as e:
        if ident not in _WARNED:
            _WARNED.add(ident)
            log.warning("deleted-project filter: could not read the project columns (%s); using the last known answer", e)
        if ident in _LAST:
            return _LAST[ident]
        return bool(_LAST_ANY[0])
    ok = {"deleted_at", "restored_at"} <= cols
    _LAST[ident] = ok
    _LAST_ANY[0] = ok
    return ok


def reset():
    _LAST.clear(); _LAST_ANY[0] = None; _WARNED.clear()


DELETED = "(%(a)s.deleted_at IS NOT NULL AND (%(a)s.restored_at IS NULL OR %(a)s.restored_at < %(a)s.deleted_at))"


def project_deleted_sql(alias):
    return DELETED % {"a": alias}


# ---- jobs ------------------------------------------------------------------------------------------------------------------------------
def settled_job_sql(j="j"):
    bad_alert = " AND NOT EXISTS (SELECT 1 FROM alert sa WHERE sa.job_id=%(j)s.id AND sa.active=1 AND sa.level IN ('bad','warn'))"
    done = ("(%(j)s.state='done'"
            " AND NOT EXISTS (SELECT 1 FROM job_dest sd WHERE sd.job_id=%(j)s.id AND sd.role IN ('A','B') AND sd.state!='complete')"
            " AND NOT EXISTS (SELECT 1 FROM job_file_dest sf WHERE sf.job_id=%(j)s.id AND sf.state NOT IN ('verified','skipped'))" + bad_alert + ")")
    # a CANCELLED offload settles when NO file was copied: no file row in any state but pending/skipped (so none copied, verified or bad); its missing copies are then irrelevant
    cancelled = ("(%(j)s.state='cancelled'"
                 " AND NOT EXISTS (SELECT 1 FROM job_file_dest cf WHERE cf.job_id=%(j)s.id AND cf.state NOT IN ('pending','skipped'))" + bad_alert + ")")
    return ("(" + done + " OR " + cancelled + ")") % {"j": j}


def job_project_deleted_sql(j="j"):
    """TRUE when the job belongs to a soft-deleted project."""
    if not has_stamps():
        return "0"
    return "EXISTS (SELECT 1 FROM project dp WHERE dp.id=%s.project_id AND %s)" % (j, project_deleted_sql("dp"))


def live_job_sql(j="j"):
    """WHERE fragment: keep the job. Hidden only when its project is deleted AND the job is settled."""
    if not has_stamps():
        return "1=1"
    return "NOT (%s AND %s)" % (job_project_deleted_sql(j), settled_job_sql(j))


def hidden_job_sql(j="j"):
    if not has_stamps():
        return "0"
    return "(%s AND %s)" % (job_project_deleted_sql(j), settled_job_sql(j))


def deleted_project_ids():
    """Ids of the soft-deleted projects (for tagging rows that stay visible). Empty on a plain database."""
    if not has_stamps():
        return set()
    return {r["id"] for r in db.q("SELECT id FROM project dp WHERE %s" % project_deleted_sql("dp"))}


def tag_jobs(rows, key="project_id"):
    """Adds project_deleted (bool) to each dict row, from its project id."""
    dead = deleted_project_ids()
    for r in rows:
        r["project_deleted"] = r.get(key) in dead
    return rows


# ---- alerts ----------------------------------------------------------------------------------------------------------------------------
def alert_project_deleted_sql(a="alert"):
    if not has_stamps():
        return "0"
    return ("EXISTS (SELECT 1 FROM project dp WHERE %s AND (dp.id=%s.project_id OR dp.id=(SELECT jj.project_id FROM job jj WHERE jj.id=%s.job_id)))"
            % (project_deleted_sql("dp"), a, a))


def settled_alert_sql(a="alert"):
    return ("(%(a)s.kind!='gaps_open' AND (%(a)s.level NOT IN ('bad','warn') OR %(a)s.active=0"
            " OR (%(a)s.job_id IS NOT NULL AND EXISTS (SELECT 1 FROM job sj WHERE sj.id=%(a)s.job_id AND %(s)s))))") % {"a": a, "s": settled_job_sql("sj")}


def live_alert_sql(a="alert"):
    if not has_stamps():
        return "1=1"
    return "NOT (%s AND %s)" % (alert_project_deleted_sql(a), settled_alert_sql(a))


# ---- proxy / dailies jobs --------------------------------------------------------------------------------------------------------------
def pjob_project_deleted_sql(p="pjob"):
    """TRUE for a proxy/dailies job whose clips belong to deleted-project jobs and to no visible-project job."""
    if not has_stamps():
        return "0"
    return ("(EXISTS (SELECT 1 FROM pjob_clip x JOIN job xj ON xj.id=x.job_id JOIN project xp ON xp.id=xj.project_id WHERE x.pjob=%s.id AND %s)"
            " AND NOT EXISTS (SELECT 1 FROM pjob_clip y LEFT JOIN job yj ON yj.id=y.job_id WHERE y.pjob=%s.id AND (yj.id IS NULL OR NOT %s)))"
            % (p, project_deleted_sql("xp"), p, job_project_deleted_sql("yj")))


def hidden_pjob_sql(p="pjob"):
    """TRUE for a proxy/dailies job to hide: its project is deleted AND it is settled (done, cancelled or failed: proxies never decide the safety of the camera originals)."""
    if not has_stamps():
        return "0"
    return "(%s AND %s.state IN ('done','cancelled','failed'))" % (pjob_project_deleted_sql(p), p)


# ---- gaps (project level) ----------------------------------------------------------------------------------------------------------------
def project_settled(pid):
    """True when the project is deleted AND every job of it is settled: the only case in which gap alerts / the finished-job sweep skip it."""
    if not has_stamps():
        return False
    if not db.one("SELECT 1 FROM project dp WHERE dp.id=? AND %s" % project_deleted_sql("dp"), (pid,)):
        return False
    return not db.one("SELECT 1 FROM job j WHERE j.project_id=? AND NOT %s LIMIT 1" % settled_job_sql("j"), (pid,))
