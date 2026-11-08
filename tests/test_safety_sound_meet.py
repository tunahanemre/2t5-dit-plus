"""Where card safety and sync sound meet: the cleared-to-format panel reads the sync status JSON (card-safety spec 14, sync-sound spec 8).
Contract: avsync.card_status(job_id) is exactly what GET /api/sync/card returns, plus advisory:true; the panel shows it as information only (no tick, no blocker, not in
basis_hash), counts explained clips as neither matched nor missing, and says 'Sync status not available' when it cannot be read. Synthetic media only."""
import os
import pytest
from helpers_lite import lite
import avsynth as S
from test_avsync import R, mic, sl, wav_card, cam_card
from dit import db, avsync, syncstatus, clearance, clipmeta


class Hub:
    here = True
    vols = {}
    running = {}

    def source_is_job_card(self, job, need_known=True):
        return False


def _take(lite):
    x = S.speech(70, R, 21)
    wj, wr = wav_card(lite, "SNDM", x)
    vj, vr = cam_card(lite, "CAMM", mic(sl(x, 12.36, 20), 3), "10:00:12:09")
    avsync.sweep()
    return vj, wj


def test_card_status_is_the_sync_card_json_and_advisory(lite):
    vj, wj = _take(lite)
    for j in (vj, wj):
        a, b = avsync.card_status(j), syncstatus.card(j)
        a.pop("updated"), b.pop("updated")
        assert a == {**b, "advisory": True}
    assert avsync.card_status(vj)["advisory"] is True
    with pytest.raises(KeyError):
        avsync.card_status(99999)


def test_the_panel_carries_the_sync_json_as_information_only(lite):
    vj, wj = _take(lite)
    p = clearance.panel(Hub(), vj)
    s = p["sync"]
    assert s["available"] is True and s["advisory"] is True
    assert s["video"]["clips"] == 1 and s["video"]["matched"] == 1
    assert s["summary"] == "1 of 1 clips matched to sound (information only)"
    assert not [b for b in p["blockers"] if "sync" in b["id"]]            # sync never blocks
    assert not [w for w in p["warnings"] if w["id"].startswith("sync") and w["level"] != "info"]          # and never asks for a tick
    ps = clearance.panel(Hub(), wj)["sync"]
    assert ps["sound"]["files"] == 1 and ps["summary"] == "1 of 1 sound files matched (information only)"


def test_sync_state_never_moves_the_sign_off_basis(lite):
    vj, wj = _take(lite)
    h1 = clearance.panel(Hub(), vj)["basis_hash"]
    db.run("DELETE FROM av_sync")                                          # the picture becomes 'not matched' in the sync status
    avsync.sweep()
    p = clearance.panel(Hub(), vj)
    assert p["basis_hash"] == h1
    assert [b for b in p["blockers"] if "sync" in b["id"]] == []


def test_a_sync_status_that_cannot_be_read_says_not_available(lite, monkeypatch):
    vj, wj = _take(lite)
    monkeypatch.setattr(syncstatus, "card", lambda j: (_ for _ in ()).throw(RuntimeError("boom")))
    s = clearance.panel(Hub(), vj)["sync"]
    assert s == {"advisory": True, "available": False, "summary": "Sync status not available"}


def test_the_summary_leaves_out_explained_clips_and_names_waiting_ones():
    s = {"video": {"clips": 10, "matched": 6, "waiting": 1, "candidates": 0, "not_placed": 0, "explained": {"mos": 2}},
         "sound": {"files": 5, "matched": 3, "waiting": 1, "explained": {"wild": 1}}}
    assert clearance._sync_summary(s) == "6 of 8 clips matched to sound; 1 still waiting; 1 not matched yet; 3 of 4 sound files matched; 1 waiting for the picture (information only)"
    assert clearance._sync_summary({"video": {"clips": 0}, "sound": {"files": 0}}) == "No sound sync to report for this card (information only)"
    assert clearance._sync_summary(None) == "Sync status not available"
