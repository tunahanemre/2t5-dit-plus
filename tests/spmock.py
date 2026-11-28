"""Page-level mock of the SYNC+ service (/api/sp/*) in the dialect of docs/SYNCPLUS-API.md (feature/syncplus b5a5db4) and of the Go shell (window.__spShell, docs/sync-plus-shell.md), for tests/ui_syncplus.py and the
screenshots. Not collected by pytest. Sandbox only: no real media, no app, no PluralEyes.
send_messages=True: the service answers with its own sentences (the page must show them verbatim); False: the page composes the spec wording itself (the fallback), which is what the wording checks run against."""
import copy, json, re, urllib.parse

CAM, SND = "video", "sound"


def blk(name, kind, track, t, dur, state="matched", **kw):
    key = ("1|" if kind == CAM else "2|") + name
    c = {"key": key, "job_id": 1 if kind == CAM else 2, "rel": name, "name": name, "kind": kind, "track": track, "t": t, "dur": dur, "state": state, "hand": False, "bound": None, "group": None, "pair": None,
         "dailies": False, "other_mac": False, "reason": None, "channels": [], "links": [], "tc": None, "offline": False}
    c.update(kw)
    return c


class Service:
    def __init__(self, empty=False, send_messages=False):
        self.calls = []
        self.send_messages = send_messages
        self.n = 2
        self.undo, self.redo = [], []
        self.media, self.mc = "raw", "auto"
        self.dailies_available = False
        self.session = {"id": 3, "name": "Session 1"}
        self.sessions = [{"id": 3, "name": "Session 1", "clips": 0, "video": 0, "sound": 0, "updated": "", "removed": False}]
        self.removed = {}
        self.batch_polls = 0
        self.exp_polls = 0
        self.exp_cancel = False
        self.deleted = {}
        self.tracks, self.clips, self.groups = [], [], []
        self.names = []
        self.ask = False
        self.confirmed = False
        self.not_set_up = False
        if not empty: self.fill()

    @staticmethod
    def tid(kind, label): return "%s|%s" % (kind, label)

    def fill(self):
        self.tracks = [{"id": "video|A cam", "kind": CAM, "label": "A cam", "name": "A cam", "added": False}, {"id": "video|B cam", "kind": CAM, "label": "B cam", "name": "B cam", "added": False},
                       {"id": "sound|Rec 1", "kind": SND, "label": "Rec 1", "name": "Rec 1", "added": False}]
        A, B, R = "video|A cam", "video|B cam", "sound|Rec 1"
        link = [{"key": "2|R0001.wav", "name": "R0001.wav", "method": "timecode + waveform", "confidence": .93, "offset_frames": 3, "pair": "p1", "lane": 1}]
        self.clips = [
            blk("A001C001", CAM, A, 36000, 40, group="g1", links=link, tc="10:00:00:00"),
            blk("A001C002", CAM, A, 36060, 45, "locked", hand=True, links=[dict(link[0], key="2|R0001.wav")]),
            blk("A001C003", CAM, A, 36130, 30, "candidates"),
            blk("B001C001", CAM, B, 36002, 40, group="g1", links=link),
            blk("B001C002", CAM, B, 36062, 44, "check_drift", reason="drift 1.4 fr"),
            blk("B001C009", CAM, B, None, 20, "no_match", reason="weak match (best 0.31, needs 0.50)"),
            blk("R0001.wav", SND, R, 36000, 100, links=[dict(link[0], key="1|A001C001", name="A001C001")], channels=[{"ch": 1, "name": "Boom", "on": True}, {"ch": 2, "name": "Lav 1", "on": True}]),
            blk("R0002.wav", SND, R, 36120, 60, "not_synced"),
            blk("C0099", CAM, None, 36200, 25, "not_synced"),
        ]
        self.groups = [{"gid": "g1", "name": "Scene 4 take 2", "members": ["1|A001C001", "1|B001C001"], "span_s": 40, "locked": False}]
        self.sessions[0].update(clips=len(self.clips), video=7, sound=2)

    # ----- helpers
    def snap(self): return copy.deepcopy((self.tracks, self.clips, self.groups, self.media, self.mc, self.names))

    def restore(self, s): self.tracks, self.clips, self.groups, self.media, self.mc, self.names = copy.deepcopy(s)

    def push(self, label): self.undo.append((label, self.snap())); self.redo = []

    def c(self, k): return next((x for x in self.clips if x["key"] == k or x["name"] == k), None)

    def tr(self, i): return next((x for x in self.tracks if x["id"] == i), None)

    def msg(self, text, r):
        if self.send_messages: r["message"] = getattr(self, "custom", None) or text
        return r

    def block(self, c):
        return {"key": c["key"], "job_id": c["job_id"], "rel": c["rel"], "name": c["name"], "kind": c["kind"], "track": c["track"], "state": c["state"],
                "state_text": {"matched": "Matched", "locked": "Locked", "check_drift": "Check drift", "candidates": "Candidates", "not_synced": "Not synced", "matching": "Matching", "no_match": "No match"}[c["state"]],
                "reason": c["reason"], "note": None, "start_s": c["t"], "dur_s": c["dur"], "tc": c["tc"], "placed_by_hand": c["hand"], "bound_to": c["bound"], "other_mac": c["other_mac"], "offline": c["offline"], "unsynced": c["state"] in ("no_match", "not_synced"), "attempted": c.get("attempted", True), "sync_start_s": c["t"], "peaks": c.get("peaks"),
                "changed": False, "scratch_only": False, "not_confirmed": False, "dailies": c["dailies"], "links": c["links"], "group": c["group"], "channels": c["channels"], "thumb": None, "name_refs": self.refs(c)}

    def refs(self, c):
        f = json.dumps({"job": c["job_id"], "rel": c["rel"]}, separators=(",", ":"), sort_keys=True)
        if c["kind"] == CAM: return {"angle": json.dumps({"label": c["name"].casefold()}, separators=(",", ":")), "file": f}
        return {"file": f, "roll": str(c["job_id"]), "recorder": None if c["name"].startswith("R0002") else "Sound Devices|833|SN100", "recorder_label": "Sound Devices|833|SN100"}

    def payload(self):
        tracks = {CAM: [], SND: []}
        for kind in (CAM, SND):
            for i, t in enumerate([x for x in self.tracks if x["kind"] == kind]):
                cs = [self.block(c) for c in self.clips if c["track"] == t["id"] and c["state"] != "no_match"]
                tracks[kind].append(dict(t, auto=not t["added"], pos=i, n=len(cs), locked_n=sum(1 for c in cs if c["placed_by_hand"]), clips=cs))
        timed = [c["t"] for c in self.clips if c["t"] is not None]
        return {"session": self.session["id"], "names_version": 1, "media_mode": self.media, "multicam": self.mc, "media": {"dailies_available": self.dailies_available},
                "extent": {"start_s": min(timed) if timed else None, "end_s": max(c["t"] + c["dur"] for c in self.clips if c["t"] is not None) if timed else None},
                "tracks": tracks, "no_track": [self.block(c) for c in self.clips if c["track"] is None and c["state"] != "no_match"], "no_match": [self.block(c) for c in self.clips if c["state"] == "no_match"],
                "groups": self.groups, "warnings": getattr(self, "warnings", []), "counts": {}, "status": "", "track_mode": "default", "sync_seq": getattr(self, "sync_seq", 0),
                "sync_options": {"sync_reorders": dict(getattr(self, "reorders", {"video": True, "sound": True}))}}

    def new_track(self, kind):
        n = len([x for x in self.tracks if x["kind"] == kind]) + 1
        while any(x["label"] == ("Camera %d" % n if kind == CAM else "Sound %d" % n) for x in self.tracks): n += 1
        label = "Camera %d" % n if kind == CAM else "Sound %d" % n
        t = {"id": self.tid(kind, label), "kind": kind, "label": label, "name": label, "added": True}
        self.tracks.append(t); return t

    # ----- /track
    def track(self, b):
        a = b.get("action")
        if a == "sync":                                                  # the Sync button: tests set svc.on_sync = a function that changes the clips and returns the moves
            hook = getattr(self, "on_sync", None); moves = hook() if hook else []
            return {"ok": True, "sync_seq": 1, "evaluated": len(self.clips), "moves": moves, "counts": {}, "unsynced": 0, "message": "Synced. %d clip%s moved." % (len(moves), "" if len(moves) == 1 else "s")}
        if a == "sync_option":
            if b.get("option") != "sync_reorders" or b.get("kind") not in ("video", "sound"): return {"error": "Unknown option."}
            self.reorders = getattr(self, "reorders", {"video": True, "sound": True}); self.reorders[b["kind"]] = bool(b.get("value"))
            return {"ok": True, "sync_options": {"sync_reorders": dict(self.reorders)}}
        if a == "add":
            self.push("Added track"); t = self.new_track(b["kind"])
            if b.get("name"): t["name"] = b["name"]
            if b.get("after_track") and any(x["id"] == b["after_track"] for x in self.tracks):
                self.tracks.remove(t); self.tracks.insert(next(i for i, x in enumerate(self.tracks) if x["id"] == b["after_track"]) + 1, t)
            return self.msg("Added %s." % t["name"], {"ok": True, "track": t})
        if a == "remove":
            t = self.tr(b["track"])
            if not t: return {"error": "No such track."}
            self.push("Removed track " + t["name"]); n = len([c for c in self.clips if c["track"] == t["id"]])
            self.deleted[t["id"]] = t; self.tracks = [x for x in self.tracks if x["id"] != t["id"]]
            for c in self.clips:
                if c["track"] == t["id"]: c["track"] = None; c["hand"] = False
            return self.msg("Removed track %s. Its %d clips now have no track. Your files are not touched." % (t["name"], n), {"ok": True, "n": n})
        if a == "assign":
            self.push("Moved clips"); tid = b["track"]; ks = [c0["job_id"] for c0 in b["clips"]]
            if tid in ("new-video", "new-sound"):
                nt = self.new_track(CAM if tid == "new-video" else SND)
                if b.get("name"): nt["name"] = b["name"]                               # a folder dropped on the ghost track: named after the folder
                if b.get("after") and any(x["id"] == b["after"] for x in self.tracks):   # ... and placed directly under the hovered track
                    self.tracks.remove(nt); self.tracks.insert(next(i for i, x in enumerate(self.tracks) if x["id"] == b["after"]) + 1, nt)
                tid = nt["id"]
            names = []
            for k in b["clips"]:
                c = next((x for x in self.clips if x["job_id"] == k["job_id"] and x["rel"] == k["rel"]), None)
                if not c: continue
                names.append(c["name"])
                if b.get("whole_drop_sound"): c["bound"] = tid
                else: c["track"] = tid; c["hand"] = True
            t = self.tr(tid)
            return self.msg("Sound bound to camera %s." % t["name"] if b.get("whole_drop_sound") else "Moved %s to %s." % (names[0] if len(names) == 1 else "%d clips" % len(names), t["name"]), {"ok": True, "moved": len(names), "track": tid})
        if a == "release":
            self.push("Released")
            for k in b["clips"]:
                c = next((x for x in self.clips if x["job_id"] == k["job_id"] and x["rel"] == k["rel"]), None)
                if c: c["hand"] = False
            return {"ok": True}
        if a == "unbind":
            for k in b["clips"]:
                c = next((x for x in self.clips if x["job_id"] == k["job_id"] and x["rel"] == k["rel"]), None)
                if c: c["bound"] = None
            return {"ok": True}
        if a == "sort": return {"ok": True, "moved": 0}
        if a == "rename":
            t = self.tr(b["track"])
            if not t: return {"error": "No such track."}
            self.push("Renamed " + t["name"]); old = t["name"]; t["name"] = b["name"]; return self.msg("Renamed to %s." % b["name"], {"ok": True})
        return {"error": "Unknown action " + str(a)}

    def names_post(self, b):
        sc, ref = b["scope"], b["ref"]
        if sc == "angle":
            t = next((x for x in self.tracks if x["kind"] == CAM and json.dumps({"label": x["label"].casefold()}, separators=(",", ":"), sort_keys=True) == ref), None)
        elif sc == "recorder_label": t = next((x for x in self.tracks if x["kind"] == SND and x["label"] == ref), None)
        elif sc == "lane": t = self.tr(ref)
        else: t = None
        if sc in ("angle", "recorder_label", "lane"):
            if not t: return {"error": "No such track."}
            self.push("Renamed " + t["name"]); t["name"] = b["name"]; return {"ok": True}
        if sc in ("file", "roll", "recorder"):
            if sc == "file": f = json.loads(ref); cs = [x for x in self.clips if x["job_id"] == f["job"] and x["rel"] == f["rel"]]
            elif sc == "roll": cs = [x for x in self.clips if x["kind"] == SND and str(x["job_id"]) == ref]
            else: cs = [x for x in self.clips if x["kind"] == SND and not x["name"].startswith("R0002")]
            prev = ""
            for c in cs:
                ch = next((x for x in c["channels"] if x["ch"] == b["ch"]), None)
                if ch is None: continue
                prev = ch["name"]
                if "name" in b: ch["name"] = b["name"] or ("Ch %d" % b["ch"])
                if "on" in b: ch["on"] = b["on"]
            self.names.append((sc, ref, b["ch"], b.get("name")))
            return {"ok": True, "previous": prev, "effective": {"name": b.get("name") or ""}}
        return {"error": "bad scope"}

    def undo_do(self, redo):
        a, b = (self.redo, self.undo) if redo else (self.undo, self.redo)
        if not a: return {"error": "Nothing to undo."}
        label, s = a.pop(); b.append((label, self.snap())); self.restore(s); return {"ok": True, "message": "Undone." if not redo else "Redone.", "lanes_changed": True}

    # ----- route handler
    def handler(self, route):
        req = route.request; u = urllib.parse.urlparse(req.url); path = u.path[len("/api/sp"):]; q = urllib.parse.parse_qs(u.query)
        body = json.loads(req.post_data or "{}") if req.method == "POST" else None
        self.calls.append((req.method, path, body))
        def ok(j, status=200): route.fulfill(status=status, content_type="application/json", body=json.dumps(j))
        if self.not_set_up: return ok({"error": "not_set_up", "not_set_up": True}, 503)
        if path == "/sessions" and req.method == "GET": return ok({"sessions": self.sessions, "last": self.session["id"]})
        if path == "/sessions":
            nid = max([s["id"] for s in self.sessions] + [self.session["id"]]) + 1; self.sessions.append({"id": nid, "name": body["name"], "clips": 0, "video": 0, "sound": 0, "updated": "", "removed": False}); return ok({"id": nid, "name": body["name"]})
        m = re.match(r"/sessions/([^/]+)/(\w+)$", path)
        if m:
            sid, what = int(m.group(1)), m.group(2)
            if what == "open":
                s = next(x for x in self.sessions if x["id"] == sid); self.session = {"id": sid, "name": s["name"]}
                if sid != 3: self.tracks, self.clips, self.groups = [], [], []
            if what == "rename":
                for s in self.sessions:
                    if s["id"] == sid: s["name"] = body["name"]
                if self.session["id"] == sid: self.session["name"] = body["name"]
            if what == "remove":
                self.removed[sid] = [s for s in self.sessions if s["id"] == sid][0]; self.sessions = [s for s in self.sessions if s["id"] != sid]
                if self.session["id"] == sid and self.sessions: self.session = {"id": self.sessions[0]["id"], "name": self.sessions[0]["name"]}
                return ok({"ok": True, "message": "Removed from SYNC+ only. Your files are not touched."})
            if what == "restore": self.sessions.insert(0, self.removed.pop(sid))
            return ok({"ok": True})
        if path == "/lanes": return ok(self.payload())
        if path == "/undo" and req.method == "GET": return ok({"can_undo": bool(self.undo), "can_redo": bool(self.redo), "undo_label": self.undo[-1][0] if self.undo else "", "redo_label": "", "depth": len(self.undo)})
        if path == "/undo": return ok(self.undo_do(bool(body.get("redo"))))
        if path == "/track": return ok(self.track(body))
        if path == "/names": return ok(self.names_post(body))
        if path == "/media-mode": self.media = body["mode"]; return ok({"ok": True, "mode": self.media})
        if path == "/settings" and req.method == "POST":
            if "multicam" in body: self.mc = body["multicam"]
            if "theme" in body: self.theme = body["theme"]
            return ok({"export_folder": "", "media_mode": self.media, "multicam": self.mc})
        if path == "/settings": return ok({"export_folder": "", "media_mode": self.media, "multicam": self.mc, "theme": getattr(self, "theme", "system"), "data_dir": "/x"})
        if path.startswith("/clip/") and path.endswith("/media"):
            route.fulfill(status=200, content_type="audio/wav", body=b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00@\x1f\x00\x00@\x1f\x00\x00\x01\x00\x08\x00data\x00\x00\x00\x00"); return
        if path.startswith("/clip/") and path.endswith("/play"):
            c = next((x for x in self.clips if x["key"] == urllib.parse.unquote(path[len("/clip/"):-len("/play")])), None)
            if c and c["kind"] == SND: return ok({"url": "/api/sp/clip/x/media", "poster": None, "audio": None, "kind": "sound", "mode": "raw", "fallback": False, "playable": True, "read_only": True, "file": c["name"], "message": ""})
            return ok({"url": None, "poster": "/api/sp/clip/x/thumb", "audio": None, "kind": "video", "mode": "raw", "fallback": True, "playable": False, "read_only": True, "file": c["name"] if c else "", "message": "This file cannot play in a browser as it is: showing a still frame."})
        if path == "/mc/rename":
            for g in self.groups:
                if g["gid"] == body["gid"]: g["name"] = body["name"]
            return ok({"ok": True})
        if path in ("/mc/release", "/mc/split", "/mc/regroup", "/dailies/treat"): return ok({"ok": True})
        if path == "/sync/nudge":
            c = next(x for x in self.clips if x["job_id"] == body["vjob"] and x["rel"] == body["vrel"]); c["links"][0]["offset_frames"] += body["delta_frames"]; return ok({"ok": True})
        if path == "/refresh": self.batch_polls = 0; return ok({"batch": "b1"})
        if path == "/add":
            if self.ask and not body.get("confirm_drive_mirror"): return ok({"needs_confirm": "drive_mirror", "root": "/x", "message": "This folder is on Google Drive. Reading it may download its files first. Read it anyway?"})
            self.batch_polls = 0; return ok({"batch": "b1"})
        if path == "/batch/b1":
            self.batch_polls += 1
            if self.batch_polls < 3: return ok({"id": "b1", "state": "reading", "read": 120 * self.batch_polls, "of": 340, "added": {"video": 0, "sound": 0}, "skipped": [], "skipped_n": 0, "message": "Reading %d of 340 files" % (120 * self.batch_polls), "warnings": [], "finished": False})
            return ok({"id": "b1", "state": "done", "read": 340, "of": 340, "added": {"video": 12, "sound": 4}, "skipped": [{"name": "notes.txt", "reason": "not a media file"}, {"name": "C0004.mov", "reason": "already in this session"}], "skipped_n": 2,
                       "message": "Added 12 video and 4 sound files. 2 skipped.", "warnings": [], "finished": True})
        if path == "/export/preview":
            return ok({"target": q.get("target", ["resolve"])[0], "files": {"avid": ["Session 1.ale", "Session 1.aaf"], "edl": ["Session 1.edl"], "premiere": ["Session 1 - Premiere.xml"], "fcpx": ["Session 1 - Final Cut Pro.fcpxml"]}.get(q.get("target", ["resolve"])[0], ["Session 1 - Resolve.xml"]), "link_to": self.media,
                       "warnings": [{"id": "no_dailies", "text": "3 clips have no dailies: playing RAW.", "n": 3}, {"id": "drift", "text": "Drift over a frame was corrected as separate pieces of sound: B001C002. Delete the cuts to undo it.", "n": 1}],
                       "rates": [{"fps": 25.0, "n": 6}, {"fps": 23.976, "n": 1}], "sequence_fps": 25.0, "can_split_by_rate": True, "folder": "~/Movies/2T5 SYNC+/Exports/Session 1",
                       "track_names": "Track names are in the file. Whether your editing software shows them on the track header is checked on first import.", "stale_names": 2})
        if path == "/export" and req.method == "POST":
            self.exp_polls = 0; self.exp_cancel = False
            if body.get("folder", "").startswith("/Volumes/SRC"): return ok({"error": "Choose a folder that is not one of your media folders."}, 400)
            self.last_export = body; return ok({"export": "x1"})
        if path == "/export/x1":
            self.exp_polls += 1
            if self.exp_cancel: return ok({"id": "x1", "state": "cancelled"})
            if self.exp_polls < 3: return ok({"id": "x1", "state": "running", "pct": 40 * self.exp_polls})
            return ok({"id": "x1", "state": "done", "pct": 100, "files": [{"name": "Session 1 - Resolve.xml", "path": "/tmp/x/Session 1 - Resolve.xml", "bytes": 10}],
                       "warnings": [], "recheck": "Sound offsets re-checked to the frame: all match.", "relink_note": "The project file points at your media where it is now. If you move the media, relink it in Resolve, Premiere or Avid."})
        if path == "/export/x1/cancel": self.exp_cancel = True; return ok({"ok": True})
        if path.startswith("/peaks/"):                                  # min / max per bin: "steady" = the same level everywhere (white noise, a tone, a limited mix), "spiky" = quiet with a loud clap every 60 bins
            kind = path.split("/")[2]; n = int((q.get("n") or ["200"])[0])
            mx = [0.4] * n if kind == "steady" else [0.4 if i % 60 == 30 else 0.08 for i in range(n)]
            return ok({"n": n, "t0": 0, "t1": 40, "channels": [{"min": [-v for v in mx], "max": mx}]})
        if path.startswith("/clip/") and path.endswith("/thumb"):
            route.fulfill(status=200, content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180"><rect width="320" height="180" fill="#334"/><circle cx="160" cy="90" r="40" fill="#68a"/></svg>'); return
        return ok({"error": "unmocked " + path}, 404)


class DitService(Service):
    """The DIT+ Sync tab's dialect (docs/SYNCPLUS-API.md section 2): /api/sync/lanes, /api/sync/track (the answer carries inverse and redo ops), /api/sync/ops, /api/sync/browse, plus the Clips tab's /api/collections.
    Install with pg.route on **/api/sync/**, **/api/collections**, **/api/names, **/api/mc/**, **/api/thumb/** and POST /api/settings; everything else is the real server."""
    def __init__(self, **kw):
        super().__init__(**kw)
        self.snaps = []
        self.no_collections = False
        self.collections = [{"id": "c1", "name": "Scene 4", "count": 4}, {"id": "c2", "name": "Cam A, day 1", "count": 3}]

    def track(self, b):
        if b.get("action") in ("add", "remove", "assign", "release", "unbind", "sort", "rename"):
            self.snaps.append(self.snap()); i0 = len(self.snaps) - 1
            r = super().track(b)
            if "error" in r: return r
            self.snaps.append(self.snap()); r["inverse"] = [{"op": "restore", "snap": i0}]; r["redo"] = [{"op": "restore", "snap": i0 + 1}]; return r
        return super().track(b)

    def rows(self, q):
        out = []
        for c in self.clips:
            t = self.tr(c["track"]) if c["track"] else None
            syn = "synced" if c["state"] in ("matched", "locked", "check_drift") else "candidates" if c["state"] == "candidates" else "not_synced"
            out.append({"key": c["key"], "job_id": c["job_id"], "rel": c["rel"], "name": c["name"], "kind": c["kind"], "camera": (t or {}).get("name", "") if c["kind"] == CAM else "", "card": c["name"][:4], "day": "Day 1",
                        "scene": "4" if "C00" in c["name"] else "", "take": "2", "rating": 3, "label": "", "flag": False, "dur_s": c["dur"], "tc": c["tc"], "synced": syn, "state_text": {"matched": "Matched", "locked": "Locked", "check_drift": "Check drift", "candidates": "Candidates", "not_synced": "Not synced", "no_match": "No match"}.get(c["state"], ""), "track": c["track"], "thumb": None})
        g = lambda k: (q.get(k) or [""])[0]
        if g("kind"): out = [r for r in out if r["kind"] == g("kind")]
        if g("q"): out = [r for r in out if g("q").lower() in r["name"].lower()]
        if g("synced"): out = [r for r in out if r["synced"] == g("synced")]
        if g("camera"): out = [r for r in out if r["camera"] == g("camera")]
        if g("collection") == "c1": out = out[:4]
        return out

    def dh(self, route):
        req = route.request; u = urllib.parse.urlparse(req.url); path = u.path[len("/api"):]; q = urllib.parse.parse_qs(u.query)
        body = json.loads(req.post_data or "{}") if req.method == "POST" else None
        if path == "/settings" and req.method != "POST": return route.fallback()
        self.calls.append((req.method, path, body))
        def ok(j, status=200): route.fulfill(status=status, content_type="application/json", body=json.dumps(j))
        if path == "/sync/lanes": return ok(self.payload())
        if path == "/sync/track": return ok(self.track(body))
        if path == "/sync/ops":
            for o in body["ops"]: self.restore(self.snaps[o["snap"]])
            return ok({"ok": True, "message": "Done."})
        if path == "/sync/browse":
            rows = self.rows(q); return ok({"total": len(rows), "rows": rows})
        if path == "/collections": return ok({"error": "no"}, 404) if self.no_collections else ok({"collections": self.collections})
        if path.startswith("/thumb/"):
            route.fulfill(status=200, content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180"><rect width="320" height="180" fill="#334"/></svg>'); return
        if path == "/names": return ok(self.names_post(body))
        if path == "/settings":
            if "media_mode" in body: self.media = body["media_mode"]
            if "sync_multicam" in body: self.mc = "auto" if body["sync_multicam"] else "off"
            return ok({"ok": True})
        if path in ("/mc/rename",):
            for g in self.groups:
                if g["gid"] == body["gid"]: g["name"] = body["name"]
            return ok({"ok": True})
        if path.startswith("/mc/") or path == "/sync/nudge": return ok({"ok": True})
        return route.fallback()


SHELL_JS = """
window.__spCalls = [];
window.__spShell = {
  PickFiles: async (t) => { window.__spCalls.push(['PickFiles', t]); return ['/sandbox/a/C0001.mov', '/sandbox/a/R0001.wav']; },
  PickFolder: async (d) => { window.__spCalls.push(['PickFolder', d]); return '/sandbox/a'; },
  PickExportFolder: async (d) => { window.__spCalls.push(['PickExportFolder', d]); return '/sandbox/out'; },
  Reveal: (p) => { window.__spCalls.push(['Reveal', p]); },
  PlaceDrop: async (id, t) => { window.__spCalls.push(['PlaceDrop', id, t]); return window.__spBatch ? {batch: 'b1'} : {ok: true}; },
  OpenDitPlus: async () => { window.__spCalls.push(['OpenDitPlus']); return {ok: false, error: '2T5 DIT+ is not installed on this Mac yet.'}; },
  ConfirmDrop: async (id, read) => { window.__spCalls.push(['ConfirmDrop', id, read]); return read ? {batch: 'b1'} : {ok: true}; },
  SetSession: (id) => { window.__spCalls.push(['SetSession', id]); },
  TextFocus: (b) => { window.__spText = !!b; },
  RemoveData: async () => { window.__spCalls.push(['RemoveData']); return ['sessions', 'cache']; },
  Quit: () => {}
};
try { localStorage.setItem('dit-fs-mode', 'native'); } catch (e) {}
"""
