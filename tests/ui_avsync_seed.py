"""Seed a private data folder with a synced take (boom WAV + camera clip) for the headless UI check. Usage: ui_avsync_seed.py <root>. Not collected by pytest."""
import os, sys, threading
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
root = sys.argv[1]
from dit import config, db, role, node, avsync
config.DATA = os.path.join(root, "data"); config.STATE_DIR = os.path.join(root, "state")
role.reset_cache(); node.reset_cache(); role.seed("primary"); config.ensure_dirs()
db._path = None; db._local = threading.local(); db.init(os.path.join(config.DATA, "dit.db"))
import avsynth as S
from test_avsync import R, mic, sl, wav_card, cam_card


class L:
    pass


l = L(); l.root = os.path.join(root, "media"); os.makedirs(l.root, exist_ok=True)
x = S.speech(70, R, 3)
wav_card(l, "SND", x, scene="12A", take="3")
cam_card(l, "CAM", mic(sl(x, 12.36, 15)), "10:00:12:09")
x2 = S.speech(30, R, 4)
wav_card(l, "LOOSE", x2, tc_label="09:00:00:00", scene="99", take="1", serial="SN2")          # a sound file that belongs to no clip
avsync.sweep()
db.set_setting("assets_url", "http://127.0.0.1:9")
print("seeded", db.one("SELECT COUNT(*) n FROM av_sync")["n"])
