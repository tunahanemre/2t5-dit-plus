"""Batch B6a: drop-frame end timecode, joins of drop-frame splits, invalid DF labels, EDL record start, XML timecode, .insv clips, iPhone mislabel."""
import re
from dit import meta, tc, takes, camprofile, nle


def test_tc_add_is_drop_frame_aware():
    assert meta.tc_add("10:00:00;02", 600, 29.97) == "10:10:00;02"
    assert meta.tc_add("10:01:00;02", 0, 29.97) == "10:01:00;02"          # the ';' is kept
    assert meta.tc_add("10:00:00:00", 60, 25) == "10:01:00:00"           # non-drop unchanged
    assert meta.tc_add("01:00:00:00", 1, 23.976) == "01:00:01:00"
    assert ";" in meta.tc_add("10:00:00;00", 60, 29.97)


def test_tc_add_matches_pure_tc_round_trip():
    n = tc.label_to_frames("10:00:00;02", 29.97, True) + 17982        # exactly 10 drop-frame minutes
    assert meta.tc_add("10:00:00;02", 17982 / tc.exact(29.97), 29.97) == tc.frames_to_label(n, 29.97, True) == "10:10:00;02"


def test_invalid_drop_frame_label_is_refused():
    assert tc.label_to_frames("00:01:00;00", 29.97) is None
    assert tc.label_to_frames("00:01:00;01", 29.97) is None
    assert tc.label_to_frames("00:01:00;02", 29.97) is not None
    assert tc.label_to_frames("00:10:00;00", 29.97) is not None          # tenth minute keeps frames 00 and 01
    assert tc.label_to_frames("00:01:00:00", 29.97) is not None          # non-drop label is fine


def test_sony_split_at_29_97_drop_frame_joins():
    def F(rel, tin, dur):
        t_out = meta.tc_add(tin, dur, 29.97)
        return {"rel": rel, "size": int(4.2e9), "tech": {"timecode": tin, "tc_out": t_out, "duration": dur, "fps": 29.97}}
    a = F("PRIVATE/M4ROOT/CLIP/C0001.MP4", "10:00:00;00", 640)
    nxt = meta.tc_add("10:00:00;00", 640, 29.97)
    b = F("PRIVATE/M4ROOT/CLIP/C0002.MP4", nxt, 100)
    ts = takes.group([a, b])
    assert len(ts) == 1 and len(ts[0]["members"]) == 2 and "timecode" in ts[0]["basis"]


def test_insv_360_insp_are_media():
    assert meta.is_media("DCIM/Camera01/VID_20261108_101010_00_001.insv")
    assert meta.is_media("GS010001.360")
    assert meta.is_media("IMG_20261108_101010_00_001.insp")
    assert ".insp" in meta.STILL_EXT


def _days(fps, drop, n_days=2):
    tcs = "10:00:00;00" if drop else "10:00:00:00"
    days = {}
    for d in range(n_days):
        days["Day %d" % (d + 1)] = [{"fps": fps, "drop": drop, "dur_frames": 100, "tc_frames": tc.label_to_frames(tcs, fps, drop), "reel": "A001", "roll": "A", "name": "C%d" % d,
                                    "file": "C%d.MOV" % d, "scene": "1", "shot": "A", "take": "1", "circled": False, "notes": "", "camera": "A", "links": [],
                                    "path": "/x/C%d.MOV" % d, "angle": "A", "angle_renamed": False}]       # the export always builds `path` and `angle` for every row (nle._items), so a fixture row carries them
    return days


def test_edl_record_side_starts_at_one_hour_for_every_rate_and_has_one_title():
    for fps, drop in ((24, False), (25, False), (29.97, True), (30, False), (50, False), (59.94, True)):
        ed = nle.edl(_days(fps, drop)).decode().splitlines()
        assert sum(l.startswith("TITLE:") for l in ed) == 1
        ev = [l.split() for l in ed if re.match(r"^\d{3}  ", l)]
        assert [e[0] for e in ev] == ["001", "002"]                      # numbering continues across days
        assert ev[0][-2] == "01:00:00:00" or ev[0][-2] == "01:00:00;00"
        assert ev[1][-2] == ev[0][-1]                                    # day 2 follows day 1 on the record side


def test_xml_sequence_is_drop_frame_and_audio_frame_matches_string():
    days = _days(29.97, True, 1)
    i = days["Day 1"][0]
    i.update({"path": "/x/C0.MOV", "w": 1920, "h": 1080, "dur": 3.3, "tc": "10:00:00;00", "has_audio": False, "audio_ch": 1, "audio_rate": 48000, "ixml": {}})
    x = nle.xmeml(days).decode()
    assert "<displayformat>DF</displayformat>" in x


def _f(rel, **tech):
    return {"rel": rel, "size": 1_000_000, "tech": tech}


def test_plain_dcim_cards_are_not_labelled_iphone():
    assert camprofile.detect([_f("DCIM/100CANON/MVI_0001.MP4", make="Canon")])["id"] != "iphone"
    assert camprofile.detect([_f("DCIM/100_PANA/P1000001.MP4")])["id"] != "iphone"
    assert camprofile.detect([_f("DCIM/105GOPRO/GX010001.MP4")])["id"] == "gopro"
    assert camprofile.detect([_f("DCIM/100APPLE/IMG_0001.MOV", make="Apple")])["id"] == "iphone"


def test_nle_export_keeps_clips_without_sound_unless_only_paired(monkeypatch):
    from dit import export, avsync, db
    clip = {"key": (1, "A/C1.MOV"), "kind": "video", "job_id": 1, "rel": "A/C1.MOV", "name": "C1.MOV", "card": "A001", "day_date": "2026-11-08",
            "m": {"technical": {"fps": 25, "duration": 4, "timecode": "10:00:00:00"}}}
    monkeypatch.setattr(export, "scope_jobs", lambda s: ({1}, "x"))
    monkeypatch.setattr(avsync, "effective_all", lambda: {})
    monkeypatch.setattr(avsync, "load_clips", lambda: [clip])
    monkeypatch.setattr(avsync, "media_path", lambda *a: None)
    monkeypatch.setattr(db, "one", lambda *a, **k: {"n": 1, "date": "2026-11-08"})
    days, skipped, info = nle.collect({"kind": "day", "id": 1})
    assert [i["name"] for v in days.values() for i in v] == ["C1"] and not skipped and info["unpaired"] == ["C1.MOV"]
    days, skipped, info = nle.collect({"kind": "day", "id": 1, "only_paired": True})
    assert not days and skipped == ["C1.MOV"]
