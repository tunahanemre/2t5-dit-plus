"""Proxies made from synced sound: every recorder channel its own mono stream with its name, every linked file used, the Player's stereo built from the mix channels, and the finished
proxy checked against the recorder file (a wrong offset is caught). Synthetic media only."""
import json, os, subprocess
import numpy as np
import pytest
from helpers_lite import lite
from pfix import pj, drain
import pmedia as M
import avsynth as S
from dit import avsync, dailies, db, names, meta
from dit.dailies import create_job
from test_dailies import preset, outs, out_file

R = 48000


def pid():
    return db.one("SELECT id FROM project")["id"]


def poly_wav(pj, card, chans, tracks, serial="SN7", tc="10:00:00:00"):
    d = os.path.join(pj.root, card)
    S.write_wav(os.path.join(d, "SOUND", "S001.WAV"), np.stack(chans, axis=1), R, 24, tc_samples=S.tc_samples_of(tc, 25), originator="Sound Devices 833", originator_ref="USSDV" + serial,
                ixml={"SCENE": "1", "TAKE": "1", "TAPE": "R1", "USER": {"SERIAL": serial}, "TIMECODE_RATE": "25/1"}, tracks=tracks)
    return S.make_job(d, card, ["SOUND/S001.WAV"])


def ffprobe_audio(path):
    r = subprocess.run([meta.tool("ffprobe"), "-v", "error", "-select_streams", "a", "-show_entries", "stream=channels:stream_tags", "-of", "json", path], capture_output=True, check=True)
    return json.loads(r.stdout)["streams"]


def decode(path, stream, rate=R):
    r = subprocess.run([M.ff(), "-v", "error", "-i", path, "-map", "0:a:%d" % stream, "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, dtype=np.float32)


def lag_frames(a, b, fps=25.0):
    """Lag of b against a in frames (positive = b later)."""
    n = min(len(a), len(b), R * 4)
    c = np.fft.irfft(np.fft.rfft(a[:n], 2 * n) * np.conj(np.fft.rfft(b[:n], 2 * n)))
    k = int(np.argmax(c))
    k = k - 2 * n if k > n else k
    return -k / R * fps


def scene(pj, tracks=("Boom", "Lav1", "Lav2", "Mix"), offset=R * 2):
    x = S.speech(10, R, 51)
    chans = [x, np.roll(x, 7919) * .6, np.roll(x, 12011) * .5, (x + np.roll(x, 7919) * .6) * .5]       # the last one is the mix
    aj = poly_wav(pj, "CARDW", chans[:len(tracks)], list(tracks))
    jid = pj.add("CARDV", {"V.mov": dict(fps=25, dur=6.0, tc="10:00:00:00", audio="pcm")})
    avsync.pair(jid, "V.mov", aj, "SOUND/S001.WAV", offset_samples=offset)                 # the recorder sits 2.0 s into its file at the video's first frame
    return jid, aj, chans, x


def run(pj, jid, **kw):
    pid_ = create_job(preset(**kw), [(jid, "V.mov")])
    drain(pj.worker())
    c = outs(pid_)[0]
    return c, out_file(c)


def test_every_recorder_channel_is_its_own_mono_stream_with_its_name_and_in_sync(pj):
    jid, aj, chans, x = scene(pj)
    names.set_name(pid(), "recorder", avsync.recorder_key(next(c for c in avsync.load_clips(pid()) if c["key"] == (aj, "SOUND/S001.WAV"))), 1, "Host")
    c, path = run(pj, jid, audio="synced", codec="prores_422", name="named")
    assert c["state"] == "done", c["reason"]
    st = ffprobe_audio(path)
    assert [s["channels"] for s in st] == [1, 1, 1, 1]
    # a MOV stores the stream title as its 'name' atom (ffprobe shows it as tag "name"); handler_name carries the same text
    assert [s["tags"].get("title") or s["tags"].get("name") for s in st] == ["Mix", "Host", "Lav1", "Lav2"] and [s["tags"]["handler_name"] for s in st] == ["Mix", "Host", "Lav1", "Lav2"]    # the mix comes first (review fix: it is the default stream)
    for n in range(4):                                                                       # decoded stream N is source channel N, at the expected offset
        got = decode(path, n)
        want = chans[(3, 0, 1, 2)[n]][2 * R:2 * R + len(got)]                               # stream order is Mix, Host, Lav1, Lav2
        m = min(len(got), len(want), R * 5)
        assert abs(lag_frames(want[:m], got[:m])) <= 0.5, (n, lag_frames(want[:m], got[:m]))
        assert float(np.corrcoef(want[:m], got[:m])[0, 1]) > 0.99
    v = json.loads(c["verify_json"])
    assert v["checks"]["sync"]["ok"] is True and "names_version" in v["applied"]


def test_the_players_stereo_is_built_from_the_mix_so_channel_four_is_not_lost(pj):
    x = S.speech(10, R, 52)
    silent = np.zeros_like(x)
    aj = poly_wav(pj, "CARDW", [silent, silent, silent, x, silent, silent], ["Boom", "Lav1", "Lav2", "Mix", "Lav3", "Lav4"])    # 6 channels: ffmpeg would call it 5.1 and drop the LFE (channel 4)
    jid = pj.add("CARDV", {"V.mov": dict(fps=25, dur=6.0, tc="10:00:00:00", audio="pcm")})
    avsync.pair(jid, "V.mov", aj, "SOUND/S001.WAV", offset_samples=R * 2)
    c, path = run(pj, jid, audio="synced", codec="player", name="pl")
    assert c["state"] == "done", c["reason"]
    st = ffprobe_audio(path)
    assert len(st) == 1 and st[0]["channels"] == 2
    got = decode(path, 0)
    assert float(np.abs(got).max()) > 0.05                                                    # the tone on channel 4 is audible
    want = x[2 * R:2 * R + len(got)]
    m = min(len(got), len(want), R * 4)
    assert abs(lag_frames(want[:m], got[:m])) <= 1.0


def test_with_no_mix_track_the_isolated_channels_are_summed_for_the_player(pj):
    x = S.speech(10, R, 53)
    aj = poly_wav(pj, "CARDW", [x, np.zeros_like(x)], ["Boom", "Lav1"], serial="SN8")
    jid = pj.add("CARDV", {"V.mov": dict(fps=25, dur=6.0, tc="10:00:00:00", audio="pcm")})
    avsync.pair(jid, "V.mov", aj, "SOUND/S001.WAV", offset_samples=R * 2)
    c, path = run(pj, jid, audio="synced", codec="player", name="pl2")
    assert c["state"] == "done", c["reason"]
    assert float(np.abs(decode(path, 0)).max()) > 0.05


def test_every_linked_file_is_used_a_split_take_is_placed_in_time(pj):
    x = S.speech(12, R, 54)
    d1, d2 = os.path.join(pj.root, "W1"), os.path.join(pj.root, "W2")
    ix = {"SCENE": "1", "TAKE": "1", "USER": {"SERIAL": "Z1"}, "TIMECODE_RATE": "25/1"}
    S.write_wav(os.path.join(d1, "S1.WAV"), x[:3 * R], R, 24, tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Zoom F8", originator_ref="UA", ixml=ix, tracks=["Boom"])
    S.write_wav(os.path.join(d2, "S2.WAV"), x[3 * R:9 * R], R, 24, tc_samples=S.tc_samples_of("10:00:03:00", 25), originator="Zoom F8", originator_ref="UB", ixml=ix, tracks=["Boom"])
    j1, j2 = S.make_job(d1, "W1", ["S1.WAV"]), S.make_job(d2, "W2", ["S2.WAV"])
    jid = pj.add("CARDV", {"V.mov": dict(fps=25, dur=8.0, tc="10:00:00:00", audio="pcm")})
    avsync.pair(jid, "V.mov", j1, "S1.WAV", offset_samples=0)
    avsync.pair(jid, "V.mov", j2, "S2.WAV", offset_samples=-3 * R)                         # the second file starts 3 s into the clip
    links = dailies.sound_links(jid, "V.mov")
    assert [l["name"] for l in links] == ["S1.WAV", "S2.WAV"]
    c, path = run(pj, jid, audio="synced", codec="prores_422", name="split")
    assert c["state"] == "done", c["reason"]
    assert len(ffprobe_audio(path)) == 1                                                      # one lane, one channel: the two files are one stream
    got = decode(path, 0)
    assert float(np.abs(got[:3 * R]).max()) > 0.05                                            # the first file at the start
    assert float(np.abs(got[3 * R + R // 2:5 * R]).max()) > 0.05                              # the second file where its own offset puts it


def test_a_proxy_whose_sound_is_in_the_wrong_place_is_caught(pj, monkeypatch):
    jid, aj, chans, x = scene(pj)
    real = dailies.synced_audio

    def late(links, idx0, player, ratio, n_prev, max_streams=16):
        moved = [{**l, "offset": l["offset"] - int(12 / 25.0 * R)} for l in links]        # an encoder told the wrong place: 12 frames
        return real(moved, idx0, player, ratio, n_prev, max_streams)
    monkeypatch.setattr(dailies, "synced_audio", late)
    c, path = run(pj, jid, audio="synced", codec="prores_422", name="bad")
    v = json.loads(c["verify_json"]) if c.get("verify_json") else {}
    assert v["sync"]["ok"] is False and abs(v["sync"]["lags_frames"][0]) > 5
    assert c["state"] != "done" and "sync" in (c["reason"] or "")
