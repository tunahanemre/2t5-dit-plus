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
    make, model, ser = multicam.body_of(t)                       # the header's own make / model / serial (or camera UUID): the same body the matching tells cameras apart by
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


# ---------------------------------------------------------------------------------------------------------------- session options
SYNCED = ("matched", "locked", "check_drift")
UNSYNCED = ("no_match", "candidates")                 # a clip that can be told apart from what it should match but does not: painted red, never moved to a track of its own
KINDS = ("video", "sound")
OPTIONS = ("sync_reorders",)                           # per kind. (unsynced_to_end is an EXPORT option now: dit/nle.py)


def _opt_key(pid):
    return "sync_opts_%d" % int(pid)


def get_opts(pid):
    """-> (options, has_record). Options per session: mode 'fixed' (tracks are only the ones in the track list; a new session has one camera and one sound track) or 'legacy' (an older session:
    one automatic track per camera / recorder), seq (the number of Syncs so far), and the per-kind switch sync_reorders {video, sound} (default on)."""
    o = {"mode": "legacy", "seq": 0, "sync_reorders": {"video": True, "sound": True}}
    rec = db.get_setting(_opt_key(pid), None)
    if isinstance(rec, dict):
        o["mode"] = "fixed" if rec.get("mode") == "fixed" else "legacy"
        o["seq"] = int(rec.get("seq") or 0)
        for k in OPTIONS:
            v = rec.get(k) or {}
            for kind in KINDS:
                if kind in v:
                    o[k][kind] = bool(v[kind])
    return o, isinstance(rec, dict)


# ---- sync attempts: a clip that no Sync run has processed yet is NEUTRAL (grey) in SYNC+, not red. Red means "tried, no match".
# One row per clip a Sync run has processed (the Sync button, sync_now): kept in the database, so it survives a reload and a restart. A clip added later has no row until the next Sync.
_ATTEMPT_SQL = "CREATE TABLE IF NOT EXISTS sp_attempt(project_id INTEGER NOT NULL, job_id INTEGER NOT NULL, rel TEXT NOT NULL, seq INTEGER NOT NULL, PRIMARY KEY(project_id, job_id, rel))"


def attempted_keys(pid):
    """-> set of (job_id, rel) that a Sync run has processed in this session."""
    try:
        return {(r["job_id"], r["rel"]) for r in db.q("SELECT job_id, rel FROM sp_attempt WHERE project_id=?", (int(pid),))}
    except Exception:                                    # no table yet: nothing was attempted
        return set()


def mark_attempted(pid, seq):
    """Called by a Sync run once it has processed the session's clips."""
    db.run(_ATTEMPT_SQL)
    for c in avsync.load_clips(pid):
        db.run("INSERT OR IGNORE INTO sp_attempt(project_id, job_id, rel, seq) VALUES(?,?,?,?)", (int(pid), c["job_id"], c["rel"], int(seq)))


def _save_opts(pid, o):
    db.set_setting(_opt_key(pid), {"mode": o["mode"], "seq": int(o["seq"]), "sync_reorders": dict(o["sync_reorders"])})


def init_session(pid, mode=None):
    """A new session (SYNC+) or a project's Sync tab starts with ONE camera track and ONE sound track ('Camera 1', 'Sound 1'). Idempotent. DIT_SYNC_TRACKS=legacy keeps the old
    automatic one-track-per-device model (tests of that model)."""
    o, has = get_opts(pid)
    if has:
        return o
    o["mode"] = mode or ("legacy" if os.environ.get("DIT_SYNC_TRACKS") == "legacy" else "fixed")
    _save_opts(pid, o)
    if o["mode"] == "fixed":
        for kind, lab in (("video", "Camera 1"), ("sound", "Sound 1")):
            names.set_lane(pid, kind, lab, on=True, pos=0)
    return o


def ensure_session(pid, ctx="sp"):
    """Called when the lanes are read or edited. A session with no record: SYNC+ ones are older sessions (legacy); a DIT+ project with no clips yet starts fixed, one that already has clips keeps the
    automatic tracks it was shown so far."""
    o, has = get_opts(pid)
    if has:
        return o
    if ctx == "dit" and not db.one("SELECT 1 FROM clip c JOIN job j ON j.id=c.job_id WHERE j.project_id=? LIMIT 1", (pid,)) and not names.lane_rows(names.Book(pid)):
        return init_session(pid)
    return init_session(pid, "legacy")


def _layout_rows(pid):
    return {(r["job_id"], r["rel"]): r["start_s"] for r in db.q("SELECT job_id, rel, start_s FROM sync_layout WHERE project_id=?", (pid,))}


def _layout_set(pid, kind, entries):
    for (jid, rel), s in entries:
        db.run("INSERT INTO sync_layout(project_id,kind,job_id,rel,start_s) VALUES(?,?,?,?,?) ON CONFLICT(project_id,job_id,rel) DO UPDATE SET start_s=excluded.start_s, kind=excluded.kind", (pid, kind, jid, rel, float(s)))


def _layout_clear(pid, kind):
    db.run("DELETE FROM sync_layout WHERE project_id=? AND kind=?", (pid, kind))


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


def _device_of(c):
    """The device a clip came from, whatever track it sits on: a camera's label (else operator, else card) for picture, the recorder (known unit key, else card) for sound."""
    if c["kind"] == "video":
        return names.camera_label(c["m"], c.get("card"))
    key = avsync.recorder_key(c)
    return key if avsync._unit_known(key) else (c.get("card") or "Sound")


def _bound_devices(clips, cam_audio, on_tracks):
    """{(kind, normalized device): track label}: a track belongs to the device whose clips were PLACED on it by hand (a folder drop, a drag, Move to) when those are all one device. Worked out
    from the placements themselves, so Undo, a rename and a removed track need no bookkeeping. Two tracks of one device: the upper one."""
    placed = {}
    for c in clips:
        if c["key"] in cam_audio:
            continue
        kind, label, hand = _label_of(c)
        if hand:
            placed.setdefault((kind, hand), set()).add(names.norm_label(_device_of(c)))
    out = {}
    for kind in KINDS:
        for tl in on_tracks.get(kind) or []:
            devs = placed.get((kind, tl)) or set()
            if len(devs) == 1:
                out.setdefault((kind, next(iter(devs))), tl)
    return out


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


def _trusted_time(c, tc_trust):
    """Does this clip carry a time the production's clocks vouch for? Picture: a timecode (when the production jams it). Sound: its timecode. A creation time alone is NOT trusted."""
    if c["kind"] == "video":
        t, _fps, _d = avsync.video_tc(c)
        return t is not None and tc_trust
    t, _d = avsync.sound_tc(c)
    return t is not None


def _link_start(other_start, lk, other_is_video):
    """Where the clip on the other side of a link starts, from the start of this side: a sound starts at (its picture's start - the offset); a picture at (its sound's start + the offset)."""
    off = lk.get("offset_samples")
    rate = lk.get("rate")
    if other_start is None or off is None or not rate:
        return None
    return other_start - off / float(rate) if other_is_video else other_start + off / float(rate)


def _place_starts(clips, groups, idx, by_key):
    """{clip key: start in seconds of day} and the set of keys whose start is trusted or derived.
    1. ANCHORS keep their timecode (picture and sound that carry a trusted one).
    2. A sound linked to a known picture sits where its BEST link puts it (highest confidence; ties by clip key: never "the first link found").
    3. Everything else is placed from its best link to a placed clip, best link first, until stable (chains: a DSLR linked to a recorder that is linked to the timecode camera).
    4. A multicam group (cameras lined up by their shared audio) places the members that still have no place, measured from its best placed member; then 3 runs again.
    A clip with only a creation time and no way to be placed keeps that time and is NOT known: it stays where it is, red (never a silent guess). Hand placements are about the track and are
    not touched here."""
    tc_trust = multicam._tc_trusted()
    starts, known = {}, set()
    for c in clips:
        starts[c["key"]] = _vstart(c) if c["kind"] == "video" else _astart(c)
        if _trusted_time(c, tc_trust):
            known.add(c["key"])
    kind = {c["key"]: c["kind"] for c in clips}

    def links(k):
        return (idx["video" if kind.get(k) == "video" else "sound"].get(k) or {}).get("links", [])

    def conf(lk):
        return float(lk.get("confidence") or 0)

    def sounds_from_known_pictures():
        for c in sorted((c for c in clips if c["kind"] == "sound"), key=lambda c: c["key"]):
            best = None
            for lk in links(c["key"]):
                ok = (lk["other"]["job_id"], lk["other"]["rel"])
                if ok not in known or not by_key.get(ok):
                    continue
                st = _link_start(starts.get(ok), lk, True)
                if st is not None and (best is None or (-conf(lk), ok) < (-conf(best[1]), best[0])):
                    best = (ok, lk, st)
            if best and c["key"] not in done_sound:
                starts[c["key"]] = best[2]
                known.add(c["key"])
                done_sound.add(c["key"])

    def best_link_first():
        changed = False
        todo = {c["key"] for c in clips if c["key"] not in known}
        while todo:
            best = None
            for k in sorted(todo):
                for lk in links(k):
                    ok = (lk["other"]["job_id"], lk["other"]["rel"])
                    if ok not in known or ok not in starts:
                        continue
                    st = _link_start(starts.get(ok), lk, kind.get(k) == "sound")
                    if st is None:
                        continue
                    cand = (-conf(lk), k, ok, st)
                    if best is None or cand[:3] < best[:3]:
                        best = cand
            if best is None:
                break
            starts[best[1]] = best[3]
            known.add(best[1])
            todo.discard(best[1])
            changed = True
        return changed

    def groups_for_the_rest():
        changed = False
        for gid in sorted(groups):
            g = groups[gid]
            members = [(m["vjob"], m["vrel"]) for m in g["members"]]
            mm = {(m["vjob"], m["vrel"]): m for m in g["members"]}
            ref = next((k for k in members if k in known and k in starts and k in tc_set), None) or next((k for k in members if k in known and k in starts), None)
            if ref is None:
                continue
            zero = starts[ref] - mm[ref]["start_samples"] / multicam.G_RATE
            for k in members:
                if k not in known and k in starts:
                    starts[k] = zero + mm[k]["start_samples"] / multicam.G_RATE
                    known.add(k)
                    changed = True
        return changed
    tc_set = set(known)
    done_sound = set()
    island = set()                                                  # clips placed only by camera-to-camera sound: their start already is a position on the page (no day offset)
    for _ in range(8):
        before = len(known)
        sounds_from_known_pictures()
        best_link_first()
        groups_for_the_rest()
        if len(known) == before:
            break
    # A group none of whose members is placed by time or link (cameras lined up by their sound alone, no recorder, clocks that mean nothing) is an ISLAND: its members sit exactly where the
    # sound says relative to each other, and they count as synced. Where the island sits on the page is not known, so the islands are laid one after the other, the earliest first (by
    # the clock of the member that starts first, only to order them), 30 s apart, after whatever the clocks did place.
    # "No member is placed by a sound recorder" is the test, not "no member has a clock": cameras whose timecode or creation time is wrong (on different days, or restarting at zero) and that
    # were lined up by their sound must sit where the sound says, never at the clock of the member that happens to carry a timecode.
    def clocks_agree(g):
        """The members that carry a trusted timecode: do their clocks differ by what the sound says (within a second)? Then the clocks are right and place the group (a DSLR follows camera A's timecode)."""
        tcm_ = [m for m in g["members"] if (m["vjob"], m["vrel"]) in tc_set and (m["vjob"], m["vrel"]) in starts]
        if not tcm_:
            return False
        r0 = tcm_[0]
        return all(abs((starts[(m["vjob"], m["vrel"])] - starts[(r0["vjob"], r0["vrel"])]) - (m["start_samples"] - r0["start_samples"]) / multicam.G_RATE) <= 1.0 for m in tcm_[1:])
    free = [gid for gid in sorted(groups) if not any(links((m["vjob"], m["vrel"])) for m in groups[gid]["members"]) and (not clocks_agree(groups[gid]) or len({by_key[(m["vjob"], m["vrel"])]["day_id"] for m in groups[gid]["members"] if (m["vjob"], m["vrel"]) in by_key}) > 1)]
    own = {}
    for gid in free:
        first = min(groups[gid]["members"], key=lambda m: (m["start_samples"], m["vjob"], m["vrel"]))
        own[gid] = (starts.get((first["vjob"], first["vrel"])) is None, starts.get((first["vjob"], first["vrel"])) or 0.0, gid)
    in_free = {(m["vjob"], m["vrel"]) for gid in free for m in groups[gid]["members"]}
    base = max([starts[k] + float((by_key[k]["m"].get("technical") or {}).get("duration") or 0) for k in known if k in starts and k in by_key and k not in in_free], default=None)
    cursor = 0.0 if base is None else base + 60.0
    for gid in sorted(free, key=lambda g_: own[g_]):
        g = groups[gid]
        if not g["members"]:
            continue
        for m in g["members"]:
            k = (m["vjob"], m["vrel"])
            if k in by_key:
                starts[k] = cursor + m["start_samples"] / multicam.G_RATE
                known.add(k)
                island.add(k)
        cursor += max(m["start_samples"] / multicam.G_RATE + float(m.get("dur_s") or 0) for m in g["members"]) + 30.0
    return starts, known, island


def model(pid, day_id=None, roster=False):
    """The whole lanes picture of a project/session as plain dicts (no HTTP shape yet). roster=True (DIT+): the project's camera roster are camera tracks too, even when empty."""
    allc = avsync.load_clips(pid)
    clips = [c for c in allc if day_id is None or c["day_id"] == day_id]
    book = names.Book(pid)
    lrows = names.lane_rows(book)
    opts, _has = get_opts(pid)
    fixed = opts["mode"] == "fixed"
    on_tracks = {k: [lab for (kk, lab), row in sorted(lrows.items(), key=lambda kv: (kv[1]["pos"] if kv[1]["pos"] is not None else 10 ** 6, kv[0][1])) if kk == k and row["on"]] for k in KINDS}
    on_set = {k: set(v) for k, v in on_tracks.items()}
    eff = avsync.effective_all()
    idx = avsync.link_index(eff)
    groups, member_of, singles = multicam.index(pid)
    has_sound = any(c["kind"] == "sound" for c in allc)
    has_video = any(c["kind"] == "video" for c in allc)
    tried = None if roster else attempted_keys(pid)               # DIT+ (roster): every clip counts as tried, its colors are unchanged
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
    starts, known, island = _place_starts(clips, groups, idx, by_key)
    dev_track = _bound_devices(clips, cam_audio, on_tracks) if fixed else {}
    tracks = {"video": collections.OrderedDict(), "sound": collections.OrderedDict()}
    no_track, no_match, blocks = [], [], []
    seen_order = 0
    for c in sorted(clips, key=lambda c: (starts.get(c["key"]) is None, starts.get(c["key"]) or 0, c["rel"])):
        if c["key"] in cam_audio:
            continue
        kind, label, hand = _label_of(c)
        if fixed and not hand and on_tracks[kind]:
            bt = dev_track.get((kind, names.norm_label(_device_of(c))))
            if bt:
                label = bt                                  # a track belongs to the device whose clips were placed on it: its other clips follow
            elif label not in on_set[kind]:
                label = on_tracks[kind][0]                  # no track of its own: the first track of its kind (tracks are the ones the person has, never made up per device)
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
                          "offset_samples": lk.get("offset_samples"), "drift_frames": lk.get("drift_frames"), "drift_ppm": lk.get("drift_ppm"), "drift_over": lk.get("drift_over"), "pair": lk.get("pair"), "lane": lk.get("lane"), "locked": bool(lk.get("locked")) or str(lk.get("method") or "").startswith("camera-wav")})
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
        gid = member_of.get(c["key"])
        if kind == "video" and gid and st in ("not_synced", "no_match", "candidates"):
            st = "matched"                                          # lined up with other cameras by their sound (no recorder, no clock): matched to them, and said so in its links
            mine = next((m for m in groups[gid]["members"] if (m["vjob"], m["vrel"]) == c["key"]), None)
            for ed in (mine or {}).get("edges") or []:
                w = ed.get("with") or [None, ""]
                links.append({"key": "%s|%s" % (w[0], w[1]), "name": os.path.basename(str(w[1])), "method": "camera sound" if ed.get("method") in (None, "waveform") else ed.get("method"), "confidence": ed.get("conf"),
                              "offset_frames": None, "offset_samples": ed.get("samples"), "drift_frames": None, "drift_ppm": None, "pair": None, "lane": None, "locked": False, "camera": True})
        reason = (unm.get(c["key"]) or {}).get("reason") if st == "no_match" else None
        if kind == "video" and not reason and st in ("not_synced", "no_match") and (singles.get(c["key"]) or {}).get("reason"):
            reason = singles[c["key"]]["reason"]                    # camera against camera said why: compared with N clips and fits none, or 'ambiguous: check', or it would stack one camera
        if st == "candidates":                                      # why it is only a candidate: the music repeats ("ambiguous: check ..."), or the match is weak (best 0.31, needs 0.50)
            try:
                reason = syncstatus.video_reason(c, e) if kind == "video" else syncstatus.sound_reason(c, info, has_video)
            except Exception:
                log.exception("candidate reason")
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
               "tc": t.get("timecode") or (c["m"].get("sound") or {}).get("tc_label"), "fps": t.get("fps"), "folder": c.get("card"), "placed_by_hand": (bool(hand) or bool(bound)) and not slatem.get_own(c["m"], "soft", ""),
               "bound_to": names.angle(book, pid, bound) if bound else None, "offline": path is None, "changed": changed, "links": links, "group": gid,
               "scratch_only": bool(kind == "video" and t.get("audio") and not links), "not_confirmed": False, "camera_audio": [l["name"] for l in links if str(l.get("method") or "").startswith("camera-wav")],
               "other_mac": False, "day": days.get(c["day_id"]), "channels": [], "take": None, "thumb": thumb_url(c["job_id"], c["rel"], thumbs.get(c["key"]) or (True if path is None and kind == "video" else None), off=path is None), "name_refs": name_refs(c, kind, label)}
        blk["film"], blk["peaks"] = media_urls(c["job_id"], c["rel"], kind)
        tk = tmap.get(c["key"])
        if tk and len(tk["members"]) > 1:                                                     # one recording in several files (chapters, segments, splits)
            blk["take"] = {"id": "%d|%s" % (c["job_id"], tk["id"]), "kind": tk["kind"], "parts": len(tk["members"]), "leader": tk["members"][0] == c["rel"], "basis": tk["basis"]}
        s0 = starts.get(c["key"])
        if s0 is not None:
            blk["start_s"] = round((0 if c["key"] in island else (days.get(c["day_id"], 1) - 1) * 86400) + s0, 3)
        blk["sync_start_s"] = blk["start_s"]                   # where the sync puts the clip; start_s is where it is shown (a kept layout or an end placement can differ)
        blk["unsynced"] = st in UNSYNCED                       # the page paints these red, once a Sync has tried them (attempted), grey before
        blk["attempted"] = True if tried is None else ((c["job_id"], c["rel"]) in tried)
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
    if roster and not fixed:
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
                tr["name"] = names.recorder_label(book, tr["label"], _sound_default(tr["_c"]) if (tr["_c"] and not fixed) else tr["label"])      # a new-model track is called what the person (or the folder it was made from) called it, never by its first clip's recorder
            tr.pop("_c")
        out[kind] = sorted(lst, key=lambda t: (t["pos"], t["label"]))
    _apply_layout(pid, opts, out, blocks)
    warnings = _warnings(out["video"], *_identity(allc))
    placed_ = [b for b, *_ in blocks if b["start_s"] is not None]
    placed_ = [b for b in placed_ if b["state"] in SYNCED] or placed_           # the page frames what was synced; a clip that fits nothing stays at its own clock, out of the frame, instead of stretching it over days
    starts_all = [b["start_s"] for b in placed_]
    ends_all = [b["start_s"] + (b["dur_s"] or 0) for b in placed_]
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
    return {"session": pid, "track_mode": opts["mode"], "sync_seq": opts["seq"], "sync_options": {"sync_reorders": dict(opts["sync_reorders"])},
            "names_version": book.max_id(), "extent": ext, "tracks": out, "no_track": no_track, "no_match": no_match, "groups": gl, "warnings": warnings,
            "counts": {"video": nv, "sound": ns, "synced": sum(1 for b, *_ in blocks if b["state"] in ("matched", "locked", "check_drift")), "no_match": len(no_match), "no_track": len(no_track), "pending": pend},
            "status": ("Matching %d clip%s" % (pend, "" if pend == 1 else "s")) if pend else ""}


def _apply_layout(pid, opts, out, blocks):
    """The per-kind switch sync_reorders. OFF: a clip keeps the spot it had (the stored layout) instead of the spot its sync gives it. Only start_s changes; sync_start_s keeps the synced spot.
    (Moving unsynced clips to the end is an EXPORT option, not a layout: dit/nle.py unsynced_to_end.)"""
    lay = _layout_rows(pid) if not all(opts["sync_reorders"].values()) else {}
    for blk, kind, _label, _hidden, _c in blocks:
        if not opts["sync_reorders"][kind]:
            s = lay.get((blk["job_id"], blk["rel"]))
            if s is not None:
                blk["start_s"] = s


def _warnings(video_tracks, ident=None, followers=None):
    """Cameras that could not be told apart: an automatic 'Camera N' track whose clips overlap in time cannot be one camera. With `ident` ({clip key: camera id}, the identity the matching uses)
    only two clips of the SAME camera identity that overlap count (cameras the files tell apart are not the problem), and `followers` (a RAW file's proxy, a 360 take's second lens file: the same
    recording twice, so they overlap by nature) never count."""
    w = []
    for tr in video_tracks:
        if not re.fullmatch(r"Camera \d+", str(tr.get("name") or tr["label"])) or tr["n"] < 2:           # still called 'Camera N': nobody named it, and no folder made it
            continue
        iv = sorted((b["start_s"], b["start_s"] + (b["dur_s"] or 0), (ident or {}).get(b["key"])) for b in tr["clips"]
                    if b["start_s"] is not None and not b["placed_by_hand"] and b["key"] not in (followers or ()))
        if ident is None:
            hit = any(iv[i][1] - 0.5 > iv[i + 1][0] for i in range(len(iv) - 1))
        else:                                                          # a clip that overlaps another clip of the same identity: compare every pair that starts before this one ends
            hit = any(iv[j][1] - 0.5 > iv[i][0] and iv[i][2] == iv[j][2] for i in range(len(iv)) for j in range(i) if iv[j][1] - 0.5 > iv[i][0])
        if hit:
            w.append("%d clips could not be told apart by camera and are on one track. Drop each camera's files on its own track." % tr["n"])
    return w


def _track_base(c):
    """The camera's folder a clip came from (a Proxies / dailies / lrv folder is its camera's, so the folder above it)."""
    card, sub = multicam.camera_folder(c)
    return sub or card or ""


def _root_name(root):
    """The name of a dropped folder; a camera's own Proxies / dailies / lrv folder dropped alone is called by the camera folder above it."""
    r = root.rstrip("/")
    base = os.path.basename(r) or root
    if base.casefold() in multicam._SIDECAR_DIRS:
        return os.path.basename(os.path.dirname(r)) or base
    return base


def _camera_name(group, groups):
    """The one name of a camera's track, the same whichever way its files came (a dropped folder, a file list): the camera's folder when its clips share one; else the camera's identity label
    (its body: 'Blackmagic Design Pocket Cinema Camera 6K Pro 65ca'); None when nothing is known (the track is then 'Camera N'). `group` = the camera's clips, `groups` = every camera's
    clips of this drop: two cameras in one folder are '<folder> <model>'."""
    def folder(cl):
        return {"" if re.fullmatch(r"Camera \d+", _track_base(c)) else _track_base(c) for c in cl}          # a generic 'Camera N' is no folder name
    def ident(cl):
        for c in cl:
            lab = ((c["m"].get("camera") or {}).get("label") or "").strip()
            if lab and not re.fullmatch(r"Camera \d+", lab):
                return lab
        return ""
    fs, label = folder(group), ident(group)
    base = next(iter(fs)) if len(fs) == 1 and next(iter(fs)) else label
    if not base:
        return None
    if any(g is not group and folder(g) == fs and fs == {base} for g in groups):
        mk, md, _s = multicam.body_of(group[0]["m"].get("technical") or {})
        suffix = label if label and label != base else (md or mk)
        if suffix:
            base = "%s %s" % (base[:max(1, 31 - len(suffix))], suffix)
    return base[:31]


def _identity(clips):
    """({'job|rel': camera id}, {'job|rel' of the clips that are the same recording as another}) for the picture clips: what the warning and the file-list tracks go by."""
    vids = [c for c in clips if c["kind"] == "video"]
    ids = multicam.camera_groups(vids)
    twins = multicam._lens_twins(vids)
    twins.update(multicam._stem_twins(vids, set(twins)))
    return {"%d|%s" % k: v for k, v in ids.items()}, {"%d|%s" % k for k in twins}


def media_info(pid):
    return {"mode": db.get_setting("media_mode", "raw"), "dailies_available": any(syncmedia.dailies_for(c["job_id"], c["rel"]) for c in avsync.load_clips(pid) if c["kind"] == "video")}


_SHOWN = {}                                                          # pid -> {clip key: (track id, start_s, state)} as the page last saw it (the answer of lanes())


def _flat(m):
    return {b["key"]: (tr["id"], b["start_s"], b["state"]) for k in KINDS for tr in m["tracks"][k] for b in tr["clips"]}


def _remember_shown(pid, m):
    _SHOWN[pid] = _flat(m)
    if len(_SHOWN) > 64:
        _SHOWN.pop(next(iter(_SHOWN)))


def lanes(pid, day_id=None, roster=False):
    ensure_session(pid, "dit" if roster else "sp")
    m = model(pid, day_id, roster)
    if day_id is None:
        _remember_shown(pid, m)                                           # what the page has now been shown: Sync's "moved" count is measured from it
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
        elif k == "opt":                                              # a per-kind session switch: sync_reorders
            _set_opt(pid, op["option"], op["kind"], bool(op["value"]))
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


# ---------------------------------------------------------------------------------------------------------------- Sync, the options, tracks made from folders
def _set_opt(pid, option, kind, value):
    if option not in OPTIONS or kind not in KINDS:
        raise ValueError("option is sync_reorders, kind is video or sound")
    o, _has = get_opts(pid)
    if o[option][kind] == value and _has:
        return
    if option == "sync_reorders":
        if value:
            _layout_clear(pid, kind)                                   # on: clips take the spot their sync gives them
        else:                                                           # off: every clip keeps the spot it has now
            m = model(pid)
            _layout_set(pid, kind, [((b["job_id"], b["rel"]), b["start_s"]) for tr in m["tracks"][kind] for b in tr["clips"] if b["start_s"] is not None])
    o[option][kind] = value
    _save_opts(pid, o)


def _unique_name(pid, kind, base, m=None, skip=None):
    """The folder's own name (at most 32 characters), with ' 2', ' 3' ... added while another track of this kind already uses it (as its label or its name)."""
    m = m or model(pid)
    base = " ".join(str(base or "").split())[:32].strip() or ("Camera" if kind == "video" else "Sound")
    taken = set()
    for t in m["tracks"][kind]:
        if skip and t["label"] == skip:
            continue
        taken |= {names.norm_label(t["label"]), names.norm_label(t.get("name"))}
    taken |= {names.norm_label(lab) for (kk, lab) in names.lane_rows(names.Book(pid)) if kk == kind}      # a removed track's name is taken too (its row is still there)
    cand, k = base, 1
    while names.norm_label(cand) in taken:
        k += 1
        suf = " %d" % k
        cand = base[:32 - len(suf)].rstrip() + suf
    return cand


def _insert_track(pid, kind, label, after=None, pos=None, apply=True):
    """Make track `label` exist and put it at an index of its kind's order: directly under track `after` (a track id), or at `pos`, else last. Every track of the kind gets its position written so
    the order is saved. -> (inverse ops, redo ops)."""
    m = model(pid)
    order = [t for t in m["tracks"][kind] if t["label"] != label]
    if after:
        ak, al = _track_id(after)
        idx = next((i + 1 for i, t in enumerate(order) if ak == kind and t["label"] == al), len(order))
    elif pos is not None:
        idx = max(0, min(int(pos), len(order)))
    else:
        idx = len(order)
    red, inv = [], []
    labels = [t["label"] for t in order]
    labels.insert(idx, label)
    rows = names.lane_rows(names.Book(pid))
    for i, lab in enumerate(labels):
        if lab == label:
            red.append({"op": "lane", "kind": kind, "label": lab, "on": True, "pos": i})
            inv.append({"op": "lane", "kind": kind, "label": lab, "on": False})
        else:
            prev = rows.get((kind, lab))
            red.append({"op": "lane", "kind": kind, "label": lab, "pos": i})
            old = next((t["pos"] for t in order if t["label"] == lab), None)
            inv.append({"op": "lane", "kind": kind, "label": lab, "pos": old if old is not None else i})
    if apply:
        apply_ops(pid, red)
    return inv, red


DEFAULT_TRACK = {"video": "Camera 1", "sound": "Sound 1"}


def _empty_default(pid, m, kind, ignore=()):
    """The session's own starting track of this kind when it is still EMPTY and was never renamed (new model only), else None. A user-named or non-empty track is never one. `ignore` = the
    clips that are being added / moved right now: they sit on the first track until they are placed, so they do not count as its content."""
    if get_opts(pid)[0]["mode"] != "fixed":
        return None
    skip = {(int(r["job_id"]), r["rel"]) for r in ignore or [] if isinstance(r, dict) and "job_id" in r and "rel" in r}
    for t in m["tracks"][kind]:
        if t["label"] == DEFAULT_TRACK[kind] and not [b for b in t["clips"] if (b["job_id"], b["rel"]) not in skip] and (t.get("name") or t["label"]) == t["label"]:
            return t
    return None


def _move_ops(pid, kind, label, after=None, pos=None):
    """Put an EXISTING track at a place in its kind's order (directly under track `after`, or at `pos`): the positions of every track of the kind are written so the order is saved. Unlike
    _insert_track it never turns the track on or off. -> (inverse ops, redo ops); nothing is applied."""
    m = model(pid)
    order = [t for t in m["tracks"][kind] if t["label"] != label]
    if after:
        ak, al = _track_id(after)
        idx = next((i + 1 for i, t in enumerate(order) if ak == kind and t["label"] == al), len(order))
    elif pos is not None:
        idx = max(0, min(int(pos), len(order)))
    else:
        return [], []
    labels = [t["label"] for t in order]
    labels.insert(idx, label)
    old = {t["label"]: t["pos"] for t in m["tracks"][kind]}
    red = [{"op": "lane", "kind": kind, "label": lab, "pos": i} for i, lab in enumerate(labels)]
    inv = [{"op": "lane", "kind": kind, "label": lab, "pos": old.get(lab, i)} for i, lab in enumerate(labels)]
    return inv, red


def _rename_ops(pid, kind, label, new, m=None):
    """Rename track `label` to `new` (a folder's name). -> (inverse ops, redo ops) or ([], []) when it already has that name."""
    scope, ref = ("angle", names.cam_ref(label)) if kind == "video" else ("recorder_label", label)
    bk = names.Book(pid)
    row, _c = bk.get(scope, ref, 0)
    prev = row["name"] if row and row["name"] else ""
    nm = names.validate(new)
    if nm == prev or (not prev and nm == label):
        return [], []
    red = [{"op": "name", "scope": scope, "ref": ref, "ch": 0, "name": nm}]
    inv = [{"op": "name", "scope": scope, "ref": ref, "ch": 0, "name": prev}]
    apply_ops(pid, red)
    return inv, red


def sync_now(pid, ctx="sp", body=None):
    """The Sync button: evaluate what changed, then settle the layout by the per-kind switches. NEVER creates, renames, removes or hides a track and never touches a hand placement.
    -> {sync_seq, evaluated, moves[], counts, message}; `moves` is what the page animates: per clip its track and start before and after, and its state before and after."""
    body = body or {}
    ensure_session(pid, ctx)
    roster = ctx == "dit"
    m_pre = model(pid, roster=roster)
    seen = _SHOWN.get(pid)                                                   # what the page last showed; the background sweep may already have placed clips since (or before) the press
    done = avsync.sweep(pid, audio_ok=True, limit=10 ** 6)
    try:
        done += multicam.sweep(pid, audio_ok=True)                           # camera against camera, by sound (one sweep at a time; nothing is redone when nothing changed)
    except Exception:
        log.exception("camera to camera sweep")
    o, _has = get_opts(pid)
    m_mid = model(pid, roster=roster)
    for kind in KINDS:
        if o["sync_reorders"][kind]:
            _layout_clear(pid, kind)
        else:                                                           # kept layout: only clips that have no remembered spot yet (new ones) get theirs
            have = _layout_rows(pid)
            _layout_set(pid, kind, [((b["job_id"], b["rel"]), b["sync_start_s"]) for tr in m_mid["tracks"][kind] for b in tr["clips"]
                                    if b["sync_start_s"] is not None and (b["job_id"], b["rel"]) not in have])
    o["seq"] += 1
    _save_opts(pid, o)
    if not roster:
        mark_attempted(pid, o["seq"])                                       # every clip of the session has now been through a Sync run
    m_post = model(pid, roster=roster)

    a, z = (seen if seen is not None else _flat(m_pre)), _flat(m_post)           # measured from the page's last picture (not from just before the press), so a clip the worker already moved still counts
    moves = [{"key": k, "from_track": a[k][0], "to_track": z[k][0], "from_start_s": a[k][1], "to_start_s": z[k][1], "from_state": a[k][2], "to_state": z[k][2]}
             for k in z if k in a and (a[k][0] != z[k][0] or a[k][1] != z[k][1] or a[k][2] != z[k][2])]
    _SHOWN[pid] = z
    n_un = sum(1 for k in KINDS for tr in m_post["tracks"][k] for b in tr["clips"] if b["unsynced"])
    head = ("Synced. %d clip%s moved" % (len(moves), "" if len(moves) == 1 else "s")) if moves else "Synced. Everything was already in place"
    out = {"ok": True, "sync_seq": o["seq"], "evaluated": done, "moves": moves, "counts": m_post["counts"], "unsynced": n_un,
           "message": head + ((", %d could not be synced" % n_un) if n_un else "") + "."}
    if body.get("return_lanes"):
        out["lanes"] = m_post
    return out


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
    if action == "sync":
        return sync_now(pid, ctx, body)
    ensure_session(pid, ctx)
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
        dt = _empty_default(pid, m0, kind, body.get("except_clips")) if (body.get("take_default") and body.get("name")) else None
        if dt:                                                                                 # a folder takes over the empty starting track instead of leaving it empty: ONE undo step
            old = dt["label"]
            new = names.validate(_unique_name(pid, kind, body.get("name"), m0, skip=old))
            if new == old:                                                                      # the folder is called what the starting track is called: it simply stays
                lab = old
                inv_, red_ = _move_ops(pid, kind, lab, None if body.get("after_track") == "%s|%s" % (kind, lab) else body.get("after_track"), body.get("pos"))
                after.extend(red_)
                before[:0] = inv_
            else:
                # the track is the folder's / the camera's own, called by that name AND known by it (id and label), the same whichever way the files came (a dropped folder, a file list):
                # the empty starting track steps aside (hidden, its place is taken) instead of being renamed and keeping "Camera 1" as its id
                lab = new
                at = body.get("after_track")
                pos = body.get("pos")
                order = [t["label"] for t in m0["tracks"][kind]]
                if not at and pos is None:
                    pos = order.index(old) if old in order else None
                elif at == "%s|%s" % (kind, old):
                    at, pos = None, (order.index(old) if old in order else None)
                inv_, red_ = _insert_track(pid, kind, lab, at, pos, apply=False)
                after.extend(red_)
                before[:0] = inv_
                lane_op(kind, old, on=False)
            msg, extra = "Added %s." % lab, {"track": {"id": "%s|%s" % (kind, lab), "kind": kind, "label": lab, "name": lab}, "took_default": True}
        elif body.get("name") or body.get("after_track") or body.get("pos") is not None:      # a named track and/or one at a chosen place (the folder drop calls this shape)
            lab = _unique_name(pid, kind, body.get("name"), m0) if body.get("name") else _new_label(pid, kind, _all_labels(m0, kind))
            inv_, red_ = _insert_track(pid, kind, lab, body.get("after_track"), body.get("pos"), apply=False)
            after.extend(red_)
            before[:0] = inv_
        else:
            lab = _new_label(pid, kind, _all_labels(m0, kind))
            lane_op(kind, lab, on=True, pos=len(m0["tracks"][kind]))
        if not dt:
            msg, extra = "Added %s." % lab, {"track": {"id": "%s|%s" % (kind, lab), "kind": kind, "label": lab, "name": lab}}
    elif action == "remove":
        kind, label = _track_id(body.get("track"))
        tr = next((t for t in m0["tracks"][kind] if t["label"] == label), None)
        if tr is None:
            raise Refused("There is no such track.", 404)
        placed = [c for c in allc if _label_of(c)[0] == kind and _label_of(c)[1] == label and _label_of(c)[2]]
        if ctx == "sp":
            for c in placed:
                field_op(c, {"angle": "", "soft": ""} if kind == "video" else {"lane": "", "soft": ""})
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
    elif action == "sync_option":
        option, kind, val = body.get("option"), body.get("kind"), body.get("value")
        if option not in OPTIONS or kind not in KINDS or not isinstance(val, bool):
            raise ValueError("sync_option takes option (sync_reorders), kind (video | sound) and value (true | false)")
        o, _has = get_opts(pid)
        after.append({"op": "opt", "option": option, "kind": kind, "value": val})
        before.append({"op": "opt", "option": option, "kind": kind, "value": o[option][kind]})
        msg = ("Sync moves %s clips to their synced spot." if val else "Sync keeps %s clips where they are.") % ("camera" if kind == "video" else "sound")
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
    if action == "sync_option":
        o_, _h = get_opts(pid)
        out["sync_options"] = {"sync_reorders": dict(o_["sync_reorders"])}
    if ctx == "sp" and (before or after) and not body.get("_nolog"):
        out["log_id"] = _log(pid, _label_for(action, msg), before, after)
    if body.get("return_lanes"):
        out["lanes"] = lanes(pid)
    return out


def _label_for(action, msg):
    return {"add": "add track", "remove": "remove track", "assign": "move", "move": "move", "unbind": "unbind sound", "release": "release", "sort": "sort", "reorder": "reorder", "rename": "rename", "sync_option": "sync option"}.get(action, action)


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
    soft = "1" if body.get("_soft") else ""                           # a folder add / drop binds the track to its device; only a drag, Move to or an explicit lock is a hand placement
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
            field_op(c, {"angle": tl, "soft": soft})
            moved += 1
        elif tk == "sound":
            for x in todo:
                cur = _label_of(x)
                if cur[1] == tl:
                    continue
                field_op(x, {"lane": tl, "soft": soft, "bound_angle": ""} if slatem.get_own(x["m"], "bound_angle", "") else {"lane": tl, "soft": soft})
                moved += 1
        else:                                                  # sound onto a camera track
            if whole_sound:
                field_op(c, {"bound_angle": tl, "soft": soft})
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


def _order_groups(groups, want):
    """[(device, keys)] -> [(name for the track, keys)] in the page's order. `want` = the camera names the page showed as ghost rows, in order (clean, unique): a group whose real device label equals
    one of them takes it; the rest are paired in order with the names left, and a group with no name left keeps its own label (after the others). A name no clip belongs to makes no track."""
    if not want:
        return list(groups)
    taken, out = {}, []
    left = [w for w in want]
    byn = {names.norm_label(w): w for w in want}
    for dev, ks in groups:
        w = byn.get(names.norm_label(dev))
        if w is not None and w in left:
            taken[id(ks)] = w
            left.remove(w)
    for dev, ks in groups:
        if id(ks) not in taken and left:
            taken[id(ks)] = left.pop(0)
    pos = {w: i for i, w in enumerate(want)}
    named = sorted((g for g in groups if id(g[1]) in taken), key=lambda g: pos.get(taken[id(g[1])], 10 ** 6))
    out = [(taken[id(ks)], ks) for _dev, ks in named]
    out += [(dev, ks) for dev, ks in groups if id(ks) not in taken]
    return out


def after_add(pid, batch):
    """After files were registered: apply the drop target and collect the warnings the add result shows. -> (inverse ops, redo ops) of what this made besides the files (placements, new tracks,
    renames), so the caller can log them in the SAME undo step as the add.
    Target 'auto' (or none): a dropped FOLDER makes a new track named after it (a camera track for its picture, a sound track for its sound; both when it holds both), placed under
    batch.after_track / at batch.pos when given. Target 'new-video' / 'new-sound': one new track of that kind, named after the folder. Target a track id: the clips go there, and a dropped
    FOLDER also renames that track to the folder's name (single files never rename anything). A name already used by another track of the kind gets ' 2'. Sync itself never makes a track."""
    t = batch.target
    keys = [k for k in batch.keys]
    tid = t.get("track_id") if isinstance(t, dict) else t
    steps = []                                                       # [(inverse ops, redo ops)] in the order they were done

    def act(body):
        r = track_action(pid, {**body, "_nolog": True}, "sp")
        steps.append((r.get("inverse") or [], r.get("redo") or []))
        return r
    folders = {p for p in (batch.paths or []) if os.path.isdir(p)} if get_opts(pid)[0]["mode"] == "fixed" else set()      # folder tracks belong to the new default model; an older (legacy) session keeps the old drop rules
    by_root, files = collections.OrderedDict(), []
    for k in keys:
        row = db.one("SELECT source_path FROM job WHERE id=?", (k["job_id"],))
        root = row["source_path"] if row else None
        (by_root.setdefault(root, []) if root in folders else files).append(k)
    anchor = {"video": getattr(batch, "after_track", None), "sound": getattr(batch, "after_track", None)}
    if anchor["video"]:
        ak = _track_id(anchor["video"])[0]
        anchor = {ak: anchor[ak], ("sound" if ak == "video" else "video"): None}           # only a track of the folder's own kind can be the one it goes under
    pos = getattr(batch, "pos", None)

    def refs_of(ks):
        return [{"job_id": k["job_id"], "rel": k["rel"]} for k in ks]

    dev_of = {}
    if by_root:
        for c in avsync.load_clips(keys=[(k["job_id"], k["rel"]) for ks in by_root.values() for k in ks]):
            dev_of[(c["job_id"], c["rel"])] = _device_of(c)

    def groups_of(ks, kind):
        """[(device, its keys)] of one kind in a folder, in a fixed order (by device label)."""
        g = collections.OrderedDict()
        for k in sorted((k for k in ks if k["kind"] == kind), key=lambda k: (str(dev_of.get((k["job_id"], k["rel"]), "")).casefold(), k["rel"])):
            g.setdefault(dev_of.get((k["job_id"], k["rel"]), ""), []).append(k)
        return list(g.items())

    def new_track(base, kind, ks, ignore=None):
        nonlocal pos
        body = {"action": "add", "kind": kind, "name": base, "take_default": True, "except_clips": refs_of(ignore if ignore is not None else ks)}              # the empty starting track is taken over first (the folder's own clips do not count as its content)
        if anchor.get(kind):
            body["after_track"] = anchor[kind]
        elif pos is not None:
            body["pos"] = pos
        r = act(body)
        anchor[kind] = r["track"]["id"]
        pos = None
        act({"action": "assign", "clips": refs_of(ks), "track": r["track"]["id"], "whole_drop_sound": kind == "sound", "_soft": True})
        return r

    def new_named(root, kind, ks):
        """The folder's track(s) of one kind: ONE track named after the folder when it holds one device; one track per device when it holds several (cameras never share a track from a drop):
        '<folder> <camera label>' for picture, '<folder> Rec 1', '<folder> Rec 2' for sound."""
        base = _root_name(root)
        gl = groups_of(ks, kind)
        if len(gl) <= 1:
            return new_track(base, kind, ks)
        r = None
        want = list(getattr(batch, "devices", None) or []) if kind == "video" else []
        for i, (dev, dk) in enumerate(_order_groups(gl, want), 1):
            label = dev if isinstance(dev, str) else str(dev)
            nm = "%s %s" % (base[:max(1, 31 - len(label))], label) if kind == "video" else "%s Rec %d" % (base[:24], i)
            r = new_track(_unique_name(pid, kind, nm), kind, dk, ignore=ks)
        return r
    def camera_tracks(ks):
        """A dropped FILE LIST (no folder): one track per camera, by the camera identity the matching uses (`multicam._cam_id`: the body in the header, else the camera's folder; a RAW file's
        proxy and a 360 take's second lens file follow their recording), named after the camera's folder the way a dropped folder's track is. A camera that already has a track from an earlier
        drop gets its new files there; a lone camera and no track made yet leave the files on the first track as before. A clip a person already placed by hand never moves (these are new files)."""
        vk = [k for k in ks if k["kind"] == "video"]
        if not vk:
            return
        allv = [c for c in avsync.load_clips(pid) if c["kind"] == "video"]
        ids = multicam.camera_groups(allv)
        by_key = {c["key"]: c for c in allv}
        mine = {(k["job_id"], k["rel"]) for k in vk}
        have = collections.defaultdict(set)                           # camera id -> the track(s) its earlier clips sit on (a hand or folder-drop placement)
        on = {lab for (kk_, lab), row in names.lane_rows(names.Book(pid)).items() if kk_ == "video" and row["on"]}
        for c in allv:
            if c["key"] in mine:
                continue
            _k, lab, hand = _label_of(c)
            if hand and lab in on:
                have[ids[c["key"]]].add(lab)
        groups = collections.OrderedDict()
        for k in sorted(vk, key=lambda k: (k["job_id"], k["rel"])):
            groups.setdefault(ids.get((k["job_id"], k["rel"])), []).append(k)
        if len(groups) < 2 and not have:                              # one camera and no camera track made yet: nothing to split
            return
        todo = list(groups.items())
        cl = {i: [by_key[(k["job_id"], k["rel"])] for k in g] for i, g in todo}
        named = {i: _camera_name(cl[i], list(cl.values())) for i, _g in todo}
        for i, g in sorted(todo, key=lambda ig: (named[ig[0]] is None, str(named[ig[0]]).casefold())):
            if len(have.get(i, ())) == 1:
                act({"action": "assign", "clips": refs_of(g), "track": "video|%s" % next(iter(have[i])), "_soft": True})
                continue
            new_track(_unique_name(pid, "video", named[i]) if named[i] else None, "video", g, ignore=vk)

    try:
        if keys and tid in ("auto", None, ""):
            for root, ks in by_root.items():
                for kind in KINDS:
                    kk = [k for k in ks if k["kind"] == kind]
                    if kk:
                        new_named(root, kind, kk)
            if files and get_opts(pid)[0]["mode"] == "fixed":
                camera_tracks(files)
        elif keys and tid in ("new-video", "new-sound"):
            kind = "video" if tid == "new-video" else "sound"
            for root, ks in by_root.items():
                kk = [k for k in ks if k["kind"] == kind]
                if kk:
                    new_named(root, kind, kk)
            rest = [k for k in files if k["kind"] == kind]
            if rest:
                r = act({"action": "assign", "clips": refs_of(rest), "track": tid, "whole_drop_sound": kind == "sound", "_soft": True})
                batch.warnings.append(r["message"])
        elif keys:
            tkind, tlabel = _track_id(tid)
            multi = {root for root, ks in by_root.items() if any(len(groups_of(ks, kd)) > 1 for kd in KINDS)}      # a folder of several devices is not poured onto one track: one new track per device under the target
            if multi:
                anchor[tkind] = tid
                for root in multi:
                    for kind in KINDS:
                        kk = [k for k in by_root[root] if k["kind"] == kind]
                        if kk:
                            new_named(root, kind, kk)
                keys = [k for k in keys if not any(k in by_root[r_] for r_ in multi)]
                by_root = collections.OrderedDict((r_, v) for r_, v in by_root.items() if r_ not in multi)
                if not keys:
                    raise StopIteration
            r = act({"action": "assign", "clips": refs_of(keys), "track": tid, "whole_drop_sound": all(k["kind"] == "sound" for k in keys), "_soft": True})
            batch.warnings.append(r["message"])
            if r.get("refused"):
                batch.warnings += sorted({x["reason"] for x in r["refused"]})
            for root, ks in by_root.items():                         # a folder renames the track it was dropped on (only when its own kind of clips went there)
                if r.get("moved") and any(k["kind"] == tkind for k in ks):
                    inv, red = _rename_ops(pid, tkind, tlabel, _unique_name(pid, tkind, os.path.basename(root.rstrip("/")) or root, skip=tlabel))
                    if red:
                        steps.append((inv, red))
                    break
    except StopIteration:
        pass
    except (ValueError, Refused) as e:
        batch.warnings.append(str(e))
    try:
        batch.warnings += _warnings(model(pid)["tracks"]["video"], *_identity(avsync.load_clips(pid)))
    except Exception:
        log.exception("add warnings")
    before = [op for b, _a in reversed(steps) for op in b]
    after = [op for _b, a in steps for op in a]
    return before, after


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
