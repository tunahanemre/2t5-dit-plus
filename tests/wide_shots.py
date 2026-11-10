"""Before / after pictures at 1920 for Offload (with camera + drive cards) and Clips (grid), from ANY worktree: the Rig of that worktree runs ITS ui, the mock comes from this file's tree.
usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/wide_shots.py WORKTREE OUT_DIR PREFIX      (ONE headless Chromium, temp profile)"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
wt, out, prefix = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, HERE)
from wide_mock import mock
sys.path.insert(0, os.path.join(wt, "tests"))
sys.path.remove(HERE); sys.path.insert(1, HERE)
os.environ.setdefault("DIT_CLASSIC_SCROLLBARS", "1"); os.environ.setdefault("DIT_NO_GUI_OPEN", "1")
from ui2_rig import Rig
import socket
with socket.socket() as k:
    k.bind(("127.0.0.1", 0)); port = k.getsockname()[1]
os.makedirs(out, exist_ok=True)
rig = Rig(port)
try:
    pg = rig.page(1920, 1000, "dark", mock=mock)
    pg.click('.tab[data-v="offload"]'); pg.wait_for_timeout(1800)
    pg.screenshot(path=os.path.join(out, "%s-offload-1920.png" % prefix))
    pg.click('.tab[data-v="library"]'); pg.wait_for_selector(".cc, .clr", timeout=15000); pg.wait_for_timeout(1500)
    pg.screenshot(path=os.path.join(out, "%s-clips-1920.png" % prefix))
    print("browser instances: 1")
finally:
    rig.close()
