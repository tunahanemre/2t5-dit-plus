"""SYNC+ camera against camera, what the page and the counts say (the concert exam, run 3): matched clips read as synced, a session sees only its own groups, a file list dropped on one
track is still several cameras, every clip that is not placed says why. Synthetic media only."""
import os
import pytest
from sp_rig import sp, add, sweep, R  # noqa: F401
import avsynth as S
from dit import db, multicam, synclanes
from test_syncplus_cam2cam import _clip, _groups, _room


def _lanes_clips(session):
    L = synclanes.lanes(session)
    return L, {c["name"]: c for t in L["tracks"]["video"] for c in t["clips"]}


def test_sync_counts_and_states_say_matched_even_when_every_camera_carries_a_wrong_timecode(sp):
    x = S.speech(200, R, 81)
    for cam, t0, d, seed, day in (("CARD_A", 0, 90, 1, 1), ("CARD_B", 50, 90, 2, 3), ("CARD_C", 110, 80, 3, 5)):
        seg = x[int(t0 * R):int((t0 + d) * R)]
        S.make_video(os.path.join(sp.media, cam, cam[-1] + "001C001.mov"), _room(seg, seed), R, 25, "%02d:00:00:00" % (10 + day), "2026-%02d-0%dT10:00:00Z" % (day, 1 + day % 8))   # clocks that agree with nothing
    add(sp, sp.media)
    sweep(sp.session)
    L, blk = _lanes_clips(sp.session)
    assert L["counts"]["synced"] == 3 and L["counts"]["video"] == 3, L["counts"]
    assert [blk[n]["state"] for n in sorted(blk)] == ["matched"] * 3
    st = {n: blk[n]["start_s"] for n in blk}
    assert abs(st["B001C001.mov"] - st["A001C001.mov"] - 50.0) <= 0.04 and abs(st["C001C001.mov"] - st["A001C001.mov"] - 110.0) <= 0.04     # by the sound, not by the clocks
    assert L["extent"]["end_s"] - L["extent"]["start_s"] < 400, L["extent"]                                                                   # one timeline, not days apart
    r = synclanes.sync_now(sp.session, "sp")                                                                                                # the Sync button says the same
    assert r["counts"]["synced"] == 3


def test_cameras_dropped_on_one_track_are_still_different_cameras(sp):
    x = S.speech(200, R, 91)
    _clip(sp, "CARD_A", "A001C001.mov", x, 0, 90, 1, 1)
    _clip(sp, "CARD_B", "B001C001.mov", x, 50, 90, 2, 3, gain=0.3)
    add(sp, sp.media)
    for r in db.q("SELECT job_id, rel FROM clip"):                                   # a file list dropped on one track: every clip carries the SAME placed angle
        db.update_meta(r["job_id"], r["rel"], lambda m: m.setdefault("user", {}).__setitem__("angle", {"v": "Camera 1"}))
    multicam._seen_fp.clear()
    sweep(sp.session)
    g = _groups(sp)
    assert g["A001C001.mov"][0] and g["A001C001.mov"][0] == g["B001C001.mov"][0], g


def test_a_session_sees_only_its_own_groups(sp):
    from dit import syncplus
    x = S.speech(200, R, 95)
    _clip(sp, "CARD_A", "A001C001.mov", x, 0, 90, 1, 1)
    _clip(sp, "CARD_B", "B001C001.mov", x, 50, 90, 2, 3, gain=0.3)
    add(sp, sp.media)
    sweep(sp.session)
    s1 = sp.session
    s2 = syncplus.new_session("second")["id"]
    sp.session = s2
    add(sp, sp.media)                                                               # the same footage in a second session
    sweep(s2)
    sp.session = s1
    j1 = {r["id"] for r in db.q("SELECT id FROM job WHERE project_id=?", (s1,))}
    j2 = {r["id"] for r in db.q("SELECT id FROM job WHERE project_id=?", (s2,))}
    assert j1 and j2 and not (j1 & j2)
    for sid, mine in ((s1, j1), (s2, j2)):
        eff = multicam.effective(sid)
        assert eff and all(k[0] in mine for k in eff), (sid, list(eff))
        groups, member_of, singles = multicam.index(sid)
        assert groups and all(m["vjob"] in mine for g in groups.values() for m in g["members"])
        listed = {m.split("|")[0] for g in synclanes.lanes(sid)["groups"] for m in g["members"]}
        assert listed and {int(j) for j in listed} <= mine


def test_every_clip_that_is_not_placed_says_why(sp):
    x = S.speech(200, R, 97)
    _clip(sp, "CARD_A", "A001C001.mov", x, 0, 90, 1, 1)
    _clip(sp, "CARD_B", "B001C001.mov", x, 50, 90, 2, 3, gain=0.3)
    _clip(sp, "CARD_C", "C001C001.mov", x, 10, 2.5, 3, 4)                           # 2.5 s: too short to compare
    _clip(sp, "CARD_D", "D001C001.mov", S.speech(60, R, 5), 0, 60, 4, 5)           # another show
    add(sp, sp.media)
    sweep(sp.session)
    L, blk = _lanes_clips(sp.session)
    for n in ("C001C001.mov", "D001C001.mov"):
        assert blk[n]["state"] != "matched" and blk[n]["reason"], (n, blk[n]["state"], blk[n]["reason"])
    assert "too short" in blk["C001C001.mov"]["reason"]
    p = multicam.groups_payload(sp.session)
    assert {os.path.basename(n["vrel"]) for n in p["not_placed"]} >= {"C001C001.mov", "D001C001.mov"} and all(n["reason"] for n in p["not_placed"])
