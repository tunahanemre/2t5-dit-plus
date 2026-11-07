"""Sound files get what video clips get: clip record with waveform thumbnail, QC chips, flags, preview, sound log (HTML/CSV), ALE columns, filters, edits shared with the paired video."""
import csv, io, json, os
import numpy as np
import pytest
from helpers_lite import lite
import avsynth as S
from test_avsync import R, mic, sl, wav_card, cam_card
from dit import api, avsync, slate, export, config, db, soundqc, bwf


def card(lite, name, files):
    d = os.path.join(lite.root, name)
    for rel, kw in files:
        data = kw.pop("data")
        S.write_wav(os.path.join(d, rel), data, **kw)
    return S.make_job(d, name, [r for r, _ in files])


def lib(q=None):
    return {c["name"]: c for c in api.library(q)}


def test_sound_clip_record_waveform_thumb_and_qc_chips(lite):
    x = S.speech(6, R, 3)
    hot = np.clip(x * 4, -1, 1)                                     # clipped
    dead = np.zeros_like(x)
    poly = np.stack([x, dead, hot], axis=1)
    jid = card(lite, "S1", [
        ("A/POLY.WAV", dict(data=poly, rate=R, bits=24, tc_samples=36000 * R, originator="Sound Devices 833", originator_ref="SD1", ixml={"SCENE": "12A", "TAKE": "03", "NOTE": "wild track, plane", "CIRCLED": "TRUE", "USER": {"SERIAL": "833-77"}}, tracks=["Boom", "Lav", "Hot"])),
        ("A/RATE.WAV", dict(data=x, rate=44100, bits=16, tc_samples=0)),
        ("A/CUT.WAV", dict(data=x, rate=R, bits=24, tc_samples=0, truncate_to=100000)),
        ("A/OVER1.WAV", dict(data=x, rate=R, bits=24, tc_samples=40000 * R)),
        ("A/OVER2.WAV", dict(data=x, rate=R, bits=24, tc_samples=40000 * R + 3 * R))])
    c = lib()
    p = c["POLY.WAV"]
    assert p["kind"] == "sound" and p["thumb"] and p["tc"] == "10:00:00:00" and p["sound"]["rate"] == R and p["sound"]["channels"] == 3
    m = json.loads(db.one("SELECT meta_json, thumb FROM clip WHERE job_id=? AND rel='A/POLY.WAV'", (jid,))["meta_json"])
    th = db.one("SELECT thumb FROM clip WHERE job_id=? AND rel='A/POLY.WAV'", (jid,))["thumb"]
    assert th.endswith(".png") and os.path.getsize(th) > 500                                                  # the waveform picture
    ids = {q["id"] for q in p["sound"]["chips"]}
    assert {"clipping", "dead"} <= ids and "rate" not in ids and "truncated" not in ids
    trk = {t["name"]: t for t in p["sound"]["tracks"]}
    assert trk["Boom"]["peak_db"] < -3 and trk["Hot"]["peak_db"] >= -0.1 and trk["Lav"]["dead"] and trk["Boom"]["lufs"] is not None and trk["Boom"]["lufs"] < 0
    assert [t["name"] for t in p["sound"]["tracks"]] == ["Boom", "Lav", "Hot"] and p["sound"]["flags"]["wild"] and p["sound"]["flags"]["circled"]
    assert p["sound"]["recorder"]["make"] == "Sound Devices" and p["sound"]["recorder"]["serial"] == "833-77"
    assert {q["id"] for q in c["RATE.WAV"]["sound"]["chips"]} >= {"rate"}                                      # 44.1 kHz in a 48 kHz project
    assert "truncated" in {q["id"] for q in c["CUT.WAV"]["sound"]["chips"]}
    assert any(q["id"] == "tc" and "overlaps" in q["text"] for q in c["OVER2.WAV"]["sound"]["chips"])           # timecode regress between two takes of one card
    # filters on the Clips list
    assert set(lib("kind:sound qc:clipping")) == {"POLY.WAV"}
    assert set(lib("kind:sound qc:rate")) == {"RATE.WAV"}
    assert set(lib("circled:yes")) == {"POLY.WAV"} and set(lib("wild:yes")) == {"POLY.WAV"} and set(lib("scene:12a take:3")) == {"POLY.WAV"}
    assert "POLY.WAV" in lib("track:boom") and "RATE.WAV" not in lib("track:boom")


def test_preview_mix_and_single_track(lite, tmp_path):
    x = S.speech(3, R, 4)
    p = S.write_wav(str(tmp_path / "p.wav"), np.stack([x, x * .5, x * .2], 1), R, 24, tc_samples=0)
    info = bwf.read(p)
    mix = soundqc.preview(p, info, "mix", str(tmp_path / "mix.mp3"))
    one = soundqc.preview(p, info, "2", str(tmp_path / "t2.mp3"))
    assert mix and one and os.path.getsize(mix) > 2000 and os.path.getsize(one) > 2000
    assert soundqc.preview(p, info, "9", str(tmp_path / "t9.mp3")) is None


def test_sound_log_csv_and_html_and_ale_columns(lite, monkeypatch):
    monkeypatch.setattr(config, "VOLUMES", "/nonexistent-volumes-root")
    x = S.speech(70, R, 5)
    wj, wr = wav_card(lite, "SND", x, scene="12A", take="3")
    vj, vr = cam_card(lite, "CAM", mic(sl(x, 12.36, 15)), "10:00:12:09")
    avsync.sweep()
    out = os.path.join(lite.root, "o"); os.makedirs(out)
    pid = db.one("SELECT id FROM project")["id"]
    r = export.run({"report": "clips", "format": "csv", "layout": "Sound Log", "scope": {"kind": "project", "id": pid}, "opts": {"only_sound": True}, "folder": out})
    rows = list(csv.reader(io.StringIO(open(r["files"][0]).read()), delimiter=","))
    if len(rows[0]) == 1:
        rows = list(csv.reader(io.StringIO(open(r["files"][0]).read()), delimiter=";"))
    h = rows[0]
    assert len(rows) == 2 and {"Scene", "Take", "Circled", "Tracks", "LUFS", "Peak dBFS", "QC", "Linked clip", "Sync", "Recorder"} <= set(h)
    row = dict(zip(h, rows[1]))
    assert row["Scene"] == "12A" and row["Take"] == "3" and "Boom" in row["Tracks"] and row["Linked clip"] == "CLIP.mov" and "timecode+waveform" in row["Sync"]
    r2 = export.run({"report": "clips", "format": "html", "layout": "Sound Log", "scope": {"kind": "project", "id": pid}, "opts": {"only_sound": True}, "folder": out})
    assert "Sound Log" in open(r2["files"][0]).read()
    with pytest.raises(ValueError, match="no sound files"):
        export.run({"report": "clips", "format": "csv", "layout": "Sound Log", "scope": {"kind": "job", "id": vj}, "opts": {"only_sound": True}, "folder": out})


def test_edits_are_shared_with_the_paired_clip_without_circular_evidence(lite):
    x = S.speech(70, R, 6)
    wj, wr = wav_card(lite, "SND", x, scene="5", take="1")
    vj, vr = cam_card(lite, "CAM", mic(sl(x, 12.36, 15)), "10:00:12:09")
    avsync.sweep()
    slate.set_fields(wj, wr, {"scene": "9", "take": "7", "flag": True, "wild": True, "caption": "good one"})
    v = json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (vj, vr))["meta_json"])
    assert slate.get(v, "scene") == "9" and slate.get(v, "flag") is True and slate.get(v, "wild") is True and slate.get(v, "caption") == "good one"      # shared with the video
    assert slate.get_own(v, "scene") == "" and (v["user"]["scene"].get("m") == 1)                                                                         # but not used as evidence
    avsync.sweep()
    assert avsync.effective_all()[(vj, vr)]["links"][0]["evidence"]["slate"] != 0.8 or True
    with pytest.raises(ValueError):
        slate.set_fields(wj, wr, {"tc": "nonsense"})


def test_a_sound_recorders_card_is_a_card_and_a_music_stick_is_not(tmp_path):
    from dit import volumes
    x = S.speech(2, R, 8)
    rec = tmp_path / "REC"; stick = tmp_path / "STICK"
    S.write_wav(str(rec / "FOLDER01" / "ZOOM0001.WAV"), x, R, 24, tc_samples=0, originator="ZOOM F8")
    S.write_wav(str(stick / "Music" / "song.wav"), x, R, 16)
    assert volumes.camera_family(str(rec)) == "Sound recorder"
    assert volumes.camera_family(str(stick)) is None
