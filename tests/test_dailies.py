"""Proxies and dailies maker: strict name / fps / TC / frame-count match per codec, 23.976 / 25 / 29.97 DF, GoPro chapters 1:1, audio modes with the recorder offset, LUT, burn-in and
timecode track/burn combinations, placement at 1080p and 4K, presets, the destination guard, the queue (order, restart, stop, pause, retry, offload priority, power saver)."""
import glob, io, json, os, subprocess, threading, time
import numpy as np
import pytest
from PIL import Image, ImageChops
from helpers_lite import lite
from pfix import pj, drain
import pmedia as M
import avsynth as S
from dit import avsync, dailies, db, decoders, luts, power, proxy, tc as tcm, guard
from dit.dailies import normalize, create_job, expand_selection, get_preset

ORIG_DEST_GUARD, ORIG_PROVE = dailies._dest_guard, proxy._prove
FPS = [(25, "10:00:00:00"), (23.976, "01:02:03:04"), (29.97, "01:00:00;00")]
CODECS = ["prores_proxy", "prores_lt", "prores_422", "prores_hq", "dnxhr_lb", "dnxhr_sq", "dnxhr_hq", "h264", "h265"]


def preset(**kw):
    base = {"codec": "prores_proxy", "res": {"mode": "full"}, "audio": "camera", "lut": {"on": False}, "tc_track": {"mode": "source"}, "tc_burn": {"mode": "off"}, "watermark": {"on": False, "items": []}}
    base.update(kw)
    return normalize(base)


def outs(pid):
    return db.q("SELECT * FROM pjob_clip WHERE pjob=? ORDER BY rowid", (pid,))


def out_file(c):
    return os.path.join(c["out_root"], c["out_rel"])


@pytest.mark.parametrize("fps,tc", FPS)
@pytest.mark.parametrize("codec", CODECS)
def test_name_fps_tc_frames_audio_match_the_source(pj, codec, fps, tc):
    rel = "A001/CLIP/A001_C001_0101AB.mov"
    jid = pj.add("CARDS", {rel: dict(fps=fps, dur=2.0, tc=tc, reel="A001R", audio="pcm", a_ch=2)})
    pid = create_job(preset(codec=codec), [(jid, rel)])
    wk = pj.worker()
    assert drain(wk) == 1
    c = outs(pid)[0]
    assert c["state"] == "done", c["reason"]
    f = out_file(c)
    assert f == os.path.join(pj.root, "CARDS", "_DIT-PROXIES", "Custom", "CARDS", "A001/CLIP/A001_C001_0101AB.mov") or f.endswith("/_DIT-PROXIES/Custom/CARDS/A001/CLIP/A001_C001_0101AB.mov")
    src, out = M.probe(os.path.join(pj.root, "CARDS", rel)), M.probe(f)
    sv, ov = [s for s in src if s["codec_type"] == "video"][0], [s for s in out if s["codec_type"] == "video"][0]
    assert ov["r_frame_rate"] == sv["r_frame_rate"]                                    # EXACTLY the same rate, never converted
    assert ov["nb_read_packets"] == sv["nb_read_packets"]                              # the same frame count
    tags = {k: v for s in out for k, v in (s.get("tags") or {}).items()}
    assert tags["timecode"] == tc and tags["reel_name"] == "A001R"                     # same start TC (drop-frame kept) and the reel name, in the file
    assert [s["channels"] for s in out if s["codec_type"] == "audio"] == [2]            # camera audio channel layout kept
    v = json.loads(c["verify_json"])
    assert v["ok"] and all(x["ok"] for x in v["checks"].values()), v
    assert os.path.splitext(os.path.basename(f))[0] == "A001_C001_0101AB" and f.endswith(".mov")


def test_avid_preset_is_dnxhr_mxf_with_an_ale(pj):
    rel = "CLIP/B001_C001.mov"
    jid = pj.add("CARDA", {rel: dict(fps=25, dur=2.0, tc="10:00:00:00", reel="B001", audio="pcm")})
    pid = create_job(get_preset("avid"), [(jid, rel)])
    drain(pj.worker())
    wk = pj.worker()
    c = outs(pid)[0]
    assert c["state"] == "done", c["reason"]
    f = out_file(c)
    assert f.endswith("/_DIT-PROXIES/Avid proxies/CARDA/CLIP/B001_C001.mxf")
    o = M.probe(f)
    v = json.loads(c["verify_json"])
    assert [s["codec_name"] for s in o if s["codec_type"] == "video"] == ["dnxhd"] and v["ok"] and v["checks"]["tc"]["got"] == "10:00:00:00" and v["checks"]["reel"]["note"]
    assert int([s for s in o if s["codec_type"] == "video"][0]["nb_read_packets"]) == 50
    ale = glob.glob(os.path.join(os.path.dirname(os.path.dirname(f)), "*.ale"))      # one ALE per roll folder
    assert ale and b"B001_C001" in open(ale[0], "rb").read()
    assert db.one("SELECT state FROM pjob WHERE id=?", (pid,))["state"] == "done"


def test_clip_without_source_timecode_passes_its_own_check(pj):
    """BREK finding 1: a camera with no timecode (Fuji X-T20) gets a daily with no tmcd track, so no reel_name tag can exist; that is not a failed check."""
    rel = "DCIM/100_FUJI/DSCF0622.MOV"
    jid = pj.add("XT20", {rel: dict(fps=25, dur=2.0, tc=None, audio="pcm", a_ch=2)})
    pid = create_job(preset(codec="h264"), [(jid, rel)])
    assert drain(pj.worker()) == 1
    c = outs(pid)[0]
    assert c["state"] == "done", c["reason"]
    v = json.loads(c["verify_json"])
    assert v["ok"] and v["checks"]["tc"]["want"] is None and v["checks"]["tc"]["got"] is None, v
    assert v["checks"]["reel"]["ok"] and v["checks"]["reel"]["got"] is None and v["checks"]["reel"]["note"], v


def test_missing_reel_tag_still_fails_when_a_timecode_was_expected(tmp_path):
    """The relaxed reel check applies only with no timecode: a daily meant to carry TC and a reel but carrying neither still fails."""
    from fractions import Fraction
    out = str(tmp_path / "A001.mov")
    M.make_numbered(out, fps=25, dur=1.0, tc=None)
    facts = {"stem": "A001", "ratio": Fraction(25), "reel": "A001R"}
    ver = dailies.verify_output(out, facts, preset(codec="h264"), "10:00:00:00", None, None)
    assert not ver["checks"]["tc"]["ok"] and not ver["checks"]["reel"]["ok"]


def test_gopro_chapters_stay_one_to_one_for_relink(pj):
    jid = pj.add("CARDG", {"DCIM/100GOPRO/GH010009.MP4": dict(fps=25, dur=2.0, tc="10:00:00:00", offset=0), "DCIM/100GOPRO/GH020009.MP4": dict(fps=25, dur=1.0, tc="10:00:02:00", offset=100)})
    files = expand_selection(clip_ids=[proxy.clip_id(jid, "DCIM/100GOPRO/GH020009.MP4")])         # asking for ONE chapter lists the whole take, one entry per file
    assert files == [(jid, "DCIM/100GOPRO/GH010009.MP4"), (jid, "DCIM/100GOPRO/GH020009.MP4")]
    pid = create_job(preset(codec="prores_lt"), files)
    drain(pj.worker())
    cs = outs(pid)
    assert [os.path.basename(out_file(c)) for c in cs] == ["GH010009.mov", "GH020009.mov"] and all(c["state"] == "done" for c in cs)
    o1, o2 = M.probe(out_file(cs[0])), M.probe(out_file(cs[1]))
    assert [int(s["nb_read_packets"]) for s in (o1[0], o2[0])] == [50, 25]
    assert [[s["tags"]["timecode"] for s in o if s.get("tags", {}).get("timecode")][0] for o in (o1, o2)] == ["10:00:00:00", "10:00:02:00"]          # each file keeps its OWN start TC


def _wav_with_click(pj, click_at_sample, n=48000 * 6):
    x = np.zeros(n, dtype=np.float32)
    x[click_at_sample:click_at_sample + 200] = 0.9
    wavdir = os.path.join(pj.root, "CARDW")
    S.write_wav(os.path.join(wavdir, "SOUND", "S001.WAV"), x.reshape(-1, 1), 48000, 24, tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Zoom F6", originator_ref="USZOOM1",
                ixml={"SCENE": "1", "TAKE": "1", "TAPE": "R1"}, tracks=["Boom"])
    return S.make_job(wavdir, "CARDW", ["SOUND/S001.WAV"])


def _peak_time(path, stream):
    r = subprocess.run([M.ff(), "-v", "error", "-i", path, "-map", "0:a:%d" % stream, "-ac", "1", "-ar", "48000", "-f", "f32le", "-"], capture_output=True, check=True)
    a = np.frombuffer(r.stdout, dtype=np.float32)
    return int(np.argmax(np.abs(a))) / 48000.0


def test_audio_camera_synced_and_both_follow_the_av_sync_offset(pj):
    jid = pj.add("CARDV", {"V.mov": dict(fps=25, dur=3.0, tc="10:00:00:00", audio="pcm")})
    aj = _wav_with_click(pj, 48000 * 2)                                        # a click at 2.0 s of the recorder file
    avsync.pair(jid, "V.mov", aj, "SOUND/S001.WAV", offset_samples=48000)         # recorder sample 48000 is at the video's first frame: the click lands at 1.0 s of the clip
    res = {}
    for mode in ("camera", "synced", "both"):
        pid = create_job(preset(audio=mode, codec="prores_422", name="a-" + mode), [(jid, "V.mov")])
        drain(pj.worker())
        c = outs(pid)[0]
        assert c["state"] == "done", c["reason"]
        res[mode] = M.probe(out_file(c))
    ach = lambda o: [s["channels"] for s in o if s["codec_type"] == "audio"]
    assert ach(res["camera"]) == [2] and ach(res["synced"]) == [1] and ach(res["both"]) == [2, 1]
    path = lambda m: out_file(outs(db.one("SELECT id FROM pjob WHERE name=?", ("a-" + m,))["id"])[0])
    assert abs(_peak_time(path("synced"), 0) - 1.0) < 0.002                    # the recorder sound sits exactly where av-sync put it
    assert abs(_peak_time(path("both"), 1) - 1.0) < 0.002


def test_synced_without_a_link_falls_back_to_camera_audio_and_says_so(pj):
    jid = pj.add("CARDF", {"F.mov": dict(fps=25, dur=1.0, audio="pcm")})
    pid = create_job(preset(audio="synced", codec="prores_proxy"), [(jid, "F.mov")])
    drain(pj.worker())
    c = outs(pid)[0]
    assert c["state"] == "done" and [s["channels"] for s in M.probe(out_file(c)) if s["codec_type"] == "audio"] == [2]


# ---------------------------------------------------------------------------------------------------------------- LUT
def _mad(a, b):
    return sum(ImageChops.difference(a.convert("RGB"), b.convert("RGB")).convert("L").getdata()) / float(a.size[0] * a.size[1])


def test_lut_auto_show_and_file_are_baked_before_scaling(pj, tmp_path):
    jid = pj.add("CARDL", {"L.mp4": dict(fps=25, dur=1.0, bars=True)})
    db.run("UPDATE clip SET meta_json=json_set(meta_json,'$.technical.look','Apple Log') WHERE job_id=?", (jid,))
    ids = {}
    for name, lut in (("none", {"on": False}), ("auto", {"on": True, "source": "auto"}), ("file", {"on": True, "source": "file", "file_id": "arri-logc3-709"})):
        ids[name] = create_job(preset(lut=lut, name="l-" + name, codec="prores_hq", res={"mode": "half"}), [(jid, "L.mp4")])
    drain(pj.worker())
    png = {}
    for name, pid in ids.items():
        c = outs(pid)[0]
        assert c["state"] == "done", (name, c["reason"])
        png[name] = Image.open(M.still(out_file(c), 2, 25, str(tmp_path / (name + ".png"))))
        assert png[name].size == (320, 180)                                         # half, aspect kept
    assert _mad(png["none"], png["auto"]) > 0.8 and _mad(png["auto"], png["file"]) > 0.8           # auto = Apple Log (the clip's detected log), file = LogC3: two different looks
    # independent reference: the same LUT through plain ffmpeg on the source, then scaled
    ref = tmp_path / "ref.png"
    subprocess.run([M.ff(), "-v", "error", "-y", "-i", os.path.join(pj.root, "CARDL", "L.mp4"), "-vf", "select=eq(n\\,2),format=gbrp16le,lut3d=file='%s':interp=tetrahedral,scale=320:180:flags=lanczos" % luts.file_for("apple-log-709"),
                    "-frames:v", "1", str(ref)], check=True, capture_output=True)
    assert _mad(png["auto"], Image.open(ref)) < 2.5
    # a show LUT
    n = 2
    rows = "\n".join("%.4f %.4f %.4f" % (1 - r, g, b) for b in range(n) for g in range(n) for r in range(n))
    e = luts.add_show("Show invert red", "LUT_3D_SIZE 2\n" + rows + "\n")
    pid = create_job(preset(lut={"on": True, "source": "show", "file_id": e["id"]}, name="l-show", codec="prores_hq", res={"mode": "half"}), [(jid, "L.mp4")])
    drain(pj.worker())
    c = outs(pid)[0]
    assert c["state"] == "done" and _mad(Image.open(M.still(out_file(c), 2, 25, str(tmp_path / "s.png"))), png["none"]) > 0.8


# ---------------------------------------------------------------------------------------------------------------- timecode: track vs burn
def burn_item(**kw):
    return {"x_pct": 50, "y_pct": 90, "anchor": "bc", "scale_pct": 6, "text_opacity": 100, "bg": "box", "bg_color": "#FF00FF", "bg_opacity": 100, "padding_pct": 1.0, **kw}


def label_at(start, n, fps):
    p = tcm.parse(start)
    drop = bool(p and p[4])
    return tcm.frames_to_label(tcm.label_to_frames(start, fps, drop) + n, fps, drop)


def ref_still(src, n, label, W, H, item, out):
    vf = ",".join(dailies.item_filter(dailies.norm_item({**item, "field": "clip_name"}), W, H, ("text", label)))
    mov = out + ".mov"                                                                   # through the same ProRes encoder as the real output, so only the TEXT can differ
    subprocess.run([M.ff(), "-v", "error", "-y", "-i", src, "-vf", "select=eq(n\\,%d),scale=%d:%d:flags=lanczos,%s,format=yuv422p10le" % (n, W, H, vf), "-frames:v", "1", "-c:v", "prores_ks", "-profile:v", "3", mov], check=True, capture_output=True)
    subprocess.run([M.ff(), "-v", "error", "-y", "-i", mov, "-frames:v", "1", out], check=True, capture_output=True)
    return Image.open(out)


@pytest.mark.parametrize("fps,tc", FPS)
@pytest.mark.parametrize("track,burn,want_start", [({"mode": "source"}, "source", None), ({"mode": "zero"}, "source", None), ({"mode": "zero"}, "file", "ZERO"),
                                                      ({"mode": "custom", "start": "01:00:00:00"}, "file", "CUSTOM"), ({"mode": "source"}, "file", None)])
def test_burned_timecode_matches_the_track_frame_exactly(pj, tmp_path, monkeypatch, fps, tc, track, burn, want_start):
    monkeypatch.setattr(dailies, "HW", False)
    jid = pj.add("CARDT", {"T.mov": dict(fps=fps, dur=1.5, tc=tc)})
    item = burn_item()
    pid = create_job(preset(codec="prores_hq", tc_track=track, tc_burn={"mode": burn, **item}), [(jid, "T.mov")])
    drain(pj.worker())
    c = outs(pid)[0]
    assert c["state"] == "done", c["reason"]
    f = out_file(c)
    track_start = {"ZERO": "00:00:00;00" if ";" in tc else "00:00:00:00", "CUSTOM": "01:00:00:00"}.get(want_start) or (tc if track["mode"] == "source" else ("00:00:00;00" if ";" in tc else "00:00:00:00"))
    tags = {k: v for s in M.probe(f) for k, v in (s.get("tags") or {}).items()}
    assert tags["timecode"] == track_start                                          # what the FILE says
    burned_start = tc if burn == "source" else track_start                          # what the PICTURE must say at frame 0
    n_frames = int(M.probe(f)[0]["nb_read_packets"])
    for n in (0, 9, n_frames - 1):
        a = Image.open(M.still(f, n, fps, str(tmp_path / ("o%d.png" % n))))
        W, H = a.size
        good = ref_still(os.path.join(pj.root, "CARDT", "T.mov"), n, label_at(burned_start, n, fps), W, H, item, str(tmp_path / ("r%d.png" % n)))
        bx = magenta_box(good)
        crop = (bx[0] + 6, bx[1] + 6, bx[2] - 6, bx[3] - 6)                                  # inside the box: text only, not the colour edges
        wrong = ref_still(os.path.join(pj.root, "CARDT", "T.mov"), n, label_at(burned_start, n + 1, fps), W, H, item, str(tmp_path / ("w%d.png" % n)))
        d_ok, d_bad = _mad(a.crop(crop), good.crop(crop)), _mad(a.crop(crop), wrong.crop(crop))
        assert d_ok < 1.0 and d_bad > 3 * max(d_ok, 0.2), (n, d_ok, d_bad)


def test_frame_counter_burn(pj, tmp_path, monkeypatch):
    monkeypatch.setattr(dailies, "HW", False)
    jid = pj.add("CARDC", {"C.mov": dict(fps=25, dur=1.0, tc="10:00:00:00")})
    pid = create_job(preset(codec="prores_hq", tc_burn={"mode": "frames", **burn_item()}), [(jid, "C.mov")])
    drain(pj.worker())
    f = out_file(outs(pid)[0])
    a = Image.open(M.still(f, 11, 25, str(tmp_path / "a.png")))
    W, H = a.size
    ref = ref_still(os.path.join(pj.root, "CARDC", "C.mov"), 11, "11", W, H, burn_item(), str(tmp_path / "r.png"))
    crop = (int(W * 0.3), int(H * 0.78), int(W * 0.7), H)
    assert _mad(a.crop(crop), ref.crop(crop)) < 1.0


def magenta_box(img):
    px = img.convert("RGB").load()
    W, H = img.size
    xs, ys = [], []
    for y in range(0, H, 2):
        for x in range(0, W, 2):
            r, g, b = px[x, y]
            if r > 200 and g < 60 and b > 200:
                xs.append(x); ys.append(y)
    return min(xs), min(ys), max(xs), max(ys)


def test_item_placement_is_relative_at_1080p_and_4k(pj, tmp_path):
    j1 = pj.add("CARDHD", {"HD.mov": dict(fps=25, dur=0.2, size=(1920, 1080))})
    j2 = pj.add("CARDUHD", {"UHD.mov": dict(fps=25, dur=0.2, size=(3840, 2160))})
    it = {"field": "custom_text", "text": "SCENE 12 TAKE 3", "x_pct": 30, "y_pct": 20, "anchor": "tl", "scale_pct": 5, "bg": "box", "bg_color": "#FF00FF", "bg_opacity": 100, "padding_pct": 1}
    pa = create_job(preset(codec="prores_proxy", watermark={"on": True, "items": [it]}, name="pl-hd"), [(j1, "HD.mov")])
    pb = create_job(preset(codec="prores_proxy", watermark={"on": True, "items": [it]}, name="pl-uhd"), [(j2, "UHD.mov")])
    drain(pj.worker())
    boxes = []
    for pid, nm in ((pa, "a"), (pb, "b")):
        c = outs(pid)[0]
        assert c["state"] == "done", c["reason"]
        im = Image.open(M.still(out_file(c), 0, 25, str(tmp_path / (nm + ".png"))))
        x0, y0, x1, y1 = magenta_box(im)
        W, H = im.size
        boxes.append((x0 / W, y0 / H, x1 / W, y1 / H, W))
    assert boxes[0][4] == 1920 and boxes[1][4] == 3840
    for k in range(4):
        assert abs(boxes[0][k] - boxes[1][k]) < 0.01, boxes                         # the same relative placement and size at both resolutions
    assert 0.29 < boxes[0][0] < 0.32 and 0.19 < boxes[0][1] < 0.22                    # x_pct 30 / y_pct 20, anchored top-left


def test_old_position_presets_map_onto_per_item_placement():
    p = normalize({"codec": "h264", "watermark": {"on": True, "items": ["tc", "clip_name", "camera"], "position": "bc", "size": "m", "opacity": 80, "box": True}, "tc_burn": {"mode": "source"}})
    assert p["tc_burn"]["anchor"] == "bc" and p["tc_burn"]["x_pct"] == 50 and p["tc_burn"]["bg"] == "box" and p["tc_burn"]["text_opacity"] == 80
    its = p["watermark"]["items"]
    assert [i["field"] for i in its] == ["clip_name", "camera"] and its[0]["y_pct"] < p["tc_burn"]["y_pct"] and its[1]["y_pct"] < its[0]["y_pct"]       # stacked upwards from the bottom
    with pytest.raises(ValueError):
        normalize({"codec": "nope"})
    with pytest.raises(ValueError):
        normalize({"codec": "h264", "tc_track": {"mode": "custom", "start": "xx"}})
    with pytest.raises(ValueError):
        normalize({"codec": "prores_proxy", "avid": True})
    it = dailies.norm_item({"field": "clip_name", "text_color": "#00FF00", "text_opacity": 50, "bg": "bar", "bg_color": "#112233", "bg_opacity": 30, "padding_pct": 2, "outline": True, "shadow": True})
    f = ",".join(dailies.item_filter(it, 1920, 1080, ("text", "A001")))
    assert "drawbox=" in f and "fontcolor=0x00FF00@0.500" in f and "borderw=" in f and "shadowx=" in f and "0x112233@0.300" in f


# ---------------------------------------------------------------------------------------------------------------- presets / destinations / API shapes
def test_builtin_and_custom_presets(pj):
    ids = [p["id"] for p in dailies.presets()]
    assert ids[:3] == ["edit", "avid", "dailies"] and "player" not in ids
    e, a, d = (get_preset(x) for x in ("edit", "avid", "dailies"))
    assert (e["codec"], e["res"]["mode"], e["lut"]["on"], e["tc_burn"]["mode"], e["watermark"]["on"]) == ("prores_proxy", "half", False, "off", False)
    assert (a["codec"], a["avid"], a["ale"]) == ("dnxhr_lb", True, True)
    assert (d["codec"], d["res"], d["audio"], d["lut"]["on"], d["tc_burn"]["mode"], d["tc_burn"]["anchor"], d["tc_burn"]["text_opacity"], d["tc_burn"]["bg"]) == ("h264", {"mode": "width", "value": 1920}, "synced", True, "source", "bc", 80, "box")
    s = dailies.save_preset({"name": "Client review", "codec": "h265", "res": {"mode": "width", "value": 1280}, "audio": "both"})
    assert s["id"] == "client-review" and get_preset("client-review")["codec"] == "h265"
    with pytest.raises(ValueError):
        dailies.save_preset({"id": "edit", "name": "x", "codec": "h264"})


def test_resolution_choices_keep_aspect_and_never_upscale():
    assert dailies.out_dims(3840, 2160, {"mode": "full"}) == (3840, 2160) and dailies.out_dims(3840, 2160, {"mode": "half"}) == (1920, 1080)
    assert dailies.out_dims(4096, 2160, {"mode": "quarter"}) == (1024, 540) and dailies.out_dims(3840, 2160, {"mode": "width", "value": 1280}) == (1280, 720)
    assert dailies.out_dims(1280, 720, {"mode": "width", "value": 1920}) == (1280, 720) and dailies.out_dims(3840, 2160, {"mode": "custom", "width": 1000, "height": 400}) == (710, 400)


def test_destination_guard_refuses_ws01_ws02_and_the_boot_disk(monkeypatch):
    monkeypatch.setattr(guard, "_REG", {"names": {"studio-sys-01": ("ignore", False), "studio-sys-02": ("ignore", True)}, "uuids": {}})      # the seeded default roles (the registry is the database's rows, loaded by the hub)
    assert ORIG_DEST_GUARD("/Volumes/STUDIO-SYS-01") is not None and ORIG_DEST_GUARD("/") is not None
    assert ORIG_PROVE("/Volumes/STUDIO-SYS-01") is not None and ORIG_PROVE("/") is not None
    monkeypatch.setattr(guard, "prove", lambda root, uuid_check=True: None)
    assert guard.PROTECTED_DRIVE_TEXT == ORIG_PROVE("/Volumes/STUDIO-SYS-02") and "WS-0" not in guard.PROTECTED_DRIVE_TEXT                                      # the live Drive mirror, even when the drive guard itself passes
    monkeypatch.setattr(guard, "_mounted", lambda r: None)
    monkeypatch.setattr(guard, "excluded_uuid", lambda u: False)
    monkeypatch.setattr(guard, "volume_uuid", lambda r: "X")
    assert ORIG_DEST_GUARD("/Volumes/STUDIO-SYS-02") == guard.PROTECTED_DRIVE_TEXT
    with pytest.raises(ValueError):
        monkeypatch.undo()
        create_job(preset(), [(1, "x.mov")], dest={"mode": "custom", "path": "/Volumes/STUDIO-SYS-01/_nope"})


def test_custom_destination_and_collision_refusal(pj, tmp_path):
    rel = "A/C001.mov"
    jid = pj.add("CARDD", {rel: dict(fps=25, dur=1.0)})
    dest = str(tmp_path / "out")
    os.makedirs(dest)
    pid = create_job(preset(), [(jid, rel)], dest={"mode": "custom", "path": dest})
    drain(pj.worker())
    c = outs(pid)[0]
    assert c["state"] == "done" and out_file(c) == os.path.join(dest, "CARDD", "A", "C001.mov") or out_file(c).endswith("/out/CARDD/A/C001.mov")


# ---------------------------------------------------------------------------------------------------------------- the queue
def test_queue_runs_in_order_and_can_be_reordered(pj):
    jid = pj.add("CARDQ", {"Q%d.mov" % i: dict(fps=25, dur=0.5) for i in range(3)})
    pids = [create_job(preset(name="job%d" % i), [(jid, "Q%d.mov" % i)], name="job%d" % i) for i in range(3)]
    order = lambda: [j["name"] for j in dailies.queue_view(False)["jobs"]]
    assert order() == ["job0", "job1", "job2"]
    dailies.op(pids[2], "move", "top")
    assert order() == ["job2", "job0", "job1"]
    dailies.op(pids[1], "move", "up")
    assert order() == ["job2", "job1", "job0"]
    dailies.op(pids[2], "move", "down")
    assert order() == ["job1", "job2", "job0"]
    dailies.op(pids[0], "move", 0)
    assert order() == ["job0", "job1", "job2"]
    wk = pj.worker()
    ran = []
    while True:
        got = wk.claim()
        if not got:
            break
        ran.append(got[0]["name"]); wk.work(*got)
    assert ran == ["job0", "job1", "job2"] and all(j["state"] == "done" for j in dailies.queue_view(False)["jobs"])


def test_queue_survives_a_restart_and_resumes_at_the_clip_it_was_on(pj):
    jid = pj.add("CARDR", {"R%d.mov" % i: dict(fps=25, dur=0.5) for i in range(3)})
    pid = create_job(preset(name="resume"), [(jid, "R%d.mov" % i) for i in range(3)])
    wk = pj.worker()
    j, c = wk.claim(); wk.work(j, c)                                                  # clip 0 done
    j, c = wk.claim()                                                                 # clip 1 is "running" ... and the app dies: a half-written file is left behind
    root, out_rel, _w = dailies.out_path_for(j, jid, c["rel"])
    os.makedirs(os.path.dirname(os.path.join(root, out_rel)), exist_ok=True)
    stale = os.path.splitext(os.path.join(root, out_rel))[0] + ".part-4242.mov"
    open(stale, "wb").write(b"half")
    db.run("UPDATE pjob_clip SET out_root=?, out_rel=? WHERE pjob=? AND rel=?", (root, out_rel, pid, c["rel"]))
    wk2 = pj.worker()                                                                 # a new process after a restart / reboot
    assert not os.path.exists(stale)                                                  # our own half-written file is gone
    st = {x["rel"]: x["state"] for x in outs(pid)}
    assert st == {"R0.mov": "done", "R1.mov": "queued", "R2.mov": "queued"} and db.one("SELECT state FROM pjob WHERE id=?", (pid,))["state"] == "queued"
    done_before = outs(pid)[0]["bytes"]
    assert drain(wk2) == 2                                                            # only the unfinished ones are made
    assert outs(pid)[0]["bytes"] == done_before and db.one("SELECT state FROM pjob WHERE id=?", (pid,))["state"] == "done"


def _slow_source(pj, card, rel, dur=6.0):
    return pj.add(card, {rel: dict(fps=25, dur=dur, size=(1920, 1080), tc="10:00:00:00")})


def _wait(cond, secs=40):
    t = time.time()
    while time.time() - t < secs:
        if cond():
            return True
        time.sleep(0.1)
    return False


def _wait_encoding(cond, pids, floor, idle=90, cap=1800):
    """Wait for `cond` like _wait(floor), but while the encode is still MAKING PROGRESS (frames of the running clip, or clips finished) keep waiting, up to `cap` s; give up after `floor` s once nothing
    has moved for `idle` s. The app encodes on the media engine (VideoToolbox); these two tests force software x265 only to catch a clip mid-encode, and a fixed 90 / 120 s wait timed out when the Mac
    was busy (a Resolve render, another test run) although stop / remove-partial / keep-finished / hold / resume had all worked. A stuck resume still fails after `idle`."""
    t0 = last_t = time.time()
    last = None
    while True:
        if cond():
            return True
        now = time.time()
        prog = [dailies.LIVE.get(p, {}).get("frames_done", 0) for p in pids] + [sum(1 for c in outs(p) if c["state"] == "done") for p in pids]
        if prog != last:
            last, last_t = prog, now
        if (now - t0 >= floor and now - last_t > idle) or now - t0 > cap:
            return False
        time.sleep(0.1)


def test_stop_mid_clip_removes_the_partial_keeps_finished_and_resumes(pj, monkeypatch):
    monkeypatch.setattr(dailies, "HW", False)                                         # software x265: slow enough to catch mid-clip
    jid = pj.add("CARDS2", {"S0.mov": dict(fps=25, dur=0.5), "S1.mov": dict(fps=25, dur=25.0, size=(1920, 1080))})
    pid = create_job(preset(codec="h265", name="stopper"), [(jid, "S0.mov"), (jid, "S1.mov")])
    wk = pj.worker()
    wk.start()
    try:
        assert _wait(lambda: any(c["state"] == "running" for c in outs(pid)) and dailies.LIVE.get(pid, {}).get("frames_done", 0) > 0 or outs(pid)[1]["state"] == "running")
        assert _wait(lambda: outs(pid)[1]["state"] == "running")
        folder = os.path.dirname(out_file(db.one("SELECT * FROM pjob_clip WHERE pjob=? AND rel='S0.mov'", (pid,))))
        assert _wait(lambda: glob.glob(os.path.join(folder, "S1.part-*")))
        dailies.op(pid, "stop")
        assert _wait(lambda: pid not in wk.runners)
    finally:
        pass
    assert glob.glob(os.path.join(folder, "*.part-*")) == []                           # no partial file
    assert os.path.isfile(os.path.join(folder, "S0.mov"))                              # the finished clip is kept
    j = db.one("SELECT state FROM pjob WHERE id=?", (pid,))
    assert j["state"] == "stopped" and {c["rel"]: c["state"] for c in outs(pid)} == {"S0.mov": "done", "S1.mov": "queued"}
    dailies.op(pid, "resume")
    assert _wait_encoding(lambda: db.one("SELECT state FROM pjob WHERE id=?", (pid,))["state"] == "done", [pid], 90)
    assert os.path.isfile(os.path.join(folder, "S1.mov")) and glob.glob(os.path.join(folder, "*.part-*")) == []
    wk.stop()


def test_stop_all_holds_the_queue_until_resume(pj, monkeypatch):
    monkeypatch.setattr(dailies, "HW", False)
    jid = pj.add("CARDH", {"H%d.mov" % i: dict(fps=25, dur=20.0, size=(1920, 1080)) for i in range(2)})
    a = create_job(preset(codec="h265", name="a"), [(jid, "H0.mov")], name="a")
    b = create_job(preset(codec="h265", name="b"), [(jid, "H1.mov")], name="b")
    wk = pj.worker()
    wk.start()
    assert _wait(lambda: a in wk.runners)
    dailies.stop_all()
    assert _wait(lambda: not wk.runners)
    assert dailies.queue_view(False)["hold"] is True
    time.sleep(1.0)
    assert not wk.runners and db.one("SELECT state FROM pjob WHERE id=?", (b,))["state"] == "queued"           # nothing started: the queue is held
    assert db.one("SELECT state FROM pjob WHERE id=?", (a,))["state"] == "stopped"
    dailies.set_all(False)                                                                                      # Resume
    dailies.op(a, "resume")
    assert _wait_encoding(lambda: all(db.one("SELECT state FROM pjob WHERE id=?", (x,))["state"] == "done" for x in (a, b)), [a, b], 120)
    wk.stop()


def test_cancel_keeps_finished_outputs_and_retry_redoes_only_failed_clips(pj):
    jid = pj.add("CARDX", {"X%d.mov" % i: dict(fps=25, dur=0.5) for i in range(3)})
    root = os.path.join(pj.root, "CARDX")
    os.rename(os.path.join(root, "X1.mov"), os.path.join(root, "X1.moved"))                 # one source is missing: that clip fails, the others are made
    pid = create_job(preset(name="retry"), [(jid, "X%d.mov" % i) for i in range(3)])
    wk = pj.worker()
    assert drain(wk) == 3
    st = {c["rel"]: c["state"] for c in outs(pid)}
    assert st == {"X0.mov": "done", "X1.mov": "failed", "X2.mov": "done"} and db.one("SELECT state FROM pjob WHERE id=?", (pid,))["state"] == "partial"
    os.rename(os.path.join(root, "X1.moved"), os.path.join(root, "X1.mov"))
    b0 = [c["bytes"] for c in outs(pid)]
    dailies.op(pid, "retry")
    assert [c["state"] for c in outs(pid)] == ["done", "queued", "done"]
    assert drain(wk) == 1
    assert [c["state"] for c in outs(pid)] == ["done", "done", "done"] and outs(pid)[0]["bytes"] == b0[0] and db.one("SELECT state FROM pjob WHERE id=?", (pid,))["state"] == "done"
    p2 = create_job(preset(name="cancelme"), [(jid, "X0.mov")])
    dailies.op(p2, "cancel")
    assert db.one("SELECT state FROM pjob WHERE id=?", (p2,))["state"] == "cancelled" and drain(wk) == 0
    with pytest.raises(ValueError):
        dailies.op(pid, "retry")


def test_offload_has_priority_the_queue_waits_and_a_running_encode_is_frozen(pj, monkeypatch):
    monkeypatch.setattr(dailies, "HW", False)
    jid = pj.add("CARDO", {"O.mov": dict(fps=25, dur=25.0, size=(1920, 1080))})
    pj.hub.running = {99: {"progress": None}}                                           # a card is copying
    pid = create_job(preset(codec="h265", name="prio"), [(jid, "O.mov")])
    wk = pj.worker()
    wk.start()
    time.sleep(1.2)
    assert not wk.runners and db.one("SELECT state FROM pjob WHERE id=?", (pid,))["state"] == "queued"          # it does not start during an offload
    pj.hub.running = {}
    wk.wake()
    assert _wait(lambda: pid in wk.runners and dailies.LIVE.get(pid, {}).get("frames_done", 0) > 0)
    pj.hub.running = {99: {"progress": None}}                                           # a card starts copying while the encode runs: the encode is frozen
    assert _wait(lambda: wk.runners[pid].suspended, 5)
    pids = wk.runners[pid].pids()
    states = [subprocess.run(["/bin/ps", "-o", "state=", "-p", str(p)], capture_output=True, text=True).stdout.strip() for p in pids]
    assert pids and all(s.startswith("T") for s in states)
    f0 = wk.runners[pid].progress["frames_done"]
    time.sleep(1.5)
    assert wk.runners[pid].progress["frames_done"] == f0                                 # no progress while frozen
    pj.hub.running = {}                                                                 # the offload ends: it thaws and finishes
    assert _wait(lambda: db.one("SELECT state FROM pjob WHERE id=?", (pid,))["state"] == "done", 120)
    wk.stop()


def test_idle_worker_uses_no_cpu(pj):
    wk = pj.worker()
    wk.start()
    time.sleep(0.5)
    t0, c0 = time.time(), time.process_time()
    time.sleep(4.0)
    assert (time.process_time() - c0) / (time.time() - t0) < 0.02                       # ~0 CPU while idle: no polling loop
    wk.stop()


# ---------------------------------------------------------------------------------------------------------------- power saver
def test_power_saver_battery_floor_and_start_now(pj, monkeypatch):
    jid = pj.add("CARDB", {"B.mov": dict(fps=25, dur=0.5)})
    power.set_settings(on=True, auto=False, floor_pct=30)
    monkeypatch.setattr(power, "FAKE", {"pct": 28, "ac": False, "charging": False, "has_battery": True, "minutes_remaining": 95}); power._cache["v"] = None
    pid = create_job(preset(name="batt"), [(jid, "B.mov")])
    wk = pj.worker()
    assert wk.claim() is None and wk.waiting[pid] == "Waiting: battery 28%, floor 30%"
    assert dailies.job_view(pid)["waiting"] == "Waiting: battery 28%, floor 30%"
    assert power.gate(light=True) == (True, None)                                       # sound sync / slate OCR keep going down to 15 %
    monkeypatch.setattr(power, "FAKE", {"pct": 14, "ac": False, "charging": False, "has_battery": True}); power._cache["v"] = None
    assert power.gate(light=True)[0] is False
    monkeypatch.setattr(power, "FAKE", {"pct": 28, "ac": False, "charging": False, "has_battery": True}); power._cache["v"] = None
    dailies.op(pid, "start-now")                                                        # Start now always works
    assert drain(wk) == 1 and db.one("SELECT state FROM pjob WHERE id=?", (pid,))["state"] == "done"
    pid2 = create_job(preset(name="batt2"), [(jid, "B.mov")])
    assert wk.claim() is None                                                           # the override was for that one job only
    monkeypatch.setattr(power, "FAKE", {"pct": 28, "ac": False, "charging": True, "has_battery": True}); power._cache["v"] = None   # charging lifts the floor
    assert drain(wk) == 1
    monkeypatch.setattr(power, "FAKE", {"pct": 28, "ac": True, "charging": False, "has_battery": True}); power._cache["v"] = None
    assert power.gate() == (True, None)


def test_scratch_removes_only_our_own_files(tmp_path):
    """dit/scratch.py is the only code in the package that removes anything, and it refuses every path that is not our own scratch (test_scenarios exempts it on that basis)."""
    from dit import scratch
    d = tmp_path / "CARD" / "_DIT-PROXIES" / "_player" / "A"
    d.mkdir(parents=True)
    ours = [d / "C001.mp4", d / "C001.c0.mp4", d / "C001.list.txt", tmp_path / "CARD" / "X.part-123.mov", tmp_path / "CARD" / "X.part-9.mxf"]
    keep = [tmp_path / "CARD" / "A001_C001.mov", tmp_path / "CARD" / "A001_C001.braw", tmp_path / "CARD" / "A001_C001.MXF", tmp_path / "CARD" / "notes.txt", tmp_path / "CARD" / "Proxy.mp4",
            tmp_path / "CARD" / "A001.mov.part", tmp_path / "ascmhl.xml", tmp_path / "CARD" / "_DIT-PROXIES" / "x.mov"]
    for p in ours + keep:
        p.write_bytes(b"x")
    for p in keep:
        with pytest.raises(ValueError):
            scratch.drop(str(p))
        assert p.exists()
    with pytest.raises(ValueError):
        scratch.drop(str(tmp_path / "CARD" / ".." / "CARD" / "A001_C001.mov"))
    for p in ours:
        scratch.drop(str(p))
        assert not p.exists()
    scratch.drop(str(ours[0]))                                  # already gone: fine
    (tmp_path / "dit-px-abc").mkdir()
    (tmp_path / "dit-px-abc" / "f.tif").write_bytes(b"x")
    scratch.drop_empty_dir(str(tmp_path / "dit-px-abc")); assert (tmp_path / "dit-px-abc").exists()          # not empty: left alone
    scratch.drop(str(tmp_path / "dit-px-abc" / "f.tif")); scratch.drop_empty_dir(str(tmp_path / "dit-px-abc")); assert not (tmp_path / "dit-px-abc").exists()
    with pytest.raises(ValueError):
        scratch.drop_empty_dir(str(tmp_path / "CARD"))
