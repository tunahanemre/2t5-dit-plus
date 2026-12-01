"""Sync+ on a live concert: long camera clips against short song masters, clips that cover only part of a song, a song nobody filmed, files that register late.
Generated audio only (no footage): a synthetic song heard through a room microphone, an mp3 master, and the real sweep / pool code."""
import os, subprocess
import numpy as np
import pytest
import avsynth as S
from helpers_lite import lite
from dit import avsync, meta
from test_avsync_round3 import _song, _room, _ffmpeg, _align, R
from test_avsync import cam_card, wav_card, link_of

SONG_S = 200.0


def _mp3(tmp_path, name, song):
    ff = _ffmpeg()
    wav = S.write_wav(str(tmp_path / (name + ".wav")), song, R, 16)
    mp3 = str(tmp_path / (name + ".mp3"))
    subprocess.run([ff, "-v", "error", "-y", "-i", wav, "-c:a", "libmp3lame", "-b:a", "192k", mp3], check=True)
    os.remove(wav)
    return mp3


def _frames(r):
    return r["a_at_v0"] / float(R) * 25


def test_a_clip_much_longer_than_the_song_is_matched(tmp_path, monkeypatch):
    """A 10 minute proxy that holds a 2 minute song: the stretches that prove the match must sit inside the overlap, not spread over the whole clip (2 of 12 inside, never 3 that agree)."""
    song, a, b = _song(21, 104, 120), _song(22, 120, 240), _song(23, 98, 240)
    pm = _mp3(tmp_path, "m", song)
    cam = _room(np.concatenate([a, song, b]), 4)                                   # the song starts 240 s into a 10 minute clip
    r = _align(tmp_path, monkeypatch, cam, pm, "long")
    assert r["conf"] >= avsync.MATCH_MIN, r
    assert abs(_frames(r) - (-240 * 25)) <= 1.0, (r["a_at_v0"], _frames(r))


def test_a_clip_that_covers_only_the_start_or_the_end_of_a_song_is_matched(tmp_path, monkeypatch):
    song, a = _song(24, 110, 150), _song(25, 100, 40)
    pm = _mp3(tmp_path, "m", song)
    head = _room(np.concatenate([a[:25 * R], song[:90 * R]]), 5)                   # the clip rolls 25 s before the song and ends 90 s into it
    r = _align(tmp_path, monkeypatch, head, pm, "head")
    assert r["conf"] >= avsync.MATCH_MIN and abs(_frames(r) - (-25 * 25)) <= 1.0, r
    tail = _room(np.concatenate([song[60 * R:], a]), 6)                            # it starts 60 s into the song and runs 40 s past its end
    t = _align(tmp_path, monkeypatch, tail, pm, "tail")
    assert t["conf"] >= avsync.MATCH_MIN and abs(_frames(t) - 60 * 25) <= 1.0, t


def test_a_camera_that_drifts_against_the_master_is_matched_and_placed_by_the_middle_of_the_take(tmp_path, monkeypatch):
    """A camera clock 500 ppm off the master (0.13 s over a 270 s song, the size measured on the BREK set): the stretches agree on a LINE, not on one offset, and the single offset reported is the one in the MIDDLE of the
    overlap (placed by its head the far end would be 0.13 s out)."""
    import test_avsync_round2 as r2
    from test_avsync import mic
    x = S.speech(300, R, 61)
    cam = mic(x[20 * R:290 * R])
    eps = 500e-6
    cam = np.interp(np.arange(len(cam)) * (1 + eps), np.arange(len(cam)), cam).astype(np.float32)        # each camera sample covers 500 ppm more of the master
    r = r2._align(tmp_path, monkeypatch, cam, x, "drift")
    dur = len(cam) / float(R)
    want = 20.0 + eps * dur / 2.0                                                  # the offset at the middle of the clip, which lies inside the overlap
    assert r["conf"] >= avsync.MATCH_MIN, r
    assert abs(r["a_at_v0"] / float(R) - want) <= 0.010, (r["a_at_v0"] / float(R), want)
    assert 350 < r["drift_ppm"] < 650 and r["drift_flag"] is True, r


def test_stretches_that_lie_on_a_line_agree_and_a_scatter_does_not():
    """The agreement rule: answers on one straight line (a drifting clock) count together; the 30-50 ms scatter of a looped song at a wrong repeat does not."""
    k = -450e-6 * R                                                                # samples per second
    on = [(t, int(-9.0 * R + k * t + e), 8.0, t - 7.5) for t, e in zip(range(10, 270, 30), (0, 30, -40, 25, 0, -20, 35, 10, -30))]
    off = [(25.0, int(-9.0 * R + k * 25 + 0.13 * R), 6.0, 17.5), (95.0, int(-9.0 * R + k * 95 - 0.2 * R), 6.0, 87.5)]
    grp, kk = avsync._line_inliers(on + off, R)
    assert len(grp) == len(on) and abs(kk / R * 1e6 - (-450)) < 40, (len(grp), kk / R * 1e6)
    scatter = [(10.0, int(0.0000 * R), 7.0, 2.5), (30.0, int(0.052 * R), 7.0, 22.5), (50.0, int(-0.001 * R), 7.0, 42.5), (70.0, int(0.05 * R), 7.0, 62.5)]
    grp2, _k = avsync._line_inliers(scatter, R)
    assert len(grp2) < avsync.LINE_NEED, len(grp2)


def test_a_song_nobody_filmed_gets_no_match(tmp_path, monkeypatch):
    song, decoy = _song(26, 104, SONG_S), _song(27, 128, 120)
    pm, pd = _mp3(tmp_path, "m", song), _mp3(tmp_path, "d", decoy)
    cam = _room(np.concatenate([_song(28, 90, 60), song, _song(29, 90, 60)]), 7)
    assert _align(tmp_path, monkeypatch, cam, pm, "real")["conf"] >= avsync.MATCH_MIN
    w = _align(tmp_path, monkeypatch, cam, pd, "decoy")
    assert w["conf"] < avsync.MATCH_MIN, w


def test_the_grid_of_stretches_follows_the_overlap():
    g = avsync._grid_range(130.0, 230.0)
    assert len(g) >= 3 and g[0][0] >= 130.0 and g[-1][0] + g[-1][1] <= 230.0
    assert avsync._grid(60.0) == avsync._grid_range(0.0, 60.0)
    assert avsync._grid_range(0.0, 10.0) == []


def test_files_added_one_after_the_other_still_get_matched(lite, tmp_path):
    """The clips are registered first (the sweep runs and finds no sound at all), the songs a moment later: the next sweep must re-evaluate every clip against the new pool."""
    ff = _ffmpeg()
    song, other = _song(31, 104, 110), _song(32, 120, 110)
    vj, vr = cam_card(lite, "CAM", _room(song[int(20 * R):int(100 * R)], 3), "10:00:20:00", creation="2026-11-07T10:00:20Z")
    avsync.sweep()
    assert link_of((vj, vr))["state"] == "unmatched"
    d = os.path.join(lite.root, "SND")
    os.makedirs(d, exist_ok=True)
    for nm, x in (("A.mp3", song), ("B.mp3", other)):
        w = S.write_wav(os.path.join(d, nm + ".wav"), x, R, 16)
        subprocess.run([ff, "-v", "error", "-y", "-i", w, "-c:a", "libmp3lame", "-b:a", "192k", os.path.join(d, nm)], check=True)
        os.remove(w)
    S.make_job(d, "SND", ["A.mp3", "B.mp3"])
    avsync.kick()
    avsync.sweep()
    e = link_of((vj, vr))
    assert e["state"] == "matched" and [l["aname"] for l in e["links"]] == ["A.mp3"], e


def test_the_sync_worker_holds_the_waveform_work_while_an_add_is_still_reading_files():
    """the first waveform pass ran right after the first folder was registered, against a pool that did not have the other folders yet. The Sync+ service's hub says 'busy'
    while a batch is unfinished, so the worker defers the waveform (the rows say 'wave: deferred') and runs it, with the whole pool, when the batch ends."""
    from dit import syncplus

    class B:                                                                   # the two fields the hub reads
        id, finished = "t-open", False
    b = B()
    syncplus.BATCHES[b.id] = b
    try:
        assert syncplus.StubHub().running
        b.finished = True
        assert not syncplus.StubHub().running
    finally:
        syncplus.BATCHES.pop(b.id, None)


def test_one_clip_that_raises_does_not_stop_the_sweep_for_the_clips_after_it(lite, monkeypatch):
    """The worker used to retry the clip that raised every 15 s while every clip behind it got no result row at all."""
    song = _song(42, 100, 100)
    wav_card(lite, "SND", song)
    v1, r1 = cam_card(lite, "CAM1", _room(song[int(10 * R):int(70 * R)], 3), "10:00:10:00", creation="2026-11-07T10:00:10Z")
    v2, r2 = cam_card(lite, "CAM2", _room(song[int(20 * R):int(80 * R)], 4), "10:00:20:00", creation="2026-11-07T10:00:20Z")
    real = avsync.evaluate

    def boom(v, *a, **k):
        if v["key"] == (v1, r1):
            raise ValueError("a clip the engine cannot read")
        return real(v, *a, **k)
    monkeypatch.setattr(avsync, "evaluate", boom)
    avsync.sweep()
    assert link_of((v1, r1))["state"] == "unmatched" and link_of((v2, r2))["state"] in ("unmatched", "matched")      # both have a result row
    assert "wave: error" in (link_of((v1, r1)).get("note") or "")
