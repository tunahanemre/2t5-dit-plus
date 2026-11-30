"""Which track a clip lives on: a track is tied to a DEVICE (follow-up).
A clip goes to the track bound to its device; a track binds to a device when the first clips are placed on it (by hand, or made from a dropped folder), or by being named exactly like the
device's label ("A cam"); a clip whose device has no track goes to the first track of its kind. Real server code and demo footage (tests/avsynth.py), no fakes."""
import os
import numpy as np
import pytest
import avsynth as S
from sp_rig import sp, add, make_set, sweep, R, mic  # noqa: F401
from dit import syncplus, synclanes, avsync, names


@pytest.fixture
def spf(sp, monkeypatch):
    monkeypatch.setenv("DIT_SYNC_TRACKS", "fixed")
    sp.session = syncplus.new_session("Devices")["id"]
    return sp


def six_cams(sp_, root=""):
    """A001C001-C003 on card A, B001C001-C003 on card B, speech each, and two recorders."""
    x = S.speech(60, R, 1)
    for card, letter, tc0 in (("CARD_A", "A", 12), ("CARD_B", "B", 15)):
        for n in (1, 2, 3):
            off = (n - 1) * 8
            S.make_video(os.path.join(sp_.media, root, card, "%s001C00%d.mov" % (letter, n)), mic(x[R * off:R * (off + 6)], 5 + n), R, 25, "10:00:%02d:00" % (tc0 + off), "2026-11-07T10:00:%02dZ" % (tc0 + off))
    for i, serial in enumerate(("SN100", "SN200")):
        data = np.stack([x] + [mic(x, 10 + i, 0.3)] * 3, axis=1)
        S.write_wav(os.path.join(sp_.media, root, "SOUND", "S00%d.WAV" % (i + 1)), data, R, 24, tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Sound Devices 833", originator_ref="USSDV" + serial,
                    ixml={"SCENE": "5", "TAPE": "R%d" % (i + 1), "NOTE": "boom", "USER": {"SERIAL": serial}, "TIMECODE_RATE": "25/1"}, tracks=["Boom", "Lav1", "Lav2", "Mix"], date="2026-11-07", time="10:00:00")


def allfiles(sp_):
    """Every demo file by path (files, not folders: a dropped folder would make a track named after it)."""
    return [os.path.join(dp, n) for dp, _d, fn in os.walk(sp_.media) for n in sorted(fn) if n.lower().endswith((".mov", ".wav"))]


def add_each_camera_alone(sp_):
    """One drop per camera (and one for the sound): a list that holds several cameras gets a track each (tests/test_syncplus_cam2cam_tracks.py); these tests are about clips that have NO track of their own."""
    files = allfiles(sp_)
    for card in ("CARD_A", "CARD_B", "SOUND"):
        part = [f for f in files if "/%s/" % card in f]
        if part:
            add(sp_, part)


def where(sp_):
    out = {}
    for t in synclanes.lanes(sp_.session)["tracks"]["video"]:
        for b in t["clips"]:
            out[b["name"]] = t["name"]
    return out


def labels(sp_):
    return {c["name"]: names.camera_label(c["m"], c.get("card")) for c in avsync.load_clips(sp_.session) if c["kind"] == "video"}


def test_the_engine_tracks_tie_to_the_clips_device_label(spf):
    six_cams(spf)
    add_each_camera_alone(spf)
    sweep(spf.session)
    lab = labels(spf)
    a, b = {lab[n] for n in lab if n.startswith("A001")}, {lab[n] for n in lab if n.startswith("B001")}
    assert len(a) == 1 and len(b) == 1 and a != b, lab                                    # the device label is one per camera, and differs between the cameras
    la, lb = a.pop(), b.pop()
    for t in (la, lb):
        synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": t}, "sp")
    for reorder in (True, False):
        synclanes.track_action(spf.session, {"action": "sync_option", "option": "sync_reorders", "kind": "video", "value": reorder}, "sp")
        synclanes.track_action(spf.session, {"action": "sync"}, "sp")
        w = where(spf)
        assert {w[n] for n in w if n.startswith("A001")} == {la} and {w[n] for n in w if n.startswith("B001")} == {lb}, (reorder, w)


def test_only_camera_1_exists_all_cameras_go_there(spf):
    six_cams(spf)
    add_each_camera_alone(spf)
    sweep(spf.session)
    synclanes.track_action(spf.session, {"action": "sync"}, "sp")
    w = where(spf)
    assert set(w.values()) == {"Camera 1"} and len(w) == 6, w


def test_a_track_binds_to_the_device_of_the_first_clips_placed_on_it(spf):
    six_cams(spf)
    add_each_camera_alone(spf)
    sweep(spf.session)
    ids = {c["name"]: {"job_id": c["job_id"], "rel": c["rel"]} for c in avsync.load_clips(spf.session) if c["kind"] == "video"}
    r = synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "Wide"}, "sp")
    wide = r["track"]["id"]
    synclanes.track_action(spf.session, {"action": "assign", "clips": [ids["A001C001.mov"]], "track": wide}, "sp")       # first clip: the track now belongs to camera A
    r2 = synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "Tele"}, "sp")
    synclanes.track_action(spf.session, {"action": "assign", "clips": [ids["B001C001.mov"]], "track": r2["track"]["id"]}, "sp")
    synclanes.track_action(spf.session, {"action": "sync"}, "sp")
    w = where(spf)
    assert {w[n] for n in w if n.startswith("A001")} == {"Wide"} and {w[n] for n in w if n.startswith("B001")} == {"Tele"}, w          # the other A / B clips follow their camera
    synclanes.track_action(spf.session, {"action": "rename", "track": wide, "name": "Wide cam"}, "sp")                # a rename keeps the tie
    assert {where(spf)[n] for n in where(spf) if n.startswith("A001")} == {"Wide cam"}


def test_a_track_made_from_a_dropped_folder_binds_to_that_folders_camera(spf):
    six_cams(spf)
    add(spf, [os.path.join(spf.media, "CARD_A")])                                          # the folder makes a track "CARD_A"; its clips are on it
    add(spf, [os.path.join(spf.media, "CARD_B")])
    sweep(spf.session)
    for reorder in (True, False):
        synclanes.track_action(spf.session, {"action": "sync_option", "option": "sync_reorders", "kind": "video", "value": reorder}, "sp")
        synclanes.track_action(spf.session, {"action": "sync"}, "sp")
        w = where(spf)
        assert {w[n] for n in w if n.startswith("A001")} == {"CARD_A"} and {w[n] for n in w if n.startswith("B001")} == {"CARD_B"}, w


def test_a_clip_added_later_from_that_camera_joins_its_track(spf):
    six_cams(spf)
    add(spf, [os.path.join(spf.media, "CARD_A")])
    add(spf, [os.path.join(spf.media, "CARD_B")])
    x = S.speech(10, R, 3)
    S.make_video(os.path.join(spf.media, "CARD_A", "A001C004.mov"), mic(x[:R * 4], 31), R, 25, "10:01:00:00", "2026-11-07T10:01:00Z")
    add(spf, [os.path.join(spf.media, "CARD_A", "A001C004.mov")])                         # a single file, no track named: it follows its camera
    sweep(spf.session)
    assert where(spf)["A001C004.mov"] == "CARD_A", where(spf)


def tracks_of(sp_, kind):
    return [(t["name"], sorted(b["name"] for b in t["clips"])) for t in synclanes.lanes(sp_.session)["tracks"][kind]]


def test_a_folder_of_two_cameras_and_two_recorders_makes_one_track_per_device(spf):
    six_cams(spf, "DAY1")
    add(spf, [os.path.join(spf.media, "DAY1")])
    v, s = dict(tracks_of(spf, "video")), dict(tracks_of(spf, "sound"))
    assert [t for t, _ in tracks_of(spf, "video")] == ["DAY1 A cam", "DAY1 B cam"], tracks_of(spf, "video")           # the first camera took over the empty default track
    assert v["DAY1 A cam"] == ["A001C001.mov", "A001C002.mov", "A001C003.mov"] and v["DAY1 B cam"] == ["B001C001.mov", "B001C002.mov", "B001C003.mov"]    # cameras never share a track from a drop
    assert [t for t, _ in tracks_of(spf, "sound")] == ["DAY1 Rec 1", "DAY1 Rec 2"] and s["DAY1 Rec 1"] and s["DAY1 Rec 2"] and not (set(s["DAY1 Rec 1"]) & set(s["DAY1 Rec 2"])), s
    assert synclanes.undo_state(spf.session)["undo_label"] == "add files"
    synclanes.undo(spf.session)                                                                           # ONE undo step takes all the tracks and the placements away
    assert [t for t, _ in tracks_of(spf, "video")] == ["Camera 1"] and [t for t, _ in tracks_of(spf, "sound")] == ["Sound 1"]


def test_each_of_those_tracks_keeps_its_camera_through_sync(spf):
    six_cams(spf, "DAY1")
    add(spf, [os.path.join(spf.media, "DAY1")])
    sweep(spf.session)
    for reorder in (True, False):
        synclanes.track_action(spf.session, {"action": "sync_option", "option": "sync_reorders", "kind": "video", "value": reorder}, "sp")
        synclanes.track_action(spf.session, {"action": "sync"}, "sp")
        w = where(spf)
        assert {w[n] for n in w if n.startswith("A001")} == {"DAY1 A cam"} and {w[n] for n in w if n.startswith("B001")} == {"DAY1 B cam"}, w


def test_a_sound_folder_of_two_recorders_shows_two_distinct_track_names(spf):
    six_cams(spf)
    add(spf, [os.path.join(spf.media, "SOUND")])                                                   # the folder itself: two recorders in it
    snd = [(t["label"], t["name"], sorted(b["name"] for b in t["clips"])) for t in synclanes.lanes(spf.session)["tracks"]["sound"]]
    assert snd == [("SOUND Rec 1", "SOUND Rec 1", ["S001.WAV"]), ("SOUND Rec 2", "SOUND Rec 2", ["S002.WAV"])], snd      # the NAME the page shows, not only the label
    synclanes.track_action(spf.session, {"action": "rename", "track": "sound|SOUND Rec 2", "name": "Lavs"}, "sp")
    assert [t["name"] for t in synclanes.lanes(spf.session)["tracks"]["sound"]] == ["SOUND Rec 1", "Lavs"]           # a rename still wins


def flags(sp_, kind="video"):
    return {b["name"]: b["placed_by_hand"] for t in synclanes.lanes(sp_.session)["tracks"][kind] for b in t["clips"]}


def test_adding_a_folder_binds_the_track_but_is_not_a_hand_placement(spf):
    six_cams(spf)
    add(spf, [os.path.join(spf.media, "CARD_A")])                                           # the folder makes track CARD_A and the clips sit on it
    add(spf, [os.path.join(spf.media, "SOUND")])
    assert flags(spf) == {"A001C001.mov": False, "A001C002.mov": False, "A001C003.mov": False}, flags(spf)        # no lock, no "Placed by hand"
    assert set(flags(spf, "sound").values()) == {False}
    lanes = synclanes.lanes(spf.session)
    assert all(t["locked_n"] == 0 for t in lanes["tracks"]["video"] + lanes["tracks"]["sound"])
    x = S.speech(10, R, 3)
    S.make_video(os.path.join(spf.media, "CARD_A", "A001C004.mov"), mic(x[:R * 4], 31), R, 25, "10:01:00:00", "2026-11-07T10:01:00Z")
    add(spf, [os.path.join(spf.media, "CARD_A", "A001C004.mov")])                           # the binding still works: a single file from that camera joins the track
    assert where(spf)["A001C004.mov"] == "CARD_A" and flags(spf)["A001C004.mov"] is False


def test_dropping_a_folder_on_a_track_is_not_a_hand_placement_either(spf):
    six_cams(spf)
    add(spf, [os.path.join(spf.media, "CARD_B")], "video|Camera 1")
    assert set(flags(spf).values()) == {False}


def test_a_real_drag_still_locks_and_release_unlocks(spf):
    six_cams(spf)
    add(spf, [os.path.join(spf.media, "CARD_A")])
    a1 = next(c for c in avsync.load_clips(spf.session) if c["name"] == "A001C001.mov")
    synclanes.track_action(spf.session, {"action": "assign", "clips": [{"job_id": a1["job_id"], "rel": a1["rel"]}], "track": "video|CARD_A"}, "sp")        # a drag / Move to
    f = flags(spf)
    assert f["A001C001.mov"] is True and f["A001C002.mov"] is False
    synclanes.track_action(spf.session, {"action": "release", "clips": [{"job_id": a1["job_id"], "rel": a1["rel"]}]}, "sp")
    assert flags(spf)["A001C001.mov"] is False
    synclanes.undo(spf.session)                                                              # Undo puts the lock back exactly
    assert flags(spf)["A001C001.mov"] is True


def test_a_clip_dragged_off_a_folder_track_becomes_a_real_lock(spf):
    six_cams(spf)
    add(spf, [os.path.join(spf.media, "CARD_A")])
    synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "Other"}, "sp")
    a2 = next(c for c in avsync.load_clips(spf.session) if c["name"] == "A001C002.mov")
    synclanes.track_action(spf.session, {"action": "assign", "clips": [{"job_id": a2["job_id"], "rel": a2["rel"]}], "track": "video|Other"}, "sp")
    assert flags(spf)["A001C002.mov"] is True and where(spf)["A001C002.mov"] == "Other"


def test_a_single_camera_folder_keeps_the_plain_folder_name(spf):
    six_cams(spf)
    add(spf, [os.path.join(spf.media, "CARD_A")])
    assert [t for t, _ in tracks_of(spf, "video")] == ["CARD_A"]                                     # it took over the empty default track


def test_a_two_camera_folder_dropped_on_a_track_makes_tracks_under_it_and_leaves_that_track_alone(spf):
    six_cams(spf, "DAY1")
    synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "Second"}, "sp")
    add(spf, [os.path.join(spf.media, "DAY1")], "video|Camera 1")
    assert [t for t, _ in tracks_of(spf, "video")] == ["DAY1 A cam", "DAY1 B cam", "Second"], tracks_of(spf, "video")
    assert "Camera 1" not in dict(tracks_of(spf, "video"))                                                # the empty default track became the first camera's track and it was not renamed


def test_the_pages_device_list_sets_the_order_and_names_of_the_camera_tracks(spf):
    six_cams(spf, "DAY1")
    synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "Second"}, "sp")
    add(spf, [os.path.join(spf.media, "DAY1")], "auto", after_track="video|Camera 1", devices=["B cam", "A cam"])
    assert [t for t, _ in tracks_of(spf, "video")] == ["DAY1 B cam", "DAY1 A cam", "Second"], tracks_of(spf, "video")        # the page's order, under after_track
    v = dict(tracks_of(spf, "video"))
    assert v["DAY1 B cam"] == ["B001C001.mov", "B001C002.mov", "B001C003.mov"] and v["DAY1 A cam"] == ["A001C001.mov", "A001C002.mov", "A001C003.mov"]
    synclanes.undo(spf.session)                                                                           # ONE undo step
    assert [t for t, _ in tracks_of(spf, "video")] == ["Camera 1", "Second"] and [t for t, _ in tracks_of(spf, "sound")] == ["Sound 1"]


def test_a_device_name_the_page_guessed_differently_still_pairs_in_order(spf):
    six_cams(spf, "DAY1")
    add(spf, [os.path.join(spf.media, "DAY1")], "auto", devices=["Cam X", "Cam Y", "Cam Z"])         # three names for two real cameras: the first two pair in order, the spare makes no track
    got = [t for t, _ in tracks_of(spf, "video")]
    assert got == ["DAY1 Cam X", "DAY1 Cam Y"], got
    assert sum(len(c) for t, c in tracks_of(spf, "video")) == 6


def test_a_bad_device_list_is_ignored(spf):
    six_cams(spf, "DAY1")
    add(spf, [os.path.join(spf.media, "DAY1")], "auto", devices="nope")
    assert [t for t, _ in tracks_of(spf, "video")] == ["DAY1 A cam", "DAY1 B cam"]


def test_the_http_add_route_takes_devices(spf):
    from dit import syncroutes
    six_cams(spf, "DAY1")
    out = syncroutes._add({}, {"session": spf.session, "paths": [os.path.join(spf.media, "DAY1")], "target": "auto", "devices": ["B cam", "A cam"], "after_track": "video|Camera 1"}, None)
    b = out["batch"] if isinstance(out, dict) else None
    assert b
    for _ in range(300):
        st = syncplus.batch_doc(b)
        if st is None or st.get("finished") or st.get("state") == "done":
            break
        import time
        time.sleep(0.2)
    assert [t for t, _ in tracks_of(spf, "video")] == ["DAY1 B cam", "DAY1 A cam"], tracks_of(spf, "video")


def test_two_camera_folder_at_a_chosen_position(spf):
    six_cams(spf, "DAY1")
    synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "Second"}, "sp")
    add(spf, [os.path.join(spf.media, "DAY1")], "auto", after_track="video|Camera 1")
    assert [t for t, _ in tracks_of(spf, "video")] == ["DAY1 A cam", "DAY1 B cam", "Second"]


def test_a_soft_lane_does_not_hide_the_recorder_unit():
    """A sound file a folder add put on a track (soft lane) still names its recorder by make + model + serial, so a channel rename can apply to the whole recorder; a lane placed by hand is the person's lane."""
    m = {"sound": {"recorder": {"make": "Sound Devices", "model": "833", "serial": "SN100"}}, "user": {"lane": {"v": "Sound 1"}, "soft": {"v": "1"}}}
    assert avsync.recorder_key({"m": m, "job_id": 1}) == "Sound Devices|833|SN100"
    m["user"]["soft"] = {"v": ""}
    assert avsync.recorder_key({"m": m, "job_id": 1}) == "user:Sound 1"
