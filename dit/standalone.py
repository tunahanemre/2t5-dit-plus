"""Standalone playback of files opened from Finder (feature/finder-open, 2026-11-08). The contract is docs/standalone-player.md.

The Player app (a separate small app) hands files to this module through /api/standalone/*. Rules that never bend:
* loopback only + a per-launch token (header X-DIT-Standalone) on EVERY route here; the token file is the only place the shell reads it from;
* read-only toward the opened files; the only writes are the cache / settings / playlist JSON in the app support folder and export output in the folder the user chose;
* nothing here touches the card / drive flow, the library DB (rows), the volume watcher or any mount;
* media routes take an id made by /open. A path is never read unless it was opened, is a take sibling found at open time, is a sound file the user attached, or is our own cache file.
"""
from __future__ import annotations
import collections, copy, hashlib, hmac, json, logging, os, re, secrets, subprocess, threading, time
from fractions import Fraction
from . import config, db, decoders, luts, meta, power, takes, tc as tcm

log = logging.getLogger("dit.standalone")

LOOP = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
HEADER = "X-DIT-Standalone"
RAW_EXT = {".braw", ".r3d", ".ari", ".arx"}
VIDEO_EXT = RAW_EXT | {".mxf", ".mov", ".mp4", ".m4v", ".mts", ".m2ts", ".avi", ".mkv", ".mpg", ".webm"}
AUDIO_EXT = {".wav", ".bwf", ".aif", ".aiff", ".mp3", ".m4a", ".flac", ".caf"}
MAX_FOLDER_CLIPS = 500

TOKEN = None
SESSION = None
_lock = threading.RLock()
CLIPS = collections.OrderedDict()            # id -> clip dict, in playlist order
BY_KEY = {}                                  # realpath of the first member -> id
STATE = {"current": None}
LAST = []                                    # the previous session's playlist (paths only)


# ---------------------------------------------------------------------------------------------------------------- app folder
def appdir(*a):
    base = os.environ.get("DIT_STANDALONE_DIR") or os.path.join(os.path.expanduser("~"), "Library", "Application Support", "2T5 DIT+")
    return os.path.join(base, *a)


def _mk(p, mode=0o700):
    os.makedirs(p, exist_ok=True)
    try:
        os.chmod(p, mode)
    except OSError:
        pass
    return p


def cache(*a):
    p = appdir("standalone", *a)
    _mk(os.path.dirname(p) if a else p)
    return p


def _jload(name, default):
    try:
        with open(appdir(name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _jsave(name, obj):
    _mk(appdir())
    p = appdir(name)
    tmp = p + ".tmp-%d" % os.getpid()
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    os.rename(tmp, p)


def start(port=None):
    """Server start: a fresh token (file mode 0600), a new session; the previous playlist moves to 'last'. `port` is written next to the token (Quick Look extensions read it)."""
    global TOKEN, SESSION, LAST
    _mk(appdir())
    _mk(appdir("standalone"))
    if port:
        with open(appdir("standalone.port"), "w") as pf:
            pf.write(str(int(port)))
    TOKEN = secrets.token_hex(32)
    SESSION = secrets.token_hex(6)
    tp = appdir("standalone.token")
    tmp = tp + ".tmp-%d" % os.getpid()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(TOKEN)
    os.rename(tmp, tp)
    prev = _jload("player-playlist.json", {})
    LAST = [i for i in (prev.get("items") or []) if isinstance(i, dict) and i.get("files")]
    if LAST:
        _jsave("player-playlist.last.json", {"items": LAST})
    else:
        LAST = (_jload("player-playlist.last.json", {}).get("items")) or []
    with _lock:
        CLIPS.clear(); BY_KEY.clear(); STATE["current"] = None
    _load_jobs()
    return TOKEN


# ---------------------------------------------------------------------------------------------------------------- gate
def gate(h):
    """-> None when the caller may use /api/standalone/*, else (code, body)."""
    if getattr(h, "read_only", False):
        return 403, {"error": "the standalone player works on this Mac's own address only"}
    ip = (getattr(h, "client_address", None) or ("",))[0]
    if ip not in LOOP:
        return 403, {"error": "the standalone player works on this Mac's own address only"}
    got = (h.headers.get(HEADER) or "")
    if not TOKEN or not hmac.compare_digest(got.encode("utf-8", "ignore"), TOKEN.encode()):
        return 401, {"error": "token required"}
    return None


# ---------------------------------------------------------------------------------------------------------------- opening and grouping
def _real(p):
    return os.path.realpath(os.path.expanduser(p))


def _media_ok(p):
    b = os.path.basename(p)
    return not b.startswith("._") and b != ".DS_Store" and os.path.splitext(b)[1].lower() in VIDEO_EXT


def _list_media(folder, recursive):
    out, base_depth = [], folder.rstrip(os.sep).count(os.sep)
    for dp, dn, fn in os.walk(folder):
        dn[:] = sorted(d for d in dn if not d.startswith("."))
        if not recursive or dp.rstrip(os.sep).count(os.sep) - base_depth >= 3:
            if dp != folder:
                dn[:] = []
        for n in sorted(fn):
            p = os.path.join(dp, n)
            if _media_ok(p) and os.path.isfile(p):
                out.append(p)
        if not recursive:
            break
        if len(out) > MAX_FOLDER_CLIPS * 4:
            break
    return out


def _group(paths, root):
    """-> [[abs paths of one take]] using the card logic (dit/takes.py): R3D segments, GoPro chapters, Sony / Canon spans."""
    files = []
    for p in paths:
        try:
            files.append({"rel": os.path.relpath(p, root), "size": os.path.getsize(p), "tech": {}})
        except OSError:
            continue
    try:
        tk = takes.group(files)
    except Exception:
        log.exception("takes.group")
        tk = [{"members": [f["rel"]]} for f in files]
    seen, out = set(), []
    for t in tk:
        ms = [os.path.join(root, m) for m in t["members"] if m in {f["rel"] for f in files}]
        if ms:
            out.append(ms)
            seen.update(ms)
    for f in files:
        ap = os.path.join(root, f["rel"])
        if ap not in seen:
            out.append([ap])
    return out


def _take_of_file(path):
    d = os.path.dirname(path)
    try:
        sib = [os.path.join(d, n) for n in sorted(os.listdir(d)) if _media_ok(os.path.join(d, n))]
    except OSError:
        return [path]
    for tk in _group(sib, d):
        if path in tk:
            return tk
    return [path]


def _new_clip(members):
    first = members[0]
    key = _real(first)
    with _lock:
        if key in BY_KEY and BY_KEY[key] in CLIPS:
            return CLIPS[BY_KEY[key]], False
        sid = secrets.token_hex(8)
        c = {"id": sid, "key": key, "files": [_real(m) for m in members], "name": os.path.basename(first), "dir": os.path.dirname(key), "added": time.time(), "sounds": [], "sound_scan": False}
        CLIPS[sid] = c
        BY_KEY[key] = sid
        return c, True


def _recovered(p):
    """The relinked file of a clip whose recorded path is `p` (the DB resolver of the main app), else None. Never raises: the Player works without the database."""
    try:
        from . import relink
        return relink.recover_path(p)
    except Exception:
        return None


def open_paths(paths, recursive=False, play=False):
    added, existing, skipped, first = [], [], [], None
    for raw in paths or []:
        if not isinstance(raw, str) or not raw:
            continue
        p = _real(raw)
        if not os.path.exists(p):                      # an old recorded path of a clip that was relinked opens the relinked file
            rp = _recovered(p)
            if rp:
                p = _real(rp)
        try:
            if os.path.isdir(p):
                media = _list_media(p, recursive)
                groups = _group(media, p)[:MAX_FOLDER_CLIPS]
                if not groups:
                    skipped.append({"path": raw, "reason": "no playable clips in that folder"})
                for g in groups:
                    c, new = _new_clip(g)
                    (added if new else existing).append(c["id"])
                    first = first or c["id"]
            elif os.path.isfile(p):
                if os.path.splitext(p)[1].lower() not in VIDEO_EXT:
                    skipped.append({"path": raw, "reason": "not a video or RAW file type"})
                    continue
                if os.path.basename(p).startswith("._"):
                    skipped.append({"path": raw, "reason": "macOS resource fork file"})
                    continue
                c, new = _new_clip(_take_of_file(p))
                (added if new else existing).append(c["id"])
                first = first or c["id"]
            else:
                skipped.append({"path": raw, "reason": "not found"})
        except OSError as e:
            skipped.append({"path": raw, "reason": e.strerror or str(e)})
    for sid in added[:8]:
        try:
            ensure_probe(CLIPS[sid])
        except Exception:
            log.exception("probe")
    if play and first:
        STATE["current"] = first
    elif STATE["current"] is None and first:
        STATE["current"] = first
    _save()
    return {"ok": True, "added": [item(CLIPS[i]) for i in added if i in CLIPS], "existing": existing, "skipped": skipped, "current": STATE["current"]}


def _save():
    with _lock:
        items = [{"files": c["files"], "sounds": c["sounds"]} for c in CLIPS.values()]
        cur = STATE["current"]
    _jsave("player-playlist.json", {"session": SESSION, "items": items, "current": cur and CLIPS.get(cur, {}).get("key")})


def get_clip(sid):
    c = CLIPS.get(sid)
    if not c:
        raise KeyError("unknown standalone id")
    return c


# ---------------------------------------------------------------------------------------------------------------- probe
def _pkey(c):
    h = hashlib.sha1()
    for f in c["files"]:
        try:
            st = os.stat(f)
            h.update(("%s|%d|%d;" % (f, st.st_size, int(st.st_mtime))).encode())
        except OSError:
            h.update(f.encode())
    return h.hexdigest()[:20]


def _member_tech(path):
    t = meta.probe(path)
    fam = decoders.family(path, t)
    if fam in ("braw", "r3d", "arri"):
        from . import proxy
        t = proxy._tech_of(path, t, fam)
    return t, fam


def _frames(t):
    try:
        return max(1, int(round(float(t["duration"]) * float(t["fps"]))))
    except (KeyError, TypeError, ValueError):
        return None


def ensure_probe(c):
    if c.get("tech") is not None:
        return c
    pk = _pkey(c)
    pf = cache("probe", pk + ".json")
    try:
        with open(pf) as f:
            d = json.load(f)
        c.update(tech=d["tech"], fam=d["fam"], mtech=d["mtech"])
        return c
    except (OSError, ValueError, KeyError):
        pass
    if not os.path.isfile(c["files"][0]):
        rec = [_recovered(f) for f in c["files"]]
        if all(rec):                                   # the clip was relinked after this playlist entry was made: use the relinked files
            c["files"] = [_real(r) for r in rec]
        else:
            c.update(tech={}, fam="ffmpeg", mtech=[], missing=True)
            return c
    mt = []
    fam = "ffmpeg"
    members = c["files"][:1] if decoders.family(c["files"][0]) == "r3d" else c["files"]     # R3D: REDline reads the whole clip from _001 (segments are followed by the tool)
    for i, f in enumerate(members):
        try:
            t, fm = _member_tech(f)
        except Exception:
            log.exception("probe %s", f)
            t, fm = {}, decoders.family(f)
        if i == 0:
            fam = fm
        mt.append(t)
    tech = dict(mt[0])
    fr = [_frames(t) or 0 for t in mt]
    if len(mt) > 1 and fr and all(fr):
        tech["duration"] = sum(fr) / float(tech.get("fps") or 25)
    c.update(tech=tech, fam=fam, mtech=mt)
    try:
        with open(pf + ".tmp", "w") as f:
            json.dump({"tech": tech, "fam": fam, "mtech": mt}, f, default=str)
        os.rename(pf + ".tmp", pf)
    except OSError:
        pass
    return c


def needs_for(fam):
    dep = {"braw": "braw", "r3d": "redline", "arri": "art_cmd"}.get(fam)
    if not dep:
        return None
    try:
        from . import firstrun                                      # present once feature/first-run-api is merged
        g = firstrun.gate({"braw": "braw", "r3d": "r3d", "arri": "arri"}[fam])
        if g:
            return g
    except Exception:
        pass
    if decoders.can_decode(fam):
        return None
    sg = decoders.SIGNUPS.get(fam) or {}
    return {"error": "needs_decoder", "feature": fam, "dep": dep, "name": {"braw": "Blackmagic RAW SDK", "r3d": "REDline", "arri": "ART CMD"}[fam], "status": "missing", "required": False,
            "message": decoders.note_for(fam), "can_install": fam != "braw",
            "how": {"kind": "auto" if fam != "braw" else "link", "label": "Install", "url": sg.get("url")}}


def item(c):
    ensure_probe_light(c)
    t = c.get("tech")
    fam = c.get("fam")
    probing = t is None
    t = t or {}
    n = _frames(t)
    size = 0
    for f in c["files"]:
        try:
            size += os.path.getsize(f)
        except OSError:
            pass
    status = "missing" if c.get("missing") else ("ok" if probing or not fam or fam in ("ffmpeg",) or decoders.can_decode(fam) else "needs_decoder")
    return {"id": c["id"], "name": c["name"], "dir": c["dir"], "files": [{"name": os.path.basename(f), "size": _sz(f)} for f in c["files"]], "family": fam, "fps": t.get("fps"), "frames": n,
            "duration_s": t.get("duration"), "width": t.get("width"), "height": t.get("height"), "codec": t.get("codec"), "tc_start": t.get("timecode"), "camera": t.get("camera"), "reel": t.get("reel"),
            "size": size, "status": status, "needs": needs_for(fam) if status == "needs_decoder" else None, "thumb": "/api/standalone/%s/thumb" % c["id"], "probing": probing, "added": c["added"]}


def _sz(f):
    try:
        return os.path.getsize(f)
    except OSError:
        return None


_pool_lock = threading.Lock()
_pool_busy = set()


def ensure_probe_light(c):
    """Schedule the probe of an unprobed item in the background (the playlist answers at once)."""
    if c.get("tech") is not None:
        return
    with _pool_lock:
        if c["id"] in _pool_busy:
            return
        _pool_busy.add(c["id"])

    def run():
        try:
            ensure_probe(c)
        except Exception:
            log.exception("probe")
            c.update(tech={}, fam="ffmpeg", mtech=[])
        finally:
            with _pool_lock:
                _pool_busy.discard(c["id"])
    threading.Thread(target=run, daemon=True, name="standalone-probe").start()


def playlist_doc():
    with _lock:
        cs = list(CLIPS.values())
    return {"items": [item(c) for c in cs], "current": STATE["current"], "session": SESSION, "last_session_available": bool(LAST)}


# ---------------------------------------------------------------------------------------------------------------- the player document
def _proxy_path(c):
    return cache("proxy", _pkey(c), "player.mp4")


def _proxy_ready(c):
    p = _proxy_path(c)
    return p if os.path.isfile(p) and not _JOB_BUILDING.get(c["id"]) else None


_JOB_BUILDING = {}


def is_native(c):
    from . import proxy
    return len(c["files"]) == 1 and proxy.is_native(c["tech"], c["files"][0])


def probe_doc(c):
    t, fam = c["tech"], c["fam"]
    log_name, basis = luts.detect_log(t, fam, None)
    return {"container": t.get("container"), "codec": t.get("codec"), "profile": t.get("profile"), "pix_fmt": t.get("pix_fmt"), "color_range": t.get("color_range"), "color_space": t.get("color_space"),
            "color_transfer": t.get("transfer"), "color_primaries": t.get("primaries"), "bit_depth": t.get("bit_depth"), "bitrate": t.get("video_bps"), "camera": t.get("camera"), "lens": t.get("lens"),
            "iso": t.get("iso"), "shutter": t.get("shutter"), "wb": t.get("wb"), "reel": t.get("reel"), "tc_start": t.get("timecode"), "tc_source": "file" if t.get("timecode") else None,
            "audio_tracks": t.get("audio_tracks"), "raw_family": t.get("raw_family") or (fam if fam != "ffmpeg" else None), "log": {"name": log_name, "basis": basis}}


def play_doc(sid):
    c = ensure_probe(get_clip(sid))
    t, fam = c["tech"], c["fam"]
    base = "/api/standalone/%s" % sid
    log_name, basis = luts.detect_log(t, fam, None)
    baked = fam in luts.RAW_LOG
    frames = [_frames(x) or 0 for x in c["mtech"]]
    doc = {"clip_id": sid, "id": sid, "standalone": True, "job_id": None, "rel": c["name"], "name": c["name"], "path_name": c["name"], "status": "unsupported", "src": None, "kind": None, "fps": t.get("fps"),
           "tc_start": t.get("timecode"), "duration_frames": sum(frames) or None, "width": t.get("width"), "height": t.get("height"), "codec": t.get("codec"), "camera_log": log_name,
           "camera_log_basis": basis, "view_lut": None if baked else luts.lut_ref(log_name), "view_lut_baked": baked, "rec709": luts.is_rec709(t, log_name, baked), "audio": [], "chapters": [], "decoder_note": None, "on_other_mac": False,
           "location": "missing" if c.get("missing") else "here", "proxy_state": None, "frame_numbering": "0-based from the first frame of the take, chapters included", "family": fam,
           "can_build_proxy": False, "progress": None, "needs": None, "probe": probe_doc(c), "exports": [j for j in _jobs_for(sid)]}
    start = 0
    for f, n in zip(c["files"], frames):
        doc["chapters"].append({"file": os.path.basename(f), "start_frame": start, "frames": n})
        start += n
    if c.get("missing"):
        doc["decoder_note"] = "Media Offline. The file is no longer there (card ejected or moved)."
        doc.update(status="offline", offline={"reason": "File not found at %s" % (c["files"][0] if c.get("files") else c["name"]), "kind": "file", "drive": None, "expected": c["files"][0] if c.get("files") else None, "missing": [os.path.basename(f) for f in c.get("files") or []], "standalone": True})
        return doc
    pf = _proxy_ready(c)
    if is_native(c):
        doc.update(status="ready", kind="native", src=base + "/media", proxy_state="native")
    elif pf:
        pj = _ffprobe_quick(pf)
        doc.update(status="ready", kind="proxy", src=base + "/media", codec="h264", proxy_state="ready", width=pj.get("w") or doc["width"], height=pj.get("h") or doc["height"])
    elif fam in ("braw", "r3d", "arri") and not decoders.can_decode(fam):
        doc.update(status="needs_decoder", decoder_note=decoders.note_for(fam), signup=decoders.SIGNUPS.get(fam), needs=needs_for(fam))
    elif fam in ("canon_raw", "still_raw"):
        doc.update(status="unsupported", decoder_note=decoders.note_for(fam))
    elif _JOB_BUILDING.get(sid):
        doc.update(status="building", proxy_state="building", decoder_note="Making the playable proxy in the background.", progress=_JOB_BUILDING.get(sid, {}).get("pct"))
    elif sid in _PROXY_FAILED:
        doc.update(status="unsupported", proxy_state="failed", decoder_note=_PROXY_FAILED[sid], can_build_proxy=True)
    else:
        doc["can_build_proxy"] = True
        if db.get_setting("make_proxies", True):
            request_player_proxy(sid)
            doc.update(status="building", proxy_state="queued", decoder_note="Making the playable proxy in the background.")
        else:
            doc.update(status="unsupported", decoder_note="No proxy yet: make one (POST /api/standalone/%s/proxy)." % sid)
    doc["audio"] = audio_entries(c, doc)
    return doc


def _ffprobe_quick(p):
    from . import proxy
    pj = proxy._ffprobe_json(p)
    v = next((s for s in pj.get("streams", []) if s.get("codec_type") == "video"), {})
    return {"w": v.get("width"), "h": v.get("height")}


def media(sid, kind=None):
    from . import player
    c = ensure_probe(get_clip(sid))
    if c.get("missing"):
        return 404, {"error": "the file is no longer there"}
    pf = _proxy_ready(c)
    if kind != "proxy" and is_native(c):
        return player.FileBody(c["files"][0], player.CT.get(os.path.splitext(c["files"][0])[1].lower(), "application/octet-stream"))
    if pf and kind != "native":
        return player.FileBody(pf, "video/mp4")
    return 404, {"error": "nothing playable yet"}


def _member_for(c, f):
    start = 0
    mt = c["mtech"]
    for i, t in enumerate(mt):
        n = _frames(t) or 0
        if f < start + n or i == len(mt) - 1:
            return c["files"][i], mt[i], max(0, f - start)
        start += n
    return c["files"][0], mt[0], f


_flru = collections.OrderedDict()
_flock = threading.Lock()


def _lut_pre(c, lut):
    from . import dailies
    if not lut:
        return None, None
    log_name = luts.detect_log(c["tech"], c["fam"], None)[0]
    li = None
    if lut == "auto":
        li = luts.resolve({"on": True, "source": "auto"}, log_name)
    elif lut.startswith("lib-"):
        li = library_lut(lut)
    else:
        li = luts.resolve({"on": True, "source": "file", "file_id": lut}, log_name)
        if not li:
            return None, (404, "no such LUT")
    return (dailies.lut_filter(li) if li else None), None


def frame(sid, f, w, lut=None):
    return _frame_of(ensure_probe(get_clip(sid)), f, w, lut)


_peek_sem = threading.BoundedSemaphore(2)


def peek(path, f=None, w=240):
    """A JPEG of one frame of a media file WITHOUT opening it into the playlist (Quick Look thumbnails / previews). Only media files of known types; it returns a picture, never file bytes.
    Cached in the app folder; at most two decodes at once (Finder asks for a whole folder). -> (bytes, None) | (None, (code, text))."""
    if not isinstance(path, str) or not path:
        return None, (400, "path is needed")
    p = _real(path)
    if not _media_ok(p) or not os.path.isfile(p):
        return None, (404, "not a media file")
    w = max(32, min(int(w or 240), 1920))
    st = os.stat(p)
    key = hashlib.sha1(("%s|%d|%d|%s|%d" % (p, st.st_size, int(st.st_mtime), f, w)).encode()).hexdigest()[:20]
    cp = cache("peek", key + ".jpg")
    if os.path.isfile(cp):
        return open(cp, "rb").read(), None
    if not _peek_sem.acquire(timeout=20):
        return None, (503, "busy")
    try:
        c = {"id": "peek-" + key, "key": p, "files": [p], "name": os.path.basename(p), "dir": os.path.dirname(p), "sounds": [], "sound_scan": True}
        ensure_probe(c)
        total = sum(_frames(t) or 0 for t in c["mtech"]) or 1
        data, err = _frame_of(c, int(total * 0.1) if f is None else int(f), w, None)
        if data:
            with open(cp + ".tmp", "wb") as fh:
                fh.write(data)
            os.rename(cp + ".tmp", cp)
        return data, err
    finally:
        _peek_sem.release()


def _frame_of(c, f, w, lut=None):
    if c.get("missing"):
        return None, (404, "the file is no longer there")
    total = sum(_frames(t) or 0 for t in c["mtech"]) or None
    if f < 0 or (total and f >= total):
        return None, (416, "frame %d is outside the take (0 to %d)" % (f, (total or 1) - 1))
    pf = _proxy_ready(c)
    if pf:
        path, tech, fam, ff = pf, {"fps": c["tech"].get("fps")}, "ffmpeg", f
    else:
        path, tech, ff = _member_for(c, f)
        fam = decoders.family(path, tech)
        if not decoders.can_decode(fam):
            return None, (501, decoders.note_for(fam))
    if fam == "arri":
        w = max(int(w), 256)                                       # art-cmd renders no smaller than 256 px wide (measured: it refuses 240)
    pre, err = _lut_pre(c, lut)
    if err:
        return None, err
    try:
        key = (path, os.path.getmtime(path), ff, int(w), pre)
    except OSError:
        return None, (404, "the file is no longer there")
    with _flock:
        if key in _flru:
            _flru.move_to_end(key)
            return _flru[key], None
    ok, why = power.gate(light=False)
    if not ok and fam in ("braw", "r3d", "arri"):
        return None, (503, why)
    data, e = decoders.frame_jpeg(path, tech, ff, w, fam, pre=pre)
    if not data:
        return None, (500, e or "could not read that frame")
    with _flock:
        _flru[key] = data
        while len(_flru) > 48:
            _flru.popitem(last=False)
    return data, None


def thumb(sid, w=240):
    c = ensure_probe(get_clip(sid))
    if c.get("missing"):
        return 404, {"error": "the file is no longer there"}
    p = cache("thumbs", "%s-%d.jpg" % (_pkey(c), w))
    if not os.path.isfile(p):
        total = sum(_frames(t) or 0 for t in c["mtech"]) or 1
        data, err = frame(sid, int(total * 0.1), w, None)
        if not data:
            code = err[0] if err else 404
            return (404 if code == 500 else code), {"error": err[1] if err else "no thumbnail"}          # a file the decoder cannot read has no thumbnail (404), it is not a server error
        with open(p + ".tmp", "wb") as f:
            f.write(data)
        os.rename(p + ".tmp", p)
    return 200, open(p, "rb").read(), "image/jpeg", [("Cache-Control", "private, max-age=3600")]


# ---------------------------------------------------------------------------------------------------------------- LUTs (+ the user's own library)
def _settings_all():
    return _jload("player-settings.json", {})


def library_entries():
    d = _settings_all().get("lut_library_dir")
    out = []
    if not d or not os.path.isdir(d):
        return out
    for dp, dn, fn in os.walk(d):
        dn[:] = [x for x in dn if not x.startswith(".")][:50]
        for n in sorted(fn):
            if n.lower().endswith(".cube") and not n.startswith("._"):
                p = os.path.join(dp, n)
                lid = "lib-" + hashlib.sha1(p.encode()).hexdigest()[:8]
                dim, size = 3, 33
                try:
                    with open(p, errors="ignore") as f:
                        for line in f:
                            if line.startswith("LUT_1D_SIZE"):
                                dim, size = 1, int(line.split()[1]); break
                            if line.startswith("LUT_3D_SIZE"):
                                size = int(line.split()[1]); break
                except (OSError, ValueError, IndexError):
                    continue
                out.append({"id": lid, "name": os.path.splitext(n)[0], "group": "My LUTs", "input": None, "output": None, "dim": dim, "size": size, "source": "library", "path": p,
                            "url": "/api/standalone/CLIP/luts/%s.cube" % lid})
        if len(out) > 400:
            break
    return out


def library_lut(lid):
    e = next((x for x in library_entries() if x["id"] == lid), None)
    return {"id": lid, "name": e["name"], "path": e["path"], "dim": e["dim"], "size": e["size"]} if e else None


def luts_listing(sid):
    doc = luts.listing()
    lib = []
    for e in library_entries():
        e = dict(e)
        e.pop("path", None)
        e["url"] = e["url"].replace("CLIP", sid)
        lib.append(e)
    return {**doc, "luts": list(doc.get("luts", [])) + lib}


def lut_file(lid):
    if lid.startswith("lib-"):
        li = library_lut(lid)
        return li["path"] if li else None
    return luts.file_for(lid)


# ---------------------------------------------------------------------------------------------------------------- sound without a project
def _aid(path):
    return hashlib.sha1(path.encode()).hexdigest()[:10]


def _sound_info(p):
    from . import bwf
    info = bwf.read(p) if os.path.splitext(p)[1].lower() in (".wav", ".bwf") else {"ok": False}
    return info


def _video_start_seconds(c):
    t = c["tech"]
    if t.get("timecode") and t.get("fps"):
        return tcm.label_to_seconds(t["timecode"], t["fps"]), float(t.get("duration") or 0)
    return None, float(t.get("duration") or 0)


def scan_sound(c):
    """Candidates (read-only): the same-named WAV next to the file, other WAV / BWF in the same folder and its parent whose timecode overlaps the clip."""
    t = c["tech"]
    vs, vd = _video_start_seconds(c)
    stem = os.path.splitext(os.path.basename(c["files"][0]))[0].lower()
    dirs = [c["dir"]]
    par = os.path.dirname(c["dir"])
    if par and par != c["dir"] and os.path.isdir(par):
        dirs.append(par)
    out, seen, searched = [], set(), []
    for d in dirs:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        searched.append(d)
        for n in names:
            p = os.path.join(d, n)
            if os.path.splitext(n)[1].lower() not in AUDIO_EXT or n.startswith("._") or not os.path.isfile(p) or p in seen:
                continue
            seen.add(p)
            same = os.path.splitext(n)[0].lower() == stem and d == c["dir"]
            info = _sound_info(p)
            rate = (info.get("format") or {}).get("rate") if info.get("ok") else None
            ss = info.get("start_seconds") if info.get("ok") else None
            sd = info.get("duration") if info.get("ok") else None
            ent = {"aid": _aid(p), "name": n, "path": p, "kind": "camera_wav" if same else "recorder", "rate": rate, "channels": (info.get("format") or {}).get("channels") if info.get("ok") else None}
            if same:
                ent.update(method="tc", offset_samples=0, confidence=1.0, why="same name as the picture file, next to it (the camera's own WAV)")
            elif vs is not None and ss is not None and rate and sd and vd:
                lo, hi = max(vs, ss), min(vs + vd, ss + sd)
                if hi - lo > 0.5:
                    ent.update(method="tc", offset_samples=int(round((vs - ss) * rate)), confidence=round(min(1.0, (hi - lo) / vd), 2), why="its timecode overlaps the clip for %.1f s" % (hi - lo))
                else:
                    continue
            else:
                continue
            out.append(ent)
    return out, searched


def audio_entries(c, doc):
    base = "/api/standalone/%s" % c["id"]
    out = []
    t = c["tech"]
    if doc["status"] == "ready" and (t.get("audio") or t.get("audio_tracks")):
        out.append({"label": "Camera", "src": base + "/media", "kind": "camera", "offset_samples": 0, "sample_rate": t.get("audio_rate"), "channels": t.get("audio_channels")})
    if not c["sound_scan"]:
        c["sound_scan"] = True
        if _settings_all().get("sibling_sound", True):
            try:
                cands, searched = scan_sound(c)
                c["cands"], c["searched"] = cands, searched
                for e in cands:
                    if e["kind"] == "camera_wav" and not any(s["path"] == e["path"] for s in c["sounds"]):
                        c["sounds"].append({"path": e["path"], "offset_samples": e["offset_samples"], "method": e["method"], "kind": e["kind"], "confidence": e["confidence"]})
            except Exception:
                log.exception("sound scan")
    for s in c["sounds"]:
        if os.path.isfile(s["path"]):
            info = _sound_info(s["path"])
            out.append({"label": os.path.basename(s["path"]), "aid": _aid(s["path"]), "src": "%s/audio/%s" % (base, _aid(s["path"])), "kind": s.get("kind") or "recorder", "offset_samples": s.get("offset_samples", 0),
                        "method": s.get("method"), "method_raw": s.get("method"), "confidence": s.get("confidence"), "locked": s.get("method") == "manual",
                        "sample_rate": (info.get("format") or {}).get("rate"), "channels": (info.get("format") or {}).get("channels")})
    return out


def sound_doc(sid):
    c = ensure_probe(get_clip(sid))
    doc = {"status": "ready"}
    ents = [a for a in audio_entries(c, doc) if a.get("aid")]
    att = {a["aid"] for a in ents}
    cands = [{k: v for k, v in e.items() if k != "path"} for e in c.get("cands", []) if e["aid"] not in att]
    return {"attached": ents, "candidates": cands, "searched": c.get("searched", [])}


def attach_sound(sid, body):
    c = ensure_probe(get_clip(sid))
    p = body.get("path")
    if not p and body.get("aid"):
        e = next((x for x in c.get("cands", []) if x["aid"] == body["aid"]), None)
        if not e:
            raise ValueError("no such sound candidate")
        p = e["path"]
    if not isinstance(p, str):
        raise ValueError("path or aid is needed")
    p = _real(p)
    if os.path.splitext(p)[1].lower() not in AUDIO_EXT or not os.path.isfile(p):
        raise ValueError("that is not an audio file")
    cand = next((x for x in c.get("cands", []) if x["path"] == p), None)
    if cand:
        s = {"path": p, "offset_samples": cand["offset_samples"], "method": cand["method"], "kind": cand["kind"], "confidence": cand.get("confidence")}
    else:
        cc = {"tech": c["tech"], "dir": c["dir"], "files": c["files"]}
        info = _sound_info(p)
        vs, vd = _video_start_seconds(c)
        off, method = 0, "manual"
        if vs is not None and info.get("ok") and info.get("start_seconds") is not None and (info.get("format") or {}).get("rate"):
            off, method = int(round((vs - info["start_seconds"]) * info["format"]["rate"])), "tc"
        s = {"path": p, "offset_samples": off, "method": method, "kind": "recorder", "confidence": None}
    with _lock:
        c["sounds"] = [x for x in c["sounds"] if x["path"] != p] + [s]
    _save()
    return {"ok": True, "aid": _aid(p), "method": s["method"], "offset_samples": s["offset_samples"]}


def sound_offset(sid, body):
    c = get_clip(sid)
    s = next((x for x in c["sounds"] if _aid(x["path"]) == body.get("aid")), None)
    if not s:
        raise KeyError("not attached")
    s["offset_samples"] = int(body["offset_samples"])
    s["method"] = "manual"
    _save()
    return {"ok": True}


def sound_detach(sid, body):
    c = get_clip(sid)
    with _lock:
        c["sounds"] = [x for x in c["sounds"] if _aid(x["path"]) != body.get("aid")]
    _save()
    return {"ok": True}


def audio_file(sid, aid, track="mix"):
    from . import player, soundqc
    c = get_clip(sid)
    s = next((x for x in c["sounds"] if _aid(x["path"]) == aid), None)
    if not s or not os.path.isfile(s["path"]):
        return 404, {"error": "not attached"}
    p = s["path"]
    st = os.stat(p)
    dst = cache("audio", hashlib.sha1(("%s|%d|%d|%s" % (p, st.st_size, int(st.st_mtime), track)).encode()).hexdigest()[:20] + ".mp3")
    if not os.path.isfile(dst):
        info = _sound_info(p)
        if info.get("ok"):
            if not soundqc.preview(p, info, track, dst):
                return 500, {"error": "could not make a preview"}
        else:
            ff = decoders.ffmpeg()
            r = subprocess.run([ff, "-v", "error", "-y", "-i", p, "-vn", "-ac", "2", "-b:a", "160k", dst + ".tmp.mp3"], capture_output=True, timeout=600) if ff else None
            if not r or r.returncode != 0:
                return 500, {"error": "could not make a preview"}
            os.rename(dst + ".tmp.mp3", dst)
    return player.FileBody(dst, "audio/mpeg")


# ---------------------------------------------------------------------------------------------------------------- facts for the encoder (what dailies.source_facts finds in the DB)
def facts_for(c, path, tech=None):
    from . import dailies, proxy
    t0 = tech or meta.probe(path)
    fam = decoders.family(path, t0)
    t = proxy._tech_of(path, t0, fam)
    fr, ratio, reel_tag = None, None, None
    if fam == "ffmpeg" and decoders.ffprobe():
        pj = proxy._ffprobe_json(path)
        v = next((s for s in pj.get("streams", []) if s.get("codec_type") == "video"), {})
        try:
            ratio = Fraction(v.get("r_frame_rate") or "0/1") or None
        except (ValueError, ZeroDivisionError):
            ratio = None
        reel_tag = next((s.get("tags", {}).get("reel_name") for s in pj.get("streams", []) if (s.get("tags") or {}).get("reel_name")), None) or (pj.get("format", {}).get("tags") or {}).get("reel_name")
        if str(v.get("nb_frames") or "").isdigit():
            fr = int(v["nb_frames"])
        t = {**t, "width": v.get("width") or t.get("width"), "height": v.get("height") or t.get("height"), "pix_fmt": v.get("pix_fmt") or t.get("pix_fmt")}
    if fam == "braw":
        fr = (decoders.braw_info(path) or {}).get("frames")
    if fam in ("r3d", "arri"):
        ri = (decoders.r3d_info if fam == "r3d" else decoders.arri_info)(path) or {}
        fr = ri.get("frames")
        reel_tag = ri.get("reel")
        if ri.get("rate"):
            ratio = Fraction(ri["rate"][0], ri["rate"][1])
    fps = float(t.get("fps") or 25)
    if ratio is None:
        ratio = dailies._ratio(fps)
    fr = fr or _frames(t)
    stem = os.path.splitext(os.path.basename(path))[0]
    return {"job_id": -1, "rel": os.path.basename(path), "path": path, "meta": {"camera": {"label": t.get("camera") or ""}}, "tech": t, "fam": fam, "fps": fps, "ratio": ratio, "frames": fr,
            "tc": t.get("timecode"), "stem": stem, "reel": reel_tag or t.get("reel") or stem}


# ---------------------------------------------------------------------------------------------------------------- the worker: player proxies and exports, one at a time
_PROXY_FAILED = {}
COPYING = None                                # set by server.py: callable -> True while an offload copies on this Mac
_Q = collections.deque()
_Q_CV = threading.Condition()
JOBS = collections.OrderedDict()
BATTERY_WAIT_S = 60                           # how long the worker sleeps between looks at the battery while the floor holds an export back
COPY_WAIT_S = 5                               # a card is copying: look again soon (an offload is short and always wins)
JOBS_FILE = "player-exports.json"
KEEP_JOBS = 60
_worker = None
_cur = {"runner": None, "job": None}


def _ensure_worker():
    global _worker
    with _Q_CV:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, daemon=True, name="standalone-worker")
            _worker.start()


def request_player_proxy(sid):
    c = get_clip(sid)
    if _proxy_ready(c) or _JOB_BUILDING.get(sid):
        return {"state": "ready" if _proxy_ready(c) else "building"}
    _PROXY_FAILED.pop(sid, None)
    _JOB_BUILDING[sid] = {"pct": 0.0}
    with _Q_CV:
        _Q.append(("player", sid, None))
        _Q_CV.notify()
    _ensure_worker()
    return {"state": "queued"}


def _persist_jobs():
    """The export list survives a restart: written after every change of the list, small (the newest KEEP_JOBS)."""
    try:
        with _lock:
            rows = list(JOBS.values())[-KEEP_JOBS:]
            _jsave(JOBS_FILE, {"jobs": rows})
    except (OSError, TypeError, ValueError):
        log.warning("could not save the export list", exc_info=True)


def _load_jobs():
    """Server start: read the saved list. Anything that was queued, waiting or running when the app stopped is marked 'interrupted' (Retry runs it again), and the half-made
    work folders of those jobs are cleared. Nothing runs by itself after a restart."""
    from . import scratch
    JOBS.clear()
    with _Q_CV:
        _Q.clear()
    saved = _jload(JOBS_FILE, {}).get("jobs") or []
    for j in saved:
        if not isinstance(j, dict) or not isinstance(j.get("id"), str) or not re.match(r"^[0-9a-f]{10}$", j["id"]):
            continue
        if j.get("state") in ("queued", "waiting", "running"):
            j.update(state="interrupted", waiting=None, eta_s=None, reason="The app was closed before this export finished. Retry runs it again.")
            work = os.path.join(j.get("out_dir") or "", "dit-px-export-%s" % j["id"])
            try:
                if os.path.isdir(work):
                    for x in os.listdir(work):
                        try:
                            scratch.drop(os.path.join(work, x))
                        except (ValueError, OSError):
                            pass
                    scratch.drop_empty_dir(work)
            except (OSError, ValueError):
                pass
        JOBS[j["id"]] = j
    if saved:
        _persist_jobs()


def _requeue(j, front=False):
    """Put a job (failed / stopped / interrupted / waiting) back on the queue. After a restart its clip id is gone: the clip is opened again from its source path."""
    if j["clip_id"] not in CLIPS and j.get("src"):
        if not os.path.isfile(j["src"]):
            raise ValueError("the source file is no longer there")
        r = open_paths([j["src"]])
        got = [x["id"] for x in (r.get("added") or [])] + list(r.get("existing") or [])
        if not got:
            raise ValueError("the source file could not be opened again")
        j["clip_id"] = got[0]
    j.update(state="queued", reason=None, pct=0.0, finished=None, waiting=None)
    with _Q_CV:
        item = ("export", j["clip_id"], j["id"])
        try:
            _Q.remove(item)
        except ValueError:
            pass
        (_Q.appendleft if front else _Q.append)(item)
        _Q_CV.notify_all()
    _ensure_worker()
    _persist_jobs()


def start_now(jid):
    """"Start now": lifts the battery floor for this one export and moves it to the front. A running offload still wins."""
    j = JOBS.get(jid)
    if not j:
        raise KeyError("no such export")
    if j["state"] == "running":
        return {"ok": True}
    if j["state"] == "done":
        raise ValueError("that export is already done")
    j["override"] = True
    _requeue(j, front=True)
    return {"ok": True}


def _jobs_for(sid):
    return [_pub(j) for j in JOBS.values() if j["clip_id"] == sid]


def _pub(j):
    return {k: v for k, v in j.items() if k not in ("preset", "_files", "range_", "dir_", "sound_")}


def _work():
    from . import dailies
    while True:
        with _Q_CV:
            while not _Q:
                _Q_CV.wait(30)
            kind, sid, jid = _Q[0]
        ok, why = power.gate(light=False, override=bool(JOBS.get(jid, {}).get("override")))      # "Start now" lifts the battery floor for that one job
        copying = False
        if ok and COPYING and COPYING():                           # a running offload always wins (same rule as the DIT+ queue)
            ok, why, copying = False, "Waiting: a card is copying", True
        if not ok:
            if jid in JOBS:
                JOBS[jid].update(state="waiting", waiting=why)
            with _Q_CV:                                            # a long wait on battery (a timer wake-up every few seconds costs charge); Start now / Stop wake it at once
                _Q_CV.wait(COPY_WAIT_S if copying else BATTERY_WAIT_S)
            continue
        with _Q_CV:
            if not _Q or _Q[0] != (kind, sid, jid):
                continue
            _Q.popleft()
        try:
            if kind == "player":
                _do_player(sid)
            else:
                _do_export(jid)
        except dailies.Stopped:
            if jid in JOBS:
                JOBS[jid].update(state="stopped")
        except Exception as e:
            log.exception("standalone job")
            if kind == "player":
                _PROXY_FAILED[sid] = "the proxy could not be made (%s)" % type(e).__name__
                _JOB_BUILDING.pop(sid, None)
            elif jid in JOBS:
                JOBS[jid].update(state="failed", reason="%s" % e)
        if jid:
            _persist_jobs()


def _do_player(sid):
    from . import dailies
    c = ensure_probe(get_clip(sid))
    fam = c["fam"]
    out = _proxy_path(c)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    runner = dailies.Runner()
    preset = dailies.normalize(dailies.BUILTIN["player"])
    parts, err = [], None
    try:
        members = c["files"][:1] if fam == "r3d" else c["files"]
        for i, f in enumerate(members):
            tgt = out if len(members) == 1 else out[:-4] + ".c%d.mp4" % i
            facts = facts_for(c, f, c["mtech"][i] if i < len(c["mtech"]) else None)
            _cur.update(runner=runner, job=None)
            r = dailies.encode_clip(facts, preset, tgt, runner, verify=False)
            _JOB_BUILDING[sid] = {"pct": round((i + (runner.progress.get("pct") or 0) / 100.0) / len(members), 3)}
            if not r.get("ok"):
                err = r.get("reason") or "encode failed"
                break
            parts.append(tgt)
        if not err and len(parts) > 1:
            lst = out + ".list.txt"
            with open(lst, "w") as fh:
                for p in parts:
                    fh.write("file '%s'\n" % p.replace("'", "'\\''"))
            joined = out[:-4] + ".join.mp4"
            e2 = runner.run(None, [decoders.ffmpeg(), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", "-movflags", "+faststart", joined], None)
            dailies._unlink(lst)
            if e2:
                err = e2
            else:
                os.rename(joined, out)
    finally:
        for p in parts:
            if p != out:
                dailies._unlink(p)
        _cur.update(runner=None)
        _JOB_BUILDING.pop(sid, None)
        if err:
            dailies._unlink(out)
    if err:
        _PROXY_FAILED[sid] = err[-300:]


# ---------------------------------------------------------------------------------------------------------------- export
def dest_problem(out_dir, clip):
    """None when the folder may take an export of this clip, else a plain reason."""
    from . import guard
    if not isinstance(out_dir, str) or not out_dir.strip():
        return "choose a folder for the export"
    p = _real(out_dir)
    for f in clip["files"]:
        s = os.path.dirname(f)
        if p == s or p.startswith(s + os.sep):
            return "that is the clip's own folder: an export never goes next to the source"
    if p.startswith("/Volumes/") and guard.is_drive_copy(p.split("/")[2]):
        return guard.PROTECTED_DRIVE_TEXT
    for bad in ("/System", "/usr", "/bin", "/sbin", "/etc", "/private/var/db", "/Library", "/Applications", "/Volumes/Macintosh HD/System"):
        if p == bad or p.startswith(bad + os.sep):
            return "that is a system folder"
    parent = p if os.path.isdir(p) else os.path.dirname(p)
    if not os.path.isdir(parent):
        return "the folder's parent does not exist (an export makes at most one new folder)"
    root = None
    q = parent
    while True:
        if guard.is_mount_root(q):
            root = q
            break
        nq = os.path.dirname(q)
        if nq == q:
            break
        q = nq
    if p.startswith("/Volumes/"):
        top = "/" + "/".join(p.split("/")[1:3])
        if not os.path.ismount(top) and not guard.is_mount_root(top):
            return "that volume is not mounted"
        root = top
    if root and root != "/":
        if _is_card_root(root):
            return "that looks like a camera card: exports never go onto a card"
    for f in clip["files"]:                                        # the source's own card volume
        try:
            if os.stat(f).st_dev == os.stat(parent).st_dev:
                sroot = _mount_root(f)
                if sroot and sroot != "/" and _is_card_root(sroot):
                    return "that is the same card the clip is on"
        except OSError:
            pass
    if not os.access(parent, os.W_OK):
        return "that folder is not writable"
    return None


def _is_card_root(root):
    """Same positive test as the offload side (volumes.camera_family): a small root with a real camera layout (PRIVATE/M4ROOT, DCIM, BPAV ...) or RED/ARRI roll folders.
    A big drive that merely has a folder called Misc, Clip or Private is a normal drive."""
    from . import volumes
    return volumes.is_card_root(root)


def _mount_root(path):
    from . import guard
    q = os.path.dirname(os.path.realpath(path))
    while True:
        if guard.is_mount_root(q) or os.path.dirname(q) == q:
            return q
        q = os.path.dirname(q)


def preset_by_id(pid):
    from . import dailies
    b = dailies.BUILTIN.get(pid)
    if b and not b.get("internal"):
        return b
    return (_jload("player-presets.json", {}).get("custom") or {}).get(pid)


def resolve_preset(body):
    from . import dailies
    p = body.get("preset") if body.get("preset") is not None else _settings_all().get("default_preset") or "edit"
    if isinstance(p, str):
        base = preset_by_id(p)
        if not base:
            raise ValueError("no such preset")
    elif isinstance(p, dict):
        base = p
    else:
        raise ValueError("preset is an id or an object")
    m = copy.deepcopy(base)
    for k in ("codec", "res", "lut", "watermark", "audio", "tc_burn", "tc_track"):
        if k in body:
            m[k] = body[k]
    if m.get("audio") == "recorder":
        m["audio"] = "synced"
    pr = dailies.normalize(m)
    if pr["lut"].get("on") and pr["lut"].get("source") == "file" and str(pr["lut"].get("file_id") or "").startswith("lib-"):
        li = library_lut(pr["lut"]["file_id"])
        if not li:
            raise ValueError("that LUT is no longer in your library")
        e = luts.add_show(li["name"], open(li["path"], errors="ignore").read())        # a user's own LUT becomes a show LUT of the app (stored in the app data folder)
        pr["lut"]["file_id"] = e["id"]
    return pr


def submit_export(sid, body):
    c = ensure_probe(get_clip(sid))
    if c.get("missing"):
        raise ValueError("the file is no longer there")
    out_dir = body.get("out_dir") or _settings_all().get("export_dir") or os.path.expanduser(EXPORT_DEFAULT)
    why = dest_problem(out_dir, c)
    if why:
        raise ValueError(why)
    preset = resolve_preset(body)
    total = sum(_frames(t) or 0 for t in c["mtech"]) or None
    rng = None
    if body.get("in_frame") is not None or body.get("out_frame") is not None:
        a = int(body.get("in_frame") or 0)
        b = int(body["out_frame"]) if body.get("out_frame") is not None else (total or 1) - 1
        if a < 0 or b < a or (total and b >= total):
            raise ValueError("in / out are outside the take (0 to %d)" % ((total or 1) - 1))
        if len(c["files"]) > 1 and c["fam"] != "r3d":
            raise ValueError("an in/out range on a take made of several files is not supported yet: export the whole take")
        rng = (a, b - a + 1)
    jid = secrets.token_hex(5)
    name = (body.get("name") or "").strip()
    if name and re.search(r"[/\\:\x00]", name):
        raise ValueError("the name cannot hold / \\ or :")
    job = {"id": jid, "clip_id": sid, "name": c["name"], "state": "queued", "pct": 0.0, "eta_s": None, "out": [], "bytes": 0, "waiting": None, "verify": None, "reason": None, "started": None,
           "finished": None, "out_dir": _real(out_dir), "range": list(rng) if rng else None, "want_name": name or None, "preset": preset, "preset_name": preset.get("name"),
           "src": c["files"][0], "override": False}
    with _lock:
        JOBS[jid] = job
    _persist_jobs()
    with _Q_CV:
        _Q.append(("export", sid, jid))
        _Q_CV.notify()
    _ensure_worker()
    return _pub(job)


def _unique(d, base, ext):
    n, name = 1, base + ext
    while os.path.exists(os.path.join(d, name)):
        n += 1
        name = "%s-%d%s" % (base, n, ext)
    return os.path.join(d, name)


def _do_export(jid):
    from . import dailies
    j = JOBS[jid]
    c = ensure_probe(get_clip(j["clip_id"]))
    preset = j["preset"]
    out_dir = j["out_dir"]
    why = dest_problem(out_dir, c)                                  # first: nothing is made in a folder that is refused
    if why:
        j.update(state="failed", reason=why)
        return
    if not os.path.isdir(out_dir):
        os.mkdir(out_dir)                                           # one level, inside a folder that exists (checked when the job was made)
    work = os.path.join(out_dir, "dit-px-export-%s" % jid)          # our own scratch name (dit/scratch.py removes only these)
    os.mkdir(work)
    j.update(state="running", started=time.time(), waiting=None)
    runner = dailies.Runner()
    _cur.update(runner=runner, job=jid)
    ext = "." + dailies.ext_of(preset)
    members = c["files"][:1] if c["fam"] == "r3d" else c["files"]
    oks, last_reason = [], None
    try:
        for i, f in enumerate(members):
            facts = facts_for(c, f, c["mtech"][i] if i < len(c["mtech"]) else None)
            if j["range"]:
                s, n = j["range"]
                facts["range"] = (s, n)
                facts["frames"] = n
                if facts.get("tc") and facts.get("fps"):
                    facts["tc"] = meta.tc_add(facts["tc"], s / facts["fps"], facts["fps"]) or facts["tc"]
            if c["sounds"]:
                sp = c["sounds"][0]
                rate = (_sound_info(sp["path"]).get("format") or {}).get("rate") or 48000
                off = int(sp.get("offset_samples") or 0) + (int(round(j["range"][0] / facts["fps"] * rate)) if j["range"] else 0)
                facts["sound"] = (sp["path"], off, int(rate), os.path.basename(sp["path"]))
            tgt = os.path.join(work, facts["stem"] + ext)
            r = dailies.encode_clip(facts, preset, tgt, runner, verify=True)
            j.update(pct=round(100.0 * (i + (runner.progress.get("pct") or 100 if r else 0) / 100.0) / len(members), 1), verify=r.get("verify"))
            if not r.get("ok") or not os.path.isfile(tgt):
                last_reason = r.get("reason") or "encode failed"
                continue
            base = j["want_name"] if (j["want_name"] and len(members) == 1) else facts["stem"]
            final = _unique(out_dir, base, ext)
            os.rename(tgt, final)
            oks.append(final)
            j["out"] = oks[:]
            j["bytes"] = sum(os.path.getsize(x) for x in oks)
    finally:
        _cur.update(runner=None, job=None)
        try:
            from . import scratch
            for x in os.listdir(work):
                dailies._unlink(os.path.join(work, x))
            scratch.drop_empty_dir(work)
        except Exception:
            pass
    if oks and not last_reason:
        j.update(state="done", pct=100.0, finished=time.time())
    else:
        j.update(state="failed", reason=last_reason or "nothing was made", finished=time.time())


def stop_job(jid):
    j = JOBS.get(jid)
    if not j:
        raise KeyError("no such export")
    if j["state"] == "queued" or j["state"] == "waiting":
        with _Q_CV:
            try:
                _Q.remove(("export", j["clip_id"], jid))
            except ValueError:
                pass
        j.update(state="stopped", waiting=None)
        with _Q_CV:
            _Q_CV.notify_all()
        _persist_jobs()
    elif j["state"] == "running" and _cur["job"] == jid and _cur["runner"]:
        _cur["runner"].stop()
    return {"ok": True}


def exports_doc():
    for j in JOBS.values():
        r = _cur["runner"]
        if j["state"] == "running" and _cur["job"] == j["id"] and r:
            p = r.progress.get("pct")
            if p is not None:
                j["pct"] = round(float(p), 1)
    return {"jobs": [_pub(j) for j in JOBS.values()], "paused": False, "power": power.status()}


def reveal(jid):
    j = JOBS.get(jid)
    if not j or not j["out"]:
        raise KeyError("nothing to reveal")
    p = j["out"][-1]
    if not os.path.isfile(p):
        raise KeyError("the file is gone")
    if os.environ.get("DIT_NO_GUI_OPEN"):   # tests/sandboxes: never pop Finder on his screen (2026-11-08)
        return {"ok": True, "skipped": "DIT_NO_GUI_OPEN"}
    subprocess.Popen(["/usr/bin/open", "-R", p])
    return {"ok": True}


# ---------------------------------------------------------------------------------------------------------------- settings and presets (per Mac)
EXPORT_DEFAULT = os.environ.get("DIT_PLAYER_EXPORT_DEFAULT") or os.path.join("~", "Movies", "2T5 DIT+")      # 2T5 Player+ sets its own (~/Movies/2T5 Player+), outside its data folder
DEFAULT_SETTINGS = {"export_dir": EXPORT_DEFAULT, "default_preset": "edit", "lut_library_dir": "", "default_lut": "auto", "zebra": {"hi_pct": 95, "lo_pct": 5},
                    "false_color": {"scale": "ire", "clip_pct": 99}, "overlays": ["tc", "clip_name"], "sibling_sound": True, "theme": "system"}
SHARED = ("show_lut_id", "make_proxies")


def settings_doc():
    s = {**copy.deepcopy(DEFAULT_SETTINGS), **_settings_all()}
    s["export_dir"] = os.path.expanduser(s["export_dir"])
    s["power_saver"] = power.settings()
    s["make_proxies"] = bool(db.get_setting("make_proxies", True))
    sh = db.get_setting("show_lut_id", "")
    if sh and s.get("default_lut") in (None, "auto"):
        s["default_lut"] = sh
    from . import filetypes
    s["open_raw_by_default"] = bool(filetypes.state().get("enabled"))
    return s


def set_settings(body):
    cur = _settings_all()
    for k, v in body.items():
        if k == "export_dir":
            if not isinstance(v, str) or not v.strip():
                raise ValueError("export_dir is a folder path")
            cur[k] = v
        elif k == "default_preset":
            if not (isinstance(v, str) and preset_by_id(v)):
                raise ValueError("no such preset")
            cur[k] = v
        elif k == "lut_library_dir":
            if v and not (isinstance(v, str) and os.path.isdir(_real(v))):
                raise ValueError("that LUT folder does not exist")
            cur[k] = _real(v) if v else ""
        elif k == "default_lut":
            if not isinstance(v, str):
                raise ValueError("default_lut is auto, none or a LUT id")
            cur[k] = v
        elif k == "zebra":
            hi, lo = float(v["hi_pct"]), float(v["lo_pct"])
            if not (50 <= hi <= 100 and 0 <= lo <= 50):
                raise ValueError("zebra hi_pct is 50..100 and lo_pct 0..50")
            cur[k] = {"hi_pct": hi, "lo_pct": lo}
        elif k == "false_color":
            if v.get("scale") not in ("ire", "arri", "red") or not 50 <= float(v.get("clip_pct", 99)) <= 100:
                raise ValueError("false_color is {scale: ire|arri|red, clip_pct: 50..100}")
            cur[k] = {"scale": v["scale"], "clip_pct": float(v.get("clip_pct", 99))}
        elif k == "overlays":
            if not (isinstance(v, list) and len(v) <= 24 and all(isinstance(x, str) and len(x) <= 24 for x in v)):
                raise ValueError("overlays is a list of up to 24 short names")
            cur[k] = v
        elif k == "sibling_sound":
            cur[k] = bool(v)
        elif k == "theme":
            if v not in ("system", "light", "dark"):
                raise ValueError("theme is system, light or dark")
            cur[k] = v
        elif k == "power_saver":
            power.set_settings(on=v.get("on"), auto=v.get("auto"), floor_pct=v.get("floor_pct"))
        elif k == "make_proxies":
            db.set_setting("make_proxies", bool(v))
        elif k == "open_raw_by_default":
            from . import filetypes
            filetypes.set_enabled(bool(v))
        else:
            raise ValueError("unknown setting: %s" % k)
    _jsave("player-settings.json", cur)
    return settings_doc()


def presets_doc():
    from . import dailies
    d = _jload("player-presets.json", {})
    b = [{**dailies.normalize(v), "id": k, "builtin": True} for k, v in dailies.BUILTIN.items() if not v.get("internal")]
    cu = [{**dailies.normalize(v), "id": k, "builtin": False} for k, v in (d.get("custom") or {}).items()]
    return {"builtin": b, "custom": cu, "last_used": d.get("last_used"), "default": _settings_all().get("default_preset", "edit")}


def preset_save(body):
    from . import dailies
    name = str(body.get("name") or "").strip()[:60]
    if not name:
        raise ValueError("a preset needs a name")
    q = dailies.normalize({**(body.get("preset") or {}), "name": name})
    pid = "u-" + (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "preset")[:36]
    d = _jload("player-presets.json", {})
    cu = d.setdefault("custom", {})
    if any(v.get("name", "").lower() == name.lower() and k != pid for k, v in cu.items()):
        raise ValueError("a preset with that name exists")
    q["id"] = pid
    cu[pid] = q
    _jsave("player-presets.json", d)
    return {"ok": True, "preset": {**q, "builtin": False}}


def preset_delete(body):
    d = _jload("player-presets.json", {})
    pid = body.get("id")
    if pid not in (d.get("custom") or {}):
        raise ValueError("only presets made here can be deleted (built-in presets stay)")
    del d["custom"][pid]
    if d.get("last_used") == pid:
        d["last_used"] = None
    _jsave("player-presets.json", d)
    return {"ok": True}


def preset_last(body):
    pid = body.get("id")
    if not (isinstance(pid, str) and preset_by_id(pid)):
        raise ValueError("no such preset")
    d = _jload("player-presets.json", {})
    d["last_used"] = pid
    _jsave("player-presets.json", d)
    return {"ok": True}


# ---------------------------------------------------------------------------------------------------------------- playlist changes
def playlist_set(body):
    with _lock:
        order = [i for i in (body.get("order") or []) if i in CLIPS]
        rest = [i for i in CLIPS if i not in order]
        new = collections.OrderedDict((i, CLIPS[i]) for i in order + rest)
        CLIPS.clear(); CLIPS.update(new)
        if body.get("current") in CLIPS:
            STATE["current"] = body["current"]
    _save()
    return playlist_doc()


def playlist_remove(body):
    with _lock:
        for i in body.get("ids") or []:
            c = CLIPS.pop(i, None)
            if c:
                BY_KEY.pop(c["key"], None)
        if STATE["current"] not in CLIPS:
            STATE["current"] = next(iter(CLIPS), None)
    _save()
    return playlist_doc()


def playlist_clear():
    with _lock:
        CLIPS.clear(); BY_KEY.clear(); STATE["current"] = None
    _save()
    return playlist_doc()


def last_doc():
    out = []
    for i in LAST:
        f = i["files"][0]
        out.append({"name": os.path.basename(f), "dir": os.path.dirname(f), "files": len(i["files"]), "exists": os.path.isfile(f)})
    return {"items": out}


def restore_last():
    paths = [i["files"][0] for i in LAST if i["files"] and os.path.isfile(i["files"][0])]
    r = open_paths(paths)
    by = {i["files"][0]: i for i in LAST}
    for c in CLIPS.values():
        s = by.get(c["files"][0])
        if s and not c["sounds"]:
            c["sounds"] = [x for x in (s.get("sounds") or []) if os.path.isfile(x.get("path", ""))]
    _save()
    return r


def info_doc():
    tot = 0
    try:
        for dp, dn, fn in os.walk(appdir("standalone")):
            for n in fn:
                try:
                    tot += os.path.getsize(os.path.join(dp, n))
                except OSError:
                    pass
    except OSError:
        pass
    from . import filetypes
    return {"version": 1, "player_bundle": filetypes.PLAYER_ID, "cache_dir": appdir("standalone"), "cache_bytes": tot, "token": "ok"}


# ---------------------------------------------------------------------------------------------------------------- dispatcher
_ID = r"([0-9a-f]{16})"


def dispatch(method, rest, q, body, h):
    """rest = the path after /api/standalone/. -> (code, body[, ctype, headers]) | player.FileBody | dict."""
    bad = gate(h)
    if bad:
        return bad
    from . import filetypes
    r = rest
    if not r or r != r.strip("/") or "//" in r or any(seg in (".", "..") for seg in r.split("/")) or "\\" in r:
        return 404, {"error": "no such standalone address"}          # the Player shell matches exact strings; the service must read the same plain form, never a stripped variant
    try:
        if method == "GET":
            if r == "playlist": return playlist_doc()
            if r == "playlist/last": return last_doc()
            if r == "info": return info_doc()
            if r == "peek":
                data, err = peek(q.get("path"), q.get("f"), q.get("w") or 240)
                if err: return (404 if err[0] == 500 else err[0]), {"error": err[1]}
                return 200, data, "image/jpeg"
            if r == "settings": return settings_doc()
            if r == "presets": return presets_doc()
            if r == "exports": return exports_doc()
            if r == "finder-open": return filetypes.state()
            if r == "decoders":
                from . import meta as _m
                gates = {}
                for fam in ("braw", "r3d", "arri"):
                    gates[fam] = needs_for(fam)
                return {"decoders": decoders.status(), "gates": gates}
            m = re.match(r"^" + _ID + r"/(.+)$", r)
            if m:
                sid, sub = m.groups()
                get_clip(sid)
                if sub == "play": return play_doc(sid)
                if sub == "media": return media(sid, q.get("kind"))
                if sub == "frame":
                    try: f = int(q["f"]); w = int(q.get("w") or 640)
                    except (KeyError, ValueError): return 400, {"error": "f (frame number) and w (pixels) are whole numbers"}
                    data, err = frame(sid, f, w, q.get("lut"))
                    if err: return err[0], {"error": err[1]}
                    return 200, data, "image/jpeg"
                if sub == "thumb": return thumb(sid, max(32, min(int(q.get("w") or 240), 640)))
                if sub == "luts": return luts_listing(sid)
                mm = re.match(r"^luts/([A-Za-z0-9_.-]+)\.cube$", sub)
                if mm:
                    p = lut_file(mm.group(1))
                    if not p: return 404, {"error": "no such LUT"}
                    return 200, open(p, "rb").read(), "text/plain; charset=utf-8"
                if sub == "sound": return sound_doc(sid)
                mm = re.match(r"^audio/([0-9a-f]{10})$", sub)
                if mm: return audio_file(sid, mm.group(1), q.get("track") or "mix")
                if sub == "exports": return {"jobs": _jobs_for(sid)}
        else:
            if r == "open": return open_paths(body.get("paths"), bool(body.get("recursive")), bool(body.get("play")))
            if r == "playlist": return playlist_set(body)
            if r == "playlist/remove": return playlist_remove(body)
            if r == "playlist/clear": return playlist_clear()
            if r == "playlist/restore": return restore_last()
            if r == "settings": return set_settings(body)
            if r == "presets": return preset_save(body)
            if r == "presets/delete": return preset_delete(body)
            if r == "presets/last": return preset_last(body)
            if r == "finder-open": return filetypes.set_enabled(bool(body.get("enabled")))
            if r == "export":
                jobs = []
                for i in body.get("ids") or []:
                    jobs.append(submit_export(i, body))
                if not jobs: raise ValueError("ids is a list of playlist ids")
                return {"ok": True, "jobs": jobs}
            m = re.match(r"^exports/([0-9a-f]{10})/(stop|retry|remove|reveal|start-now)$", r)
            if m:
                jid, act = m.groups()
                if act == "stop": return stop_job(jid)
                if act == "reveal": return reveal(jid)
                if act == "start-now": return start_now(jid)
                if act == "remove":
                    if JOBS.get(jid, {}).get("state") == "running": raise ValueError("stop it first")
                    with _Q_CV:
                        j0 = JOBS.pop(jid, None)
                        if j0:
                            try: _Q.remove(("export", j0["clip_id"], jid))
                            except ValueError: pass
                    _persist_jobs(); return {"ok": True}
                j = JOBS.get(jid)
                if not j: raise KeyError("no such export")
                if j["state"] not in ("failed", "stopped", "interrupted"): raise ValueError("only a failed, stopped or interrupted export can be retried")
                _requeue(j)
                return {"ok": True}
            m = re.match(r"^" + _ID + r"/(.+)$", r)
            if m:
                sid, sub = m.groups()
                get_clip(sid)
                if sub == "proxy": return {"ok": True, **request_player_proxy(sid)}
                if sub == "export": return {"ok": True, "job": submit_export(sid, body)}
                if sub == "sound": return attach_sound(sid, body)
                if sub == "sound/offset": return sound_offset(sid, body)
                if sub == "sound/detach": return sound_detach(sid, body)
                if sub == "luts":
                    e = luts.add_show(body.get("name"), body.get("cube") or "")
                    if body.get("make_default"): db.set_setting("show_lut_id", e["id"])
                    return {"ok": True, "lut": e}
    except KeyError as e:
        return 404, {"error": "unknown standalone id" if "standalone id" in str(e) else str(e).strip("'\"")}, "application/json", [("X-DIT-Standalone-Unknown", "1")] if "standalone id" in str(e) else []
    except (ValueError, OSError) as e:
        return 400, {"error": str(e)}
    return 404, {"error": "not found"}
