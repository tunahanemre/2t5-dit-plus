"""Page-level mock of the SYNC+ service (/api/sp/*) and of the Go shell (window.__spShell), for tests/ui_syncplus.py and the screenshots. The wire shapes are the ones ui/sync-plus.js (table SPW) and
ui/lanes.js speak: when the service's docs/SYNCPLUS-API.md differs, change the page's table and this file together. Not collected by pytest. Sandbox only: no real media, no app, no PluralEyes."""
import copy, json, re, urllib.parse

CAM = "video"
SND = "sound"


def clip(key, name, kind, track, t, dur, state="matched", **kw):
    c = {"key": key, "name": name, "kind": kind, "track": track, "t": t, "t_own": kw.pop("t_own", t), "dur": dur, "state": state, "hand": False, "bound": None, "group": None, "pair": None, "no_dailies": True,
         "other_mac": False, "reason": None, "channels": [], "dailies_candidates": [], "is_dailies": False, "link": None, "tc": None}
    c.update(kw)
    return c


class Service:
    def __init__(self, empty=False):
        self.calls = []                    # every (method, path, body) the page made
        self.n = 10
        self.undo, self.redo = [], []
        self.media, self.mc = "raw", "auto"
        self.dailies_count = 0
        self.session = {"id": "s1", "name": "Session 1"}
        self.sessions = [{"id": "s1", "name": "Session 1", "clips": 0}]
        self.removed = {}
        self.batch_polls = 0
        self.exp_polls = 0
        self.exp_cancel = False
        self.deleted = {}
        self.tracks, self.clips, self.groups = [], [], []
        if not empty:
            self.fill()

    def fill(self):
        self.tracks = [{"id": "t1", "kind": CAM, "name": "A cam", "pos": 0}, {"id": "t2", "kind": CAM, "name": "B cam", "pos": 1}, {"id": "t3", "kind": SND, "name": "Rec 1", "pos": 0}]
        link = {"name": "R0001.wav", "method": "timecode + waveform", "offset_frames": 3}
        self.clips = [
            clip("A001C001", "A001C001", CAM, "t1", 0, 40, group="g1", pair="p1", link=link, tc="10:00:00:00", channels=[]),
            clip("A001C002", "A001C002", CAM, "t1", 60, 45, "locked", hand=True, pair="p1"),
            clip("A001C003", "A001C003", CAM, "t1", 130, 30, "candidates"),
            clip("B001C001", "B001C001", CAM, "t2", 2, 40, group="g1", pair="p1"),
            clip("B001C002", "B001C002", CAM, "t2", 62, 44, "drift", reason="drift 1.4 fr"),
            clip("B001C009", "B001C009", CAM, "t2", None, 20, "nomatch", reason="weak match (best 0.31, needs 0.50)", t_own=None),
            clip("R0001.wav", "R0001.wav", SND, "t3", 0, 100, pair="p1", channels=[{"ch": 1, "name": "Boom", "on": True}, {"ch": 2, "name": "Lav 1", "on": True}]),
            clip("R0002.wav", "R0002.wav", SND, "t3", 120, 60, "notsynced", t_own=120),
            clip("C0099", "C0099", CAM, None, None, 25, "notsynced", t_own=200),
        ]
        self.groups = [{"gid": "g1", "name": "Scene 4 take 2"}]
        self.sessions[0]["clips"] = len(self.clips)

    # ----- helpers
    def snap(self):
        return copy.deepcopy((self.tracks, self.clips, self.groups, self.media, self.mc))

    def restore(self, s):
        self.tracks, self.clips, self.groups, self.media, self.mc = copy.deepcopy(s)

    def push(self, label):
        self.undo.append((label, self.snap())); self.redo = []

    def payload(self):
        return {"session": self.session, "media_mode": self.media, "multicam": self.mc, "dailies_count": self.dailies_count, "time_base": 36000,
                "tracks": self.tracks, "clips": self.clips, "groups": self.groups,
                "undo": {"can_undo": bool(self.undo), "can_redo": bool(self.redo), "label": self.undo[-1][0] if self.undo else ""}}

    def c(self, k):
        return next((x for x in self.clips if x["key"] == k), None)

    def new_track(self, kind, name):
        self.n += 1
        t = {"id": "t%d" % self.n, "kind": kind, "name": name, "pos": len([x for x in self.tracks if x["kind"] == kind])}
        self.tracks.append(t)
        return t

    # ----- ops
    def op(self, b):
        o = b.get("op")
        if o in ("add",):
            self.push("Added " + b.get("name", "")); t = self.new_track(b["kind"], b.get("name") or ("Camera" if b["kind"] == CAM else "Sound")); return {"ok": True, "track": t["id"]}
        if o in ("remove", "hide"):
            t = next((x for x in self.tracks if x["id"] == b["track"]), None)
            if not t: return {"error": "No such track."}
            self.push("Removed track " + t["name"])
            self.deleted[t["id"]] = t; self.tracks = [x for x in self.tracks if x["id"] != t["id"]]
            for c in self.clips:
                if c["track"] == t["id"]: c["track"] = None; c["hand"] = False
            return {"ok": True}
        if o == "show":
            t = self.deleted.get(b["track"])
            if t: self.tracks.append(t)
            return {"ok": True}
        if o == "rename":
            t = next((x for x in self.tracks if x["id"] == b["track"]), None)
            self.push("Renamed " + t["name"]); t["name"] = b["name"]; return {"ok": True}
        if o == "assign":
            self.push("Moved clips")
            tid = b["track"]
            if tid in ("new-video", "new-sound"):
                tid = self.new_track(CAM if tid == "new-video" else SND, b.get("name") or "Track")["id"]
            for k in b["clips"]:
                c = self.c(k)
                if c: c["track"] = tid; c["hand"] = True
            return {"ok": True, "track": tid}
        if o == "release":
            self.push("Released")
            for k in b["clips"]:
                c = self.c(k)
                if c: c["hand"] = False
            return {"ok": True}
        if o == "bind":
            self.push("Bound")
            for k in b["clips"]:
                c = self.c(k)
                if c: c["bound"] = b["track"]
            return {"ok": True}
        if o == "unbind":
            for k in b["clips"]:
                c = self.c(k)
                if c: c["bound"] = None
            return {"ok": True}
        if o == "media": self.media = b["value"]; return {"ok": True}
        if o == "multicam": self.mc = b["value"]; return {"ok": True}
        if o == "group-rename":
            for g in self.groups:
                if g["gid"] == b["group"]: g["name"] = b["name"]
            return {"ok": True}
        if o == "nudge":
            c = self.c(b["clip"]); c["link"]["offset_frames"] += b["frames"]; return {"ok": True}
        if o in ("channel", "refresh", "sort", "group", "split", "group-release", "dailies"):
            return {"ok": True, "changed": 2}
        return {"error": "Unknown op " + str(o)}

    def undo_do(self, d):
        a, b = (self.undo, self.redo) if d == "undo" else (self.redo, self.undo)
        if not a: return {"error": "Nothing to undo."}
        label, s = a.pop(); b.append((label, self.snap())); self.restore(s); return {"ok": True}

    # ----- route handler
    def handler(self, route):
        req = route.request; u = urllib.parse.urlparse(req.url); path = u.path[len("/api/sp"):]; q = urllib.parse.parse_qs(u.query)
        body = json.loads(req.post_data or "{}") if req.method == "POST" else None
        self.calls.append((req.method, path, body))
        def ok(j, status=200): route.fulfill(status=status, content_type="application/json", body=json.dumps(j))
        if getattr(self, "not_set_up", False): return ok({"error": "not_set_up", "not_set_up": True}, 503)
        if path == "/sessions" and req.method == "GET": return ok({"sessions": self.sessions, "current": self.session["id"]})
        if path == "/sessions":
            self.sessions.append({"id": "s2", "name": body["name"], "clips": 0}); return ok({"id": "s2", "name": body["name"]})
        m = re.match(r"/sessions/([^/]+)/(\w+)$", path)
        if m:
            sid, what = m.groups()
            if what == "open":
                s = next((x for x in self.sessions if x["id"] == sid), None); self.session = {"id": sid, "name": s["name"]}
                if sid == "s2": self.tracks, self.clips, self.groups = [], [], []
            if what == "rename":
                for s in self.sessions:
                    if s["id"] == sid: s["name"] = body["name"]
                if self.session["id"] == sid: self.session["name"] = body["name"]
            if what == "remove":
                self.removed[sid] = [s for s in self.sessions if s["id"] == sid][0]; self.sessions = [s for s in self.sessions if s["id"] != sid]
                if self.session["id"] == sid and self.sessions: self.session = {"id": self.sessions[0]["id"], "name": self.sessions[0]["name"]}
            if what == "restore": self.sessions.insert(0, self.removed.pop(sid))
            return ok({"ok": True})
        if path == "/lanes": return ok(self.payload())
        if path == "/track": return ok(self.op(body))
        if path == "/undo": return ok(self.undo_do(body["dir"]))
        if path == "/add":
            self.batch_polls = 0; return ok({"batch": "b1"})
        if path == "/batch/b1/answer":
            self.answered = body["read"]; return ok({"ok": True})
        if path == "/batch/b1":
            if getattr(self, "ask", False) and not hasattr(self, "answered"): return ok({"state": "asking", "ask": "drive_mirror"})
            self.batch_polls += 1
            if self.batch_polls < 3: return ok({"state": "running", "done": 120 * self.batch_polls, "total": 340})
            return ok({"state": "done", "added_video": 12, "added_sound": 4, "skipped": [{"name": "notes.txt", "reason": "not a media file"}, {"name": "C0004.mov", "reason": "already in this session"}], "dailies_matched": 0})
        if path == "/export/preview":
            return ok({"warnings": [{"id": "dly", "text": "3 clips have no dailies: playing RAW."}, {"id": "drift", "text": "Drift over a frame was corrected as separate pieces of sound: B001C002. Delete the cuts to undo it."}], "names_stale": 2, "mixed_rates": True, "default_folder": "~/Movies/2T5 SYNC+/Exports/Session 1"})
        if path == "/export" and req.method == "POST":
            self.exp_polls = 0; self.exp_cancel = False
            if body.get("folder", "").startswith("/Volumes/SRC"): return ok({"error": "x", "code": "folder_is_source"}, 400)
            self.last_export = body; return ok({"id": "x1"})
        if path == "/export/x1":
            self.exp_polls += 1
            if self.exp_cancel: return ok({"state": "cancelled"})
            if self.exp_polls < 3: return ok({"state": "running", "pct": 40 * self.exp_polls, "step": "Writing"})
            return ok({"state": "done", "pct": 100, "files": [{"name": "Session 1 - Resolve.xml", "path": "/tmp/x/Session 1 - Resolve.xml"}, {"name": "Session 1 - names and angles.json", "path": "/tmp/x/n.json"}], "offsets": {"ok": True}})
        if path == "/export/x1/cancel": self.exp_cancel = True; return ok({"ok": True})
        if path == "/settings": return ok({"export_folder": ""})
        if path == "/data/remove": return ok({"removed": ["sessions", "cache"]})
        if path.startswith("/clip/") and path.endswith("/thumb"):
            route.fulfill(status=200, content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180"><rect width="320" height="180" fill="#334"/><circle cx="160" cy="90" r="40" fill="#68a"/></svg>'); return
        return ok({"error": "unmocked " + path}, 404)


SHELL_JS = """
window.__spCalls = [];
window.__spShell = {
  PickFiles: async (t) => { window.__spCalls.push(['PickFiles', t]); return ['/sandbox/a/C0001.mov', '/sandbox/a/R0001.wav']; },
  PickFolder: async (d) => { window.__spCalls.push(['PickFolder', d]); return '/sandbox/a'; },
  PickExportFolder: async (d) => { window.__spCalls.push(['PickExportFolder', d]); return '/sandbox/out'; },
  Reveal: (p) => { window.__spCalls.push(['Reveal', p]); },
  PlaceDrop: async (id, t) => { window.__spCalls.push(['PlaceDrop', id, t]); return window.__spBatch ? {batch: 'b1'} : {ok: true}; },
  Quit: () => {}
};
try { localStorage.setItem('dit-fs-mode', 'native'); } catch (e) {}
"""
