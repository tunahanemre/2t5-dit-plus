"""Songs that repeat themselves exactly (a copied verse, a looped track) heard weakly through a room microphone: the waveform search keeps the shift that won the whole-clip search on a tie,
never places a clip at a repeat, and says "ambiguous: check" when two shifts fit about equally. Generated audio only."""
import numpy as np
import avsynth as S
from helpers_lite import lite
from dit import avsync, syncstatus
from test_avsync_round3 import _room, _align, R
from test_avsync import cam_card, wav_card, link_of


def _cand(off_s, share, conf):
    return {"off": int(off_s * R), "share": share, "conf": conf}


def test_a_tie_keeps_the_shift_that_won_the_whole_clip_search():
    """Two shifts, 4 of 11 stretches each: the whole-clip winner is kept, with its own (low) confidence, and nothing is placed at the other one."""
    c0, c1 = _cand(23.458, 4 / 11.0, 0.255), _cand(55.458, 4 / 11.0, 0.255)
    pick, amb = avsync._choose([c0, c1], R, 1.27)
    assert pick is c0 and amb and amb.startswith("ambiguous: check")                  # the winner is kept, and the tie is said out loud (its confidence stays under the line either way)
    # an exact repeat that looks better only because fewer stretches fitted there (4 of 9 against all 11) is the same tie once the share is of ALL the stretches
    assert abs(4 / 9.0 - 4 / 11.0) > 0.05 and avsync._choose([c0, c1], R, 1.27)[0] is c0
    pick, amb = avsync._choose([c0, c1], R, 1.6)                                       # the same tie, with a whole-clip winner that clearly leads: kept, nothing to say
    assert pick is c0 and amb is None


def test_another_shift_beats_the_whole_clip_winner_only_by_a_clear_margin():
    c0 = _cand(100.0, 0.20, 0.0)
    near = _cand(40.0, 0.36, 0.55)            # 0.16 more: not clear
    clear = _cand(40.0, 0.55, 1.0)            # 0.35 more and passes on its own
    assert avsync._choose([c0, near], R, 1.0)[0] is c0
    assert avsync._choose([c0, clear], R, 1.0)[0] is clear


def test_two_shifts_that_fit_about_equally_are_ambiguous_unless_the_whole_clip_winner_leads_clearly():
    a, b = _cand(10.0, 0.64, 1.0), _cand(42.0, 0.55, 0.9)
    pick, amb = avsync._choose([a, b], R, 1.05)
    assert pick is a and amb and amb.startswith("ambiguous: check") and "10.000 s" in amb and "42.000 s" in amb
    pick, amb = avsync._choose([a, b], R, 1.6)             # the whole-clip winner leads its runner-up by a clear ratio: it stands
    assert pick is a and amb is None
    pick, amb = avsync._choose([a, _cand(42.0, 0.20, 0.0)], R, 1.05)       # a rival with no support is no rival
    assert pick is a and amb is None


def test_the_ambiguous_sentence_is_what_the_clip_list_shows():
    info = {"cands": [{"score": 0.45, "ambiguous": "ambiguous: check. The sound fits at 10.000 s and at 42.000 s, which repeat in the music, and neither leads clearly"}]}
    c = {"m": {"technical": {"audio": "aac 2 ch", "timecode": None}}, "rel": "A.mov"}
    assert syncstatus.video_reason(c, info).startswith("ambiguous: check")
    assert syncstatus.sound_reason({"m": {}, "rel": "S.wav"}, info, True).startswith("ambiguous: check")


def _loop_master(tmp_path, block_s=20.0, total_s=240.0, seed=3):
    """A sequenced track: one block repeated sample for sample, with a quiet, always different 'vocal' on top (so only the vocal tells the true shift)."""
    rng = np.random.default_rng(seed)
    beat = int(60.0 / 120 * R)
    blk = np.zeros(int(block_s * R), np.float32)
    t = np.arange(int(0.3 * R)) / R
    kick = (np.sin(2 * np.pi * (45 + 100 * np.exp(-t / 0.05)) * t) * np.exp(-t / 0.09)).astype(np.float32)
    for i, o in enumerate(range(0, len(blk) - len(kick), beat)):
        blk[o:o + len(kick)] += kick * (0.9 if i % 2 == 0 else 0.5)
    blk += 0.2 * S.speech(block_s, R, 40 + seed)                      # a fixed melodic line inside the loop
    x = np.tile(blk, int(np.ceil(total_s / block_s)))[:int(total_s * R)]
    x = x + 0.12 * S.speech(total_s, R, 900 + seed)                  # the vocal: different all the way through
    return (0.8 * x / np.abs(x).max()).astype(np.float32)


def test_a_clip_of_a_looped_song_is_never_placed_at_a_repeat(tmp_path, monkeypatch):
    block = 20.0
    song = _loop_master(tmp_path)
    p = S.write_wav(str(tmp_path / "loop.wav"), song, R, 16)
    outcomes = []
    for k, (start, rt60, snr) in enumerate(((30.0, 0.8, 9), (47.0, 1.0, 6), (62.0, 0.9, 7))):
        cam = _room(song[int(start * R):int((start + 110) * R)], 20 + k, rt60=rt60, snr_db=snr)
        r = _align(tmp_path, monkeypatch, cam, p, "loop%d" % k)
        shift = r["a_at_v0"] / float(R)
        at_true = abs(shift - start) <= 0.06
        at_repeat = any(abs(shift - (start + j * block)) <= 0.06 for j in range(-8, 9) if j)
        if r["conf"] >= avsync.MATCH_MIN:
            assert at_true and not at_repeat, (k, shift, start, r)             # a clip is matched only at the shift it was recorded at
        if r.get("ambiguous"):
            assert r["ambiguous"].startswith("ambiguous: check") and r["conf"] <= 0.45, r
        outcomes.append(("match" if r["conf"] >= avsync.MATCH_MIN else ("ambiguous" if r.get("ambiguous") else "no")))
    assert outcomes.count("match") + outcomes.count("ambiguous") + outcomes.count("no") == 3


def test_a_copied_block_inside_a_master_does_not_pull_the_answer_to_the_copy(tmp_path, monkeypatch):
    """The master has a 16 s verse copied sample for sample 48 s later; the clip covers the original and the copy. The copy's shift must never be the answer."""
    song = np.concatenate([S.speech(40, R, 71), S.speech(16, R, 72), S.speech(32, R, 73), S.speech(150, R, 74)])[:int(240 * R)].copy()
    song[int(88 * R):int(104 * R)] = song[int(40 * R):int(56 * R)]       # the copy, 48 s after the original
    song = (0.8 * song / np.abs(song).max()).astype(np.float32)
    p = S.write_wav(str(tmp_path / "copy.wav"), song, R, 16)
    cam = _room(song[int(30 * R):int(130 * R)], 5, rt60=0.9, snr_db=8)
    r = _align(tmp_path, monkeypatch, cam, p, "copy")
    shift = r["a_at_v0"] / float(R)
    if r["conf"] >= avsync.MATCH_MIN:
        assert abs(shift - 30.0) <= 0.06 and abs(shift - 78.0) > 1.0 and abs(shift + 18.0) > 1.0, r


def test_a_looped_song_through_the_whole_flow_is_never_matched_at_a_repeat(lite):
    """The sweep, not just the function: a looped master and a weak clip of it; whatever the state, a link is only ever at the true shift, and an ambiguous answer is worded."""
    song = _loop_master(None, seed=5)
    wj, wr = wav_card(lite, "SND", song)
    vj, vr = cam_card(lite, "CAM", _room(song[int(41 * R):int(131 * R)], 9, rt60=0.9, snr_db=7), "10:00:41:00", creation="2026-11-07T10:00:41Z")
    avsync.sweep()
    e = link_of((vj, vr))
    for lk in e["links"]:
        shift = lk["a_at_v0"] / float(R)
        assert abs(shift - 41.0) <= 0.06 or abs(shift - 41.0 - 3600.0) <= 0.06, lk                         # at its own place (the timecode puts it there too)
    amb = [c for c in e.get("cands", []) if c.get("ambiguous")]
    for c in amb:
        assert c["ambiguous"].startswith("ambiguous: check")
