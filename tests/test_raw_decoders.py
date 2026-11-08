"""RED (REDline) and ARRIRAW (art-cmd) through the player / proxy / dailies engine, on REAL official sample clips.

The real-decoder tests skip cleanly when a decoder or its sample is not on the Mac running the suite (a laptop without the 700 MB samples, a checkout without bin/fetch-decoders.sh).
Samples (free, official; folder kept out of git):
  ARRI  ALEXA 35 Xtreme, MXF/ARRIRAW, 2048x1152, 165 frames, 24 fps, TC 13:23:05:17, 2 mono audio tracks  (ftp2.arri.de, ARRI's public sample-footage login)
  RED   KOMODO 6K S35 "Skate", REDCODE LQ, 4096x2160, 337 frames, shot at 59.94 and played back at 23.976, Abs TC 00:41:53:16, no audio  (reddigitalcinema.com/downloads, free RED account)
Override the folder with DIT_TEST_RAW_SAMPLES. The checks that need no decoder (parsers, checksum pin, family detection, needs_decoder) always run."""
import io, json, os
import numpy as np
import pytest
from helpers_lite import lite
from pfix import pj, drain
import pmedia as M
from dit import dailies, db, decoders, meta, player, proxy, thumbs
from dit.dailies import create_job, get_preset

SAMPLES = os.environ.get("DIT_TEST_RAW_SAMPLES") or __import__("tempfile").gettempdir() + "/dit-sandbox/_tmp/dit-raw-samples"
ARRI_FILE = os.path.join(SAMPLES, "DW0001C021_251020_132307_a1I7H.mxf")
RED_FILE = os.path.join(SAMPLES, "red", "A007_A039_1108RZ_001.R3D")

CASES = {
    "arri": dict(path=ARRI_FILE, tool=decoders.art_cmd, rel="DW0001C021_251020_132307_a1I7H.mxf", fps=24.0, ratio="24/1", frames=165, tc="13:23:05:17", tc_out="13:23:12:14", w=2048, h=1152,
                 reel="DW0001_1I7H", camera="ARRI ALEXA 35", audio=True, codec="arriraw"),
    "r3d": dict(path=RED_FILE, tool=decoders.redline, rel="A007_A039_1108RZ_001.R3D", fps=23.976, ratio="24000/1001", frames=337, tc="00:41:53:16", tc_out="00:42:07:17", w=4096, h=2160,
                reel="A007_A039_1108RZ", camera="KOMODO 6K", audio=False, codec="r3d"),
}


def have(fam):
    c = CASES[fam]
    return bool(os.path.isfile(c["path"]) and c["tool"]())


raw_param = pytest.mark.parametrize("fam", [pytest.param(f, marks=pytest.mark.skipif(not have(f), reason="%s decoder or its sample clip is not on this Mac" % f)) for f in CASES])


def cid(jid, rel):
    return proxy.clip_id(jid, rel)


def play(c):
    return player.play_doc(c, request_proxy=False)


def mae(a, b):
    from PIL import Image
    x = np.asarray(Image.open(io.BytesIO(a)).convert("RGB"), dtype=np.float32)
    y = np.asarray(Image.open(io.BytesIO(b)).convert("RGB"), dtype=np.float32)
    return float(np.abs(x - y).mean())


def video(streams):
    return [s for s in streams if s["codec_type"] == "video"][0]


# ---------------------------------------------------------------------------------------------------------------- no decoder needed
REDLINE_TEXT = "[11-08-11-46-17-340362]<0x202d81e40> Warning: Using REDline default settings.\n\nClip Name:\tA007_A039_1108RZ_001.R3D\nReelID:\tA007_A039_1108RZ\nCamera Model:\tKOMODO 6K\nCamera PIN:\tKMDXX000032\n" \
               "Date:\t20211108\nFrame Width:\t4096\nFrame Height:\t2160\nFPS:\t23.976024627685547\nRecord FPS:\t59.939998626708984\nTotal Frames:\t337\nAbs TC:\t00:41:53:16\n" \
               "Edge TC:\t01:28:17:06\nCamera Audio Channels:\t0\nFile Segments:\t1\nScene:\t\nTake:\t039\nLens:\t\nLens:\t\n"


def test_redline_header_parser_reads_rate_frames_and_abs_timecode():
    i = decoders._parse_redline_meta(REDLINE_TEXT)
    assert (i["width"], i["height"], i["fps"], i["record_fps"], i["frames"]) == (4096, 2160, 23.976, 59.94, 337)
    assert i["timecode"] == "00:41:53:16" and i["edge_tc"] == "01:28:17:06" and i["reel"] == "A007_A039_1108RZ" and i["camera_type"] == "KOMODO 6K" and i["take"] == "039" and i["clip"] == "A007_A039_1108RZ_001"
    assert i["audio_channels"] == 0 and i["date"] == "2021-11-08" and i["serial"] == "KMDXX000032"
    assert decoders._parse_redline_meta("Clip Name:\tx.R3D\n") is None and decoders._parse_redline_meta("") is None


def test_arri_header_parser_reads_rate_frames_first_timecode_and_slate():
    doc = {"clipBasedMetadataSets": [{"metadataSetName": "Clip Info", "metadataSetPayload": {"clipDuration": 165, "videoCodec": "ARRIRAW uncompressed"}},
                                     {"metadataSetName": "Image Size", "metadataSetPayload": {"displayRect": {"width": 2048, "height": 1152}}},
                                     {"metadataSetName": "Project Rate", "metadataSetPayload": {"timebase": "24000/1001", "dropframe": False}}],
           "descriptiveMetadataSets": [{"metadataSetName": "Camera Device", "metadataSetPayload": {"cameraModel": "ARRI ALEXA 35", "cameraSerialNumber": "70253"}},
                                       {"metadataSetName": "Slate Info", "metadataSetPayload": {"reelName": "DW0001_1I7H", "clipName": "DW0001C021", "scene": "10A", "take": "19"}}],
           "frameBasedMetadata": {"frames": [{"frameNo": 0, "timecode": "13:23:05:17"}]}}
    i = decoders._parse_arri_meta(doc)
    assert (i["width"], i["height"], i["frames"], i["timecode"], i["reel"], i["rate"]) == (2048, 1152, 165, "13:23:05:17", "DW0001_1I7H", [24000, 1001]) and abs(i["fps"] - 23.976) < 0.001
    assert decoders._parse_arri_meta({}) is None


def test_decoder_pin_missing_mismatch_and_ok(tmp_path, monkeypatch):
    man = tmp_path / "MANIFEST.json"
    bin_ = tmp_path / "d" / "redline" / "REDline"
    bin_.parent.mkdir(parents=True)
    bin_.write_bytes(b"#!/bin/sh\necho hi\n")
    os.chmod(bin_, 0o755)
    import hashlib
    sha = hashlib.sha256(bin_.read_bytes()).hexdigest()
    monkeypatch.setattr(decoders, "MANIFEST", str(man))
    monkeypatch.setattr(decoders, "DECODER_DIRS", [str(tmp_path / "d")])
    monkeypatch.delenv("DIT_DECODERS_DIR", raising=False)
    monkeypatch.delenv("DIT_REDLINE", raising=False)
    monkeypatch.setattr(decoders, "REDLINE_CANDIDATES", [])
    man.write_text(json.dumps({"files": {decoders.REDLINE_REL: {"sha256": sha}}}))
    assert decoders.vendored(decoders.REDLINE_REL) == (str(bin_), "ok") and decoders.redline() == str(bin_)
    man.write_text(json.dumps({"files": {decoders.REDLINE_REL: {"sha256": "0" * 64}}}))
    assert decoders.vendored(decoders.REDLINE_REL) == (str(bin_), "mismatch") and decoders.redline() is None            # a changed binary is NOT used (like the bundled ffmpeg)
    assert "checksum" in decoders.note_for("r3d")
    assert decoders.vendored(decoders.ARTCMD_REL) == (None, "missing") and decoders.art_cmd() is None and "not installed" in decoders.note_for("arri")


def test_arri_mxf_that_ffprobe_cannot_decode_is_arriraw_but_a_readable_one_is_not():
    assert decoders.family("A.mxf", {"readable": True, "codec": "unknown", "width": 0}) == "arri"
    assert decoders.family("A.mxf", {"readable": True, "codec": "arriraw", "width": 2048, "raw_family": "arri"}) == "arri"
    assert decoders.family("A.mxf", {"readable": True, "codec": "prores", "width": 1920}) == "ffmpeg"                  # ARRI ProRes MXF: ffmpeg reads it
    assert decoders.family("A.mxf", {"readable": True, "codec": "pcm_s24le", "width": None}) == "ffmpeg"               # a sound recorder's MXF
    assert decoders.family("A.R3D") == "r3d" and decoders.family("A.ari") == "arri"


@pytest.mark.parametrize("fam,name", [("r3d", "C001_A001.R3D"), ("arri", "C001_A001.ari")])
def test_missing_decoder_says_needs_decoder_with_the_reason(pj, monkeypatch, fam, name):
    monkeypatch.setattr(decoders, "redline", lambda: None)
    monkeypatch.setattr(decoders, "art_cmd", lambda: None)
    jid = pj.add_files("CARDX", {name: os.path.join(os.path.dirname(os.path.abspath(__file__)), "pfix.py")})        # any bytes: the family comes from the extension
    d = play(cid(jid, name))
    assert d["family"] == fam and d["status"] == "needs_decoder" and d["decoder_note"] and d["signup"]["url"].startswith("https://")
    assert decoders.can_decode(fam) is False and decoders.status()[fam]["installed"] is False


# ---------------------------------------------------------------------------------------------------------------- real decoders on the official samples
@raw_param
def test_probe_reads_exact_fps_frames_timecode_name_and_camera(pj, fam):
    c = CASES[fam]
    jid = pj.add_links("CARD" + fam.upper(), {c["rel"]: c["path"]})
    t = meta.probe(c["path"])
    assert t["readable"] and t["codec"] == c["codec"] and (t["width"], t["height"]) == (c["w"], c["h"]) and abs(t["fps"] - c["fps"]) < 0.001
    assert t["timecode"] == c["tc"] and t["camera"] == c["camera"] and t["reel"] == c["reel"]
    assert round(t["duration"] * t["fps"]) == c["frames"] and t["tc_out"] == c["tc_out"]
    d = play(cid(jid, c["rel"]))
    assert d["family"] == fam and d["fps"] == t["fps"] and d["tc_start"] == c["tc"] and d["duration_frames"] == c["frames"] and (d["width"], d["height"]) == (c["w"], c["h"])
    assert d["status"] == "unsupported" and d["can_build_proxy"] and d["view_lut_baked"] and d["name"] == c["rel"] and d["decoder_note"]
    assert decoders.status()[fam]["installed"] and decoders.status()[fam]["pin"] == "ok" and decoders.status()[fam]["version"]


@raw_param
def test_three_thumbnails_come_from_the_vendor_decoder(pj, fam, tmp_path):
    c = CASES[fam]
    t = meta.probe(c["path"])
    th = thumbs.make(c["path"], str(tmp_path / "th"), "k-" + fam, t)
    assert [x["kind"] for x in th] == ["first", "poster", "last"] and [x["frame"] for x in th] == [0, (c["frames"] - 1) // 2, c["frames"] - 1]
    assert all(os.path.getsize(x["path"]) > 5000 and x["w"] == 440 for x in th)
    a, b = [open(x["path"], "rb").read() for x in th[:2]]
    assert a != b                                                                                                       # different frames, different pictures


@raw_param
def test_frame_endpoint_is_exact_and_matches_the_proxy_frame_for_frame(pj, fam):
    c = CASES[fam]
    jid = pj.add_links("CARD" + fam.upper(), {c["rel"]: c["path"]})
    k = cid(jid, c["rel"])
    n = c["frames"]
    picks = [0, 1, n // 3, n // 2, n - 2, n - 1]
    src = {}
    for f in picks + [n // 3 + 3, n // 2 + 3]:
        jpg, err = player.frame(k, f, 640)                                       # decoded straight from the source by the vendor tool
        assert err is None and len(jpg) > 8000, (f, err)
        src[f] = jpg
    assert player.frame(k, n, 640)[1][0] == 416                                  # one past the end
    assert mae(src[0], src[n - 1]) > 1.0                                         # the clip really moves: frame numbers are distinguishable
    wk = pj.worker()
    proxy.request(jid, c["rel"], now=True)
    assert drain(wk) == 1
    d = play(k)
    assert d["status"] == "ready" and d["kind"] == "proxy" and d["duration_frames"] == n and abs(d["fps"] - c["fps"]) < 0.001 and d["tc_start"] == c["tc"]
    for f in picks:                                                              # the proxy's frame f is the source's frame f (H.264 noise aside), not f +/- 3
        p, err = player.frame(k, f, 640)
        assert err is None
        own = mae(src[f], p)
        for g in ((n // 3 + 3) if f == n // 3 else None, (n // 2 + 3) if f == n // 2 else None):
            if g:
                assert own < mae(src[g], p), (f, g, own)
        assert own < 6.0, (f, own)


@raw_param
def test_player_proxy_keeps_name_fps_timecode_frames_and_audio(pj, fam):
    c = CASES[fam]
    jid = pj.add_links("CARDP" + fam.upper(), {c["rel"]: c["path"]})
    wk = pj.worker()
    proxy.request(jid, c["rel"], now=True)
    assert drain(wk) == 1
    pf = proxy.proxy_file(jid, c["rel"])
    assert pf and "/_DIT-PROXIES/_player/" in pf and os.path.basename(pf) == os.path.splitext(c["rel"])[0] + ".mp4"
    out = M.probe(pf)
    ov = video(out)
    assert ov["r_frame_rate"] == c["ratio"] and int(ov["nb_read_packets"]) == c["frames"]                              # exact rate and frame count, never converted
    assert ov["tags"]["timecode"] == c["tc"] and ov["codec_name"] == "h264" and ov["height"] <= 1080
    assert bool([s for s in out if s["codec_type"] == "audio"]) == c["audio"]
    assert proxy.get_state(jid, c["rel"])["decoder"] == fam
    # nothing of ours is left next to it
    left = [f for f in os.listdir(os.path.dirname(pf)) if f.startswith("dit-px-") or ".part-" in f]
    assert left == []


@raw_param
def test_review_daily_matches_the_source(pj, fam):
    c = CASES[fam]
    jid = pj.add_links("CARDD" + fam.upper(), {c["rel"]: c["path"]})
    pid = create_job(get_preset("dailies"), [(jid, c["rel"])])
    wk = pj.worker()
    assert drain(wk) == 1
    row = db.q("SELECT * FROM pjob_clip WHERE pjob=?", (pid,))[0]
    assert row["state"] == "done", row["reason"]
    f = os.path.join(row["out_root"], row["out_rel"])
    out = M.probe(f)
    ov = video(out)
    tags = {k: v for s in out for k, v in (s.get("tags") or {}).items()}
    assert os.path.splitext(os.path.basename(f))[0] == os.path.splitext(c["rel"])[0]                                   # same name
    assert ov["r_frame_rate"] == c["ratio"] and int(ov["nb_read_packets"]) == c["frames"]                              # same fps, same frame count
    assert tags["timecode"] == c["tc"] and tags["reel_name"] == c["reel"]                                               # same start TC, the camera's reel
    assert ov["width"] == 1920
    v = json.loads(row["verify_json"])
    assert v["ok"] and all(x["ok"] for x in v["checks"].values()), v


@raw_param
def test_edit_proxy_prores_keeps_the_source_timecode_and_frames(pj, fam):
    c = CASES[fam]
    jid = pj.add_links("CARDE" + fam.upper(), {c["rel"]: c["path"]})
    pid = create_job(get_preset("edit"), [(jid, c["rel"])])
    assert drain(pj.worker()) == 1
    row = db.q("SELECT * FROM pjob_clip WHERE pjob=?", (pid,))[0]
    assert row["state"] == "done", row["reason"]
    out = M.probe(os.path.join(row["out_root"], row["out_rel"]))
    ov = video(out)
    assert ov["codec_name"] == "prores" and ov["r_frame_rate"] == c["ratio"] and int(ov["nb_read_packets"]) == c["frames"]
    assert any(s.get("tags", {}).get("timecode") == c["tc"] for s in out)


@raw_param
def test_stop_mid_decode_leaves_nothing_behind(pj, fam):
    c = CASES[fam]
    r = dailies.Runner()
    r.stop_ev.set()                                                              # Stop pressed while the vendor tool runs: it is killed and Stopped is raised
    argv, out, env, err = decoders.intermediate_cmd(fam, c["path"], 640, pj.root, "lt")
    assert err is None
    with pytest.raises(dailies.Stopped):
        r.run_tool(argv, env, cwd=pj.root)
    assert not r.pids()
