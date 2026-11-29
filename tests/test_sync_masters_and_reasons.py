"""Through the real Sync+ add path: MP3 / M4A / AAC / FLAC / AIFF / CAF masters are accepted and matched like the wave of the same master (offsets within 1 ms), and an ambiguous answer ("ambiguous:
check") is the clip's reason in the lanes payload the page reads. Generated audio only."""
import json, os, subprocess
import numpy as np
import pytest
import avsynth as S
from sp_rig import sp, add, sweep, wait_batch, R, mic  # noqa: F401
from dit import avsync, synclanes, syncplus, meta
from test_avsync_round3 import _song, _room

FORMATS = [("wav", "master.wav", None), ("mp3", "master.mp3", ["-c:a", "libmp3lame", "-b:a", "192k"]), ("m4a", "master.m4a", ["-c:a", "aac", "-b:a", "192k"]),
           ("aac", "master.aac", ["-c:a", "aac", "-b:a", "192k", "-f", "adts"]), ("flac", "master.flac", ["-c:a", "flac"]), ("aiff", "master.aiff", ["-c:a", "pcm_s16be"]),
           ("aif", "master.aif", ["-c:a", "pcm_s16be", "-f", "aiff"]), ("caf", "master.caf", ["-c:a", "pcm_s16le"])]


def _link_of_camera(pid):
    eff = avsync.effective_all()
    cam = next(c for c in avsync.load_clips(pid) if c["kind"] == "video")
    return cam, eff.get(cam["key"]) or {"links": [], "state": "unmatched"}


def test_every_master_format_is_accepted_by_the_add_path_and_matched_like_the_wave(sp):
    ff = meta.tool("ffmpeg")
    if not ff:
        pytest.skip("no ffmpeg")
    song = _song(7, 110, 130)
    clip = _room(song[int(31.7 * R):int(100 * R)], 8)
    src = S.write_wav(os.path.join(sp.root, "_src.wav"), song, R, 16)
    offsets, results = {}, {}
    for fmt, name, args in FORMATS:
        folder = os.path.join(sp.media, "set_" + fmt)
        S.make_video(os.path.join(folder, "CAM", "C001.mov"), clip, R, 25, "10:00:31:00", "2026-11-07T10:00:31Z")
        os.makedirs(os.path.join(folder, "MASTER"), exist_ok=True)
        dst = os.path.join(folder, "MASTER", name)
        if args is None:
            S.write_wav(dst, song, R, 16)
        else:
            subprocess.run([ff, "-v", "error", "-y", "-i", os.path.join(sp.root, "_src.wav"), *args, dst], check=True)
        sess = syncplus.new_session("fmt " + fmt)["id"]
        b = syncplus.add(sess, [folder], "auto")
        d = wait_batch(b)
        assert not d.get("skipped"), (fmt, d.get("skipped"))
        assert d["added"]["sound"] == 1 and d["added"]["video"] == 1, (fmt, d)
        sweep(sess)
        cam, e = _link_of_camera(sess)
        assert e["links"], (fmt, e)
        assert e["links"][0]["aname"] == name and e["links"][0]["confidence"] >= avsync.MATCH_MIN, (fmt, e["links"][0])
        offsets[fmt] = e["links"][0]["a_at_v0"]
    ref = offsets["wav"]
    assert abs(ref - round(31.7 * R)) <= int(0.05 * R), ref
    for fmt, off in offsets.items():
        assert abs(off - ref) <= 48, (fmt, off, ref)                              # 48 samples = 1 ms at 48 kHz


def _blocks(node):
    """Every clip block of a lanes payload, wherever it sits (a track, no track, unmatched): a dict with a key, a kind and a state."""
    if isinstance(node, dict):
        if "key" in node and "kind" in node and "state" in node and "name" in node:
            yield node
        for v in node.values():
            yield from _blocks(v)
    elif isinstance(node, list):
        for v in node:
            yield from _blocks(v)


def _twice_master(sp):
    """A song that exists twice, sample for sample (a master with a copied half): a clip of it fits at two shifts equally."""
    x = S.speech(60, R, 91)
    x = (0.8 * x / np.abs(x).max()).astype(np.float32)
    master = np.concatenate([x, x])
    S.write_wav(os.path.join(sp.media, "MASTER", "twice.wav"), master, R, 16)
    S.make_video(os.path.join(sp.media, "CAM", "C001.mov"), _room(x[5 * R:55 * R], 3, rt60=0.5, snr_db=14), R, 25, "10:00:05:00", "2026-11-07T10:00:05Z")
    return x


def test_an_ambiguous_answer_is_the_clips_reason_in_the_lanes_payload(sp):
    _twice_master(sp)
    add(sp, sp.media)
    sweep(sp.session)
    cam, e = _link_of_camera(sp.session)
    assert e["links"] == [] and e["state"] == "candidates", e
    lanes = synclanes.lanes(sp.session)
    blob = json.dumps(lanes)
    assert "ambiguous: check" in blob
    blk = next(c for c in _blocks(lanes) if c["name"] == "C001.mov")
    assert blk["state"] == "candidates" and blk["reason"].startswith("ambiguous: check") and " 4.9" in blk["reason"] and " 64.9" in blk["reason"], blk         # the shifts, about 5 s and 65 s (the room is a few ms of delay)
    snd = next(c for c in _blocks(lanes) if c["kind"] == "sound")
    assert snd["state"] == "candidates" and snd["reason"].startswith("ambiguous: check"), snd


def test_a_weak_candidate_says_how_weak_in_the_lanes_payload(sp):
    """Not ambiguous, just weak: the clip's reason is the sentence the DIT+ list shows (best score, and the line)."""
    x = S.speech(60, R, 92)
    S.write_wav(os.path.join(sp.media, "MASTER", "m.wav"), x, R, 16)
    S.make_video(os.path.join(sp.media, "CAM", "C001.mov"), mic(S.speech(50, R, 93), 4), R, 25, "10:00:05:00", "2026-11-07T10:00:05Z")      # another sound: nothing fits
    add(sp, sp.media)
    sweep(sp.session)
    lanes = synclanes.lanes(sp.session)
    blk = next(c for c in _blocks(lanes) if c["name"] == "C001.mov")
    assert blk["state"] in ("no_match", "candidates")
    if blk["state"] == "candidates":
        assert blk["reason"] and ("weak match" in blk["reason"] or blk["reason"].startswith("ambiguous"))
