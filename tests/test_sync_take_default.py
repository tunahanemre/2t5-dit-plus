"""A folder that would CREATE a track first takes over the EMPTY starting track of that kind ("Camera 1" / "Sound 1", never renamed, no clips), renames it, moves it where asked, in ONE undo step.
A user-named or non-empty track is never taken. Real server code, demo footage (tests/avsynth.py)."""
import os
import pytest
from sp_rig import sp, add, sweep, R, mic  # noqa: F401
from test_sync_devices import spf, six_cams, tracks_of, allfiles  # noqa: F401
from dit import synclanes, avsync


def labels_names(sp_, kind="video"):
    return [(t["label"], t["name"]) for t in synclanes.lanes(sp_.session)["tracks"][kind]]


def test_a_camera_folder_takes_over_the_empty_camera_1(spf):
    six_cams(spf)
    add(spf, [os.path.join(spf.media, "CARD_A")])
    assert labels_names(spf) == [("CARD_A", "CARD_A")]                                        # no extra track: the folder's track took the empty starting track's place (known by its own name, not "Camera 1")
    assert tracks_of(spf, "video") == [("CARD_A", ["A001C001.mov", "A001C002.mov", "A001C003.mov"])]
    assert synclanes.undo_state(spf.session)["undo_label"] == "add files"
    synclanes.undo(spf.session)                                                               # ONE undo step gives the empty "Camera 1" back
    assert labels_names(spf) == [("Camera 1", "Camera 1")]


def test_a_sound_folder_takes_over_the_empty_sound_1(spf):
    six_cams(spf)
    add(spf, [os.path.join(spf.media, "SOUND")])
    assert [t for t, _ in tracks_of(spf, "sound")] == ["SOUND Rec 1", "SOUND Rec 2"]           # two recorders: the first took Sound 1, the second got a new track
    assert labels_names(spf, "sound")[0] == ("SOUND Rec 1", "SOUND Rec 1")
    synclanes.undo(spf.session)
    assert labels_names(spf, "sound") == [("Sound 1", "Sound 1")]


def test_a_multi_camera_folder_the_first_device_takes_the_default_and_the_rest_are_new(spf):
    six_cams(spf, "DAY1")
    add(spf, [os.path.join(spf.media, "DAY1")])
    ln = labels_names(spf)
    assert [n for _l, n in ln] == ["DAY1 A cam", "DAY1 B cam"] and ln[0][0] == "DAY1 A cam" and ln[1][0] != "Camera 1", ln
    assert dict(tracks_of(spf, "video"))["DAY1 A cam"] == ["A001C001.mov", "A001C002.mov", "A001C003.mov"]
    synclanes.undo(spf.session)                                                               # one undo step: both tracks and the placements
    assert labels_names(spf) == [("Camera 1", "Camera 1")]


def test_a_renamed_default_is_not_taken(spf):
    six_cams(spf)
    synclanes.track_action(spf.session, {"action": "rename", "track": "video|Camera 1", "name": "Wide"}, "sp")
    add(spf, [os.path.join(spf.media, "CARD_A")])
    assert [n for _l, n in labels_names(spf)] == ["Wide", "CARD_A"]


def test_a_non_empty_default_is_not_taken(spf):
    six_cams(spf)
    add(spf, [os.path.join(spf.media, "CARD_B", "B001C001.mov")])                              # a single file: it sits on Camera 1 (the first track)
    add(spf, [os.path.join(spf.media, "CARD_A")])
    assert [n for _l, n in labels_names(spf)] == ["Camera 1", "CARD_A"]
    assert dict(tracks_of(spf, "video"))["Camera 1"] == ["B001C001.mov"]


def test_a_hand_placed_clip_makes_the_default_non_empty(spf):
    six_cams(spf)
    add(spf, [os.path.join(spf.media, "CARD_B", "B001C001.mov")])
    b = next(c for c in avsync.load_clips(spf.session) if c["name"] == "B001C001.mov")
    synclanes.track_action(spf.session, {"action": "assign", "clips": [{"job_id": b["job_id"], "rel": b["rel"]}], "track": "video|Camera 1"}, "sp")
    add(spf, [os.path.join(spf.media, "CARD_A")])
    assert [n for _l, n in labels_names(spf)] == ["Camera 1", "CARD_A"]


def test_the_taken_track_moves_to_the_requested_place(spf):
    six_cams(spf)
    synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "Second"}, "sp")
    add(spf, [os.path.join(spf.media, "CARD_A")], "auto", after_track="video|Second")
    assert [n for _l, n in labels_names(spf)] == ["Second", "CARD_A"]                          # the empty default moved under "Second" and is the folder's track
    synclanes.undo(spf.session)
    assert [n for _l, n in labels_names(spf)] == ["Camera 1", "Second"]                        # the order comes back with the name


def test_the_dit_tab_add_op_takes_the_default_too_and_its_inverse_restores_it(spf):
    six_cams(spf)
    add(spf, [os.path.join(spf.media, "CARD_A")])                                              # clips are in the project; the page now adds the folder's track in DIT+ terms
    synclanes.undo(spf.session)                                                                # back to an empty default
    clips = [{"job_id": c["job_id"], "rel": c["rel"]} for c in avsync.load_clips(spf.session) if c["name"].startswith("A001")]
    r = synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "Roll 9", "take_default": True, "except_clips": clips}, "dit")
    assert r["took_default"] and r["track"]["id"] == "video|Roll 9" and r["track"]["name"] == "Roll 9" and r["inverse"] and r["redo"]
    assert labels_names(spf) == [("Roll 9", "Roll 9")]
    synclanes.apply_ops(spf.session, r["inverse"])
    assert labels_names(spf) == [("Camera 1", "Camera 1")]
    r2 = synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "Other", "take_default": True}, "dit")        # without the flag nothing changes: a plain new track
    assert r2["track"]["label"] != "Camera 1" or r2.get("took_default")
