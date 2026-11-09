"""Track names the user can set (sound channels, camera scratch channels, camera angles, multicam groups, recorder labels). Names are append-only ROWS (table `track_name`,
replicated like `av_sync`); no media file is ever touched. Every output (exports, reports, proxies, JSON) asks THIS module for a name, so an export and a report can never differ.

Resolution of a sound channel: file > roll (card) > recorder > the recorder's own iXML name > Tr<n>. A roll or recorder rename also stores `from_name` (the iXML name it was made
from) and then applies only to files whose iXML name is empty or equal to it: a mixer who re-plots tracks scene to scene keeps the name the mixer wrote.
Order of edits is NOT decided by wall clocks: a new row carries `supersedes` = the row(s) it replaces. The effective row of a key is the row nobody supersedes; two
unsuperseded rows with different names (two Macs edited offline) are a conflict ("Two edits: pick one") and the larger id is used until a person picks.
Clearing a name (name "") is itself a row, so it is also the Undo."""
from __future__ import annotations
import json, re, unicodedata
from . import db, audit, avsync

SCOPES = ("recorder", "roll", "file", "camaudio", "angle", "group", "recorder_label", "lane")
LANE_FIELDS = ("on", "pos")                                      # scope "lane" rows (ref "video|<label>" / "sound|<label>"): a track that exists (on=1) or was removed/hidden (on=0), and its order (pos)
CHANNEL_SCOPES = ("file", "roll", "recorder")                    # most specific first
MAX_LEN = 32
GROUP_LEN = 60
MAX_CH = 64
MAX_ROWS = 200
# Refused: what breaks a file path (/ \ :) and what a filter graph, a quoted cell or a template treats as syntax. Apostrophe, comma and dot are ALLOWED ("Sam's Lav",
# "Boom 1,2", "Mr. Smith"): every sink escapes them (ALE: tab/CR/LF only, EDL comment lines, XML/FCPXML by the serialiser, CSV by quoting, drawtext by dailies._e1/_e2,
# stream titles by argv, report HTML/PDF by html.escape). tests/test_sync_followups.py runs all three names through each sink.
BAD_CHARS = set('/\\:*?"<>|%;=[]')
MIX_RE = re.compile(r"^(mix|mixdown|master|ltrt|lt/rt)", re.I)


class NameError_(ValueError):
    """A plain-sentence refusal (the server answers 400, or 422 for a conflict)."""
    code = 400


class Conflict(NameError_):
    code = 422


def clean(s, limit=MAX_LEN):
    """What a name looks like after a replicated row is read: NFC, no control / bidi / zero-width characters, none of the characters that break file names, EDL comments, ALE
    or filter graphs, trimmed. Never raises: a hostile row from the other Mac is made harmless here, at the point of use."""
    s = unicodedata.normalize("NFC", str(s or ""))
    s = "".join(c for c in s if unicodedata.category(c) not in ("Cc", "Cf", "Cs"))
    s = "".join(" " if c in BAD_CHARS else c for c in s)
    s = re.sub(r"\s+", " ", s).strip()[:limit]
    return "" if set(s) <= {".", " "} else s                       # only dots ("." / "..") is not a name: the caller falls back to the default


def validate(name, limit=MAX_LEN):
    """The name check for what a person types. Returns the NFC-trimmed name; raises NameError_ with a plain sentence."""
    s = unicodedata.normalize("NFC", str(name if name is not None else "")).strip()
    if not s:
        return ""
    if len(s) > limit:
        raise NameError_("A name can be at most %d characters" % limit)
    bad = [c for c in s if unicodedata.category(c) in ("Cc", "Cf", "Cs")]
    if bad:
        raise NameError_("That name has a hidden or control character in it: type it again")
    forb = sorted({c for c in s if c in BAD_CHARS})
    if forb:
        raise NameError_("A name cannot contain %s" % " ".join(forb))
    if set(s) <= {".", " "}:
        raise NameError_("A name cannot be only dots")
    return s


def jref(**kw):
    return json.dumps(kw, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def file_ref(job_id, rel):
    return jref(job=int(job_id), rel=rel)


def cam_ref(label):
    return jref(label=re.sub(r"\s+", " ", str(label or "")).strip().casefold())


def _now():
    from . import dual
    return dual.now_utc()


# ----------------------------------------------------------------------------------------------------------------------------------- reading
class Book:
    """All track_name rows of one project, with the effective row of every key worked out once."""
    def __init__(self, project_id):
        self.project_id = project_id
        rows = db.q("SELECT * FROM track_name WHERE project_id=? ORDER BY id", (project_id,)) if project_id is not None else []
        self.rows = {r["id"]: r for r in rows}
        sup = {r["supersedes"] for r in rows if r["supersedes"]}
        self.heads = {}
        for r in rows:
            if r["id"] not in sup:
                self.heads.setdefault((r["scope"], r["ref"], r["ch"], r["field"]), []).append(r)

    def key_rows(self, scope, ref, ch, field="name"):
        return self.heads.get((scope, ref, int(ch), field), [])

    def get(self, scope, ref, ch, field="name"):
        """-> (effective row | None, conflict bool). A cleared key (name '') is returned with name ''."""
        hs = self.key_rows(scope, ref, ch, field)
        if not hs:
            return None, False
        top = max(hs, key=lambda r: r["id"])
        names = {r["name"] for r in hs}
        return top, len(names) > 1

    def conflicts(self):
        return [{"scope": k[0], "ref": k[1], "ch": k[2], "field": k[3], "rows": [{"id": r["id"], "name": clean(r["name"]), "who": r["who"], "via": r["via"], "created": r["created"]} for r in hs]}
                for k, hs in self.heads.items() if len({r["name"] for r in hs}) > 1]

    def max_id(self):
        return max(self.rows) if self.rows else 0


_cache: dict = {}


def camera_label(m, card=None):
    """What a camera is called when nobody named it: its label, else its operator, else the card it came on. One rule for angles, camera audio names, groups and exports."""
    cam = (m or {}).get("camera") or {}
    return str(cam.get("label") or cam.get("operator") or card or "camera").strip()


def angle_of(m, card=None):
    """The angle (camera track) a clip belongs to: a HAND placement (user field `angle`) first, else its original camera label. camera_label() itself stays the ORIGINAL label, so
    `angle_renamed` in the exports still tells a placed clip from a plain one."""
    from . import slate
    return slate.get_own(m, "angle", "") or camera_label(m, card)


def norm_label(s):
    return " ".join(str(s or "").split()).casefold()


def lane_ref(kind, label):
    return "%s|%s" % (kind, " ".join(str(label or "").split()))


def lane_rows(book_, kind=None):
    """{(kind,label): {"on": bool, "pos": int|None}} for every track that has a lane row (kind video|sound)."""
    out = {}
    for (scope, ref, ch, field), hs in book_.heads.items():
        if scope != "lane" or "|" not in ref:
            continue
        k, lab = ref.split("|", 1)
        if kind and k != kind:
            continue
        top = max(hs, key=lambda r: r["id"])
        d = out.setdefault((k, lab), {"on": True, "pos": None})
        if field == "on":
            d["on"] = top["name"] != "0"
        elif field == "pos":
            try:
                d["pos"] = int(top["name"])
            except ValueError:
                pass
    return out


def set_lane(project_id, kind, label, on=None, pos=None, who="owner", via="page"):
    """Write a lane row (a track exists / was removed, or moved). Append-only like every name row; replicates as a track_name row. Returns the row ids."""
    project_id = int(project_id)
    if kind not in ("video", "sound"):
        raise NameError_("A track is a camera (video) or sound track")
    label = " ".join(str(label or "").split())
    if not label or len(label) > 120 or any(ord(c) < 32 for c in label):
        raise NameError_("Missing or bad track name")
    if not db.one("SELECT 1 FROM project WHERE id=?", (project_id,)):
        raise NameError_("No such project")
    ref = lane_ref(kind, label)
    book_ = Book(project_id)
    rids = []
    with db._wlock:
        for field, val in (("on", None if on is None else ("1" if on else "0")), ("pos", None if pos is None else str(int(pos)))):
            if val is None:
                continue
            cur, _c = book_.get("lane", ref, 0, field)
            if cur is not None and cur["name"] == val:
                continue
            sups = [h["id"] for h in book_.key_rows("lane", ref, 0, field)] or [None]
            for s in sups:
                rids.append(_write(project_id, "lane", ref, 0, field, val, None, s, who, via))
    return rids


def book(project_id):
    """A Book of the project, re-read only when its rows changed (reports and exports ask for a name once per cell)."""
    if project_id is None:
        return Book(None)
    r = db.one("SELECT COUNT(*) n, COALESCE(MAX(id),0) m FROM track_name WHERE project_id=?", (project_id,))
    tok = (db.conn().execute("PRAGMA database_list").fetchone()[2], r["n"], r["m"])
    c = _cache.get(project_id)
    if c and c[0] == tok:
        return c[1]
    b = Book(project_id)
    _cache[project_id] = (tok, b)
    return b


def _project_of(job_id):
    r = db.one("SELECT project_id FROM job WHERE id=?", (int(job_id),))
    return (r or {}).get("project_id")


def sound_names(job_id, rel, m):
    """The effective channel names of a sound clip (reports, ALE, the sound log): the user's name, else the mixer's, else Tr<n>."""
    pid = _project_of(job_id)
    s = (m or {}).get("sound") or {}
    if pid is None or not s.get("channels"):
        return list(s.get("track_names") or [])
    a = {"job_id": int(job_id), "rel": rel, "m": m, "name": rel.rsplit("/", 1)[-1]}
    return [c["name"] for c in channel_names(book(pid), a)]


def camera_names(job_id, m):
    """The effective names of a camera's scratch audio channels: the user's name, else the file's own, else Int <n>."""
    t = (m or {}).get("technical") or {}
    defaults = list(t.get("audio_names") or [])
    pid = _project_of(job_id)
    r = db.one("SELECT COALESCE(NULLIF(card_label,''), source_name) c FROM job WHERE id=?", (int(job_id),))
    label = camera_label(m, (r or {}).get("c"))
    if pid is None or not label:
        return defaults
    b = book(pid)
    return [camaudio(b, label, i + 1, defaults[i] if i < len(defaults) else None) for i in range(max(len(defaults), int(t.get("audio_tracks") or 0)))]


def sound_facts(a):
    """The naming facts of a sound clip dict ({job_id, rel, m}): recorder key, per channel iXML name and function."""
    s = (a["m"].get("sound") or {})
    ix = s.get("ixml") or {}
    tr = {int(t["ch"]): t for t in (ix.get("tracks") or []) if t.get("ch")}
    n = int(s.get("channels") or 1)
    return {"recorder": avsync.recorder_key(a), "channels": n, "ixml": {i: (tr.get(i) or {}).get("name") or "" for i in range(1, n + 1)},
            "function": {i: (tr.get(i) or {}).get("function") or "" for i in range(1, n + 1)}}


def _applies(from_name, ixml_name):
    if from_name is None:
        return True
    fn, ix = str(from_name).strip().casefold(), str(ixml_name or "").strip().casefold()
    return ix == "" or ix == fn


def channel(book, a, ch):
    """-> {name, scope, default, ixml, overridden_here, conflict}. scope = file | roll | recorder | ixml | default."""
    f = sound_facts(a)
    ix = f["ixml"].get(ch, "")
    default = clean(ix) or "Tr%d" % ch
    out = {"ch": ch, "default": default, "ixml": clean(ix), "name": default, "scope": "ixml" if ix else "default", "conflict": False, "mixer_wrote": None}
    for scope, ref in (("file", file_ref(a["job_id"], a["rel"])), ("roll", str(a["job_id"])), ("recorder", f["recorder"])):
        if scope == "recorder" and not avsync._unit_known(f["recorder"]):
            continue                                              # a recorder rename needs a known unit; an old stray row for a unit-less key is ignored
        row, conf = book.get(scope, ref, ch)
        if row is None or not row["name"]:
            continue
        if scope in ("roll", "recorder") and not _applies(row["from_name"], ix):
            out["mixer_wrote"] = clean(ix)
            continue
        out.update(name=clean(row["name"]) or default, scope=scope, conflict=conf)
        return out
    return out


def mix_channels(a):
    f = sound_facts(a)
    return [c for c in range(1, f["channels"] + 1) if MIX_RE.match(f["function"].get(c) or "") or MIX_RE.match(f["ixml"].get(c) or "")]


def channel_on(book, a, ch):
    """Is this recorder channel switched on in exports? Default: a MIX track is on and ISOs are off; with no MIX track everything is on. A person's choice (field 'on') wins,
    file > roll > recorder."""
    f = sound_facts(a)
    for scope, ref in (("file", file_ref(a["job_id"], a["rel"])), ("roll", str(a["job_id"])), ("recorder", f["recorder"])):
        row, _c = book.get(scope, ref, ch, "on")
        if row is not None and row["name"] in ("1", "0"):
            return row["name"] == "1"
    mix = mix_channels(a)
    return (ch in mix) if mix else True


def channel_names(book, a):
    return [channel(book, a, c) for c in range(1, sound_facts(a)["channels"] + 1)]


def angle(book, project_id, label):
    default = (label or "").strip() or "Camera"
    row, conf = book.get("angle", cam_ref(label), 0)
    return (clean(row["name"]) or default) if row and row["name"] else default


def camaudio(book, label, ch, default=None):
    default = default or "Int %d" % ch
    row, _c = book.get("camaudio", cam_ref(label), ch)
    return (clean(row["name"]) or default) if row and row["name"] else default


def group_name(book, gid, default):
    row, _c = book.get("group", gid, 0)
    return (clean(row["name"], GROUP_LEN) or default) if row and row["name"] else default


def recorder_label(book, rkey, default):
    row, _c = book.get("recorder_label", rkey, 0)
    return (clean(row["name"]) or default) if row and row["name"] else default


def names_version(project_id):
    r = db.one("SELECT COALESCE(MAX(id),0) m, COUNT(*) n FROM track_name WHERE project_id=?", (project_id,))
    return {"version": r["m"], "rows": r["n"]}


def stale_count(project_id, since_version):
    """How many names were written after an export / proxy set stamped `since_version`."""
    return db.one("SELECT COUNT(*) n FROM track_name WHERE project_id=? AND id>? AND scope<>'lane'", (project_id, int(since_version or 0)))["n"]       # a lane change (add/hide a track) is not a name change


# ----------------------------------------------------------------------------------------------------------------------------------- writing
def _sound_clips(project_id):
    return [c for c in avsync.load_clips(project_id) if c["kind"] == "sound" and (c["m"].get("sound") or {}).get("rate")]


def _affected(clips, scope, ref):
    """The sound files a name at (scope, ref) reaches."""
    out = []
    for a in clips:
        if scope == "file" and file_ref(a["job_id"], a["rel"]) == ref:
            out.append(a)
        elif scope == "roll" and str(a["job_id"]) == ref:
            out.append(a)
        elif scope == "recorder" and avsync.recorder_key(a) == ref:
            out.append(a)
    return out


def _check_scope(project_id, scope, ref, clips):
    if scope not in SCOPES:
        raise NameError_("Unknown scope '%s'" % scope)
    if scope in CHANNEL_SCOPES:
        aff = _affected(clips, scope, ref)
        if not aff:
            raise NameError_("There is no sound file for that %s" % scope)
        if scope == "recorder" and not avsync._unit_known(ref):
            raise NameError_("This recorder has no serial number in its files, so a name cannot be saved for the whole recorder: save it for this roll or this file")
        return aff
    return []


def _derive_from_name(aff, ch):
    for a in aff:
        n = sound_facts(a)["ixml"].get(ch, "")
        if n:
            return n
    return ""


def _dup_check(project_id, aff, scope, ref, ch, new_row, swap=None):
    """Simulate: put `new_row` (and the swap row) in the book as the effective rows and test every affected file for two channels with the same name (casefold)."""
    book = Book(project_id)
    n = 10 ** 15
    for r in [new_row] + ([swap] if swap else []):
        n += 1
        book.heads[(r["scope"], r["ref"], r["ch"], r["field"])] = [{**r, "id": n}]
    for a in aff:
        seen = {}
        for c in channel_names(book, a):
            k = c["name"].casefold()
            if k in seen:
                other = seen[k]
                raise Conflict("Two channels of this %s would both be called %s" % ("file" if scope == "file" else "recorder" if scope == "recorder" else "roll", c["name"]),)
            seen[k] = c["ch"]


def _write(project_id, scope, ref, ch, field, name, from_name, supersedes, who, via):
    rid = db.run("INSERT INTO track_name(project_id,scope,ref,ch,field,name,from_name,supersedes,who,via,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                 (project_id, scope, ref, int(ch), field, name, from_name, supersedes, who, via, _now()))
    return rid


def _audit(rids, project_id, who, via):
    import hashlib
    rows = [db.one("SELECT * FROM track_name WHERE id=?", (r,)) for r in rids]
    for r in rows:
        try:
            audit.log("names_set", id=r["id"], project=project_id, scope=r["scope"], ref=r["ref"][:80], ch=r["ch"], field=r["field"], name=clean(r["name"]), who=who, via=via,
                      sha256=hashlib.sha256(json.dumps({k: r[k] for k in sorted(r)}, sort_keys=True, default=str).encode()).hexdigest())
        except Exception:
            pass                                                   # the audit file being unwritable must not lose a name; the row itself is the record


def set_name(project_id, scope, ref, ch=0, name="", from_name=None, swap_with=None, on=None, who="owner", via="page"):
    """Write one name (or, with swap_with, two). name "" resets to the default (this row is also the Undo). `on` (True/False) sets the 'on in exports' state of a channel instead.
    -> {ok, effective, previous, supersedes, overridden_by?, conflict}."""
    project_id = int(project_id)
    if not db.one("SELECT 1 FROM project WHERE id=?", (project_id,)):
        raise NameError_("No such project")
    try:
        ch = int(ch or 0)
    except (TypeError, ValueError):
        raise NameError_("The channel must be a number")
    if scope in ("camaudio", "file", "roll", "recorder"):
        if not 1 <= ch <= MAX_CH:
            raise NameError_("The channel must be between 1 and %d" % MAX_CH)
    elif ch != 0:
        raise NameError_("This kind of name has no channel number")
    if scope not in SCOPES or scope == "lane":
        raise NameError_("Unknown scope '%s'" % scope)         # `lane` rows are written by the lanes route (names.set_lane), never typed
    ref = str(ref if ref is not None else "")
    if not ref or len(ref) > 300 or "\0" in ref:
        raise NameError_("Missing or too long reference")
    if scope in ("file", "angle", "camaudio"):
        try:
            if not isinstance(json.loads(ref), dict):
                raise ValueError
        except ValueError:
            raise NameError_("A %s reference is a JSON object" % scope)
    field = "name" if on is None else "on"
    val = validate(name, GROUP_LEN if scope == "group" else MAX_LEN) if field == "name" else ("1" if on else "0")
    if field == "on" and scope not in CHANNEL_SCOPES:
        raise NameError_("Only a sound channel can be switched on or off in exports")
    if from_name is not None:
        from_name = validate(from_name) if from_name else ""
    clips = _sound_clips(project_id) if scope in CHANNEL_SCOPES else []
    aff = _check_scope(project_id, scope, ref, clips)
    book = Book(project_id)
    heads = book.key_rows(scope, ref, ch, field)
    cur_before = None
    if scope in CHANNEL_SCOPES and aff and field == "name":
        cur_before = channel(book, aff[0], ch)["name"]
    elif field == "name":
        r0, _c = book.get(scope, ref, ch)
        cur_before = clean(r0["name"]) if r0 and r0["name"] else None
    if scope in ("roll", "recorder") and field == "name" and val and from_name is None:
        from_name = _derive_from_name(aff, ch)
    swap_row = None
    if swap_with is not None and field == "name" and scope in CHANNEL_SCOPES:
        sw = int(swap_with)
        if not 1 <= sw <= MAX_CH or sw == ch:
            raise NameError_("Pick another channel to swap with")
        swap_row = {"project_id": project_id, "scope": scope, "ref": ref, "ch": sw, "field": "name", "name": cur_before or "", "from_name": None}
        if scope in ("roll", "recorder"):
            swap_row["from_name"] = _derive_from_name(aff, sw)
    new_row = {"project_id": project_id, "scope": scope, "ref": ref, "ch": ch, "field": field, "name": val, "from_name": from_name}
    if scope in CHANNEL_SCOPES and field == "name" and val:
        _dup_check(project_id, aff, scope, ref, ch, new_row, swap_row)
    rids = []
    with db._wlock:
        for r in ([new_row] + ([swap_row] if swap_row else [])):
            hs = book.key_rows(r["scope"], r["ref"], r["ch"], r["field"])
            sups = [h["id"] for h in hs] or [None]
            for s in sups:
                rids.append(_write(project_id, r["scope"], r["ref"], r["ch"], r["field"], r["name"], r["from_name"], s, who, via))
    _audit(rids, project_id, who, via)
    book2 = Book(project_id)
    eff = None
    over = None
    if scope in CHANNEL_SCOPES and aff:
        eff = channel(book2, aff[0], ch) if field == "name" else {"on": channel_on(book2, aff[0], ch)}
        if field == "name" and val:
            over = overridden_by(book2, scope, ref, ch, aff, val)
    else:
        r1, _c = book2.get(scope, ref, ch)
        eff = {"name": clean(r1["name"], GROUP_LEN) if r1 and r1["name"] else None}
    return {"ok": True, "effective": eff, "previous": cur_before if field == "name" else None, "supersedes": [h["id"] for h in heads], "ids": rids, "overridden_by": over,
            "names_version": book2.max_id()}


def overridden_by(book, scope, ref, ch, aff, newname):
    """Where the name just saved does NOT show, because something more specific wins: a roll or file rename, or the mixer's own iXML name."""
    for a in aff:
        c = channel(book, a, ch)
        if c["name"] != clean(newname) and c["scope"] != scope:
            return {"scope": c["scope"], "name": c["name"], "file": a["name"]}
        if c.get("mixer_wrote") and scope in ("roll", "recorder"):
            return {"scope": "ixml", "name": c["mixer_wrote"], "file": a["name"]}
    return None


def listing(project_id, recorder=None, job_id=None):
    """GET /api/names: recorders (channels with default / name / scope), rolls, angles, camera audio, groups, conflicts, names_version."""
    project_id = int(project_id)
    book = Book(project_id)
    clips = _sound_clips(project_id)
    recs = {}
    for a in clips:
        f = sound_facts(a)
        key = f["recorder"]
        if recorder and key != recorder:
            continue
        if job_id is not None and a["job_id"] != int(job_id):
            continue
        r = recs.setdefault(key, {"key": key, "known_unit": avsync._unit_known(key), "label_default": _rec_default(a), "rolls": {}, "channels": {}})
        r["label"] = recorder_label(book, key, r["label_default"])
        roll = r["rolls"].setdefault(a["job_id"], {"job_id": a["job_id"], "card": a.get("card"), "files": []})
        roll["files"].append({"job_id": a["job_id"], "rel": a["rel"], "name": a["name"], "ref": file_ref(a["job_id"], a["rel"]), "channels": [
            {**c, "on": channel_on(book, a, c["ch"])} for c in channel_names(book, a)]})
        for c in channel_names(book, a):
            r["channels"].setdefault(c["ch"], c)
    out_r = []
    for r in recs.values():
        r["channels"] = [r["channels"][k] for k in sorted(r["channels"])]
        r["rolls"] = list(r["rolls"].values())
        out_r.append(r)
    cams = db.q("SELECT id,label,operator FROM camera WHERE project_id=? ORDER BY id", (project_id,))
    seen, angles, camaud = set(), [], []
    for c in cams:
        k = cam_ref(c["label"])
        if k in seen:
            continue
        seen.add(k)
        angles.append({"camera_id": c["id"], "label": c["label"], "default": c["label"], "name": angle(book, project_id, c["label"]), "ref": k})
    for c in avsync.load_clips(project_id):
        if c["kind"] == "video":
            lab = (c["m"].get("camera") or {}).get("label")
            t = c["m"].get("technical") or {}
            if lab and (lab, "ca") not in seen and t.get("audio"):
                seen.add((lab, "ca"))
                for i in range(1, int(t.get("audio_channels") or 1) + 1):
                    camaud.append({"camera": lab, "ref": cam_ref(lab), "ch": i, "default": "Int %d" % i, "name": camaudio(book, lab, i)})
    return {"recorders": out_r, "angles": angles, "camaudio": camaud, "groups": [], "conflicts": book.conflicts(), "names_version": book.max_id()}


def _rec_default(a):
    r = (a["m"].get("sound") or {}).get("recorder") or {}
    bits = [x for x in (r.get("make"), r.get("model")) if x]
    ser = str(r.get("serial") or "")
    return (" ".join(bits) + ((" ..." + ser[-4:]) if ser else "")).strip() or "Recorder"
