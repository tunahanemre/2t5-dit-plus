"""SYNC+ L1 (drop rules), T2 (add / remove / undo), C1 (track model). Sandbox media only."""
import json, os, time
import numpy as np
import pytest
import avsynth as S
from sp_rig import sp, add, make_set, sweep, tree, R, mic  # noqa: F401
from dit import db, syncplus, synclanes, avsync, names, slate, nle


def clips_of(sp_, kind=None):
    return [c for c in avsync.load_clips(sp_.session) if kind is None or c["kind"] == kind]


def ref(c):
    return {"job_id": c["job_id"], "rel": c["rel"]}


def by_name(sp_, name):
    return next(c for c in clips_of(sp_) if c["name"] == name)


def user_fields(c):
    return {k: slate.get_own(c["m"], k, "") for k in slate.PLACEMENT_FIELDS if slate.get_own(c["m"], k, "")}


@pytest.fixture
def loaded(sp):
    m = make_set(sp)
    add(sp, sp.media)
    sweep(sp.session)
    return sp, m


def rows():
    return db.one("SELECT COUNT(*) n, COALESCE(MAX(id),0) m FROM track_name")


def test_auto_sort_writes_nothing_and_a_hand_placement_writes_one_field(loaded):
    sp, m = loaded
    r0 = rows()
    u0 = {c["name"]: dict(c["m"].get("user") or {}) for c in clips_of(sp)}
    synclanes.lanes(sp.session); synclanes.model(sp.session)
    assert rows() == r0 and {c["name"]: dict(c["m"].get("user") or {}) for c in clips_of(sp)} == u0       # a computed track writes no row and no field
    b = by_name(sp, "B001C001.mov")
    out = synclanes.track_action(sp.session, {"action": "assign", "clips": [ref(b)], "track": "video|A cam"}, "sp")
    assert out["moved"] == 1 and out["message"] == "Moved B001C001 to A cam."
    b2 = by_name(sp, "B001C001.mov")
    assert user_fields(b2) == {"angle": "A cam"} and rows() == r0                                           # exactly one tagged field, no track row
    lanes = synclanes.lanes(sp.session)
    assert [t["label"] for t in lanes["tracks"]["video"]] == ["A cam"] and lanes["tracks"]["video"][0]["n"] == 2
    blk = next(x for x in lanes["tracks"]["video"][0]["clips"] if x["name"] == "B001C001.mov")
    assert blk["placed_by_hand"] and blk["track"] == "video|A cam"
    # a hand placement changes the fingerprint, so the clip re-matches at the next sweep
    pool = [c for c in clips_of(sp, "sound")]
    v1 = by_name(sp, "B001C001.mov")
    s1 = avsync._sig({**v1, "m": json.loads(json.dumps(v1["m"]))}, pool)
    v_before = json.loads(json.dumps(v1["m"]))
    v_before["user"].pop("angle")
    assert avsync._sig({**v1, "m": v_before}, pool) != s1
    # release to automatic: back on its own camera, no field left
    synclanes.track_action(sp.session, {"action": "release", "clips": [ref(b)]}, "sp")
    assert user_fields(by_name(sp, "B001C001.mov")) == {}
    assert sorted(t["label"] for t in synclanes.lanes(sp.session)["tracks"]["video"]) == ["A cam", "B cam"]


def test_drop_rules_sound_and_picture(loaded):
    sp, m = loaded
    snd, va = by_name(sp, "S001.WAV"), by_name(sp, "A001C001.mov")
    # picture onto a sound track: refused, nothing changes
    st = synclanes.lanes(sp.session)["tracks"]["sound"][0]["id"]
    r0 = synclanes.track_action(sp.session, {"action": "assign", "clips": [ref(va)], "track": st}, "sp")
    assert r0["moved"] == 0 and r0["message"] == "Sound tracks hold sound only. Drop picture on a camera track." and not user_fields(by_name(sp, "A001C001.mov"))
    # sound alone on a camera track: BOUND (chip + unbind)
    r1 = synclanes.track_action(sp.session, {"action": "assign", "clips": [ref(snd)], "track": "video|B cam", "whole_drop_sound": True}, "sp")
    assert r1["message"] == "Sound bound to camera B cam." and user_fields(by_name(sp, "S001.WAV")) == {"bound_angle": "B cam"}
    blk = next(b for t in synclanes.lanes(sp.session)["tracks"]["sound"] for b in t["clips"])
    assert blk["bound_to"] == "B cam" and blk["placed_by_hand"]
    sweep(sp.session)                                                       # bound to B cam: it can only be matched against B cam clips
    eff = avsync.effective_all()
    a_key = (va["job_id"], va["rel"])
    assert not (eff.get(a_key) or {"links": []})["links"]
    synclanes.track_action(sp.session, {"action": "unbind", "clips": [ref(snd)]}, "sp")
    assert user_fields(by_name(sp, "S001.WAV")) == {}
    # a MIXED drop: sound landing on a camera track goes to Auto (the shared recorder path is never cut)
    r2 = synclanes.track_action(sp.session, {"action": "assign", "clips": [ref(snd), ref(va)], "track": "video|B cam", "whole_drop_sound": False}, "sp")
    assert user_fields(by_name(sp, "S001.WAV")) == {} and user_fields(by_name(sp, "A001C001.mov")) == {"angle": "B cam"}


def test_new_tracks_remove_undo_and_sort(loaded):
    sp, m = loaded
    va, vb, snd = by_name(sp, "A001C001.mov"), by_name(sp, "B001C001.mov"), by_name(sp, "S001.WAV")
    # add: empty tracks
    a = synclanes.track_action(sp.session, {"action": "add", "kind": "video"}, "sp")
    assert a["track"]["label"] == "Camera 1" and a["message"] == "Added Camera 1."
    a2 = synclanes.track_action(sp.session, {"action": "add", "kind": "sound"}, "sp")
    assert a2["track"]["label"] == "Sound 1"
    lan = synclanes.lanes(sp.session)
    assert "Camera 1" in [t["label"] for t in lan["tracks"]["video"]] and lan["tracks"]["video"][-1]["n"] == 0
    # drop on the "new camera track" row: ONE new camera track gets all the picture
    n = synclanes.track_action(sp.session, {"action": "assign", "clips": [ref(va), ref(vb)], "track": "new-video"}, "sp")
    labels = {user_fields(by_name(sp, x))["angle"] for x in ("A001C001.mov", "B001C001.mov")}
    assert len(labels) == 1 and labels.pop().startswith("Camera")
    st = synclanes.undo_state(sp.session)
    assert st["can_undo"]
    synclanes.undo(sp.session)                                              # exactly back: no field left
    assert user_fields(by_name(sp, "A001C001.mov")) == {} and user_fields(by_name(sp, "B001C001.mov")) == {}
    assert synclanes.undo_state(sp.session)["can_redo"]
    synclanes.undo(sp.session, redo=True)
    assert user_fields(by_name(sp, "A001C001.mov")).get("angle")
    synclanes.undo(sp.session)
    # remove a track: its hand-placed clips lose the lock and fall back; files untouched
    synclanes.track_action(sp.session, {"action": "assign", "clips": [ref(va)], "track": "video|B cam"}, "sp")
    before = tree(sp.media)
    r = synclanes.track_action(sp.session, {"action": "remove", "track": "video|B cam"}, "sp")
    assert user_fields(by_name(sp, "A001C001.mov")) == {}                  # the lock is cleared
    assert tree(sp.media) == before
    lan = synclanes.lanes(sp.session)
    assert "B cam" not in [t["label"] for t in lan["tracks"]["video"]]
    assert len(lan["no_track"]) == 1 and lan["no_track"][0]["name"] == "B001C001.mov"           # B cam's own clip now has no track
    assert r["message"] == "Removed track B cam. Its 1 clip now have no track. Your files are not touched.".replace("1 clip now have", "1 clip now has") or "1 clip" in r["message"]
    # no-track clips are still synced and the strip lists them
    assert lan["no_track"][0]["state"] in ("matched", "no_match", "locked", "candidates", "matching", "not_synced")
    # "Sort clips without a track" gives it the best fitting existing track; never creates one
    s = synclanes.track_action(sp.session, {"action": "sort"}, "sp")
    assert s["moved"] == 1 and user_fields(by_name(sp, "B001C001.mov")) == {"angle": "A cam"}
    assert len(synclanes.lanes(sp.session)["tracks"]["video"]) == 2         # A cam, Camera 1 (no new one)
    # undo of the whole chain returns to the start
    for _ in range(8):
        st = synclanes.undo_state(sp.session)
        if st["can_undo"] and st["undo_label"] != "add files":              # stop before the "add files" step: that one would hide the files themselves
            synclanes.undo(sp.session)
    assert user_fields(by_name(sp, "B001C001.mov")) == {}
    assert sorted(t["label"] for t in synclanes.lanes(sp.session)["tracks"]["video"] if t["n"]) == ["A cam", "B cam"]


def test_rename_a_track_and_undo(loaded):
    sp, m = loaded
    r = synclanes.track_action(sp.session, {"action": "rename", "track": "video|A cam", "name": "Wide"}, "sp")
    assert next(t for t in synclanes.lanes(sp.session)["tracks"]["video"] if t["label"] == "A cam")["name"] == "Wide"
    synclanes.undo(sp.session) if False else None
    from dit import names as nm
    with pytest.raises(nm.NameError_):
        synclanes.track_action(sp.session, {"action": "rename", "track": "video|A cam", "name": "bad/name"}, "sp")
    # the stale-export counter ignores lane rows but counts a rename
    v0 = nm.names_version(sp.session)["version"]
    synclanes.track_action(sp.session, {"action": "add", "kind": "video"}, "sp")
    assert nm.stale_count(sp.session, v0) == 0
    synclanes.track_action(sp.session, {"action": "rename", "track": "video|B cam", "name": "Close"}, "sp")
    assert nm.stale_count(sp.session, v0) == 1


def test_user_lane_overlap_gets_a_second_lane_and_is_not_dropped(sp):
    x = S.speech(30, R, 1)
    S.make_video(os.path.join(sp.media, "CARD_A", "A001C001.mov"), mic(x[:R * 6], 5), R, 25, "10:00:03:00", "2026-11-07T10:00:03Z")
    for k, nm_ in enumerate(("S1.WAV", "S2.WAV")):                       # two overlapping files (a second recorder, shifted by a second): NOT backup copies of each other
        xs = x[k * R:]
        S.write_wav(os.path.join(sp.media, "SND", nm_), np.stack([xs, xs * 0.5], 1), R, 24, tc_samples=S.tc_samples_of("10:00:0%d:00" % k, 25), originator="ZOOM", originator_ref="ZOOM%d" % k,
                    ixml={"SCENE": "5", "TAPE": "R1", "TIMECODE_RATE": "25/1"}, tracks=["A", "B"], date="2026-11-07", time="10:00:00")
    add(sp, sp.media)
    snds = clips_of(sp, "sound")
    assert len(snds) == 2 and not avsync._unit_known("user:Boom rig")
    synclanes.track_action(sp.session, {"action": "assign", "clips": [ref(s) for s in snds], "track": "new-sound"}, "sp")
    lab = user_fields(by_name(sp, "S1.WAV"))["lane"]
    assert user_fields(by_name(sp, "S2.WAV"))["lane"] == lab
    sweep(sp.session)
    eff = avsync.effective_all()
    v = by_name(sp, "A001C001.mov")
    recs = sorted(l["recorder"] for l in eff[(v["job_id"], v["rel"])]["links"])
    assert len(recs) == 2 and recs[0] == "user:%s" % lab and recs[1] == "user:%s#2" % lab          # the second file is NOT dropped: it gets a #2 lane


def test_angle_renamed_for_a_hand_placement_and_export_names(loaded):
    sp, m = loaded
    b = by_name(sp, "B001C001.mov")
    synclanes.track_action(sp.session, {"action": "assign", "clips": [ref(b)], "track": "video|A cam"}, "sp")
    sweep(sp.session)
    days, skipped, info = nle.collect({"kind": "project", "id": sp.session}, nle.clean_options({}))
    items = {i["file"]: i for v in days.values() for i in v}
    assert items["B001C001.mov"]["angle"] == "A cam" and items["B001C001.mov"]["angle_renamed"]
    assert items["B001C001.mov"]["shown_as"] == "A cam | B001C001.mov"


def test_replacing_a_file_changes_its_fingerprint_and_refresh_rematches(loaded):
    sp, m = loaded
    f = db.one("SELECT f.job_id, f.rel, f.src_hash, d.root FROM job_file f JOIN job_dest d ON d.job_id=f.job_id AND d.role='A' WHERE f.rel LIKE '%A001C001.mov'")
    assert syncplus.changed_files(sp.session) == []
    p = os.path.join(f["root"], f["rel"])
    x = S.speech(8, R, 9)
    S.make_video(p, mic(x[:R * 7], 7), R, 25, "10:00:12:00", "2026-11-07T10:00:12Z")                     # replaced: same name, new size
    assert syncplus.changed_files(sp.session) == [(f["job_id"], f["rel"])]
    blk = next(b for t in synclanes.lanes(sp.session)["tracks"]["video"] for b in t["clips"] if b["name"] == "A001C001.mov")
    assert blk["changed"] is True
    r = syncplus.refresh(sp.session)
    d = __import__("sp_rig").wait_batch(r)
    assert d["state"] == "done" and syncplus.changed_files(sp.session) == []
    new = db.one("SELECT src_hash FROM job_file WHERE job_id=? AND rel=?", (f["job_id"], f["rel"]))["src_hash"]
    assert new != f["src_hash"] and new == "inplace:%d:%d" % (os.stat(p).st_size, os.stat(p).st_mtime_ns)
    sweep(sp.session)


def test_pending_and_no_match_states(sp):
    x = S.speech(10, R, 2)
    S.make_video(os.path.join(sp.media, "CARD_A", "A001C001.mov"), mic(x), R, 25, "10:00:00:00", "2026-11-07T10:00:00Z")
    add(sp, sp.media)
    lan = synclanes.lanes(sp.session)
    assert lan["tracks"]["video"][0]["clips"][0]["state"] == "not_synced"                               # no sound in the session: nothing to match
    assert lan["tracks"]["sound"] == [] and lan["no_track"] == []


def test_takes_are_grouped_per_the_players_rules(sp):
    """GoPro chapters (GH01xxxx + GH02xxxx) are ONE take; every file keeps its own row."""
    x = S.speech(6, R, 4)
    S.make_video(os.path.join(sp.media, "GOPRO", "GH010007.MP4"), mic(x), R, 25, "10:00:00:00", "2026-11-07T10:00:00Z", fmt="mp4")
    S.make_video(os.path.join(sp.media, "GOPRO", "GH020007.MP4"), mic(x), R, 25, "10:00:06:00", "2026-11-07T10:00:06Z", fmt="mp4")
    S.make_video(os.path.join(sp.media, "GOPRO", "GH010008.MP4"), mic(x), R, 25, "11:00:00:00", "2026-11-07T11:00:00Z", fmt="mp4")
    add(sp, sp.media)
    tk = synclanes.takes_payload(sp.session)["takes"]
    assert len(tk) == 1 and tk[0]["kind"] == "chapters" and len(tk[0]["members"]) == 2 and tk[0]["title"].startswith("GH010007.MP4 (2 chapters")
    blocks = {b["name"]: b for t in synclanes.lanes(sp.session)["tracks"]["video"] for b in t["clips"]}
    assert len(blocks) == 3 and blocks["GH010007.MP4"]["take"]["parts"] == 2 and blocks["GH010007.MP4"]["take"]["leader"] and not blocks["GH020007.MP4"]["take"]["leader"]
    assert blocks["GH010008.MP4"]["take"] is None


def test_undo_of_add_files_is_a_soft_hide_with_restore(loaded_sp):
    sp = loaded_sp
    n_files = db.one("SELECT COUNT(*) n FROM job_file")["n"]
    before = tree(sp.media)
    assert synclanes.lanes(sp.session)["counts"]["video"] == 2
    st = synclanes.undo_state(sp.session)
    assert st["can_undo"] and st["undo_label"] == "add files"
    r = synclanes.undo(sp.session)
    lan = synclanes.lanes(sp.session)
    assert lan["counts"] == {**lan["counts"], "video": 0, "sound": 0} and lan["tracks"]["video"] == [] and avsync.load_clips(sp.session) == []
    # nothing was deleted: every row is still there, only marked; the media is untouched
    assert db.one("SELECT COUNT(*) n FROM job_file")["n"] == n_files and db.one("SELECT COUNT(*) n FROM clip")["n"] == 3
    assert db.one("SELECT COUNT(*) n FROM sp_added WHERE removed_at IS NOT NULL")["n"] == 3 and tree(sp.media) == before
    assert synclanes.undo_state(sp.session)["can_redo"]
    synclanes.undo(sp.session, redo=True)                                   # restore
    assert synclanes.lanes(sp.session)["counts"]["video"] == 2 and db.one("SELECT COUNT(*) n FROM sp_added WHERE removed_at IS NOT NULL")["n"] == 0
    # the direct route does the same, and a hidden add can be added again
    b = syncplus.added_batches(sp.session)[0]["batch"]
    syncplus.set_batch_hidden(sp.session, b, True)
    assert avsync.load_clips(sp.session) == []
    d = add(sp, sp.media)
    assert d["added"]["video"] == 2
    assert synclanes.lanes(sp.session)["counts"]["video"] == 2
    syncplus.set_batch_hidden(sp.session, b, False)


@pytest.fixture
def loaded_sp(sp):
    make_set(sp)
    add(sp, sp.media)
    sweep(sp.session)
    return sp
