"""Lanes (the timeline of tracks and clip blocks), track edits, Undo, and the DIT+ clip browser backend. ONE module for both apps (spec sections 5, 6.1, 9).

The track model (A4): a track is `names` lane rows (scope `lane`, ref `video|<label>` / `sound|<label>`) plus the clips' own fields.
  * AUTO-SORT IS VIRTUAL: a clip's track is computed every time (its original camera label / its recorder) and nothing is written for it.
  * A HAND placement writes exactly one clip user field: `angle` (video), `lane` (sound) or `bound_angle` (sound bound to one camera). Present = locked, cleared = automatic.
  * A track that was removed (SYNC+) or hidden (DIT+) is a lane row with on=0: its clips have NO track until they are placed again or the track comes back.
Every edit is expressed as a list of small ops and returns the inverse ops; SYNC+ keeps them in sp_log (Undo/Redo, 50 steps), the DIT+ page keeps them for the window session."""
from __future__ import annotations
import collections, json, logging, os, re, urllib.parse
from . import avsync, db, multicam, names, slate as slatem, syncmedia, syncstatus

log = logging.getLogger("dit.synclanes")
STATE_TEXT = {"matched": "Matched", "locked": "Locked", "check_drift": "Check drift", "candidates": "Candidates", "not_synced": "Not synced", "matching": "Matching", "no_match": "No match"}
PLACE = slatem.PLACEMENT_FIELDS


class Refused(Exception):
    code = 409

    def __init__(self, msg, code=None):
        super().__init__(msg)
        if code:
            self.code = code


# ---------------------------------------------------------------------------------------------------------------- camera labels (registration)
def _reel_letter(t, rel):
    for s in [t.get("reel") or ""] + rel.split("/")[:-1] + [os.path.basename(rel)]:
        m = re.match(r"^([A-Za-z])\d{3}", str(s))
        if m:
            return m.group(1).upper()
    return None


def _auto_label(pid, m, rel, root):
    """No camera row exists for a file read in place: its camera is its body (make + model + serial), else its reel letter, else its source folder. -> label (stored once per key)."""
    t = m.get("technical") or {}
    make, model, ser = (t.get("make") or "").strip(), (t.get("model") or "").strip(), str(t.get("body_serial") or "").strip()
    if ser or (make and model):
        key = "body|%s|%s|%s" % (make, model, ser)
        base = (" ".join(x for x in (make, model) if x) or "Camera") + ((" " + ser[-4:]) if ser else "")
    else:
        letter = _reel_letter(t, rel)
        if letter:
            key, base = "reel|" + letter, "%s cam" % letter
        else:
            key, base = "folder|" + root, None
    r = db.one("SELECT label FROM sp_track_auto WHERE project_id=? AND key=?", (pid, key))
    if r:
        return r["label"]
    if base is None:
        n = db.one("SELECT COUNT(*) n FROM sp_track_auto WHERE project_id=? AND key LIKE 'folder|%'", (pid,))["n"] + 1
        base = "Camera %d" % n
    label, k = base, 1
    while db.one("SELECT 1 FROM sp_track_auto WHERE project_id=? AND label=?", (pid, label)):
        k += 1
        label = "%s %d" % (base, k)
    db.run("INSERT OR IGNORE INTO sp_track_auto(project_id,key,label) VALUES(?,?,?)", (pid, key, label))
    return label


def label_cameras(jid):
    """After a build: every VIDEO clip of the job gets its original camera label (m['camera']['label']), the one `names.camera_label` and the multicam angle read."""
    job = db.one("SELECT project_id, source_path FROM job WHERE id=?", (jid,))
    for r in db.q("SELECT rel, meta_json FROM clip WHERE job_id=?", (jid,)):
        m = json.loads(r["meta_json"] or "{}")
        if avsync.kind_of(m) != "video":
            continue
        label = _auto_label(job["project_id"], m, r["rel"], job["source_path"])
        reel = None
        if not (m.get("technical") or {}).get("reel"):                    # a file with no reel tag: the reel is the camera's own roll name in the file name (for example C001 -> reel C001)
            mm_ = re.match(r"^([A-Za-z]\d{3})(?=[A-Za-z_]|\d{2}|$)", os.path.basename(r["rel"])) or next((x for x in (re.match(r"^([A-Za-z]\d{3})$", p) for p in r["rel"].split("/")[:-1]) if x), None)
            reel = mm_.group(1).upper() if mm_ else None
        if ((m.get("camera") or {}).get("label")) == label and not reel:
            continue

        def put(mm, lb=label, rl=reel):
            mm["camera"] = {**(mm.get("camera") or {}), "label": lb}
            if rl:
                mm.setdefault("technical", {})["reel"] = rl
        db.update_meta(jid, r["rel"], put)


# ---------------------------------------------------------------------------------------------------------------- reading the model
def thumb_paths(pid):
    """{clip key: thumbnail file} for the clips of the project whose thumbnail file really exists (a row without one must not cost the page a 404)."""
    out = {}
    for r in db.q("SELECT c.job_id, c.rel, c.thumb FROM clip c JOIN job j ON j.id=c.job_id WHERE j.project_id=? AND c.thumb IS NOT NULL AND c.thumb<>''", (pid,)):
        if os.path.isfile(r["thumb"]):
            out[(r["job_id"], r["rel"])] = r["thumb"]
    return out


def media_urls(job_id, rel, kind):
    """The two reads the timeline bars draw from (ui/lanes.js): a video's cached filmstrip and a sound's peaks. SYNC+ and DIT+ serve them from different routes (same answers)."""
    from . import config
    k = urllib.parse.quote("%d|%s" % (job_id, rel), safe="")
    if config.SYNC_ONLY:
        return ("/api/sp/clip/%s/filmstrip" % k) if kind == "video" else None, ("/api/sp/clip/%s/peaks" % k) if kind == "sound" else None
    return (("/api/clip/%s/filmstrip" % ("%d~%s" % (job_id, urllib.parse.quote(rel, safe="")))) if kind == "video" else None,
            ("/api/peaks/%d/%s" % (job_id, urllib.parse.quote(rel, safe="/"))) if kind == "sound" else None)


def thumb_url(job_id, rel, path, off=False):
    """The URL of a clip's thumbnail, or None when there is none (the SYNC+ service and DIT+ serve it from different routes)."""
    if not path:
        return None
    from . import config
    if config.SYNC_ONLY:
        return "/api/sp/clip/%s/thumb" % urllib.parse.quote("%d|%s" % (job_id, rel), safe="") + ("?off=1" if off else "")
    return "/api/thumb/%d/%s" % (job_id, urllib.parse.quote(rel, safe="/")) + ("?off=1" if off else "")         # ?off=1: the browser keeps a picture per URL, so the Media Offline state is part of it


def name_refs(c, kind, label):
    """The refs a rename of this clip's names needs (POST /api/names | /api/sp/names): `file` (one file), `roll` (the whole offload / folder-day), `recorder` (the whole recorder, only a unit with
    a serial: null otherwise), `recorder_label` (the sound TRACK's name), `angle` (the camera track's name)."""
    if kind == "video":
        return {"angle": names.cam_ref(label), "file": names.file_ref(c["job_id"], c["rel"])}
    key = avsync.recorder_key(c)
    return {"file": names.file_ref(c["job_id"], c["rel"]), "roll": str(c["job_id"]), "recorder": key if avsync._unit_known(key) else None, "recorder_label": label}


def take_map(clips):
    """{clip key: take dict} for every video clip, grouped per registered folder exactly as the Player does (dit/takes.py: GoPro chapters, RED segments, Insta360 lens files, Sony / Canon / DJI /
    Panasonic splits). Nothing is renamed or merged: every file keeps its own row; a take only says which files are ONE recording."""
    from . import takes
    per = collections.defaultdict(list)
    for c in clips:
        if c["kind"] == "video":
            per[c["job_id"]].append({"rel": c["rel"], "size": c["m"].get("size") or 0, "tech": c["m"].get("technical") or {}})
    out = {}
    for jid, files in per.items():
        for tk in takes.group(sorted(files, key=lambda f: f["rel"])):
            for rel in tk["members"]:
                out[(jid, rel)] = tk
    return out


def takes_payload(pid, day_id=None):
    """GET /api/sp/takes: the multi-file takes (chapters, segments, splits, lens files) of the session; single files are not listed."""
    from . import takes
    clips = [c for c in avsync.load_clips(pid) if day_id is None or c["day_id"] == day_id]
    tm = take_map(clips)
    seen, out = set(), []
    for (jid, rel), tk in sorted(tm.items()):
        if (jid, tk["id"]) in seen or (len(tk["members"]) < 2 and not tk["sidecars"]):
            continue
        seen.add((jid, tk["id"]))
        out.append({"id": "%d|%s" % (jid, tk["id"]), "title": takes.title(tk), "kind": tk["kind"], "basis": tk["basis"], "note": tk["note"], "flags": tk["flags"],
                    "members": ["%d|%s" % (jid, m) for m in tk["members"]], "sidecars": tk["sidecars"], "camera_audio": (tk.get("gopro") or {}).get("audio") or []})
    return {"takes": out}


def _label_of(c):
    """-> (kind, label, hand placement or '')."""
    m = c["m"]
    if c["kind"] == "video":
        hand = slatem.get_own(m, "angle", "")
        return "video", hand or names.camera_label(m, c.get("card")), hand
    hand = slatem.get_own(m, "lane", "")
    if hand:
        return "sound", hand, hand
    key = avsync.recorder_key(c)
    return "sound", (key if avsync._unit_known(key) else (c.get("card") or "Sound")), ""


def _sound_default(c):
    key = avsync.recorder_key(c)
    return names._rec_default(c) if avsync._unit_known(key) else (c.get("card") or "Sound")


def _vstart(v):
    s, _fps, _dur = avsync.video_tc(v)
    if s is not None:
        return float(s)
    dt = avsync._local_dt((v["m"].get("technical") or {}).get("date"))
    return float(dt.hour * 3600 + dt.minute * 60 + dt.second) if dt else None


def _astart(a):
    s, _dur = avsync.sound_tc(a)
    if s is not None:
        return float(s)
    bx = ((a["m"].get("sound") or {}).get("bext")) or {}
    if bx.get("date"):
        dt = avsync._local_dt("%sT%s" % (bx["date"], bx.get("time") or "00:00:00"))
        if dt:
            return float(dt.hour * 3600 + dt.minute * 60 + dt.second)
    return None


def model(pid, day_id=None, roster=False):
    """The whole lanes picture of a project/session as plain dicts (no HTTP shape yet). roster=True (DIT+): the project's camera roster are camera tracks too, even when empty."""
    allc = avsync.load_clips(pid)
    clips = [c for c in allc if day_id is None or c["day_id"] == day_id]
    book = names.Book(pid)
    lrows = names.lane_rows(book)
    eff = avsync.effective_all()
    idx = avsync.link_index(eff)
    groups, member_of, singles = multicam.index(pid)
    has_sound = any(c["kind"] == "sound" for c in allc)
    has_video = any(c["kind"] == "video" for c in allc)
    unm = {}
    try:
        for k, rows in syncstatus.annotate_unmatched().items():
            for r in rows:
                unm[(r["job_id"], r["rel"])] = r
    except Exception:
        log.exception("unmatched reasons")
    days = {r["id"]: r["n"] for r in db.q("SELECT id, n FROM shoot_day WHERE project_id=?", (pid,))}
    # the camera's own RAW-audio WAV (GoPro GH018953.WAV beside GH018953.MP4) belongs to its picture: it is paired by name and shown with the picture, never as a separate sound-recorder source in the Sound lanes
    cam_audio = {a["key"]: a for lst in avsync.camera_wavs(clips).values() for a in lst}
    tmap = take_map(allc)
    thumbs = thumb_paths(pid)
    by_key = {c["key"]: c for c in allc}
    starts = {}
    for c in clips:
        starts[c["key"]] = _vstart(c) if c["kind"] == "video" else _astart(c)
    # a multicam group lines its members up by their synced offsets (their own timecodes may not be jammed)
    for gid, g in groups.items():
        anc = tuple(g["anchor"]) if g.get("anchor") else None
        anchor = next((m for m in g["members"] if (m["vjob"], m["vrel"]) == anc), None) or (g["members"][0] if g["members"] else None)
        if anchor and starts.get((anchor["vjob"], anchor["vrel"])) is not None:
            zero = starts[(anchor["vjob"], anchor["vrel"])] - anchor["start_samples"] / multicam.G_RATE
            for m in g["members"]:
                if (m["vjob"], m["vrel"]) in starts:
                    starts[(m["vjob"], m["vrel"])] = zero + m["start_samples"] / multicam.G_RATE
    # a sound file linked to a picture sits where the link puts it
    for c in clips:
        if c["kind"] != "sound":
            continue
        for lk in (idx["sound"].get(c["key"]) or {}).get("links", []):
            v = by_key.get((lk["other"]["job_id"], lk["other"]["rel"]))
            vs = starts.get(v["key"]) if v else None
            if vs is not None and lk.get("offset_samples") is not None and lk.get("rate"):
                starts[c["key"]] = vs - lk["offset_samples"] / float(lk["rate"])
                break
    tracks = {"video": collections.OrderedDict(), "sound": collections.OrderedDict()}
    no_track, no_match, blocks = [], [], []
    seen_order = 0
    for c in sorted(clips, key=lambda c: (starts.get(c["key"]) is None, starts.get(c["key"]) or 0, c["rel"])):
        if c["key"] in cam_audio:
            continue
        kind, label, hand = _label_of(c)
        row = lrows.get((kind, label))
        hidden = bool(row) and not row["on"]
        t = c["m"].get("technical") or {}
        bound = slatem.get_own(c["m"], "bound_angle", "") if kind == "sound" else ""
        info = (idx["video"] if kind == "video" else idx["sound"]).get(c["key"])
        e = eff.get(c["key"]) if kind == "video" else None
        links = []
        for lk in (info or {}).get("links", []):
            o = lk["other"]
            links.append({"key": "%d|%s" % (o["job_id"], o["rel"]), "name": o["name"], "method": lk.get("method"), "confidence": lk.get("confidence"), "offset_frames": lk.get("offset_frames"),
                          "offset_samples": lk.get("offset_samples"), "drift_frames": lk.get("drift_frames"), "pair": lk.get("pair"), "lane": lk.get("lane"), "locked": bool(lk.get("locked")) or str(lk.get("method") or "").startswith("camera-wav")})
        cam_only = bool(links) and all(str(l.get("method") or "").startswith("camera-wav") for l in links)       # the camera's own audio, paired by name: synced and locked, not analysed
        # state
        if kind == "video":
            if e is None:
                st = "matching" if has_sound else "not_synced"
            elif e.get("pending"):
                st = "matching"
            elif e["locked"]:
                st = "locked"
            elif e["state"] == "matched":
                st = "locked" if cam_only else ("check_drift" if any(lk.get("drift_flag") for lk in (info or {}).get("links", [])) else "matched")
            elif e["state"] == "candidates":
                st = "candidates"
            else:
                st = "no_match" if has_sound else "not_synced"
        else:
            if info and info.get("links"):
                st = "locked" if info.get("locked") else ("check_drift" if any(lk.get("drift_flag") for lk in info["links"]) else "matched")
            elif info and info.get("cands"):
                st = "candidates"
            else:
                st = "no_match" if has_video else "not_synced"
        reason = (unm.get(c["key"]) or {}).get("reason") if st == "no_match" else None
        gid = member_of.get(c["key"])
        path = avsync.media_path(c["job_id"], c["rel"])
        from . import syncplus
        changed = False
        try:
            if c["rel"] and path:
                f = db.one("SELECT src_hash FROM job_file WHERE job_id=? AND rel=?", (c["job_id"], c["rel"]))
                changed = bool(f and str(f["src_hash"]).startswith("inplace:") and syncplus.inplace_token(path) != f["src_hash"])
        except Exception:
            pass
        from . import relink
        if path is None:
            reason = relink.info(c["job_id"], c["rel"]).get("reason")            # Media Offline, with why (Drive X not plugged in / File not found at ...)
        blk = {"key": "%d|%s" % c["key"], "job_id": c["job_id"], "rel": c["rel"], "name": c["name"], "kind": kind, "track": None, "state": st, "state_text": STATE_TEXT[st], "reason": reason,
               "note": (e or {}).get("note") if e else None, "start_s": None, "dur_s": (float(t["duration"]) if t.get("duration") else (c["m"].get("sound") or {}).get("duration")),
               "tc": t.get("timecode") or (c["m"].get("sound") or {}).get("tc_label"), "fps": t.get("fps"), "folder": c.get("card"), "placed_by_hand": bool(hand) or bool(bound),
               "bound_to": names.angle(book, pid, bound) if bound else None, "offline": path is None, "changed": changed, "links": links, "group": gid,
               "scratch_only": bool(kind == "video" and t.get("audio") and not links), "not_confirmed": False, "camera_audio": [l["name"] for l in links if str(l.get("method") or "").startswith("camera-wav")],
               "other_mac": False, "day": days.get(c["day_id"]), "channels": [], "take": None, "thumb": thumb_url(c["job_id"], c["rel"], thumbs.get(c["key"]) or (True if path is None and kind == "video" else None), off=path is None), "name_refs": name_refs(c, kind, label)}
        blk["film"], blk["peaks"] = media_urls(c["job_id"], c["rel"], kind)
        tk = tmap.get(c["key"])
        if tk and len(tk["members"]) > 1:                                                     # one recording in several files (chapters, segments, splits)
            blk["take"] = {"id": "%d|%s" % (c["job_id"], tk["id"]), "kind": tk["kind"], "parts": len(tk["members"]), "leader": tk["members"][0] == c["rel"], "basis": tk["basis"]}
        s0 = starts.get(c["key"])
        if s0 is not None:
            blk["start_s"] = round((days.get(c["day_id"], 1) - 1) * 86400 + s0, 3)
        if kind == "sound":
            blk["channels"] = [{"ch": x["ch"], "name": x["name"], "on": names.channel_on(book, c, x["ch"])} for x in names.channel_names(book, c)]
        try:
            from . import node
            blk["other_mac"] = bool(node.slot() >= 0 and node.slot_of(int(c["job_id"])) != node.slot())
        except Exception:
            pass
        blocks.append((blk, kind, label, hidden, c))
    for blk, kind, label, hidden, c in blocks:
        if hidden:
            no_track.append(blk)
            continue
        tr = tracks[kind].setdefault(label, {"id": "%s|%s" % (kind, label), "kind": kind, "label": label, "name": None, "auto": True, "added": False, "pos": None, "n": 0, "locked_n": 0, "clips": [], "_c": c})
        blk["track"] = tr["id"]
        tr["clips"].append(blk)
        tr["n"] += 1
        tr["locked_n"] += 1 if blk["placed_by_hand"] else 0
        if blk["state"] == "no_match":
            no_match.append(blk)
    if roster:
        for cam in db.q("SELECT label FROM camera WHERE project_id=? ORDER BY id", (pid,)):
            lab = " ".join(str(cam["label"] or "").split())
            if lab and lab not in tracks["video"] and not ((lrows.get(("video", lab)) or {"on": True})["on"] is False):
                tracks["video"][lab] = {"id": "video|%s" % lab, "kind": "video", "label": lab, "name": None, "auto": True, "added": False, "pos": None, "n": 0, "locked_n": 0, "clips": [], "_c": None}
    for (kind, label), row in lrows.items():
        if row["on"] and label not in tracks[kind]:
            tracks[kind][label] = {"id": "%s|%s" % (kind, label), "kind": kind, "label": label, "name": None, "auto": False, "added": True, "pos": None, "n": 0, "locked_n": 0, "clips": [], "_c": None}
    out = {"video": [], "sound": []}
    for kind in ("video", "sound"):
        lst = list(tracks[kind].values())
        for i, tr in enumerate(lst):
            row = lrows.get((kind, tr["label"]))
            tr["pos"] = row["pos"] if row and row["pos"] is not None else i
            tr["added"] = bool(row)
            if kind == "video":
                tr["name"] = names.angle(book, pid, tr["label"])
            else:
                tr["name"] = names.recorder_label(book, tr["label"], _sound_default(tr["_c"]) if tr["_c"] else tr["label"])
            tr.pop("_c")
        out[kind] = sorted(lst, key=lambda t: (t["pos"], t["label"]))
    warnings = _warnings(out["video"])
    starts_all = [b["start_s"] for b, *_ in blocks if b["start_s"] is not None]
    ends_all = [b["start_s"] + (b["dur_s"] or 0) for b, *_ in blocks if b["start_s"] is not None]
    ext = {"start_s": None, "end_s": None}
    if starts_all:
        span = max(ends_all) - min(starts_all)
        ext = {"start_s": round(min(starts_all), 3), "end_s": round(max(ends_all) + span * 0.05, 3)}
    gl = []
    for gid, g in groups.items():
        mem = ["%d|%s" % (m["vjob"], m["vrel"]) for m in g["members"]]
        if day_id is not None and g.get("day_id") != day_id:
            continue
        gl.append({"gid": gid, "name": names.group_name(book, gid, g["name_default"]), "span_s": g["span_s"], "members": mem, "locked": g["locked"]})
    nv = sum(1 for b, k, *_ in blocks if k == "video")
    ns = len(blocks) - nv
    pend = sum(1 for b, *_ in blocks if b["state"] == "matching")
    return {"session": pid, "names_version": book.max_id(), "extent": ext, "tracks": out, "no_track": no_track, "no_match": no_match, "groups": gl, "warnings": warnings,
            "counts": {"video": nv, "sound": ns, "synced": sum(1 for b, *_ in blocks if b["state"] in ("matched", "locked", "check_drift")), "no_match": len(no_match), "no_track": len(no_track), "pending": pend},
            "status": ("Matching %d clip%s" % (pend, "" if pend == 1 else "s")) if pend else ""}


def _warnings(video_tracks):
    """Cameras that could not be told apart: an automatic folder track whose clips overlap in time cannot be one camera."""
    w = []
    for tr in video_tracks:
        if not re.fullmatch(r"Camera \d+", tr["label"]) or tr["n"] < 2:
            continue
        iv = sorted((b["start_s"], b["start_s"] + (b["dur_s"] or 0)) for b in tr["clips"] if b["start_s"] is not None and not b["placed_by_hand"])
        if any(iv[i][1] - 0.5 > iv[i + 1][0] for i in range(len(iv) - 1)):
            w.append("%d clips could not be told apart by camera and are on one track. Drop each camera's files on its own track." % tr["n"])
    return w


def media_info(pid):
    return {"mode": db.get_setting("media_mode", "raw"), "dailies_available": any(syncmedia.dailies_for(c["job_id"], c["rel"]) for c in avsync.load_clips(pid) if c["kind"] == "video")}


def lanes(pid, day_id=None, roster=False):
    m = model(pid, day_id, roster)
    mi = media_info(pid)
    m["media_mode"] = mi["mode"] if mi["mode"] == "raw" or mi["dailies_available"] else "raw"
    m["media"] = {"mode": m["media_mode"], "dailies_available": mi["dailies_available"], "dailies_label": "Dailies" if mi["dailies_available"] else "Dailies (none yet)"}
    m["multicam"] = "auto" if db.get_setting("sync_multicam", True) else "off"
    return m


# ---------------------------------------------------------------------------------------------------------------- ops (the one way anything is written)
def _track_id(tid):
    if not isinstance(tid, str) or "|" not in tid:
        raise ValueError("a track is written video|<label> or sound|<label>")
    kind, label = tid.split("|", 1)
    if kind not in ("video", "sound") or not label.strip():
        raise ValueError("a track is written video|<label> or sound|<label>")
    return kind, " ".join(label.split())


def apply_ops(pid, ops):
    if not isinstance(ops, list) or len(ops) > 2000:
        raise ValueError("ops must be a list of at most 2000 steps")
    for op in ops:
        k = op.get("op")
        if k == "field":
            f = {a: b for a, b in (op.get("fields") or {}).items() if a in PLACE}
            if f:
                if not db.one("SELECT 1 FROM clip WHERE job_id=? AND rel=?", (int(op["job_id"]), op["rel"])):
                    raise ValueError("no such clip: %s" % op.get("rel"))
                slatem.set_fields(int(op["job_id"]), op["rel"], f, _mirror=False)
        elif k == "lane":
            names.set_lane(pid, op["kind"], op["label"], op.get("on"), op.get("pos"))
        elif k == "name":
            names.set_name(pid, op["scope"], op["ref"], op.get("ch", 0), op.get("name", ""))
        elif k == "added":                                            # SYNC+ only: hide / restore the files one add brought in (soft: removed_at)
            from . import syncplus
            syncplus.set_batch_hidden(pid, op["batch"], bool(op.get("hidden")))
        else:
            raise ValueError("unknown op %s" % k)


def _prev_fields(c):
    return {f: slatem.get_own(c["m"], f, "") for f in PLACE}


def _field_op(c, fields):
    return {"op": "field", "job_id": c["job_id"], "rel": c["rel"], "fields": fields}


def _log(pid, action, before, after):
    db.run("UPDATE sp_log SET undone=2 WHERE project_id=? AND undone=1", (pid,))
    return db.run("INSERT INTO sp_log(project_id,ts,action,before_json,after_json) VALUES(?,?,?,?,?)", (pid, db.now(), action, json.dumps(before), json.dumps(after)))


def undo_state(pid):
    live = db.q("SELECT id, action FROM sp_log WHERE project_id=? AND undone=0 ORDER BY id DESC LIMIT 50", (pid,))
    red = db.one("SELECT id, action FROM sp_log WHERE project_id=? AND undone=1 ORDER BY id DESC LIMIT 1", (pid,))
    return {"can_undo": bool(live), "can_redo": bool(red), "undo_label": live[0]["action"] if live else None, "redo_label": red["action"] if red else None, "depth": len(live)}


def undo(pid, redo=False):
    if redo:
        r = db.one("SELECT * FROM sp_log WHERE project_id=? AND undone=1 ORDER BY id DESC LIMIT 1", (pid,))
        if not r:
            raise Refused("Nothing to redo.")
        apply_ops(pid, json.loads(r["after_json"]))
        db.run("UPDATE sp_log SET undone=0 WHERE id=?", (r["id"],))
        return {"ok": True, "message": "Redone: %s" % r["action"], "lanes_changed": True}
    r = db.one("SELECT * FROM sp_log WHERE project_id=? AND undone=0 ORDER BY id DESC LIMIT 1", (pid,))
    if not r:
        raise Refused("Nothing to undo.")
    apply_ops(pid, json.loads(r["before_json"]))
    db.run("UPDATE sp_log SET undone=1 WHERE id=?", (r["id"],))
    return {"ok": True, "message": "Undone: %s" % r["action"], "lanes_changed": True}


# ---------------------------------------------------------------------------------------------------------------- track actions
def _new_label(pid, kind, existing):
    base = "Camera" if kind == "video" else "Sound"
    n = 1
    while True:
        lab = "%s %d" % (base, n)
        if lab not in existing and not db.one("SELECT 1 FROM track_name WHERE project_id=? AND scope='lane' AND ref=?", (pid, names.lane_ref(kind, lab))):
            return lab
        n += 1


def _all_labels(m, kind):
    return {t["label"] for t in m["tracks"][kind]}


def _clip_by_key(allc, ref):
    key = (int(ref["job_id"]), ref["rel"])
    for c in allc:
        if c["key"] == key:
            return c
    raise ValueError("no such clip: %s" % ref.get("rel"))


def track_action(pid, body, ctx="sp"):
    """One edit of the track model. ctx 'sp' (SYNC+: removes clear hand placements, steps are logged for Undo) or 'dit' (the real project: a track is only hidden; the page keeps the inverse)."""
    action = body.get("action")
    allc = avsync.load_clips(pid)
    m0 = model(pid, roster=(ctx == "dit"))                      # DIT+: the camera roster are tracks too, so an empty camera track can be hidden
    book = names.Book(pid)
    before, after = [], []                       # before = the inverse, after = the redo
    msg, extra = "", {}

    def lane_op(kind, label, on=None, pos=None):
        prev = names.lane_rows(names.Book(pid)).get((kind, label)) or {"on": None, "pos": None}
        after.append({"op": "lane", "kind": kind, "label": label, **({"on": on} if on is not None else {}), **({"pos": pos} if pos is not None else {})})
        # a track with no lane row at all is PRESENT: undoing a "remove" puts it back, undoing an "add" takes it away again
        before.insert(0, {"op": "lane", "kind": kind, "label": label, **({"on": bool(prev["on"]) if prev["on"] is not None else (not on)} if on is not None else {}), **({"pos": prev["pos"]} if pos is not None and prev["pos"] is not None else {})})

    def field_op(c, fields):
        prev = _prev_fields(c)
        after.append(_field_op(c, fields))
        before.insert(0, _field_op(c, {f: prev[f] for f in fields}))

    if action == "add":
        kind = body.get("kind")
        if kind not in ("video", "sound"):
            raise ValueError("kind is video or sound")
        lab = _new_label(pid, kind, _all_labels(m0, kind))
        lane_op(kind, lab, on=True, pos=len(m0["tracks"][kind]))
        msg, extra = "Added %s." % lab, {"track": {"id": "%s|%s" % (kind, lab), "kind": kind, "label": lab, "name": lab}}
    elif action == "remove":
        kind, label = _track_id(body.get("track"))
        tr = next((t for t in m0["tracks"][kind] if t["label"] == label), None)
        if tr is None:
            raise Refused("There is no such track.", 404)
        placed = [c for c in allc if _label_of(c)[0] == kind and _label_of(c)[1] == label and _label_of(c)[2]]
        if ctx == "sp":
            for c in placed:
                field_op(c, {"angle": ""} if kind == "video" else {"lane": ""})
        lane_op(kind, label, on=False)
        n_before = tr["n"]
        ops_now = list(after)
        extra = {"n": n_before}
        shown = tr["name"]
        if ctx == "sp":
            msg = "Removed track %s. Its %s now have no track. Your files are not touched." % (shown, _plural(n_before))
        else:
            msg = "Hid track %s. Its %s now have no track." % (shown, _plural(n_before))
    elif action in ("assign", "move"):
        msg, extra = _assign(pid, body, allc, m0, field_op, lane_op)
    elif action == "unbind":
        cs = [_clip_by_key(allc, r) for r in body.get("clips") or []]
        for c in cs:
            if slatem.get_own(c["m"], "bound_angle", ""):
                field_op(c, {"bound_angle": ""})
        msg = "Sound unbound."
    elif action == "release":
        cs = [_clip_by_key(allc, r) for r in body.get("clips") or []]
        n = 0
        for c in cs:
            f = {k: "" for k in PLACE if slatem.get_own(c["m"], k, "")}
            if f:
                field_op(c, f)
                n += 1
        msg, extra = "Released %s to automatic." % _plural(n, "clip"), {"moved": n}
    elif action == "sort":
        msg, extra = _sort(pid, allc, m0, field_op)
    elif action == "reorder":
        kind, label = _track_id(body.get("track"))
        lane_op(kind, label, pos=int(body["pos"]))                      # position only: never touches whether the track is shown, so Undo cannot hide it
        msg = "Moved track."
    elif action == "rename":
        kind, label = _track_id(body.get("track"))
        scope, ref = ("angle", names.cam_ref(label)) if kind == "video" else ("recorder_label", label)
        bk = names.Book(pid)
        row, _c = bk.get(scope, ref, 0)
        prev = row["name"] if row and row["name"] else ""
        r = names.set_name(pid, scope, ref, 0, body.get("name", ""))
        after.append({"op": "name", "scope": scope, "ref": ref, "ch": 0, "name": names.validate(body.get("name", ""))})
        before.append({"op": "name", "scope": scope, "ref": ref, "ch": 0, "name": prev})
        msg, extra = "Renamed to %s." % (r["effective"]["name"] or label), {"effective": r["effective"]}
    else:
        raise ValueError("unknown action %s" % action)
    if action not in ("rename",):
        apply_ops(pid, after)
    out = {"ok": True, "message": msg, "inverse": before, "redo": after, **extra}
    if action == "remove":
        m1 = model(pid, roster=(ctx == "dit"))
        left = len(m1["no_track"]) - len(m0["no_track"])
        n = max(left, 0)
        if ctx == "sp":
            out["message"] = "Removed track %s. Its %s now have no track. Your files are not touched." % (extra.get("name") or _name_of(m0, body["track"]), _plural(n)) if n else "Removed track %s. No clip was left without a track. Your files are not touched." % _name_of(m0, body["track"])
        else:
            out["message"] = "Hid track %s. Its %s now have no track." % (_name_of(m0, body["track"]), _plural(n))
        out["n"] = n
    if ctx == "sp" and (before or after):
        out["log_id"] = _log(pid, _label_for(action, msg), before, after)
    if body.get("return_lanes"):
        out["lanes"] = lanes(pid)
    return out


def _label_for(action, msg):
    return {"add": "add track", "remove": "remove track", "assign": "move", "move": "move", "unbind": "unbind sound", "release": "release", "sort": "sort", "reorder": "reorder", "rename": "rename"}.get(action, action)


def _plural(n, word="clip"):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _name_of(m0, tid):
    kind, label = _track_id(tid)
    return next((t["name"] for t in m0["tracks"][kind] if t["label"] == label), label)


def _siblings(allc, c):
    """Mono files of one recorder take follow their leader (a hand placement moves the whole family)."""
    try:
        pool = [x for x in allc if x["kind"] == "sound" and (x["m"].get("sound") or {}).get("rate")]
        fam = avsync.families(pool)
        for lead, sibs in fam.items():
            if c["key"] == lead:
                return sibs
    except Exception:
        pass
    return []


def _assign(pid, body, allc, m0, field_op, lane_op):
    target = body.get("track")
    refs = body.get("clips") or []
    if not refs:
        raise ValueError("no clips given")
    cs = [_clip_by_key(allc, r) for r in refs]
    whole_sound = bool(body.get("whole_drop_sound")) or all(c["kind"] == "sound" for c in cs) and body.get("whole_drop_sound") is not False and body.get("action") != "move"
    if body.get("whole_drop_sound") is None and body.get("action") in ("assign", "move"):
        whole_sound = all(c["kind"] == "sound" for c in cs)
    refused, moved = [], 0
    if target in ("auto", None):
        for c in cs:
            f = {k: "" for k in PLACE if slatem.get_own(c["m"], k, "")}
            if f:
                field_op(c, f)
                moved += 1
        return ("Released %s to automatic." % _plural(moved)), {"moved": moved, "refused": []}
    made = {}
    if target in ("new-video", "new-sound"):
        kinds = {"new-video": ["video"], "new-sound": ["sound"]}[target]
    else:
        kinds = []
    labels = {k: _all_labels(m0, k) for k in ("video", "sound")}

    def new_track(kind):
        if kind not in made:
            lab = _new_label(pid, kind, labels[kind])
            labels[kind].add(lab)
            lane_op(kind, lab, on=True, pos=len(m0["tracks"][kind]) + len(made))
            made[kind] = lab
        return made[kind]
    tkind = tlabel = None
    if target not in ("new-video", "new-sound"):
        tkind, tlabel = _track_id(target)
    for c in cs:
        todo = [c] + (_siblings(allc, c) if c["kind"] == "sound" else [])
        if target == "new-video" and c["kind"] != "video":
            refused.append({"key": "%d|%s" % c["key"], "reason": "not picture"})
            continue
        if target == "new-sound" and c["kind"] != "sound":
            refused.append({"key": "%d|%s" % c["key"], "reason": "Sound tracks hold sound only. Drop picture on a camera track."})
            continue
        if target == "new-video":
            tk, tl = "video", new_track("video")
        elif target == "new-sound":
            tk, tl = "sound", new_track("sound")
        else:
            tk, tl = tkind, tlabel
        if c["kind"] == "video" and tk == "sound":
            refused.append({"key": "%d|%s" % c["key"], "reason": "Sound tracks hold sound only. Drop picture on a camera track."})
            continue
        if c["kind"] == "video":
            cur = _label_of(c)
            if cur[1] == tl and not cur[2]:
                continue
            field_op(c, {"angle": tl})
            moved += 1
        elif tk == "sound":
            for x in todo:
                cur = _label_of(x)
                if cur[1] == tl:
                    continue
                field_op(x, {"lane": tl, "bound_angle": ""} if slatem.get_own(x["m"], "bound_angle", "") else {"lane": tl})
                moved += 1
        else:                                                  # sound onto a camera track
            if whole_sound:
                field_op(c, {"bound_angle": tl})
                moved += 1
            else:
                f = {k: "" for k in PLACE if slatem.get_own(c["m"], k, "")}
                if f:
                    field_op(c, f)                             # a mixed drop: the sound goes to Auto, so the shared-recorder path is never cut off
                    moved += 1
    names_ = {"video": names.angle(names.Book(pid), pid, tlabel) if tlabel and tkind == "video" else None}
    if refused and not moved:
        msg = refused[0]["reason"]
    elif target not in ("new-video", "new-sound") and tkind == "video" and any(c["kind"] == "sound" for c in cs) and whole_sound:
        msg = "Sound bound to camera %s." % (names_["video"] or tlabel)
    elif len(cs) == 1:
        msg = "Moved %s to %s." % (os.path.splitext(cs[0]["name"])[0], (names_["video"] if tkind == "video" else None) or (tlabel or next(iter(made.values()), "the new track")))
    else:
        msg = "Moved %s to %s." % (_plural(moved), tlabel or next(iter(made.values()), "the new track"))
    return msg, {"moved": moved, "refused": refused}


def _sort(pid, allc, m0, field_op):
    """`Sort clips without a track`: each clip with no track goes to the best fitting EXISTING track of its kind (same source folder first, then nearest in time). Never touches a placed
    clip and never creates a track. The result is a hand placement (the person pressed the button), so it shows as placed and can be released."""
    moved = 0
    by_key = {c["key"]: c for c in allc}
    for blk in m0["no_track"]:
        c = by_key.get((blk["job_id"], blk["rel"]))
        if not c or _label_of(c)[2]:
            continue
        cands = m0["tracks"][c["kind"]]
        if not cands:
            continue
        best, bd = None, None
        for t in cands:
            near = [b for b in t["clips"] if b["folder"] == blk["folder"]]
            d = 0 if near else 1e12
            if blk["start_s"] is not None and t["clips"]:
                d += min(abs((b["start_s"] if b["start_s"] is not None else 1e9) - blk["start_s"]) for b in t["clips"])
            if bd is None or d < bd:
                best, bd = t, d
        field_op(c, {"angle": best["label"]} if c["kind"] == "video" else {"lane": best["label"]})
        moved += 1
    return "Sorted %s." % _plural(moved), {"moved": moved}


def after_add(pid, batch):
    """After files were registered: apply the drop target (a track, a new track, auto) and collect the warnings the add result shows."""
    t = batch.target
    keys = [k for k in batch.keys]
    if keys and t not in ("auto", None, ""):
        refs = [{"job_id": k["job_id"], "rel": k["rel"]} for k in keys]
        whole_sound = all(k["kind"] == "sound" for k in keys)
        tid = t.get("track_id") if isinstance(t, dict) else t
        try:
            r = track_action(pid, {"action": "assign", "clips": refs, "track": tid, "whole_drop_sound": whole_sound}, "sp")
            batch.warnings.append(r["message"])
            if r.get("refused"):
                batch.warnings += sorted({x["reason"] for x in r["refused"]})
        except (ValueError, Refused) as e:
            batch.warnings.append(str(e))
    elif keys and t in ("new-video", "new-sound"):
        pass
    try:
        batch.warnings += _warnings(model(pid)["tracks"]["video"])
    except Exception:
        log.exception("add warnings")


# ---------------------------------------------------------------------------------------------------------------- DIT+ clip browser
def browse(pid, q):
    """GET /api/sync/browse: the project's video and sound clips for the Sync tab's left rail, with the Clips tab's filters. Rows carry the clip's track."""
    allc = avsync.load_clips(pid)
    idx = avsync.link_index()
    m = model(pid)
    thumbs = thumb_paths(pid)
    track_of = {}
    for kind in ("video", "sound"):
        for t in m["tracks"][kind]:
            for b in t["clips"]:
                track_of[b["key"]] = t["name"]
    only = None
    if q.get("collection"):
        from . import clipsets, proxy
        try:
            only = {proxy.parse_id(r["clip_id"]) for r in clipsets.clips(int(q["collection"]), 20000, 0, None)["clips"]}
        except LookupError as e:
            raise Refused(str(e), 404)
    def want(k, v):
        return not q.get(k) or str(v or "").lower() == str(q[k]).lower()
    rows = []
    needle = (q.get("q") or "").strip().lower()
    for c in allc:
        if q.get("kind") in ("video", "sound") and c["kind"] != q["kind"]:
            continue
        mm = c["m"]
        t = mm.get("technical") or {}
        sc, tk = slatem.get(mm, "scene"), slatem.get(mm, "take")
        cam = names.angle_of(mm, c.get("card")) if c["kind"] == "video" else ""
        label, rating, flag = slatem.get(mm, "label"), slatem.get(mm, "rating", 0), bool(slatem.get(mm, "flag", False))
        if only is not None and c["key"] not in only:
            continue
        if q.get("day") and str(c["day_id"]) != str(q["day"]) and str(c["day_date"]) != str(q["day"]):
            continue
        if q.get("camera") and cam.lower() != q["camera"].lower():
            continue
        if not (want("card", c.get("card")) and want("scene", sc) and want("take", tk) and want("label", label)):
            continue
        if q.get("rating") and int(rating or 0) < int(q["rating"]):
            continue
        if q.get("flag") in ("1", "true") and not flag:
            continue
        info = (idx["video"] if c["kind"] == "video" else idx["sound"]).get(c["key"]) or {}
        st = "synced" if info.get("links") else ("candidates" if info.get("cands") else "not_synced")
        if q.get("synced") and q["synced"] != st:
            continue
        if needle and needle not in (c["name"] + " " + sc + " " + tk + " " + cam + " " + str(c.get("card") or "")).lower():
            continue
        key = "%d|%s" % c["key"]
        from . import relink
        gone = relink.is_offline(c["job_id"], c["rel"])                                  # Media Offline picture for a clip that cannot be found
        rows.append({"key": key, "job_id": c["job_id"], "rel": c["rel"], "name": c["name"], "kind": c["kind"], "camera": cam, "card": c.get("card"), "day": c["day_date"], "scene": sc, "take": tk,
                     "rating": rating, "label": label, "flag": flag, "dur_s": t.get("duration") or (mm.get("sound") or {}).get("duration"), "tc": t.get("timecode") or (mm.get("sound") or {}).get("tc_label"),
                     "synced": st, "state_text": {"synced": "Matched", "candidates": "Candidates", "not_synced": "Not synced"}[st], "track": track_of.get(key),
                     "offline": gone, "thumb": thumb_url(c["job_id"], c["rel"], thumbs.get(c["key"]) or (True if gone and c["kind"] == "video" else None), off=gone)})
    rows.sort(key=lambda r: (r["day"] or "", r["card"] or "", r["name"]))
    lim = max(1, min(int(q.get("limit") or 300), 5000))
    off = max(0, int(q.get("offset") or 0))
    return {"total": len(rows), "rows": rows[off:off + lim], "offset": off, "limit": lim}
