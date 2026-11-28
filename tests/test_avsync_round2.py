"""Waveform search, round 2 (found on real 360 camera footage): the camera's WHOLE audio against the WHOLE recorder at every shift (a camera that rolled long before or after the recorder is
found), no day / date gate on the waveform, a confidence that passes a correct match on mismatched microphones and still fails a wrong pair, drift in ppm for every matched pair, a
rhythmic recording that cannot lock onto the wrong beat, and the intake of .360 / .insv / .glv originals and of ARRIRAW MXF (video told by its container, all its audio tracks read)."""
import os, subprocess
import numpy as np
import pytest
from helpers_lite import lite
import avsynth as S
from dit import avsync, soundqc, meta, syncplus
from test_avsync import R, mic, sl, wav_card, cam_card, link_of


def _stream(cam):
    return lambda v, path, rate: iter([cam[i:i + (1 << 20)] for i in range(0, len(cam), 1 << 20)])


def _align(tmp_path, monkeypatch, cam, wav, name="w", want_drift=True, fps=25):
    p = S.write_wav(str(tmp_path / (name + ".wav")), wav, R, 16)
    monkeypatch.setattr(avsync, "camera_stream", _stream(cam))
    v = {"rel": name + ".mp4", "m": {"technical": {"audio": True, "fps": fps, "duration": len(cam) / R}}}
    a = {"m": {"sound": {"rate": R}, "checksum": {"value": "r2-" + name + str(len(wav))}}}
    return avsync.wave_align(v, "x.mp4", a, p, want_drift=want_drift)


def test_a_camera_that_rolled_a_minute_before_the_recorder_is_found(tmp_path, monkeypatch):
    """The old search looked at the first 60 s of the camera only: a camera that started 60 s before the recorder had nothing of it in that minute."""
    x = S.speech(130, R, 51)
    cam = mic(sl(x, 0, 120))                                         # the camera starts with the picture, 120 s long
    wav = sl(x, 60, 70)                                              # the recorder started 60 s later and holds 70 s
    r = _align(tmp_path, monkeypatch, cam, wav, "early")
    assert abs(r["a_at_v0"] - (-60 * R)) <= 1 and r["conf"] >= avsync.MATCH_MIN, r
    assert 60 <= r["overlap_s"] <= 61 and r["ncc"] > 0.4


def test_a_camera_that_rolled_after_the_recorder_is_found(tmp_path, monkeypatch):
    x = S.speech(130, R, 52)
    cam = mic(sl(x, 35, 60))
    r = _align(tmp_path, monkeypatch, cam, sl(x, 0, 130), "late")
    assert abs(r["a_at_v0"] - 35 * R) <= 1 and r["conf"] >= avsync.MATCH_MIN, r


def test_a_different_take_is_rejected_with_a_score_far_below_the_line(tmp_path, monkeypatch):
    x, other = S.speech(100, R, 53), S.speech(100, R, 54)
    r = _align(tmp_path, monkeypatch, mic(sl(x, 5, 60)), sl(other, 0, 100), "other")
    assert r["conf"] == 0.0 and r["score"] < 0.10, r
    rev = _align(tmp_path, monkeypatch, mic(sl(x, 5, 60)), sl(x, 0, 100)[::-1].copy(), "rev")          # the same sound played backwards is another take too
    assert rev["conf"] == 0.0, rev


def test_the_confidence_rule_on_the_calibrated_numbers():
    """The scores measured on the GoPro card and the RITMO 360 set (see _coarse_conf): the weakest true pair passes, the strongest wrong pair does not, 0.5 is a score of 0.20."""
    assert avsync._coarse_conf(0.637, 2.83)[0] == 1.0              # GoPro chapter on its own WAV (the weakest full true pair, score 0.41)
    assert avsync._coarse_conf(0.734, 3.21)[0] == 1.0              # Ricoh against the Zoom (mismatched microphones)
    assert avsync._coarse_conf(0.305, 1.54)[0] < 0.1               # the strongest wrong pair (score 0.107)
    c, s = avsync._coarse_conf(0.40, 2.0)                           # a score of exactly 0.20
    assert s == 0.2 and abs(c - 0.5) < 0.001
    assert avsync.SCORE_LO < 0.2 < avsync.SCORE_HI and avsync.MATCH_MIN == 0.5


def test_a_rhythm_both_files_share_cannot_pull_the_answer_to_another_beat(tmp_path, monkeypatch):
    """A click track at 0.57 s is in both files (a metronome, a music bed). The fine stage may move the answer by 0.15 s at most, so it can never land on a neighbouring beat."""
    n = 100 * R
    clicks = np.zeros(n, np.float32)
    clicks[::int(0.57 * R)] = 0.5
    clicks = np.convolve(clicks, np.hanning(200), mode="same").astype(np.float32)
    x = S.speech(100, R, 55) * 0.5 + clicks
    r = _align(tmp_path, monkeypatch, mic(sl(x, 8, 60)), x, "beat")
    assert abs(r["a_at_v0"] - 8 * R) <= 1 and r["conf"] >= avsync.MATCH_MIN, r
    assert abs(r["a_at_v0"] - 8 * R) < 0.57 * R / 2


def test_a_pure_rhythm_with_nothing_else_does_not_score_as_a_match(tmp_path, monkeypatch):
    """Two files that hold ONLY the same repeating beat fit at every beat: the runner-up is as good as the winner, so the confidence stays under the line."""
    n = 90 * R
    clicks = np.zeros(n, np.float32)
    clicks[::int(0.5 * R)] = 0.8
    clicks = np.convolve(clicks, np.hanning(300), mode="same").astype(np.float32)
    rng = np.random.default_rng(3)
    x = clicks + rng.standard_normal(n).astype(np.float32) * 0.002
    r = _align(tmp_path, monkeypatch, mic(sl(x, 7.2, 40)), x, "pure")
    assert r["conf"] < avsync.MATCH_MIN, r


def test_drift_is_reported_in_ppm_even_when_it_is_far_below_one_frame(tmp_path, monkeypatch):
    """60 ppm over 150 s is 9 ms (0.2 frame): measured, reported in ppm, not flagged. Here each camera sample covers 60 ppm more of the recorder (a slow camera clock): the offset
    grows, +ppm. (A fast camera clock, like the GoPro MAX on the RITMO set at -67 ppm, gives a negative number.)"""
    x = S.speech(160, R, 56)
    cam = mic(sl(x, 5.0, 150))
    cam = np.interp(np.arange(len(cam)) * (1 + 60e-6), np.arange(len(cam)), cam).astype(np.float32)
    r = _align(tmp_path, monkeypatch, cam, x, "ppm")
    assert r["conf"] >= avsync.MATCH_MIN and r["drift_flag"] is False and abs(r["drift_ppm"] - 60) < 20, r
    assert 0.05 < abs(r["drift_frames"]) < 0.5 and r["drift_t_s"] > 100


def test_a_take_too_short_to_measure_drift_says_so(tmp_path, monkeypatch):
    x = S.speech(40, R, 57)
    r = _align(tmp_path, monkeypatch, mic(sl(x, 3, 25)), x, "shortdrift")
    assert r["conf"] >= avsync.MATCH_MIN and "drift_ppm" not in r and "too short to measure drift" in r["drift_note"], r


def test_the_waveform_runs_on_a_real_container_with_no_head_and_no_seek(tmp_path):
    """Real ffmpeg, a real AAC mp4: the whole-clip envelope and the fine windows come from one decode pass (no -ss), and the offset is exact."""
    x = S.speech(70, R, 58)
    mp4 = str(tmp_path / "C.mp4")
    S.make_video(mp4, mic(sl(x, 21.4, 30)), R, 25, "10:00:00:00", "2026-11-07T10:00:00Z", fmt="mp4", audio_codec="aac")
    p = S.write_wav(str(tmp_path / "w.wav"), x, R, 16)
    v = {"rel": "C.mp4", "m": {"technical": {"audio": True, "fps": 25, "duration": 30.0}}}
    a = {"m": {"sound": {"rate": R}, "checksum": {"value": "r2-real"}}}
    r = avsync.wave_align(v, mp4, a, p)
    assert abs(r["a_at_v0"] - round(21.4 * R)) <= 1100 and r["conf"] >= avsync.MATCH_MIN, r            # AAC priming moves a decoded start by up to 1024 samples


def test_a_wrong_camera_date_does_not_exclude_the_waveform(lite):
    """The camera clock reads 2020, the recorder day is 2026-11-07: the day check used to drop the pair before any audio was read."""
    x = S.speech(70, R, 59)
    wj, wr = wav_card(lite, "SND", x)
    vj, vr = cam_card(lite, "CAM", mic(sl(x, 33.2, 15)), tc_label=None, creation="2020-07-01T09:00:00Z")
    avsync.sweep()
    e = link_of((vj, vr))
    assert e["state"] == "matched", e
    lk = e["links"][0]
    assert lk["method"] == "waveform" and abs(lk["a_at_v0"] - round(33.2 * R)) <= 1 and lk["ncc"] > 0.4, lk


def test_a_wrong_day_gives_no_timecode_or_time_evidence_only_the_waveform_can_place_it(lite):
    """The same clip against another day's recorder that has NO matching sound: the time-of-day timecode coincides, but it is not trusted on another day, so nothing is matched."""
    x, other = S.speech(70, R, 60), S.speech(70, R, 61)
    wav_card(lite, "SND", other)
    vj, vr = cam_card(lite, "CAM", mic(sl(x, 12.36, 15)), "10:00:12:09", creation="2020-07-01T10:00:12Z")
    avsync.sweep()
    e = link_of((vj, vr))
    assert e["links"] == [] and e["state"] in ("candidates", "unmatched"), e


def test_an_arriraw_mxf_is_a_video_by_its_container_not_by_its_width():
    arri = {"file": "A001C004.mxf", "technical": {"width": 0, "codec": "unknown", "readable": True, "audio": "pcm_s24le 1 ch", "raw_family": "arri"}}
    assert avsync.kind_of(arri) == "video"
    plain = {"file": "B.mxf", "technical": {"width": None, "codec": None, "readable": True, "audio": "pcm_s24le 1 ch"}}
    assert avsync.kind_of(plain) == "video"                                           # no tool named the codec, but it is a readable MXF with sound: picture
    assert avsync.kind_of({"file": "C.mxf", "technical": {"readable": False}}) == "other"
    assert avsync.kind_of({"file": "D.jpg", "technical": {"width": 100}}) == "other"       # a still stays a still
    assert avsync.kind_of({"file": "E.mov", "technical": {"width": 1920}}) == "video"


def test_gopro_max_insta360_and_garmin_originals_are_accepted(tmp_path):
    for ext in (".360", ".insv", ".glv", ".360".upper()):
        assert ext.lower() in syncplus.VIDEO_EXT and ext.lower() in meta.MEDIA_EXT
        p = tmp_path / ("GS010513" + ext)
        p.write_bytes(b"\0" * 64)
        got, why = syncplus.explicit_file(str(tmp_path), str(p))
        assert got is not None and why is None, (ext, why)
    q = tmp_path / "notes.txt"
    q.write_text("x")
    assert syncplus.explicit_file(str(tmp_path), str(q))[0] is None


def test_all_audio_tracks_of_an_arriraw_mxf_are_read_and_the_result_says_so(tmp_path):
    """Five mono tracks, only the fourth carries sound: reading the first stream alone hears nothing; the mix reads it."""
    ff = meta.tool("ffmpeg")
    if not ff:
        pytest.skip("no ffmpeg")
    out = str(tmp_path / "five.mov")
    cmd = [ff, "-v", "error", "-y"]
    for i in range(5):
        cmd += ["-f", "lavfi", "-i", ("sine=f=440:d=3" if i == 3 else "anullsrc=r=48000:cl=mono:d=3")]
    for i in range(5):
        cmd += ["-map", str(i)]
    cmd += ["-c:a", "pcm_s16le", "-ar", "48000", out]
    assert subprocess.run(cmd, capture_output=True).returncode == 0
    one = soundqc.decode_ffmpeg(out, 48000, True, tracks=0)
    five = soundqc.decode_ffmpeg(out, 48000, True, tracks=5)
    assert float(np.abs(one).max()) < 1e-3 and float(np.abs(five).max()) > 0.1
    streamed = np.concatenate(list(soundqc.stream_ffmpeg(out, 48000, tracks=5)))
    assert abs(len(streamed) - len(five)) <= 2 and float(np.abs(streamed).max()) > 0.1
    v = {"rel": "five.mov", "m": {"technical": {"audio": True, "audio_tracks": 5, "audio_channels": 5}}}
    assert avsync._audio_tracks(v) == 5
    assert avsync._audio_tracks({"rel": "s.mov", "m": {"technical": {"audio": True, "audio_tracks": 1, "audio_channels": 2}}}) == 0       # one stereo stream: the first stream, as before
    assert avsync._audio_tracks({"rel": "s.mov", "m": {"technical": {"audio": True, "audio_tracks": 2, "audio_channels": 4}}}) == 0       # two stereo streams: not 'one mono per mic'
