"""Sound / video matching: timecode, BWF/iXML, waveform alignment to the sample, drift, no false pairs, live re-matching, many-to-many, sequential + parallel
recorders, manual lock. Real media (ffmpeg), the real probe / clipmeta / bwf / avsync code; only the offload itself is skipped (rows are seeded)."""
import json, os
import numpy as np
import pytest
from helpers_lite import lite
import avsynth as S
from dit import db, avsync, bwf, tc, slate, api

R = 48000


def mic(x, seed=5, gain=0.6):
    """What a camera microphone makes of the same sound: quieter, a little duller, with its own noise."""
    rng = np.random.default_rng(seed)
    y = np.convolve(x, np.ones(4) / 4, mode="same") * gain + rng.standard_normal(len(x)).astype(np.float32) * 0.01
    return y.astype(np.float32)


def sl(x, t0, dur):
    return x[int(round(t0 * R)):int(round((t0 + dur) * R))]


def build(lite, dirname, files):
    root = os.path.join(lite.root, dirname)
    return root


def wav_card(lite, name, x, tc_label="10:00:00:00", fps=25, serial="SN100", scene="5", take="1", extra=None, ch=4, **kw):
    """A sound card: one poly WAV whose channel 1 is the boom (x) and the rest quieter variants."""
    d = os.path.join(lite.root, name)
    data = np.stack([x] + [mic(x, 10 + i, 0.3) for i in range(ch - 1)], axis=1)
    S.write_wav(os.path.join(d, "SOUND", "S%s.WAV" % name), data, R, 24, tc_samples=S.tc_samples_of(tc_label, fps), originator="Sound Devices 833", originator_ref="USSDV" + serial,
                ixml={"SCENE": scene, "TAKE": take, "TAPE": "R1", "NOTE": "boom + lavs", "USER": {"SERIAL": serial}, "TIMECODE_RATE": "%d/1" % fps}, tracks=["Boom", "Lav1", "Lav2", "Mix"][:ch],
                date="2026-11-07", time="10:00:00", **kw)
    return S.make_job(d, name, ["SOUND/S%s.WAV" % name]), "SOUND/S%s.WAV" % name


def cam_card(lite, name, audio, tc_label="10:00:12:09", fps=25, creation="2026-11-07T10:00:12Z", **kw):
    d = os.path.join(lite.root, name)
    S.make_video(os.path.join(d, "CLIP.mov"), audio, R, fps, tc_label, creation, **kw)
    return S.make_job(d, name, ["CLIP.mov"]), "CLIP.mov"


def link_of(vk):
    return avsync.effective_all()[vk]


def test_timecode_math():
    assert tc.label_to_frames("01:00:00:00", 25) == 90000
    assert tc.frames_to_label(90000, 25) == "01:00:00:00"
    # 23.976: label counts at 24, real time at 24000/1001
    assert abs(tc.label_to_seconds("10:00:00:00", 23.976) - 36036.0) < 1e-6
    # drop frame: 00:01:00;02 is frame 1800 (frames 00 and 01 of the minute are skipped)
    assert tc.label_to_frames("00:01:00;02", 29.97) == 1800 and tc.frames_to_label(1800, 29.97, True) == "00:01:00;02"
    assert tc.label_to_frames("00:10:00;00", 29.97) == 17982 and tc.frames_to_label(17982, 29.97, True) == "00:10:00;00"
    assert tc.parse("junk") is None


def test_bwf_reader_poly_ixml_and_damage(lite):
    x = S.speech(3, R)
    p = S.write_wav(os.path.join(lite.root, "p.wav"), np.stack([x, x * .5, x * .2], 1), R, 24, tc_samples=36000 * R, originator="ZOOM F8", originator_ref="ZF8123", date="2026-11-07", time="10:00:00",
                    ixml={"SCENE": "12A", "TAKE": "03", "TAPE": "R2", "NOTE": "wild track, airplane", "CIRCLED": "TRUE", "TIMECODE_RATE": "25/1", "USER": {"SERIAL": "F8-0042"}}, tracks=["Boom", "Lav A", "Mix"])
    i = bwf.read(p)
    assert i["ok"] and not i["problems"] and i["format"]["channels"] == 3 and i["format"]["rate"] == R and i["format"]["bits"] == 24
    assert i["frames"] == len(x) and i["tc_source"] == "bext" and i["tc_samples"] == 36000 * R and i["start_seconds"] == 36000.0
    assert i["ixml"]["scene"] == "12A" and i["ixml"]["take"] == "03" and i["ixml"]["circled"] is True and [t["name"] for t in i["ixml"]["tracks"]] == ["Boom", "Lav A", "Mix"]
    assert i["flags"]["wild"] and i["flags"]["circled"] and not i["flags"]["roomtone"]
    assert i["recorder"]["make"] == "Zoom" and i["recorder"]["model"] == "F8" and i["recorder"]["serial"] == "F8-0042"
    full = os.path.getsize(p)
    t = bwf.read(S.write_wav(os.path.join(lite.root, "t.wav"), x, R, 24, tc_samples=0, truncate_to=200000))
    assert t["ok"] and t["truncated"] and "truncated" in t["problems"][0]
    u = bwf.read(S.write_wav(os.path.join(lite.root, "u.wav"), x, R, 24, unfinalized=True))
    assert u["truncated"] and "finalized" in u["problems"][0]
    assert not bwf.read(os.path.join(lite.root, "p.wav.nope"))["ok"]


def test_timecode_pair_is_frame_exact_and_confirmed_by_waveform(lite):
    x = S.speech(70, R, 1)
    wj, wr = wav_card(lite, "SND", x)
    t0 = 309 / 25.0                                                    # video starts at 10:00:12:09
    vj, vr = cam_card(lite, "CAM", mic(sl(x, t0, 20)), "10:00:12:09")
    assert avsync.sweep() == 1
    e = link_of((vj, vr))
    assert e["state"] == "matched" and len(e["links"]) == 1
    lk = e["links"][0]
    assert lk["method"] == "timecode+waveform" and lk["confidence"] >= 0.97
    assert abs(lk["a_at_v0"] - round(t0 * R)) <= 1                       # sample exact
    assert abs(lk["offset_frames"] - 309) < 0.01
    assert avsync.sweep() == 0                                           # nothing changed: nothing re-evaluated


def test_timecode_wrong_by_a_known_amount_the_waveform_wins(lite):
    x = S.speech(70, R, 2)
    wj, wr = wav_card(lite, "SND", x)
    t0 = 12.36
    vj, vr = cam_card(lite, "CAM", mic(sl(x, t0, 20)), "10:00:20:00")      # the camera clock is 7.64 s out
    avsync.sweep()
    lk = link_of((vj, vr))["links"][0]
    assert lk["method"] == "waveform" and abs(lk["a_at_v0"] - round(t0 * R)) <= 1
    assert any("timecode was off by" in n for n in lk["notes"])


def test_no_timecode_at_all_found_by_time_and_waveform(lite):
    x = S.speech(70, R, 3)
    wj, wr = wav_card(lite, "SND", x)
    vj, vr = cam_card(lite, "CAM", mic(sl(x, 33.2, 15)), tc_label=None)
    avsync.sweep()
    e = link_of((vj, vr))
    assert e["state"] == "matched"
    assert e["links"][0]["method"] == "waveform" and abs(e["links"][0]["a_at_v0"] - round(33.2 * R)) <= 1


def test_a_wav_that_belongs_to_no_clip_makes_no_false_pair(lite):
    x = S.speech(70, R, 4)
    other = S.speech(70, R, 99)
    wj, wr = wav_card(lite, "SND", other)
    vj, vr = cam_card(lite, "CAM", mic(sl(x, 12.36, 15)), "03:00:00:00", creation="2026-11-07T10:00:00Z")   # same hour, different sound, different timecode
    avsync.sweep()
    e = link_of((vj, vr))
    assert e["links"] == [] and e["state"] in ("candidates", "unmatched")
    # and the unmatched list says so, with the candidates that were considered
    un = avsync.unmatched()
    assert any(u["rel"] == vr for u in un["video"]) and any(u["rel"] == wr for u in un["sound"])


def test_ntsc_23976_case(lite):
    fps = 23.976
    x = S.speech(70, R, 5)
    wj, wr = wav_card(lite, "SND", x, tc_label="10:00:00:00", fps=fps)
    t0 = 296 * 1001 / 24000.0                                              # 10:00:12:08 at 23.976
    vj, vr = cam_card(lite, "CAM", mic(sl(x, t0, 15)), "10:00:12:08", fps=fps)
    avsync.sweep()
    lk = link_of((vj, vr))["links"][0]
    assert lk["method"] == "timecode+waveform" and abs(lk["a_at_v0"] - 592592) <= 1


def test_long_take_drift_is_measured_and_flagged(lite):
    """A 150 s take where the camera lost 2 frames of audio half-way (a clock slip): start and end both match, 2 frames apart -> flagged."""
    dur = 150
    x = S.speech(dur + 10, R, 6)
    wj, wr = wav_card(lite, "SND", x)
    cam = mic(sl(x, 5.0, dur))
    cut = 75 * R
    cam = np.concatenate([cam[:cut], cam[cut + int(0.08 * R):]])
    vj, vr = cam_card(lite, "CAM", cam, "10:00:05:00", creation="2026-11-07T10:00:05Z")
    avsync.sweep()
    lk = link_of((vj, vr))["links"][0]
    assert lk.get("drift_flag") is True and 1.6 < abs(lk["drift_frames"]) < 2.4, lk


def test_a_small_real_clock_drift_is_measured_but_not_flagged(lite):
    """60 ppm (a normal crystal difference) over 150 s = 9 ms = 0.2 frame: reported, below the 1 frame flag."""
    dur = 150
    x = S.speech(dur + 10, R, 16)
    wj, wr = wav_card(lite, "SND", x)
    cam = mic(sl(x, 5.0, dur))
    cam = np.interp(np.arange(len(cam)) * (1 + 60e-6), np.arange(len(cam)), cam).astype(np.float32)
    vj, vr = cam_card(lite, "CAM", cam, "10:00:05:00", creation="2026-11-07T10:00:05Z")
    avsync.sweep()
    lk = link_of((vj, vr))["links"][0]
    assert lk["method"] == "timecode+waveform" and lk["drift_flag"] is False and 0.05 < abs(lk["drift_frames"]) < 0.5, lk


def test_live_order_independence_and_rematch_after_a_slate_edit(lite):
    x = S.speech(70, R, 7)
    t0 = 12.36
    # the video arrives first: nothing to match yet
    vj, vr = cam_card(lite, "CAM", None, "10:00:12:09", dur=15, has_audio=False)
    avsync.sweep()
    assert link_of((vj, vr))["state"] == "unmatched"
    # then two takes of sound from the same recorder, both overlapping in time code; the first one is chosen by default
    w1, r1 = wav_card(lite, "SNDA", x, scene="5", take="1")
    w2, r2 = wav_card(lite, "SNDB", x, scene="5", take="2")
    avsync.sweep()
    e = link_of((vj, vr))
    assert e["state"] == "matched" and len(e["links"]) == 1
    first = (e["links"][0]["ajob"], e["links"][0]["arel"])
    other = (w2, r2) if first == (w1, r1) else (w1, r1)
    want_take = "2" if first == (w1, r1) else "1"
    # a person types scene 5 take N on the video: the other WAV now wins, by itself
    slate.set_fields(vj, vr, {"scene": "5", "take": want_take})
    avsync.sweep()
    e2 = link_of((vj, vr))
    assert (e2["links"][0]["ajob"], e2["links"][0]["arel"]) == other and e2["links"][0]["evidence"]["slate"] == 0.8
    # a timecode fix on the video moves the offset, again with no button
    before = e2["links"][0]["a_at_v0"]
    slate.set_fields(vj, vr, {"tc": "10:00:13:09"})
    avsync.sweep()
    assert link_of((vj, vr))["links"][0]["a_at_v0"] - before == R * 1


def test_one_wav_across_three_clips_and_ab_cameras_share_it(lite):
    x = S.speech(120, R, 8)
    wj, wr = wav_card(lite, "SND", x)
    clips = []
    for i, (t0, cam) in enumerate([(5.0, "A"), (30.0, "A"), (60.0, "A"), (30.0, "B")]):
        tcl = tc.seconds_to_label(t0, 25)
        tcl = "10:%02d:%02d:%02d" % (0, int(t0) // 60, int(t0) % 60) + ":00"
        tcl = "10:00:%02d:00" % int(t0)
        clips.append(cam_card(lite, "CAM%d" % i, mic(sl(x, t0, 12), 20 + i), tcl, creation="2026-11-07T10:00:%02dZ" % int(t0 % 60)) + (t0,))
    avsync.sweep()
    for vj, vr, t0 in clips:
        e = link_of((vj, vr))
        assert e["state"] == "matched" and (e["links"][0]["ajob"], e["links"][0]["arel"]) == (wj, wr), (vr, e)
        assert abs(e["links"][0]["a_at_v0"] - round(t0 * R)) <= 1
    idx = avsync.link_index()
    s = idx["sound"][(wj, wr)]
    assert len(s["links"]) == 4 and s["state"] == "matched"
    assert len({l["group"] for l in s["links"]}) == 1 and len({l["pair"] for l in s["links"]}) == 4     # one colour per WAV, one id per pair


def test_sequential_split_recorders_and_parallel_recorders_with_ab_cam(lite):
    """One 90 s take. The boom recorder split its file: 0-40 s and 44-90 s (a 4 s gap). A second recorder (lav) ran the whole time, with its own offset. Cameras A and B both see all of it."""
    x = S.speech(100, R, 9)
    lav = mic(x, 31, 0.8)                                             # what the second recorder heard
    b1, br1 = wav_card(lite, "BOOM1", sl(x, 0, 40), "10:00:00:00", serial="BOOMSN")
    b2, br2 = wav_card(lite, "BOOM2", sl(x, 44, 46), "10:00:44:00", serial="BOOMSN")
    lv, lr = wav_card(lite, "LAV", sl(lav, 0.52, 90), "10:00:00:13", serial="LAVSN", ch=2)                 # started 0.52 s late
    cams = []
    for n, seed in (("CAMA", 40), ("CAMB", 41)):
        cams.append(cam_card(lite, n, mic(sl(x, 0, 90), seed), "10:00:00:00", creation="2026-11-07T10:00:00Z"))
    avsync.sweep()
    for vj, vr in cams:
        e = link_of((vj, vr))
        lks = e["links"]
        assert e["state"] == "matched" and len(lks) == 3, [(l["aname"], l["method"]) for l in lks]
        by = {l["arel"]: l for l in lks}
        assert by[br1]["lane"] == by[br2]["lane"] != by[lr]["lane"]                       # sequential: one lane; parallel: its own lane
        assert by[br1]["seq"] == 1 and by[br2]["seq"] == 2 and abs(by[br2]["gap_before_s"] - 4.0) < 0.05
        assert abs(by[br2]["a_at_v0"] + 44 * R) <= 1 + 0 and abs(by[br1]["a_at_v0"]) <= 1          # offsets are each file's own: where the clip starts inside it (negative = file starts later)
        assert abs(by[lr]["a_at_v0"] - round(-0.52 * R)) <= 1                                       # the lav started 0.52 s into the take: its own offset, found by the waveform
        assert by[lr]["method"] in ("timecode+waveform", "waveform") and all(l["confidence"] >= 0.5 for l in lks)
    idx = avsync.link_index()
    assert len(idx["sound"][(b1, br1)]["links"]) == 2 and len(idx["sound"][(lv, lr)]["links"]) == 2


def test_manual_choice_is_locked_against_auto_runs(lite):
    x = S.speech(70, R, 11)
    wj, wr = wav_card(lite, "SND", x)
    vj, vr = cam_card(lite, "CAM", mic(sl(x, 12.36, 15)), "10:00:12:09")
    avsync.sweep()
    auto = link_of((vj, vr))["links"][0]
    # the person nudges the offset by 3 frames
    nl = avsync.nudge(vj, vr, wj, wr, delta_frames=3)
    assert nl["a_at_v0"] == auto["a_at_v0"] + round(3 / 25 * R) and nl["method"].startswith("manual")
    # new evidence arrives (a better sound file, a slate edit, a timecode fix): the lock holds
    w2, r2 = wav_card(lite, "SND2", x, scene="9", take="9")
    slate.set_fields(vj, vr, {"scene": "9", "take": "9"})
    for _ in range(3):
        avsync.sweep()
    e = link_of((vj, vr))
    assert e["locked"] and e["links"][0]["a_at_v0"] == nl["a_at_v0"] and (e["links"][0]["ajob"], e["links"][0]["arel"]) == (wj, wr) and len(e["links"]) == 1
    # unpair is a manual choice too: stays unpaired
    avsync.unpair(vj, vr)
    avsync.sweep()
    assert link_of((vj, vr))["links"] == [] and link_of((vj, vr))["locked"]
    # re-pair by hand to the other WAV (offset worked out), then release: auto takes over again
    lk = avsync.pair(vj, vr, w2, r2, replace=True)
    assert abs(lk["a_at_v0"] - round(12.36 * R)) <= 1
    avsync.release(vj, vr)
    avsync.sweep()
    e = link_of((vj, vr))
    assert not e["locked"] and e["state"] == "matched"


def test_link_info_is_in_the_library_payload_both_ways(lite):
    x = S.speech(70, R, 12)
    wj, wr = wav_card(lite, "SND", x)
    vj, vr = cam_card(lite, "CAM", mic(sl(x, 12.36, 15)), "10:00:12:09")
    avsync.sweep()
    rows = {(c["job_id"], c["rel"]): c for c in api.library()}
    v, a = rows[(vj, vr)], rows[(wj, wr)]
    assert v["kind"] == "video" and a["kind"] == "sound"
    assert v["link"]["state"] == "matched" and v["link"]["links"][0]["other"]["name"] == "SSND.WAV"
    assert a["link"]["state"] == "matched" and a["link"]["links"][0]["other"]["name"] == "CLIP.mov"
    assert v["link"]["links"][0]["pair"] == a["link"]["links"][0]["pair"] and v["link"]["links"][0]["method"] == "timecode+waveform"
    assert a["sound"]["rate"] == R and a["sound"]["tracks"][0]["name"] == "Boom" and a["sound"]["ixml"]["scene"] == "5"


def test_a_sync_toggle_off_does_nothing(lite):
    db.set_setting("sync_sound", False)
    x = S.speech(40, R, 13)
    wav_card(lite, "SND", x)
    vj, vr = cam_card(lite, "CAM", mic(sl(x, 12.36, 10)), "10:00:12:09")
    assert avsync.sweep() == 0 and avsync.effective_all() == {}


def _within(secs, fn):
    """Run fn in a thread; fail (instead of hanging the suite) when it does not finish in `secs`."""
    import threading
    box = {}
    t = threading.Thread(target=lambda: box.update(r=fn()), daemon=True)
    t.start(); t.join(secs)
    assert not t.is_alive(), "did not finish within %s s (infinite loop)" % secs
    return box["r"]


def test_sound_env_finishes_and_keeps_the_time_base_when_the_last_block_is_under_one_bin(tmp_path):
    """A WAV whose frame count leaves a tail of under 48 frames after the last full block used to loop forever (pos never advanced)."""
    for k, frames in enumerate((960000 + 17, 960000 + 47, 960000 + 48, 1920000 + 32, 4047872, 5000)):    # tails 17, 47, 0, 0..., 32 (the real GoPro WAV), a tiny file
        x = S.speech(frames / R + 1, R, 30 + k)[:frames]
        p = S.write_wav(str(tmp_path / ("w%d.wav" % k)), np.stack([x, x * 0.5], axis=1), R, 16)
        a = {"m": {"sound": {"rate": R}, "checksum": {"value": "env-tail-%d" % k}}}
        env = _within(30, lambda: avsync.sound_env(a, p))
        assert len(env) == frames // 48, (frames, len(env))                       # bin i is exactly frames 48i .. 48i+47: the tail under 1 ms is dropped
        pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").astype(np.float64) / 32768
        pcm2 = (np.clip(x * 0.5, -1, 1) * 32767).astype("<i2").astype(np.float64) / 32768
        want_last = (np.abs(pcm[(frames // 48 - 1) * 48:frames // 48 * 48]) + np.abs(pcm2[(frames // 48 - 1) * 48:frames // 48 * 48])).mean() / 2
        assert abs(float(env[-1]) - want_last) < 1e-4, (frames, float(env[-1]), want_last)       # the last full bin carries the right samples, not shifted by the tail
        assert abs(float(env[0]) - (np.abs(pcm[:48]) + np.abs(pcm2[:48])).mean() / 2) < 1e-4


def test_sound_env_with_a_small_read_cap_equals_the_uncapped_envelope(tmp_path, monkeypatch):
    """A read the size cap makes short ends inside a bin: the next read starts at that bin, so the bin count and every value match the uncapped read."""
    from dit import soundqc
    frames = R * 4 + 29
    x = S.speech(frames / R + 1, R, 77)[:frames]
    p = S.write_wav(str(tmp_path / "cap.wav"), np.stack([x, x * 0.5], axis=1), R, 16)
    want = _within(30, lambda: avsync.sound_env({"m": {"sound": {"rate": R}, "checksum": {"value": "cap-full"}}}, p))
    assert len(want) == frames // 48
    monkeypatch.setattr(soundqc, "READ_CAP", 4 * 1001)                               # 1001 frames per read: not a multiple of the 48-frame bin
    got = _within(30, lambda: avsync.sound_env({"m": {"sound": {"rate": R}, "checksum": {"value": "cap-small"}}}, p))
    assert len(got) == len(want)
    assert np.allclose(got, want, atol=1e-6)


def test_a_clip_longer_than_its_wav_uses_the_overlap_and_a_tiny_wav_says_too_short(tmp_path, monkeypatch):
    """The GoPro chapter shape: an 18.72 s clip against an 18.688 s WAV that starts 96 ms after the picture. It used to return None (no result at all)."""
    x = S.speech(20, R, 41)
    off = 4606                                                       # WAV sample 0 = picture 0.0960 s: the engine's offset is -4606
    cam = mic(x[:int(18.72 * R)])
    wavx = x[off:off + int(18.688 * R)]
    p = S.write_wav(str(tmp_path / "gh03.wav"), np.stack([wavx, wavx * 0.5], axis=1), R, 16)
    monkeypatch.setattr(avsync, "camera_stream", lambda v, path, rate: iter([cam[i:i + (1 << 20)] for i in range(0, len(cam), 1 << 20)]))
    v = {"rel": "GH03.MP4", "m": {"technical": {"audio": True, "fps": 50.0, "duration": 18.72}}}
    a = {"m": {"sound": {"rate": R}, "checksum": {"value": "gh03"}}}
    r = _within(60, lambda: avsync.wave_align(v, "x.mp4", a, p))
    assert r is not None and not r.get("too_short")
    assert abs(r["a_at_v0"] - (-off)) <= 1 and r["conf"] >= avsync.MATCH_MIN, r
    # a sound file too short to hold even the minimum window: a named result, not None
    tiny = S.write_wav(str(tmp_path / "tiny.wav"), x[:int(2.5 * R)], R, 16)
    a2 = {"m": {"sound": {"rate": R}, "checksum": {"value": "tiny"}}}
    r2 = _within(30, lambda: avsync.wave_align(v, "x.mp4", a2, tiny))
    assert r2 is not None and r2["too_short"] is True and r2["conf"] == 0.0 and "too short" in r2["note"]
