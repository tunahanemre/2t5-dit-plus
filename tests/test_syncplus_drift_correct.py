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
