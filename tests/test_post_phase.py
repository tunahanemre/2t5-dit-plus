"""BC-1 / dp-03: in the production order (done_before_metadata=True) a card that reads 'Verified: safe to eject' can be ejected and a take-over is allowed
while thumbnails, clip lists and reports are still being made. The destination drives stay in use until the job ends.
BC-4: a click on a card that is really waiting always starts it. dp-04 / dp-05: the day hand-off."""
import os
import pytest
from test_b2_job_engine import _world, _settle, _job
from dit import db, clipmeta, door, repl, role, volumes, reports


def test_a_verified_card_can_be_ejected_and_a_takeover_allowed_while_reports_are_made(w, monkeypatch):
    _world(w, monkeypatch)
    db.set_setting("done_before_metadata", True)
    seen = {}
    monkeypatch.setattr(volumes, "eject", lambda m: (True, "stub"))      # never a real eject
    monkeypatch.setattr(role, "update", lambda **k: None)
    monkeypatch.setattr(role, "audit", lambda *a, **k: None)
    real = clipmeta.build
    def spy(job_id, root, tele=None):
        seen["state"] = _job(w)["state"]
        seen["running"] = w.jid in w.hub.running
        seen["copying"] = w.jid in w.hub.copying()
        try:
            door.eject_volume(w.hub, w.card)
            seen["eject"] = "allowed"
        except door.Denied as e:
            seen["eject"] = "DENIED: %s" % e
        try:
            repl.stepdown(9, "n", "u", w.hub)
            seen["stepdown"] = "allowed"
        except Exception as e:
            seen["stepdown"] = "REFUSED: %s" % e
        return real(job_id, root, tele)
    monkeypatch.setattr(clipmeta, "build", spy)
    w.hub.schedule(w.jid); _settle(w)
    assert seen["state"] == "done" and seen["running"] and not seen["copying"], seen
    assert seen["eject"] == "allowed", seen
    assert seen["stepdown"] == "allowed", seen
    assert not w.hub.post_phase                                          # cleared when the job ends


def test_a_job_still_copying_still_blocks_eject_and_takeover(w, monkeypatch):
    _world(w, monkeypatch)
    w.hub.running[w.jid] = {"progress": None, "stop": None, "roles": []}
    assert w.jid in w.hub.copying()
    with pytest.raises(door.Denied):
        door.eject_volume(w.hub, w.card)
    monkeypatch.setattr(role, "get", lambda: {"role": "primary", "epoch": 1})
    with pytest.raises(repl.Refused):
        repl.stepdown(9, "n", "u", w.hub)
    w.hub.running.clear()


def test_the_day_report_does_not_tick_mhl_when_there_is_none(w, monkeypatch):
    _world(w, monkeypatch)
    w.hub.schedule(w.jid); _settle(w)
    db.run("UPDATE job_dest SET mhl_ok=0 WHERE job_id=?", (w.jid,))
    j = db.q("SELECT * FROM job WHERE id=?", (w.jid,))
    assert reports._mhl_on_both(j) is False
