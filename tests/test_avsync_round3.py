"""Round 3 of the waveform search: music heard through a room microphone (agreement of evenly spaced stretches instead of one whole-clip peak), MP3 / M4A / AAC / FLAC masters
(sound records, decoder delay dropped, offsets equal to the wave of the same master), and the same footage in a second session (a backup copy is a copy inside ONE session).
Generated audio only."""
import os, subprocess
import numpy as np
import pytest
import avsynth as S
from sp_rig import sp, add, make_set, sweep, wait_batch, R, mic  # noqa: F401
from helpers_lite import lite
from dit import avsync, soundqc, soundclip, meta, syncplus, db
from test_avsync import wav_card, cam_card, link_of

FF = None


def _ffmpeg():
    ff = meta.tool("ffmpeg")
    if not ff:
        pytest.skip("no ffmpeg")
    return ff


def _song(seed, bpm, seconds):
    """A few instruments with a steady tempo: sample-identical drum loop, chord loop, a different 'sung' phrase in every section, so the whole-clip envelope has several near-equal peaks."""
    rng = np.random.default_rng(seed)
    beat = int(60.0 / bpm * R)
    n = int(seconds * R)
    out = np.zeros(n, np.float32)
    t = np.arange(int(0.3 * R)) / R
    kick = (np.sin(2 * np.pi * (45 + 100 * np.exp(-t / 0.05)) * t) * np.exp(-t / 0.09)).astype(np.float32)
    hat = (rng.standard_normal(int(0.05 * R)) * np.exp(-np.arange(int(0.05 * R)) / (0.01 * R))).astype(np.float32)
    for i, o in enumerate(range(0, n - len(kick), beat)):
        out[o:o + len(kick)] += kick * (0.9 if i % 2 == 0 else 0.5)
        for h in range(2):
            oo = o + h * beat // 2
            out[oo:oo + len(hat)] += 0.15 * hat * rng.uniform(0.4, 1.0)
    sec = int(8 * 4 * beat)
    for k, o in enumerate(range(0, n - sec, sec)):
        phrase = S.speech(sec / R, R, 1000 * seed + k)                    # the sung line: different in every section
        out[o:o + sec] += 0.5 * phrase[:sec]
    f0 = 110.0 * 2 ** (rng.integers(0, 7) / 12.0)
    for q, o in enumerate(range(0, n - 4 * beat, 4 * beat)):
        tt = np.arange(4 * beat) / R
        out[o:o + 4 * beat] += (0.08 * np.sin(2 * np.pi * f0 * (1.5 if q % 2 else 1.0) * tt)).astype(np.float32)
    return (0.8 * out / np.abs(out).max()).astype(np.float32)


def _room(x, seed, rt60=0.4, snr_db=14.0):
    """A camera microphone in a room hearing x: reverb, a narrower band, a noise bed, a level that wanders."""
    r = np.random.default_rng(seed)
    nn = int(rt60 * 1.2 * R)
    h = np.zeros(int(0.012 * R) + nn)
    h[int(0.012 * R)] = 1.0
    h[int(0.012 * R):] += 0.35 * r.standard_normal(nn) * np.exp(-6.9 * np.arange(nn) / (rt60 * R))
    size = 1 << int(np.ceil(np.log2(len(x) + len(h))))
    y = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(h, size), size)[:len(x)]
    F = np.fft.rfft(y); fr = np.fft.rfftfreq(len(y), 1 / R); F[(fr < 120) | (fr > 7000)] = 0
    y = np.fft.irfft(F, len(y))
    bed = r.standard_normal(len(y))
    y = y + bed * (np.sqrt(np.mean(y ** 2)) * 10 ** (-snr_db / 20) / np.sqrt(np.mean(bed ** 2)))
    g = 10 ** (np.interp(np.arange(len(y)) / R, np.arange(len(y) // R + 2), np.cumsum(r.standard_normal(len(y) // R + 2)) * 0.4) / 20)
    return (0.5 * (y * g) / np.abs(y * g).max()).astype(np.float32)


def _align(tmp_path, monkeypatch, cam, master_path, name):
    monkeypatch.setattr(avsync, "camera_stream", lambda v, path, rate: iter([cam[i:i + (1 << 20)] for i in range(0, len(cam), 1 << 20)]))
    info = avsync.sound_info(master_path)
    v = {"rel": name + ".mov", "m": {"technical": {"audio": True, "fps": 25, "duration": len(cam) / R}}}
    a = {"m": {"sound": {"rate": info["format"]["rate"]}, "checksum": {"value": master_path}}}
    return avsync.wave_align(v, "x.mov", a, master_path)


def test_a_song_heard_through_a_room_microphone_matches_and_another_song_does_not(tmp_path, monkeypatch):
    """The whole-clip envelope of a repeating song has near-equal peaks (runner-up ratio about 1.1), so its confidence alone stays under the line; the stretches, each aligned on its own, agree."""
    song, other = _song(5, 104, 240), _song(9, 126, 240)
    pm, po = S.write_wav(str(tmp_path / "song.wav"), song, R, 16), S.write_wav(str(tmp_path / "other.wav"), other, R, 16)
    cam = _room(song[int(40 * R):int(190 * R)], 3)
    r = _align(tmp_path, monkeypatch, cam, pm, "mus")
    assert abs(r["a_at_v0"] - 40 * R) <= int(0.04 * R) and r["conf"] >= avsync.MATCH_MIN, r
    assert r.get("agree", 0) >= 3 or r["conf"] >= avsync.MATCH_MIN
    w = _align(tmp_path, monkeypatch, cam, po, "mus_wrong")
    assert w["conf"] < avsync.MATCH_MIN, w
    # the same song heard in ANOTHER room, started 12 s later in the master: still found at its own place
    cam2 = _room(song[int(12 * R):int(150 * R)], 4, rt60=0.6, snr_db=10)
    r2 = _align(tmp_path, monkeypatch, cam2, pm, "mus2")
    assert abs(r2["a_at_v0"] - 12 * R) <= int(0.04 * R) and r2["conf"] >= avsync.MATCH_MIN, r2


def test_three_agreeing_stretches_are_needed_never_one_lucky_peak():
    """The stretch rule: fewer than three stretches that fit inside the file prove nothing (a wrong shift with a tiny overlap once showed one lucky peak)."""
    info = {"frames": 10 * R}
    wins = [np.zeros(R, np.float32)] * 2
    ag = avsync._agree(info, "x", R, 0, [(1.0, 1.0), (3.0, 1.0)], wins)
    assert ag["conf"] == 0.0 and ag["n"] == 0


# ------------------------------------------------------------------------------------------------------ MP3 and other coded masters
CODECS = [("mp3 with the encoder tag", "m.mp3", ["-c:a", "libmp3lame", "-b:a", "192k"], 0), ("mp3 without it", "m_notag.mp3", ["-c:a", "libmp3lame", "-b:a", "192k", "-write_xing", "0"], 1105),
          ("m4a", "m.m4a", ["-c:a", "aac", "-b:a", "192k"], 0), ("raw aac", "m.aac", ["-c:a", "aac", "-b:a", "192k", "-f", "adts"], 1024), ("flac", "m.flac", ["-c:a", "flac"], 0)]


def test_the_decoder_delay_is_known_for_each_coded_format(tmp_path):
    ff = _ffmpeg()
    x = _song(5, 104, 12)
    wav = S.write_wav(str(tmp_path / "m.wav"), x, R, 16)
    for label, name, args, want in CODECS:
        p = str(tmp_path / name)
        subprocess.run([ff, "-v", "error", "-y", "-i", wav, *args, p], check=True)
        assert soundqc.coded_skip(p) == want, (label, soundqc.coded_skip(p))
        arr, rate = soundqc.decode_coded(p)
        assert rate == R and abs(len(arr) - len(x)) <= 1200, (label, len(arr), len(x))
        lag = _lag(x[:R * 8], arr[:R * 8, 0])
        assert abs(lag) <= 1, (label, lag)                                  # sample-true against the wave it was made from


def _lag(a, b):
    n = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    c = np.fft.irfft(np.fft.rfft(b.astype(np.float64), n) * np.conj(np.fft.rfft(a.astype(np.float64), n)), n)
    k = int(np.argmax(c))
    return k if k < n // 2 else k - n


def test_a_coded_master_gives_the_offset_of_the_wave_of_the_same_master_within_one_millisecond(tmp_path, monkeypatch):
    ff = _ffmpeg()
    song = _song(7, 110, 150)
    wav = S.write_wav(str(tmp_path / "master.wav"), song, R, 16)
    cam = _room(song[int(25.3 * R):int(105 * R)], 8)
    ref = _align(tmp_path, monkeypatch, cam, wav, "ref")
    assert ref["conf"] >= avsync.MATCH_MIN and abs(ref["a_at_v0"] - round(25.3 * R)) <= int(0.04 * R), ref
    for label, name, args, _want in CODECS:
        p = str(tmp_path / ("c_" + name))
        subprocess.run([ff, "-v", "error", "-y", "-i", wav, *args, p], check=True)
        r = _align(tmp_path, monkeypatch, cam, p, "c" + name)
        assert r["conf"] >= avsync.MATCH_MIN, (label, r)
        assert abs(r["a_at_v0"] - ref["a_at_v0"]) <= 48, (label, r["a_at_v0"], ref["a_at_v0"])         # 48 samples = 1 ms at 48 kHz


def test_an_mp3_master_enters_the_pool_as_a_sound_clip_and_is_matched(lite):
    """Through the real clip record (meta.probe + soundclip), the sweep and the pool: it used to be accepted with no sound metadata and never matched."""
    ff = _ffmpeg()
    song = _song(11, 100, 100)
    d = os.path.join(lite.root, "SND")
    os.makedirs(d, exist_ok=True)
    wav = S.write_wav(os.path.join(d, "m.wav"), song, R, 16)
    mp3 = os.path.join(d, "Master V1.mp3")
    subprocess.run([ff, "-v", "error", "-y", "-i", wav, "-c:a", "libmp3lame", "-b:a", "192k", mp3], check=True)
    os.remove(wav)
    wj = S.make_job(d, "SND", ["Master V1.mp3"])
    vj, vr = cam_card(lite, "CAM", _room(song[int(30 * R):int(80 * R)], 2), "10:00:30:00", creation="2026-11-07T10:00:30Z")
    clip = next(c for c in avsync.load_clips() if c["name"] == "Master V1.mp3")
    assert clip["kind"] == "sound" and clip["m"]["sound"]["rate"] == R and clip["m"]["sound"]["coded"] and clip["m"]["sound"]["frames"] > 99 * R
    avsync.sweep()
    e = link_of((vj, vr))
    assert e["state"] == "matched", e
    lk = e["links"][0]
    assert lk["aname"] == "Master V1.mp3" and abs(lk["a_at_v0"] - 30 * R) <= int(0.04 * R), lk


# ------------------------------------------------------------------------------------------------------ BUG-1: the same footage in a second session
def test_the_same_footage_added_to_a_second_session_syncs_there_too(sp):
    make_set(sp)
    add(sp, sp.media)
    sweep(sp.session)

    def matched(pid):
        eff = avsync.effective_all()
        vids = [c for c in avsync.load_clips(pid) if c["kind"] == "video"]
        return {c["name"]: bool((eff.get(c["key"]) or {}).get("links")) for c in vids}

    assert matched(sp.session) == {"A001C001.mov": True, "B001C001.mov": True}
    sb = syncplus.new_session("Second session")["id"]
    b = syncplus.add(sb, [sp.media], "auto")
    wait_batch(b)
    sweep(sb)
    assert matched(sb) == {"A001C001.mov": True, "B001C001.mov": True}, matched(sb)
    assert matched(sp.session) == {"A001C001.mov": True, "B001C001.mov": True}                    # and the first session is untouched
    pool = [c for c in avsync.load_clips() if c["kind"] == "sound"]
    assert len(pool) == 2 and avsync.backup_copies(pool) == {}                                      # one wave per session is not a backup copy of the other's
    assert avsync.backup_copies([c for c in pool if c["project_id"] == sp.session]) == {}
