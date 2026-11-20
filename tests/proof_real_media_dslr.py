"""Sandbox DEMO media for the DSLR real-sync proof (tests/proof_real_sync_dslr.py): camera A with a good clock (A001C001-C002), a DSLR camera C with NO timecode at all (C0001-C0003, a creation time hours away),
one recorder. Synthetic speech from tests/avsynth.py with known offsets. Never real footage.
usage: DIT_VENDOR_FFMPEG=<vendor/ffmpeg> <venv python with numpy> tests/proof_real_media_dslr.py <media dir>"""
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
x1 = S.speech(150, R, 1)
cut = lambda x, a, b: x[int(a * R):int(b * R)]
L = 40                                                                                                         # clip length in seconds: camera-to-camera sync needs about 10 s or more of shared audio
for i, (a, tc) in enumerate(((10, "10:00:10:00"), (70, "10:01:10:00")), 1):                                   # camera A: the clock is right
    S.make_video(os.path.join(root, "CARD_A", "A001C00%d.mov" % i), mic(cut(x1, a, a + L), 5 + i), R, 25, tc, "2026-11-07T10:%02d:%02dZ" % (a // 60, a % 60))
for i, a in enumerate((11.2, 71.4, 120), 1):                                                                  # the DSLR: no timecode, a creation time hours off; only its audio says where it belongs (C0001 and C0002 film the same moments as A001C001 / C002; C0003 is alone)
    S.make_video(os.path.join(root, "CARD_C", "C000%d.mov" % i), mic(cut(x1, a, a + L), 20 + i), R, 25, None, "2026-11-07T16:%02d:00Z" % (10 + 7 * i))
S.write_wav(os.path.join(root, "SOUND", "S001.WAV"), np.stack([x1] + [mic(x1, 10 + i, 0.3) for i in range(3)], axis=1), R, 24, tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Sound Devices 833", originator_ref="USSDVSN100",
            ixml={"SCENE": "5", "TAPE": "R1", "NOTE": "boom", "USER": {"SERIAL": "SN100"}, "TIMECODE_RATE": "25/1"}, tracks=["Boom", "Lav1", "Lav2", "Mix"], date="2026-11-07", time="10:00:00")
print("media in", root)
