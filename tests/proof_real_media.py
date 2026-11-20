"""Sandbox DEMO media for the real-sync proof video (tests/proof_real_sync.py): camera A (A001C001-C003), camera B (B001C001-C003), two recorders. Synthetic speech from tests/avsynth.py, known offsets;
B001C003 carries a different voice that no recorder has, so it cannot be synced (the red clip). Never real footage.
usage: DIT_VENDOR_FFMPEG=<vendor/ffmpeg> <venv python with numpy> tests/proof_real_media.py <media dir>"""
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
x1, x2, other = S.speech(60, R, 1), S.speech(60, R, 2), S.speech(12, R, 9)         # recorder 1 voice, recorder 2 voice, a voice nobody recorded
cut = lambda x, a, b: x[int(a * R):int(b * R)]
# camera A hears recorder 1, camera B hears recorder 2; each clip is a 6 s piece of the recording, its timecode a little off (the sync finds the true spot)
for i, (a, tc) in enumerate(((2, "10:00:03:00"), (14, "10:00:16:00"), (26, "10:00:27:00")), 1):
    S.make_video(os.path.join(root, "CARD_A", "A001C00%d.mov" % i), mic(cut(x1, a, a + 6), 5 + i), R, 25, tc, "2026-11-07T10:00:%02dZ" % (3 + 12 * (i - 1)))
for i, (a, tc) in enumerate(((5, "10:00:07:00"), (17, "10:00:19:00")), 1):
    S.make_video(os.path.join(root, "CARD_B", "B001C00%d.mov" % i), mic(cut(x2, a, a + 6), 15 + i), R, 25, tc, "2026-11-07T10:00:%02dZ" % (7 + 12 * (i - 1)))
S.make_video(os.path.join(root, "CARD_B", "B001C003.mov"), mic(other[:R * 6], 19), R, 25, "10:00:31:00", "2026-11-07T10:00:31Z")        # nobody recorded this voice: it stays unsynced
for n, (x, serial, seed) in enumerate(((x1, "SN100", 10), (x2, "SN200", 30)), 1):
    data = np.stack([x] + [mic(x, seed + i, 0.3) for i in range(3)], axis=1)
    S.write_wav(os.path.join(root, "SOUND", "S00%d.WAV" % n), data, R, 24, tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Sound Devices 833", originator_ref="USSDVSN%d" % (100 * n),
                ixml={"SCENE": "5", "TAPE": "R%d" % n, "NOTE": "boom", "USER": {"SERIAL": serial}, "TIMECODE_RATE": "25/1"}, tracks=["Boom", "Lav1", "Lav2", "Mix"], date="2026-11-07", time="10:00:00")
print("media in", root)
