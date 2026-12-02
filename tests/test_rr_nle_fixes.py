"""Regression tests for the release-review findings on exports, timecode and the folder builder (rr-nle): features-1..7 and sync-data-1."""
import os, re, shutil, subprocess, sys
import pytest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: F401
from test_dual_rules import macs, proj  # noqa: F401
from sp_rig import sp, add, make_set, sweep  # noqa: F401
from test_syncplus_tracks import loaded  # noqa: F401
from dit import db, nle, syncexport, syncplus, synclanes, names, foldertree as ft, tc as tcm

UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ui")


def item(name, fps, drop, tc_label, dur=100, links=(), card="C1"):
    return {"fps": fps, "drop": drop, "tc_frames": tcm.label_to_frames(tc_label, fps, drop), "dur_frames": dur, "reel": name, "roll": "", "name": name, "file": name + ".mov", "card": card, "camera": "A",
            "raw_path": "/x/%s/%s.mov" % (card, name), "path": "/x/%s/%s.mov" % (card, name), "scene": "", "shot": "", "take": "", "circled": False, "notes": "", "links": list(links), "mc": None}


def events(blob):
    return [l.split() for l in blob.decode().splitlines() if re.match(r"^\d{3}  ", l)]


# features-1 ------------------------------------------------------------------------------------------------
def test_edl_source_timecode_of_a_clip_of_another_rate_is_recounted_at_the_sequence_rate():
    items = [item("P1", 25.0, False, "10:00:00:00"), item("P2", 25.0, False, "10:00:10:00"), item("N1", 29.97, True, "10:01:00;02", dur=30)]
    out = nle.edl({"D1": items})
    ev = events(out)
    assert ev[2][4] == "10:01:00:02" and ev[2][5] == "10:01:01:02"                      # the label stays 10:01:00:02, re-counted at 25 fps; 30 clip frames = 25 sequence frames
    assert b"FCM: NON-DROP FRAME" in out                                              # the 25 fps sequence is never drop frame, whatever the first clip was


def test_edl_header_takes_drop_from_the_sequence_rate_not_the_first_clip():
    items = [item("N1", 29.97, True, "10:00:00;00", dur=30), item("P1", 25.0, False, "10:00:00:00"), item("P2", 25.0, False, "10:00:05:00")]
    assert b"FCM: NON-DROP FRAME" in nle.edl({"D1": items})
    same = [item("N1", 29.97, True, "10:00:00;00", dur=30)]
    assert b"FCM: DROP FRAME" in nle.edl({"D1": same})


# features-7 ------------------------------------------------------------------------------------------------
def test_two_sound_files_with_one_reel_name_get_different_reels_in_the_edl():
    def lk(path):
        return {"seg": (0, 1), "a_at_v0": 0, "rate": 48000, "name": "260101.wav", "tape": "260101", "path": path, "ch_names": ["Tr1"], "ch_on": [True], "lane": 1, "recorder": "R", "method": "x", "offset_frames": 0}
    items = [item("A1", 25.0, False, "10:00:00:00", links=[lk("/snd/day1/260101.wav")]), item("A2", 25.0, False, "10:00:10:00", links=[lk("/snd/day2/260101.wav")])]
    rm = {}
    ev = [e for e in events(nle.edl({"D1": items}, reelmap=rm)) if e[2] == "AA"]
    assert len(ev) == 2 and ev[0][1] != ev[1][1]
    assert any(v.startswith("snd|") for v in rm.values())                           # recorded in the reel map


# features-2 ------------------------------------------------------------------------------------------------
def test_preview_keeps_a_comma_inside_a_file_name(sp, monkeypatch):
    seen = {}

    def stop(scope, opts, sync_plus=False):
        seen.update(scope)
        raise RuntimeError("stop")
    monkeypatch.setattr(syncexport.nle, "collect", stop)
    with pytest.raises(RuntimeError, match="stop"):
        syncexport.preview(sp.session, {"target": "resolve", "scope": "selected", "clips": "12|A001/Interview, take 2.mov,13|B001/x.mov"})
    assert [c["rel"] for c in seen["clips"]] == ["A001/Interview, take 2.mov", "B001/x.mov"] and seen["clips"][0]["job_id"] == 12


def test_a_bad_clip_key_is_a_plain_error_not_a_crash():
    with pytest.raises(ValueError, match="not valid"):
        syncexport._scope(1, {"clips": [" take 2.mov"]})


# features-3 ------------------------------------------------------------------------------------------------
@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_player_timecode_is_drop_frame_exact_like_dit_tc():
    src = open(os.path.join(UI, "player.js")).read()
    a, b = src.index("const dfK"), src.index("const dur =")
    cases = [(30000 / 1001, "10:00:00;00", 0), (30000 / 1001, "10:00:00;00", 1799), (30000 / 1001, "10:00:00;00", 17982), (30000 / 1001, "00:00:00;00", 107892), (60000 / 1001, "01:00:00;00", 3597), (25.0, "10:00:00:00", 125)]
    js = "const pad=(n)=>String(n).padStart(2,'0');" + src[a:b] + "const out=[];for (const [fps,t,k] of " + __import__("json").dumps(cases) + ") out.push([tcText(tcFrames(t,fps)+k,fps,isDF(t)), tcFrames(t,fps)]);console.log(JSON.stringify(out));"
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    import json
    got = json.loads(r.stdout)
    for (fps, t, k), (label, frames) in zip(cases, got):
        drop = ";" in t
        want_frames = tcm.label_to_frames(t, fps, drop)
        assert frames == want_frames
        assert label == tcm.frames_to_label(want_frames + k, fps, drop), (fps, t, k, label)


# features-4 ------------------------------------------------------------------------------------------------
def test_turkish_letters_are_transliterated_in_the_camera_slug():
    assert ft.slug_of("Çekim ğüşöıİ") == "CEKIMGUSOII" and ft.slug_of("ŞEHİR") == "SEHIR" and ft.slug_of("😀") == "CAM"


# features-5 ------------------------------------------------------------------------------------------------
def test_undo_of_a_reorder_on_an_automatic_track_does_not_hide_it(loaded):
    sp, m = loaded
    lab = synclanes.lanes(sp.session)["tracks"]["video"][0]["label"]
    assert names.lane_rows(names.Book(sp.session)).get(("video", lab)) is None
    synclanes.track_action(sp.session, {"action": "reorder", "track": "video|" + lab, "pos": 0}, "sp")
    synclanes.undo(sp.session)
    row = names.lane_rows(names.Book(sp.session)).get(("video", lab))
    assert not row or row["on"] is None or row["on"], row
    assert lab in [t["label"] for t in synclanes.lanes(sp.session)["tracks"]["video"]]


# features-6 ------------------------------------------------------------------------------------------------
def test_the_export_folder_setting_can_be_cleared(sp, tmp_path):
    syncplus.settings_set({"export_folder": str(tmp_path)})
    assert syncplus.settings_get()["export_folder"] == os.path.realpath(str(tmp_path))
    assert syncplus.settings_set({"export_folder": ""})["export_folder"] == ""


# sync-data-1 -----------------------------------------------------------------------------------------------
def test_the_slug_backfill_does_not_restamp_the_row_or_queue_a_change(macs):
    macs.a.use()
    pa = proj("2026-11-OLD-X")
    db.run("INSERT INTO camera(project_id,label) VALUES(?,?)", (pa, "Cam A"))
    before = db.one("SELECT updated_at, wslot FROM camera")
    chg = db.one("SELECT COUNT(*) n FROM node_chg WHERE tbl='camera'")["n"]
    ft.backfill_slugs()
    after = db.one("SELECT updated_at, wslot, slug FROM camera")
    assert after["slug"] == "CAMA" and after["updated_at"] == before["updated_at"] and after["wslot"] == before["wslot"]
    assert db.one("SELECT COUNT(*) n FROM node_chg WHERE tbl='camera'")["n"] == chg
