"""Drift correction in the Sync+ export: a camera clock a few hundred ppm off the recorder is put right by a resampled COPY of the recorder's sound, so the clip stays in sync over its
whole overlap, not only at the point the single offset was measured. Generated audio only."""
import os, subprocess, wave
import numpy as np
import pytest
import avsynth as S
from helpers_lite import lite
from dit import avsync, nle, db, syncdrift
from test_avsync import R, mic, sl, wav_card, cam_card
from test_avsync_round3 import _ffmpeg

FPS = 25.0


def _read16(path):
    with wave.open(path, "rb") as w:
        n, ch = w.getnframes(), w.getnchannels()
        d = np.frombuffer(w.readframes(n), "<i2").astype(np.float32) / 32768.0
    return d.reshape(-1, ch)


def _delay_s(ref, sig, at_s, win_s=6.0, ref0=0.0, sig0=0.0):
    """Delay (seconds) of `sig` against `ref` for the stretch starting at camera time at_s; both arrays have their first sample at camera time ref0 / sig0. GCC-PHAT, parabolic peak."""
    a0, b0 = int(round((at_s - ref0) * R)), int(round((at_s - sig0) * R))
    n = int(win_s * R)
    a, b = ref[a0:a0 + n].astype(np.float64), sig[b0:b0 + n].astype(np.float64)
    m = min(len(a), len(b))
    a, b = a[:m] * np.hanning(m), b[:m] * np.hanning(m)
    fa, fb = np.fft.rfft(a, 2 * m), np.fft.rfft(b, 2 * m)
    c = fa * np.conj(fb)
    cc = np.fft.irfft(c / (np.abs(c) + 1e-12), 2 * m)
    W = 4000
    seg = np.concatenate([cc[-W:], cc[:W]])
    i = int(np.argmax(seg))
    y0, y1, y2 = seg[i - 1], seg[i], seg[i + 1]
    frac = 0.5 * (y0 - y2) / (y0 - 2 * y1 + y2) if (y0 - 2 * y1 + y2) != 0 else 0.0
    return (i - W + frac) / R


def _drifting_camera(x, eps, start_s, dur_s):
    """The recorder's sound x as a camera whose clock runs eps off: camera sample n is the master at start + n (1 + eps), by a linear interpolation of the master (independent of the resampler)."""
    n = int(dur_s * R)
    pos = start_s * R + np.arange(n) * (1 + eps)
    return np.interp(pos, np.arange(len(x)), x).astype(np.float32)


def _link(rate, dur_master, ppm, a_at_v0, anchor, seg, ch=1, bits=16):
    return {"rate": rate, "a_dur": dur_master, "drift_ppm": ppm, "a_at_v0": a_at_v0, "anchor_s": anchor, "seg": seg, "channels": ch, "bits": bits, "fps": FPS, "a_start_s": None, "method": "waveform"}


@pytest.mark.parametrize("ppm", [500.0, -420.0])
def test_a_known_drift_is_removed_to_a_fraction_of_a_frame_at_both_ends(tmp_path, ppm):
    """The master has no drift against itself; the camera plays it eps off. After the correction the copy and the camera agree at the first and at the last stretch of the overlap, where the single
    mid-take offset is a frame and more out."""
    x = S.speech(300, R, 71)
    eps = ppm * 1e-6
    start, dur = 20.0, 250.0
    cam = _drifting_camera(x, eps, start, dur)
    src = S.write_wav(str(tmp_path / "m.wav"), x, R, 16)
    anchor = dur / 2.0
    a_mid = int(round(start * R + eps * R * anchor))                                  # the offset at the middle of the take, as Sync+ reports it
    lk = _link(R, len(x) / float(R), ppm, a_mid, anchor, [0.0, dur])
    geo = syncdrift.plan(lk, FPS)
    assert geo is not None
    out = str(tmp_path / "dc.wav")
    ok, why = syncdrift.render(src, lk, geo, out)
    assert ok, why
    cp = _read16(out)[:, 0]
    new = syncdrift.corrected_link(lk, geo)
    t0 = -new["a_at_v0"] / float(R)                                                    # camera time of the copy's first sample
    # uncorrected: the constant mid-take offset against the same camera
    flat = x[a_mid:]                                                                   # the recorder placed by its one mid-take offset
    flat_cam_off = [_delay_s(cam, flat, t, 6.0) for t in (5.0, dur - 12.0)]
    d_start = _delay_s(cam, cp, 5.0, sig0=t0)
    d_end = _delay_s(cam, cp, dur - 12.0, sig0=t0)
    assert abs(d_start) * FPS < 0.1 and abs(d_end) * FPS < 0.1, (d_start * FPS, d_end * FPS)          # corrected: both ends within a tenth of a frame
    spread = abs(flat_cam_off[1] - flat_cam_off[0]) * FPS
    assert spread > 1.0, spread                                                         # and the uncorrected single offset really was more than a frame out between the ends


def test_the_copy_is_the_masters_waveform_resampled_not_just_shifted(tmp_path):
    """A band-limited tone read at the camera's clock: the copy equals the analytic tone at the fractional master positions (the interpolation error is a few parts in 10^4)."""
    rate, n = 48000, 48000 * 20
    t = np.arange(n) / rate
    f = (440.0, 3100.0, 9000.0)
    x = (0.3 * np.sin(2 * np.pi * f[0] * t) + 0.2 * np.sin(2 * np.pi * f[1] * t + 1) + 0.1 * np.sin(2 * np.pi * f[2] * t + 2)).astype(np.float32)
    src = S.write_wav(str(tmp_path / "t.wav"), x, rate, 16)
    lk = _link(rate, n / float(rate), 1000.0, 48000 * 3, 8.0, [0.0, 15.0])
    geo = syncdrift.plan(lk, FPS)
    out = str(tmp_path / "t_dc.wav")
    ok, why = syncdrift.render(src, lk, geo, out)
    assert ok, why
    cp = _read16(out)[:, 0].astype(np.float64)
    j = np.arange(len(cp))
    p = (geo["p0"] + j * geo["step"]) / rate
    want = 0.3 * np.sin(2 * np.pi * f[0] * p) + 0.2 * np.sin(2 * np.pi * f[1] * p + 1) + 0.1 * np.sin(2 * np.pi * f[2] * p + 2)
    sel = slice(2000, len(cp) - 2000)
    err = np.sqrt(np.mean((cp[sel] - want[sel]) ** 2))
    assert len(cp) == geo["n_out"] and err < 6e-4, err                                  # 16-bit quantisation is 9e-6 rms: this is the interpolation


def test_an_mp3_master_is_read_with_its_decoder_delay_dropped_like_the_match_reads_it(tmp_path):
    """The match reads an mp3 with the encoder delay (1105 samples, 0.6 frame) dropped; the copy must start from the same sample or every corrected clip would sit 0.6 frame off (found on the BREK masters)."""
    x = S.speech(120, R, 72)
    wav = S.write_wav(str(tmp_path / "m.wav"), x, R, 16)
    mp3 = str(tmp_path / "m.mp3")
    subprocess.run([_ffmpeg(), "-v", "error", "-y", "-i", wav, "-c:a", "libmp3lame", "-b:a", "192k", mp3], check=True)
    lk = _link(R, len(x) / float(R), 600.0, 12 * R, 50.0, [0.0, 100.0])
    geo = syncdrift.plan(lk, FPS)
    a, b = str(tmp_path / "from_wav.wav"), str(tmp_path / "from_mp3.wav")
    assert syncdrift.render(wav, lk, geo, a)[0] and syncdrift.render(mp3, lk, geo, b)[0]
    ca, cb = _read16(a)[:, 0], _read16(b)[:, 0]
    for t in (4.0, 60.0, 90.0):
        assert abs(_delay_s(ca, cb, t, 6.0)) * FPS < 0.1, (t, _delay_s(ca, cb, t, 6.0) * FPS)


def test_what_is_not_corrected(tmp_path):
    base = _link(R, 300.0, 500.0, 0, 100.0, [0.0, 200.0])
    assert syncdrift.plan(base, FPS) is not None
    assert syncdrift.plan({**base, "drift_ppm": 20.0}, FPS) is None                    # 0.1 frame over the take: not worth a copy
    assert syncdrift.plan({**base, "locked": True}, FPS) is None                       # set by hand
    assert syncdrift.plan({**base, "drift_ppm": None}, FPS) is None                    # nothing measured
    assert syncdrift.plan({**base, "method": "camera-wav"}, FPS) is None


def test_the_measured_drift_of_a_real_match_drives_the_correction(tmp_path, monkeypatch):
    """The whole chain on generated audio: match a drifting camera against its master with the real waveform code, correct from the numbers it reports, and compare the copy with the camera."""
    import test_avsync_round2 as r2
    x = S.speech(300, R, 61)
    cam = mic(x[20 * R:290 * R])
    eps = 500e-6
    cam = np.interp(np.arange(len(cam)) * (1 + eps), np.arange(len(cam)), cam).astype(np.float32)
    r = r2._align(tmp_path, monkeypatch, cam, x, "dchain")
    dur = len(cam) / float(R)
    assert r["conf"] >= avsync.MATCH_MIN and r.get("anchor_s") is not None and r.get("drift_ppm") is not None, r
    lk = _link(R, len(x) / float(R), r["drift_ppm"], r["a_at_v0"], r["anchor_s"], [0.0, dur])
    geo = syncdrift.plan(lk, FPS)
    assert geo is not None
    out = str(tmp_path / "dchain_dc.wav")
    ok, why = syncdrift.render(str(tmp_path / "dchain.wav"), lk, geo, out)
    assert ok, why
    cp = _read16(out)[:, 0]
    t0 = -syncdrift.corrected_link(lk, geo)["a_at_v0"] / float(R)
    ds = _delay_s(cam, cp, 8.0, sig0=t0)
    de = _delay_s(cam, cp, dur - 14.0, sig0=t0)
    assert abs(ds) * FPS < 1.0 and abs(de) * FPS < 1.0, (ds * FPS, de * FPS)            # the brief: within one frame at both ends of the overlap


def test_the_export_writes_the_copy_beside_the_export_and_points_the_file_at_it(lite, tmp_path, monkeypatch):
    """nle.run with drift=correct on a drifting live take: the copy is a new file in a folder beside the export (never beside the media), the result says drift ppm / frames / corrected, the XML points at the copy and
    the recorder file is byte for byte what it was."""
    import xml.etree.ElementTree as ET
    import hashlib
    monkeypatch.setattr(__import__("dit.config", fromlist=["x"]), "VOLUMES", "/nonexistent-volumes-root")
    dur = 150
    x = S.speech(dur + 10, R, 6)
    wj, wr = wav_card(lite, "SND", x)
    cam = mic(sl(x, 5.0, dur))
    eps = 500e-6
    cam = np.interp(np.arange(len(cam)) * (1 + eps), np.arange(len(cam)), cam).astype(np.float32)
    cam_card(lite, "CAM", cam, "10:00:05:00", creation="2026-11-07T10:00:05Z")
    avsync.sweep()
    out = os.path.join(lite.root, "out")
    os.makedirs(out)
    pid = db.one("SELECT id FROM project")["id"]
    snd = avsync.media_path(wj, wr)
    before = hashlib.sha256(open(snd, "rb").read()).hexdigest()
    r = nle.run({"target": "premiere", "scope": {"kind": "project", "id": pid}, "folder": out, "drift": "correct"})
    assert r["drift"] and r["drift"][0]["corrected"] is True and 400 < r["drift"][0]["ppm"] < 600, r["drift"]
    cp = r["drift"][0]["file"]
    assert os.path.isfile(cp) and os.path.dirname(os.path.dirname(cp)) == out and not cp.startswith(os.path.dirname(snd) + os.sep)
    root = ET.parse(r["files"][0]).getroot()
    urls = [f.findtext("pathurl") for f in root.iter("file") if f.findtext("pathurl")]
    assert any(os.path.basename(cp).replace(" ", "%20") in u for u in urls)
    assert hashlib.sha256(open(snd, "rb").read()).hexdigest() == before
    assert r["checks"]["ok"], r["checks"]
    off = nle.run({"target": "premiere", "scope": {"kind": "project", "id": pid}, "folder": out, "drift": "off"})
    assert off["drift"] and off["drift"][0]["corrected"] is False and off["drift"][0]["why"] == "off"


def test_multicam_group_sequences_use_the_drift_corrected_copies_in_xmeml_and_fcpxml(lite, monkeypatch):
    """Multicam group exports (both FCP7 XML group sequences and FCPXML <multicam> clips) must reference the drift-corrected WAV copies, cover the full group span even when one
    angle starts earlier than the other, and pick a corrected angle over a short uncorrected tail clip that happens to have an earlier job id."""
    import xml.etree.ElementTree as ET
    import urllib.parse
    from dit import multicam
    from test_nle import DTD
    monkeypatch.setattr(__import__("dit.config", fromlist=["x"]), "VOLUMES", "/nonexistent-volumes-root")
    dur_master = 170
    x = S.speech(dur_master, R, 81)
    eps = 500e-6
    # Job 1: short 20 s tail clip (drift over 20 s at 500 ppm is 0.25 frame < 0.3 frame threshold -> uncorrected, confidence 1.0, earliest job id!)
    cam_tail = mic(sl(x, 140.0, 20.0), 11)
    cam_tail = np.interp(np.arange(len(cam_tail)) * (1 + eps), np.arange(len(cam_tail)), cam_tail).astype(np.float32)
    S.make_video(os.path.join(lite.root, "CAMTAIL", "TAIL.mov"), cam_tail, R, 25, "10:02:20:00", "2026-11-07T10:02:20Z")
    S.make_job(os.path.join(lite.root, "CAMTAIL"), "CAMTAIL", ["TAIL.mov"])
    wj, wr = wav_card(lite, "SND", x, "10:00:00:00")
    # Job 3 & 4: two full-length cameras; CAMB starts 8 s earlier than CAMA so CAMA's own overlap alone would miss CAMB's first 8 s
    cam_b = mic(sl(x, 4.0, 150.0), 12)
    cam_b = np.interp(np.arange(len(cam_b)) * (1 + eps), np.arange(len(cam_b)), cam_b).astype(np.float32)
    cam_a = mic(sl(x, 12.0, 145.0), 13)
    cam_a = np.interp(np.arange(len(cam_a)) * (1 + eps), np.arange(len(cam_a)), cam_a).astype(np.float32)
    S.make_video(os.path.join(lite.root, "CAMB", "CAMB.mov"), cam_b, R, 25, "10:00:04:00", "2026-11-07T10:00:04Z")
    S.make_job(os.path.join(lite.root, "CAMB"), "CAMB", ["CAMB.mov"])
    S.make_video(os.path.join(lite.root, "CAMA", "CAMA.mov"), cam_a, R, 25, "10:00:12:00", "2026-11-07T10:00:12Z")
    S.make_job(os.path.join(lite.root, "CAMA"), "CAMA", ["CAMA.mov"])
    avsync.sweep()
    multicam.sweep(audio_ok=True, force=True)
    pid = db.one("SELECT id FROM project")["id"]
    out = os.path.join(lite.root, "out_mc")
    os.makedirs(out)

    rx = nle.run({"target": "premiere", "scope": {"kind": "project", "id": pid}, "folder": out, "drift": "correct"})
    assert rx["groups"] == 1 and rx["checks"]["ok"], (rx["groups"], rx["checks"], rx["warnings"])
    dc_files = {r["file"] for r in rx["drift"] if r["corrected"]}
    assert len(dc_files) == 2                                                          # CAMA and CAMB corrected; CAMTAIL (< 0.3 frame) left alone
    root = ET.parse(rx["files"][0]).getroot()
    fmap = {f.get("id"): urllib.parse.unquote(urllib.parse.urlparse(f.findtext("pathurl")).path) for f in root.iter("file") if f.findtext("pathurl")}
    mc_seq = next(s for s in root.findall(".//sequence") if "(multicam)" in (s.findtext("name") or ""))
    mc_aud = [ci for ci in mc_seq.findall("./media/audio/track/clipitem") if "(camera scratch)" not in (ci.findtext("name") or "")]
    assert mc_aud, "no recorder audio in multicam sequence"
    mc_paths = {fmap[ci.find("file").get("id")] for ci in mc_aud}
    assert mc_paths <= dc_files, (mc_paths, dc_files)                                  # multicam sequence points at the shared drift-corrected WAV copy, never SSND.WAV
    assert int(mc_aud[0].findtext("start")) == 0                                       # covers the group from frame 0 (CAMB's start)
    # Verify actual audio alignment at both start and end of CAMB in the multicam sequence
    cp_path = next(iter(mc_paths))
    cp_pcm = _read16(cp_path)[:, 0] if bwf_bits(cp_path) <= 16 else _read_pcm(cp_path)[:, 0]
    src_in_fr = int(mc_aud[0].findtext("in"))
    sig0 = -src_in_fr / FPS
    assert abs(_delay_s(cam_b, cp_pcm, 5.0, sig0=sig0)) * FPS < 1.0
    assert abs(_delay_s(cam_b, cp_pcm, 140.0, sig0=sig0)) * FPS < 1.0

    rf = nle.run({"target": "fcpx", "scope": {"kind": "project", "id": pid}, "folder": out, "drift": "correct"})
    assert rf["groups"] == 1 and rf["checks"]["ok"], (rf["groups"], rf["checks"], rf["warnings"])
    if os.path.exists(DTD):
        import re as _re
        from lxml import etree
        dtd = etree.DTD(open(DTD))
        doc = etree.fromstring(_re.sub(rb"<!DOCTYPE[^>]*>", b"", open(rf["files"][0], "rb").read()))
        assert dtd.validate(doc), dtd.error_log.filter_from_errors()[:5]
    froot = ET.parse(rf["files"][0]).getroot()
    assets = {a.get("id"): urllib.parse.unquote(urllib.parse.urlparse(a.find("media-rep").get("src")).path) for a in froot.findall("./resources/asset") if a.find("media-rep") is not None}
    mc_el = froot.find(".//multicam")
    snd_ang = next(a for a in mc_el.findall("mc-angle") if (a.get("name") or "").startswith("Sound"))
    ac_list = list(snd_ang.iter("asset-clip"))
    assert ac_list and all(" - drift corrected sound/" in assets[a.get("ref")] for a in ac_list), [assets.get(a.get("ref")) for a in ac_list]


def bwf_bits(path):
    from dit import bwf
    i = bwf.read(path)
    return (i.get("format") or {}).get("bits") or 16


def _read_pcm(path):
    from dit import bwf, soundqc
    i = bwf.read(path)
    out, pos, step = [], 0, 48000 * 60
    while pos < i["frames"]:
        blk = soundqc.read_block(path, i, pos, min(step, i["frames"] - pos))
        if blk is None or not len(blk):
            break
        out.append(blk)
        pos += len(blk)
    return np.concatenate(out, axis=0)


def test_avid_ale_references_drift_corrected_copies_with_matching_sound_tc_and_bext(lite, tmp_path, monkeypatch):
    """Avid ALE export with drift=correct references the drift-corrected WAV copies (both on video rows and as sound rows in the ALE), embeds matching BWF bext timecode in each
    copy, preserves real BWF Sound TC when present, and stamps valid non-overlapping synthetic Sound TC when a camera spans multiple untimed MP3 songs at negative offsets."""
    from dit import bwf, tc as tcm
    monkeypatch.setattr(__import__("dit.config", fromlist=["x"]), "VOLUMES", "/nonexistent-volumes-root")
    ff = _ffmpeg()
    # 1) Untimed camera spanning two untimed MP3 masters (negative a_at_v0, no BWF timecode on masters)
    s1, s2 = S.speech(95, R, 91), S.speech(100, R, 92)
    snd_dir = os.path.join(lite.root, "MP3S")
    os.makedirs(snd_dir, exist_ok=True)
    for nm, sig in (("song1.mp3", s1), ("song2.mp3", s2)):
        w = S.write_wav(str(tmp_path / (nm + ".wav")), np.stack([sig, sig * 0.9], axis=1), R, 16)
        subprocess.run([ff, "-v", "error", "-y", "-i", w, "-c:a", "libmp3lame", "-b:a", "192k", os.path.join(snd_dir, nm)], check=True)
    S.make_job(snd_dir, "MP3S", ["song1.mp3", "song2.mp3"])
    full = mic(np.concatenate([S.speech(6, R, 90) * 0.1, s1, S.speech(6, R, 93) * 0.1, s2]), 21, gain=0.8)
    eps = 350e-6
    cam_mp3 = np.interp(np.arange(len(full)) * (1 + eps), np.arange(len(full)), full).astype(np.float32)
    cam_card(lite, "CAMMP3", cam_mp3, None, creation="2026-11-07T20:00:00Z")
    # 2) Timed camera against a BWF WAV recorder with real 10:00:00:00 timecode
    xbwf = S.speech(140, R, 94)
    wav_card(lite, "SNDBWF", xbwf, "10:00:00:00")
    cam_bwf_raw = mic(sl(xbwf, 5.0, 120.0), 22)
    cam_bwf = np.interp(np.arange(len(cam_bwf_raw)) * (1 + 500e-6), np.arange(len(cam_bwf_raw)), cam_bwf_raw).astype(np.float32)
    S.make_video(os.path.join(lite.root, "CAMBWF", "BWFCLIP.mov"), cam_bwf, R, 25, "10:00:05:00", "2026-11-07T10:00:05Z")
    S.make_job(os.path.join(lite.root, "CAMBWF"), "CAMBWF", ["BWFCLIP.mov"])

    avsync.sweep()
    eff = avsync.effective_all()
    pid = db.one("SELECT id FROM project")["id"]
    out = os.path.join(lite.root, "out_avid")
    os.makedirs(out)

    r = nle.run({"target": "avid", "scope": {"kind": "project", "id": pid}, "folder": out, "drift": "correct"})
    dc_files = [d["file"] for d in r["drift"] if d["corrected"]]
    assert len(dc_files) == 3, (r["drift"], {k: [(l["aname"], l.get("drift_ppm"), l.get("drift_frames")) for l in v["links"]] for k, v in eff.items()}, {k: v["cands"] for k, v in eff.items()})
    ale_p = next(f for f in r["files"] if f.endswith(".ale"))
    lines = open(ale_p, encoding="utf-8").read().splitlines()
    cols = lines[lines.index("Column") + 1].split("\t")
    rows = [dict(zip(cols, ln.split("\t"))) for ln in lines[lines.index("Data") + 1:] if ln.strip()]
    vrows = {rw["Source File"]: rw for rw in rows if rw["Tracks"].startswith("V")}
    srows = [rw for rw in rows if not rw["Tracks"].startswith("V")]
    assert set(vrows) == {"CLIP.mov", "BWFCLIP.mov"} and len(srows) == 3, rows
    # Untimed MP3 camera row: references both corrected WAV copies, zero residual drift, synthetic >= 01:00:00:00 Sound TC
    vr_mp3 = vrows["CLIP.mov"]
    mp3_copies = [cp for cp in dc_files if "CLIP.wav" in os.path.basename(cp) and "BWFCLIP" not in os.path.basename(cp)]
    assert len(mp3_copies) == 2
    for cp in mp3_copies:
        assert os.path.basename(cp) in vr_mp3["Sound File"], vr_mp3["Sound File"]
    assert vr_mp3["Sync Drift"] == "0.00" and vr_mp3["Sound TC"], vr_mp3
    v_mp3_tc_s = tcm.label_to_seconds(vr_mp3["Sound TC"], FPS)
    assert v_mp3_tc_s is not None and v_mp3_tc_s >= 3600.0
    # Timed BWF camera row: preserves the real 10:00:05:xx recorder timecode
    vr_bwf = vrows["BWFCLIP.mov"]
    bwf_copy = next(cp for cp in dc_files if "BWFCLIP.wav" in os.path.basename(cp))
    assert os.path.basename(bwf_copy) in vr_bwf["Sound File"] and vr_bwf["Sync Drift"] == "0.00"
    v_bwf_tc_s = tcm.label_to_seconds(vr_bwf["Sound TC"], FPS)
    assert v_bwf_tc_s is not None and abs(v_bwf_tc_s - (10 * 3600 + 5.0)) < 0.2, vr_bwf["Sound TC"]
    # Each corrected WAV copy has its own ALE row, matching BWF bext time_reference, and frame-exact AutoSync alignment against its camera
    for sr in srows:
        cp = sr["File path"]
        assert cp in dc_files and sr["Source File"] == os.path.basename(cp) and sr["Filetype"] == "WAV"
        bi = bwf.read(cp)
        assert bi["tc_samples"] is not None
        s_tc_s = tcm.label_to_seconds(sr["Start"], FPS)
        assert abs(bi["start_seconds"] - s_tc_s) <= 0.5 / FPS, (bi["start_seconds"], sr["Start"])
        cp_pcm = _read_pcm(cp)[:, 0]
        cam_ref, v_tc_s = (cam_bwf, v_bwf_tc_s) if cp == bwf_copy else (cam_mp3, v_mp3_tc_s)
        sig0 = s_tc_s - v_tc_s                                                         # where sample 0 of the copy lands in camera time when Avid AutoSyncs by Sound TC
        at_head = max(0.0, sig0) + 5.0
        at_tail = sig0 + len(cp_pcm) / float(R) - 10.0
        assert abs(_delay_s(cam_ref, cp_pcm, at_head, sig0=sig0)) * FPS < 1.0
        assert abs(_delay_s(cam_ref, cp_pcm, at_tail, sig0=sig0)) * FPS < 1.0
    assert any("ALE" in w for w in r["warnings"]), r["warnings"]


def test_xmeml_and_fcpxml_recheck_pass_when_camera_tracks_rename_angles(lite, monkeypatch):
    """When a camera's angle name differs from its default label (as happens on every multi-camera folder drop in Sync+, producing '<angle> | <file>' clipitem names across multiple
    shooting days), the XML and FCPXML re-checks must match every clip and verify every sound offset across all days instead of reporting 'clip ... is not where it should be in the sequence'."""
    from dit import names
    monkeypatch.setattr(__import__("dit.config", fromlist=["x"]), "VOLUMES", "/nonexistent-volumes-root")
    x = S.speech(60, R, 95)
    wav_card(lite, "SND1", x, "10:00:00:00")
    S.make_video(os.path.join(lite.root, "CAMA", "CLIPA.mov"), mic(sl(x, 5.0, 30.0), 31), R, 25, "10:00:05:00", "2026-11-07T10:00:05Z")
    S.make_job(os.path.join(lite.root, "CAMA"), "CAMA", ["CLIPA.mov"], day_date="2026-11-07")
    S.make_video(os.path.join(lite.root, "CAMB", "CLIPB.mov"), mic(sl(x, 8.0, 30.0), 32), R, 25, "10:00:08:00", "2026-11-08T10:00:08Z")
    S.make_job(os.path.join(lite.root, "CAMB"), "CAMB", ["CLIPB.mov"], day_date="2026-11-08")
    avsync.sweep()
    pid = db.one("SELECT id FROM project")["id"]
    names.set_name(pid, "angle", names.cam_ref("CAMA"), 0, "copy Cam A")
    names.set_name(pid, "angle", names.cam_ref("CAMB"), 0, "copy Cam B")
    out = os.path.join(lite.root, "out_recheck")
    os.makedirs(out)

    for target in ("resolve", "fcpx"):
        for drift in ("off", "correct"):
            r = nle.run({"target": target, "scope": {"kind": "project", "id": pid}, "folder": out, "drift": drift})
            assert r["checks"]["ok"], (target, drift, r["checks"], r["warnings"])
            assert len(r["checks"]["items"]) == 2, (target, drift, r["checks"]["items"])
            assert not any("not where it should be" in w for w in r["warnings"]), r["warnings"]


def test_multicam_group_places_corrected_and_late_uncorrected_angles_on_the_group_copy_timeline(lite, monkeypatch):
    """In a multicam group whose sound is resampled onto CAMA's clock (-500 ppm), both CAMB (corrected onto its own -420 ppm copy, covering the early half of the song)
    and TAIL (an uncorrected 30 s clip sitting late in the song) must have their sync points mapped onto CAMA's corrected copy timeline in FCPXML and FCP7 XML."""
    import xml.etree.ElementTree as ET
    import urllib.parse
    from fractions import Fraction
    from dit import multicam
    monkeypatch.setattr(__import__("dit.config", fromlist=["x"]), "VOLUMES", "/nonexistent-volumes-root")
    x = S.speech(280, R, 97)
    wav_card(lite, "SND", x, "10:00:00:00", ch=1)
    cam_a = _drifting_camera(mic(x, 41), -500e-6, 5.0, 260.0)
    cam_b = _drifting_camera(mic(x, 42), -420e-6, 5.0, 120.0)
    cam_tail = _drifting_camera(mic(x, 43), -50e-6, 230.0, 30.0)
    for nm, sig in (("CAMA", cam_a), ("CAMB", cam_b), ("CAMTAIL", cam_tail)):
        S.make_video(os.path.join(lite.root, nm, nm + ".mov"), sig, R, 25, None, "2026-11-07T10:00:00Z")
        S.make_job(os.path.join(lite.root, nm), nm, [nm + ".mov"])
    avsync.sweep()
    multicam.sweep(audio_ok=True, force=True)
    pid = db.one("SELECT id FROM project")["id"]
    out = os.path.join(lite.root, "out_mc_angles")
    os.makedirs(out)

    def _tsec(s):
        s = (s or "0s").rstrip("s")
        return Fraction(s) if "/" in s else Fraction(int(s))

    rf = nle.run({"target": "fcpx", "scope": {"kind": "project", "id": pid}, "folder": out, "drift": "correct"})
    assert rf["groups"] == 1 and rf["checks"]["ok"], (rf["groups"], rf["checks"], rf["warnings"])
    dc_by_clip = {d["clip"]: d for d in rf["drift"]}
    assert dc_by_clip["CAMA.mov"]["corrected"] and dc_by_clip["CAMB.mov"]["corrected"] and not dc_by_clip.get("CAMTAIL.mov", {}).get("corrected")

    froot = ET.parse(rf["files"][0]).getroot()
    fassets = {a.get("id"): urllib.parse.unquote(urllib.parse.urlparse(a.find("media-rep").get("src")).path)
               for a in froot.findall("./resources/asset") if a.find("media-rep") is not None}
    mc_el = froot.find(".//multicam")
    snd_ac = next(a for a in mc_el.findall("mc-angle") if (a.get("name") or "").startswith("Sound")).find(".//asset-clip")
    mc_apath = fassets[snd_ac.get("ref")]
    assert "dc CAMA" in os.path.basename(mc_apath), mc_apath
    s_at_g0 = _tsec(snd_ac.get("start")) - _tsec(snd_ac.get("offset"))
    cp_pcm = _read_pcm(mc_apath)[:, 0]

    v_offs = {}
    for ang in mc_el.findall("mc-angle"):
        if not (ang.get("name") or "").startswith("Sound"):
            ac = ang.find("asset-clip")
            v_offs[ac.get("name")] = float(s_at_g0 + _tsec(ac.get("offset")))

    fcpx_errs = {}
    for clip_nm, cam_pcm, t_head, t_tail in (
        ("CAMA.mov", cam_a, 5.0, 248.0),
        ("CAMB.mov", cam_b, 5.0, 110.0),
        ("CAMTAIL.mov", cam_tail, 3.0, 21.0),
    ):
        sig0 = -v_offs[clip_nm]
        fcpx_errs[clip_nm] = (_delay_s(cam_pcm, cp_pcm, t_head, sig0=sig0) * FPS, _delay_s(cam_pcm, cp_pcm, t_tail, sig0=sig0) * FPS)
    assert all(abs(e) < 0.25 for e in fcpx_errs["CAMA.mov"]), fcpx_errs
    assert all(abs(e) < 0.35 for e in fcpx_errs["CAMB.mov"]) and all(abs(e) < 0.35 for e in fcpx_errs["CAMTAIL.mov"]), fcpx_errs

    rx = nle.run({"target": "resolve", "scope": {"kind": "project", "id": pid}, "folder": out, "drift": "correct"})
    assert rx["groups"] == 1 and rx["checks"]["ok"], (rx["groups"], rx["checks"], rx["warnings"])
    xroot = ET.parse(rx["files"][0]).getroot()
    xfmap = {f.get("id"): urllib.parse.unquote(urllib.parse.urlparse(f.findtext("pathurl")).path) for f in xroot.iter("file") if f.findtext("pathurl")}
    mc_seq = next(s for s in xroot.findall(".//sequence") if "(multicam)" in (s.findtext("name") or ""))
    mc_aud = next(ci for ci in mc_seq.findall("./media/audio/track/clipitem") if "(camera scratch)" not in (ci.findtext("name") or ""))
    cp_xml_pcm = _read_pcm(xfmap[mc_aud.find("file").get("id")])[:, 0]
    aud_s0, aud_in = int(mc_aud.findtext("start")), int(mc_aud.findtext("in"))
    xv_starts = {xfmap[vc.find("file").get("id")].rsplit("/", 1)[-1]: int(vc.findtext("start"))
                 for vc in mc_seq.findall("./media/video/track/clipitem")}
    xml_errs = {}
    for clip_nm, cam_pcm, t_head, t_tail in (
        ("CAMA.mov", cam_a, 5.0, 248.0),
        ("CAMB.mov", cam_b, 5.0, 110.0),
        ("CAMTAIL.mov", cam_tail, 3.0, 21.0),
    ):
        got_fr = aud_in - (aud_s0 - xv_starts[clip_nm])
        sig0 = -got_fr / FPS
        xml_errs[clip_nm] = (_delay_s(cam_pcm, cp_xml_pcm, t_head, sig0=sig0) * FPS, _delay_s(cam_pcm, cp_xml_pcm, t_tail, sig0=sig0) * FPS)
    assert all(abs(e) < 0.85 for vs in xml_errs.values() for e in vs), xml_errs


