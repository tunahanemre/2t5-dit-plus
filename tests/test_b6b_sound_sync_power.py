"""Review batch B6b (2026-11-08): sound file reading, sync identity and confidence, Circled vs Flag, report and QC wording, the cost of the status call, Power saver gating."""
import os, struct, threading, types
import numpy as np
import pytest
from helpers_lite import lite
import avsynth as S
from dit import avsync, bwf, soundclip, soundqc, slate, columns, power, reports3, camprofile, db

R = 48000


# ---------------------------------------------------------------------------------------------------------------- reading files
def test_ndf_29_97_file_is_not_labelled_drop_frame(lite):
    x = S.speech(2, R, 3)
    secs = 108000 / (30000 / 1001)                                   # 01:00:00:00 non-drop at 29.97
    p = S.write_wav(os.path.join(lite.root, "ndf.wav"), x, R, 24, tc_samples=int(round(secs * R)), originator="Zoom F8", ixml={"TIMECODE_RATE": "30000/1001", "TIMECODE_FLAG": "NDF"})
    snd, _ = soundclip.describe(p, {}, qc=False)
    assert snd["drop"] is False and snd["tc_label"] == "01:00:00:00"
    p2 = S.write_wav(os.path.join(lite.root, "df.wav"), x, R, 24, tc_samples=int(round(secs * R)), originator="Zoom F8", ixml={"TIMECODE_RATE": "30000/1001", "TIMECODE_FLAG": "DF"})
    snd2, _ = soundclip.describe(p2, {}, qc=False)
    assert snd2["drop"] is True and ";" in snd2["tc_label"]


def _chunks_of(path):
    b = open(path, "rb").read()
    out, pos = {}, 12
    while pos + 8 <= len(b):
        cid, sz = struct.unpack("<4sI", b[pos:pos + 8])
        out[cid] = b[pos + 8:pos + 8 + sz]
        pos += 8 + sz + (sz & 1)
    return out


def _rf64(path, ch, metadata_after_data):
    def chunk(cid, body):
        return cid + struct.pack("<I", len(body)) + body + (b"\0" if len(body) & 1 else b"")
    data = ch[b"data"]
    ds64 = struct.pack("<QQQI", 0, len(data), len(data) // 6, 0)
    meta = chunk(b"bext", ch[b"bext"]) + chunk(b"iXML", ch[b"iXML"])
    body = b"WAVE" + chunk(b"ds64", ds64) + chunk(b"fmt ", ch[b"fmt "])
    audio = b"data" + struct.pack("<I", 0xFFFFFFFF) + data + (b"\0" if len(data) & 1 else b"")
    body += (audio + meta) if metadata_after_data else (meta + audio)
    open(path, "wb").write(b"RF64" + struct.pack("<I", 0xFFFFFFFF) + body)


@pytest.mark.parametrize("after", [False, True])
def test_rf64_keeps_recorder_identity_and_ixml_when_metadata_follows_the_audio(lite, after):
    x = S.speech(1, R, 3)
    src = S.write_wav(os.path.join(lite.root, "src.wav"), x, R, 24, tc_samples=36000 * R, originator="Sound Devices 833", originator_ref="SD1", ixml={"SCENE": "12A", "TAKE": "03"})
    p = os.path.join(lite.root, "big.wav")
    _rf64(p, _chunks_of(src), after)
    i = bwf.read(p)
    assert i["ok"] and i["rf64"] and i["bext"] and i["ixml"], i.get("problems")
    assert i["ixml"]["scene"] == "12A" and i["recorder"]["make"] == "Sound Devices" and i["start_seconds"] == 36000


@pytest.mark.parametrize("scene", ["WS", "FS", "NG", "ws", "12A"])
def test_scene_names_never_set_wild_falsestart_or_nogood(scene):
    ix = bwf.parse_ixml("<BWFXML><SCENE>%s</SCENE><TAKE>1</TAKE></BWFXML>" % scene)
    f = bwf.flags_from(ix)
    assert not f["wild"] and not f["falsestart"] and not f["nogood"]
    f2 = bwf.flags_from(bwf.parse_ixml("<BWFXML><SCENE>WS</SCENE><NOTE>false start, wild track</NOTE></BWFXML>"))
    assert f2["wild"] and f2["falsestart"]                                        # real notes still count


# ---------------------------------------------------------------------------------------------------------------- recorder identity and lanes
def _a(job, serial=None, unit=None, model="F8"):
    return {"job_id": job, "m": {"sound": {"recorder": {"make": "Zoom", "model": model, "serial": serial, "unit_id": unit}}}}


def test_per_file_originator_reference_is_not_a_recorder_identity():
    assert avsync.recorder_key(_a(1, unit="USZOOMF8-0001")) == avsync.recorder_key(_a(1, unit="USZOOMF8-0002"))
    assert avsync.recorder_key(_a(1, serial="A1")) != avsync.recorder_key(_a(1, serial="B2"))
    assert avsync._unit_known(avsync.recorder_key(_a(1, serial="A1"))) and not avsync._unit_known(avsync.recorder_key(_a(1)))


def _tc_sound(lite, name, tc_label, serial=None, date="2026-11-07", dur=8, seed=3):
    d = os.path.join(lite.root, name)
    S.write_wav(os.path.join(d, "S.WAV"), S.speech(dur, R, seed), R, 24, tc_samples=S.tc_samples_of(tc_label, 25), originator="Zoom F8", originator_ref="REF" + name, date=date, time="10:00:00",
                ixml={"TIMECODE_RATE": "25/1", **({"USER": {"SERIAL": serial}} if serial else {})})
    return S.make_job(d, name, ["S.WAV"]), "S.WAV"


def _silent_video(lite, name, tc_label="10:00:02:00", creation="2026-11-07T10:00:02", dur=5):
    d = os.path.join(lite.root, name)
    S.make_video(os.path.join(d, "V.mov"), None, R, 25, tc_label, creation, dur=dur, has_audio=False)
    return S.make_job(d, name, ["V.mov"]), "V.mov"


def test_two_same_model_recorders_without_serial_each_get_a_lane(lite):
    _tc_sound(lite, "UA", "10:00:00:00", seed=3)
    _tc_sound(lite, "UB", "10:00:00:00", seed=4)
    vk = _silent_video(lite, "CAM")
    avsync.sweep()
    e = avsync.effective_all()[vk]
    assert len(e["links"]) == 2 and sorted(l["lane"] for l in e["links"]) == [1, 2] and e["cands"] == []


def test_same_serial_overlapping_files_stay_one_recorder(lite):
    _tc_sound(lite, "UA", "10:00:00:00", serial="SN1", seed=3)
    _tc_sound(lite, "UB", "10:00:00:00", serial="SN1", seed=4)
    vk = _silent_video(lite, "CAM")
    avsync.sweep()
    e = avsync.effective_all()[vk]
    assert len(e["links"]) == 1                                                   # one unit cannot record two overlapping files: the weaker one is a candidate


def test_yesterdays_sound_with_the_same_clock_time_is_not_paired(lite):
    _tc_sound(lite, "Y", "10:00:00:00", date="2026-11-08")
    vk = _silent_video(lite, "CAM", creation="2026-11-09T10:00:02")
    avsync.sweep()
    e = avsync.effective_all()[vk]
    assert e["links"] == [] and e["state"] != "matched"
    _tc_sound(lite, "T", "10:00:00:00", date="2026-11-09", seed=5)
    avsync.sweep()
    assert len(avsync.effective_all()[vk]["links"]) == 1


# ---------------------------------------------------------------------------------------------------------------- hand pairing
def test_a_hand_pair_with_no_evidence_is_not_presented_as_synced(lite):
    wj, wr = _tc_sound(lite, "W", "10:00:00:00")
    d = os.path.join(lite.root, "CAM")
    S.make_video(os.path.join(d, "V.mov"), None, R, 25, None, "2026-11-07T09:00:00", dur=4, has_audio=False)
    vj = S.make_job(d, "CAM", ["V.mov"])
    lk = avsync.pair(vj, "V.mov", wj, wr)
    assert lk["a_at_v0"] == 0 and lk["confidence"] < 0.5 and lk["no_evidence"] is True and any("Check it by ear" in n for n in lk["notes"])
    info = avsync.link_index()["video"][(vj, "V.mov")]["links"][0]
    assert info["no_evidence"] is True and info["confidence"] < 0.5
    n = avsync.nudge(vj, "V.mov", wj, wr, delta_frames=5)                         # a person sets it by ear: no longer unknown
    assert n["confidence"] == 1.0 and not n.get("no_evidence") and not any("No offset" in x for x in n["notes"])


# ---------------------------------------------------------------------------------------------------------------- Circled vs Flag
def test_flag_is_not_a_circled_take_and_a_person_can_override_the_recorder():
    flagged = {"user": {"flag": {"v": True, "ts": "1", "by": 0}}}
    assert slate.circled(flagged) is False
    assert slate.circled({"user": {"circled": {"v": True, "ts": "1", "by": 0}}}) is True
    rec = {"sound": {"flags": {"circled": True}}}
    assert slate.circled(rec) is True                                             # recorder circled, nobody typed anything
    assert slate.circled({**rec, "user": {"circled": {"v": False, "ts": "1", "by": 0}}}) is False   # the typed value wins, so it can be cleared
    c = {"meta": {**rec, **flagged}}
    assert columns.COLS["Flag"](c, []) == "flagged" and columns.COLS["Circled"](c, []) == "circled"
    assert columns.COLS["Circled"]({"meta": flagged}, []) == "" and columns.COLS["Flag"]({"meta": {}}, []) == ""
    assert slate.clean("circled", "yes") is True and "circled" in slate.SHARED_WITH_PAIR and "circled" in avsync.SHARED_FIELDS


# ---------------------------------------------------------------------------------------------------------------- QC wording and columns
def _info(float_=False):
    return {"ok": True, "format": {"float": float_, "rate": R}, "problems": [], "flags": {}}


def _trk(name, peak, clipped, dead=False):
    return {"ch": 1, "name": name, "peak_db": peak, "rms_db": -20.0, "lufs": -23.0, "clipped": clipped, "dead": dead}


def test_float_file_over_zero_is_not_clipping_and_one_sample_is_not_a_bad_clip():
    ch = soundqc.chips(_info(True), [_trk("Boom", 3.5, 10)], R)
    assert [c["id"] for c in ch if c["id"] in ("clipping", "over0")] == ["over0"] and ch[0]["level"] == "warn"
    one = soundqc.chips(_info(), [_trk("Boom", 0.0, 1)], R)
    assert not any(c["id"] == "clipping" for c in one) and any(c["id"] == "touches0" and c["level"] == "warn" and "1 sample" in c["text"] for c in one)
    many = soundqc.chips(_info(), [_trk("Boom", 0.0, 50)], R)
    assert any(c["id"] == "clipping" and c["level"] == "bad" and "50 samples" in c["text"] for c in many)


def test_lufs_column_names_each_track_and_marks_dead_ones():
    tr = [{"ch": 1, "name": "Boom", "lufs": -23.1, "dead": False}, {"ch": 2, "name": "Lav", "lufs": -120.0, "dead": True}, {"ch": 3, "name": "Mix", "lufs": -22.9, "dead": False}]
    assert columns._lufs({"meta": {"sound": {"tracks": tr}}}, []) == "Boom -23.1, Lav -, Mix -22.9"


def test_external_audio_figure_follows_the_sync_result_not_a_repeating_timecode():
    vid = {"job": {"id": 7}, "rel": "A.mov", "tech": {"timecode": "10:00:00:00", "fps": 25}, "dur": 10.0}
    aud = [{"tech": {"timecode": "10:00:02:00", "fps": 25}, "dur": 30.0}]
    assert reports3._external_audio(vid, aud) is True                              # no sync result yet: the timecode overlap is all there is
    assert reports3._external_audio(vid, aud, {(7, "A.mov"): {"links": []}}) is False   # the matching looked and found nothing (another day)
    assert reports3._external_audio(vid, aud, {(7, "A.mov"): {"links": [{"x": 1}]}}) is True


# ---------------------------------------------------------------------------------------------------------------- cost of the status call
def test_effective_result_is_cached_until_the_table_changes_and_counts_camera_wavs(lite):
    link = {"ajob": 1, "arel": "a.wav", "method": "camera-wav", "recorder": "r", "seg": [0, 1]}
    avsync.put("auto", (5, "V.mov"), "matched", [link], [], "s1")
    first = avsync.effective_cached()
    assert avsync.effective_cached() is first                                      # no new row: the same object, no table read
    assert avsync.camera_wav_count(5) == 1 and camprofile.camera_wavs_linked(5) == 1 and avsync.camera_wav_count(6) == 0
    avsync.put("auto", (6, "W.mov"), "matched", [dict(link, method="timecode")], [], "s2")
    second = avsync.effective_cached()
    assert second is not first and (6, "W.mov") in second and avsync.camera_wav_count(6) == 0
    avsync.put("manual", (5, "V.mov"), "unmatched", [], [], "", note="unpaired")
    assert avsync.camera_wav_count(5) == 0 and avsync.effective_cached()[(5, "V.mov")]["locked"] is True


# ---------------------------------------------------------------------------------------------------------------- Power saver
@pytest.fixture
def low_battery(lite, monkeypatch):
    monkeypatch.setattr(power, "FAKE", {"has_battery": True, "ac": False, "charging": False, "low_power_mode": False, "minutes_remaining": 40, "pct": 10})
    power._cache["v"] = None
    power._state["unplugged_at"] = None
    power.set_settings(on=True)
    yield
    power._cache["v"] = None


def test_light_work_waits_below_the_light_floor_and_runs_in_background_priority(low_battery):
    assert power.gate(light=True)[0] is False
    stop = threading.Event(); stop.set()
    assert power.wait_light(stop, poll=0.01) is False                              # asked to stop while waiting
    argv = power.bg(["/usr/bin/true"])
    assert argv[-1] == "/usr/bin/true" and (argv[:2] == [power.TASKPOLICY, "-b"] or not os.access(power.TASKPOLICY, os.X_OK))


def test_sound_sync_worker_defers_the_waveform_work_below_the_floor(low_battery, monkeypatch):
    calls = []
    stop = threading.Event()

    def fake_sweep(project_id=None, audio_ok=True, limit=50, clips=None):
        calls.append(audio_ok)
        w.stop()
        return 0
    monkeypatch.setattr(avsync, "sweep", fake_sweep)
    w = avsync.Worker(types.SimpleNamespace(live=True, running={}))
    avsync._wake.set()
    w.run()
    assert calls == [False]
    power.FAKE["pct"] = 50
    power._cache["v"] = None
    calls.clear(); w.stop_ev.clear(); avsync._wake.set()
    w.run()
    assert calls == [True]
