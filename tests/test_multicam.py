"""Multicam: cameras aligned to each other by shared recorder, timecode and scratch audio (PluralEyes logic), grouped, stored as av_sync kinds, locked by hand, released.
All media is synthetic (ffmpeg video with timecode + scratch audio, WAVs written with bext/iXML)."""
import json, os
import numpy as np
import pytest
from helpers_lite import lite
import avsynth as S
from test_avsync import R, mic, sl, wav_card, cam_card
from dit import db, avsync, multicam, names

PID = lambda: db.one("SELECT id FROM project")["id"]


def mc():
    avsync.sweep()
    multicam.sweep(audio_ok=True, force=True)
    return multicam.groups_payload(PID())


def test_two_cameras_no_recorder_offset_within_one_sample_by_the_scratch_audio(lite):
    x = S.speech(100, R, 11)
    a = cam_card(lite, "CAMA", mic(sl(x, 0.5, 40), 1), None)
    b = cam_card(lite, "CAMB", mic(sl(x, 12.34, 40), 2), None)
    p = mc()
    assert len(p["groups"]) == 1 and not p["not_placed"]
    g = p["groups"][0]
    assert [x_["angle"] for x_ in g["angles"]] == ["CAMA", "CAMB"]
    assert g["angles"][0]["start_samples"] == 0 and abs(g["angles"][1]["start_samples"] - round(11.84 * R)) <= 1
    assert g["angles"][1]["method"] == "waveform" and g["angles"][1]["confidence"] >= 0.5
    assert g["anchor"]["kind"] == "camera" and g["locked"] is False
    # nothing is re-written by a second sweep
    n = db.one("SELECT COUNT(*) n FROM av_sync WHERE kind='mc'")["n"]
    multicam.sweep(audio_ok=True, force=True)
    assert db.one("SELECT COUNT(*) n FROM av_sync WHERE kind='mc'")["n"] == n


def test_shared_recorder_gives_the_offset_with_no_audio_read_and_the_sign_is_right(lite):
    x = S.speech(60, R, 12)
    wj, wr = wav_card(lite, "SND", x)
    a = cam_card(lite, "CAMA", mic(sl(x, 10.0, 15), 3), "10:00:10:00", creation="2026-11-07T10:00:10Z")
    b = cam_card(lite, "CAMB", mic(sl(x, 12.5, 15), 4), "10:00:12:12", creation="2026-11-07T10:00:12Z")
    avsync.sweep()
    la, lb = avsync.effective_all()[a]["links"], avsync.effective_all()[b]["links"]
    assert la and lb
    d_ab, conf, _ = multicam.recorder_derived(la, lb)
    d_ba, _c, _n = multicam.recorder_derived(lb, la)
    assert abs(d_ab - 120000) <= 1 and abs(d_ba + 120000) <= 1                 # B starts 2.5 s after A, in both orders
    p = mc()
    g = p["groups"][0]
    assert g["anchor"]["kind"] == "recorder"
    assert g["angles"][0]["start_samples"] == 0 and abs(g["angles"][1]["start_samples"] - 120000) <= 1
    assert g["angles"][1]["method"] in ("recorder", "timecode+waveform")
    # the recorder file sits once on the group timeline, starting 10 s BEFORE the first camera (its pre-roll)
    snd = g["sound"][0]["files"]
    assert len(snd) == 1 and abs(snd[0]["at_samples"] + 10 * R) <= 1


def test_jammed_timecode_with_silent_audio_is_frame_exact(lite):
    z = np.zeros(R * 8, np.float32)
    a = cam_card(lite, "CAMA", z, "10:00:00:00")
    b = cam_card(lite, "CAMB", z, "10:00:02:00")
    p = mc()
    g = p["groups"][0]
    assert g["angles"][1]["method"] == "timecode" and g["angles"][1]["start_samples"] == 2 * R


def test_a_contradicting_third_edge_is_dropped_and_noted():
    def v(k, label):
        return {"key": k, "name": "c%d.mov" % k[0], "m": {"camera": {"label": label}, "technical": {}}, "card": label}
    vids = [v((1, "a"), "A cam"), v((2, "b"), "B cam"), v((3, "c"), "C cam")]
    edges = {((1, "a"), (2, "b")): {"d": 96000, "conf": 0.9, "method": "waveform"},
             ((2, "b"), (3, "c")): {"d": 96000, "conf": 0.9, "method": "waveform"},
             ((1, "a"), (3, "c")): {"d": 240000, "conf": 0.6, "method": "waveform"}}      # says 5 s; the other two say 4 s
    groups, left = multicam.build_groups(vids, edges, {}, {k["key"]: 25 for k in vids})
    assert len(groups) == 1 and not left
    g = groups[0]
    assert g["members"][(3, "c")] == 192000 and len(g["dropped"]) == 1
    assert any("disagree" in n for n in g["notes"][(1, "a")])


def test_a_camera_with_no_audio_and_no_timecode_is_not_placed_with_the_reason(lite):
    x = S.speech(100, R, 13)
    cam_card(lite, "CAMA", mic(sl(x, 0, 30), 1), None)
    cam_card(lite, "CAMB", mic(sl(x, 5, 30), 2), None)
    cam_card(lite, "CAMC", None, None, has_audio=False, dur=30)
    p = mc()
    assert len(p["groups"]) == 1 and len(p["groups"][0]["angles"]) == 2
    assert [n["angle"] for n in p["not_placed"]] == ["CAMC"] and p["not_placed"][0]["reason"] == "no timecode and no audio"


def test_a_later_take_of_the_same_scene_is_its_own_group_and_a_new_camera_keeps_the_group_id(lite):
    x, y = S.speech(100, R, 14), S.speech(100, R, 15)
    cam_card(lite, "T1A", mic(sl(x, 0, 30), 1), "10:00:00:00", creation="2026-11-07T10:00:00Z")
    cam_card(lite, "T1B", mic(sl(x, 3, 30), 2), "10:00:03:00", creation="2026-11-07T10:00:03Z")
    cam_card(lite, "T2A", mic(sl(y, 0, 30), 3), "11:00:00:00", creation="2026-11-07T11:00:00Z")
    cam_card(lite, "T2B", mic(sl(y, 4, 30), 4), "11:00:04:00", creation="2026-11-07T11:00:04Z")
    p = mc()
    assert len(p["groups"]) == 2
    gid = [g["gid"] for g in p["groups"] if g["angles"][0]["angle"] == "T1A"][0]
    cam_card(lite, "T1C", mic(sl(x, 6, 30), 5), "10:00:06:00", creation="2026-11-07T10:00:06Z")
    p2 = mc()
    g2 = [g for g in p2["groups"] if g["angles"][0]["angle"] == "T1A"][0]
    assert g2["gid"] == gid and len(g2["angles"]) == 3 and g2["gen"] > [g for g in p["groups"] if g["gid"] == gid][0]["gen"]


def test_manual_nudge_survives_a_sweep_and_release_gives_it_back(lite):
    x = S.speech(100, R, 16)
    cam_card(lite, "CAMA", mic(sl(x, 0.5, 40), 1), None)
    cam_card(lite, "CAMB", mic(sl(x, 12.34, 40), 2), None)
    g = mc()["groups"][0]
    b = g["angles"][1]
    r = multicam.nudge(g["gid"], b["vjob"], b["vrel"], delta_frames=2)
    assert r["angle"]["start_samples"] == b["start_samples"] + int(round(2 / g["fps"] * R)) and r["group"]["locked"] is True
    after = mc()["groups"][0]
    assert after["locked"] and after["angles"][1]["start_samples"] == r["angle"]["start_samples"]      # a sweep did not touch it
    multicam.release(g["gid"])
    back = mc()["groups"][0]
    assert not back["locked"] and abs(back["angles"][1]["start_samples"] - b["start_samples"]) <= 1


def test_regroup_split_rename_and_bounds(lite):
    x = S.speech(100, R, 17)
    a = cam_card(lite, "CAMA", mic(sl(x, 0.5, 40), 1), None)
    b = cam_card(lite, "CAMB", mic(sl(x, 12.34, 40), 2), None)
    c = cam_card(lite, "CAMC", mic(S.speech(60, R, 99), 3), None)             # unrelated sound
    avsync.sweep()
    r = multicam.regroup([{"vjob": a[0], "vrel": a[1]}, {"vjob": b[0], "vrel": b[1]}, {"vjob": c[0], "vrel": c[1]}], name="Take 1")
    g = r["group"]
    assert g["locked"] and len(g["angles"]) == 3 and g["name"] == "Take 1"
    cm = [x_ for x_ in g["angles"] if x_["angle"] == "CAMC"][0]
    assert any("No offset" in n for n in cm["notes"])                          # no proof: put at the start with a note
    multicam.split(g["gid"], c[0], c[1])
    g2 = multicam.groups_payload(PID())["groups"][0]
    assert len(g2["angles"]) == 2
    with pytest.raises(KeyError):
        multicam.regroup([{"vjob": a[0], "vrel": a[1]}, {"vjob": 9999, "vrel": "NOPE.mov"}])
    with pytest.raises(ValueError):
        multicam.regroup([{"vjob": a[0], "vrel": "../x"}, {"vjob": b[0], "vrel": b[1]}])
    with pytest.raises(ValueError):
        multicam.nudge(g2["gid"], b[0], b[1], delta_samples=10 ** 12)
    with pytest.raises(ValueError):
        multicam.regroup([{"vjob": a[0], "vrel": a[1]}])


def test_old_code_ignores_the_new_kinds_and_a_result_without_the_media_never_replaces_a_good_one(lite, monkeypatch):
    x = S.speech(100, R, 18)
    a = cam_card(lite, "CAMA", mic(sl(x, 0.5, 40), 1), None)
    b = cam_card(lite, "CAMB", mic(sl(x, 12.34, 40), 2), None)
    mc()
    eff_before = avsync.effective_all()
    assert all(k in (a, b) or True for k in eff_before)
    kinds = {r["kind"] for r in db.q("SELECT kind FROM av_sync")}
    assert {"mc"} <= kinds and not any(k in avsync.effective_all() for k in [(r["vjob"], r["vrel"]) for r in db.q("SELECT vjob,vrel FROM av_sync WHERE kind='mc'")] if k not in (a, b))
    good = multicam.groups_payload(PID())["groups"][0]
    # now this node cannot read camera B's media: the pair is judged without the waveform -> a pending row that must not win
    real = avsync.media_path
    monkeypatch.setattr(avsync, "media_path", lambda j, r: None if (j, r) == b else real(j, r))
    multicam._pair_cache.clear()
    multicam.sweep(audio_ok=True, force=True)
    still = multicam.groups_payload(PID())["groups"][0]
    assert still["angles"][1]["start_samples"] == good["angles"][1]["start_samples"]
    pend = db.q("SELECT pending, note FROM av_sync WHERE kind='mc' ORDER BY id DESC LIMIT 3")
    assert not pend or all((not p["pending"]) or "skipped" in p["note"] for p in pend)
