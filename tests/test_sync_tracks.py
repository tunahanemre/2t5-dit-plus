"""/ Sync that settles tracks and positions, the per-kind option, tracks made from folders, the export option "unsynced to end", plain timeline-only exports.
Demo footage only (tests/avsynth.py): two cameras, two recorders, an unknown clip. Structure checks, no editing app."""
import os, time
import xml.etree.ElementTree as ET
import numpy as np
import pytest
import avsynth as S
from sp_rig import sp, add, make_set, sweep, R, mic  # noqa: F401
from dit import db, syncplus, synclanes, syncexport, avsync, names, nle, slate


@pytest.fixture
def spf(sp, monkeypatch):
    """A NEW session of the new default model: one camera track and one sound track."""
    monkeypatch.setenv("DIT_SYNC_TRACKS", "fixed")
    sp.session = syncplus.new_session("Fixed session")["id"]
    return sp


def clips(sp_, kind=None):
    return [c for c in avsync.load_clips(sp_.session) if kind is None or c["kind"] == kind]


def named(sp_, n):
    return next(c for c in clips(sp_) if c["name"] == n)


def ref(c):
    return {"job_id": c["job_id"], "rel": c["rel"]}


def tracks(sp_, kind):
    return [(t["name"], sorted(b["name"] for b in t["clips"])) for t in synclanes.lanes(sp_.session)["tracks"][kind]]


def files_of(sp_, *rels):
    return [os.path.join(sp_.media, r) for r in rels]


def second_recorder(sp_, folder="SOUND2"):
    x = S.speech(40, R, 7)
    S.write_wav(os.path.join(sp_.media, folder, "S777.WAV"), np.stack([x, x * 0.5], 1), R, 24, tc_samples=S.tc_samples_of("11:30:00:00", 25), originator="Zoom F8", originator_ref="USZOOMSN777",
                ixml={"SCENE": "9", "TAPE": "R2", "USER": {"SERIAL": "SN777"}, "TIMECODE_RATE": "25/1"}, tracks=["A", "B"], date="2026-11-07", time="11:30:00")


def unknown_video(sp_, folder="CARD_X", name="X001C001.mov"):
    x = S.speech(10, R, 99)                                           # speech nobody recorded on the sound files, a timecode far from the sound
    S.make_video(os.path.join(sp_.media, folder, name), mic(x[:R * 4], 21), R, 25, "15:00:00:00", "2026-11-07T15:00:00Z")


# ------------------------------------------------------------------------------------------------ the default tracks
def test_a_new_session_has_one_camera_track_and_one_sound_track(spf):
    t = synclanes.lanes(spf.session)
    assert [x["label"] for x in t["tracks"]["video"]] == ["Camera 1"] and [x["label"] for x in t["tracks"]["sound"]] == ["Sound 1"]
    assert t["track_mode"] == "fixed" and t["sync_seq"] == 0 and t["sync_options"] == {"sync_reorders": {"video": True, "sound": True}}


def test_clips_go_to_the_first_track_of_their_kind_and_to_a_device_track_the_person_added(spf):
    make_set(spf); second_recorder(spf)
    add(spf, files_of(spf, "CARD_A/A001C001.mov", "SOUND/S001.WAV", "SOUND2/S777.WAV"))                              # files of ONE camera: no folder, so no track is made from them
    add(spf, files_of(spf, "CARD_B/B001C001.mov"))                                                                  # (two cameras in one list get a track each: tests/test_syncplus_cam2cam_tracks.py)
    sweep(spf.session)
    assert tracks(spf, "video") == [("Camera 1", ["A001C001.mov", "B001C001.mov"])] and tracks(spf, "sound") == [("Sound 1", ["S001.WAV", "S777.WAV"])]
    lab = named(spf, "A001C001.mov")["m"]["camera"]["label"]
    out = synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": lab}, "sp")            # the person adds the A camera's own track
    assert out["track"]["label"] == lab
    assert tracks(spf, "video") == [("Camera 1", ["B001C001.mov"]), (lab, ["A001C001.mov"])]                   # A goes to its own, B (no track of its own) to the first
    dev = synclanes._label_of(named(spf, "S001.WAV"))[1]
    synclanes.track_action(spf.session, {"action": "add", "kind": "sound", "name": dev}, "sp")
    assert dict(tracks(spf, "sound"))[dev] == ["S001.WAV"] and dict(tracks(spf, "sound"))["Sound 1"] == ["S777.WAV"]       # two recorders: one on its own track, one on the first


# ------------------------------------------------------------------------------------------------ Sync
def test_sync_settles_makes_no_track_flags_unsynced_and_keeps_hand_placements(spf):
    make_set(spf); unknown_video(spf)
    add(spf, files_of(spf, "CARD_A/A001C001.mov", "SOUND/S001.WAV"))
    add(spf, files_of(spf, "CARD_B/B001C001.mov"))
    add(spf, files_of(spf, "CARD_X/X001C001.mov"))                                                                 # one camera per drop: they stay on the first track
    before = synclanes.lanes(spf.session)
    b = named(spf, "B001C001.mov")
    synclanes.track_action(spf.session, {"action": "assign", "clips": [ref(b)], "track": "video|Camera 1"}, "sp")          # a hand placement
    r = synclanes.track_action(spf.session, {"action": "sync"}, "sp")
    after = synclanes.lanes(spf.session)
    assert r["ok"] and r["sync_seq"] == 1 and after["sync_seq"] == 1 and isinstance(r["moves"], list)
    assert [t["id"] for t in after["tracks"]["video"]] == [t["id"] for t in before["tracks"]["video"]] == ["video|Camera 1"]       # Sync made no track
    assert [t["id"] for t in after["tracks"]["sound"]] == ["sound|Sound 1"]
    blk = {x["name"]: x for t in after["tracks"]["video"] for x in t["clips"]}
    assert blk["X001C001.mov"]["unsynced"] and blk["X001C001.mov"]["state"] in ("no_match", "candidates")           # the page paints it red; it stays on its track
    assert blk["X001C001.mov"]["track"] == "video|Camera 1" and not blk["A001C001.mov"]["unsynced"]
    assert blk["B001C001.mov"]["placed_by_hand"] and slate.get_own(named(spf, "B001C001.mov")["m"], "angle", "") == "Camera 1"     # the hand lock is untouched
    assert after["no_track"] == [] and r["unsynced"] >= 1
    assert all({"key", "from_track", "to_track", "from_start_s", "to_start_s", "from_state", "to_state"} <= set(mv) for mv in r["moves"])
    assert synclanes.track_action(spf.session, {"action": "sync"}, "sp")["sync_seq"] == 2


def test_sync_reorders_is_per_kind_one_kind_on_the_other_off(spf):
    make_set(spf)
    add(spf, files_of(spf, "CARD_A/A001C001.mov", "SOUND/S001.WAV"))
    sweep(spf.session)
    out = synclanes.track_action(spf.session, {"action": "sync_option", "option": "sync_reorders", "kind": "sound", "value": False}, "sp")
    assert out["sync_options"] == {"sync_reorders": {"video": True, "sound": False}} and out["log_id"]                    # a log step: Undo works
    m = synclanes.lanes(spf.session)
    snd = next(x for t in m["tracks"]["sound"] for x in t["clips"])
    vid = next(x for t in m["tracks"]["video"] for x in t["clips"])
    assert snd["start_s"] == snd["sync_start_s"]                                                                          # the spot it had when the switch went off
    j, rel = snd["job_id"], snd["rel"]
    db.run("UPDATE sync_layout SET start_s=start_s+100 WHERE project_id=? AND job_id=? AND rel=?", (spf.session, j, rel))   # the clip sits somewhere else than its sync spot
    m2 = synclanes.lanes(spf.session)
    s2 = next(x for t in m2["tracks"]["sound"] for x in t["clips"])
    assert s2["start_s"] == snd["sync_start_s"] + 100 and s2["sync_start_s"] == snd["sync_start_s"]                         # off: it keeps the spot it has
    v2 = next(x for t in m2["tracks"]["video"] for x in t["clips"])
    assert v2["start_s"] == v2["sync_start_s"]                                                                           # the other kind (on) follows its sync
    synclanes.track_action(spf.session, {"action": "sync"}, "sp")
    s3 = next(x for t in synclanes.lanes(spf.session)["tracks"]["sound"] for x in t["clips"])
    assert s3["start_s"] == snd["sync_start_s"] + 100                                                                     # Sync with it off does not move the clip
    synclanes.track_action(spf.session, {"action": "sync_option", "option": "sync_reorders", "kind": "sound", "value": True}, "sp")
    s4 = next(x for t in synclanes.lanes(spf.session)["tracks"]["sound"] for x in t["clips"])
    assert s4["start_s"] == s4["sync_start_s"] == snd["sync_start_s"] and vid                                              # on again: it takes its synced spot
    with pytest.raises(ValueError):
        synclanes.track_action(spf.session, {"action": "sync_option", "option": "unsynced_to_end", "kind": "video", "value": True}, "sp")


def test_the_dit_tab_has_the_same_sync_and_option_ops(sp):
    make_set(sp)
    add(sp, files_of(sp, "CARD_A/A001C001.mov", "SOUND/S001.WAV"))
    r = synclanes.track_action(sp.session, {"action": "sync"}, "dit")
    assert r["ok"] and r["sync_seq"] == 1
    o = synclanes.track_action(sp.session, {"action": "sync_option", "option": "sync_reorders", "kind": "video", "value": False}, "dit")
    assert o["ok"] and o["sync_options"]["sync_reorders"]["video"] is False and "log_id" not in o                           # the page keeps the inverse in DIT+


# ------------------------------------------------------------------------------------------------ renaming a track
def test_rename_a_track_in_both_modes_is_length_limited_and_logged_in_sp(spf):
    out = synclanes.track_action(spf.session, {"action": "rename", "track": "video|Camera 1", "name": "A cam"}, "sp")
    assert out["effective"]["name"] == "A cam" and out["log_id"] and out["inverse"] and out["redo"]
    d = synclanes.track_action(spf.session, {"action": "rename", "track": "sound|Sound 1", "name": "Boom"}, "dit")
    assert d["effective"]["name"] == "Boom" and "log_id" not in d
    with pytest.raises(names.NameError_):
        synclanes.track_action(spf.session, {"action": "rename", "track": "video|Camera 1", "name": "x" * 40}, "sp")
    synclanes.undo(spf.session)
    assert next(t["name"] for t in synclanes.lanes(spf.session)["tracks"]["video"]) == "Camera 1"


# ------------------------------------------------------------------------------------------------ tracks from folders
def mixed_folder(sp_):
    x = S.speech(20, R, 3)
    S.make_video(os.path.join(sp_.media, "MIXED", "M001C001.mov"), mic(x[:R * 5], 31), R, 25, "12:00:00:00", "2026-11-07T12:00:00Z")
    S.write_wav(os.path.join(sp_.media, "MIXED", "M001.WAV"), np.stack([x, x], 1), R, 24, tc_samples=S.tc_samples_of("12:00:00:00", 25), originator="Zoom F6", originator_ref="USZOOMSN555",
                ixml={"SCENE": "7", "TAPE": "R3", "USER": {"SERIAL": "SN555"}, "TIMECODE_RATE": "25/1"}, tracks=["A", "B"], date="2026-11-07", time="12:00:00")


def test_a_dropped_picture_folder_makes_a_camera_track_named_after_it(spf):
    make_set(spf)
    add(spf, [os.path.join(spf.media, "CARD_A")])
    assert tracks(spf, "video") == [("CARD_A", ["A001C001.mov"])] and tracks(spf, "sound") == [("Sound 1", [])]          # the folder took over the empty Camera 1


def test_a_dropped_sound_folder_makes_a_sound_track_named_after_it(spf):
    make_set(spf)
    add(spf, [os.path.join(spf.media, "SOUND")])
    assert tracks(spf, "sound") == [("SOUND", ["S001.WAV"])] and tracks(spf, "video") == [("Camera 1", [])]          # the sound folder took over the empty Sound 1


def test_a_mixed_folder_makes_one_track_of_each_kind_with_its_name(spf):
    mixed_folder(spf)
    add(spf, [os.path.join(spf.media, "MIXED")])
    assert dict(tracks(spf, "video"))["MIXED"] == ["M001C001.mov"] and dict(tracks(spf, "sound"))["MIXED"] == ["M001.WAV"]


def test_a_folder_name_already_used_gets_a_2(spf):
    make_set(spf)
    synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "CARD_A"}, "sp")
    add(spf, [os.path.join(spf.media, "CARD_A")])
    assert [t for t, _ in tracks(spf, "video")] == ["CARD_A 2", "CARD_A"] and dict(tracks(spf, "video"))["CARD_A 2"] == ["A001C001.mov"]


def test_a_folder_dropped_on_a_track_renames_it_a_file_does_not_and_the_rename_undoes_with_the_add(spf):
    make_set(spf)
    add(spf, files_of(spf, "CARD_B/B001C001.mov"), "video|Camera 1")                       # a single file: no rename
    assert [t for t, _ in tracks(spf, "video")] == ["Camera 1"] and next(t["name"] for t in synclanes.lanes(spf.session)["tracks"]["video"]) == "Camera 1"
    add(spf, [os.path.join(spf.media, "CARD_A")], "video|Camera 1")                         # a folder: its clips there AND the track takes its name
    t = synclanes.lanes(spf.session)["tracks"]["video"]
    assert [x["label"] for x in t] == ["Camera 1"] and t[0]["name"] == "CARD_A" and t[0]["n"] == 2
    assert synclanes.undo_state(spf.session)["undo_label"] == "add files"
    synclanes.undo(spf.session)                                                            # ONE undo step: the files, the placement and the name
    t2 = synclanes.lanes(spf.session)["tracks"]["video"]
    assert t2[0]["name"] == "Camera 1" and "A001C001.mov" not in [b["name"] for b in t2[0]["clips"]]


def test_the_folder_name_taken_by_another_track_gets_a_2_when_renaming(spf):
    make_set(spf)
    synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "CARD_A"}, "sp")
    add(spf, [os.path.join(spf.media, "CARD_A")], "video|Camera 1")
    t = {x["label"]: x["name"] for x in synclanes.lanes(spf.session)["tracks"]["video"]}
    assert t["Camera 1"] == "CARD_A 2"


def test_the_folder_track_is_placed_under_the_hovered_track_and_the_order_is_saved(spf):
    make_set(spf)
    synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "Second"}, "sp")
    synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "Third"}, "sp")
    add(spf, [os.path.join(spf.media, "CARD_A")], "auto", after_track="video|Camera 1")
    assert [t for t, _ in tracks(spf, "video")] == ["CARD_A", "Second", "Third"]                  # the hovered track was the empty default: it became CARD_A in place
    synclanes.undo(spf.session)
    assert [t for t, _ in tracks(spf, "video")] == ["Camera 1", "Second", "Third"]                       # undo takes the track away and keeps the others in order
    add(spf, [os.path.join(spf.media, "CARD_B")], "auto", pos=0)
    assert [t for t, _ in tracks(spf, "video")][0] == "CARD_B"


# ------------------------------------------------------------------------------------------------ the export option and plain exports
def run_export(sp_, target, **kw):
    r = syncexport.start(sp_.session, {"target": target, "folder": sp_.out, **kw})
    for _ in range(600):
        st = syncexport.status(r["export"])
        if st["state"] != "running":
            return st
        time.sleep(0.2)
    raise AssertionError("export did not finish")


def clip_order(path):
    root = ET.parse(path).getroot()
    seq = root.find(".//sequence")
    return [c.findtext("name") for c in sorted(seq.findall("./media/video/track/clipitem"), key=lambda c: int(c.findtext("start")))]


@pytest.fixture
def mixed_sync(sp):
    """A synced picture A001, an unsynced picture named to sort FIRST (card 0) and an unsynced sound."""
    make_set(sp)
    x = S.speech(10, R, 55)
    S.make_video(os.path.join(sp.media, "CARD_0", "A000C001.mov"), mic(x[:R * 4], 41), R, 25, "16:00:00:00", "2026-11-07T16:00:00Z")
    S.write_wav(os.path.join(sp.media, "SOUND3", "S999.WAV"), np.stack([S.speech(20, R, 77)] * 2, 1), R, 24, tc_samples=S.tc_samples_of("18:00:00:00", 25), originator="Tascam", originator_ref="USTASSN999",
                ixml={"SCENE": "1", "TAPE": "R9", "USER": {"SERIAL": "SN999"}, "TIMECODE_RATE": "25/1"}, tracks=["A", "B"], date="2026-11-07", time="18:00:00")
    add(sp, sp.media)
    sweep(sp.session)
    return sp


def test_export_unsynced_to_end_off_and_on_picture(mixed_sync):
    sp = mixed_sync
    off = run_export(sp, "premiere")
    assert off["state"] == "done"
    p_off = next(f["path"] for f in off["files"] if f["path"].endswith(".xml"))
    order_off = [n for n in clip_order(p_off)]
    on = run_export(sp, "premiere", unsynced_to_end=True)
    p_on = next(f["path"] for f in on["files"] if f["path"].endswith(".xml"))
    order_on = clip_order(p_on)
    assert not order_off[-1].startswith("A000C001") and order_on[-1].startswith("A000C001")                  # unsynced first by card order; with the option it comes after every synced clip
    assert [n for n in order_on if not n.startswith("A000C001")] == [n for n in order_off if not n.startswith("A000C001")]       # the synced clips keep their order
    lanes_before = synclanes.lanes(sp.session)
    assert "unsynced_to_end" not in lanes_before["sync_options"]                                         # the lanes and the session are not touched by it


def test_export_unsynced_to_end_applies_to_ale_for_both_kinds(mixed_sync):
    sp = mixed_sync
    def rows(**kw):
        st = run_export(sp, "avid", **kw)
        ale_p = next(f["path"] for f in st["files"] if f["path"].endswith(".ale"))
        lines = open(ale_p, encoding="utf-8").read().splitlines()
        i = lines.index("Data")
        cols = lines[lines.index("Column") + 1].split("\t")
        k = cols.index("Name")
        return [ln.split("\t")[k] for ln in lines[i + 1:] if ln.strip()]
    off, on = rows(), rows(unsynced_to_end=True)
    unsynced = {"A000C001", "S999"}
    first_unsynced_off = min(off.index(n) for n in off if any(n.startswith(u) for u in unsynced))
    assert first_unsynced_off < len(off) - 2 or off[0].startswith("A000C001")                            # off: they sit where the order puts them
    tail = on[-2:]
    assert all(any(n.startswith(u) for u in unsynced) for n in tail) and sorted(tail) == sorted(n for n in on if any(n.startswith(u) for u in unsynced))     # on: the unsynced picture AND the unsynced sound are last
    assert [n for n in on if not any(n.startswith(u) for u in unsynced)] == [n for n in off if not any(n.startswith(u) for u in unsynced)]


def test_exports_write_only_the_timeline_file(mixed_sync):
    sp = mixed_sync
    want = {"resolve": [" - Resolve.xml"], "premiere": [" - Premiere.xml"], "fcpx": [" - Final Cut Pro.fcpxml"], "edl": [".edl"], "avid": [".ale", ".aaf"]}
    for target, ends in want.items():
        st = run_export(sp, target)
        assert st["state"] == "done", (target, st)
        got = sorted(f["name"] for f in st["files"])
        assert len(got) == len(ends) and all(any(n.endswith(e) for n in got) for e in ends), (target, got)
        assert not any(n.endswith((".py", ".json")) for n in got)
    st = run_export(sp, "resolve", resolve_flavor="fcpxml")
    assert [f["name"] for f in st["files"]] == ["Test session - Resolve.fcpxml"]
    pv = syncexport.preview(sp.session, {"target": "resolve", "resolve_flavor": "fcpxml"})
    assert pv["files"] == ["Test session - Resolve.fcpxml"]
    assert syncexport.preview(sp.session, {"target": "avid"})["files"] == ["Test session.ale", "Test session.aaf"]
    assert syncexport.preview(sp.session, {"target": "premiere"})["files"] == ["Test session - Premiere.xml"]


def test_track_names_stay_inside_the_xml(mixed_sync):
    sp = mixed_sync
    synclanes.track_action(sp.session, {"action": "rename", "track": "sound|Sound 1" if False else synclanes.lanes(sp.session)["tracks"]["video"][0]["id"], "name": "Cam Ö"}, "sp")
    st = run_export(sp, "premiere", track_attr=True)
    root = ET.parse(next(f["path"] for f in st["files"] if f["path"].endswith(".xml"))).getroot()
    assert any(t.get(nle.TRACK_NAME_ATTR) for t in root.iter("track"))


def test_dit_plus_nle_export_takes_the_same_flag(mixed_sync):
    sp = mixed_sync

    def order(**kw):
        r = nle.run({"target": "premiere", "scope": {"kind": "project", "id": sp.session}, "folder": sp.out, **kw})
        return clip_order(next(f for f in r["files"] if str(f).endswith(".xml")))
    off, on = order(), order(unsynced_to_end=True)
    assert on[-1].startswith("A000C001") and not off[-1].startswith("A000C001")
    with pytest.raises(ValueError):
        order(unsynced_to_end="yes")


def test_the_export_option_is_offered_for_dit_and_sync_alike(mixed_sync):
    opts = {o["id"]: o for o in nle.options_for({"kind": "project", "id": mixed_sync.session})}
    assert opts["unsynced_to_end"]["values"] == [False, True] and opts["unsynced_to_end"]["enabled"]
    assert nle.clean_options({})["unsynced_to_end"] is False and nle.clean_options({"unsynced_to_end": True})["unsynced_to_end"] is True
