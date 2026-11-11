"""The built-in player's back end (2026-11-08): what to play for a clip, the media with HTTP Range, exact frames, the LUT list. The contract is in docs/player-api.md.

clip id = "<job_id>~<url-encoded rel>" (also in the library payload as `clip_id`). A chaptered take is one id (any member resolves to it); `f` / `start_frame` count frames from
the first frame of the take, chapters included, 0-based. A clip whose media is on the other Mac says so (`on_other_mac`) instead of failing."""
from __future__ import annotations
import collections, json, os, threading, urllib.parse
from . import config, db, decoders, luts, node, proxy, tc as tcm, meta

_lru = collections.OrderedDict()
_lru_lock = threading.Lock()
LRU_MAX = 64
CT = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime"}


class FileBody:
    """A route result that is streamed from disk with Range support (see server.Handler._file)."""

    def __init__(self, path, ctype):
        self.path, self.ctype = path, ctype


def _location(jid, first):
    """('here' | 'other_mac' | 'missing', path of the first member or None)."""
    p = proxy.source_path(jid, first)
    if p:
        return "here", p
    if node.slot() >= 0 and node.slot_of(jid) != node.slot():
        return "other_mac", None
    return "missing", None


_sar_cache = {}


def _sar_of(path):
    try:
        k = (path, os.stat(path).st_mtime_ns)
    except OSError:
        return None
    if k not in _sar_cache:
        v = next((s for s in proxy._ffprobe_json(path).get("streams", []) if s.get("codec_type") == "video"), {})
        _sar_cache[k] = v.get("sample_aspect_ratio")
    return _sar_cache[k]


def play_doc(cid, request_proxy=True):
    jid, rel = proxy.parse_id(cid)
    members, tk, metas = proxy.take_of(jid, rel)
    first = members[0]
    m = metas[first]
    tech = m.get("technical") or {}
    where, p0 = _location(jid, first)
    fam = decoders.family(p0 or first, tech)
    if fam in ("braw", "r3d", "arri") and p0:
        tech = proxy._tech_of(p0, tech, fam)
    st = proxy.get_state(jid, first)
    log_name, basis = luts.detect_log(tech, fam, None)
    baked = fam in luts.RAW_LOG
    frames = [proxy.frames_of(proxy.member_tech(jid, x, metas)) or 0 for x in members]
    doc = {"clip_id": proxy.clip_id(jid, first), "job_id": jid, "rel": first, "name": os.path.basename(first), "status": "unsupported", "src": None, "kind": None, "fps": tech.get("fps"),
           "tc_start": tech.get("timecode"), "duration_frames": sum(frames) or None, "width": tech.get("width"), "height": tech.get("height"), "codec": tech.get("codec"), "camera_log": log_name,
           "camera_log_basis": basis, "view_lut": None if baked else luts.lut_ref(log_name), "view_lut_baked": baked, "rec709": luts.is_rec709(tech, log_name, baked), "audio": [], "chapters": [], "decoder_note": None, "on_other_mac": where == "other_mac",
           "location": where, "proxy_state": st.get("state"), "frame_numbering": "0-based from the first frame of the take, chapters included", "family": fam, "can_build_proxy": False, "progress": None}
    sq = meta.squeeze_fields(tech)
    if sq["pixel_aspect"] is None and p0 and fam == "ffmpeg":                      # clips offloaded before the SAR was stored: ask ffprobe once for this file (cached in memory)
        sq = meta.squeeze_fields({"sar": _sar_of(p0)})
    doc.update(sq)
    start = 0
    for x, n in zip(members, frames):
        doc["chapters"].append({"file": x, "start_frame": start, "frames": n})
        start += n
    if where != "here":
        doc["decoder_note"] = "The media is on the other Mac." if where == "other_mac" else "The media is not on a drive connected to this Mac."
        if st.get("state") == "ready" and where == "other_mac":
            doc["decoder_note"] = "On other Mac: the proxy was made there."
        if where == "missing":                       # Resolve's "Media Offline": the reason, and the miss list for Relink Clips...
            from . import relink
            oi = relink.info(jid, first)
            doc.update(status="offline", offline={"reason": oi.get("reason"), "kind": oi.get("kind"), "drive": oi.get("drive"), "expected": oi.get("expected"),
                                                  "missing": [x for x in members if relink.is_offline(jid, x)]}, decoder_note="Media Offline. " + (oi.get("reason") or ""))
        return doc
    allhere = all(proxy.source_path(jid, x) for x in members)
    pf = proxy.proxy_file(jid, first)
    base = "/api/clips/%s" % doc["clip_id"]
    if len(members) == 1 and proxy.is_native(tech, p0):
        doc.update(status="ready", kind="native", src=base + "/media")
    elif pf:
        doc.update(status="ready", kind="proxy", src=base + "/media", width=st.get("w") or doc["width"], height=st.get("h") or doc["height"], tc_start=st.get("tc_start") or doc["tc_start"],
                   codec="h264")
        if st.get("chapters"):
            doc["chapters"] = st["chapters"]
            doc["duration_frames"] = st.get("frames") or doc["duration_frames"]
    elif fam in ("braw", "r3d", "arri") and not decoders.can_decode(fam):
        from . import firstrun
        doc.update(status="needs_decoder", decoder_note=decoders.note_for(fam), signup=decoders.SIGNUPS.get(fam), needs=firstrun.gate(fam))        # needs = {error, dep, name, how, can_install}: "Needs REDline: Install"
    elif fam in ("canon_raw", "still_raw"):
        doc.update(status="unsupported", decoder_note=decoders.note_for(fam))
    elif st.get("state") in ("queued", "building"):
        from . import dailies
        pr = next((l for l in dailies.LIVE.values() if l.get("clip") == first), None)
        doc.update(status="building", decoder_note="Making the playable proxy in the background.", progress=(pr or {}).get("pct"))
    elif st.get("state") in ("failed", "unsupported", "needs_decoder"):
        doc.update(status="needs_decoder" if st["state"] == "needs_decoder" else "unsupported", decoder_note=st.get("reason") or "The proxy could not be made.", can_build_proxy=True)
    elif not allhere:
        doc.update(status="unsupported", decoder_note="Some chapters are not on a connected drive.")
    else:
        doc["can_build_proxy"] = True
        if request_proxy and db.get_setting("make_proxies", True):
            try:
                proxy.request(jid, first)
                doc.update(status="building", decoder_note="Making the playable proxy in the background.")
            except Exception:
                doc.update(status="unsupported", decoder_note="The proxy could not be queued.")
        else:
            doc.update(status="unsupported", decoder_note="No proxy yet: make one (POST /api/clips/<id>/proxy).")
    doc["audio"] = _audio(jid, first, metas, tech, doc, base)
    return doc


def norm_method(raw):
    """How av-sync matched a sound file, as the player shows it: tc | scene-take | waveform | clap | manual (the raw av-sync string stays in `method_raw`).
    A match carries one headline method even when two agreed ("timecode+waveform" -> tc): manual > clap > slate > timecode > waveform. A camera WAV (same recording, offset 0) reads as tc."""
    r = str(raw or "").lower()
    if "manual" in r:
        return "manual"
    if "clap" in r:
        return "clap"
    if "slate" in r:
        return "scene-take"
    if "timecode" in r or r.startswith("camera-wav"):
        return "tc"
    if "waveform" in r:
        return "waveform"
    return None


def _audio(jid, first, metas, tech, doc, base):
    out = []
    if doc["status"] == "ready" and (tech.get("audio") or tech.get("audio_tracks")):
        out.append({"label": "Camera", "src": base + "/media", "kind": "camera", "offset_samples": 0, "sample_rate": tech.get("audio_rate"), "channels": tech.get("audio_channels")})
    try:
        from . import avsync
        info = avsync.link_index()["video"].get((jid, first)) or {}
        for lk in info.get("links") or []:
            o = lk["other"]
            sm = ((db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (o["job_id"], o["rel"])) or {}).get("meta_json")) or "{}"
            snd = (json.loads(sm).get("sound") or {})
            out.append({"label": o.get("name") or os.path.basename(o["rel"]), "src": "/api/audio/%d/%s" % (o["job_id"], urllib.parse.quote(o["rel"], safe="/")),
                        "kind": "camera_wav" if str(lk.get("method") or "").startswith("camera-wav") else "recorder", "offset_samples": lk.get("offset_samples"), "method_raw": lk.get("method"),
                        "sample_rate": lk.get("rate") or snd.get("rate"), "channels": snd.get("channels"), "method": norm_method(lk.get("method")), "confidence": lk.get("confidence"), "locked": lk.get("locked")})
    except Exception:
        pass
    return out


def media(cid, kind=None):
    """-> FileBody for the native file or the ready proxy (kind: native | proxy | None = what play says), or an (error code, dict)."""
    jid, rel = proxy.parse_id(cid)
    members, _tk, metas = proxy.take_of(jid, rel)
    first = members[0]
    where, p0 = _location(jid, first)
    if where != "here":
        from . import relink
        return 404, {"error": "the media is on the other Mac" if where == "other_mac" else "Media Offline: " + (relink.info(jid, first).get("reason") or "the media is not connected"), "offline": where == "missing"}
    tech = metas[first].get("technical") or {}
    pf = proxy.proxy_file(jid, first)
    if kind != "proxy" and len(members) == 1 and proxy.is_native(tech, p0):
        return FileBody(p0, CT.get(os.path.splitext(p0)[1].lower(), "application/octet-stream"))
    if pf and kind != "native":
        return FileBody(pf, "video/mp4")
    return 404, {"error": "nothing playable yet"}


def _member_for(members, metas, f, jid=None):
    """frame f of the take -> (member rel, frame inside it)."""
    start = 0
    for x in members:
        n = proxy.frames_of(proxy.member_tech(jid, x, metas) if jid is not None else (metas[x].get("technical") or {})) or 0
        if f < start + n or x == members[-1]:
            return x, max(0, f - start)
        start += n
    return members[-1], f


def frame(cid, f, w, lut=None):
    """JPEG of exactly frame f. Uses the proxy when it is ready, else decodes the source (RAW included). -> (bytes, None) or (None, (code, text))."""
    jid, rel = proxy.parse_id(cid)
    members, _tk, metas = proxy.take_of(jid, rel)
    first = members[0]
    where, p0 = _location(jid, first)
    if where != "here":
        return None, (404, "the media is on the other Mac" if where == "other_mac" else "the media is not connected")
    total = sum(proxy.frames_of(proxy.member_tech(jid, x, metas)) or 0 for x in members) or None
    if f < 0 or (total and f >= total):
        return None, (416, "frame %d is outside the take (0 to %d)" % (f, (total or 1) - 1))
    st = proxy.get_state(jid, first)
    pf = proxy.proxy_file(jid, first)
    if pf:
        path, tech, fam, ff = pf, {"fps": st.get("fps") or metas[first].get("technical", {}).get("fps")}, "ffmpeg", f
    else:
        mrel, ff = _member_for(members, metas, f, jid)
        path = proxy.source_path(jid, mrel)
        if not path:
            return None, (404, "the media is not connected")
        fam = decoders.family(path, metas[mrel].get("technical"))
        tech = proxy._tech_of(path, metas[mrel].get("technical"), fam)
        if not decoders.can_decode(fam):
            return None, (501, decoders.note_for(fam))
    pre = None
    if lut:
        tt = metas[first].get("technical") or {}
        lg = luts.detect_log(tt, decoders.family(first, tt), None)[0]
        li = luts.resolve({"on": True, "source": "auto" if lut == "auto" else "file", "file_id": None if lut == "auto" else lut}, lg)
        if lut != "auto" and not li:
            return None, (404, "no such LUT")
        if li:
            from .dailies import lut_filter
            pre = lut_filter(li)
    key = (path, os.path.getmtime(path), ff, int(w), pre)
    with _lru_lock:
        if key in _lru:
            _lru.move_to_end(key)
            return _lru[key], None
    data, err = decoders.frame_jpeg(path, tech, ff, w, fam, pre=pre)
    if not data:
        return None, (500, err or "could not decode that frame")
    with _lru_lock:
        _lru[key] = data
        while len(_lru) > LRU_MAX:
            _lru.popitem(last=False)
    return data, None
