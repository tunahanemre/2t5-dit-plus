"""What 'copied' means, in ONE place (fix/no-target-no-copied, 2026-11-10).

The maintainer, with a screenshot: a card sat in "Copied cards" and showed "Copied, identity needs you", but it was never copied because no backup drive was selected.
A DIT app must NEVER show a card as copied when nothing was copied. A card is COPIED when at least one backup copy (A or B, never the Drive copy D) is complete AND
holds at least one VERIFIED file in the per-file ledger. Everything else shows its true state.
"""
from __future__ import annotations
from . import db

COPIED_SQL = ("EXISTS (SELECT 1 FROM job_dest d WHERE d.job_id={j}.id AND d.role IN ('A','B') AND d.state='complete' "
              "AND EXISTS (SELECT 1 FROM job_file_dest f WHERE f.job_id=d.job_id AND f.role=d.role AND f.state='verified'))")

LABELS = {"waiting": "Waiting: no backup drive", "queued": "Not started", "paused": "Paused", "blocked": "Blocked", "failed": "Failed", "cancelled": "Not started: no backup drive was selected",
          "running": "Copying", "done": "Copied and verified", "one_copy": "One verified copy only", "attention": "Needs attention", "mhl_error": "Copied, MHL needs a retry"}


def copied_sql(alias="j"):
    return COPIED_SQL.format(j=alias)


def is_copied(job_id):
    return bool(db.one("SELECT 1 FROM job j WHERE j.id=? AND " + copied_sql("j"), (int(job_id),)))


def state_label(state, copied, pct=None):
    """The one status line for a card in a list (Clips, the card tile, the drives list). A state that sounds finished is only used when a verified copy exists."""
    if state in ("done", "one_copy", "mhl_error", "attention") and not copied:
        return "Failed: no verified copy" if state != "attention" else LABELS["attention"]
    if state == "running":
        return "Copying" + (" %d%%" % round(pct * 100) if pct is not None else "")
    return LABELS.get(state, state or "Not started")
