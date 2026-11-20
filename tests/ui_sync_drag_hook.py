"""NATIVE DRAG HOOK: headless page check fed with the EXACT event payloads app/dragfacts emits (sync:dragover {x,y,nVideo,nSound,nFolder,folder:{name,nVideo,nSound,devices:[{name,kind,n}],
recorders:[...]}} and sync:dragleave), on the same event bus the shell uses. The page must draw one ghost row per camera, send the cameras' names to the shell on the drop, and clear on dragleave.
ONE Playwright Chromium (Python, the machine-wide slot), temp profile, closed at the end. Not collected by pytest.
usage: ~/.pyenv/versions/3.10.12/bin/python3 -I tests/ui_sync_drag_hook.py      env SP_PORT (2820-2829, default 2823)"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from spenv import Env, Checks
from spmock import Service

C = Checks(); ok = C.ok


def emit(pg, name, data=None):
    pg.evaluate("(a) => dispatchEvent(new CustomEvent('sp-event', {detail: {name: a[0], data: a[1]}}))", [name, data]); pg.wait_for_timeout(200)


env = Env(os.environ.get("SP_PORT", 2823))
try:
    svc = Service(); pg = env.sp(svc, reduced=True)
    A = pg.locator('[data-lane="video|A cam"]').first.bounding_box()
    two = {"name": "DAY1", "nVideo": 6, "nSound": 2, "devices": [{"name": "A cam", "kind": "video", "n": 3}, {"name": "B cam", "kind": "video", "n": 3}],
           "recorders": [{"name": "Rec 1", "kind": "sound", "n": 1}, {"name": "Rec 2", "kind": "sound", "n": 1}]}
    emit(pg, "sync:dragover", {"x": 900, "y": int(A["y"] + 20), "nVideo": 0, "nSound": 0, "nFolder": 1, "folder": two})
    ok("a-two-camera-folder-over-the-lanes-draws-one-ghost-row-per-camera", pg.locator(".ln-gwrap .ln-gtrk").count() == 2, pg.locator(".ln-gwrap").inner_text() if pg.locator(".ln-gwrap").count() else "")
    emit(pg, "sync:dragover", {"x": 905, "y": int(A["y"] + 22), "nVideo": 0, "nSound": 0, "nFolder": 1, "folder": two})            # the throttled stream: the same set again does not redraw a second set
    ok("a-second-dragover-of-the-same-folder-keeps-two-rows", pg.locator(".ln-gwrap .ln-gtrk").count() == 2)
    emit(pg, "sync:dragleave", None)                                                                                                   # a new drag always starts after the last one left
    one = {"name": "CARD_A", "nVideo": 3, "nSound": 0, "devices": [{"name": "A cam", "kind": "video", "n": 3}], "recorders": []}
    emit(pg, "sync:dragover", {"x": 900, "y": int(A["y"] + 20), "nVideo": 0, "nSound": 0, "nFolder": 1, "folder": one})
    ok("a-one-camera-folder-draws-one-ghost-row", pg.locator(".ln-gtrk").count() == 1, pg.locator(".ln-gtrk").count())
    emit(pg, "sync:dragover", {"x": 900, "y": int(A["y"] + 20), "nVideo": 2, "nSound": 0, "nFolder": 0})                              # plain files: no folder fact, the baseline outline only
    ok("files-without-a-folder-fact-draw-no-ghost-row", pg.locator(".ln-gtrk").count() == 0)
    emit(pg, "sync:dragover", {"x": 900, "y": int(A["y"] + 20), "nVideo": 0, "nSound": 0, "nFolder": 1, "folder": two})
    emit(pg, "sync:dragleave", None)
    ok("dragleave-clears-the-ghost-rows-and-the-highlight", pg.locator(".ln-gwrap, .ln-gtrk").count() == 0 and not pg.evaluate("[...document.querySelectorAll('.ln-lane.over')].length"))
    emit(pg, "sync:dragover", {"x": 900, "y": int(A["y"] + 20), "nVideo": 0, "nSound": 0, "nFolder": 1, "folder": two})
    gw = pg.locator(".ln-gwrap").bounding_box()
    pg.evaluate("window.__spCalls.length = 0")
    emit(pg, "sync:drop", {"dropId": "g1", "x": 900, "y": int(gw["y"] + 10), "nVideo": 0, "nSound": 0, "nFolder": 1, "folder": two})
    c = [x for x in pg.evaluate("window.__spCalls") if x[0] == "PlaceDrop"]
    ok("the-drop-hands-the-shell-the-camera-names-in-order", c and c[0][2].get("track_id") == "new-video" and len(c[0][2].get("devices") or []) == 2 and c[0][2].get("after_track"), c)
    ok("no-page-errors", not [e for e in pg.errs if "pageerror" in e], pg.errs)
finally:
    n = env.browsers
    env.close()
    print("browser instances launched:", n)
sys.exit(C.summary())
