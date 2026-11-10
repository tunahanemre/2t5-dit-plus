"""Headless page check for the object finder UI (wave 4): ONE Playwright Chromium, temp profile, closed at the end; not collected by pytest.
The REAL server runs on a private data folder (sandbox port 2731); the clip library is mocked on the page (tests/clips2_mock.py) and so are the object finder's LIVE routes
(state, clips, clip, start, setup, stop, analyze, search, boxes) so every state can be shown without a model; Settings -> Objects and the estimate use the REAL server.
Checks: T14 (objects row on every card, equal card heights, chips, "no objects found", Find in the picture -> object: filter, hours editor rows of one height with no jump),
T17b (card progress bar with role=progressbar, card Stop, Re-analyze asks in the page first), T19b (Details: "Other settings for this run only" opens with the clip's effective
settings and sends the changed ones for that run only), T20b (the estimate line follows a setting within 1 s), the one click (Find objects -> setting up -> the consent button ->
Analyzing · 12% · ~3 h left with Pause and Stop), no native dialog, no console error, 390 px without horizontal scroll, the player's Objects boxes.
usage: DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1 DIT_VENV_PY=<server python> python3 tests/ui_locate.py [SHOT_DIR]"""
import json, os, sys, time, urllib.parse
os.environ.setdefault("CLIPS2_PORT", "2731")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clips2_rig import Rig, PORT

SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
if SHOTS:
    os.makedirs(SHOTS, exist_ok=True)
R = {"pass": 0, "fail": []}


def ck(name, cond, info=""):
    if cond:
        R["pass"] += 1
    else:
        R["fail"].append("%s %s" % (name, info))
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else " " + str(info)[:300]))


def shot(pg, name):
    if SHOTS:
        pg.screenshot(path=os.path.join(SHOTS, name + ".png"))


class LocMock:
    """The object finder's live routes, driven by the test."""
    def __init__(self):
        self.calls = []
        self.st = {"state": "idle", "text": "Idle", "on": False, "paused": False, "backlog_clips": 0, "setup": {"running": False, "need": None, "line": ""}, "progress": {"pct": None, "eta_s": 0, "label": None}, "s_label": "4.5 s per prompt"}
        self.sum = {}

    def summary(self, cid, i):
        if cid in self.sum:
            return self.sum[cid]
        if i == 0:
            return {"state": "complete", "pct": 100, "labels": [{"label": "car", "frames": 7, "of_frames": 9}, {"label": "person", "frames": 5, "of_frames": 9}, {"label": "steering wheel", "frames": 3, "of_frames": 9}, {"label": "road", "frames": 2, "of_frames": 9}, {"label": "color chart", "frames": 1, "of_frames": 9}], "frames_total": 9, "frames_done": 9, "queue": None}
        if i == 1:
            return {"state": "complete", "pct": 100, "labels": [], "frames_total": 9, "frames_done": 9, "queue": None}
        if i == 2:
            return {"state": "running", "pct": 40, "labels": [{"label": "door", "frames": 2, "of_frames": 4}], "frames_total": 30, "frames_done": 12, "queue": {"state": "running", "explicit": True}}
        return {"state": "none", "pct": None, "labels": [], "frames_total": None, "frames_done": None, "queue": None}

    def install(self, pg):
        def jr(route, body, status=200):
            route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

        def h(route):
            req = route.request; u = urllib.parse.urlparse(req.url); path = u.path[len("/api/locate"):]; qs = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            body = json.loads(req.post_data or "{}") if req.method == "POST" else None
            if path in ("/settings", "/settings/default", "/estimate", "/doctor", "/schedule", "/log", "/run", "/report/refresh", "/index"):
                return route.continue_()                                       # the REAL server
            self.calls.append((req.method, path, body if body is not None else qs))
            if path == "/state":
                return jr(route, self.st)
            if path == "/clips":
                ids = [x for x in qs.get("ids", "").split(",") if x]
                return jr(route, {"clips": {cid: self.summary(cid, i % 6) for i, cid in enumerate(ids)}})
            if path == "/clip":
                return jr(route, {"clip": qs.get("id"), "summary": self.summary(qs.get("id"), 0), "effective": {"labels": "standard", "groups": [], "phrases": [], "every_s": 2.0, "dedupe": True},
                                  "runs": [{"run_id": "r1", "ts": "2026-11-10 21:00", "slot": 0, "engine": "e", "quick": False, "explicit": 0, "state": "complete", "shown": True, "pct": 100, "errors": 0, "settings": "Full labels · every 1 s · near-duplicate skip on"}],
                                  "verified_copy": True, "wording": "AI-estimated, not verified. Not found is not proof of absence."})
            if path == "/start":
                self.st = dict(self.st, on=True, setup={"running": True, "need": None, "line": "Looking for the object model and its Python on this Mac...", "pct": None})
                return jr(route, {"ok": True, "queued": 0, "setup": self.st["setup"], "state": self.st})
            if path == "/setup":
                self.st = dict(self.st, setup={"running": True, "need": None, "line": "Downloading the model: 12% (0.9 of 7.3 GB)", "pct": 12.0})
                return jr(route, {"ok": True, "queued": 0, "setup": self.st["setup"], "state": self.st})
            if path in ("/stop", "/pause", "/resume", "/fix"):
                return jr(route, {"ok": True, "state": self.st})
            if path == "/analyze":
                if body and body.get("dry_run"):
                    return jr(route, {"dry_run": True, "clips": 1, "seconds": 420, "opts": {}, "quick": False})
                return jr(route, {"ok": True, "runs": ["r2"], "note": None})
            if path == "/search":
                q = qs.get("q", "")
                if "car" in q:
                    return jr(route, {"labels": ["car"], "note": "red is not indexed: only what is in the picture is" if "red" in q else None, "clips": [], "total": 1})
                return jr(route, {"error": "nothing in the index is called \"%s\". The finder knows labels like car, person, door, tree" % q}, 404)
            if path == "/boxes":
                return jr(route, {"frames": [{"t_ms": 0, "boxes": [["car", 100, 200, 500, 700]]}, {"t_ms": 1000, "boxes": [["person", 600, 100, 900, 900]]}], "span_ms": 1000, "coverage_pct": 100, "note": None})
            return jr(route, {"error": "x"}, 404)
        pg.route("**/api/locate/**", h)


def heights(pg, sel):
    return pg.evaluate("(s) => [...document.querySelectorAll(s)].map((e) => Math.round(e.getBoundingClientRect().height))", sel)


CUR_PG = [None]


def until(fn, t=4.0):
    """wait for a page condition (polls every 100 ms); -> its last value"""
    t0, v = time.time(), None
    while time.time() - t0 < t:
        try:
            v = fn()
        except Exception:
            v = None
        if v:
            return v
        if CUR_PG[0] is not None:
            CUR_PG[0].wait_for_timeout(100)
        else:
            time.sleep(0.1)
    return v


def main():
    r = Rig(); m = LocMock(); out = {"ok": False, "browser_instances": 1}
    try:
        r.browser()
        pg = r.page(1440, 900, "dark"); CUR_PG[0] = pg; m.install(pg)
        r.open_clips(pg); pg.wait_for_selector(".cc", timeout=10000); time.sleep(0.8)
        pg.evaluate("DITLocate.refresh()"); time.sleep(1.5)
        # ---- T14 the objects row on every card, one card height
        ck("every grid card has an objects row", pg.locator(".cc.vid .cc-ob").count() == pg.locator(".cc.vid").count() and pg.locator(".cc.vid").count() > 0, (pg.locator(".cc.vid .cc-ob").count(), pg.locator(".cc.vid").count()))
        hs = set(heights(pg, ".lib-grid .cc.vid")) | set(heights(pg, ".lib-grid > .cc.snd"))
        ck("all cards are the same height", len(hs) == 1, hs)
        ck("the objects row is 26 px", set(heights(pg, ".cc.vid .cc-ob")) == {26}, set(heights(pg, ".cc.vid .cc-ob")))
        ck("chips show the top labels and +n", pg.locator(".cc.vid >> nth=0 >> .loc-chip").count() == 3 and pg.locator(".cc.vid >> nth=0 >> .loc-plus").inner_text() == "+2")
        ck("an analyzed clip without boxes says 'no objects found'", "no objects found" in pg.locator(".cc.vid >> nth=1 >> .cc-ob").inner_text())
        ck("an un-analyzed clip offers Find objects on the card", pg.locator(".cc.vid >> nth=3 >> .cc-ob .loc-b").inner_text() == "Find objects")
        # ---- T17b the running card: progress bar, Stop, then Re-analyze asks first
        run = pg.locator(".cc.vid >> nth=2 >> .cc-ob")
        ck("a running card has a progress bar (role=progressbar)", run.locator("[role=progressbar]").count() == 1 and run.locator("[role=progressbar]").get_attribute("aria-valuenow") == "40")
        box0 = pg.locator(".cc.vid >> nth=3").bounding_box()
        shot(pg, "clips-objects-rows")
        run.locator("text=Stop").click(); time.sleep(0.5)
        stop = [c for c in m.calls if c[1] == "/stop"]
        ck("card Stop sends this clip only", stop and stop[-1][2].get("clips") and len(stop[-1][2]["clips"]) == 1, stop[-1:] if stop else m.calls[-3:])
        pg.locator(".cc.vid >> nth=0 >> .cc-ob .loc-b").click(); time.sleep(0.3)
        ck("Re-analyze asks in the page first (no native dialog)", pg.locator("#undo:not([hidden]) [data-ask]").count() == 1 and not [c for c in m.calls if c[1] == "/analyze"])
        pg.locator("#undo [data-ask]").click(); time.sleep(0.5)
        an = [c for c in m.calls if c[1] == "/analyze"]
        ck("confirming sends a Re-analyze of that clip", an and an[-1][2].get("reanalyze") is True, an[-1:])
        box1 = pg.locator(".cc.vid >> nth=3").bounding_box()
        ck("nothing moved while the rows changed", abs(box0["y"] - box1["y"]) < 1 and abs(box0["height"] - box1["height"]) < 1, (box0, box1))
        # ---- Find in the picture -> the object filter
        libq = []
        pg.on("request", lambda q: "/api/library" in q.url and libq.append(urllib.parse.unquote(q.url)))
        pg.fill("#lfind", "red car")
        ck("Find in the picture turns words into object: tokens", until(lambda: any("object:car" in u for u in libq)), libq[-2:])
        ck("it says what is not indexed", until(lambda: "not indexed" in pg.locator("#lmsg").inner_text()), pg.locator("#lmsg").inner_text())
        pg.fill("#lfind", ""); time.sleep(1.0)
        # ---- the one click: setting up in place, the consent button, then Analyzing with Pause and Stop
        go = pg.locator(".loc-bar-go")
        ck("the toolbar has ONE Find objects control", go.count() == 1 and go.locator(".loc-main").inner_text() == "Find objects")
        gb0 = go.bounding_box()
        go.locator(".loc-main").click()
        ck("one click starts (no dialog): it is setting up in place", until(lambda: "Setting up" in go.locator(".loc-main").inner_text() and "Looking for the object model" in go.locator(".loc-lbl").inner_text()) and not pg.locator(".dlg-bg").count())
        m.st = dict(m.st, setup={"running": False, "line": "", "need": {"kind": "model", "line": "The object model is not on this Mac. It is a separate download of about 7.3 GB from the model's public page (research and non-commercial licence). Pressing Download is your agreement to that licence.", "button": "Download the model", "consent": True}})
        pg.evaluate("DITLocate.refresh()")
        ck("a step that needs the person is ONE button with plain words", until(lambda: go.locator(".loc-main").inner_text() == "Download the model" and "not on this Mac" in go.locator(".loc-lbl").inner_text()), go.inner_text())
        go.locator(".loc-main").click(); time.sleep(0.6)
        su = [c for c in m.calls if c[1] == "/setup"]
        ck("the button sends the consent", su and su[-1][2].get("consent") is True, su[-1:])
        ck("the download shows its progress in place", until(lambda: "12%" in go.locator(".loc-lbl").inner_text() and go.locator("[role=progressbar]").count() == 1))
        m.st = dict(m.st, setup={"running": False, "need": None, "line": ""}, state="running", text="Analyzing C0184.MP4", backlog_clips=12, progress={"pct": 12.0, "eta_s": 10800, "label": "Analyzing · 12% · ~3.0 h left"})
        pg.evaluate("DITLocate.refresh()")
        ck("while it works: 'Analyzing · 12% · ~3.0 h left' with Pause and Stop", until(lambda: "Analyzing · 12%" in go.locator(".loc-lbl").inner_text() and go.locator(".loc-main").inner_text() == "Pause" and go.locator("text=Stop").count() == 1), go.inner_text())
        gb1 = go.bounding_box()
        ck("the control kept its size through every state", abs(gb0["width"] - gb1["width"]) < 1 and abs(gb0["y"] - gb1["y"]) < 1, (gb0, gb1))
        m.st = dict(m.st, state="waiting", text="Waiting: outside the set hours")
        pg.evaluate("DITLocate.refresh()")
        ck("a wait names its reason and offers 'Run now anyway'", until(lambda: go.locator(".loc-main").inner_text() == "Run now anyway" and "outside the set hours" in go.locator(".loc-lbl").inner_text()), go.inner_text())
        shot(pg, "clips-toolbar-waiting")
        # ---- the selection: Find objects in the ticked clips
        pg.locator(".cc.vid >> nth=3 >> .cc-sel input").check(); pg.locator(".cc.vid >> nth=4 >> .cc-sel input").check(); time.sleep(0.3)
        n0 = len([c for c in m.calls if c[1] == "/start"])
        pg.locator("#selbar [data-loc=selfind]").click(); time.sleep(0.5)
        st = [c for c in m.calls if c[1] == "/start"]
        ck("the selection bar starts the ticked clips", len(st) == n0 + 1 and len(st[-1][2].get("clips", [])) == 2, st[-1:])
        pg.click("#selbar >> text=Clear"); time.sleep(0.3)
        # ---- T19b Details: other settings for this run only
        m.st = dict(m.st, state="idle", text="Idle", backlog_clips=0)
        pg.locator(".cc.vid >> nth=0 >> text=Details").click(); pg.wait_for_selector("#loc-dk .loc-run1", timeout=8000)
        pg.locator("#loc-dk .loc-run1 > summary").click(); time.sleep(0.6)
        ck("the run menu opens with the clip's effective settings", pg.locator("#loc-dk input[name=loc-r1l][value=standard]").is_checked() and pg.locator("#loc-dk input[name=loc-r1e][value='2']").is_checked())
        ck("it shows the work for that run first", "About" in pg.locator("[data-loc-r1est]").inner_text(), pg.locator("[data-loc-r1est]").inner_text())
        pg.locator("#loc-dk input[name=loc-r1l][value=basic]").check(); time.sleep(0.2)
        pg.locator("#loc-dk [data-loc-r1go]").click(); time.sleep(0.6)
        an = [c for c in m.calls if c[1] == "/analyze" and not c[2].get("dry_run")]
        ck("the changed settings go with that run only", an and an[-1][2].get("labels") == "basic" and an[-1][2].get("every_s") == 2, an[-1:])
        shot(pg, "details-objects")
        pg.keyboard.press("Escape"); time.sleep(0.4)
        # ---- Player: Objects box overlay on demand
        pg.evaluate("""() => {
          const host = document.createElement('div');
          host.id = 'test-pl';
          host.innerHTML = '<div class="pl-tools"></div><div id="pl-frame" style="position:relative;width:320px;height:180px"></div>';
          document.body.appendChild(host);
          window.DITPlayer = Object.assign({}, window.DITPlayer || {}, { state: () => ({ frame: 0, fps: 25 }) });
          DITLocate.player({ c: DITSlate.L.clips[0], root: host });
        }""")
        pg.click("#test-pl [data-loc=boxes]")
        ck("player Objects button shows boxes on demand", until(lambda: pg.locator("#test-pl .loc-box").count() == 1 and "car" in pg.locator("#test-pl .loc-box").inner_text() and "not tracked" in pg.locator("#test-pl .loc-ovn").inner_text()))
        pg.click("#test-pl [data-loc=boxes]"); pg.wait_for_timeout(150)
        ck("player Objects button hides boxes when pressed again", pg.evaluate("document.querySelector('#test-pl .loc-ov').hidden === true"))
        pg.evaluate("document.getElementById('test-pl').remove()")
        # ---- Settings -> Objects (REAL server): the estimate follows a change within 1 s; the hours editor rows keep one height
        pg.evaluate("show('objects')"); pg.wait_for_selector("#loc-est", timeout=10000); time.sleep(1.5)
        e0 = pg.locator("#loc-est").inner_text()
        t0 = time.time(); pg.locator("label.loc-opt:has(input[name=loc-lab][value=basic])").click()
        changed = False
        while time.time() - t0 < 1.0:
            if pg.locator("#loc-est").inner_text() != e0:
                changed = True; break
            pg.wait_for_timeout(50)
        ck("T20b the estimate line updates within 1 s of a change", changed and "h of work per hour of footage" in pg.locator("#loc-est").inner_text(), (e0, pg.locator("#loc-est").inner_text(), round(time.time() - t0, 2)))
        time.sleep(0.8)
        sv = r.get("/api/locate/settings")
        ck("the change was saved as this Mac's default", sv and sv["mac"]["labels"] == "basic", sv and sv.get("mac"))
        pg.locator("label.loc-opt:has(input[name=loc-lab][value=custom])").click()
        pg.locator("[data-loc-g=A]").check()
        ck("Custom mode shows prompt count per frame", until(lambda: "prompt" in pg.locator("#loc-pcount").inner_text()), pg.locator("#loc-pcount").inner_text())
        pg.locator("label.loc-opt:has(input[name=loc-sch][value=hours])").click(); time.sleep(0.6)
        rows0 = heights(pg, "#loc-hrows .loc-hr"); top0 = pg.locator("#loc-hrows .loc-hr >> nth=0").bounding_box()["y"]
        pg.click("#loc-hadd"); time.sleep(0.6)
        rows1 = heights(pg, "#loc-hrows .loc-hr"); top1 = pg.locator("#loc-hrows .loc-hr >> nth=0").bounding_box()["y"]
        ck("T14 Add hours adds a row of the same height and nothing above moves", len(rows1) == len(rows0) + 1 and len(set(rows1)) == 1 and abs(top0 - top1) < 1, (rows0, rows1, top0, top1))
        ck("Add hours puts the focus on the new row's From", pg.evaluate("document.activeElement && document.activeElement.dataset.h") == "from")
        time.sleep(0.6)
        sch = r.get("/api/locate/settings")["schedule"]
        ck("the hours were saved", sch["mode"] == "hours" and len(sch["hours"]) == 2, sch)
        pg.locator("#loc-hrows .loc-hr >> nth=1 >> [data-hrm]").click(); time.sleep(0.6)
        ck("Take out removes the row and saves", len(heights(pg, "#loc-hrows .loc-hr")) == 1 and len(r.get("/api/locate/settings")["schedule"]["hours"]) == 1)
        pg.fill("#loc-hrows .loc-hr >> nth=0 >> [data-h=to]", "03:00"); pg.locator("#loc-hrows .loc-hr >> nth=0 >> [data-h=to]").dispatch_event("change"); time.sleep(0.6)
        ck("a refused range says which row and how to fix it (in the page)", "same time" in pg.locator("#loc-htick").inner_text(), pg.locator("#loc-htick").inner_text())
        pg.click("#loc-rref")
        ck("Refresh reports with objects runs in the page with status", until(lambda: any(s in pg.locator("#loc-rreftick").inner_text() for s in ("Refreshed", "Reports already hold", "No project yet"))), pg.locator("#loc-rreftick").inner_text())
        shot(pg, "settings-objects")
        pg.evaluate("location.hash = '#library?q=object%3Acar'")
        ck("report deep link #library?q=object:car opens Clips filtered to the object", until(lambda: pg.locator("#main #lq").count() == 1 and pg.locator("#main #lq").input_value() == "object:car"))
        CUR_PG[0] = None; pg.context.close()
        # ---- phone width: no horizontal scroll on the Clips page and Settings -> Objects
        pg = r.page(390, 844, "dark"); CUR_PG[0] = pg; m.install(pg)
        r.open_clips(pg); pg.wait_for_selector(".cc", timeout=10000); time.sleep(1.0)
        ck("390 px Clips: no horizontal scroll", pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), pg.evaluate("[document.documentElement.scrollWidth, innerWidth]"))
        pg.evaluate("show('objects')"); pg.wait_for_selector("#loc-est", timeout=10000); time.sleep(1.0)
        ck("390 px Settings -> Objects: no horizontal scroll", pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), pg.evaluate("[document.documentElement.scrollWidth, innerWidth]"))
        shot(pg, "settings-objects-phone")
        pg.context.close()
        errs = [e for e in r.errs if "Failed to load resource" not in e]          # a refusal the test asks for on purpose (the hours row) is a 400 the browser logs
        ck("no console error in the whole run", not errs, str(errs[:5]))
        ck("no native dialog in the whole run", not r.dialogs, str(r.dialogs))
        out["ok"] = not R["fail"]
    finally:
        r.close()
    out.update(passed=R["pass"], failed=len(R["fail"]), fails=R["fail"])
    print(json.dumps(out, indent=1))
    sys.exit(0 if out["ok"] else 1)


if __name__ == "__main__":
    main()
