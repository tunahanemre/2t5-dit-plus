"""Sync status: the wave ran/skipped rule (D5), explained states and reasons (D6, D11), timecode health (D1, D3), alerts (D7), the card JSON and sound report (D8), mono families and
backup copies (D2). Synthetic media only."""
import json, os
import numpy as np
import pytest
from helpers_lite import lite, seed
import avsynth as S
from test_avsync import R, mic, sl, wav_card, cam_card
from dit import db, avsync, syncstatus, notify, names


def pid():
    return db.one("SELECT id FROM project")["id"]


def one_take(lite, tag="A", seed_=21, wav_kw=None):
    x = S.speech(70, R, seed_)
    wj, wr = wav_card(lite, "SND" + tag, x, **(wav_kw or {}))
    vj, vr = cam_card(lite, "CAM" + tag, mic(sl(x, 12.36, 20), 3), "10:00:12:09")
    return x, (wj, wr), (vj, vr)


# ------------------------------------------------------------------------------------------------------------ D5
def test_a_result_made_without_the_sound_media_is_pending_never_replaces_a_good_one_and_writes_nothing_twice(lite, monkeypatch):
    x, w, v = one_take(lite)
    avsync.sweep()
    good = avsync.effective_all()[v]
    assert good["state"] == "matched" and not good["pending"]
    real = avsync.media_path
    monkeypatch.setattr(avsync, "media_path", lambda j, r: None if (j, r) == w else real(j, r))        # this node cannot read the WAV
    assert avsync.sweep() == 1
    n = db.one("SELECT COUNT(*) n FROM av_sync")["n"]
    row = db.one("SELECT pending, note FROM av_sync ORDER BY id DESC LIMIT 1")
    assert row["pending"] == 1 and row["note"].startswith("wave: skipped") and "sound file is not on this Mac" in row["note"]
    e = avsync.effective_all()[v]
    assert not e["pending"] and e["state"] == "matched" and e["links"][0]["method"] == "timecode+waveform"      # the good row survives
    assert avsync.sweep() == 0                                                  # an unchanged skipped result is not re-evaluated ...
    assert db.one("SELECT COUNT(*) n FROM av_sync")["n"] == n                  # ... and writes no row
    monkeypatch.undo()
    assert avsync.sweep() == 1                                                  # the file turns up: re-made at once
    assert not avsync.effective_all()[v]["pending"]


def test_with_no_good_row_the_pending_one_is_shown_with_a_plain_waiting_sentence(lite, monkeypatch):
    real = avsync.media_path
    x = S.speech(70, R, 22)
    wj, wr = wav_card(lite, "SND", x)
    vj, vr = cam_card(lite, "CAM", mic(sl(x, 12.36, 20), 3), "10:00:12:09")
    monkeypatch.setattr(avsync, "media_path", lambda j, r: None if (j, r) == (wj, wr) else real(j, r))
    avsync.sweep()
    info = avsync.link_index()["video"][(vj, vr)]
    assert info["pending"] and info["waiting"] == "waiting for the sound card on the other Mac"
    assert info["state"] == "matched"                                            # timecode + slate still place it; the waveform check waits


# ------------------------------------------------------------------------------------------------------------ D6, D7, D8, D11
def test_room_tone_is_explained_not_alerted_and_an_unmatched_picture_alerts_once_and_resolves(lite):
    x = S.speech(70, R, 23)
    rj, rr = wav_card(lite, "ROOM", x, tc_label="09:00:00:00", extra=None)
    # a room tone file: the note says so
    d = os.path.join(lite.root, "RT")
    S.write_wav(os.path.join(d, "RT.WAV"), S.speech(5, R, 77), R, 24, tc_samples=S.tc_samples_of("08:00:00:00", 25), originator="Sound Devices 833", originator_ref="USX1",
                ixml={"NOTE": "room tone", "USER": {"SERIAL": "SN100"}, "TIMECODE_RATE": "25/1"}, tracks=["Boom"], date="2026-11-07", time="08:00:00")
    tj = S.make_job(d, "RT", ["RT.WAV"])
    vj, vr = cam_card(lite, "CAM", mic(S.speech(10, R, 55), 1), "03:00:00:00", creation="2026-11-07T03:00:00Z")   # unrelated picture
    avsync.sweep()
    st = syncstatus.card(tj)
    assert st["sound"]["explained"]["roomtone"] == 1 and st["sound"]["unmatched"] == 0
    un = avsync.unmatched()
    rt = [u for u in un["sound"] if u["rel"] == "RT.WAV"][0]
    assert rt["explained"] == "roomtone" and "room tone" in rt["reason"]
    pic = syncstatus.card(vj)
    assert pic["video"]["not_placed"] + pic["video"]["candidates"] == 1
    avsync.sweep()                                      # (sweep already raised them; run_alerts again must add nothing)
    act = db.q("SELECT kind, dedupe, tg_state, job_id FROM alert WHERE active=1")
    kinds = sorted(a["kind"] for a in act)
    assert "sync_unmatched_picture" in kinds and "sync_unmatched_sound" in kinds       # the ROOM file (not explained) and the unrelated picture
    assert not [a for a in act if a["dedupe"] == "sync:%s:sync_unmatched_sound" % tj]  # the room-tone card itself raised nothing
    assert all(a["tg_state"] == "off" and a["job_id"] is None for a in act)             # drawer only, and the card tile never reads them
    n = len(act)
    assert syncstatus.run_alerts() == {"raised": 0, "resolved": 0}
    assert db.one("SELECT COUNT(*) n FROM alert WHERE active=1")["n"] == n              # deduped
    # the matching sound arrives for the picture: its alert resolves
    wj, wr = wav_card(lite, "SND3", S.speech(70, R, 55), tc_label="03:00:00:00")
    avsync.sweep()
    syncstatus.run_alerts()
    pk = [a for a in db.q("SELECT kind, active FROM alert WHERE kind='sync_unmatched_picture'")]
    assert pk and all(a["active"] == 0 for a in pk)


def test_picture_only_project_does_not_alert_at_all(lite):
    cam_card(lite, "CAM", mic(S.speech(10, R, 1), 1), "10:00:00:00")
    avsync.sweep()
    assert syncstatus.run_alerts() == {"raised": 0, "resolved": 0}


def test_card_json_has_every_key_and_the_numbers_equal_the_rows(lite):
    x, w, v = one_take(lite)
    avsync.sweep()
    c = syncstatus.card(v[0])
    for k in ("job_id", "card", "kind", "video", "sound", "multicam", "health", "advisory", "items", "updated"):
        assert k in c
    assert c["advisory"] is True and c["kind"] == "picture"
    assert set(c["video"]) >= {"clips", "matched", "candidates", "not_placed", "waiting", "explained"} and "mos" in c["video"]["explained"]
    assert set(c["sound"]) >= {"files", "matched", "unmatched", "waiting", "explained"} and {"wild", "roomtone", "falsestart", "nogood"} <= set(c["sound"]["explained"])
    assert set(c["multicam"]) == {"groups", "angles", "not_placed"} and set(c["health"]) >= {"tc", "drift_clips", "chips"}
    assert c["video"]["clips"] == 1 and c["video"]["matched"] == 1 and c["items"] == []
    s = syncstatus.card(w[0])
    assert s["kind"] == "sound" and s["sound"]["files"] == 1 and s["sound"]["matched"] == 1
    rep = syncstatus.report(job_id=w[0])
    r = rep["rolls"][0]
    assert r["matched"] == 1 and r["unmatched"] == 0 and r["files"][0]["linked"] == ["CLIP.mov"]
    assert [t["name"] for t in r["tracks"]] == ["Boom", "Lav1", "Lav2", "Mix"] and r["header"]["recorder"].startswith("Sound Devices")
    assert r["header"]["sample_rate"] == R and r["header"]["timecode_rate"] == 25.0 and r["header"]["timecode_rate_source"] == "read"
    csv_b, ct = syncstatus.render(rep, "csv")
    html_b, _ = syncstatus.render(rep, "html")
    assert b"SND" in csv_b and b"<table>" in html_b and ct == "text/csv"
    with pytest.raises(KeyError):
        syncstatus.card(99999)


def test_a_sound_report_uses_the_users_track_names(lite):
    x, w, v = one_take(lite)
    names.set_name(pid(), "file", names.file_ref(*w), 1, "Host mic")
    assert syncstatus.report(job_id=w[0])["rolls"][0]["tracks"][0]["name"] == "Host mic"


def test_reasons_are_plain_sentences(lite):
    x = S.speech(70, R, 24)
    wav_card(lite, "SND", x)
    a = cam_card(lite, "NOAUD", None, None, has_audio=False, dur=10, creation="2026-11-07T10:00:30")
    b = cam_card(lite, "WEAK", mic(S.speech(10, R, 88), 1), None, creation="2026-11-07T10:00:20")
    avsync.sweep()
    un = {u["rel"]: u for u in avsync.unmatched()["video"]}
    reasons = [u["reason"] for u in avsync.unmatched()["video"]]
    assert any("no timecode and no camera audio" in r for r in reasons)
    assert any(r.startswith("weak match (best") and "needs 0.50" in r for r in reasons)


def test_mos_and_high_speed_pictures_are_explained(lite):
    from dit import slate
    x = S.speech(70, R, 25)
    wav_card(lite, "SND", x)
    vj, vr = cam_card(lite, "CAM", mic(S.speech(10, R, 91), 1), "03:00:00:00", creation="2026-11-07T03:00:00Z")
    avsync.sweep()
    assert syncstatus.card(vj)["video"]["explained"]["mos"] == 0
    slate.set_fields(vj, vr, {"mos": True})
    avsync.sweep()
    st = syncstatus.card(vj)
    assert st["video"]["explained"]["mos"] == 1 and st["items"] == [] and st["video"]["not_placed"] == 0
    assert [u for u in avsync.unmatched()["video"] if u["rel"] == vr][0]["explained"] == "mos"


# ------------------------------------------------------------------------------------------------------------ D1, D3
def _health_scene(lite, n=8, err=lambda i: 0.0, cam_fps=25.0, tc_fps=25.0, source="read", srate=48000):
    seed_clips = [{"rel": "C%02d.mov" % i, "size": 10, "tech": {"width": 160, "height": 90, "fps": cam_fps, "timecode": "%02d:%02d:00:00" % ((36000 + 600 * i) // 3600, (36000 + 600 * i) % 3600 // 60), "duration": 30.0, "audio": True, "date": "2026-11-07T10:00:00"}} for i in range(n)]
    jid = seed(lite, seed_clips)
    snd = {"rate": srate, "duration": 3000.0, "start_seconds": 36000.0, "tc_fps": tc_fps, "tc_fps_source": source, "channels": 2, "recorder": {"make": "Zoom", "model": "F8", "serial": "S1"}}
    db.run("INSERT INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (jid, "SND.WAV", json.dumps({"file": "SND.WAV", "sound": snd, "technical": {}})))
    for i in range(n):
        lk = {"ajob": jid, "arel": "SND.WAV", "aname": "SND.WAV", "recorder": "Zoom|F8|S1", "a_at_v0": 1000 + i, "rate": srate, "confidence": 0.9, "method": "waveform", "seg": [0, 30], "fps": cam_fps,
              "tc_error_s": err(i), "lane": 1, "seq": 1}
        avsync.put("auto", (jid, "C%02d.mov" % i), "matched", [lk], [], "s%d" % i)
    return jid


def test_clock_drifting_is_reported_with_its_slope(lite):
    _health_scene(lite, err=lambda i: 0.2 * i)
    h = syncstatus.health()
    cam = h["cameras"][0]
    assert cam["pairs"] == 8 and cam["verdict"] == "clock drifting" and 1.0 < cam["slope_s_per_h"] < 2.6
    assert cam["offset_s"] == 1.4 and cam["last_good"] is not None
    assert any("clock drifting" in c["text"] for c in cam["chips"]) and h["tc"] == "warn"


def test_24_against_23976_is_a_rate_mismatch_not_a_drifting_clock(lite):
    _health_scene(lite, cam_fps=24.0, tc_fps=23.976, err=lambda i: 0.001 * 600 * i)
    cam = syncstatus.health()["cameras"][0]
    assert cam["verdict"] == "rate mismatch" and 0.9 * 3.6 < cam["slope_s_per_h"] < 1.1 * 3.6


def test_a_recorder_that_did_not_state_its_timecode_rate_shows_assumed(lite):
    _health_scene(lite, source="assumed")
    cam = syncstatus.health()["cameras"][0]
    assert cam["verdict"] == "assumed rate" and cam["slope_s_per_h"] == 0.0
    d = os.path.join(lite.root, "NR")
    S.write_wav(os.path.join(d, "S.WAV"), S.speech(3, R, 1), R, 24, tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Zoom F8", ixml={"NO_TC_RATE": True, "USER": {"SERIAL": "Z9"}}, tracks=["Boom"])
    j = S.make_job(d, "NR", ["S.WAV"])
    assert S.clip(j, "S.WAV")["sound"]["tc_fps_source"] == "assumed"
    wj, wr = wav_card(lite, "WITH", S.speech(3, R, 2))
    assert S.clip(wj, wr)["sound"]["tc_fps_source"] == "read"


def test_a_pull_up_sample_rate_is_its_own_verdict_and_a_chosen_timecode_mode_is_respected(lite):
    _health_scene(lite, srate=48048)
    cam = syncstatus.health()["cameras"][0]
    assert cam["verdict"] == "sample rate off" and any("48048" in c["text"] for c in cam["chips"])
    db.set_setting("timecode_mode", "hour-per-roll")
    j2 = syncstatus.health()
    assert j2["cameras"][0]["verdict"] == "sample rate off"                 # a file fact still shows
    db.set_setting("timecode_mode", "jammed")


def test_hour_per_roll_is_not_reported_as_jam_lost(lite):
    _health_scene(lite, err=lambda i: 5.0)
    assert syncstatus.health()["cameras"][0]["verdict"] == "jam lost"
    db.set_setting("timecode_mode", "hour-per-roll")
    v = syncstatus.health()["cameras"][0]["verdict"]
    assert v.startswith("not judged")
    db.set_setting("timecode_mode", "jammed")


# ------------------------------------------------------------------------------------------------------------ D2
def _mono_pair(lite, tag, dup=False):
    x, y = S.speech(40, R, 31), S.speech(40, R, 32)
    d = os.path.join(lite.root, tag)
    tc_s = S.tc_samples_of("10:00:00:00", 25)
    kw = dict(originator="Zoom F6", originator_ref="USZ" + tag, tc_samples=tc_s, date="2026-11-07", time="10:00:00")
    S.write_wav(os.path.join(d, "BOOM.WAV"), x, R, 24, ixml={"SCENE": "5", "TAKE": "1", "TIMECODE_RATE": "25/1", "USER": {"SERIAL": "F6-1"}}, tracks=["Boom"], **kw)
    S.write_wav(os.path.join(d, "LAV.WAV"), y, R, 24, ixml={"SCENE": "5", "TAKE": "1", "TIMECODE_RATE": "25/1", "USER": {"SERIAL": "F6-1"}}, tracks=["Lav"], **kw)
    return S.make_job(d, tag, ["BOOM.WAV", "LAV.WAV"]), x


def test_two_mono_files_of_one_take_are_both_linked_on_their_own_tracks(lite):
    sj, x = _mono_pair(lite, "MONO")
    vj, vr = cam_card(lite, "CAM", mic(sl(x, 5, 20), 3), "10:00:05:00")
    avsync.sweep()
    e = avsync.effective_all()[(vj, vr)]
    assert e["state"] == "matched" and len(e["links"]) == 2
    lead, sib = sorted(e["links"], key=lambda l: l.get("fam_idx", 0))
    assert lead["fam_idx"] == 0 and sib["fam_idx"] == 1 and sib["a_at_v0"] == lead["a_at_v0"] and lead["lane"] == sib["lane"] and lead["fam"] == sib["fam"]
    assert {lead["aname"], sib["aname"]} == {"BOOM.WAV", "LAV.WAV"}
    st = syncstatus.card(sj)
    assert st["sound"]["matched"] == 2 and st["sound"]["unmatched"] == 0


def test_a_backup_copy_of_a_recorder_file_is_one_link_not_a_second_lane(lite):
    x = S.speech(70, R, 33)
    wj, wr = wav_card(lite, "SND", x)
    d = os.path.join(lite.root, "SNDBACKUP")
    os.makedirs(os.path.join(d, "SOUND"), exist_ok=True)
    import shutil
    shutil.copy(os.path.join(lite.root, "SND", "SOUND", "SSND.WAV"), os.path.join(d, "SOUND", "SSND.WAV"))
    bj = S.make_job(d, "SNDBACKUP", ["SOUND/SSND.WAV"])
    vj, vr = cam_card(lite, "CAM", mic(sl(x, 12.36, 20), 3), "10:00:12:09")
    avsync.sweep()
    e = avsync.effective_all()[(vj, vr)]
    assert len(e["links"]) == 1 and {l["lane"] for l in e["links"]} == {1}
    st = syncstatus.card(bj)
    assert st["sound"]["explained"]["backup"] + st["sound"]["matched"] == 1
    explained = [u for u in avsync.unmatched()["sound"] if u["job_id"] in (bj, wj) and u["explained"] == "backup"]
    assert len(explained) == 1 and explained[0]["reason"].startswith("backup copy of")
