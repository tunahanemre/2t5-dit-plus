"""dit/peaks.py: the min / max per bin the Sync lanes draw (fix/sync-zoom-window-token, 2026-11-11). A WAV with a clap spike at 1.000 s: the whole-file answer and a zoomed window both show it, the zoomed one finer, bins are right, a window is cut from the file."""
import os
import numpy as np
import pytest
import avsynth as S
from dit import bwf, peaks
from sp_rig import sp  # noqa: F401

R = 48000


@pytest.fixture
def wav(tmp_path):
    x = (np.random.default_rng(3).standard_normal(R * 4) * 0.02).astype(np.float32)
    x[R:R + 24] = 0.95                                              # the clap at 1.000 s
    p = str(tmp_path / "clap.wav"); S.write_wav(p, x, R, 16)
    return p


def test_whole_file_overview_shows_the_spike_in_the_right_bin(wav):
    info = bwf.read(wav)
    r = peaks.window(wav, info, 0, 1e9, 400)
    assert r["n"] == 400 and abs(r["dur"] - 4.0) < 0.01 and len(r["channels"]) == 1 and len(r["channels"][0]["max"]) == 400
    mx = r["channels"][0]["max"]; i = int(np.argmax(mx))
    assert abs(i * 4.0 / 400 - 1.0) <= 0.02 and mx[i] > 0.9


def test_a_zoomed_window_is_finer_and_only_covers_that_window(wav):
    info = bwf.read(wav)
    r = peaks.window(wav, info, 0.9, 1.1, 200)
    assert abs(r["t0"] - 0.9) < 0.001 and abs(r["t1"] - 1.1) < 0.001 and r["n"] == 200
    mx = r["channels"][0]["max"]; i = int(np.argmax(mx))
    assert abs(0.9 + i * 0.2 / 200 - 1.0) <= 0.002 and mx[i] > 0.9
    assert max(r["channels"][0]["max"][:20]) < 0.2                      # before the clap: only the noise floor
    # a window past the end is silence, never an error
    r2 = peaks.window(wav, info, 3.9, 9.0, 50)
    assert r2["t1"] <= 4.001 and r2["n"] == 50


def test_the_sync_plus_route_and_the_lanes_payload_carry_the_peaks(sp):
    import urllib.parse
    from sp_rig import add, sweep
    from dit import avsync, synclanes, syncroutes
    x = (np.random.default_rng(4).standard_normal(R * 3) * 0.02).astype(np.float32); x[R:R + 24] = 0.9
    p = os.path.join(sp.media, "REC1.wav"); S.write_wav(p, x, R, 16)
    add(sp, p); sweep(sp.session)
    c = next(c for c in avsync.load_clips(sp.session) if c["kind"] == "sound")
    key = "%d|%s" % c["key"]
    st, r = syncroutes._peaks(urllib.parse.quote(key, safe=""), {"t0": "0.9", "t1": "1.1", "n": "100"}, None, None)
    assert st == 200 and r["n"] == 100 and abs(r["t0"] - 0.9) < 0.001 and max(r["channels"][0]["max"]) > 0.85
    blk = next(b for t in synclanes.lanes(sp.session)["tracks"]["sound"] for b in t["clips"] if b["key"] == key)
    assert blk["peaks"] == "/api/sp/clip/%s/peaks" % urllib.parse.quote(key, safe="") and blk["film"] is None


def test_not_a_wave_is_a_clean_refusal(tmp_path):
    p = str(tmp_path / "x.wav"); open(p, "wb").write(b"nope")
    with pytest.raises(ValueError):
        peaks.window(p, bwf.read(p), 0, 1, 10)
