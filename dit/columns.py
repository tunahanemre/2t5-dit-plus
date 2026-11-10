"""The clip-report column registry and the role-based layouts (our own names and groupings).

A column is a function (clip info, copy roles) -> text. The clip info is reports2._clip_info()'s entry: rel, name, size, hash, tech, meta, frames, ver, verified.
Empty when the file does not carry the value: nothing is guessed. Layouts are ordered lists of column names; a user layout may use any of them."""
from __future__ import annotations
import os
from . import reports, slate, db, names

TIMECODE_COLS = {"TC in", "TC out"}                # kept as text on export (see csvout)


def T(c, k):
    v = c["tech"].get(k)
    return "" if v is None else v


def U(c, field):
    """A slate field: what a person typed wins; else what the file itself carries."""
    v = slate.get(c["meta"], field, None)
    if v not in (None, ""):
        return v
    return c["tech"].get(field) or ""


def _hd(role_label):
    def f(c, r):
        from . import reports2
        hd = db.get_setting("report_header", {}) or {}
        return dict(reports2.production_info(hd)).get(role_label, "")
    return f


def _res(c, r):
    t = c["tech"]
    return ("%sx%s" % (t.get("width"), t.get("height"))) if t.get("width") else ""


def _copy_path(role):
    return lambda c, r: (c["meta"].get("copy_paths") or {}).get(role, "")


def _num(k, fmt="%s"):
    return lambda c, r: (fmt % c["tech"][k]) if c["tech"].get(k) not in (None, "") else ""


def S(c):
    return c["meta"].get("sound") or {}


def _tracks(c, r):
    s = S(c)
    nm = names.sound_names(c["job_id"], c["rel"], c["meta"]) if c.get("job_id") else list(s.get("track_names") or [])        # the user's own names where there are any (dit/names.py)
    return ", ".join("%d %s" % (i + 1, n) for i, n in enumerate(nm))


def _audio_names(c):
    if not c.get("job_id"):
        return c["tech"].get("audio_names") or []
    return names.sound_names(c["job_id"], c["rel"], c["meta"]) if S(c) else names.camera_names(c["job_id"], c["meta"])


def _peak(c, r):
    t = [x["peak_db"] for x in S(c).get("tracks") or [] if not x.get("dead")]
    return "%.1f" % max(t) if t else ""


def _lufs(c, r):
    # one entry per track, named, in the same order as the Tracks column; a dead or unmeasured track shows "-" so the values never slide onto the wrong track
    return ", ".join("%s %s" % (x.get("name") or "Tr%s" % x.get("ch"), ("%.1f" % x["lufs"]) if x.get("lufs") is not None and not x.get("dead") else "-") for x in S(c).get("tracks") or [])


def _flags(c, r):
    f = dict(S(c).get("flags") or {})
    for k in ("wild", "roomtone", "falsestart"):
        if slate.get(c["meta"], k, False):
            f[k] = True
    return ", ".join(n for k, n in (("wild", "wild track"), ("roomtone", "room tone"), ("falsestart", "false start"), ("nogood", "no good")) if f.get(k))


def _circled(c, r):
    return "circled" if slate.circled(c["meta"], (S(c).get("flags") or {}).get("circled")) else ""


def _rec(c, r):
    x = S(c).get("recorder") or {}
    return " ".join(p for p in (x.get("make"), x.get("model")) if p) + ((" #" + x["serial"]) if x.get("serial") else "")


def _linked(c, r):
    return "; ".join(l["other"]["name"] for l in (c.get("link") or {}).get("links", []))


def _sync(c, r):
    out = []
    for l in (c.get("link") or {}).get("links", []):
        out.append("%s %+.2f fr%s%s" % (l["method"], l["offset_frames"] or 0, " (conf %.2f)" % l["confidence"] if l.get("confidence") is not None else "", " locked" if l.get("locked") else ""))
    return "; ".join(out) or (c.get("link") or {}).get("state", "")


def _objects_col(c, _r=None):
    if not c.get("job_id") or not c.get("rel"):
        return ""
    from . import locate_report
    return locate_report.clip_cell(c["job_id"], c["rel"])


COLS = {
    # ---- sound (the sound log) and the sync link, for sound AND video clips
    "Recorder": _rec, "Tracks": _tracks, "Sample rate": lambda c, r: ("%s Hz / %s bit" % (S(c).get("rate"), S(c).get("bits"))) if S(c).get("rate") else "", "Channels": lambda c, r: str(S(c).get("channels") or ""),
    "Peak dBFS": _peak, "LUFS": _lufs, "Circled": _circled, "Flags": _flags, "Sound notes": lambda c, r: ((S(c).get("ixml") or {}).get("note") or ""), "Tape": lambda c, r: ((S(c).get("ixml") or {}).get("tape") or ""),
    "QC": lambda c, r: "; ".join(x["text"] for x in S(c).get("chips") or []) or ("ok" if S(c).get("ok") else ""), "Linked clip": _linked, "Sync": _sync,
    # ---- the original columns (names kept: saved layouts use them)
    "Clip": lambda c, r: c["rel"], "Duration": lambda c, r: reports._dur(c["tech"].get("duration")), "TC in": lambda c, r: T(c, "timecode"), "TC out": lambda c, r: T(c, "tc_out"),
    "fps": lambda c, r: str(c["tech"].get("fps") or ""), "Codec": lambda c, r: T(c, "codec"), "Res": _res,
    "Camera": lambda c, r: (c["meta"].get("camera") or {}).get("label") or "", "Lens": lambda c, r: c["meta"].get("lens") or T(c, "lens_model") or "", "Roll": lambda c, r: c["meta"].get("roll") or "",
    "Reel": lambda c, r: T(c, "reel"), "Size": lambda c, r: reports._fmt_b(c["size"]), "Checksum": lambda c, r: c["hash"] or "", "GB/min": lambda c, r: str(c["tech"].get("gb_per_min") or ""),
    "Verified": lambda c, r: "verified on " + "+".join(r) if c["verified"] else ", ".join("%s: %s" % (k, v) for k, v in sorted(c["ver"].items())) or "-",
    # ---- identity and slate (typed by a person; newest edit wins per field)
    "Name": lambda c, r: os.path.splitext(c["name"])[0], "Scene": lambda c, r: U(c, "scene"), "Shot": lambda c, r: U(c, "shot"), "Take": lambda c, r: U(c, "take"),
    "Episode": lambda c, r: U(c, "episode"), "Flag": lambda c, r: "flagged" if slate.get(c["meta"], "flag", False) else "", "Label": lambda c, r: slate.get(c["meta"], "label") or "No Label",
    "Rating": lambda c, r: str(slate.get(c["meta"], "rating", 0) or 0), "Caption": lambda c, r: slate.get(c["meta"], "caption"), "Comment": lambda c, r: slate.get(c["meta"], "comment"),
    "Objects": _objects_col,
    # ---- exposure and camera (only where the file's metadata has them)
    "ASA": _num("asa"), "F-stop": _num("fstop"), "Shutter": lambda c, r: ("%s°" % c["tech"]["shutter_angle"]) if c["tech"].get("shutter_angle") else "",
    "White balance": lambda c, r: ("%s K" % c["tech"]["wb_kelvin"]) if c["tech"].get("wb_kelvin") else "", "Tint": _num("tint"), "Look": lambda c, r: str(T(c, "look")),
    "Sensor fps": _num("sensor_fps"), "Focus distance": _num("focus_distance"), "ND": lambda c, r: str(T(c, "nd")), "GPS": lambda c, r: str(T(c, "gps")),
    "Camera model": lambda c, r: str(T(c, "camera") or " ".join(x for x in (T(c, "make"), T(c, "model")) if x)), "Camera serial": lambda c, r: str((c["meta"].get("camera") or {}).get("serial") or T(c, "body_serial")),
    "Recorder model": lambda c, r: str(T(c, "recorder_model")), "Camera orientation": lambda c, r: str(T(c, "camera_orientation")), "Operator": lambda c, r: c["meta"].get("operator") or "",
    "Card": lambda c, r: (c["meta"].get("card") or {}).get("label") or "",
    # ---- format and file
    "File type": lambda c, r: os.path.splitext(c["name"])[1].lstrip(".").upper(), "Bit depth": _num("bit_depth"), "Bitrate Mbps": _num("bitrate_mbps"), "Pixel format": lambda c, r: str(T(c, "pix_fmt")),
    "Fps of TC": lambda c, r: str(c["tech"].get("fps") or "") if c["tech"].get("timecode") else "", "Backups": lambda c, r: str(sum(1 for v in c["ver"].values() if v == "verified")),
    "Playable": lambda c, r: str(sum(1 for p in (c["meta"].get("copy_paths") or {}).values() if p and os.path.exists(p))),
    "Source path": lambda c, r: c["meta"].get("source_path") or "", "Copy A path": _copy_path("A"), "Copy B path": _copy_path("B"),
    "Registration date": lambda c, r: str(c["meta"].get("copied_at") or ""), "Shooting date": lambda c, r: str(T(c, "date") or c["meta"].get("date") or ""),
    # ---- audio
    "Audio": lambda c, r: str(T(c, "audio")), "Audio codec": lambda c, r: str(T(c, "audio_text") or T(c, "audio")), "Audio tracks": _num("audio_tracks"), "Audio rate": _num("audio_rate"),
    "Audio bits": _num("audio_bits"), "Audio track names": lambda c, r: ", ".join(_audio_names(c)),
    # ---- production (the report header's roles)
    "Production": lambda c, r: (db.get_setting("report_header", {}) or {}).get("production") or "", "Director": _hd("Director"), "Cinematographer": _hd("Cinematographer"),
    "DIT": _hd("DIT"), "Data Manager": _hd("Data Manager"), "Sound Mixer": _hd("Sound Mixer"), "Location": _hd("Location"), "Producer": _hd("Producer"),
    "Script Supervisor": _hd("Script Supervisor"), "Copyright": _hd("Copyright"),
}

LAYOUTS = {
    "Standard": ["Clip", "Duration", "TC in", "TC out", "fps", "Codec", "Res", "Camera", "Verified"],
    "Camera": ["Clip", "Camera", "Lens", "Roll", "Duration", "fps", "Codec", "Res", "Size", "GB/min"],
    "Post": ["Clip", "TC in", "TC out", "Duration", "fps", "Res", "Reel", "Checksum", "Objects"],
    "Verification": ["Clip", "Size", "Checksum", "Verified"],
    # role layouts
    "DIT": ["Name", "Camera", "fps", "ASA", "Shutter", "White balance", "F-stop", "Look", "Registration date", "Backups", "Playable", "Duration", "Codec", "File type", "Audio tracks",
            "TC in", "TC out", "Reel", "Shooting date", "Episode", "Scene", "Shot", "Take", "Recorder model", "Verified", "Checksum"],
    "Data Manager": ["Name", "Size", "Duration", "Codec", "Res", "fps", "Reel", "Roll", "Card", "Camera", "Backups", "Verified", "Checksum", "Source path", "Copy A path", "Copy B path",
                     "Registration date", "Operator", "Scene", "Shot", "Take", "Caption", "Rating", "Label", "Flag", "Data Manager"],
    "Camera Info": ["Name", "Camera", "Camera model", "Camera serial", "Lens", "ASA", "F-stop", "Shutter", "White balance", "Tint", "Look", "Sensor fps", "fps", "Focus distance", "ND",
                    "Res", "Codec", "Bit depth", "Roll", "Reel", "Camera orientation", "Operator"],
    "Timecode Info": ["Name", "TC in", "TC out", "Fps of TC", "fps", "Duration", "Reel", "Roll", "Shooting date", "Camera"],
    "UserInfo": ["Name", "Scene", "Shot", "Take", "Episode", "Flag", "Label", "Rating", "Caption", "Comment", "Objects", "Production", "Director", "Cinematographer", "DIT", "Data Manager",
                 "Location", "Sound Mixer"],
    "Sound Log": ["Name", "Scene", "Shot", "Take", "Circled", "Flags", "TC in", "TC out", "Duration", "Tracks", "Sample rate", "Peak dBFS", "LUFS", "Recorder", "Tape", "QC", "Linked clip", "Sync", "Sound notes", "Caption", "Comment"],
    "Audio Info": ["Name", "Audio codec", "Audio tracks", "Audio track names", "Audio rate", "Audio bits", "Duration", "TC in", "Sound Mixer", "Scene", "Take", "Reel"],
    # the key/value card of the thumbnail report
    "Thumbnail Report": ["Name", "Duration", "Episode", "Scene", "Shot", "Take", "Camera", "Flag", "Sensor fps", "ASA", "F-stop", "Shutter", "White balance", "Look", "Codec", "Audio codec",
                         "Objects", "Shooting date", "Location", "Production", "Cinematographer", "Director"],
}
ROLE_LAYOUTS = ["DIT", "Data Manager", "Camera Info", "Timecode Info", "UserInfo", "Audio Info", "Sound Log"]
