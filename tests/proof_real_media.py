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
for i, (a, tc) in enumerate(((2, "10:00:02:00"), (14, "10:00:34:00"), (26, "10:00:26:00")), 1):        # camera clocks: C001 and C003 right, C002 far off (the sync finds the true spot by the waveform)
    S.make_video(os.path.join(root, "CARD_A", "A001C00%d.mov" % i), mic(cut(x1, a, a + 6), 5 + i), R, 25, tc, "2026-11-07T10:00:%02dZ" % (3 + 12 * (i - 1)))
for i, (a, tc) in enumerate(((5, "10:00:45:00"), (17, "10:00:09:00")), 1):          # camera B's clock is wrong on both clips
    S.make_video(os.path.join(root, "CARD_B", "B001C00%d.mov" % i), mic(cut(x2, a, a + 6), 15 + i), R, 25, tc, "2026-11-07T10:00:%02dZ" % (7 + 12 * (i - 1)))
S.make_video(os.path.join(root, "CARD_B", "B001C003.mov"), mic(other[:R * 6], 19), R, 25, "10:00:31:00", "2026-11-07T10:00:31Z")        # nobody recorded this voice: it stays unsynced
for n, (x, serial, seed) in enumerate(((x1, "SN100", 10), (x2, "SN200", 30)), 1):
    data = np.stack([x] + [mic(x, seed + i, 0.3) for i in range(3)], axis=1)
    S.write_wav(os.path.join(root, "SOUND", "S00%d.WAV" % n), data, R, 24, tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Sound Devices 833", originator_ref="USSDVSN%d" % (100 * n),
                ixml={"SCENE": "5", "TAPE": "R%d" % n, "NOTE": "boom", "USER": {"SERIAL": serial}, "TIMECODE_RATE": "25/1"}, tracks=["Boom", "Lav1", "Lav2", "Mix"], date="2026-11-07", time="10:00:00")
# a second day, dropped later as a FOLDER with two cameras (DAY1/CARD_A, DAY1/CARD_B): the lanes name the new tracks "DAY1 A cam" and "DAY1 B cam"
d1 = root.rstrip("/") + "-day1"
S.make_video(os.path.join(d1, "DAY1", "CARD_A", "A002C001.mov"), mic(cut(x1, 40, 46), 41), R, 25, "10:00:40:00", "2026-11-07T10:00:40Z")
S.make_video(os.path.join(d1, "DAY1", "CARD_B", "B002C001.mov"), mic(cut(x2, 42, 48), 43), R, 25, "10:00:42:00", "2026-11-07T10:00:42Z")
print("media in", root, "and", d1)
