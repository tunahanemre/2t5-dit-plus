"""Sandbox media for tests/ui_syncplus_real.py: two cameras and one recorder, one scene (A cam jam-synced by timecode, B cam by waveform only). Synthetic tracks from tests/avsynth.py, known offsets. Never real footage.
usage: DIT_VENDOR_FFMPEG=<vendor/ffmpeg> <venv python with numpy> tests/sp_real_media.py <media dir>"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import avsynth as S

R = 48000


def mic(x, seed=5, gain=0.6):
    rng = np.random.default_rng(seed)
    y = np.convolve(x, np.ones(4) / 4, mode="same") * gain + rng.standard_normal(len(x)).astype(np.float32) * 0.01
    return y.astype(np.float32)


root = sys.argv[1]
x = S.speech(40, R, 1)
S.make_video(os.path.join(root, "CARD_A", "A001C001.mov"), mic(x[:R * 6], 5), R, 25, "10:00:12:00", "2026-11-07T10:00:12Z")
S.make_video(os.path.join(root, "CARD_B", "B001C001.mov"), mic(x[R * 3:R * 9], 6), R, 25, "10:00:15:00", "2026-11-07T10:00:15Z")
data = np.stack([x] + [mic(x, 10 + i, 0.3) for i in range(3)], axis=1)
S.write_wav(os.path.join(root, "SOUND", "S001.WAV"), data, R, 24, tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Sound Devices 833", originator_ref="USSDVSN100",
            ixml={"SCENE": "5", "TAPE": "R1", "NOTE": "boom", "USER": {"SERIAL": "SN100"}, "TIMECODE_RATE": "25/1"}, tracks=["Boom", "Lav1", "Lav2", "Mix"], date="2026-11-07", time="10:00:00")
print("media in", root)
