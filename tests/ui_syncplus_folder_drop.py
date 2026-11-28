"""SYNC+: a FOLDER dropped into an EMPTY session is not ignored: the page answers the shell's drop with target "auto" and the service makes a track per folder, named after it (PluralEyes).
Cases: one folder, a folder of mixed video and sound, two folders at once; and a folder dropped where it cannot go in a session that has clips says so in plain words (never silence).
Headless page checks on the mock Wails bindings (tests/spmock.py, the shell's events are simulated). ONE Playwright Chromium, closed at the end.
usage: ~/.pyenv/versions/3.10.12/bin/python3 -I tests/ui_syncplus_folder_drop.py      env SP_PORT (2820-2829, default 2820)"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from spenv import Env, Checks
from spmock import Service

C = Checks(); ok = C.ok


def emit(pg, name, data=None):
    pg.evaluate("(a) => dispatchEvent(new CustomEvent('sp-event', {detail: {name: a[0], data: a[1]}}))", [name, data]); pg.wait_for_timeout(300)


def placed(pg): return [c for c in pg.evaluate("window.__spCalls") if c[0] == "PlaceDrop"]


env = Env()
try:
    svc = Service(empty=True); pg = env.sp(svc)
    ok("the session is empty (the empty card is up)", pg.locator(".ln-empty").is_visible())
    # 1. one folder of pictures
    emit(pg, "sync:dragover", {"x": 600, "y": 300, "nVideo": 3, "nSound": 0, "nFolder": 1, "folder": {"name": "CARD_A", "nVideo": 3, "nSound": 0, "devices": [{"name": "A cam", "kind": "video", "n": 3}], "recorders": []}})
    emit(pg, "sync:drop", {"dropId": "d1", "x": 600, "y": 300, "nVideo": 3, "nSound": 0, "nFolder": 1, "folder": {"name": "CARD_A", "nVideo": 3, "nSound": 0, "devices": [{"name": "A cam", "kind": "video", "n": 3}], "recorders": []}})
    p = placed(pg)
    ok("one folder: answered with auto", len(p) == 1 and p[0][1] == "d1" and p[0][2] == "auto", p)
    # 2. one folder of mixed video and sound
    emit(pg, "sync:dragover", {"x": 600, "y": 300, "nVideo": 2, "nSound": 1, "nFolder": 1, "folder": {"name": "DAY1", "nVideo": 2, "nSound": 1, "devices": [{"name": "A cam", "kind": "video", "n": 2}], "recorders": [{"name": "Rec 1", "kind": "sound", "n": 1}]}})
    emit(pg, "sync:drop", {"dropId": "d2", "x": 600, "y": 300, "nVideo": 2, "nSound": 1, "nFolder": 1, "folder": {"name": "DAY1", "nVideo": 2, "nSound": 1, "devices": [{"name": "A cam", "kind": "video", "n": 2}], "recorders": [{"name": "Rec 1", "kind": "sound", "n": 1}]}})
    p = placed(pg)
    ok("mixed folder: answered with auto", len(p) == 2 and p[1][1] == "d2" and p[1][2] == "auto", p)
    # 3. two folders at once (the shell sends counts, no single-folder fact)
    emit(pg, "sync:drop", {"dropId": "d3", "x": 600, "y": 300, "nVideo": 0, "nSound": 0, "nFolder": 2})
    p = placed(pg)
    ok("two folders: answered with auto", len(p) == 3 and p[2][1] == "d3" and p[2][2] == "auto", p)
    ok("no error, no console error", not pg.errs, pg.errs[:3])
    pg.close()

    # 4. a session WITH clips: a folder dropped where no track is under it is refused WITH a plain message
    svc = Service(); pg = env.sp(svc)
    box = pg.locator(".ln-wrap").bounding_box()
    x, y = box["x"] + box["width"] - 6, box["y"] + box["height"] - 6                      # the empty corner below the last track
    f = {"name": "CARD_Z", "nVideo": 2, "nSound": 0, "devices": [], "recorders": []}
    emit(pg, "sync:dragover", {"x": x, "y": y, "nVideo": 2, "nSound": 0, "nFolder": 1, "folder": f})
    emit(pg, "sync:drop", {"dropId": "d4", "x": x, "y": y, "nVideo": 2, "nSound": 0, "nFolder": 1, "folder": f})
    p = placed(pg)
    txt = pg.locator(".ln-st").inner_text() + " " + (pg.locator(".ln-nt").inner_text() if pg.locator(".ln-nt").count() else "")
    ok("blank spot: not placed anywhere (none)", len(p) == 1 and p[0][2] == "none", p)
    ok("blank spot: a plain message says why", "Drop the folder on a track" in txt, txt)
    pg.close()
finally:
    n = env.browsers
    env.close()
    print("browser instances launched:", n)
sys.exit(C.summary())
