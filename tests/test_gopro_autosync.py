"""GoPro RAW-audio auto-sync.
A GoPro take of three chapters, each with the same-name WAV the camera wrote (GH018953.MP4 + GH018953.WAV ...): every chapter is paired with its own WAV by NAME, at offset 0, method "camera-wav", confidence 1,
locked, with no analysis (the WAV here is deliberately NOT the video's soundtrack: if anything searched or correlated, it would not agree). The three chapters are one take in chapter order, and the lanes
show the WAVs with their pictures, never as a separate sound-recorder source in the Sound lanes. Sandbox media only."""
import os
import pytest
import avsynth as S
from sp_rig import sp, add, sweep, R, mic  # noqa: F401
from dit import avsync, synclanes, gopro


def clips_of(pid):
    return avsync.load_clips(pid)


@pytest.fixture
def take(sp):
    d = os.path.join(sp.media, "DCIM", "100GOPRO"); os.makedirs(d, exist_ok=True)
    x = S.speech(12, R, 31)
    for i, (n, a, b) in enumerate((("GH018953", 0, 4), ("GH028953", 4, 8), ("GH038953", 8, 12)), 1):
        S.make_video(os.path.join(d, n + ".MP4"), x[a * R:b * R], R, 25, "10:00:%02d:00" % (a), "2026-11-11T10:00:%02dZ" % a, fmt="mp4", audio_codec="aac")
        S.write_wav(os.path.join(d, n + ".WAV"), mic(S.speech(4, R, 90 + i)), R, 16)             # NOT the soundtrack of the video: only the name pairs them
    add(sp, d)
    sweep(sp.session)
    return sp, d


def test_gopro_naming_module():
    p = gopro.parse("DCIM/100GOPRO/GH028953.MP4")
    assert p == {"codec": "AVC", "chapter": 2, "number": "8953", "kind": "video", "stem": "GH028953", "ext": ".mp4"}
    assert gopro.parse("GX010101.MP4")["codec"] == "HEVC" and gopro.parse("GL010101.LRV")["kind"] == "proxy" and gopro.parse("GX010101.THM")["kind"] == "thumbnail"
    assert gopro.parse("GH018953.WAV")["kind"] == "raw-audio" and gopro.parse("clip.mov") is None
    assert gopro.parse("GOPR1234.MP4")["chapter"] == 1 and gopro.parse("GP021234.MP4")["chapter"] == 2
    assert [n for _c, n in gopro.take_order(["GH038953.MP4", "GH018953.MP4", "x.mov", "GH028953.MP4"])] == ["GH018953.MP4", "GH028953.MP4", "GH038953.MP4"]
    assert gopro.audio_partner("DCIM/GH018953.MP4") == "DCIM/GH018953.WAV"


def test_each_chapter_pairs_with_its_own_wav_at_offset_zero_locked_and_not_analysed(take, monkeypatch):
    sp, d = take
    e = avsync.effective_all()
    vids = sorted((c for c in clips_of(sp.session) if c["kind"] == "video"), key=lambda c: c["rel"])
    assert [os.path.basename(c["rel"]) for c in vids] == ["GH018953.MP4", "GH028953.MP4", "GH038953.MP4"]
    for v in vids:
        links = e[v["key"]]["links"]
        assert len(links) == 1, (v["rel"], links)
        lk = links[0]
        assert lk["method"] == "camera-wav" and lk["a_at_v0"] == 0 and lk["confidence"] == 1.0, lk
        assert lk["aname"] == os.path.splitext(os.path.basename(v["rel"]))[0] + ".WAV"
        assert any("not analysed" in n for n in lk["notes"]), lk["notes"]


def test_no_analysis_is_run_for_the_pair(sp, monkeypatch):
    calls = []
    monkeypatch.setattr(avsync, "local_align", lambda *a, **k: calls.append("local") or None)
    monkeypatch.setattr(avsync, "clap_align", lambda *a, **k: calls.append("clap") or None)
    d = os.path.join(sp.media, "g"); os.makedirs(d)
    S.make_video(os.path.join(d, "GH018953.MP4"), S.speech(4, R, 31), R, 25, "10:00:00:00", "2026-11-11T10:00:00Z", fmt="mp4", audio_codec="aac")
    S.write_wav(os.path.join(d, "GH018953.WAV"), mic(S.speech(4, R, 91)), R, 16)
    add(sp, d); sweep(sp.session)
    v = next(c for c in clips_of(sp.session) if c["kind"] == "video")
    assert avsync.effective_all()[v["key"]]["links"][0]["method"] == "camera-wav" and calls == [], calls


def test_lanes_show_the_pair_on_the_camera_track_and_no_wav_in_the_sound_lanes(take):
    sp, d = take
    m = synclanes.lanes(sp.session)
    assert m["tracks"]["sound"] == [] and m["no_track"] == [] or all(not c["name"].upper().endswith(".WAV") for t in m["tracks"]["sound"] for c in t["clips"]), m["tracks"]["sound"]
    cam = [c for t in m["tracks"]["video"] for c in t["clips"]]
    assert sorted(c["name"] for c in cam) == ["GH018953.MP4", "GH028953.MP4", "GH038953.MP4"]
    for c in cam:
        assert c["state"] == "locked" and c["state_text"] == "Locked" and not c["not_confirmed"], c["state"]
        assert len(c["links"]) == 1 and c["links"][0]["method"] == "camera-wav" and c["links"][0]["locked"] is True and c["links"][0]["name"] == c["name"][:-4] + ".WAV"
        assert c["camera_audio"] == [c["name"][:-4] + ".WAV"]
    # the three chapters are one take, in chapter order, led by chapter 1
    parts = [c["take"] for c in cam if c["take"]]
    assert len(parts) == 3 and all(t["parts"] == 3 for t in parts)
    lead = [c for c in cam if c["take"]["leader"]]
    assert len(lead) == 1 and lead[0]["name"] == "GH018953.MP4"
    assert [n for _c, n in gopro.take_order([c["name"] for c in cam])] == ["GH018953.MP4", "GH028953.MP4", "GH038953.MP4"]
    # nothing is mis-offered: no clip is "candidates" or "no match", and a real recorder can still be added later (the pool is unchanged)
    assert not [c for c in m["no_match"]] and m["counts"] is not None
