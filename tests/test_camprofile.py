"""Camera behaviour profiles from synthetic card trees: detection by folder / marker file / metadata / naming, chapters and spans joined by the documented rule with one sanity check,
sidecars attached (never listed as clips), the camera's own WAV linked, unknown cameras flagged with their evidence saved."""
import json, os
import numpy as np
import pytest
from helpers_lite import lite
import avsynth as S
from dit import camprofile, takes, db, avsync, api

GB = 1024 ** 3


def f(rel, size=1_000_000, **tech):
    return {"rel": rel, "size": size, "tech": tech}


VT = json.dumps({"camera type": "HERO12 Black", "firmware version": "H23.01.01.10.00", "wifi mac": "x"})


def test_gopro_card_is_detected_and_chapters_join_by_the_documented_rule():
    t0 = "2026-11-07T10:00:00Z"
    files = [f("DCIM/100GOPRO/GX010123.MP4", 4 * GB - 1, fps=25, width=3840, height=2160, codec="hevc", date="2026-11-07T10:00:00Z", duration=1000.0, timecode="10:00:00:00", tc_out="10:16:40:00"),
             f("DCIM/100GOPRO/GX020123.MP4", 4 * GB - 1, fps=25, width=3840, height=2160, codec="hevc", date="2026-11-07T10:16:40Z", duration=1000.0, timecode="10:16:40:00", tc_out="10:33:20:00"),
             f("DCIM/100GOPRO/GX030123.MP4", 900_000_000, fps=25, width=3840, height=2160, codec="hevc", date="2026-11-07T10:33:20Z", duration=200.0, timecode="10:33:20:00", tc_out="10:36:40:00"),
             f("DCIM/100GOPRO/GL010123.LRV"), f("DCIM/100GOPRO/GX010123.THM"), f("DCIM/100GOPRO/GX010123.WAV"), f("MISC/version.txt", 300),
             # a take whose middle chapter is missing: flagged, the two present chapters are not hidden
             f("DCIM/100GOPRO/GH010200.MP4", 4 * GB - 1, fps=25, width=1920, height=1080, date="2026-11-07T11:00:00Z", duration=800.0, timecode="11:00:00:00", tc_out="11:13:20:00"),
             f("DCIM/100GOPRO/GH030200.MP4", 100_000_000, fps=25, width=1920, height=1080, date="2026-11-07T11:26:40Z", duration=60.0, timecode="11:26:40:00", tc_out="11:27:40:00"),
             # the trap: the file number came round again after a format: same name pattern, different settings and a day later
             f("DCIM/100GOPRO/GX010300.MP4", 4 * GB - 1, fps=25, width=3840, height=2160, codec="hevc", date="2026-11-07T12:00:00Z", duration=500.0, timecode="12:00:00:00", tc_out="12:08:20:00"),
             f("DCIM/100GOPRO/GX020300.MP4", 50_000_000, fps=50, width=1920, height=1080, codec="hevc", date="2026-11-09T09:00:00Z", duration=20.0, timecode="09:00:00:00", tc_out="09:00:20:00")]
    d = camprofile.detect(files, {"MISC/version.txt": VT})
    assert d["id"] == "gopro" and d["model"] == "HERO12 Black" and d["firmware"] == "H23.01.01.10.00" and not d["unknown"]
    assert "folder DCIM/100GOPRO" in d["evidence"] and camprofile.title(d) == "GoPro HERO12 Black (fw H23.01.01.10.00)"
    tk = {t["id"].split("/")[-1]: t for t in takes.group(files)}
    t1 = tk["GX010123.MP4"]
    assert [m.split("/")[-1] for m in t1["members"]] == ["GX010123.MP4", "GX020123.MP4", "GX030123.MP4"] and t1["kind"] == "chapters" and not t1["flags"]
    assert sorted(s.split("/")[-1] for s in t1["sidecars"]) == ["GL010123.LRV", "GX010123.THM", "GX010123.WAV"]            # kept and attached, never listed as clips
    t2 = tk["GH010200.MP4"]
    assert "chapter 02 missing" in t2["note"] and any("chapter 02 missing" in x for x in t2["flags"])
    t3 = tk["GX010300.MP4"]
    assert len(t3["members"]) == 2 and any("differ" in x for x in t3["flags"])                                                # joined by the name rule, FLAGGED by the sanity check


def test_older_gopro_and_dji_splits_and_a_false_join_trap():
    old = [f("DCIM/100GOPRO/GOPR0123.MP4", 4 * GB - 1), f("DCIM/100GOPRO/GP010123.MP4", 4 * GB - 1), f("DCIM/100GOPRO/GP020123.MP4", 10_000_000), f("DCIM/100GOPRO/GOPR0124.MP4", 10_000_000)]
    tk = takes.group(old)
    assert [len(t["members"]) for t in tk] == [3, 1]
    dji = [f("DCIM/100MEDIA/DJI_0001.MP4", 4 * GB - 100, fps=25, date="2026-11-07T09:00:00Z", duration=900.0),
           f("DCIM/100MEDIA/DJI_0002.MP4", 3_000_000_000, fps=25, date="2026-11-07T09:15:01Z", duration=700.0),
           f("DCIM/100MEDIA/DJI_0003.MP4", 500_000_000, fps=25, date="2026-11-07T11:30:00Z", duration=60.0),             # next number, but 1 h 28 min later: a new clip
           f("DCIM/100MEDIA/DJI_0001.SRT", 4000), f("DCIM/100MEDIA/DJI_0002.SRT", 4000)]
    tk = {t["id"].split("/")[-1]: t for t in takes.group(dji)}
    assert [m.split("/")[-1] for m in tk["DJI_0001.MP4"]["members"]] == ["DJI_0001.MP4", "DJI_0002.MP4"] and tk["DJI_0001.MP4"]["kind"] == "split"
    assert "DJI_0003.MP4" in tk and len(tk["DJI_0003.MP4"]["members"]) == 1                                              # false-join trap: same name pattern, broken continuity
    assert {s.split("/")[-1] for s in tk["DJI_0001.MP4"]["sidecars"]} == {"DJI_0001.SRT", "DJI_0002.SRT"}
    d = camprofile.detect(dji)
    assert d["id"] == "dji" and "DCIM/100MEDIA" in " ".join(d["evidence"])


def test_insta360_pairs_red_segments_and_panasonic():
    ins = [f("DCIM/Camera01/VID_20261107_100000_00_001.insv"), f("DCIM/Camera01/VID_20261107_100000_10_001.insv"), f("DCIM/Camera01/LRV_20261107_100000_01_001.lrv"),
           f("DCIM/Camera01/VID_20261107_101500_00_002.insv")]
    tk = takes.group(ins)
    pair = next(t for t in tk if len(t["members"]) == 2)
    assert pair["kind"] == "lens files" and len(pair["sidecars"]) == 1 and camprofile.detect(ins)["id"] == "insta360"
    red = [f("A001_C001_0101AB.RDC/A001_C001_0101AB_001.R3D", 2 * GB, date="2026-11-07T10:00:00Z", duration=100.0, fps=24, width=4096, height=2160),
           f("A001_C001_0101AB.RDC/A001_C001_0101AB_002.R3D", 2 * GB, date="2026-11-07T10:01:40Z", duration=100.0, fps=24, width=4096, height=2160),
           f("A001_C002_0101AB.RDC/A001_C002_0101AB_001.R3D", 2 * GB), f("A001_C002_0101AB.RDC/A001_C002_0101AB_003.R3D", 2 * GB)]
    tk = takes.group(red)
    segs = [t for t in tk if t["kind"] == "segments"]
    assert len(segs) == 2 and not segs[0]["flags"] and any("segment 002 missing" in x for x in segs[1]["flags"]) and camprofile.detect(red)["id"] == "red"
    pana = [f("DCIM/100_PANA/P1000001.MOV", 4 * GB - 1, fps=25, date="2026-11-07T10:00:00Z", duration=600.0), f("DCIM/100_PANA/P1000002.MOV", 1_000_000, fps=25, date="2026-11-07T10:10:00Z", duration=100.0)]
    assert [len(t["members"]) for t in takes.group(pana)] == [2]
    sony = [f("PRIVATE/M4ROOT/CLIP/C0001.MP4", 4 * GB - 1, fps=25, timecode="10:00:00:00", tc_out="10:10:00:00", duration=600.0), f("PRIVATE/M4ROOT/CLIP/C0002.MP4", 1_000_000, fps=25, timecode="10:10:00:00", duration=60.0)]
    assert camprofile.detect(sony)["id"] == "sony" and [len(t["members"]) for t in takes.group(sony)] == [2]


def test_unknown_camera_is_generic_flagged_and_keeps_its_evidence(lite):
    files = [f("WEIRD/FOO0001.XYZ"), f("WEIRD/FOO0002.XYZ")]
    d = camprofile.detect(files)
    assert d["unknown"] and d["id"] == "generic" and "Unknown pattern" in camprofile.title(d)
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,source_name,algo,total_files,total_bytes) VALUES(1,1,'done',?,?,?,0,0)", (db.now(), "X", "xxh64"))
    p = camprofile.record(jid, files)
    ev = db.one("SELECT kind,text FROM event WHERE job_id=?", (jid,))
    assert ev["kind"] == "camera_unknown" and "FOO0001.XYZ" in json.loads(ev["text"])["saved_evidence"]["names"]
    assert camprofile.summary(jid)["unknown"] is True and "Unknown pattern" in camprofile.summary(jid)["line"]


def test_card_summary_line_and_the_cameras_own_wav_is_linked(lite):
    """A real small GoPro-style card: two chapters, an LRV, a THM, the RAW-audio WAV next to chapter 1, MISC/version.txt."""
    x = S.speech(8, 48000, 21)
    d = os.path.join(lite.root, "GOPRO")
    S.make_video(os.path.join(d, "DCIM/100GOPRO/GX010101.MP4"), x[:4 * 48000], 48000, 25, "10:00:00:00", "2026-11-07T10:00:00Z", fmt="mp4", audio_codec="aac")
    S.make_video(os.path.join(d, "DCIM/100GOPRO/GX020101.MP4"), x[4 * 48000:], 48000, 25, "10:00:04:00", "2026-11-07T10:00:04Z", fmt="mp4", audio_codec="aac")
    S.write_wav(os.path.join(d, "DCIM/100GOPRO/GX010101.WAV"), x[:4 * 48000], 48000, 16)                       # no bext, no timecode: a plain camera WAV
    open(os.path.join(d, "DCIM/100GOPRO/GL010101.LRV"), "wb").write(b"lrv")
    open(os.path.join(d, "DCIM/100GOPRO/GX010101.THM"), "wb").write(b"thm")
    os.makedirs(os.path.join(d, "MISC")); open(os.path.join(d, "MISC/version.txt"), "w").write(VT)
    rels = ["DCIM/100GOPRO/GX010101.MP4", "DCIM/100GOPRO/GX020101.MP4", "DCIM/100GOPRO/GX010101.WAV", "DCIM/100GOPRO/GL010101.LRV", "DCIM/100GOPRO/GX010101.THM", "MISC/version.txt"]
    jid = S.make_job(d, "GOPRO", rels)
    avsync.sweep()
    s = camprofile.summary(jid)
    assert s["line"].startswith("Detected: GoPro HERO12 Black (fw H23.01.01.10.00)") and "chapters joined: 1 take from 2 files" in s["line"] and "1 camera WAV linked" in s["line"], s["line"]
    e = avsync.effective_all()[(jid, "DCIM/100GOPRO/GX010101.MP4")]
    lk = e["links"][0]
    assert lk["method"] == "camera-wav+waveform" and abs(lk["a_at_v0"]) <= 100 and lk["aname"] == "GX010101.WAV" and lk["confidence"] >= 0.97
    # the WAV is attached to its video, not offered to the second chapter; chapter 2 has no sound of its own
    assert avsync.effective_all()[(jid, "DCIM/100GOPRO/GX020101.MP4")]["links"] == []
    lib = {c["name"] if c["parts"] == 1 else c["rel"].split("/")[-1]: c for c in api.library()}
    row = next(c for c in api.library() if c["rel"].endswith("GX010101.MP4"))
    assert row["parts"] >= 2 and row["detected"].startswith("Detected: GoPro") and row["thumb_last"].endswith("GX020101.MP4") and any(sc.endswith("GL010101.LRV") for sc in row["sidecars"])
    assert not any(c["rel"].endswith((".LRV", ".THM")) for c in api.library())                                   # sidecars are never listed as clips
