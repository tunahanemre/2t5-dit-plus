"""Proxies and dailies maker + its job queue (2026-11-08). One engine, many presets; the player's browser proxy is one preset ("player").

STRICT MATCH (every preset except "player"): per SOURCE FILE, the same base name (only the extension follows the codec: .mov, or .mxf for the Avid preset), the same folder
structure below the roll folder, EXACTLY the same frame rate (never converted), the same frame count, the same start timecode and reel name written into the file
(`tc_track`), the camera audio channel layout kept. Chaptered / spanned takes (GoPro GH01.. GH02..) stay 1:1 per file, so an NLE relinks by name. Every output is
checked against its source (name, fps, TC, reel, frames, audio) and marked ok or failed; a failed check never silently passes.

CHOICES: resolution (full, 1/2, 1/4, N wide, custom box; aspect kept, never upscaled), codec (ProRes Proxy / LT / 422 / HQ, DNxHR LB / SQ / HQ, H.264, H.265; VideoToolbox
hardware where it works, software as the fallback), audio (camera, synced recorder sound from av-sync, both, none), LUT (off; auto = the viewing LUT of the clip's detected
log; a show LUT; a chosen file; applied with lut3d at full quality BEFORE scaling), timecode written into the file (`tc_track`: source / zero / custom) and burned into the
picture (`tc_burn`: off / source / file / frames), and free per-item watermarks (clip name, scene/take, camera, date, custom text) with x/y in percent of the output frame,
anchor, size, colors, box / bar background, outline, shadow.

QUEUE: persistent (tables pjob / pjob_clip), runs in order, one encode at a time (setting queue_parallel 1..2), survives restart and reboot (an unfinished output is redone,
finished clips are kept). Offloads always win: while a card copies, running encodes are suspended (SIGSTOP on our own PIDs) and resume after. Stop kills the encode and removes the
half-written file; Pause suspends it; Cancel drops the job (finished outputs are kept, nothing is ever deleted but our own half-written files).

WHERE: `_DIT-PROXIES/<preset>/<roll>/<folders of the source>/` on Copy A (then B ...), or a chosen folder; never an excluded volume, never the Drive-copy volume, never the boot disk."""
from __future__ import annotations
import copy, glob, json, logging, os, re, resource, shutil, signal, subprocess, tempfile, threading, time
from fractions import Fraction
from . import projroot, config, db, guard, node, slate as slatem, tc as tcm, decoders, meta, luts, proxy, power, scratch

log = logging.getLogger("dit.dailies")
TASKPOLICY = "/usr/sbin/taskpolicy"
FONT_CANDIDATES = ["/System/Library/Fonts/Menlo.ttc", "/System/Library/Fonts/Monaco.ttf", "/System/Library/Fonts/Helvetica.ttc", "/Library/Fonts/Arial.ttf"]
PLAYER_GOP = 12
HW = True                                   # VideoToolbox first where the codec has it; a test can switch it off to force software encodes

CODECS = {
    "prores_proxy": {"label": "ProRes Proxy", "fam": "prores", "ks": 0, "vt": "proxy", "pix": "yuv422p10le", "ext": "mov"},
    "prores_lt": {"label": "ProRes LT", "fam": "prores", "ks": 1, "vt": "lt", "pix": "yuv422p10le", "ext": "mov"},
    "prores_422": {"label": "ProRes 422", "fam": "prores", "ks": 2, "vt": "standard", "pix": "yuv422p10le", "ext": "mov"},
    "prores_hq": {"label": "ProRes 422 HQ", "fam": "prores", "ks": 3, "vt": "hq", "pix": "yuv422p10le", "ext": "mov"},
    "dnxhr_lb": {"label": "DNxHR LB", "fam": "dnxhr", "prof": "dnxhr_lb", "pix": "yuv422p", "ext": "mov"},
    "dnxhr_sq": {"label": "DNxHR SQ", "fam": "dnxhr", "prof": "dnxhr_sq", "pix": "yuv422p", "ext": "mov"},
    "dnxhr_hq": {"label": "DNxHR HQ", "fam": "dnxhr", "prof": "dnxhr_hq", "pix": "yuv422p", "ext": "mov"},
    "h264": {"label": "H.264", "fam": "h264", "pix": "yuv420p", "ext": "mov"},
    "h265": {"label": "H.265", "fam": "h265", "pix": "yuv420p", "ext": "mov"},
    "player": {"label": "Player (browser H.264)", "fam": "player", "pix": "yuv420p", "ext": "mp4"},
}
ANCHORS = ("tl", "tc", "tr", "cl", "c", "cr", "bl", "bc", "br")
POSITIONS = {"tl": (2, 3, "tl"), "tc": (50, 3, "tc"), "tr": (98, 3, "tr"), "bl": (2, 97, "bl"), "bc": (50, 97, "bc"), "br": (98, 97, "br")}      # the old position presets
FIELDS = ("clip_name", "scene_take", "camera", "date", "custom_text")
ITEM_DEFAULT = {"field": "clip_name", "text": "", "x_pct": 50.0, "y_pct": 97.0, "anchor": "bc", "scale_pct": 4.0, "text_color": "#FFFFFF", "text_opacity": 100, "bg": "none", "bg_color": "#000000",
                "bg_opacity": 50, "padding_pct": 0.6, "outline": False, "shadow": False}
SIZES = {"s": 3.0, "m": 4.0, "l": 6.0}

BUILTIN = {
    "edit": {"id": "edit", "name": "Edit proxies", "codec": "prores_proxy", "res": {"mode": "half"}, "audio": "camera", "lut": {"on": False}, "tc_track": {"mode": "source"}, "tc_burn": {"mode": "off"},
             "watermark": {"on": False, "items": []}, "avid": False, "ale": False},
    "avid": {"id": "avid", "name": "Avid proxies", "codec": "dnxhr_lb", "res": {"mode": "half"}, "audio": "camera", "lut": {"on": False}, "tc_track": {"mode": "source"}, "tc_burn": {"mode": "off"},
             "watermark": {"on": False, "items": []}, "avid": True, "ale": True},
    "dailies": {"id": "dailies", "name": "Review dailies", "codec": "h264", "res": {"mode": "width", "value": 1920}, "audio": "synced", "lut": {"on": True, "source": "auto"}, "tc_track": {"mode": "source"},
                "tc_burn": {"mode": "source", "x_pct": 50, "y_pct": 97, "anchor": "bc", "scale_pct": 4, "text_opacity": 80, "bg": "box", "bg_opacity": 60},
                "watermark": {"on": True, "items": [{"field": "clip_name", "x_pct": 50, "y_pct": 91, "anchor": "bc", "scale_pct": 4, "text_opacity": 80, "bg": "box", "bg_opacity": 60}]}, "avid": False, "ale": False},
    "player": {"id": "player", "name": "Player proxy", "codec": "player", "res": {"mode": "height", "value": 1080}, "audio": "camera", "lut": {"on": False}, "tc_track": {"mode": "source"}, "tc_burn": {"mode": "off"},
               "watermark": {"on": False, "items": []}, "avid": False, "ale": False, "internal": True},
}


# ---------------------------------------------------------------------------------------------------------------- presets
def _num(v, lo, hi, default):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def _color(v, default):
    return v if isinstance(v, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", v) else default


def norm_item(it, field=None):
    """One burn-in / watermark item in the full per-item schema. Accepts the legacy `box` / `opacity` / `position` keys."""
    it = dict(it or {})
    out = dict(ITEM_DEFAULT)
    f = it.get("field", field) or out["field"]
    if f not in FIELDS:
        raise ValueError("unknown watermark field %r (one of: %s)" % (f, ", ".join(FIELDS)))
    out["field"] = f
    out["text"] = str(it.get("text") or "")[:200]
    if it.get("position") in POSITIONS:
        out["x_pct"], out["y_pct"], out["anchor"] = [float(x) if i < 2 else x for i, x in enumerate(POSITIONS[it["position"]])]
    for k in ("x_pct", "y_pct"):
        if k in it:
            out[k] = _num(it[k], 0, 100, out[k])
    if it.get("anchor") is not None:
        if it["anchor"] not in ANCHORS:
            raise ValueError("anchor is one of: " + ", ".join(ANCHORS))
        out["anchor"] = it["anchor"]
    out["scale_pct"] = _num(it.get("scale_pct", SIZES.get(it.get("size"), out["scale_pct"])), 1, 20, out["scale_pct"])
    out["text_opacity"] = _num(it.get("text_opacity", it.get("opacity", out["text_opacity"])), 0, 100, 100)
    out["text_color"] = _color(it.get("text_color"), out["text_color"])
    bg = it.get("bg", "box" if it.get("box") else "none")
    if bg not in ("none", "box", "bar"):
        raise ValueError("bg is none, box or bar")
    out["bg"] = bg
    out["bg_color"] = _color(it.get("bg_color"), out["bg_color"])
    out["bg_opacity"] = _num(it.get("bg_opacity"), 0, 100, out["bg_opacity"])
    out["padding_pct"] = _num(it.get("padding_pct"), 0, 10, out["padding_pct"])
    out["outline"], out["shadow"] = bool(it.get("outline")), bool(it.get("shadow"))
    return out


def normalize(p):
    """A preset or a job's preset in the full schema (defaults filled, values checked). Raises ValueError with the reason."""
    p = copy.deepcopy(p or {})
    base = BUILTIN.get(p.get("base")) or {}
    q = {"id": str(p.get("id") or "").strip() or None, "name": str(p.get("name") or base.get("name") or "Custom").strip()[:60] or "Custom"}
    c = p.get("codec", base.get("codec", "prores_proxy"))
    if c not in CODECS:
        raise ValueError("codec is one of: " + ", ".join(k for k in CODECS if k != "player"))
    q["codec"] = c
    res = dict(p.get("res") or base.get("res") or {"mode": "full"})
    if res.get("mode") not in ("full", "half", "quarter", "width", "height", "custom"):
        raise ValueError("resolution is full, half, quarter, width (1920 / 1280 ...), height or custom")
    if res["mode"] in ("width", "height", "custom") and not (res.get("value") or res.get("width") or res.get("height")):
        raise ValueError("this resolution needs a size")
    q["res"] = {k: res[k] for k in ("mode", "value", "width", "height") if k in res}
    a = p.get("audio", base.get("audio", "camera"))
    if a not in ("camera", "synced", "both", "none"):
        raise ValueError("audio is camera, synced, both or none")
    q["audio"] = a
    lut = dict(p.get("lut") or base.get("lut") or {})
    q["lut"] = {"on": bool(lut.get("on")), "source": lut.get("source") or "auto", "file_id": lut.get("file_id")}
    if q["lut"]["source"] not in ("auto", "show", "file"):
        raise ValueError("lut source is auto, show or file")
    if q["lut"]["on"] and q["lut"]["source"] == "file" and not q["lut"]["file_id"]:
        raise ValueError("lut source 'file' needs file_id")
    t = dict(p.get("tc_track") or base.get("tc_track") or {})
    q["tc_track"] = {"mode": t.get("mode") or "source", "start": t.get("start")}
    if q["tc_track"]["mode"] not in ("source", "zero", "custom"):
        raise ValueError("tc_track is source, zero or custom")
    if q["tc_track"]["mode"] == "custom" and not tcm.parse(q["tc_track"]["start"]):
        raise ValueError("tc_track custom needs a start timecode like 01:00:00:00")
    wm = dict(p.get("watermark") or base.get("watermark") or {})
    items = []
    legacy = wm.get("items") or []
    tcb = dict(p.get("tc_burn") or base.get("tc_burn") or {})
    for i, it in enumerate(legacy):
        if isinstance(it, str):                       # the older shape: items: ["tc", "clip_name"] + position / size / opacity / box on the watermark
            pos = wm.get("position") or "bc"
            x, y, anc = POSITIONS.get(pos, POSITIONS["bc"])
            step = SIZES.get(wm.get("size"), 4.0) * 1.7
            y = y + (i * step if pos.startswith("t") else -i * step)
            it = {"field": it, "x_pct": x, "y_pct": y, "anchor": anc, "scale_pct": SIZES.get(wm.get("size"), 4.0), "opacity": wm.get("opacity", 80), "box": wm.get("box", True)}
        if (it.get("field") == "tc"):                  # a tc item inside the watermark is the timecode burn-in
            tcb = {**{k: v for k, v in it.items() if k != "field"}, "mode": tcb.get("mode") if tcb.get("mode") not in (None, "off") else "source"}
            continue
        items.append(norm_item(it))
    mode = tcb.get("mode") or "off"
    if mode not in ("off", "source", "file", "frames"):
        raise ValueError("tc_burn is off, source, file or frames")
    q["tc_burn"] = {"mode": mode, **{k: v for k, v in norm_item({**{"field": "clip_name"}, **tcb}).items() if k not in ("field", "text")}}
    q["watermark"] = {"on": bool(wm.get("on", bool(items))) , "items": items}
    q["avid"] = bool(p.get("avid", base.get("avid", False)))
    q["ale"] = bool(p.get("ale", base.get("ale", False)))
    if q["avid"] and CODECS[c]["fam"] != "dnxhr":
        raise ValueError("the Avid option needs a DNxHR codec (MXF)")
    if p.get("internal") or base.get("internal"):
        q["internal"] = True
    return q


def presets():
    """Built-in + saved custom presets, normalised. [{id, name, builtin, ...}] (the internal player preset is not listed)."""
    out = []
    for k, v in BUILTIN.items():
        if v.get("internal"):
            continue
        out.append({**normalize(v), "id": k, "builtin": True})
    for k, v in (db.get_setting("proxy_presets", {}) or {}).items():
        try:
            out.append({**normalize(v), "id": k, "builtin": False})
        except ValueError:
            continue
    return out


def get_preset(pid):
    if pid in BUILTIN:
        return {**normalize(BUILTIN[pid]), "id": pid}
    v = (db.get_setting("proxy_presets", {}) or {}).get(pid)
    if not v:
        raise KeyError("no such preset: %s" % pid)
    return {**normalize(v), "id": pid}


def save_preset(p):
    q = normalize(p)
    pid = (p.get("id") or re.sub(r"[^a-z0-9]+", "-", q["name"].lower()).strip("-") or "custom")[:40]
    if pid in BUILTIN:
        raise ValueError("%s is a built-in preset: save it under another name" % pid)
    cur = dict(db.get_setting("proxy_presets", {}) or {})
    q["id"] = pid
    cur[pid] = q
    db.set_setting("proxy_presets", cur)
    return {**q, "builtin": False}


def folder_name(s):
    return re.sub(r"[^A-Za-z0-9 _.\-]+", "_", s or "").strip(" .") or "x"


# ---------------------------------------------------------------------------------------------------------------- geometry / timecode
def out_dims(w, h, res):
    """Output size from the source size: aspect kept, never upscaled, even numbers."""
    w, h = int(w or 1920), int(h or 1080)
    m = res.get("mode")
    if m == "half":
        tw = w // 2
    elif m == "quarter":
        tw = w // 4
    elif m in ("width", "custom") and (res.get("value") or res.get("width")) and not res.get("height"):
        tw = int(res.get("value") or res.get("width"))
    elif m == "height" or (m == "custom" and res.get("height") and not res.get("width")):
        tw = int(round(w * int(res.get("value") or res.get("height")) / float(h)))
    elif m == "custom":
        tw = min(int(res["width"]), int(round(w * int(res["height"]) / float(h))))
    else:
        tw = w
    tw = max(16, min(tw, w))
    th = int(round(h * tw / float(w)))
    return tw - tw % 2, th - th % 2


def is_drop(label):
    return bool(label) and ";" in label


def track_tc(preset, src_label, fps):
    """The timecode written into the output file."""
    m = preset["tc_track"]["mode"]
    if m == "zero":
        return "00:00:00;00" if is_drop(src_label) else "00:00:00:00"
    if m == "custom":
        return preset["tc_track"]["start"]
    return src_label


def _e1(s):
    """Escape an option VALUE inside a filter (level 1: backslash, colon, quote). A filter string is then escaped once more with _e2 (level 2)."""
    return str(s).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _e2(s):
    """Escape a whole filter for the filtergraph (level 2: backslash, quote, comma, semicolon, brackets)."""
    out = str(s).replace("\\", "\\\\").replace("'", "\\'")
    for ch in ",;[]":
        out = out.replace(ch, "\\" + ch)
    return out


def lut_filter(li):
    """The LUT as a filter chain (RGB at 16 bit, tetrahedral): li = {path, dim}."""
    return "format=gbrp16le," + _e2(("lut1d=file=%s" if li["dim"] == 1 else "lut3d=file=%s:interp=tetrahedral") % _e1(li["path"]))


def _font():
    return next((f for f in FONT_CANDIDATES if os.path.isfile(f)), None)


def _anchor(a):
    v = "t" if a.startswith("t") else "b" if a.startswith("b") else "c"
    h = "l" if a.endswith("l") and a != "c" else "r" if a.endswith("r") else "c"
    return {"t": 0.0, "c": 0.5, "b": 1.0}[v], {"l": 0.0, "c": 0.5, "r": 1.0}[h]


def _rgba(color, pct):
    return "0x%s@%.3f" % (color.lstrip("#").upper(), pct / 100.0)


def item_filter(it, W, H, text_spec):
    """drawtext (+ a drawbox for a 'bar' background) for one item, placement from percentages of the OUTPUT size. text_spec: ('tc', label, rate) | ('frames',) | ('text', str)."""
    fs = max(8, int(round(H * it["scale_pct"] / 100.0)))
    pad = int(round(H * it["padding_pct"] / 100.0))
    ay, ax = _anchor(it["anchor"])
    xp, yp = int(round(W * it["x_pct"] / 100.0)), int(round(H * it["y_pct"] / 100.0))
    parts = []
    if it["bg"] == "bar":
        bh = int(round(fs * 1.4)) + 2 * pad
        by = int(round(yp - bh * ay))
        parts.append("drawbox=x=0:y=%d:w=iw:h=%d:color=%s:t=fill" % (by, bh, _rgba(it["bg_color"], it["bg_opacity"])))
    o = ["fontsize=%d" % fs, "fontcolor=%s" % _rgba(it["text_color"], it["text_opacity"]), "x=%d-text_w*%s" % (xp, ax), "y=%d-text_h*%s" % (yp, ay)]
    f = _font()
    if f:
        o.insert(0, "fontfile=%s" % _e1(f))
    if it["bg"] == "box":
        o += ["box=1", "boxcolor=%s" % _rgba(it["bg_color"], it["bg_opacity"]), "boxborderw=%d" % pad]
    if it["outline"]:
        o += ["borderw=%d" % max(1, fs // 14), "bordercolor=0x000000@0.9"]
    if it["shadow"]:
        o += ["shadowx=%d" % max(1, fs // 16), "shadowy=%d" % max(1, fs // 16), "shadowcolor=0x000000@0.6"]
    if text_spec[0] == "tc":
        o += ["timecode=%s" % _e1(text_spec[1]), "rate=%s" % text_spec[2]]
    elif text_spec[0] == "frames":
        o += ["start_number=0", "text=%s" % _e1("%{frame_num}")]
    else:
        o += ["expansion=none", "text=%s" % _e1(text_spec[1])]
    parts.append(_e2("drawtext=" + ":".join(o)))
    return parts


def _tc_label(label):
    """Normalise a timecode label for drawtext (hh:mm:ss:ff or hh:mm:ss;ff)."""
    p = tcm.parse(label)
    if not p:
        return None
    h, m, s, f, d = p
    return "%02d:%02d:%02d%s%02d" % (h, m, s, ";" if d else ":", f)


def rate_str(fps):
    for k, (n, d) in tcm.NTSC.items():
        if abs(float(fps) - k) < 0.02:
            return "%d/%d" % (n, d)
    return str(int(round(float(fps)))) if abs(float(fps) - round(float(fps))) < 1e-6 else repr(float(fps))


# ---------------------------------------------------------------------------------------------------------------- source facts
def source_facts(job_id, rel):
    """Everything the encoder and the verifier need about one source file. Raises KeyError / OSError when the media is not here."""
    c = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (job_id, rel))
    if not c:
        raise KeyError("no such clip")
    m = json.loads(c["meta_json"] or "{}")
    path = proxy.source_path(job_id, rel)
    if not path:
        raise OSError("the media is not on a drive connected to this Mac")
    fam = decoders.family(path, m.get("technical"))
    t = proxy._tech_of(path, m.get("technical"), fam)
    fr, ratio, reel_tag = None, None, None
    if fam == "ffmpeg" and decoders.ffprobe():
        pj = proxy._ffprobe_json(path)
        v = next((s for s in pj.get("streams", []) if s.get("codec_type") == "video"), {})
        try:
            ratio = Fraction(v.get("r_frame_rate") or "0/1")
            if ratio == 0:
                ratio = None
        except (ValueError, ZeroDivisionError):
            ratio = None
        reel_tag = next((s.get("tags", {}).get("reel_name") for s in pj.get("streams", []) if (s.get("tags") or {}).get("reel_name")), None) or (pj.get("format", {}).get("tags") or {}).get("reel_name")
        if str(v.get("nb_frames") or "").isdigit():
            fr = int(v["nb_frames"])
        t = {**t, "width": v.get("width") or t.get("width"), "height": v.get("height") or t.get("height"), "pix_fmt": v.get("pix_fmt") or t.get("pix_fmt")}
    if fam == "braw":
        bi = decoders.braw_info(path) or {}
        fr = bi.get("frames")
    if fam in ("r3d", "arri"):                           # the vendor tool's header read: exact frame count, rate and reel (the name tags ffprobe finds are not these)
        ri = (decoders.r3d_info if fam == "r3d" else decoders.arri_info)(path) or {}
        fr = ri.get("frames")
        reel_tag = ri.get("reel")
        if ri.get("rate"):
            ratio = Fraction(ri["rate"][0], ri["rate"][1])
    fps = float(t.get("fps") or 25)
    if ratio is None:
        ratio = _ratio(fps)
    fr = fr or proxy.frames_of(t)
    return {"job_id": job_id, "rel": rel, "path": path, "meta": m, "tech": t, "fam": fam, "fps": fps, "ratio": ratio, "frames": fr, "tc": t.get("timecode"),
            "stem": os.path.splitext(os.path.basename(rel))[0], "reel": reel_tag or t.get("reel") or os.path.splitext(os.path.basename(rel))[0]}


def _ratio(fps):
    for k, (n, d) in tcm.NTSC.items():
        if abs(fps - k) < 0.02:
            return Fraction(n, d)
    return Fraction(fps).limit_denominator(1000)


def sound_links(job_id, rel):
    """EVERY linked recorder file of a video clip (av-sync), in lane / sequence / family order: sequential files of a split take, a second recorder, mono files of one take.
    -> [{path, offset, rate, name, lane, seq, fam_idx, seg, channels, ch_names, ch_on, mix}]; [] when nothing usable is linked."""
    out = []
    try:
        from . import avsync, names
        info = avsync.link_index()["video"].get((job_id, rel)) or {}
        pid = (db.one("SELECT project_id FROM job WHERE id=?", (job_id,)) or {}).get("project_id")
        bk = names.book(pid) if pid is not None else None
        for lk in sorted(info.get("links") or [], key=lambda l: (l.get("lane", 1), l.get("seq", 1), l.get("fam_idx", 0))):
            o = lk["other"]
            p = avsync.media_path(o["job_id"], o["rel"])
            if not p or lk.get("offset_samples") is None or not lk.get("rate"):
                continue
            r = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (o["job_id"], o["rel"]))
            m = json.loads(r["meta_json"] or "{}") if r else {}
            a = {"job_id": o["job_id"], "rel": o["rel"], "m": m, "name": o.get("name")}
            n = int((m.get("sound") or {}).get("channels") or 1)
            chn = names.channel_names(bk, a) if bk is not None and m.get("sound") else [{"ch": i + 1, "name": "Tr%d" % (i + 1)} for i in range(n)]
            on = [names.channel_on(bk, a, c["ch"]) for c in chn] if bk is not None and m.get("sound") else [True] * len(chn)
            out.append({"path": p, "offset": int(lk["offset_samples"]), "rate": int(lk["rate"]), "name": o.get("name"), "lane": lk.get("lane", 1), "seq": lk.get("seq", 1), "fam_idx": lk.get("fam_idx", 0),
                        "seg": lk.get("seg") or [0.0, 0.0], "channels": n, "ch_names": [c["name"] for c in chn], "ch_on": on, "mix": names.mix_channels(a) if m.get("sound") else []})
    except Exception:
        log.exception("sound links")
    return out


def synced_audio(links, idx0, player, ratio, n_prev, max_streams=16):
    """The audio of a proxy made from the recorder files. -> (inputs, filters, maps, metadata, detail).
    Normal presets: every recorder channel becomes its OWN mono stream tagged with its name (title and handler_name), so the name survives in the proxy; sequential files of one lane are
    placed in time and summed (silence between), at most 16 streams, the rest in one 'mix' stream. The Player proxy is one stereo stream made explicitly from the MIX channels (or an
    equal-gain sum of the isolated channels when there is no mix): a plain -ac 2 would drop channel 4 of a 6-channel file (ffmpeg reads 6 as 5.1) or fold a quad badly."""
    inputs, fc, maps, md = [], [], [], []
    k = idx0
    chans, mixl = {}, []

    def place(label_in, lo):
        return ("[%s]adelay=%d:all=1" % (label_in, int(round(lo * 1000)))) if lo > 0.0005 else "[%s]anull" % label_in
    for lk in links:
        lo, hi = lk["seg"]
        if hi - lo <= 0:
            continue
        s0 = max(0.0, lo + lk["offset"] / float(lk["rate"]))
        inputs += ["-ss", "%.6f" % s0, "-t", "%.6f" % (hi - lo), "-i", lk["path"]]
        if player:
            mix = lk["mix"] or []
            if len(mix) >= 2:
                pan = "pan=stereo|c0=c%d|c1=c%d" % (mix[0] - 1, mix[1] - 1)
            elif len(mix) == 1:
                pan = "pan=stereo|c0=c%d|c1=c%d" % (mix[0] - 1, mix[0] - 1)
            else:
                w = 1.0 / max(1, lk["channels"])
                s = "+".join("%.4f*c%d" % (w, i) for i in range(lk["channels"]))
                pan = "pan=stereo|c0=%s|c1=%s" % (s, s)
            lab = "p%d" % k
            fc.append("[%d:a]%s[%sx]" % (k, pan, lab))
            fc.append(place(lab + "x", lo) + "[%s]" % lab)
            mixl.append(lab)
        else:
            for ch in range(1, lk["channels"] + 1):
                lab = "n%d_%d" % (k, ch)
                fc.append("[%d:a]pan=mono|c0=c%d[%sx]" % (k, ch - 1, lab))
                fc.append(place(lab + "x", lo) + "[%s]" % lab)
                chans.setdefault((lk["lane"], lk["fam_idx"], ch), []).append((lab, lk["ch_names"][ch - 1] if len(lk["ch_names"]) >= ch else "Tr%d" % ch,
                                                                              bool(lk["ch_on"][ch - 1]) if len(lk.get("ch_on") or []) >= ch else True, ch in (lk.get("mix") or [])))
        k += 1
    if player:
        if not mixl:
            return [], [], [], [], ""
        out = "pmix"
        fc.append(("".join("[%s]" % m for m in mixl) + "amix=inputs=%d:normalize=0:duration=longest[%s]" % (len(mixl), out)) if len(mixl) > 1 else "[%s]anull[%s]" % (mixl[0], out))
        return inputs, fc, ["-map", "[%s]" % out], [], "stereo from the mix channels"
    # the production's choice, as in the XML: the mix channels come FIRST and are the default stream, an isolated channel that is not "on in exports" is not (disposition 0), so an editor
    # who imports the proxy does not get Boom + Lav1 + Lav2 + Mix all live and the dialogue summed two to four times.
    keys = sorted(chans, key=lambda k: (not chans[k][0][3], k))
    extra = keys[max_streams:] if len(keys) > max_streams else []
    default_given = False
    for j, key in enumerate(keys[:max_streams if not extra else max_streams - 1]):
        labs = chans[key]
        out = "o%d" % j
        fc.append(("".join("[%s]" % x[0] for x in labs) + "amix=inputs=%d:normalize=0:duration=longest[%s]" % (len(labs), out)) if len(labs) > 1 else "[%s]anull[%s]" % (labs[0][0], out))
        nm = re.sub(r"[^\w .+,'-]", "", labs[0][1]) or "Tr%d" % key[2]        # argv, never a filter graph: apostrophe, comma and dot are safe in a stream title
        maps += ["-map", "[%s]" % out]
        si = n_prev + len(maps) // 2 - 1
        md += ["-metadata:s:a:%d" % si, "title=%s" % nm, "-metadata:s:a:%d" % si, "handler_name=%s" % nm]
        on = labs[0][2]
        md += ["-disposition:a:%d" % si, "default" if (on and not default_given) else "0"]
        default_given = default_given or on
    if extra:
        labs = [x[0] for key in extra for x in chans[key]]
        fc.append("".join("[%s]" % l for l in labs) + "amix=inputs=%d:normalize=0:duration=longest[omix]" % len(labs) if len(labs) > 1 else "[%s]anull[omix]" % labs[0])
        maps += ["-map", "[omix]"]
        si = n_prev + len(maps) // 2 - 1
        md += ["-metadata:s:a:%d" % si, "title=mix", "-metadata:s:a:%d" % si, "handler_name=mix", "-disposition:a:%d" % si, "0"]
    return inputs, fc, maps, md, "%d named mono streams" % (len(maps) // 2)


def sound_link(job_id, rel):
    """The first linked recorder file of a video clip (av-sync): (path, offset_samples, rate, channels, label) or None."""
    try:
        from . import avsync
        info = avsync.link_index()["video"].get((job_id, rel)) or {}
        for lk in info.get("links") or []:
            o = lk["other"]
            p = avsync.media_path(o["job_id"], o["rel"])
            if p and lk.get("offset_samples") is not None and lk.get("rate"):
                return p, int(lk["offset_samples"]), int(lk["rate"]), o.get("name")
    except Exception:
        log.exception("sound link")
    return None


# ---------------------------------------------------------------------------------------------------------------- the encode command
def _vcodec_args(codec, hw, W, H, player=False):
    c = CODECS[codec]
    f = c["fam"]
    if f == "prores":
        if hw:
            return ["-c:v", "prores_videotoolbox", "-profile:v", c["vt"]]
        return ["-c:v", "prores_ks", "-profile:v", str(c["ks"]), "-vendor", "apl0", "-pix_fmt", c["pix"]]
    if f == "dnxhr":
        return ["-c:v", "dnxhd", "-profile:v", c["prof"], "-pix_fmt", c["pix"]]
    if f == "h264":
        q = ["-c:v", "h264_videotoolbox", "-q:v", "70", "-pix_fmt", "yuv420p"] if hw else ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-threads", "3"]
        return q + ["-tag:v", "avc1"]
    if f == "h265":
        q = ["-c:v", "hevc_videotoolbox", "-q:v", "65", "-pix_fmt", "yuv420p"] if hw else ["-c:v", "libx265", "-preset", "medium", "-crf", "22", "-pix_fmt", "yuv420p", "-threads", "3"]
        return q + ["-tag:v", "hvc1"]
    if hw:                                              # the player proxy on the media engine (about 4x less CPU than libx264); same keyframe spacing so scrubbing stays quick
        return ["-c:v", "h264_videotoolbox", "-q:v", "60", "-profile:v", "high", "-pix_fmt", "yuv420p", "-g", str(PLAYER_GOP), "-force_key_frames", "expr:gte(n,n_forced*%d)" % PLAYER_GOP]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-profile:v", "high", "-pix_fmt", "yuv420p", "-g", str(PLAYER_GOP), "-keyint_min", str(PLAYER_GOP), "-sc_threshold", "0", "-bf", "2",
            "-threads", "2"]


def ext_of(preset):
    c = CODECS[preset["codec"]]
    return "mxf" if preset.get("avid") else c["ext"]


def build_cmd(facts, preset, out, hw, lutinfo, total_frames):
    """-> (decoder argv or None, ffmpeg argv, info). out = the .part path (its muxer is forced from the extension of the FINAL file)."""
    ff = decoders.ffmpeg()
    t, fam, path = facts["tech"], facts["fam"], facts["path"]
    player = preset["codec"] == "player"
    W0, H0 = int(t.get("width") or 0), int(t.get("height") or 0)
    dec, inputs, pre_info = None, [], {}
    film = bool(lutinfo) and fam == "braw"
    cam_in = 0                                          # input index that carries the camera audio
    if fam == "ffmpeg":
        inputs = ["-i", path]
        vmap = ["-map", "0:v:0"]
    elif fam == "braw":
        bi = decoders.braw_info(path)
        if not bi:
            raise OSError(decoders.note_for("braw"))
        W0, H0 = bi["width"], bi["height"]
        tw, _th = out_dims(W0, H0, preset["res"])
        scale, w, h = decoders.braw_scale(bi, tw)
        rg = facts.get("range")                         # finder-open: (start frame, frames) of an in/out export; None = the whole clip
        dec = decoders.braw_pipe_cmd(path, rg[0] if rg else 0, rg[1] if rg else bi["frames"], scale)
        pre_info["env"] = {"BRAW_LOOK": "film"} if film else {}
        inputs = ["-f", "rawvideo", "-pix_fmt", "rgba", "-s", "%dx%d" % (w, h), "-framerate", rate_str(facts["fps"]), "-i", "-"] + \
                 (["-ss", "%.6f" % (rg[0] / float(facts["ratio"]))] if rg else []) + ["-i", path]
        vmap = ["-map", "0:v:0"]
        cam_in = 1
    else:                                               # r3d / arri: the vendor tool wrote the whole clip as one ProRes file (facts["inter"]), Rec.709, with the camera audio when it carries any
        inputs = ["-i", facts["inter"]]
        vmap = ["-map", "0:v:0"]
        cam_in = 0 if facts.get("inter_audio") else None
    if facts.get("range") and fam != "braw":            # finder-open: an in/out export seeks the (decoded) input to the in point
        inputs = ["-ss", "%.6f" % (facts["range"][0] / float(facts["ratio"]))] + inputs
    W, H = out_dims(W0, H0, preset["res"])
    vf = []
    if lutinfo:
        vf.append(lut_filter(lutinfo))
    if fam == "braw":
        sw = out_dims(bi["width"], bi["height"], {"mode": "full"})
    vf.append("scale=%d:%d:flags=lanczos" % (W, H))
    label_src = _tc_label(facts["tc"])
    label_trk = _tc_label(track_tc(preset, facts["tc"], facts["fps"])) if track_tc(preset, facts["tc"], facts["fps"]) else None
    rate = rate_str(facts["fps"])
    burn = preset["tc_burn"]
    if burn["mode"] != "off":
        it = {k: v for k, v in burn.items() if k != "mode"}
        it["field"] = "clip_name"
        if burn["mode"] == "frames":
            vf += item_filter(it, W, H, ("frames",))
        else:
            lab = label_src if burn["mode"] == "source" else (label_trk or label_src or "00:00:00:00")
            vf += item_filter(it, W, H, ("tc", lab or "00:00:00:00", rate))
    if preset["watermark"]["on"]:
        for it in preset["watermark"]["items"]:
            f = it["field"]
            txt = {"clip_name": facts["stem"], "custom_text": it.get("text") or "", "camera": (facts["meta"].get("camera") or {}).get("label") or "",
                   "scene_take": " ".join(x for x in (("Sc %s" % slatem.get(facts["meta"], "scene", "")) if slatem.get(facts["meta"], "scene", "") else "",
                                                       ("Sh %s" % slatem.get(facts["meta"], "shot", "")) if slatem.get(facts["meta"], "shot", "") else "",
                                                       ("Tk %s" % slatem.get(facts["meta"], "take", "")) if slatem.get(facts["meta"], "take", "") else "") if x),
                   "date": str(facts["tech"].get("date") or "")[:10]}.get(f, "")
            if txt:
                vf += item_filter(it, W, H, ("text", txt))
    vf.append("format=%s" % CODECS[preset["codec"]]["pix"])
    # audio
    a_mode = preset["audio"]
    n_cam = int(t.get("audio_tracks") or 0) if (t.get("audio") or t.get("audio_tracks")) else 0
    mono_cam = None
    if facts.get("inter_audio"):                        # RAW through the vendor tool: what the intermediate really carries
        n_cam = len(facts["inter_audio"])
        mono_cam = all(c == 1 for c in facts["inter_audio"])
    a_fam = CODECS[preset["codec"]]["fam"]
    acodec = ["-c:a", "pcm_s24le"] if a_fam in ("prores", "dnxhr") else ["-c:a", "aac", "-b:a", "192k"]
    amap, aextra, ainfo = [], [], "none"
    fcs, amd, a_detail, n_out = [], [], None, 0                 # filter graph pieces, per-stream names, what was done, audio streams mapped so far
    sl, sls = None, []
    if a_mode in ("synced", "both"):
        if facts.get("sound"):                                  # finder-open: facts["sound"] = (wav, offset samples, rate, name) of a standalone clip
            sl = facts["sound"]
        else:
            sls = sound_links(facts["job_id"], facts["rel"])    # every linked file, not just the first (a split take, a second recorder, mono files of one take)
            if sls and preset.get("avid"):                      # the Avid MXF preset writes one essence per file: it keeps the single stream (its names go in the ALE)
                sl = (sls[0]["path"], sls[0]["offset"], sls[0]["rate"], sls[0]["name"])
                sls = []
    if a_mode in ("camera", "both") or (a_mode == "synced" and not (sl or sls)):
        if cam_in is not None and (n_cam or fam == "braw" and t.get("audio")):
            if a_fam == "player" and n_cam >= 2 and (mono_cam if mono_cam is not None else int(t.get("audio_channels") or 0) == n_cam):
                fcs.append("[%d:a:0][%d:a:1]amerge=inputs=2,pan=stereo|c0=c0|c1=c1[pa]" % (cam_in, cam_in))
                amap += ["-map", "[pa]"]
                n_out = 1
            else:
                amap += ["-map", "%d:a?" % cam_in]
                n_out = max(1, n_cam)
            ainfo = "camera"
    if sls:
        s_in, s_fc, s_maps, s_md, a_detail = synced_audio(sls, len([x for x in inputs if x == "-i"]), player, facts["ratio"], n_out)
        if s_maps:
            inputs += s_in
            fcs += s_fc
            amap += s_maps
            amd += s_md
            ainfo = "synced" if ainfo == "none" else "camera+synced"
        elif a_mode == "synced":
            ainfo = ainfo + " (no recorder sound linked: camera audio used)" if ainfo != "none" else "none"
    elif sl:
        wav, off, rate_hz, nm = sl
        idx = len([x for x in inputs if x == "-i"])
        if off >= 0:
            inputs += ["-ss", "%.6f" % (off / float(rate_hz)), "-i", wav]
        else:
            inputs += ["-itsoffset", "%.6f" % (-off / float(rate_hz)), "-i", wav]
        amap += ["-map", "%d:a" % idx]
        ainfo = "synced" if ainfo == "none" else "camera+synced"
    elif a_mode == "synced":
        ainfo = ainfo + " (no recorder sound linked: camera audio used)" if ainfo != "none" else "none"
    if player and amap and not fcs:
        aextra += ["-ac", "2"]
    ctrl = ["-an"] if not amap else (["-filter_complex", ";".join(fcs)] if fcs else []) + amap + acodec + aextra
    md = list(amd)
    tl = track_tc(preset, facts["tc"], facts["fps"])
    if tl:
        md += ["-metadata:s:v:0", "timecode=%s" % tl]
    if not player:
        md += ["-metadata:s:v:0", "reel_name=%s" % re.sub(r"[\x00-\x1f\x7f-\x9f  ]", " ", str(facts["reel"]))]
    fmt = "mxf" if preset.get("avid") else ("mp4" if player else "mov")
    argv = [ff, "-v", "error", "-y"] + inputs + vmap + ["-vf", ",".join(vf)] + _vcodec_args(preset["codec"], hw, W, H) + ["-fps_mode", "passthrough"] + ctrl + md + \
           (["-movflags", "+faststart"] if fmt in ("mov", "mp4") else []) + (["-frames:v", str(int(total_frames)), "-t", "%.6f" % (total_frames / float(facts["ratio"]))] if total_frames else []) + ["-f", fmt, out]
    return dec, argv, {"W": W, "H": H, "audio": ainfo, "audio_detail": a_detail, "audio_prev": n_out, "env": pre_info.get("env") or {}, "lut": lutinfo["name"] if lutinfo else None,
                       "sound_links": [{"path": x["path"], "offset": x["offset"], "rate": x["rate"], "seg": x["seg"], "lane": x["lane"], "fam_idx": x["fam_idx"], "channels": x["channels"], "mix": x["mix"]} for x in sls]}


# ---------------------------------------------------------------------------------------------------------------- running child processes (with stop / suspend)
class Stopped(Exception):
    pass


def _bg(argv):
    return ([TASKPOLICY, "-b"] if os.access(TASKPOLICY, os.X_OK) else []) + argv


def _pidfile():
    return os.path.join(config.STATE_DIR, "queue-pids.json")


def _lstart(pid):
    """The process start time as ps prints it (to the second); '' when unknown. Written next to the pid so a recycled pid (now somebody's own ffmpeg) is not killed."""
    try:
        return subprocess.run(["/bin/ps", "-p", str(pid), "-o", "lstart="], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _remember(pid, name):
    PIDS[str(pid)] = {"name": name, "start": _lstart(pid)}


def register_pid(pid, name, tag=None):
    """Public: record a child of this server so a later start can end it if this server dies (the object finder's model worker is a python process, which the ffmpeg-only name match below
    never finds).  The record also carries the registering server's pid (`owner`): a tagged record is reaped only when that owner is dead."""
    PIDS[str(pid)] = {"name": name, "start": _lstart(pid), "tag": tag, "owner": os.getpid()}
    _write_pids()


def unregister_pid(pid):
    PIDS.pop(str(pid), None)
    _write_pids()


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except (PermissionError, ValueError):
        return True


PIDS = {}                                    # pid -> {"name": command name, "start": ps lstart}, of the children THIS process started (reaped at the next start when the server died)
_pid_lock = threading.Lock()


def _write_pids():
    with _pid_lock:
        try:
            os.makedirs(config.STATE_DIR, exist_ok=True)
            with open(_pidfile() + ".tmp", "w") as f:
                json.dump(PIDS, f)
            os.rename(_pidfile() + ".tmp", _pidfile())
        except OSError:
            pass


def reap_orphans():
    """At start: children of a server that died (possibly SIGSTOPped) are ended. Only PIDs recorded by us, only while they still look like ffmpeg / braw2raw."""
    try:
        old = json.load(open(_pidfile()))
    except (OSError, ValueError):
        return 0
    n = 0
    for pid, rec in old.items():
        try:
            comm = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True, timeout=5).stdout.strip()
            started = rec.get("start") if isinstance(rec, dict) else None          # an older pid file has the name only
            if started and _lstart(pid) != started:
                continue                                                           # same pid, different process: not ours
            if isinstance(rec, dict) and rec.get("tag") == "locate_worker":        # the object finder's python worker: matched by tag + start time + its own command line, whatever its comm
                owner = rec.get("owner")
                if owner and _pid_alive(owner):
                    continue                                                       # the registering server is still alive (a Hub rebuilt inside a running process, a role change): not an orphan
                cmd = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=5).stdout
                if started and "locate_worker.py" in cmd:
                    os.kill(int(pid), signal.SIGCONT)
                    os.kill(int(pid), signal.SIGKILL)
                    n += 1
                continue
            if comm and os.path.basename(comm) in ("ffmpeg", "braw2raw", "taskpolicy", "REDline", "art-cmd"):
                os.kill(int(pid), signal.SIGCONT)
                os.kill(int(pid), signal.SIGKILL)
                n += 1
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    try:
        scratch.drop(_pidfile())
    except OSError:
        pass
    return n


def sweep_leftovers(min_age=600):
    """Half-written player proxies (`.part-<pid>.mp4`) and decode folders (`dit-px-*`) a killed server left in the proxy folder of each connected copy drive.
    Only files untouched for `min_age` seconds (an encode that is still writing keeps its file fresh); only names scratch.py accepts. -> number removed."""
    n, now = 0, time.time()
    for r in db.q("SELECT DISTINCT root FROM job_dest WHERE root IS NOT NULL AND role!='D' AND state='complete'"):
        bases = [os.path.join(r["root"], proxy.FOLDER), os.path.join(r["root"], projroot.OLD_WRAPPER, proxy.FOLDER)]             # the old places (until migrated)
        for pr in db.q("SELECT DISTINCT rel_dir FROM job_dest WHERE root=? AND rel_dir IS NOT NULL", (r["root"],)):
            bases.append(os.path.join(r["root"], projroot.proxy_folder(projroot.project_of(pr["rel_dir"]))))
        for base in dict.fromkeys(bases):
            if not os.path.isdir(base):
                continue
            for dp, dn, fn in os.walk(base):
                for d in [x for x in dn if x.startswith("dit-px-")]:
                    full = os.path.join(dp, d)
                    try:
                        if now - max([os.stat(full).st_mtime] + [os.stat(os.path.join(full, f)).st_mtime for f in os.listdir(full)]) < min_age:
                            continue
                    except (OSError, ValueError):
                        continue
                    _cleanup_dir(full)
                    n += 1
                dn[:] = [x for x in dn if not x.startswith("dit-px-")]
                for f in fn:
                    if re.search(r"(\.part-\d+|\.join)\.mp4$|\.list\.txt$", f):
                        full = os.path.join(dp, f)
                        try:
                            if now - os.stat(full).st_mtime < min_age:
                                continue
                        except OSError:
                            continue
                        _unlink(full)
                        n += 1
    return n


class Runner:
    """One running encode (decoder | ffmpeg). Progress from `-progress pipe:1`; stop() kills our PIDs; suspend() / resume() freeze and thaw them."""

    def __init__(self):
        self.stop_ev = threading.Event()
        self.procs = []
        self.suspended = False
        self.progress = {"frames_done": 0, "frames_total": None, "fps": None, "speed": None, "pct": 0.0, "bytes": 0}
        self.started = time.time()

    def pids(self):
        return [p.pid for p in self.procs if p.poll() is None]

    def stop(self):
        self.stop_ev.set()
        for p in self.procs:
            if p.poll() is None:
                try:
                    os.kill(p.pid, signal.SIGCONT)
                    os.kill(p.pid, signal.SIGKILL)
                except OSError:
                    pass

    def suspend(self):
        if not self.suspended:
            for pid in self.pids():
                try:
                    os.kill(pid, signal.SIGSTOP)
                except OSError:
                    pass
            self.suspended = True

    def resume(self):
        if self.suspended:
            for pid in self.pids():
                try:
                    os.kill(pid, signal.SIGCONT)
                except OSError:
                    pass
            self.suspended = False

    def run_tool(self, argv, env=None, cwd=None):
        """A plain vendor command (REDline / art-cmd writing a ProRes intermediate): started in the background class like the encode, killed by stop(), frozen by suspend() / resume().
        -> error text or None. Raises Stopped."""
        penv = {**os.environ, **(env or {})}
        self.progress["phase"] = "decoding"
        try:
            p = subprocess.Popen(_bg(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=penv, cwd=cwd)
        except OSError as e:
            return "could not start: %s" % e
        self.procs = [p]
        _remember(p.pid, os.path.basename(argv[0]))
        _write_pids()
        if self.stop_ev.is_set():
            self.stop()
        try:
            out, err = p.communicate()
        finally:
            if p.poll() is None:
                try:
                    os.kill(p.pid, signal.SIGCONT)
                    os.kill(p.pid, signal.SIGKILL)
                except OSError:
                    pass
            PIDS.pop(str(p.pid), None)
            _write_pids()
            self.progress.pop("phase", None)
        if self.stop_ev.is_set():
            raise Stopped()
        if p.returncode != 0:
            tail = ((err or b"") + (out or b"")).decode(errors="ignore").strip().splitlines()[-3:]
            return "%s failed: %s" % (os.path.basename(argv[0]), " / ".join(tail)[-240:])
        return None

    def run(self, dec, ff, total_frames, env=None):
        """-> error text or None. Raises Stopped."""
        ff = ff + ["-progress", "pipe:1", "-nostats"]
        penv = {**os.environ, **(env or {})}
        self.progress["frames_total"] = total_frames
        try:
            if dec:
                p1 = subprocess.Popen(_bg(dec), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=penv)
                p2 = subprocess.Popen(_bg(ff), stdin=p1.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=penv)
                p1.stdout.close()
                self.procs = [p1, p2]
            else:
                p2 = subprocess.Popen(_bg(ff), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=penv)
                p1, self.procs = None, [p2]
        except OSError as e:
            return "could not start: %s" % e
        for p in self.procs:
            _remember(p.pid, os.path.basename(p.args[0] if os.path.basename(p.args[0]) != "taskpolicy" else p.args[2]))
        _write_pids()
        if self.stop_ev.is_set():
            self.stop()
        err, derr = [], []
        te = threading.Thread(target=lambda: err.append(p2.stderr.read()), daemon=True)
        te.start()
        td = None
        if p1:
            td = threading.Thread(target=lambda: derr.append(p1.stderr.read()), daemon=True)
            td.start()
        try:
            for ln in p2.stdout:
                k, _, v = ln.decode(errors="ignore").strip().partition("=")
                pr = self.progress
                if k == "frame" and v.isdigit():
                    pr["frames_done"] = int(v)
                    if total_frames:
                        pr["pct"] = min(0.999, int(v) / float(total_frames))
                elif k == "fps":
                    pr["fps"] = _f(v)
                elif k == "speed":
                    pr["speed"] = _f(v.rstrip("x"))
                elif k == "total_size" and v.isdigit():
                    pr["bytes"] = int(v)
            p2.wait()
            te.join(5)
            if td:
                p1.wait()
                td.join(5)
        finally:
            for p in self.procs:
                if p.poll() is None:
                    try:
                        os.kill(p.pid, signal.SIGCONT)
                        os.kill(p.pid, signal.SIGKILL)
                    except OSError:
                        pass
            for p in self.procs:
                PIDS.pop(str(p.pid), None)
            _write_pids()
        if self.stop_ev.is_set():
            raise Stopped()
        if p2.returncode != 0 or (p1 and p1.returncode not in (0,)):
            tail = (err[0] if err else b"").decode(errors="ignore").strip().splitlines()[-3:]
            return "encode failed: %s %s" % (" / ".join(tail), (derr[0] if derr else b"").decode(errors="ignore").strip()[-160:])
        self.progress["pct"] = 1.0
        return None


def _f(v):
    try:
        return float(v)
    except ValueError:
        return None


# ---------------------------------------------------------------------------------------------------------------- one clip: encode + verify
def _ffprobe_out(path):
    fp = decoders.ffprobe()
    try:
        r = subprocess.run([fp, "-v", "error", "-count_packets", "-print_format", "json", "-show_streams", "-show_format", path], capture_output=True, timeout=120)
        return json.loads(r.stdout.decode() or "{}") if r.returncode == 0 else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def _tcnorm(s):
    p = tcm.parse(s)
    return "%02d:%02d:%02d%s%02d" % (p[0], p[1], p[2], ";" if p[4] else ":", p[3]) if p else None


def verify_output(out, facts, preset, expect_tc, expect_frames, expect_audio):
    """Check a finished output against its source. -> {ok, checks: {name, fps, tc, reel, frames, audio}}. Every check carries want / got."""
    pj = _ffprobe_out(out)
    v = next((s for s in pj.get("streams", []) if s.get("codec_type") == "video"), {})
    aud = [s for s in pj.get("streams", []) if s.get("codec_type") == "audio"]
    tagged = [s.get("tags") or {} for s in pj.get("streams", [])] + [(pj.get("format") or {}).get("tags") or {}]      # MXF keeps the start timecode on the container
    got_tc = next((_tcnorm(t.get("timecode")) for t in tagged if t.get("timecode")), None)
    got_reel = next((t.get("reel_name") for t in tagged if t.get("reel_name")), None)
    try:
        got_fps = Fraction(v.get("r_frame_rate") or "0/1")
    except (ValueError, ZeroDivisionError):
        got_fps = Fraction(0)
    want_fps = facts["ratio"]
    got_frames = int(v["nb_read_packets"]) if str(v.get("nb_read_packets") or "").isdigit() else None
    chk = {"name": {"ok": os.path.splitext(os.path.basename(out))[0] == facts["stem"], "want": facts["stem"], "got": os.path.splitext(os.path.basename(out))[0]},
           "fps": {"ok": bool(got_fps) and abs(float(got_fps) - float(want_fps)) < 1e-4 * float(want_fps), "want": str(want_fps), "got": str(got_fps)},
           "tc": {"ok": _tcnorm(expect_tc) == got_tc, "want": _tcnorm(expect_tc), "got": got_tc},
           "frames": {"ok": expect_frames is None or got_frames == expect_frames, "want": expect_frames, "got": got_frames},
           "reel": {"ok": got_reel == facts["reel"] or preset["codec"] == "player" or out.lower().endswith(".mxf") or (expect_tc is None and got_tc is None and got_reel is None),
                    "want": facts["reel"], "got": got_reel,
                    **({"note": "MXF carries the tape name in the ALE"} if out.lower().endswith(".mxf") else {}),
                    **({"note": "no timecode track, so the mov has no place for a reel tag (ffmpeg writes reel_name only with a tmcd track); the name is the file name"} if expect_tc is None and got_reel is None else {})}}
    if expect_audio is not None:
        chk["audio"] = {"ok": len(aud) >= expect_audio, "want": expect_audio, "got": len(aud), "channels": [int(a.get("channels") or 0) for a in aud]}
    return {"ok": all(c["ok"] for c in chk.values()), "checks": chk, "w": v.get("width"), "h": v.get("height"), "codec": v.get("codec_name"), "profile": v.get("profile")}


def verify_sync(out, facts, info, preset, win=3.0, rate=48000):
    """D9: is the recorder sound in the finished proxy where the link says it is? Decode the proxy's recorder stream at three points and the recorder file at the same place and
    find the lag between them (GCC-PHAT, the matcher's own code). Within half a frame (a frame for AAC, whose encoder adds its own priming) = in sync. A wrong sign or a dropped
    offset in the encoder shows as many frames. -> {ok True|False|None (not enough sound to tell), lags_frames, points, tolerance_frames}; None when nothing to check."""
    links = info.get("sound_links") or []
    if not links or info.get("audio") not in ("synced", "camera+synced"):
        return None
    from . import avsync, bwf, soundqc
    if not avsync.HAVE_NP:
        return None
    np = avsync.np
    fps = float(facts["fps"])
    dur = facts["frames"] / fps
    prev = int(info.get("audio_prev") or 0)
    player = CODECS[preset["codec"]]["fam"] == "player"
    first = sorted(links, key=lambda l: (l["lane"], l["fam_idx"]))[0]
    tol = (1.0 if CODECS[preset["codec"]]["fam"] in ("h264", "h265", "player") else 0.5) / fps
    lags, tried = [], 0
    ff = meta.tool("ffmpeg")
    for p in (0.15, 0.5, 0.85):
        t = dur * p
        if t + win > dur:
            continue
        lk = next((l for l in links if l["lane"] == first["lane"] and l["fam_idx"] == first["fam_idx"] and l["seg"][0] <= t and t + win <= l["seg"][1]), None)
        if lk is None:
            continue
        tried += 1
        r = subprocess.run([ff, "-v", "error", "-ss", "%.6f" % t, "-t", "%.3f" % win, "-i", out, "-map", "0:a:%d" % prev, "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"], capture_output=True, timeout=60)
        x = np.frombuffer(r.stdout, dtype=np.float32)
        if len(x) < rate or float(np.abs(x).max()) < 1e-4:
            continue
        iw = bwf.read(lk["path"])
        if not iw.get("ok"):
            continue
        start = int(lk["offset"] + t * lk["rate"])
        pad = int(0.5 * rate)
        s0 = start - pad
        blk = soundqc.read_block(lk["path"], iw, max(0, s0), len(x) + 2 * pad)
        if blk is None or not len(blk):
            continue
        ref = blk.mean(axis=1) if (player or blk.shape[1] == 1) else blk[:, 0]
        if player and lk["mix"]:
            ref = blk[:, [c - 1 for c in lk["mix"]]].mean(axis=1)
        ref = np.concatenate([np.zeros(max(0, -s0), np.float32), ref.astype(np.float32)])
        if len(ref) < len(x):
            continue
        lag, z = avsync._gcc(ref, x, rate)
        if lag is None or avsync._conf(z) < avsync.MATCH_MIN:
            continue
        lags.append(round((lag - pad) / float(rate) * fps, 3))
    if not lags:
        return {"ok": None, "lags_frames": [], "points": tried, "tolerance_frames": round(tol * fps, 2)}
    return {"ok": all(abs(l) <= tol * fps + 1e-6 for l in lags), "lags_frames": lags, "points": tried, "tolerance_frames": round(tol * fps, 2)}


def _may_replace(path, replace_ok):
    """An existing file is only ever replaced when it is OUR OWN earlier output: a player proxy under _DIT-PROXIES, or a path the queue itself made before (replace_ok)."""
    return bool(replace_ok) or scratch.is_ours(path)


def _unique(path):
    """path, or path-2 / -3 ... when the name is taken (the same rule the standalone export uses)."""
    if not os.path.lexists(path):
        return path
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.lexists("%s-%d%s" % (base, n, ext)):
        n += 1
    return "%s-%d%s" % (base, n, ext)


def encode_clip(facts, preset, out_final, runner, hw_first=True, verify=True, replace_ok=False):
    """Encode one source file to out_final (via a .part file next to it). -> {ok, verify, bytes, secs, frames, reason, info}. Raises Stopped.
    A file that already sits at out_final is never replaced unless it is our own earlier output (replace_ok / a player proxy): a verified original is refused, not overwritten."""
    if os.path.lexists(out_final) and not _may_replace(out_final, replace_ok):
        return {"ok": False, "reason": "a file named %s already exists there: it is not replaced" % os.path.basename(out_final)}
    lutinfo = None
    if preset["lut"]["on"]:
        log_name, _b = luts.detect_log(facts["tech"], facts["fam"], None)
        lutinfo = luts.resolve(preset["lut"], log_name)
        if lutinfo is None and preset["lut"]["source"] != "auto":
            return {"ok": False, "reason": "the chosen LUT is not available"}
        if facts["fam"] in ("braw", "r3d", "arri") and preset["lut"]["source"] == "auto":
            lutinfo = None                              # the vendor decode is already Rec.709: no viewing LUT on top
    part = os.path.splitext(out_final)[0] + ".part-%d" % os.getpid() + os.path.splitext(out_final)[1]
    d = os.path.dirname(out_final)
    tmpd = None
    t0 = time.time()
    if facts["fam"] in ("r3d", "arri"):
        # RED / ARRIRAW: the vendor tool writes the whole clip as ONE ProRes file (Rec.709, at most the output width) next to the output; the encode below reads it. A ProRes file of ~100 Mbit/s
        # instead of one uncompressed TIFF per frame: a long take never fills the destination drive.
        tmpd = tempfile.mkdtemp(prefix="dit-px-", dir=d)
        q = "hq" if CODECS[preset["codec"]]["fam"] in ("prores", "dnxhr") else "lt"
        wout = out_dims(facts["tech"].get("width") or 1920, facts["tech"].get("height") or 1080, preset["res"])[0]
        vargv, inter, venv, verr = decoders.intermediate_cmd(facts["fam"], facts["path"], wout, tmpd, q)
        if verr:
            _cleanup_dir(tmpd)
            return {"ok": False, "reason": verr}
        try:
            verr = runner.run_tool(vargv, venv, cwd=tmpd)
        except Stopped:
            _cleanup_dir(tmpd)
            raise
        if verr or not os.path.isfile(inter):
            _cleanup_dir(tmpd)
            return {"ok": False, "reason": verr or "the decoder made no picture"}
        pj = _ffprobe_out(inter)
        n_in = next((int(s["nb_read_packets"]) for s in pj.get("streams", []) if s.get("codec_type") == "video" and str(s.get("nb_read_packets") or "").isdigit()), None)
        facts = {**facts, "inter": inter, "inter_audio": [int(s.get("channels") or 1) for s in pj.get("streams", []) if s.get("codec_type") == "audio"]}
        if n_in and not facts.get("frames"):
            facts["frames"] = n_in                       # the header's frame count wins; a decoder that returned a different number fails the verification instead of being trusted
    err = None
    try:
        for hw in ([True, False] if hw_first and HW and CODECS[preset["codec"]]["fam"] in ("prores", "h264", "h265", "player") else [False]):
            try:
                dec, argv, info = build_cmd(facts, preset, part, hw, lutinfo, facts["frames"])
            except OSError as e:
                return {"ok": False, "reason": str(e)}
            info["hardware_encode"] = bool(hw)                  # what really ran, so the energy estimate does not claim hardware for a software fallback
            err = runner.run(dec, argv, facts["frames"], info.get("env"))
            if err is None:
                break
            _unlink(part)
        if err:
            return {"ok": False, "reason": err[-300:]}
        if os.path.lexists(out_final) and not _may_replace(out_final, replace_ok):      # appeared while we encoded
            return {"ok": False, "reason": "a file named %s appeared there meanwhile: it is not replaced" % os.path.basename(out_final)}
        os.rename(part, out_final)
    except Stopped:
        _unlink(part)
        raise
    finally:
        _unlink(part)
        if tmpd:
            _cleanup_dir(tmpd)
    if not verify:
        return {"ok": True, "bytes": os.path.getsize(out_final), "secs": round(time.time() - t0, 2), "frames": facts["frames"], "info": info}
    tl = track_tc(preset, facts["tc"], facts["fps"])
    exp_audio = None if info["audio"] == "none" else 1
    ver = verify_output(out_final, facts, preset, tl, facts["frames"], exp_audio)
    try:
        sv = verify_sync(out_final, facts, info, preset)
    except Exception:
        log.exception("proxy sound sync check")
        sv = None
    if sv is not None:
        ver["sync"] = sv
        if sv["ok"] is not None:
            ver["checks"]["sync"] = {"ok": sv["ok"], "want": "0 frames (within %s)" % sv["tolerance_frames"], "got": sv["lags_frames"]}
            ver["ok"] = all(c["ok"] for c in ver["checks"].values())
    try:
        from . import names as _names
        pid = (db.one("SELECT project_id FROM job WHERE id=?", (facts["job_id"],)) or {}).get("project_id")
        nv = _names.names_version(pid)["version"] if pid is not None else 0
    except Exception:
        nv = 0
    ver["applied"] = {"lut": info.get("lut"), "audio": info.get("audio"), "audio_detail": info.get("audio_detail"), "size": [info.get("W"), info.get("H")], "names_version": nv}
    return {"ok": ver["ok"], "verify": ver, "bytes": os.path.getsize(out_final), "secs": round(time.time() - t0, 2), "frames": facts["frames"], "info": info,
            "reason": None if ver["ok"] else "verification failed: " + ", ".join(k for k, c in ver["checks"].items() if not c["ok"])}


def _cleanup_dir(d):
    """Our own `dit-px-*` scratch folder: its files, then the empty folder (dit/scratch.py refuses anything else)."""
    for f in glob.glob(os.path.join(d, "*")):
        _unlink(f)
    try:
        scratch.drop_empty_dir(d)
    except (OSError, ValueError):
        pass


def _unlink(p):
    try:
        scratch.drop(p)                                  # our own scratch / half-written files only (dit/scratch.py refuses anything else)
    except (OSError, ValueError):
        pass


# ---------------------------------------------------------------------------------------------------------------- destinations
def _dest_guard(root):
    """A chosen destination: mounted, not the boot disk, never a system or protected volume (name or UUID), never the Drive-copy volume (the live Drive mirror)."""
    try:
        why = guard._mounted(root)
        if why:
            return why
        nm = os.path.basename(root.rstrip("/"))
        if guard.excluded_name(nm):
            return "excluded volume"
        if guard.is_drive_copy(nm):
            return guard.PROTECTED_DRIVE_TEXT
        if guard.excluded_uuid(guard.volume_uuid(root)):
            return "excluded volume"
        if _looks_like_card(root):
            return "that looks like a camera card: proxies and dailies never go onto a card"
    except OSError as e:
        return "unreadable (%s)" % e.strerror
    return None


def _looks_like_card(root):
    """A camera card: the same test the Player export and the offload side use (volumes.is_card_root), which also covers our own card-id marker and RED/ARRI roll folders."""
    if not root or root == "/":
        return False
    from . import volumes
    return volumes.is_card_root(root)


def _custom_problem(path, job_ids):
    """Extra checks for a custom folder, per job: never inside the job's own offload copies (verified originals), never on the card the footage was read from."""
    p = os.path.realpath(os.path.expanduser(path))
    for jid in sorted(set(int(x) for x in job_ids)):
        for d in db.q("SELECT root, rel_dir FROM job_dest WHERE job_id=? AND root IS NOT NULL", (jid,)):
            tree = os.path.realpath(os.path.join(d["root"], d["rel_dir"] or ""))
            if p == tree or p.startswith(tree.rstrip(os.sep) + os.sep):
                return "that folder is inside the offloaded copy (%s): dailies never go in with the verified originals" % os.path.basename(d["root"].rstrip("/"))
        j = db.one("SELECT source_path FROM job WHERE id=?", (jid,)) or {}
        sp = j.get("source_path")
        if sp and os.path.exists(sp):
            try:
                probe = p if os.path.exists(p) else os.path.dirname(p)
                if os.stat(sp).st_dev == os.stat(probe).st_dev and _looks_like_card(mount_root(sp)):
                    return "that is the card the footage was read from: nothing is ever written to a card"
            except OSError:
                pass
    return None


def mount_root(path):
    p = os.path.abspath(path)
    while p != "/" and not guard.is_mount_root(p):
        p = os.path.dirname(p)
    return p


def roll_of(job_id):
    j = db.one("SELECT roll, card_label, source_name FROM job WHERE id=?", (job_id,)) or {}
    return folder_name(j.get("roll") or j.get("card_label") or j.get("source_name") or "job-%d" % job_id)


def out_path_for(pj, job_id, rel):
    """-> (root, out_rel, reason). out_rel is below root; root is a proven volume."""
    preset = json.loads(pj["preset_json"])
    dest = json.loads(pj["dest_json"] or "{}")
    ext = ext_of(preset)
    stem = os.path.splitext(rel)[0]
    if pj["kind"] == "player":
        d, root, folder = proxy.target_for(job_id)
        if d is None:
            return None, None, folder
        return root, "/".join(x for x in (projroot.player_dir(d.get("rel_dir")), stem + ".mp4") if x), None
    if dest.get("mode") == "custom" and dest.get("path"):
        root = mount_root(dest["path"])
        why = _dest_guard(root) or _custom_problem(dest["path"], [job_id])
        if why:
            return None, None, "destination refused: %s" % why
        base = os.path.relpath(os.path.abspath(dest["path"]), root)
        base = "" if base == "." else base
        return root, "/".join(x for x in (base, roll_of(job_id), stem + "." + ext) if x), None
    d, root, folder = proxy.target_for(job_id)
    if d is None:
        return None, None, folder
    return root, "/".join((folder, folder_name(preset["name"]), roll_of(job_id), stem + "." + ext)), None


# ---------------------------------------------------------------------------------------------------------------- the queue
LIVE = {}                                    # pjob id -> {"clip": rel, **runner.progress}; memory only
PROGRESS_STATES = ("queued", "running", "paused", "stopped")


def _now():
    return db.now()


def create_job(preset, clip_refs, dest=None, name=None, auto=False, kind="dailies", top=False):
    """Queue a job. clip_refs: [(job_id, rel)] of SOURCE files (strict presets: one entry per file; the player preset: one per take). -> job id."""
    preset = normalize(preset) if not preset.get("internal") else normalize(preset)
    if kind == "dailies" and preset.get("internal"):
        raise ValueError("the player preset is internal")
    seen, rows = set(), []
    for jid, rel in clip_refs:
        if (jid, rel) in seen:
            continue
        seen.add((jid, rel))
        rows.append((int(jid), rel))
    if not rows:
        raise ValueError("no clips to make")
    dest = dest or {"mode": "default"}
    if dest.get("mode") == "custom":
        if not dest.get("path"):
            raise ValueError("destination path missing")
        why = _dest_guard(mount_root(dest["path"])) or _custom_problem(dest["path"], [r[0] for r in rows])
        if why:
            raise ValueError("destination refused: %s" % why)
    pos = (db.one("SELECT COALESCE(MIN(pos),1)-1 p FROM pjob WHERE state IN ('queued','running','paused','stopped')")["p"] if top
           else (db.one("SELECT COALESCE(MAX(pos),0)+1 p FROM pjob")["p"]))
    pid = db.run("INSERT INTO pjob(name,kind,preset_json,dest_json,state,pos,created,auto) VALUES(?,?,?,?,?,?,?,?)",
                 (name or preset["name"], kind, json.dumps(preset), json.dumps(dest), "queued", pos, _now(), int(bool(auto))))
    for jid, rel in rows:
        fr = None
        try:
            c = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (jid, rel))
            fr = proxy.frames_of((json.loads(c["meta_json"] or "{}").get("technical") or {})) if c else None
        except Exception:
            pass
        db.run("INSERT OR IGNORE INTO pjob_clip(pjob,job_id,rel,state,frames) VALUES(?,?,?,?,?)", (pid, jid, rel, "queued", fr))
    WORKER and WORKER.wake()
    return pid


def expand_selection(clip_ids=None, roll=None):
    """Clip ids (from the library) and / or a roll (a job id or card label) -> the media files to make, as [(job_id, rel)]. Every member of a chaptered take is listed (1:1 per file)."""
    out = []
    for cid in clip_ids or []:
        jid, rel = proxy.parse_id(cid) if isinstance(cid, str) else (int(cid["job_id"]), cid["rel"])
        members, _tk, _m = proxy.take_of(jid, rel)
        out += [(jid, m) for m in members]
    if roll not in (None, ""):
        jobs = [int(roll)] if str(roll).isdigit() else [r["id"] for r in db.q("SELECT id FROM job WHERE card_label=? OR roll=? OR source_name=?", (roll, roll, roll))]
        for jid in jobs:
            for r in db.q("SELECT rel, meta_json FROM clip WHERE job_id=? ORDER BY rel", (jid,)):
                m = json.loads(r["meta_json"] or "{}")
                if m.get("kind") == "sound" or not meta.is_media(r["rel"]) or os.path.splitext(r["rel"])[1].lower() in (".wav", ".bwf", ".mp3", ".aac", ".m4a", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".dng", ".exr", ".dpx"):
                    continue
                t = m.get("technical") or {}
                if not t.get("width") and decoders.family(r["rel"], t) == "ffmpeg":
                    continue
                out.append((jid, r["rel"]))
    return out


# Energy per frame, joules per megapixel of output: MEASURED on this Mac (see the report, "Energy"), then converted with dit/power.py's fixed power model. Until a job has run, the table
# estimates it; once frames are done the job's own measured cpu-seconds replace the estimate.
# MEASURED 2026-11-08 on this Mac (bundled ffmpeg 9.0.2, 1080p25 source, taskpolicy -b): (cpu ms per frame, wall ms per frame) at 1920x1080. Joules come from power.joules().
MEASURED_1080P = {("prores", True): (34.5, 15.0), ("prores", False): (420.0, 195.0), ("dnxhr", False): (48.6, 21.1), ("h264", True): (14.5, 8.0), ("h264", False): (125.2, 53.8),
                  ("h265", True): (18.5, 9.6), ("h265", False): (260.7, 107.8), ("player", False): (61.4, 25.4),
                  ("player", True): (14.5, 8.0)}      # the player proxy on the media engine: estimated from the measured h264 hardware row (same encoder, same size) until it is measured on a real job
J_PER_MPIX = {k: power.joules(c / 1000.0, w / 1000.0, k[1]) / 2.0736 for k, (c, w) in MEASURED_1080P.items()}


def energy_view(j, frames_total, frames_done):
    """{estimate_pct, spent_pct, joules, basis}: about how much battery the whole job takes."""
    try:
        preset = json.loads(j["preset_json"])
        fam = CODECS[preset["codec"]]["fam"]
        hw = fam in ("prores", "h264", "h265", "player") and HW
        tgt = preset.get("res") or {}
        w, h = out_dims(1920 * 2, 1080 * 2, tgt) if tgt.get("mode") in ("half", "quarter", "full") else out_dims(3840, 2160, tgt)
        mpix = w * h / 1e6
        per = J_PER_MPIX.get((fam, hw), J_PER_MPIX.get((fam, False), 2.5))
        total_j = (frames_total or 0) * mpix * per
        spent = power.joules(j.get("cpu_secs") or 0, j.get("busy_secs") or 0, hw) if j.get("busy_secs") else 0.0
        basis = "estimate from measured energy per frame"
        if frames_done and spent:
            total_j = spent / frames_done * frames_total if frames_total else total_j
            basis = "measured on this job so far"
        return {"estimate_pct": power.battery_pct_for(total_j), "spent_pct": power.battery_pct_for(spent), "joules": round(total_j), "hardware_encode": hw, "basis": basis}
    except Exception:
        return None


def _view(j, with_clips=True):
    clips = db.q("SELECT job_id,rel,state,out_root,out_rel,verify_json,reason,frames,bytes,secs FROM pjob_clip WHERE pjob=? ORDER BY rowid", (j["id"],))
    n = len(clips)
    done = sum(1 for c in clips if c["state"] in ("done", "failed", "skipped"))
    ok = sum(1 for c in clips if c["state"] == "done")
    failed = sum(1 for c in clips if c["state"] == "failed")
    tot_fr = sum(c["frames"] or 0 for c in clips)
    done_fr = sum((c["frames"] or 0) for c in clips if c["state"] == "done")
    live = LIVE.get(j["id"]) or {}
    cur_fr = live.get("frames_done") or 0
    busy = (j.get("busy_secs") or 0) + ((time.time() - live["t0"]) if live.get("t0") else 0)
    rate = (done_fr + cur_fr) / busy if busy > 1 and (done_fr + cur_fr) else None
    eta = round((tot_fr - done_fr - cur_fr) / rate) if rate and tot_fr else None
    dest = json.loads(j["dest_json"] or "{}")
    free = None
    for c in clips:
        if c["out_root"]:
            free = guard.free_bytes(c["out_root"]); break
    v = {"id": j["id"], "name": j["name"], "kind": j["kind"], "state": j["state"], "pos": j["pos"], "auto": bool(j["auto"]), "preset": json.loads(j["preset_json"]), "dest": dest, "created": j["created"],
         "started": j["started"], "finished": j["finished"], "reason": j["reason"], "clips_total": n, "clips_done": done, "clips_ok": ok, "clips_failed": failed, "bytes_out": j["bytes_out"] + (live.get("bytes") or 0),
         "elapsed": round(busy), "eta_s": eta, "frames_total": tot_fr or None, "frames_done": done_fr + cur_fr, "pct": round((done_fr + cur_fr) / tot_fr, 4) if tot_fr else (round(done / n, 4) if n else 0), "free_bytes": free,
         "waiting": (WORKER.waiting.get(j["id"]) if WORKER and j["state"] in ("queued", "running") else None), "energy": energy_view(j, tot_fr, done_fr + cur_fr),
         "current": ({"rel": live.get("clip"), "frames_done": live.get("frames_done"), "frames_total": live.get("frames_total"), "encode_fps": live.get("fps"), "speed": live.get("speed"), "pct": live.get("pct"),
                      "suspended": live.get("suspended")} if live.get("clip") else None)}
    if with_clips:
        v["clips"] = [{"clip_id": proxy.clip_id(c["job_id"], c["rel"]), "job_id": c["job_id"], "rel": c["rel"], "state": c["state"], "out": c["out_rel"], "reason": c["reason"], "frames": c["frames"], "bytes": c["bytes"],
                       "secs": c["secs"], "verify": json.loads(c["verify_json"]) if c["verify_json"] else None} for c in clips]
    return v


def queue_view(with_clips=True, kinds=("dailies",)):
    from . import visible                                          # SETTLED proxy / dailies jobs (done, cancelled) of a soft-deleted project are not listed (display filter; the rows stay)
    js = db.q("SELECT * FROM pjob WHERE kind IN (%s) AND state!='cancelled' AND NOT %s ORDER BY pos, id" % (",".join("?" * len(kinds)), visible.hidden_pjob_sql("pjob")), kinds)
    copying = bool(getattr(WORKER and WORKER.hub, "running", None))
    dead = {r["id"] for r in db.q("SELECT id FROM pjob WHERE %s" % visible.pjob_project_deleted_sql("pjob"))} if js else set()       # unsettled rows of a deleted project stay, tagged
    return {"jobs": [{**_view(j, with_clips), "project_deleted": j["id"] in dead} for j in js], "hold": bool(db.get_setting("queue_hold", False)), "paused": bool(db.get_setting("queue_paused", False)),
            "parallel": int(db.get_setting("queue_parallel", 1) or 1), "offload_running": copying, "worker": bool(WORKER and WORKER.is_alive())}


def job_view(pid):
    j = db.one("SELECT * FROM pjob WHERE id=?", (pid,))
    if not j:
        raise KeyError("no such job")
    return _view(j)


def live_view():
    """Small payload for the live channel (SSE): running dailies jobs and their current clip."""
    out = []
    for pid, l in list(LIVE.items()):
        j = db.one("SELECT id,name,kind,state FROM pjob WHERE id=?", (pid,))
        if j and j["kind"] == "dailies":
            out.append({"id": pid, "name": j["name"], "state": j["state"], "clip": l.get("clip"), "frames_done": l.get("frames_done"), "frames_total": l.get("frames_total"), "pct": l.get("pct"), "fps": l.get("fps"),
                        "speed": l.get("speed"), "suspended": l.get("suspended")})
    return out


def _set_job(pid, **kw):
    cols = ",".join("%s=?" % k for k in kw)
    db.run("UPDATE pjob SET %s WHERE id=?" % cols, (*kw.values(), pid))


def op(pid, action, arg=None):
    """pause | resume | stop | cancel | retry | move (arg: top | up | down | a position number). -> the job view."""
    j = db.one("SELECT * FROM pjob WHERE id=?", (pid,))
    if not j:
        raise KeyError("no such job")
    st = j["state"]
    if action == "pause":
        if st in ("queued", "running"):
            _set_job(pid, state="paused")
    elif action == "resume":
        if st in ("paused", "stopped"):
            _set_job(pid, state="queued", reason=None)
            if db.get_setting("queue_hold", False):
                db.set_setting("queue_hold", False)
    elif action == "stop":
        if WORKER and pid in WORKER.runners:
            _set_job(pid, state="stopped", reason="stopped by hand")
            WORKER.runners[pid].stop()
        elif st in ("queued", "paused"):
            _set_job(pid, state="stopped", reason="stopped by hand")
    elif action == "cancel":
        if WORKER and pid in WORKER.runners:
            _set_job(pid, state="cancelled", reason="cancelled by hand")
            WORKER.runners[pid].stop()
        elif st not in ("done", "cancelled"):
            _set_job(pid, state="cancelled", reason="cancelled by hand", finished=_now())
        db.run("UPDATE pjob_clip SET state='cancelled' WHERE pjob=? AND state IN ('queued','running')", (pid,))
    elif action == "start-now":
        db.run("UPDATE pjob SET override=1 WHERE id=?", (pid,))
        if st in ("paused", "stopped"):
            _set_job(pid, state="queued", reason=None)
        if WORKER:
            WORKER.waiting.pop(pid, None)
    elif action == "retry":
        n = db.one("SELECT COUNT(*) n FROM pjob_clip WHERE pjob=? AND state='failed'", (pid,))["n"]
        if not n:
            raise ValueError("no failed clips in this job")
        db.run("UPDATE pjob_clip SET state='queued', reason=NULL, verify_json=NULL WHERE pjob=? AND state='failed'", (pid,))
        _set_job(pid, state="queued", reason=None, finished=None)
    elif action == "move":
        others = db.q("SELECT id,pos FROM pjob WHERE id!=? AND state!='cancelled' ORDER BY pos, id", (pid,))
        if arg == "top" or arg == 0 or str(arg) == "0":
            newpos = (others[0]["pos"] - 1) if others else 1
        elif arg == "up":
            below = [o for o in others if o["pos"] <= j["pos"]]
            newpos = (below[-2]["pos"] + below[-1]["pos"]) / 2 if len(below) >= 2 else ((below[-1]["pos"] - 1) if below else j["pos"])
        elif arg == "down":
            above = [o for o in others if o["pos"] > j["pos"]]
            newpos = (above[0]["pos"] + above[1]["pos"]) / 2 if len(above) >= 2 else ((above[0]["pos"] + 1) if above else j["pos"])
        elif str(arg).lstrip("-").isdigit():
            k = max(0, min(int(arg), len(others)))               # 0-based place in the list
            newpos = (others[k - 1]["pos"] + others[k]["pos"]) / 2 if 0 < k < len(others) else ((others[0]["pos"] - 1) if k == 0 and others else ((others[-1]["pos"] + 1) if others else 1))
        else:
            raise ValueError("move is top, up, down or a position")
        _set_job(pid, pos=newpos)
    else:
        raise ValueError("unknown action")
    WORKER and WORKER.wake()
    return job_view(pid)


def stop_all():
    db.set_setting("queue_hold", True)
    for pid in list(WORKER.runners) if WORKER else []:
        _set_job(pid, state="stopped", reason="stopped (stop all)")
        WORKER.runners[pid].stop()
    for j in db.q("SELECT id FROM pjob WHERE state='queued'"):
        pass
    return queue_view()


def set_all(paused):
    db.set_setting("queue_paused", bool(paused))
    if not paused:
        db.set_setting("queue_hold", False)
    WORKER and WORKER.wake()
    return queue_view()


# ---------------------------------------------------------------------------------------------------------------- the worker
WORKER = None


class Worker(threading.Thread):
    def __init__(self, hub):
        global WORKER
        super().__init__(daemon=True, name="dit-dailies")
        self.hub = hub
        self.cv = threading.Condition()
        self.stop_ev = threading.Event()
        self.runners = {}                       # pjob id -> Runner of the clip being made
        self.claim_lock = threading.Lock()
        self.mon_ev = threading.Event()
        self.waiting = {}                       # pjob id -> why it is not starting (power saver)
        self.threads = []
        self.seen = set()
        WORKER = self
        self.recover()

    # --- restart / reboot
    def recover(self):
        reap_orphans()
        for c in db.q("SELECT pc.pjob, pc.job_id, pc.rel, pc.out_root, pc.out_rel FROM pjob_clip pc WHERE pc.state='running'"):
            if c["out_root"] and c["out_rel"]:
                base = os.path.join(c["out_root"], c["out_rel"])
                for f in glob.glob(os.path.splitext(base)[0] + ".part-*" + os.path.splitext(base)[1]):
                    _unlink(f)                  # our own half-written file, named .part-<pid>
                for dd in glob.glob(os.path.join(os.path.dirname(base), "dit-px-*")):
                    _cleanup_dir(dd)            # the RED / ARRI decode folder of the clip that was running
            db.run("UPDATE pjob_clip SET state='queued' WHERE pjob=? AND job_id=? AND rel=?", (c["pjob"], c["job_id"], c["rel"]))
        db.run("UPDATE pjob SET state='queued' WHERE state='running'")
        try:
            sweep_leftovers()
        except Exception:
            log.exception("sweep leftovers")

    def wake(self):
        with self.cv:
            self.cv.notify_all()

    def stop(self):
        self.stop_ev.set()
        for r in list(self.runners.values()):
            r.stop()
        self.wake()

    def copying(self):
        return bool(getattr(self.hub, "running", None))

    # --- claim the next clip
    def claim(self):
        with self.claim_lock:
            if db.get_setting("queue_hold", False):
                return None
            for j in db.q("SELECT * FROM pjob WHERE state IN ('queued','running') ORDER BY pos, id"):
                if j["id"] in self.runners:
                    continue
                c = db.one("SELECT * FROM pjob_clip WHERE pjob=? AND state='queued' ORDER BY rowid LIMIT 1", (j["id"],))
                if not c:
                    self._finish(j["id"])
                    continue
                ok, why = power.gate(light=False, override=bool(j["override"]))
                if not ok:
                    self.waiting[j["id"]] = why                  # Power saver: below the battery floor. "Start now" lifts it for this job.
                    continue
                self.waiting.pop(j["id"], None)
                db.run("UPDATE pjob_clip SET state='running' WHERE pjob=? AND job_id=? AND rel=?", (j["id"], c["job_id"], c["rel"]))
                if j["state"] != "running" or not j["started"]:
                    _set_job(j["id"], state="running", started=j["started"] or _now())
                self.runners[j["id"]] = Runner()
                return j, c
        return None

    def _finish(self, pid):
        j = db.one("SELECT * FROM pjob WHERE id=?", (pid,))
        if not j or j["state"] in ("cancelled", "stopped", "paused"):
            return
        n = db.one("SELECT SUM(state='failed') f, SUM(state='done') d, COUNT(*) n FROM pjob_clip WHERE pjob=?", (pid,))
        _set_job(pid, state="done" if not n["f"] else ("failed" if not n["d"] else "partial"), finished=_now())
        try:
            preset = json.loads(j["preset_json"])
            if preset.get("ale") and n["d"]:
                self._ale(pid, preset)
        except Exception:
            log.exception("ale")

    def _ale(self, pid, preset):
        from . import ale
        by = {}
        for c in db.q("SELECT job_id,out_root,out_rel FROM pjob_clip WHERE pjob=? AND state='done'", (pid,)):
            parts = c["out_rel"].split("/")
            rd = "/".join(parts[:parts.index(roll_of(c["job_id"])) + 1]) if roll_of(c["job_id"]) in parts else os.path.dirname(c["out_rel"])        # the roll folder
            by.setdefault((c["job_id"], c["out_root"], rd), []).append(c)
        for (jid, root, d), _cs in by.items():
            data, _w = ale.build([jid], {"copy": "A"})
            with open(_unique(os.path.join(root, d, roll_of(jid) + ".ale")), "xb") as f:          # "x": never replaces a file that is already there
                f.write(data)

    # --- one clip
    def work(self, j, c):
        pid, jid, rel = j["id"], c["job_id"], c["rel"]
        runner = self.runners[pid]
        preset = json.loads(j["preset_json"])
        t0 = time.time()
        ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
        LIVE[pid] = {"clip": rel, "t0": LIVE.get(pid, {}).get("t0") or t0, **runner.progress}
        res = {"ok": False, "reason": "internal error"}
        try:
            if j["kind"] == "setup":
                from . import firstrun
                res = firstrun.run_install(c["rel"], runner)
            elif j["kind"] == "player":
                res = self.work_player(j, c, runner)
            else:
                root, out_rel, why = out_path_for(j, jid, rel)
                if why:
                    res = {"ok": False, "reason": why}
                else:
                    facts = source_facts(jid, rel)
                    guard.safe_mkdirs(root, os.path.dirname(out_rel))
                    out = os.path.join(root, out_rel)
                    # A file is ours only when this queue wrote it: a row that finished it ('done', or bytes recorded) carries this path. out_root/out_rel are written on a row only
                    # when the name is free or already ours (below), so a refused run of a name that already existed leaves no claim and a retry cannot replace that file.
                    ours = bool(db.one("SELECT 1 x FROM pjob_clip WHERE out_root=? AND out_rel=? AND (state='done' OR COALESCE(bytes,0)>0)", (root, out_rel)))
                    if ours or not os.path.lexists(out):
                        db.run("UPDATE pjob_clip SET out_root=?, out_rel=? WHERE pjob=? AND job_id=? AND rel=?", (root, out_rel, pid, jid, rel))
                    if os.path.isfile(out) and not os.path.isfile(out + ".dit-never"):
                        taken = db.one("SELECT 1 x FROM pjob_clip WHERE out_root=? AND out_rel=? AND NOT (pjob=? AND job_id=? AND rel=?) AND state='done'", (root, out_rel, pid, jid, rel))
                        if taken:
                            raise OSError("name collision: another source already made %s" % os.path.basename(out))
                    res = encode_clip(facts, preset, out, runner, replace_ok=ours)
        except Stopped:
            res = {"stopped": True}
        except (KeyError, OSError, guard.GuardError, ValueError) as e:
            res = {"ok": False, "reason": str(e)}
        except Exception as e:
            log.exception("dailies clip %s %s", pid, rel)
            res = {"ok": False, "reason": "internal error: %s" % type(e).__name__}
        busy = time.time() - t0
        cpu = 0.0
        if int(db.get_setting("queue_parallel", 1) or 1) == 1:
            r1 = resource.getrusage(resource.RUSAGE_CHILDREN)
            cpu = max(0.0, (r1.ru_utime + r1.ru_stime) - (ru0.ru_utime + ru0.ru_stime))
        db.run("UPDATE pjob SET cpu_secs=cpu_secs+? WHERE id=?", (cpu, pid))
        cur = db.one("SELECT state FROM pjob WHERE id=?", (pid,)) or {}
        if res.get("stopped"):
            db.run("UPDATE pjob_clip SET state=? WHERE pjob=? AND job_id=? AND rel=?", ("queued" if cur.get("state") != "cancelled" else "cancelled", pid, jid, rel))
        else:
            db.run("UPDATE pjob_clip SET state=?, verify_json=?, reason=?, bytes=?, secs=? WHERE pjob=? AND job_id=? AND rel=?",
                   ("done" if res.get("ok") else "failed", json.dumps(res.get("verify")) if res.get("verify") else None, res.get("reason"), res.get("bytes"), res.get("secs"), pid, jid, rel))
        db.run("UPDATE pjob SET bytes_out=bytes_out+?, busy_secs=busy_secs+? WHERE id=?", (res.get("bytes") or 0, busy, pid))
        self.runners.pop(pid, None)
        LIVE.pop(pid, None)

    def work_player(self, j, c, runner):
        return proxy.build_player(c["job_id"], c["rel"], runner)

    IDLE_WAIT = 60.0                            # an idle lane sleeps this long (woken at once by a new job, an operation, or the end of an offload): the server's idle CPU is ~0

    def lane(self, idx):
        while not self.stop_ev.is_set():
            if idx >= int(db.get_setting("queue_parallel", 1) or 1) or self.copying() or db.get_setting("queue_paused", False):
                with self.cv:
                    self.cv.wait(self.IDLE_WAIT)
                continue
            got = None
            try:
                got = self.claim()
            except Exception:
                log.exception("claim")
            if not got:
                try:
                    self.scan()
                except Exception:
                    log.exception("scan")
                with self.cv:
                    self.cv.wait(self.IDLE_WAIT if not self.waiting else 120.0)     # below the battery floor: look again in 2 minutes (or at once on Start now / charging wake)
                continue
            self.mon_ev.set()
            self.work(*got)

    def monitor(self):
        """Freeze our encodes while a card copies, or while paused; thaw them after. Mirrors live progress into LIVE. Sleeps (no ticking) while nothing is encoding."""
        while not self.stop_ev.is_set():
            if not self.runners:
                self.mon_ev.wait()
                self.mon_ev.clear()
                continue
            hold = self.copying() or bool(db.get_setting("queue_paused", False))
            for pid, r in list(self.runners.items()):
                st = (db.one("SELECT state FROM pjob WHERE id=?", (pid,)) or {}).get("state")
                if hold or st == "paused":
                    r.suspend()
                else:
                    r.resume()
                if pid in LIVE:
                    LIVE[pid].update(r.progress)
                    LIVE[pid]["suspended"] = r.suspended
            self.stop_ev.wait(1.0)

    def scan(self):
        """Queue by themselves: the setting auto_dailies_preset after each finished offload (OFF by default), and the player proxy (make_proxies)."""
        since = db.get_setting("proxy_since", None)
        if not since:
            db.set_setting("proxy_since", _now())
            return
        pre = db.get_setting("auto_dailies_preset", "") or ""
        mk = bool(db.get_setting("make_proxies", True))
        if not pre and not mk:
            return
        for jb in db.q("SELECT id FROM job WHERE state IN ('done','one_copy') AND meta_done=1 AND finished>=? ORDER BY id", (since,)):
            if jb["id"] in self.seen or (node.slot() >= 0 and node.slot_of(jb["id"]) != node.slot()):
                continue
            self.seen.add(jb["id"])
            files = expand_selection(roll=jb["id"])
            if not files:
                continue
            if mk:
                tk, done = [], set()
                for jid, rel in files:
                    if rel in done:
                        continue
                    members, _t, metas = proxy.take_of(jid, rel)
                    done.update(members)
                    if not metas[members[0]].get("proxy"):
                        tk.append((jid, members[0]))
                if tk:
                    create_job(BUILTIN["player"], tk, kind="player", name="Player proxies (auto)", auto=True)
            if pre:
                try:
                    create_job(get_preset(pre), files, name=get_preset(pre)["name"] + " (auto)", auto=True)
                except (KeyError, ValueError):
                    log.exception("auto dailies preset %s", pre)

    def run(self):
        threading.Thread(target=self.monitor, daemon=True, name="dit-dailies-mon").start()
        for i in (1, 2):
            t = threading.Thread(target=self.lane, args=(i - 1,), daemon=True, name="dit-dailies-%d" % i)
            t.start()
            self.threads.append(t)
        self.stop_ev.wait()
        self.mon_ev.set()
