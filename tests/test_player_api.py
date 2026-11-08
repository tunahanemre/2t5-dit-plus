"""The built-in player's back end: /play, /media (Range), /frame (frame-exact), proxy timecode / fps / frames, chaptered takes, audio offsets, decoders, LUTs."""
import json, os, urllib.parse, urllib.request, urllib.error
import numpy as np
import pytest
from helpers_lite import lite
from pfix import pj, drain
import pmedia as M
import avsynth as S
from dit import api, avsync, db, dailies, decoders, luts, node, player, proxy
import server


@pytest.fixture
def http(pj):
    srv = server.serve("127.0.0.1", 0, server.Handler)
    port = srv.server_address[1]

    def get(path, headers=None):
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), headers=headers or {})
        try:
            with urllib.request.urlopen(r, timeout=30) as x:
                return x.status, x.read(), dict(x.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def post(path, body=None):
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method="POST", data=json.dumps(body or {}).encode(), headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=30) as x:
                return x.status, json.loads(x.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    yield get, post
    srv.shutdown()


def cid(jid, rel):
    return proxy.clip_id(jid, rel)


def play(c):
    return player.play_doc(c, request_proxy=False)


def test_native_play_range_serving_and_frame_exact_stepping(pj, http):
    get, _ = http
    jid = pj.add("CARD1", {"CLIP/A001.mp4": dict(fps=25, dur=3.0, tc="10:00:00:00")})
    c = cid(jid, "CLIP/A001.mp4")
    st, body, _h = get("/api/clips/%s/play" % c)
    d = json.loads(body)
    assert st == 200 and d["status"] == "ready" and d["kind"] == "native" and d["fps"] == 25 and d["tc_start"] == "10:00:00:00" and d["duration_frames"] == 75
    assert d["width"] == 640 and d["height"] == 360 and d["chapters"] == [{"file": "CLIP/A001.mp4", "start_frame": 0, "frames": 75}] and d["audio"][0]["kind"] == "camera"
    assert d["camera_log"] is None and d["view_lut"] is None and d["decoder_note"] is None
    # Range: whole file, a window, a suffix, an open end, and an impossible one
    size = os.path.getsize(os.path.join(pj.root, "CARD1", "CLIP", "A001.mp4"))
    st, full, h = get(d["src"])
    assert st == 200 and len(full) == size and h["Accept-Ranges"] == "bytes" and h["Content-Type"] == "video/mp4"
    st, part, h = get(d["src"], {"Range": "bytes=100-199"})
    assert st == 206 and part == full[100:200] and h["Content-Range"] == "bytes 100-199/%d" % size and h["Content-Length"] == "100"
    st, part, h = get(d["src"], {"Range": "bytes=-50"})
    assert st == 206 and part == full[-50:]
    st, part, h = get(d["src"], {"Range": "bytes=%d-" % (size - 10)})
    assert st == 206 and part == full[-10:]
    assert get(d["src"], {"Range": "bytes=%d-%d" % (size + 5, size + 9)})[0] == 416
    # frame-exact JPEGs
    for f in (0, 1, 7, 16, 33, 49, 74):
        st, jpg, h = get("/api/clips/%s/frame?f=%d&w=640" % (c, f))
        assert st == 200 and h["Content-Type"] == "image/jpeg" and M.number_of(jpg) == f, f
    st, jpg, _h = get("/api/clips/%s/frame?f=10&w=320" % c)
    from PIL import Image
    import io
    assert Image.open(io.BytesIO(jpg)).size[0] == 320 and M.number_of(jpg) == 10
    assert get("/api/clips/%s/frame?f=75&w=320" % c)[0] == 416
    assert get("/api/clips/%s/frame?f=x" % c)[0] == 400


@pytest.mark.parametrize("fps,tc", [(23.976, "01:02:03:04"), (29.97, "01:00:00;00")])
def test_ntsc_clips_are_frame_exact_too(pj, fps, tc):
    jid = pj.add("CARDN", {"N.mov": dict(fps=fps, dur=2.0, tc=tc)})
    c = cid(jid, "N.mov")
    d = play(c)
    assert d["status"] == "ready" and abs(d["fps"] - fps) < 0.01 and d["tc_start"] == tc
    for f in (0, 1, 23, 24, 25, 47):
        jpg, err = player.frame(c, f, 640)
        assert err is None and M.number_of(jpg) == f, (fps, f)


@pytest.mark.parametrize("fps,tc", [(25, "10:00:00:00"), (23.976, "01:02:03:04"), (29.97, "01:00:00;00")])
def test_proxy_keeps_tc_fps_frames_audio_and_is_frame_exact(pj, fps, tc):
    jid = pj.add("CARDP", {"P.mov": dict(fps=fps, dur=3.0, tc=tc, vcodec="prores", audio="pcm", reel="A001")})
    c = cid(jid, "P.mov")
    d0 = play(c)
    assert d0["status"] == "unsupported" and d0["can_build_proxy"]
    wk = pj.worker()
    proxy.request(jid, "P.mov", now=True)
    assert drain(wk) == 1
    d = play(c)
    assert d["status"] == "ready" and d["kind"] == "proxy" and d["proxy_state"] == "ready" and d["codec"] == "h264"
    pf = proxy.proxy_file(jid, "P.mov")
    assert "/_DIT-PROXIES/_player/" in pf and pf.startswith(pj.root)
    src, out = M.probe(os.path.join(pj.root, "CARDP", "P.mov")), M.probe(pf)
    sv, ov = [s for s in src if s["codec_type"] == "video"][0], [s for s in out if s["codec_type"] == "video"][0]
    assert ov["r_frame_rate"] == sv["r_frame_rate"] and ov["nb_read_packets"] == sv["nb_read_packets"]
    assert ov["tags"]["timecode"] == tc == d["tc_start"]                                      # proxy TC = source TC (drop-frame kept)
    assert any(s["codec_type"] == "audio" for s in out) and d["audio"][0]["kind"] == "camera"
    n = int(sv["nb_read_packets"])
    assert d["duration_frames"] == n
    for f in (0, 1, 24, 25, n - 1):
        jpg, err = player.frame(c, f, 640)
        assert err is None and M.number_of(jpg) == f % 256, (fps, f)


def test_chaptered_gopro_take_is_one_proxy_and_one_player_id(pj):
    jid = pj.add("CARDG", {"DCIM/100GOPRO/GH010001.MP4": dict(fps=25, dur=3.0, tc="10:00:00:00", offset=0), "DCIM/100GOPRO/GH020001.MP4": dict(fps=25, dur=2.0, tc="10:00:03:00", offset=100)})
    members, tk, _m = proxy.take_of(jid, "DCIM/100GOPRO/GH020001.MP4")
    assert members == ["DCIM/100GOPRO/GH010001.MP4", "DCIM/100GOPRO/GH020001.MP4"]       # a later chapter resolves to its whole take
    c = cid(jid, "DCIM/100GOPRO/GH020001.MP4")
    d0 = play(c)
    assert d0["rel"] == members[0] and d0["duration_frames"] == 125 and [x["start_frame"] for x in d0["chapters"]] == [0, 75] and d0["status"] == "unsupported"
    # frames are exact BEFORE the proxy exists (decoded from the right chapter) ...
    for f, want in ((0, 0), (74, 74), (75, 100), (124, 149)):
        jpg, err = player.frame(c, f, 640)
        assert err is None and M.number_of(jpg) == want, f
    wk = pj.worker()
    proxy.request(jid, members[1], now=True)
    assert drain(wk) == 1
    d = play(c)
    assert d["status"] == "ready" and d["kind"] == "proxy" and d["duration_frames"] == 125 and d["tc_start"] == "10:00:00:00"
    assert [(x["file"], x["start_frame"], x["frames"]) for x in d["chapters"]] == [(members[0], 0, 75), (members[1], 75, 50)]
    # ... and AFTER (the joined file is continuous across the chapter boundary)
    for f, want in ((0, 0), (74, 74), (75, 100), (124, 149)):
        jpg, err = player.frame(c, f, 640)
        assert err is None and M.number_of(jpg) == want, f
    pf = proxy.proxy_file(jid, members[0])
    assert int([s for s in M.probe(pf) if s["codec_type"] == "video"][0]["nb_read_packets"]) == 125


def test_recorder_audio_offset_is_passed_through(pj):
    jid = pj.add("CARDV", {"V.mov": dict(fps=25, dur=3.0, tc="10:00:00:00")})
    rng = np.random.default_rng(3)
    wavdir = os.path.join(pj.root, "CARDS")
    S.write_wav(os.path.join(wavdir, "SOUND", "S001.WAV"), (rng.standard_normal(48000 * 6) * 0.1).astype(np.float32).reshape(-1, 1), 48000, 24, tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Zoom F6",
                originator_ref="USZOOM1", ixml={"SCENE": "1", "TAKE": "1", "TAPE": "R1"}, tracks=["Boom"])
    aj = S.make_job(wavdir, "CARDS", ["SOUND/S001.WAV"])
    avsync.pair(jid, "V.mov", aj, "SOUND/S001.WAV", offset_samples=96123)
    d = play(cid(jid, "V.mov"))
    rec = [a for a in d["audio"] if a["kind"] == "recorder"]
    assert rec[0]["method"] == "manual" and rec[0]["method_raw"].startswith("manual")
    assert len(rec) == 1 and rec[0]["offset_samples"] == 96123 and rec[0]["sample_rate"] == 48000 and rec[0]["src"].startswith("/api/audio/%d/" % aj) and rec[0]["channels"]


def test_raw_without_decoder_says_which_download(pj, monkeypatch):
    monkeypatch.setattr(decoders, "redline", lambda: None)
    monkeypatch.setattr(decoders, "art_cmd", lambda: None)
    root = os.path.join(pj.root, "CARDR")
    os.makedirs(os.path.join(root, "A001_C001.RDC"), exist_ok=True)
    open(os.path.join(root, "A001_C001.RDC", "A001_C001_0101AB_001.R3D"), "wb").write(b"RED2" + b"\0" * 2000)
    open(os.path.join(root, "A001C001_251108_R1AB.ari"), "wb").write(b"ARRI" + b"\0" * 2000)
    jid = S.make_job(root, "CARDR", ["A001_C001.RDC/A001_C001_0101AB_001.R3D", "A001C001_251108_R1AB.ari"])
    r = play(cid(jid, "A001_C001.RDC/A001_C001_0101AB_001.R3D"))
    assert r["status"] == "needs_decoder" and "reddigitalcinema.com/download" in r["decoder_note"] and "fetch-decoders" in r["decoder_note"] and r["signup"]["url"].startswith("https://www.reddigitalcinema.com")
    a = play(cid(jid, "A001C001_251108_R1AB.ari"))
    assert a["status"] == "needs_decoder" and "arri.com" in a["decoder_note"] and a["signup"]["url"].startswith("https://www.arri.com")
    jpg, err = player.frame(cid(jid, "A001_C001.RDC/A001_C001_0101AB_001.R3D"), 0, 320)
    assert jpg is None and err[0] == 501


def test_media_on_the_other_mac_says_so(pj, monkeypatch):
    jid = pj.add("CARDO", {"O.mp4": dict(fps=25, dur=2.0)})
    db.run("UPDATE job_dest SET root=? WHERE job_id=?", ("/Volumes/not-here-xyz", jid))
    monkeypatch.setattr(node, "slot", lambda: 1)
    monkeypatch.setattr(node, "slot_of", lambda i: 0)
    d = play(cid(jid, "O.mp4"))
    assert d["on_other_mac"] is True and d["status"] == "unsupported" and "other Mac" in d["decoder_note"] and d["location"] == "other_mac"
    assert player.media(cid(jid, "O.mp4"))[0] == 404


SAMPLE_BRAW = "/Applications/Blackmagic RAW/Blackmagic RAW SDK/Media/sample.braw"


@pytest.mark.skipif(not os.path.isfile(SAMPLE_BRAW) or not decoders.braw_bin(), reason="Blackmagic RAW SDK sample / decoder not on this Mac")
def test_braw_sample_decodes_proxies_and_steps(pj):
    jid = pj.add_files("CARDB", {"A001_11080000_C001.braw": SAMPLE_BRAW, "A001_11080000_C001.sidecar": SAMPLE_BRAW.replace(".braw", ".sidecar")})
    rel = "A001_11080000_C001.braw"
    c = cid(jid, rel)
    d0 = play(c)
    assert d0["family"] == "braw" and d0["status"] == "unsupported" and d0["fps"] == 24 and d0["width"] == 4608 and d0["camera_log"] == "BMD Film Gen5" and d0["view_lut"] is None and d0["view_lut_baked"]
    jpg, err = player.frame(c, 0, 1280)                                      # the RAW is decoded straight from the source, Rec.709 by the SDK
    assert err is None and len(jpg) > 20000
    wk = pj.worker()
    proxy.request(jid, rel, now=True)
    assert drain(wk) == 1
    d = play(c)
    assert d["status"] == "ready" and d["kind"] == "proxy" and d["tc_start"] == "22:23:40:20" and d["duration_frames"] == 1 and d["height"] == 1080
    ov = [s for s in M.probe(proxy.proxy_file(jid, rel)) if s["codec_type"] == "video"][0]
    assert ov["r_frame_rate"] == "24/1" and ov["nb_read_packets"] == "1" and ov["tags"]["timecode"] == "22:23:40:20"


def test_luts_listing_files_and_show_upload(pj, http):
    get, post = http
    st, body, _h = get("/api/luts")
    L = json.loads(body)
    assert st == 200 and "arri-logc3-709" in L["by_log"].values() and "apple-log-709" in L["by_log"].values() and "LogC4" in L["gaps"]
    st, cube, h = get("/api/luts/arri-logc3-709.cube")
    txt = cube.decode()
    assert st == 200 and "LUT_3D_SIZE 33" in txt and len([x for x in txt.splitlines() if x and x[0].isdigit() or x.startswith("0")]) >= 33 ** 3
    vals = [float(x) for x in txt.splitlines()[-1].split()]
    assert all(0 <= v <= 1 for v in vals)
    assert get("/api/luts/nope.cube")[0] == 404
    # a show LUT is validated and stored
    n = 2
    rows = "\n".join("%.4f %.4f %.4f" % (r / (n - 1), g / (n - 1), 1 - b / (n - 1)) for b in range(n) for g in range(n) for r in range(n))
    st, r = post("/api/luts", {"name": "Show look", "cube": "TITLE \"x\"\nLUT_3D_SIZE 2\n" + rows + "\n", "make_default": True})
    assert st == 200 and r["lut"]["show"] and r["lut"]["size"] == 2 and db.get_setting("show_lut_id") == r["lut"]["id"]
    assert any(x["id"] == r["lut"]["id"] for x in json.loads(get("/api/luts")[1])["luts"])
    assert post("/api/luts", {"name": "bad", "cube": "LUT_3D_SIZE 2\n0 0 0\n"})[0] == 400                      # row count wrong
    assert post("/api/luts", {"name": "bad", "cube": "hello"})[0] == 400
    assert post("/api/luts", {"name": "bad", "cube": "LUT_3D_SIZE 2\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 2 2 2\n" + rows})[0] == 400
    # the 1-frame before / after preview applies the LUT: the show LUT above inverts blue, the picture changes
    jid = pj.add("CARDL", {"L.mp4": dict(fps=25, dur=1.0)})
    a, _e = player.frame(cid(jid, "L.mp4"), 3, 320)
    b, _e = player.frame(cid(jid, "L.mp4"), 3, 320, lut=r["lut"]["id"])
    assert a != b and player.frame(cid(jid, "L.mp4"), 3, 320, lut="nope-nope")[1][0] == 404


def test_library_carries_clip_ids_and_proxy_state(pj):
    jid = pj.add("CARDI", {"I.mov": dict(fps=25, dur=1.0, vcodec="prores", audio=None)})
    c = [x for x in api.library() if x["rel"] == "I.mov"][0]
    assert c["clip_id"] == cid(jid, "I.mov") and c["proxy_state"] is None
    wk = pj.worker()
    proxy.request(jid, "I.mov", now=True)
    drain(wk)
    assert [x for x in api.library() if x["rel"] == "I.mov"][0]["proxy_state"] == "ready"


@pytest.mark.skipif(not os.path.isfile(SAMPLE_BRAW) or not decoders.braw_lib(), reason="Blackmagic RAW SDK not on this Mac")
def test_braw_helper_builds_probe_and_thumbnails(pj, monkeypatch, tmp_path):
    monkeypatch.delenv("DIT_BRAW2RAW", raising=False)
    exe = decoders.braw_bin()                                           # compiled from tools/braw2raw.cpp against the SDK headers into the app data folder
    assert exe and exe.startswith(pj.root) and os.access(exe, os.X_OK)
    from dit import meta, thumbs
    t = meta.probe(SAMPLE_BRAW)
    assert t["readable"] and t["codec"] == "braw" and (t["width"], t["height"], t["fps"]) == (4608, 2592, 24.0) and t["timecode"] == "22:23:40:20" and t["camera"] == "Blackmagic URSA Mini Pro 4.6K" and t["audio_tracks"] == 1
    th = thumbs.make(SAMPLE_BRAW, str(tmp_path / "th"), "k1", t)          # the DIT app now makes BRAW thumbnails (it made none before)
    assert [x["kind"] for x in th] == ["first", "poster", "last"] and all(os.path.getsize(x["path"]) > 5000 and x["w"] == 440 for x in th)


def test_audio_method_is_normalised_for_the_player():
    for raw, want in (("timecode", "tc"), ("timecode+waveform", "tc"), ("slate+waveform", "scene-take"), ("waveform", "waveform"), ("clap", "clap"), ("manual", "manual"), ("manual (waveform)", "manual"),
                      ("camera-wav", "tc"), ("camera-wav+waveform", "tc"), (None, None), ("something-new", None)):
        assert player.norm_method(raw) == want, raw


def test_circled_is_accepted_by_clip_fields_single_and_bulk_and_listed(pj, http):
    get, post = http
    jid = pj.add("CARDK", {"A.mp4": dict(fps=25, dur=1.0), "B.mp4": dict(fps=25, dur=1.0)})
    st, r = post("/api/clip/fields", {"job_id": jid, "rel": "A.mp4", "fields": {"circled": True, "scene": "4"}})
    assert st == 200 and r["user"]["circled"]["v"] is True and "flag" not in r["user"] and r["user"]["scene"]["v"] == "4"      # circled is its own field, not the Flag
    lib = {c["rel"]: c for c in api.library()}
    assert lib["A.mp4"]["circled"] is True and lib["B.mp4"]["circled"] is False
    st, r = post("/api/clip/fields/bulk", {"clips": [{"job_id": jid, "rel": "A.mp4"}, {"job_id": jid, "rel": "B.mp4"}], "fields": {"circled": True}})
    assert st == 200 and all(u["circled"]["v"] is True for u in r["users"])
    st, r = post("/api/clip/fields", {"job_id": jid, "rel": "B.mp4", "fields": {"circled": False}})
    assert st == 200 and r["user"]["circled"]["v"] is False and {c["rel"]: c["circled"] for c in api.library()}["B.mp4"] is False
    assert post("/api/clip/fields", {"job_id": jid, "rel": "B.mp4", "fields": {"circle": True}})[0] == 400                    # a misspelling is still refused
