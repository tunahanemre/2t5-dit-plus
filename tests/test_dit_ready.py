"""First real offload, One file for the fixes of that pass; sandbox only, every drive and card is a disk image.

1. a card plugged with NO active project is not left in no state: it starts by itself once the project and the backup drive are set
2-6 are added below as they land.
"""
import time
import pytest
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import api, db, truth
from test_scenarios import reg, fin, dest


def _card_vol(w):
    return next((v for v in w.hub.vols.values() if v.get("kind") == "card"), None)


def test_card_plugged_before_the_project_starts_by_itself_when_project_and_drive_are_set(w):
    db.set_setting("card_start", "auto")
    n = card(w, "CAMA_A001"); mp = plug(w, n)
    v = wait_for(lambda: (_card_vol(w) or {}).get("waiting_project") and _card_vol(w), 40, what="card waiting for a project")
    assert db.q("SELECT id FROM job") == []
    assert any(a["kind"] == "no_project" for a in api.state(w.hub)["alerts"])
    new_project(w); reg(w, n)
    drive(w, "DRV_A", "A")
    w.hub.reconcile_jobs()                                       # what POST /api/project/active and /api/drive/assign do
    j = fin(w, ("done", "one_copy", "failed"))
    assert j["state"] == "one_copy" and dest(j["id"], "A")["state"] == "complete" and truth.is_copied(j["id"])
    assert not any(a["kind"] == "no_project" for a in api.state(w.hub)["alerts"]), "no_project clears once a project is active"


def test_card_in_no_state_with_a_cancelled_job_is_started_again(w):
    """The live case: the card's last job was cancelled ('no backup drive'), the start thread ended without flags, so state() said queued/Identifying for ever."""
    new_project(w)
    db.set_setting("card_start", "auto")
    n = card(w, "CAMA_A001"); reg(w, n)
    mp = plug(w, n)
    v = wait_for(lambda: (_card_vol(w) or {}).get("no_target") and _card_vol(w), 40, what="held for the lack of a drive")
    drive(w, "DRV_A", "A")
    for k in ("awaiting_copy", "no_target", "pending_project", "waiting_project"):
        v.pop(k, None)                                           # the limbo: nothing waits for anything, no job
    w.hub.LIMBO_S = 0
    st = [c for c in api.state(w.hub)["cards"] if c["type"] == "card"][0]
    assert st["state"] == "queued" and "Identifying" not in st["label"]
    w.hub.resume_waiting_cards()                                 # first pass marks the time (0 s dwell), second starts it
    w.hub.resume_waiting_cards()
    j = fin(w, ("done", "one_copy", "failed"))
    assert j["state"] == "one_copy" and truth.is_copied(j["id"])


def test_limbo_card_with_card_start_ask_is_handed_to_the_start_button(w):
    new_project(w)
    db.set_setting("card_start", "ask")
    n = card(w, "CAMA_A001"); reg(w, n)
    plug(w, n)
    v = wait_for(lambda: _card_vol(w), 40, what="card seen")
    time.sleep(2)
    v = _card_vol(w)             # the start path replaces the volume's dict while it settles: always work on the hub's live one, never on the first handle
    for k in ("awaiting_copy", "no_target", "pending_project", "waiting_project"):
        v.pop(k, None)
    w.hub.LIMBO_S = 0
    w.hub.resume_waiting_cards(); w.hub.resume_waiting_cards()
    assert _card_vol(w).get("awaiting_copy") and db.q("SELECT id FROM job") == []

