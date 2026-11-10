"""Shared bits of the INSTANT checks (tests/instant_measure.py = the before/after table, tests/ui_instant.py = the pass/fail gate). Not collected by pytest.
ONE real server on private data (the card-safety seed) + ONE headless Chromium page (temp profile), closed at the end.

What "click -> paint" means here: a click is fired inside the page, a MutationObserver watches for the first DOM state that satisfies a predicate, then two
animation frames are awaited (the second one runs after the frame that contains the change was painted). The number is performance.now() at that second frame
minus performance.now() at the click. It is measured on a LOADED machine: CDP CPU throttle (default 4x) and a network delay (default 60 ms per request, the
server on the loaded Mac answers late). env INSTANT_CPU / INSTANT_NET_MS change it; INSTANT_CPU=1 INSTANT_NET_MS=0 is the idle machine.

The scenarios that need cards the seed does not have (an unassigned drive, a waiting card, a running copy) use a small stateful FAKE of /api/state and of the action
routes on the page (page.route); everything else talks to the real server."""
import hashlib, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui2_rig import Rig

CPU = float(os.environ.get("INSTANT_CPU", "4"))
NET_MS = int(os.environ.get("INSTANT_NET_MS", "60"))

MEASURE_JS = """
window.__lt = [];
try { new PerformanceObserver((l) => { for (const e of l.getEntries()) window.__lt.push([Math.round(e.startTime), Math.round(e.duration)]); }).observe({ entryTypes: ['longtask'] }); } catch (e) {}
/* trigger() fires the click; pred() says the result is on screen (checked on every DOM change and every frame); the answer is the time of the frame AFTER the one that satisfied it.
   pred2 (optional) is the "page whole" condition, timed the same way: ms = first paint, ms2 = whole. */
window.__measure = (trigger, pred, timeout, pred2) => new Promise((res) => {
  let t0 = 0, r1 = null, r2 = null, over = false;
  const paint = (cb) => requestAnimationFrame(() => requestAnimationFrame(() => cb(performance.now() - t0)));
  const finish = () => { if (over) return; over = true; mo.disconnect(); clearInterval(iv); res({ ms: r1 == null ? performance.now() - t0 : r1, ms2: r2, ok: r1 != null && (!pred2 || r2 != null) }); };
  const check = () => {
    if (over) return;
    if (r1 == null && !window.__p1 && pred()) { window.__p1 = true; paint((d) => { r1 = d; if (!pred2) finish(); }); }
    if (pred2 && window.__p1 && r2 == null && !window.__p2 && pred2()) { window.__p2 = true; paint((d) => { r2 = d; finish(); }); }
  };
  window.__p1 = false; window.__p2 = false;
  const mo = new MutationObserver(check);
  mo.observe(document.documentElement, { subtree: true, childList: true, attributes: true, characterData: true });
  const iv = setInterval(check, 16);
  t0 = performance.now(); try { trigger(); } catch (e) { over = true; mo.disconnect(); clearInterval(iv); return res({ ms: -1, ms2: null, ok: false, err: String(e) }); }
  check();
  setTimeout(finish, timeout || 8000);
});
window.__hookMain = () => {
  const m = document.getElementById('main'); if (!m || m.__hooked) return; const d = Object.getOwnPropertyDescriptor(Element.prototype, 'innerHTML');
  Object.defineProperty(m, 'innerHTML', { configurable: true, get() { return d.get.call(this); }, set(v) { d.set.call(this, v); if (!/class="skel"/.test(String(v).slice(0, 160))) window.__w = { v: document.body.dataset.view, t: performance.now() }; } });
  m.__hooked = true;
};
window.__idle = (ms) => new Promise((res) => {
  let nodes = 0, recs = 0; const lt0 = window.__lt.length;
  const mo = new MutationObserver((l) => { recs += l.length; for (const r of l) nodes += r.addedNodes.length + r.removedNodes.length; });
  mo.observe(document.documentElement, { subtree: true, childList: true, attributes: true, characterData: true });
  const r0 = window.__reqs || 0;
  setTimeout(() => { mo.disconnect(); res({ records: recs, nodes, long: window.__lt.slice(lt0), reqs: (window.__reqs || 0) - r0 }); }, ms);
});
(() => { const f = window.fetch; window.__reqs = 0; window.fetch = function () { window.__reqs++; return f.apply(this, arguments); }; })();
"""


def free_port():
    import socket
    with socket.socket() as k:
        k.bind(("127.0.0.1", 0))
        return k.getsockname()[1]


def clip(i, project_id=1):
    cams = ["Cam A", "Cam B", "Cam C"]
    return {"job_id": 6 + i // 40, "rel": "PRIVATE/M4ROOT/CLIP/C%04d.MP4" % i, "name": None, "parts": 1, "take": None, "camera": cams[i % 3], "lens": None, "operator": None, "roll": None,
            "day": None, "codec": "XAVC", "res": "3840x2160", "fps": 25, "fps_flag": None, "fps_expected": None, "duration": 12.0 + i % 7, "tc": "10:%02d:00:00" % (i % 60),
            "checksum": "h%d" % i, "size": 1000000000 + i, "thumb": False, "copies": {"A": "verified", "B": "verified"}, "rels": ["PRIVATE/M4ROOT/CLIP/C%04d.MP4" % i], "user": {},
            "slate": None, "suggestion": None, "card": "A0%d" % (1 + i % 3), "project_id": project_id, "take_flags": [], "take_members": None, "sidecars": None, "thumb_last": None,
            "detected": None, "has_audio": False, "pixel_aspect": None, "squeeze": None, "kind": "video",
            "link": {"state": "unmatched", "locked": False, "links": [], "pending": False, "waiting": None, "cands": []}, "sound": None, "slate_read": None, "circled": False,
            "recorder_circled": False, "clip_id": "%d~PRIVATE%%2FM4ROOT%%2FCLIP%%2FC%04d.MP4" % (6 + i // 40, i), "proxy_state": None, "note": None}


def mock_library(pg, n=200):
    """GET /api/library* answers n clips (the real shape, copied from the real route), honoring q and limit."""
    clips = [clip(i) for i in range(n)]

    def h(route):
        u = route.request.url
        from urllib.parse import urlparse, parse_qs
        q = {k: v[0] for k, v in parse_qs(urlparse(u).query).items()}
        rows = clips
        if q.get("q"):
            rows = [c for c in rows if q["q"].lower() in (c["rel"] + " " + (c["camera"] or "")).lower()]
        lim = int(q.get("limit") or 500)
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"clips": rows[:lim], "total": len(rows), "offset": 0, "limit": lim, "truncated": len(rows) > lim}))
    pg.route("**/api/library?*", h)
    pg.route("**/api/library", h)
    return clips


class Fake:
    """A stateful fake of the parts of the server the unseeded scenarios need. state() overlays cards + settings on the REAL /api/state answer."""
    def __init__(self, pg, latency_ms=None):
        self.pg = pg
        self.lat = NET_MS if latency_ms is None else latency_ms
        self.cards = []          # extra cards (dicts)
        self.settings = {}
        self.posts = []
        self.refuse = set()      # POST paths the fake refuses (409)
        self.want_state = True   # mirror of the server: attach _state to a POST answer when the page asks for it (header X-DIT-Want-State)
        pg.route("**/api/state/stream*", lambda r: r.abort())       # the fake owns the state: the page falls back to polling
        pg.evaluate("() => { if (window.DITInstant) DITInstant.stop(); }")      # a stream opened before the fake would keep pushing the real state
        pg.route("**/api/state", self._state)
        pg.route("**/api/drive/assign", self._post)
        pg.route("**/api/job/*/pause", self._post)
        pg.route("**/api/job/*/retry", self._post)
        pg.route("**/api/drives/*/start", self._post)
        pg.route("**/api/settings", self._post)
        pg.route("**/api/project/active", self._post)

    def _overlay(self, base):
        st = dict(base)
        st["cards"] = list(base.get("cards") or []) + [dict(c) for c in self.cards]
        st["settings"] = dict(base.get("settings") or {}, **self.settings)
        return st

    def _base(self, route, url=None):
        r = self.pg.context.request.get(url or route.request.url)        # the real server, asked directly (not through the page's routes)
        try:
            return r.json()
        except Exception:
            return {}

    def _state(self, route):
        self.pg.wait_for_timeout(self.lat)
        body = json.dumps(self._overlay(self._base(route)), default=str, sort_keys=True)
        tag = '"f%s"' % hashlib.md5(body.encode()).hexdigest()[:12]
        if route.request.headers.get("if-none-match") == tag:
            return route.fulfill(status=304, headers={"ETag": tag}, body="")
        route.fulfill(status=200, content_type="application/json", headers={"ETag": tag}, body=body)

    def _post(self, route):
        req = route.request
        try:
            body = json.loads(req.post_data or "{}")
        except Exception:
            body = {}
        path = req.url.split("/api", 1)[1]
        self.posts.append((path, body))
        self.pg.wait_for_timeout(self.lat)
        if path in self.refuse:
            return route.fulfill(status=409, content_type="application/json", body=json.dumps({"error": "refused for the test"}))
        out = self.apply(path, body) or {"ok": True}
        if self.want_state and req.headers.get("x-dit-want-state"):
            out = dict(out, _state=self._overlay(self._base(route, req.url.split("/api", 1)[0] + "/api/state")))
        route.fulfill(status=200, content_type="application/json", body=json.dumps(out, default=str))

    def apply(self, path, body):
        if path == "/drive/assign":
            for c in self.cards:
                if c.get("type") == "drive" and c.get("drive_id") == body["drive_id"]:
                    c["role"] = body["role"]; c["state"] = "Assigned"
            for c in self.cards:
                if c.get("type") == "card":
                    c["backup_ready"] = True
                    ch = [d for d in c.get("backup_choices", []) if d["drive_id"] != body["drive_id"]]
                    c["backup_choices"] = ch
            return {"ok": True}
        if path.endswith("/pause"):
            for c in self.cards:
                if c.get("job_id") == int(path.split("/")[2]):
                    c["state"] = "paused"; c["label"] = "Paused"; c.pop("progress", None)
            return {"ok": True}
        if path.endswith("/retry"):
            for c in self.cards:
                if c.get("job_id") == int(path.split("/")[2]):
                    c["state"] = "running"; c["label"] = "Copying"; c["progress"] = {"frac": .3, "phase": "Copying", "speed": 2e8, "eta": 30, "files_done": 3, "files_total": 10}
            return {"ok": True}
        if path == "/settings":
            self.settings.update(body)
            return {"ok": True}
        if path.endswith("/start"):
            for c in self.cards:
                if c.get("type") == "card" and c.get("awaiting_copy"):
                    c["awaiting_copy"] = False; c["state"] = "running"; c["label"] = "Copying"; c["job_id"] = 901
                    c["progress"] = {"frac": .02, "phase": "Copying", "speed": 2e8, "eta": 90, "files_done": 0, "files_total": 10}
            return {"ok": True}
        return {"ok": True}


def drive_card(i, role=None):
    return {"type": "drive", "key": "drv%d" % i, "drive_id": 100 + i, "name": "BACKUP-%d" % i, "state": "Assigned" if role else "Unassigned", "role": role, "attached": True, "mount": "/Volumes/BK%d" % i,
            "capacity": 4e12, "free": 3e12, "days_left": 9, "target_allowed": True}


def waiting_card(i=1):
    return {"type": "card", "key": "wc%d" % i, "name": "NEWCARD%d" % i, "state": "waiting", "label": "Waiting for a backup drive", "awaiting_copy": True, "drive_key": "dk%d" % i, "mount": "/Volumes/NC%d" % i,
            "capacity": 256e9, "family": "Sony XAVC", "copied": False, "backup_ready": False, "other_known": 1, "copies": [],
            "backup_choices": [{"drive_id": 101, "name": "BACKUP-1", "plugged_in": True, "free": 3e12}, {"drive_id": 102, "name": "BACKUP-2", "plugged_in": True, "free": 2e12}]}


def running_card(i=1):
    return {"type": "card", "key": "rc%d" % i, "job_id": 800 + i, "name": "RUNCARD%d" % i, "camera": "Cam A", "card_label": "A0%d" % i, "state": "running", "label": "Copying", "copied": True, "files": 10, "bytes": 1e10,
            "copies": [], "progress": {"frac": .4, "phase": "Copying", "speed": 2e8, "eta": 40, "files_done": 4, "files_total": 10}, "identity": "resolved", "evidence": [], "decision": {"reason": "test"}, "family": "Sony XAVC"}


class Env:
    """A real server + one page, loaded-machine emulation on."""
    def __init__(self, width=1440, height=900, mock_lib=True):
        self.port = int(os.environ.get("UI_PORT") or free_port())
        self.rig = Rig(self.port)
        for n in ("2026-11-ACME-SPOT", "2026-11-BETA-FILM", "2026-10-GAMMA-DOC", "2026-10-DELTA-CLIP"):
            try:
                self.rig.call("POST", "/project", {"name": n, "client": n.split("-")[2], "daily_gb": 200})
            except Exception as e:
                print("  project seed", n, e)
        self.pg = self.rig.page(width, height, "dark", mock=self._mock if mock_lib else None)
        self.hook_views()
        self.cdp = self.pg.context.new_cdp_session(self.pg)
        self.cdp.send("Network.enable")
        self.load(True)

    def _mock(self, pg):
        pg.add_init_script(MEASURE_JS)
        self.clips = mock_library(pg, 200)
        pg.route("**/api/node/macs", lambda r: r.fulfill(status=200, content_type="application/json", body='{"macs": []}'))

    def hook_views(self):
        """window.__done = {v, t}: the page function of view v has finished (its content is whole). The tab-switch predicate waits for this, not for 'something changed' (a page that
        repaints by itself, like the calculator, would otherwise count as painted)."""
        self.pg.evaluate("() => { window.__hookMain(); }")
        self.pg.evaluate("""() => { window.__done = null; window.__w = null;
          Object.keys(VIEWS).forEach((k) => { const f = VIEWS[k]; if (f.__hooked) return; const g = async function () { try { return await f.apply(this, arguments); } finally { window.__done = { v: k, t: performance.now() }; } }; g.__hooked = true; VIEWS[k] = g; }); }""")

    def load(self, on):
        """on = the loaded machine (CPU throttle + network delay); off = the idle machine."""
        self.cdp.send("Emulation.setCPUThrottlingRate", {"rate": CPU if on else 1})
        self.cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": NET_MS if on else 0, "downloadThroughput": -1, "uploadThroughput": -1})

    def measure(self, trigger_js, pred_js, timeout=8000, whole_js=None):
        """trigger_js / pred_js / whole_js are JS function bodies (strings): the trigger fires the click, the predicate says the change is on screen, whole_js (optional) says the page is whole."""
        return self.pg.evaluate("([t, p, to, w]) => window.__measure(new Function(t), new Function('return (' + p + ')'), to, w ? new Function('return (' + w + ')') : null)", [trigger_js, pred_js, timeout, whole_js])

    def median(self, n, fn):
        """Run a measuring step n times and keep the middle result (this Mac is busy: one sample is noise)."""
        rs = [fn() for _ in range(n)]
        rs.sort(key=lambda r: r["ms"])
        m = dict(rs[len(rs) // 2]); m["all"] = [round(r["ms"]) for r in rs]
        w = sorted([r["ms2"] for r in rs if r.get("ms2") is not None])
        if w: m["ms2"] = w[len(w) // 2]
        m["ok"] = all(r["ok"] for r in rs)
        return m

    def idle(self, ms=6000):
        return self.pg.evaluate("(ms) => window.__idle(ms)", ms)

    def settle(self, ms=700):
        self.pg.wait_for_timeout(ms)

    def go(self, view, wait_ms=45000):
        """Open a page and wait until its view function has finished (the page is whole), then a short rest."""
        self.pg.evaluate("(v) => { window.__done = null; show(v); }", view)
        waited = 0
        while waited < wait_ms:
            if self.pg.evaluate("!!window.__done && window.__done.v === document.body.dataset.view"):
                break
            self.pg.wait_for_timeout(100); waited += 100
        self.settle(700)

    def close(self):
        try:
            self.rig.close()
        except Exception as e:
            print("close", e)


def browsers_running(root_pid):
    """Chromium processes that descend from this test process."""
    import subprocess
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True).stdout.splitlines()
    kids, by = {}, {}
    for ln in out:
        p = ln.split(None, 2)
        if len(p) < 3: continue
        by[int(p[0])] = p[2]; kids.setdefault(int(p[1]), []).append(int(p[0]))
    stack, seen, n = [root_pid], set(), 0
    while stack:
        x = stack.pop()
        for k in kids.get(x, []):
            if k in seen: continue
            seen.add(k); stack.append(k)
            if "Chromium" in by[k] and "--type=" not in by[k] and "chrome-headless-shell" not in by[k] or ("headless_shell" in by[k] and "--type=" not in by[k]) or ("chrome-headless-shell" in by[k] and "--type=" not in by[k]):
                n += 1
    return n
