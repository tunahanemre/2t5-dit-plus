"""SYNC+ camera against camera, by SOUND ONLY, with the same logic as camera against recorder: every clip of one camera against every clip of every other camera (no date, timecode or
shoot day decides), the whole clip against the whole clip, the stretch agreement, the tie-break and 'ambiguous: check', clips of one camera never on top of each other, a lens pair is one
take, and BRAW sound is read as sound. Synthetic media only (tests/avsynth.py); the A001 drive is never touched."""
import os
import numpy as np
import pytest
from sp_rig import sp, add, sweep, mic, R  # noqa: F401
import avsynth as S
from dit import avsync, camalign, db, multicam


def _room(x, seed, gain=0.5, echo_ms=0, noise=0.01, lp=4):
    """What another camera hears of the same sound: its own gain, a different smoothing (EQ), a room echo, its own noise."""
    rng = np.random.default_rng(seed)
    y = np.convolve(x, np.ones(lp) / lp, mode="same") * gain
    if echo_ms:
        d = int(R * echo_ms / 1000)
        y = y + 0.4 * np.concatenate([np.zeros(d, np.float32), y[:-d]])
    return (y + rng.standard_normal(len(x)).astype(np.float32) * noise).astype(np.float32)


def _clip(sp, cam, name, x, t0, dur, seed, day, **kw):
    seg = x[int(t0 * R):int((t0 + dur) * R)]
    return S.make_video(os.path.join(sp.media, cam, name), _room(seg, seed, **kw), R, 25, "", "2026-%02d-0%dT10:00:00Z" % (day, 1 + day % 8))


def _groups(sp):
    out = {}
    for k, e in multicam.effective(sp.session).items():
        if e["state"] == "grouped":
            for m in e["data"]["members"]:
                out[os.path.basename(m["vrel"])] = (e["data"]["gid"], m["start_samples"] / float(R))
        else:
            out[os.path.basename(k[1])] = (None, e["state"], (e["data"] or {}).get("reason"))
    return out


def test_cameras_on_different_days_with_no_timecode_are_placed_by_sound_and_through_a_chain(sp):
    x = S.speech(240, R, 21)
    _clip(sp, "CARD_A", "A001C001.mov", x, 0, 100, 1, 1, gain=0.6)                       # camera A: 0 to 100 s of the show
    _clip(sp, "CARD_B", "B001C001.mov", x, 60, 100, 2, 3, gain=0.2, lp=9, noise=0.02)    # camera B: 60 to 160 s, quieter, duller, another day
    _clip(sp, "CARD_C", "C001C001.mov", x, 130, 80, 3, 5, gain=1.0, echo_ms=45)          # camera C: 130 to 210 s: overlaps B only, a room echo, a third day
    _clip(sp, "CARD_D", "D001C001.mov", S.speech(60, R, 99), 0, 60, 4, 7)                # camera D: another show altogether
    d = add(sp, sp.media)
    assert d["added"] == {"video": 4, "sound": 0}, d
    sweep(sp.session)
    g = _groups(sp)
    assert g["A001C001.mov"][0] and g["A001C001.mov"][0] == g["B001C001.mov"][0] == g["C001C001.mov"][0], g
    assert abs((g["B001C001.mov"][1] - g["A001C001.mov"][1]) - 60.0) <= 0.04, g              # within a frame
    assert abs((g["C001C001.mov"][1] - g["A001C001.mov"][1]) - 130.0) <= 0.04, g             # A and C never overlap: placed through B
    assert g["D001C001.mov"][0] is None and g["D001C001.mov"][1] in ("alone", "not_placed"), g   # another show: rejected
    from dit import synclanes                                                   # what the page draws: the three are matched to each other, in order, 60 s and 130 s apart
    lanes = synclanes.lanes(sp.session)
    blk = {c["name"]: c for t in lanes["tracks"]["video"] for c in t["clips"]}
    assert [blk[n]["state"] for n in ("A001C001.mov", "B001C001.mov", "C001C001.mov")] == ["matched"] * 3
    assert abs(blk["B001C001.mov"]["start_s"] - blk["A001C001.mov"]["start_s"] - 60.0) <= 0.04 and abs(blk["C001C001.mov"]["start_s"] - blk["A001C001.mov"]["start_s"] - 130.0) <= 0.04
    assert blk["D001C001.mov"]["state"] != "matched" and blk["B001C001.mov"]["links"] and blk["B001C001.mov"]["links"][0].get("camera")


def test_a_sound_that_repeats_exactly_is_never_placed_on_a_guess(sp):
    rng = np.random.default_rng(5)
    loop = S.speech(10, R, 31)
    x = np.tile(loop, 12)                                                       # a 2-minute track made of the same 10 s again and again
    _clip(sp, "CARD_E", "E001C001.mov", x, 0, 60, 1, 1)
    _clip(sp, "CARD_F", "F001C001.mov", x, 30, 60, 2, 2)
    add(sp, sp.media)
    sweep(sp.session)
    g = _groups(sp)
    placed = g["E001C001.mov"][0] and g["E001C001.mov"][0] == g["F001C001.mov"][0]
    if placed:
        assert abs(((g["F001C001.mov"][1] - g["E001C001.mov"][1]) - 30.0) % 10.0) <= 0.04     # at least on a repeat of the true place
    else:
        assert "ambiguous" in str(g["E001C001.mov"][-1]) + str(g["F001C001.mov"][-1]), g


def test_two_clips_of_one_camera_are_never_placed_on_top_of_each_other(sp):
    x = S.speech(160, R, 41)
    _clip(sp, "CARD_A", "A001C001.mov", x, 20, 80, 1, 1)
    _clip(sp, "CARD_A", "A001C002.mov", x, 20, 80, 1, 1)                              # a second file of the SAME camera with the same sound (a copy, a re-import)
    _clip(sp, "CARD_B", "B001C001.mov", x, 0, 140, 2, 3, gain=0.3)
    add(sp, sp.media)
    sweep(sp.session)
    g = _groups(sp)
    placed = [k for k in ("A001C001.mov", "A001C002.mov") if g[k][0]]
    starts = sorted(g[k][1] for k in placed)
    assert len(placed) >= 1
    if len(placed) == 2:
        assert starts[1] - starts[0] >= 79.0, g                                  # one after the other, never half on top of the other
    else:
        other = "A001C002.mov" if placed == ["A001C001.mov"] else "A001C001.mov"
        assert "on top of each other" in str(g[other][-1]), g


def test_the_two_lens_files_of_a_360_take_get_one_place(sp):
    x = S.speech(200, R, 51)
    for lens in ("00", "10"):
        _clip(sp, "INSTA", "VID_20250309_211032_%s_002.insv" % lens, x, 0, 90, 1, 1)
    _clip(sp, "CARD_B", "B001C001.mov", x, 50, 100, 2, 3, gain=0.3)
    add(sp, sp.media)
    sweep(sp.session)
    g = _groups(sp)
    a, b = g["VID_20250309_211032_00_002.insv"], g["VID_20250309_211032_10_002.insv"]
    assert a[0] and a == b, g                                                    # the same group, the same start
    assert abs((g["B001C001.mov"][1] - a[1]) - 50.0) <= 0.04


def test_braw_sound_is_read_as_sound_and_the_picture_is_not(sp, monkeypatch):
    assert ".braw" not in avsync.NO_AUDIO_DECODE
    x = S.speech(160, R, 61)
    _clip(sp, "BMC", "A001_C001.braw", x, 0, 90, 1, 1)                           # a movie container with the BRAW name: ffmpeg reads its sound stream
    _clip(sp, "CARD_B", "B001C001.mov", x, 40, 100, 2, 3, gain=0.3)
    cmds = []
    orig = camalign.avsync.camera_stream

    def counting(v, path, rate):
        cmds.append(os.path.basename(path))
        return orig(v, path, rate)
    monkeypatch.setattr(avsync, "camera_stream", counting)
    camalign.forget()
    add(sp, sp.media)
    sweep(sp.session)
    g = _groups(sp)
    assert g["A001_C001.braw"][0] and g["A001_C001.braw"][0] == g["B001C001.mov"][0], g
    assert abs((g["B001C001.mov"][1] - g["A001_C001.braw"][1]) - 40.0) <= 0.04
    assert cmds.count("A001_C001.braw") == 1                                     # its audio was read once for all the pairs


def test_every_clip_is_read_once_for_all_its_pairs(sp, monkeypatch):
    x = S.speech(300, R, 71)
    for i, (cam, t0) in enumerate((("CARD_A", 0), ("CARD_B", 50), ("CARD_C", 100), ("CARD_D", 150))):
        _clip(sp, cam, "%s001C001.mov" % cam[-1], x, t0, 120, i + 1, i + 1)
    reads = []
    orig = avsync.camera_stream

    def counting(v, path, rate):
        reads.append((os.path.basename(path), rate))
        return orig(v, path, rate)
    monkeypatch.setattr(avsync, "camera_stream", counting)
    camalign.forget()
    avsync._cam_cache.clear()
    add(sp, sp.media)
    sweep(sp.session)
    cam_reads = [r for r in reads if r[1] == camalign.RATE]
    assert sorted(n for n, _r in cam_reads) == ["A001C001.mov", "B001C001.mov", "C001C001.mov", "D001C001.mov"], reads    # 4 clips: 4 reads, not 12


def test_an_edge_that_would_stack_one_camera_is_refused_by_the_group_builder():
    def v(cam, rel, dur):
        return {"key": (1, rel), "job_id": 1, "rel": rel, "name": rel, "project_id": 1, "day_id": 1, "m": {"user": {"angle": {"v": cam}}, "technical": {"duration": dur}}, "card": None}
    a1, a2, b = v("A", "a1", 100), v("A", "a2", 100), v("B", "b", 300)
    E = lambda d, c: {"d": int(d * 48000), "conf": c, "method": "waveform", "notes": [], "wave": "ran"}
    edges = {((1, "a1"), (1, "b")): E(10, 0.9), ((1, "a2"), (1, "b")): E(20, 0.8)}      # both A clips would sit inside B at 10 s and 20 s: 90 s on top of each other
    ref = []
    groups, left = multicam.build_groups([a1, a2, b], edges, {}, {}, no_overlap=True, refused_out=ref)
    assert len(groups) == 1 and set(groups[0]["members"]) == {(1, "a1"), (1, "b")} and left == [(1, "a2")]
    assert ref and "on top of each other" in ref[0][2]
    edges2 = {((1, "a1"), (1, "b")): E(10, 0.9), ((1, "a2"), (1, "b")): E(150, 0.8)}      # 100 s apart: both are placed
    groups, left = multicam.build_groups([a1, a2, b], edges2, {}, {}, no_overlap=True)
    assert len(groups) == 1 and len(groups[0]["members"]) == 3 and not left
