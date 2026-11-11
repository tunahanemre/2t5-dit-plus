"""Round 4 groups 3 and 4: slate fields (newest wins), exposure and audio metadata, ignore-audio filter, role layouts."""
import json, os, subprocess
import pytest
from helpers_lite import lite, seed, tech
from dit import db, slate, meta, reports2, columns, clipmeta

CLIPS = [{"rel": "CLIPS/A.mov", "size": 10_000_000, "tech": tech(4.0, asa=800, fstop=2.8, shutter_angle=172.8, wb_kelvin=5600, look="Rec709 warm", sensor_fps=50.0,
                                                           audio_text="1 ch, Linear PCM, 48000 Hz", audio_tracks=1, audio_names=["Int 1"], audio_rate=48000)},
         {"rel": "SOUND/S1.wav", "size": 2_000_000, "tech": {"duration": 30.0, "readable": True, "codec": "pcm_s24le", "audio_text": "2 ch, Linear PCM, 48000 Hz"}}]


def test_slate_fields_newest_wins_per_field(lite):
    jid = seed(lite, CLIPS)
    u = slate.set_fields(jid, "CLIPS/A.mov", {"scene": "12A", "shot": "3", "take": "2", "episode": "E04", "flag": True, "label": "Green", "rating": 4, "caption": "hero walk"})
    assert u["scene"]["v"] == "12A" and u["flag"]["v"] is True and u["rating"]["v"] == 4
    slate.set_fields(jid, "CLIPS/A.mov", {"caption": "hero walk, take 2 is the one"})
    m = json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=?", (jid,))["meta_json"])
    assert slate.get(m, "caption") == "hero walk, take 2 is the one" and slate.get(m, "scene") == "12A"        # an edit of one field leaves the others alone
    # two edits of the SAME field from two places: the newer stamp wins whatever the arrival order
    a = {"caption": {"v": "older", "ts": "2026-11-07T10:00:00.000Z", "by": 0}}
    b = {"caption": {"v": "newer", "ts": "2026-11-07T10:00:01.000Z", "by": 1}}
    assert slate.merge(a, b)["caption"]["v"] == "newer" and slate.merge(b, a)["caption"]["v"] == "newer"
    tie_a = {"caption": {"v": "x", "ts": "T", "by": 0}}; tie_b = {"caption": {"v": "y", "ts": "T", "by": 1}}
    assert slate.merge(tie_a, tie_b)["caption"]["v"] == slate.merge(tie_b, tie_a)["caption"]["v"] == "y"           # a tie: both Macs pick the same one
    for bad in ({"rating": 9}, {"label": "Mauve"}, {"nope": 1}):
        with pytest.raises(ValueError):
            slate.set_fields(jid, "CLIPS/A.mov", bad)
    with pytest.raises(KeyError):
        slate.set_fields(jid, "nope.mov", {"scene": "1"})


def test_slate_survives_a_fresh_probe(lite):
    """clipmeta.build writes a new record from the file; the typed fields must be carried over."""
    root = os.path.join(lite.root, "volA", "P", "D01", "A001"); os.makedirs(os.path.join(root, "CLIPS"))
    src = os.path.join(root, "CLIPS", "A.mp4")
    subprocess.run([meta.tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "testsrc=d=1:s=320x180:r=25", "-f", "lavfi", "-i", "sine=d=1:r=48000", "-c:v", "libx264", "-c:a", "pcm_s16le", "-f", "mov", src], check=True)
    jid = seed(lite, [{"rel": "CLIPS/A.mp4", "size": os.path.getsize(src), "tech": tech()}])
    slate.set_fields(jid, "CLIPS/A.mp4", {"scene": "7", "label": "Blue"})
    db.run("UPDATE job_file SET src_hash='abc' WHERE job_id=?", (jid,))
    recs = clipmeta.build(jid, root)
    m = json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=?", (jid,))["meta_json"])
    assert slate.get(m, "scene") == "7" and slate.get(m, "label") == "Blue"
    t = recs[0]["technical"]
    assert t["audio_tracks"] and t["audio_text"] == "1 ch, Linear PCM, 48000 Hz"        # audio metadata from ffprobe


def test_exposure_normalised_from_exif():
    e = {"ISO": 800.0, "FNumber": 2.8, "ColorTemperature": 5600, "LookName": "Show LUT", "CaptureFrameRate": 50, "ExposureTime": 0.02, "LensModel": "Cooke 35", "Tint": -1.5}
    x = meta.exposure_from_exif(e, 25)
    assert x["asa"] == 800 and x["fstop"] == 2.8 and x["wb_kelvin"] == 5600 and x["look"] == "Show LUT" and x["sensor_fps"] == 50.0 and x["lens_model"] == "Cooke 35"
    assert x["shutter_angle"] == 180.0                                      # 1/50 s at 25 fps
    assert meta.exposure_from_exif({"ShutterAngle": 172.8, "ExposureTime": 0.02}, 25)["shutter_angle"] == 172.8     # the tag beats the calculation
    assert meta.exposure_from_exif({}, 25) == {}                            # nothing invented
    assert "asa" not in meta.exposure_from_exif({"ISO": "n/a"}, 25)


def test_audio_info():
    a = meta.audio_info([{"codec_name": "pcm_s24le", "channels": 1, "sample_rate": "48000", "bits_per_raw_sample": "24", "tags": {"handler_name": "SoundHandler"}},
                         {"codec_name": "pcm_s24le", "channels": 1, "sample_rate": "48000", "tags": {"title": "Boom"}}])
    assert a["audio_text"] == "2 ch, Linear PCM, 48000 Hz" and a["audio_tracks"] == 2 and a["audio_names"] == ["Int 1", "Boom"] and a["audio_bits"] == 24
    assert meta.audio_info([]) == {}


def test_role_layouts_and_columns(lite):
    jid = seed(lite, CLIPS)
    slate.set_fields(jid, "CLIPS/A.mov", {"scene": "12A", "shot": "3", "take": "2", "label": "Red", "rating": 5, "flag": True, "caption": "hero"})
    db.set_setting("report_header", {"roles": {"dit": "Tuna", "sound_mixer": "Mix"}})
    for name in columns.ROLE_LAYOUTS + ["Thumbnail Report"]:
        assert all(c in columns.COLS for c in columns.LAYOUTS[name]), name
        assert name in reports2.layouts()
    assert len(columns.LAYOUTS["DIT"]) >= 20 and "ASA" in columns.LAYOUTS["DIT"]
    doc = reports2.clips_doc(jid, "DIT")
    tbl = lambda d: [s for s in d["sections"] if s.get("table") and s["h"] not in ("Report Summary", "Production Info")][0]["table"]          # a Production Info box (filled roles) may sit before the table
    t = tbl(doc); row = dict(zip(t["cols"], t["rows"][0]))
    assert row["ASA"] == "800" and row["F-stop"] == "2.8" and row["Shutter"] == "172.8°" and row["White balance"] == "5600 K" and row["Scene"] == "12A" and row["Take"] == "2" and row["Look"] == "Rec709 warm"
    ui = dict(zip(tbl(reports2.clips_doc(jid, "UserInfo"))["cols"], tbl(reports2.clips_doc(jid, "UserInfo"))["rows"][0]))
    assert ui["Flag"] == "flagged" and ui["Label"] == "Red" and ui["Rating"] == "5" and ui["Caption"] == "hero" and ui["DIT"] == "Tuna"
    au = tbl(reports2.clips_doc(jid, "Audio Info"))
    assert au["rows"][0][au["cols"].index("Audio codec")] == "1 ch, Linear PCM, 48000 Hz"
    # the key/value card of the thumbnail report
    th = reports2.thumb_doc(jid, opts={"card_layout": "Thumbnail Report"})
    card = [x for x in th["sections"] if x.get("thumbs")][0]["thumbs"][0]["kv"]
    assert [k for k, _ in card] == columns.LAYOUTS["Thumbnail Report"] and dict(card)["Scene"] == "12A"
    h = reports2.render_html(th).decode()
    assert "class='kv card'" in h and reports2.render_pdf(th)[:5] == b"%PDF-"
    # ignore audio clips filter on the thumbnail report
    names = [t["name"] for t in [x for x in reports2.thumb_doc(jid, opts={"ignore_audio": True})["sections"] if x.get("thumbs")][0]["thumbs"]]
    assert names == ["CLIPS/A.mov"]
