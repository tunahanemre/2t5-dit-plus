"""Hostile files must cost bounded time and memory: sidecar scans, the camera comment, wave headers, whole-file decodes; and a card is never left 'Identifying'."""
import os, resource, struct, subprocess, time
import pytest
from dit import ident, meta, bwf, soundqc, peaks, chain

np = pytest.importorskip("numpy")
FAST = 0.5


def _wav(channels=1, rate=48000, bits=16, block=None, tag=1, data=b"\x00\x00" * 100, declared=None, extra=b""):
    block = channels * bits // 8 if block is None else block
    fmt = struct.pack("<HHIIHH", tag, channels, rate, rate * block, block, bits)
    d = len(data) if declared is None else declared
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + extra + b"data" + struct.pack("<I", d) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def test_a_hostile_sony_sidecar_is_scanned_in_linear_time(tmp_path):
    clip = tmp_path / "PRIVATE" / "M4ROOT" / "CLIP"
    clip.mkdir(parents=True)
    (clip / "C0001M01.XML").write_bytes(b"<Device " * 25000)                        # 200 KB, no closing bracket
    (clip / "C0002M01.XML").write_bytes(b"<LensUnitMetaData " * 12000)               # 200 KB, no closing tag
    (clip / "C0003M01.XML").write_bytes(b"<Device " * 12000 + b"<LensUnitMetaData >" + b"<a " * 30000)
    t = time.monotonic()
    ev = ident.read_evidence(str(tmp_path))
    assert time.monotonic() - t < FAST
    assert ev["model"] is None and ev["serial"] is None
    for blob in (b"<Device " * 25000, b"<LensUnitMetaData " * 12000, b"<LensUnitMetaData >" * 12000):
        t = time.monotonic()
        ident.sony_device(blob); ident.sony_lens(blob)
        assert time.monotonic() - t < FAST


def test_a_real_sony_sidecar_still_names_the_body_and_the_lens(tmp_path):
    clip = tmp_path / "PRIVATE" / "M4ROOT" / "CLIP"
    clip.mkdir(parents=True)
    (clip / "C0001M01.XML").write_text('<?xml version="1.0"?><NonRealTimeMeta><Device manufacturer="Sony" modelName="ILME-FX6" serialNo="4201234"/>'
                                       '<LensUnitMetaData><LensModelName value="FE 24-70mm"/><LensFocal value="35"/></LensUnitMetaData></NonRealTimeMeta>')
    ev = ident.read_evidence(str(tmp_path))
    assert ev["model"] == "ILME-FX6" and ev["serial"] == "4201234"
    assert any(i["field"] == "lens" and "FE 24-70mm" in i["value"] for i in ev["items"])
    assert ident.sony_device(b"<DEVICE\tmodelName='x' />") is not None and ident.sony_device(b"<Devices a='b'>") is None      # a whole word, any case


def test_a_huge_camera_comment_does_not_stall_the_body_match():
    t = time.monotonic()
    meta.body_tags({"comment": " " * 40000 + "x"})
    meta.body_tags({"comment": "FUJIFILM DIGITAL CAMERA " + " " * 40000 + "X"})
    assert time.monotonic() - t < FAST
    assert meta.body_tags({"comment": "FUJIFILM DIGITAL CAMERA X-T4"})["body_model"] == "X-T4"


def test_a_wave_with_thousands_of_channels_or_a_wrong_block_is_refused(tmp_path):
    p = tmp_path / "wide.wav"
    p.write_bytes(_wav(channels=4000, block=2, data=b"\x00" * 16000))
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    r = bwf.read(str(p))
    assert r["ok"] is False and "channels" in r["error"]
    p2 = tmp_path / "blk.wav"
    p2.write_bytes(_wav(channels=2, block=7, data=b"\x00" * 700))
    assert bwf.read(str(p2))["ok"] is False
    p3 = tmp_path / "ok.wav"
    p3.write_bytes(_wav(channels=2, data=b"\x00" * 400))
    assert bwf.read(str(p3))["ok"] is True
    info = {"ok": True, "frames": 4000, "format": {"channels": 4000, "bits": 16, "tag": 1, "block": 8000, "rate": 48000}, "data_offset": 44}
    assert soundqc.read_block(str(p), info, 0, 4000) is None
    with pytest.raises(ValueError):
        peaks._bins(str(p), info, 0, 4000, 4000)
    assert resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before < 50 * 1024 * 1024 // (1 if os.uname().sysname == "Darwin" else 1024)


def test_the_read_of_a_wide_file_is_capped(tmp_path, monkeypatch):
    p = tmp_path / "w.wav"
    p.write_bytes(_wav(channels=256, bits=32, block=1024, tag=3, data=b"\x00" * 1024 * 400))
    info = bwf.read(str(p))
    assert info["ok"] is True
    monkeypatch.setattr(soundqc, "READ_CAP", 1024 * 100)
    b = soundqc.read_block(str(p), info, 0, 400)
    assert b.shape == (100, 256)


def test_a_wave_with_rate_zero_and_missing_data_does_not_raise_and_the_card_flow_goes_on(tmp_path):
    card = tmp_path / "CARD"
    (card / "SOUND").mkdir(parents=True)
    f = card / "SOUND" / "T001.WAV"
    f.write_bytes(_wav(rate=0, data=b"\x00\x00" * 50, declared=5_000_000))                  # promises 5 MB, holds 100 bytes, sample rate 0
    r = bwf.read(str(f))
    assert r["ok"] is True and r["truncated"] and any("truncated" in p for p in r["problems"])
    ev = ident.read_evidence(str(card))
    assert isinstance(ev, dict) and "items" in ev
    orig = bwf.read
    try:
        bwf.read = lambda p: (_ for _ in ()).throw(ZeroDivisionError("hostile"))            # even a reader that fails does not stop the identification
        assert isinstance(ident.read_evidence(str(card)), dict)
    finally:
        bwf.read = orig


def test_a_card_is_not_left_identifying_when_the_flow_raises(monkeypatch):
    h = chain.Hub.__new__(chain.Hub)
    h.vols = {"/Volumes/X": {"mount": "/Volumes/X", "name": "X", "pending_project": True}}
    def boom(self, v, start=True, explicit=False):
        raise RuntimeError("one hostile file")
    monkeypatch.setattr(chain.Hub, "_on_card_run", boom)
    with pytest.raises(RuntimeError):
        h._on_card(h.vols["/Volumes/X"])
    assert "pending_project" not in h.vols["/Volumes/X"]


def _ffmpeg():
    ff = meta.tool("ffmpeg")
    if not ff:
        pytest.skip("no ffmpeg")
    return ff


def test_a_small_coded_file_that_declares_a_long_duration_is_refused(tmp_path, monkeypatch):
    ff = _ffmpeg()
    long_ = tmp_path / "long.flac"
    short = tmp_path / "short.flac"
    for p, secs in ((long_, 20), (short, 2)):
        subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", str(secs), str(p)], check=True, timeout=60)
    assert os.path.getsize(long_) < 20000                                              # a few KB that decode to 1.28 MB
    monkeypatch.setattr(soundqc, "MAX_DECODE_BYTES", 400_000)
    assert soundqc.decode_coded(str(long_)) is None
    got = soundqc.decode_coded(str(short))
    assert got is not None and got[1] == 16000 and 31000 <= len(got[0]) <= 32100 and got[0].shape[1] == 1


def test_decode_coded_returns_exactly_the_decoded_samples_without_extra_copies(tmp_path):
    ff = _ffmpeg()
    for ch, name in ((1, "m.flac"), (2, "s.flac")):
        p = tmp_path / name
        subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000", "-ac", str(ch), "-t", "1.5", str(p)], check=True, timeout=60)
        raw = subprocess.run([ff, "-v", "error", "-nostdin", "-i", str(p), "-vn", "-map", "0:a:0", "-ac", str(ch), "-ar", "16000", "-f", "f32le", "-"], capture_output=True, timeout=60, check=True).stdout
        want = np.frombuffer(raw[:len(raw) // (4 * ch) * 4 * ch], "<f4").reshape(-1, ch)[soundqc.coded_skip(str(p)):].astype(np.float32)      # the previous way: slice copy + astype copy
        got, rate = soundqc.decode_coded(str(p))
        assert rate == 16000 and got.dtype == np.float32 and got.shape == want.shape and got.shape[1] == ch
        assert np.array_equal(got, want)
        assert got.base is not None                                                  # a view of the decoded buffer, not a fresh copy of it


def test_decode_ffmpeg_never_holds_more_than_the_budget_and_clamps_the_rate(tmp_path, monkeypatch):
    ff = _ffmpeg()
    p = tmp_path / "five.wav"
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "5", str(p)], check=True, timeout=60)
    assert len(soundqc.decode_ffmpeg(str(p), 16000, True)) >= 79000                      # the normal budget does not touch an ordinary decode
    monkeypatch.setattr(soundqc, "MAX_DECODE_BYTES", 64_000)                             # 1 s of 16 kHz mono
    x = soundqc.decode_ffmpeg(str(p), 16000, True)
    assert x is not None and len(x) <= 16000 * 1.05
    monkeypatch.undo()
    x = soundqc.decode_ffmpeg(str(p), 10 ** 9, True, dur=0.05)                           # an absurd rate is clamped, not asked for
    assert x is not None and len(x) <= soundqc.MAX_RATE * 0.06
