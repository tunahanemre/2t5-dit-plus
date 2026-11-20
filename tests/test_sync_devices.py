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


def six_cams(sp_):
    """A001C001-C003 on card A, B001C001-C003 on card B, speech each, and two recorders."""
    x = S.speech(60, R, 1)
    for card, letter, tc0 in (("CARD_A", "A", 12), ("CARD_B", "B", 15)):
        for n in (1, 2, 3):
            off = (n - 1) * 8
            S.make_video(os.path.join(sp_.media, card, "%s001C00%d.mov" % (letter, n)), mic(x[R * off:R * (off + 6)], 5 + n), R, 25, "10:00:%02d:00" % (tc0 + off), "2026-11-07T10:00:%02dZ" % (tc0 + off))
    for i, serial in enumerate(("SN100", "SN200")):
        data = np.stack([x] + [mic(x, 10 + i, 0.3)] * 3, axis=1)
        S.write_wav(os.path.join(sp_.media, "SOUND", "S00%d.WAV" % (i + 1)), data, R, 24, tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Sound Devices 833", originator_ref="USSDV" + serial,
                    ixml={"SCENE": "5", "TAPE": "R%d" % (i + 1), "NOTE": "boom", "USER": {"SERIAL": serial}, "TIMECODE_RATE": "25/1"}, tracks=["Boom", "Lav1", "Lav2", "Mix"], date="2026-11-07", time="10:00:00")


def allfiles(sp_):
    """Every demo file by path (files, not folders: a dropped folder would make a track named after it)."""
    return [os.path.join(dp, n) for dp, _d, fn in os.walk(sp_.media) for n in sorted(fn) if n.lower().endswith((".mov", ".wav"))]


def where(sp_):
    out = {}
    for t in synclanes.lanes(sp_.session)["tracks"]["video"]:
        for b in t["clips"]:
            out[b["name"]] = t["label"]
    return out


def labels(sp_):
    return {c["name"]: names.camera_label(c["m"], c.get("card")) for c in avsync.load_clips(sp_.session) if c["kind"] == "video"}


def test_the_engine_tracks_tie_to_the_clips_device_label(spf):
    six_cams(spf)
    add(spf, allfiles(spf))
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
    add(spf, allfiles(spf))
    sweep(spf.session)
    synclanes.track_action(spf.session, {"action": "sync"}, "sp")
    w = where(spf)
    assert set(w.values()) == {"Camera 1"} and len(w) == 6, w


def test_a_track_binds_to_the_device_of_the_first_clips_placed_on_it(spf):
    six_cams(spf)
    add(spf, allfiles(spf))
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
    assert {where(spf)[n] for n in where(spf) if n.startswith("A001")} == {"Wide"}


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
