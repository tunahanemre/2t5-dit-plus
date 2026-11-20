"""The /api/sp/* routes of 2T5 SYNC+ (docs/SYNCPLUS-API.md). Token + loopback checked once in dispatch(); the page never sees the token (the Go shell proxy adds it)."""
from __future__ import annotations
import hashlib, os, re, subprocess, urllib.parse
from . import avsync, config, db, meta, multicam, names, proxy, slate as slatem, syncexport, synclanes, syncmedia, syncplus
from . import VERSION

ROUTES = []


def rt(method, pattern):
    def deco(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn))
        return fn
    return deco


class _Err(Exception):
    pass


def dispatch(method, rest, q, body, h):
    g = syncplus.gate(h)
    if g:
        return g
    for m, rx, fn in ROUTES:
        if m != method:
            continue
        mt = rx.match(rest)
        if mt:
            try:
                return fn(*mt.groups(), q=q, body=body, h=h)
            except (syncplus.Refused, synclanes.Refused, syncexport.Refused) as e:
                return e.code, {"error": str(e)}
            except names.NameError_ as e:
                return e.code, {"ok": False, "error": str(e)}
    return 404, {"error": "not found"}


def _sid(q, body):
    return syncplus.need_session((body or {}).get("session") if (body or {}).get("session") is not None else q.get("session"))


def _key(k):
    j, _, rel = urllib.parse.unquote(k).partition("|")
    if not j.isdigit() or not rel:
        raise ValueError("a clip key is <job>|<path>")
    return int(j), rel


def _clip(k):
    jid, rel = _key(k)
    r = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (jid, rel))
    if not r:
        raise syncplus.Refused("No such clip", 404)
    import json
    return jid, rel, json.loads(r["meta_json"] or "{}")


# ---------------------------------------------------------------------------------------------------------------- info / sessions / settings
@rt("GET", "info")
def _info(q, body, h):
    return {"product": "2T5 SYNC+", "version": VERSION, **syncplus.health(), "data_dir": syncplus.folder()}


@rt("GET", "sessions")
def _sessions(q, body, h):
    return syncplus.sessions(q.get("removed") == "1")


@rt("POST", "sessions")
def _sessions_new(q, body, h):
    return syncplus.new_session(body.get("name"))


@rt("POST", "sessions/(\\d+)/(rename|remove|restore|open)")
def _session_verb(sid, verb, q, body, h):
    if verb == "rename":
        return syncplus.rename_session(int(sid), body.get("name"))
    if verb == "open":
        return syncplus.open_session(int(sid))
    return syncplus.set_removed(int(sid), verb == "remove")


@rt("GET", "settings")
def _settings(q, body, h):
    return syncplus.settings_get()


@rt("POST", "settings")
def _settings_set(q, body, h):
    return syncplus.settings_set(body)


# ---------------------------------------------------------------------------------------------------------------- adding
@rt("POST", "add")
def _add(q, body, h):
    return syncplus.add(body.get("session"), body.get("paths"), body.get("target") or "auto", bool(body.get("confirm_drive_mirror")), body.get("after_track"), body.get("pos"), body.get("devices"))


@rt("GET", "added")
def _added(q, body, h):
    return {"batches": syncplus.added_batches(_sid(q, {}))}


@rt("POST", "added")
def _added_set(q, body, h):
    """Direct hide / restore of one add (the Undo button does the same through sp_log). Nothing is deleted."""
    pid = _sid(q, body)
    n = syncplus.set_batch_hidden(pid, str(body.get("batch") or ""), bool(body.get("hidden", True)))
    return {"ok": True, "files": n, "message": "Removed from SYNC+ only. Your files are not touched." if body.get("hidden", True) else "Files restored."}


@rt("GET", "batch/([^/]+)")
def _batch(bid, q, body, h):
    return syncplus.batch_doc(bid)


@rt("POST", "refresh")
def _refresh(q, body, h):
    return syncplus.refresh(body.get("session"))


# ---------------------------------------------------------------------------------------------------------------- lanes
@rt("GET", "lanes")
def _lanes(q, body, h):
    return synclanes.lanes(_sid(q, {}))


@rt("GET", "takes")
def _takes(q, body, h):
    return synclanes.takes_payload(_sid(q, {}), int(q["day_id"]) if q.get("day_id") else None)


@rt("POST", "track")
def _track(q, body, h):
    return synclanes.track_action(_sid(q, body), body, "sp")


@rt("GET", "undo")
def _undo_state(q, body, h):
    return synclanes.undo_state(_sid(q, {}))


@rt("POST", "undo")
def _undo(q, body, h):
    return synclanes.undo(_sid(q, body), bool(body.get("redo")))


@rt("POST", "media-mode")
def _media_mode(q, body, h):
    _sid(q, body)
    return syncplus.settings_set({"media_mode": body.get("mode")}) and {"ok": True, "mode": db.get_setting("media_mode", "raw")}


@rt("POST", "dailies/treat")
def _dailies_treat(q, body, h):
    pid = _sid(q, body)
    c = body.get("clip") or {}
    jid, rel = int(c["job_id"]), c["rel"]
    if body.get("as") == "picture":
        db.run("UPDATE sp_dailies SET state='picture' WHERE project_id=? AND job_id=? AND rel=?", (pid, jid, rel))
        return {"ok": True, "message": "Treated as picture."}
    o = body.get("of") or {}
    path = avsync.media_path(jid, rel)
    if not path:
        raise ValueError("that file is not in this session")
    db.run("INSERT OR REPLACE INTO sp_dailies(project_id,job_id,rel,path,size,state) VALUES(?,?,?,?,?,'attached')", (pid, int(o["job_id"]), o["rel"], path, os.path.getsize(path)))
    return {"ok": True, "message": "Treated as dailies of %s." % os.path.basename(o["rel"])}


# ---------------------------------------------------------------------------------------------------------------- clip preview
@rt("GET", "clip/([^/]+)/play")
def _play(k, q, body, h):
    jid, rel, m = _clip(k)
    mode = db.get_setting("media_mode", "raw")
    t = m.get("technical") or {}
    d = syncmedia.dailies_for(jid, rel) if mode == "dailies" else None
    ok = bool(d) and syncmedia.usable(t, d)[0]
    fallback = mode == "dailies" and not ok
    p = d if ok else avsync.media_path(jid, rel)
    if not p:
        return 404, {"error": "That file is offline."}
    from . import proxy
    kind = avsync.kind_of(m)
    qk = urllib.parse.quote("%d|%s" % (jid, rel), safe="")
    ext = os.path.splitext(p)[1].lower()
    if kind == "sound":
        playable = ext in CT
    elif ok:
        playable = ext in (".mp4", ".mov", ".m4v")                           # dailies dropped in for review: tried as they are
    else:
        playable = proxy.is_native(t, p)                                     # the original, only if a browser can play it as it is (no transcode is made here)
    msg = "No dailies for this clip: playing RAW." if fallback else ""
    if not playable:
        msg = (msg + " " if msg else "") + ("This file cannot play in the window. Showing a still frame." if kind == "video" else "This sound file cannot play in the window.")
    return {"url": "/api/sp/clip/%s/media" % qk if playable else None, "poster": "/api/sp/clip/%s/frame?t=0&w=640" % qk if kind == "video" else None, "audio": "/api/sp/clip/%s/audio" % qk if kind == "sound" else None,
            "kind": kind, "mode": "dailies" if ok else "raw", "fallback": fallback, "playable": bool(playable), "read_only": True, "file": os.path.basename(p), "message": msg}


CT = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".wav": "audio/wav", ".bwf": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aif": "audio/aiff", ".aiff": "audio/aiff", ".flac": "audio/flac"}


@rt("GET", "clip/([^/]+)/media")
def _media(k, q, body, h):
    from . import player
    jid, rel, m = _clip(k)
    mode = db.get_setting("media_mode", "raw")
    d = syncmedia.dailies_for(jid, rel) if mode == "dailies" else None
    p = d if d and syncmedia.usable(m.get("technical") or {}, d)[0] else avsync.media_path(jid, rel)
    if not p:
        return 404, {"error": "That file is offline."}
    return player.FileBody(p, CT.get(os.path.splitext(p)[1].lower(), "application/octet-stream"))


@rt("GET", "clip/([^/]+)/frame")
def _frame(k, q, body, h):
    from . import player
    jid, rel, m = _clip(k)
    fps = float((m.get("technical") or {}).get("fps") or 25)
    f = int(round(float(q.get("t") or 0) * fps))
    data, err = player.frame(proxy.clip_id(jid, rel), f, int(q.get("w") or 640), None)
    if err:
        return err[0], {"error": err[1]}
    return 200, data, "image/jpeg"


@rt("GET", "clip/([^/]+)/thumb")
def _thumb(k, q, body, h):
    jid, rel = _key(k)
    from . import relink
    if relink.is_offline(jid, rel):
        return 200, relink.offline_svg(), "image/svg+xml"
    c = db.one("SELECT thumb FROM clip WHERE job_id=? AND rel=?", (jid, rel))
    if not c or not c["thumb"] or not os.path.isfile(c["thumb"]):
        return 404, {"error": "no thumbnail"}
    return h._validated(c["thumb"], os.stat(c["thumb"]), "image/png" if c["thumb"].lower().endswith(".png") else "image/jpeg")


@rt("GET", "clip/([^/]+)/peaks")
def _peaks(k, q, body, h):
    """The sound bar's waveform: min / max per bin per channel for the window the lanes show (dit/peaks.py)."""
    from . import bwf, peaks
    jid, rel = _key(k)
    p = avsync.media_path(jid, rel)
    if not p:
        return 404, {"error": "That file is offline."}
    try:
        return 200, peaks.window(p, bwf.read(p), float(q.get("t0") or 0), float(q.get("t1") or 1e9), int(q.get("n") or 600))
    except ValueError as e:
        return 404, {"error": str(e)}


@rt("GET", "clip/([^/]+)/filmstrip")
def _filmstrip(k, q, body, h):
    """The video bar's pictures: the cached filmstrip (dit/filmstrip.py) with its frame URLs on this service's own route."""
    from . import filmstrip
    jid, rel = _key(k)
    try:
        r = filmstrip.status(proxy.clip_id(jid, rel), q.get("n") or 24)
    except KeyError:
        return 404, {"error": "no such clip"}
    qk = urllib.parse.quote("%d|%s" % (jid, rel), safe="")
    for f in r.get("frames") or []:
        f["url"] = "/api/sp/clip/%s/filmstrip/%s" % (qk, f["url"].rsplit("/", 1)[-1])
    return 200, r


@rt("GET", "clip/([^/]+)/filmstrip/(\\d+)\\.jpg")
def _filmstrip_frame(k, idx, q, body, h):
    from . import filmstrip
    jid, rel = _key(k)
    from . import relink
    if relink.is_offline(jid, rel):
        return 200, relink.offline_svg(), "image/svg+xml"
    try:
        p = filmstrip.frame_file(proxy.clip_id(jid, rel), int(idx))
    except KeyError:
        p = None
    if not p:
        return 404, {"error": "no such frame (not cut yet)"}
    return h._validated(p, os.stat(p), "image/jpeg")


@rt("GET", "clip/([^/]+)/audio")
def _audio(k, q, body, h):
    jid, rel, m = _clip(k)
    p = avsync.media_path(jid, rel)
    track = q.get("track") or "mix"
    if not p or not (track == "mix" or track.isdigit()):
        return 404, {"error": "That file is offline."}
    dst = os.path.join(config.path("thumbs", str(jid)), "preview-%s-%s.mp3" % (hashlib.sha1(rel.encode()).hexdigest()[:12], track))
    if not os.path.isfile(dst):
        ff = meta.tool("ffmpeg")
        if not ff:
            return 404, {"error": "the media reader is not installed"}
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        af = [] if track == "mix" else ["-af", "pan=mono|c0=c%d" % (int(track) - 1)]
        r = subprocess.run([ff, "-nostdin", "-v", "error", "-y", "-i", p, "-vn"] + af + ["-b:a", "128k", dst + ".tmp.mp3"], capture_output=True, timeout=600)
        if r.returncode != 0:
            return 404, {"error": "cannot play that"}
        os.rename(dst + ".tmp.mp3", dst)
    from . import player
    return player.FileBody(dst, "audio/mpeg")


# ---------------------------------------------------------------------------------------------------------------- multicam, names, hand sync (session-scoped copies of the DIT+ contracts)
def _pb(q, body):
    return _sid(q, body)


@rt("GET", "mc/groups")
def _mc_groups(q, body, h):
    return multicam.groups_payload(_pb(q, {}), int(q["day_id"]) if q.get("day_id") else None)


@rt("POST", "mc/(regroup|split|nudge|rename|release)")
def _mc(verb, q, body, h):
    _pb(q, body)
    if verb == "regroup":
        return multicam.regroup(body.get("members"), body.get("anchor"), body.get("name"), "owner", "page")
    if verb == "split":
        return multicam.split(body["gid"], int(body["vjob"]), body["vrel"], "owner", "page")
    if verb == "nudge":
        return multicam.nudge(body["gid"], int(body["vjob"]), body["vrel"], body.get("delta_frames"), body.get("delta_samples"), body.get("set_samples"), "owner", "page")
    if verb == "rename":
        return multicam.rename(body["gid"], body.get("name", ""), "owner", "page")
    return multicam.release(body["gid"], "owner", "page")


@rt("GET", "names")
def _names_get(q, body, h):
    pid = _pb(q, {})
    r = names.listing(pid, q.get("recorder"), int(q["job_id"]) if q.get("job_id") else None)
    last = (db.get_setting("nle_names_version", {}) or {}).get(str(pid))
    r["export_stale"] = {"count": names.stale_count(pid, last) if last is not None else 0, "since": last}
    return r


@rt("POST", "names")
def _names_post(q, body, h):
    pid = _pb(q, body)

    def one(b):
        return names.set_name(pid, b["scope"], b["ref"], b.get("ch", 0), b.get("name", ""), b.get("from_name"), b.get("swap_with"), b.get("on"), who="owner", via="page")
    if isinstance(body.get("rows"), list):
        if len(body["rows"]) > names.MAX_ROWS:
            raise ValueError("At most %d names in one request" % names.MAX_ROWS)
        return {"ok": True, "results": [one(r) for r in body["rows"]]}
    return one(body)


@rt("POST", "sync/(pair|unpair|nudge|release)")
def _sync_post(verb, q, body, h):
    _pb(q, body)
    if verb == "pair":
        return {"ok": True, "link": avsync.pair(int(body["vjob"]), body["vrel"], int(body["ajob"]), body["arel"], body.get("offset_samples"), body.get("offset_frames"), bool(body.get("replace")))}
    if verb == "unpair":
        return {"ok": True, "links": avsync.unpair(int(body["vjob"]), body["vrel"], body.get("ajob"), body.get("arel"))}
    if verb == "nudge":
        return {"ok": True, "link": avsync.nudge(int(body["vjob"]), body["vrel"], int(body["ajob"]), body["arel"], body.get("delta_frames"), body.get("delta_samples"), body.get("set_samples"))}
    return {"ok": avsync.release(int(body["vjob"]), body["vrel"])}


@rt("GET", "sync/state")
def _sync_state(q, body, h):
    return avsync.state_of(int(q["job_id"]), q["rel"])


# ---------------------------------------------------------------------------------------------------------------- export
@rt("GET", "export/preview")
def _export_preview(q, body, h):
    return syncexport.preview(_pb(q, {}), q)


@rt("POST", "export")
def _export(q, body, h):
    return syncexport.start(_pb(q, body), body)


@rt("GET", "export/([^/]+)")
def _export_status(jid, q, body, h):
    return syncexport.status(jid)


@rt("POST", "export/([^/]+)/cancel")
def _export_cancel(jid, q, body, h):
    return syncexport.cancel(jid)
