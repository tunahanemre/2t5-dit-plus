"""IDENTITY OFFER on the card tile:
a copied card whose own files name the camera but whose project has none shows ONE sentence that says so and ONE prefilled step "Add GoPro HERO8 Black as Cam A and file this card under it"
(POST /api/job/<id>/resolve-detected). Without a detection the old note stays, but its sentence ends with a period (it ran into "Filed under").
Mocked state (tests/wide_mock.py), real server for everything else, ONE headless Chromium. usage: ~/.pyenv/versions/3.10.12/bin/python3 tests/ui_identity_offer.py"""
import json, os, socket, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig
from wide_mock import card, drive, mock
os.environ.setdefault("DIT_NO_GUI_OPEN", "1")
with socket.socket() as k:
    k.bind(("127.0.0.1", 0)); PORT = int(os.environ.get("UI_PORT") or k.getsockname()[1])
T = {}
posts = []


def ok(name, cond, info=""):
    T[name] = bool(cond)
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


def my_mock(pg):
    mock(pg)
    a = card(1, "done"); a.update(identity="unresolved", copied=True, can_resolve=True, camera=None, identity_reason="no registered card and the files do not clearly name one camera",
                                   identity_offer={"label": "GoPro HERO8 Black", "camera_label": "Cam A", "maker": "GoPro", "model": "HERO8 Black"})
    b = card(2, "done"); b.update(identity="unresolved", copied=True, can_resolve=True, camera=None, identity_reason="two cameras claim this card", identity_offer=None)

    c3 = card(3, "done"); c3.update(auto_camera={"label": "GoPro HERO8 Black", "camera": "Cam A", "how": "added"})

    def state(route):
        r = route.fetch(headers={k: v for k, v in route.request.headers.items() if k.lower() != "if-none-match"}); j = r.json()
        j["cards"] = [c for c in j.get("cards", []) if c.get("type") not in ("card", "drive")] + [a, b, c3, drive(1, "A"), drive(2, "B")]
        route.fulfill(json=j)
    pg.route("**/api/state", state)

    def res(route):
        posts.append(route.request.url)
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "job": 901, "identity": "resolved"}))
    pg.route("**/api/job/901/resolve-detected", res)

    def undo(route):
        posts.append(route.request.url)
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "job": 903, "identity": "unresolved"}))
    pg.route("**/api/job/903/undo-auto-camera", undo)


rig = Rig(PORT)
try:
    for w in (1280, 390):
        pg = rig.page(w, 1000, "dark", mock=my_mock)
        pg.wait_for_selector("#grid > *", timeout=15000); pg.wait_for_timeout(600)
        txt = pg.inner_text("#main")
        ok("%d: the detected camera is named in one sentence" % w, "GoPro HERO8 Black was detected from the card's own files; this project has no camera for it yet." in txt, txt[:200])
        ok("%d: the offered card does NOT say 'identity needs you'" % w, txt.count("identity needs you") == 1, str(txt.count("identity needs you")))      # only the second card (no detection) says it
        btn = pg.locator("button[data-a=resolvedet]")
        ok("%d: ONE prefilled step with the camera name and model" % w, btn.count() == 1 and "Add GoPro HERO8 Black as Cam A and file this card under it" in btn.inner_text(), btn.inner_text() if btn.count() else "none")
        ok("%d: the other card (no detection) keeps its note, with a period before 'Filed under'" % w, "two cameras claim this card. Filed under _UNRESOLVED" in txt.replace("\n", " "), txt[:300])
        ok("%d: the button label is not cut" % w, pg.evaluate("(() => { const b = document.querySelector('button[data-a=resolvedet]'); return b.scrollWidth <= b.clientWidth + 1 && b.getBoundingClientRect().right <= document.documentElement.clientWidth })()"))
        ok("%d: an auto-added camera is one line with Undo" % w, "Added GoPro HERO8 Black as Cam A and filed this card under it." in txt and pg.locator("button[data-a=undoauto]").count() == 1)
        if w == 1280:
            pg.locator("button[data-a=undoauto]").click(); pg.wait_for_timeout(500)
            ok("Undo posts to /api/job/903/undo-auto-camera", any(p_.endswith("/api/job/903/undo-auto-camera") for p_ in posts), str(posts))
            posts.clear()
            btn.click(); pg.wait_for_timeout(600)
            ok("clicking it posts to /api/job/901/resolve-detected", len(posts) == 1 and posts[0].endswith("/api/job/901/resolve-detected"), str(posts))
        pg.context.close()
finally:
    rig.close()
print("%d/%d" % (sum(T.values()), len(T)))
sys.exit(0 if all(T.values()) else 1)
