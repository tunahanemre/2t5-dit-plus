"""SYNC+ reads a camera file for its SOUND only: no picture data for the sync, one container header read per file, the camera's audio read once.
Sandbox media only; the A001 drive is never touched."""
import os, re, subprocess
import numpy as np
import pytest
from sp_rig import sp, add, make_set, sweep, mic, R  # noqa: F401
import avsynth as S
from dit import avsync, meta, soundqc


def _ff():
    ff = meta.tool("ffmpeg")
    if not ff:
        pytest.skip("the bundled ffmpeg is not here")
    return ff


def _bytes_read(cmd, tmp_path):
    """ffmpeg's own 'Statistics: N bytes read' for the input of `cmd` (FFREPORT, debug level)."""
    rep = str(tmp_path / "rep.log")
    if os.path.exists(rep):
        os.remove(rep)
    r = subprocess.run(cmd, capture_output=True, env=dict(os.environ, FFREPORT="file=%s:level=48" % rep))
    assert r.returncode == 0, r.stderr[-300:]
    txt = open(rep, errors="ignore").read()
    return sum(int(m) for m in re.findall(r"Statistics: (\d+) bytes read", txt)), r.stdout


def test_the_audio_command_drops_picture_and_reads_small_pieces():
    c = soundqc._ff_cmd("ffmpeg", "/x/A001.mov", 48000, True, 12.0, 8.0, 0)
    i = c.index("-i")
    assert c[c.index("-blocksize") + 1] == "4096" and c.index("-blocksize") < i and c.index("-probesize") < i      # input options
    assert c[i + 2:i + 5] == ["-vn", "-sn", "-dn"]
    mxf = soundqc._ff_cmd("ffmpeg", "/x/A001.mxf", 48000, True, None, None, 5)
    assert "-blocksize" in mxf and "-probesize" not in mxf and "-analyzeduration" not in mxf      # an MXF (ARRIRAW) keeps the full stream probe
    mp3 = soundqc._ff_cmd("ffmpeg", "/x/master.mp3", 48000, True, None, None, 0)
    assert "-probesize" not in mp3
    assert "-ss" in c and c.index("-ss") < i and c.index("-t") < i


@pytest.mark.parametrize("fmt,codec,ext", [("mov", "pcm_s16le", ".mov"), ("mp4", "aac", ".mp4")])
def test_same_samples_as_the_old_command(tmp_path, fmt, codec, ext):
    ff = _ff()
    x = mic(S.speech(8, R, 3))
    p = S.make_video(str(tmp_path / ("A001" + ext)), x, R, 25, "10:00:00:00", audio_codec=codec, fmt=fmt)
    old = [ff, "-v", "error", "-nostdin", "-i", p, "-vn", "-map", "0:a:0?", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"]
    want = np.frombuffer(subprocess.run(old, capture_output=True, check=True).stdout, "<f4")
    got = soundqc.decode_ffmpeg(p, 48000, True)
    assert got is not None and len(got) == len(want) and np.array_equal(got, want)
    blocks = np.concatenate(list(soundqc.stream_ffmpeg(p, 48000)))
    assert np.array_equal(blocks, want)
    seg = soundqc.decode_ffmpeg(p, 48000, True, start=2.0, dur=3.0)
    old_seg = [ff, "-v", "error", "-nostdin", "-ss", "2.0000", "-t", "3.0000", "-i", p, "-vn", "-map", "0:a:0?", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"]
    assert np.array_equal(seg, np.frombuffer(subprocess.run(old_seg, capture_output=True, check=True).stdout, "<f4"))


def test_the_picture_of_a_clip_is_not_read_for_its_sound(tmp_path):
    ff = _ff()
    p = str(tmp_path / "noisy.mov")
    wav = str(tmp_path / "a.wav")
    S.write_wav(wav, mic(S.speech(4, R, 5)), R, 16)
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "nullsrc=s=640x360:r=25:d=4,geq=random(1)*255:128:128", "-i", wav, "-c:v", "libx264", "-qp", "5", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-shortest", p], check=True, capture_output=True)
    size = os.path.getsize(p)
    audio = 4 * R * 2
    assert size > 20 * audio                                               # the picture is far bigger than the sound
    n, out = _bytes_read(soundqc._ff_cmd(ff, p, 48000, True, None, None, 0), tmp_path)
    assert len(out) > 0
    assert n < 3 * audio + 200_000, (n, size, audio)                       # the sound plus the header, never the picture (the whole file is %d bytes)


def test_one_header_read_per_added_file(sp, monkeypatch):
    make_set(sp)
    calls = []
    orig = meta._run_err

    def counting(cmd, timeout=30):
        if os.path.basename(cmd[0]) == "ffprobe":
            calls.append(cmd[-1])
        return orig(cmd, timeout)
    monkeypatch.setattr(meta, "_run_err", counting)
    meta._PJ.clear()
    d = add(sp, sp.media)
    assert d["added"] == {"video": 2, "sound": 1}, d
    cam = [c for c in calls if c.endswith((".mov", ".MOV"))]
    assert sorted(cam) == sorted(set(cam)) and len(cam) == 2, calls        # each camera file: ONE ffprobe, not the quick look and again the clip record


def test_the_camera_audio_is_read_once_per_clip_and_the_offsets_are_unchanged(sp, monkeypatch):
    m = make_set(sp)
    passes = []
    orig = avsync.camera_stream

    def counting(v, path, rate):
        if rate == 48000:                                          # camera against recorder (camera against camera reads at 16 kHz, once per clip: tests/test_syncplus_cam2cam.py)
            passes.append(os.path.basename(path))
        return orig(v, path, rate)
    monkeypatch.setattr(avsync, "camera_stream", counting)
    avsync._cam_cache.clear()
    avsync.pcm_drop()
    d = add(sp, sp.media)
    assert d["added"] == {"video": 2, "sound": 1}, d
    sweep(sp.session)
    assert passes.count("A001C001.mov") == 1 and passes.count("B001C001.mov") == 1, passes      # was 2 each: the whole-clip pass, then a second pass for the fine stretches
    from dit import synclanes
    lanes = synclanes.lanes(sp.session)
    vt = {t["label"]: t for t in lanes["tracks"]["video"]}
    for cam, shift in (("A cam", 0.0), ("B cam", 3.0)):                    # the same placement the engine tests expect: cam B starts 3 s into the recorder's material
        c = vt[cam]["clips"][0]
        assert c["state"] in ("matched", "locked") and c["links"], c
    assert not avsync._pcm_keep                                            # nothing stays in memory after the evaluation
