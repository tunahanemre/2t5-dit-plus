"""The clip-report column registry and the role-based layouts (our own names and groupings).

A column is a function (clip info, copy roles) -> text. The clip info is reports2._clip_info()'s entry: rel, name, size, hash, tech, meta, frames, ver, verified.
Empty when the file does not carry the value: nothing is guessed. Layouts are ordered lists of column names; a user layout may use any of them."""
from __future__ import annotations
import os
from . import reports, slate, db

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


COLS = {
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
    "Audio bits": _num("audio_bits"), "Audio track names": lambda c, r: ", ".join(c["tech"].get("audio_names") or []),
    # ---- production (the report header's roles)
    "Production": lambda c, r: (db.get_setting("report_header", {}) or {}).get("production") or "", "Director": _hd("Director"), "Cinematographer": _hd("Cinematographer"),
    "DIT": _hd("DIT"), "Data Manager": _hd("Data Manager"), "Sound Mixer": _hd("Sound Mixer"), "Location": _hd("Location"), "Producer": _hd("Producer"),
    "Script Supervisor": _hd("Script Supervisor"), "Copyright": _hd("Copyright"),
}

LAYOUTS = {
    "Standard": ["Clip", "Duration", "TC in", "TC out", "fps", "Codec", "Res", "Camera", "Verified"],
    "Camera": ["Clip", "Camera", "Lens", "Roll", "Duration", "fps", "Codec", "Res", "Size", "GB/min"],
    "Post": ["Clip", "TC in", "TC out", "Duration", "fps", "Res", "Reel", "Checksum"],
    "Verification": ["Clip", "Size", "Checksum", "Verified"],
    # role layouts
    "DIT": ["Name", "Camera", "fps", "ASA", "Shutter", "White balance", "F-stop", "Look", "Registration date", "Backups", "Playable", "Duration", "Codec", "File type", "Audio tracks",
            "TC in", "TC out", "Reel", "Shooting date", "Episode", "Scene", "Shot", "Take", "Recorder model", "Verified", "Checksum"],
    "Data Manager": ["Name", "Size", "Duration", "Codec", "Res", "fps", "Reel", "Roll", "Card", "Camera", "Backups", "Verified", "Checksum", "Source path", "Copy A path", "Copy B path",
                     "Registration date", "Operator", "Scene", "Shot", "Take", "Caption", "Rating", "Label", "Flag", "Data Manager"],
    "Camera Info": ["Name", "Camera", "Camera model", "Camera serial", "Lens", "ASA", "F-stop", "Shutter", "White balance", "Tint", "Look", "Sensor fps", "fps", "Focus distance", "ND",
                    "Res", "Codec", "Bit depth", "Roll", "Reel", "Camera orientation", "Operator"],
    "Timecode Info": ["Name", "TC in", "TC out", "Fps of TC", "fps", "Duration", "Reel", "Roll", "Shooting date", "Camera"],
    "UserInfo": ["Name", "Scene", "Shot", "Take", "Episode", "Flag", "Label", "Rating", "Caption", "Comment", "Production", "Director", "Cinematographer", "DIT", "Data Manager",
                 "Location", "Sound Mixer"],
    "Audio Info": ["Name", "Audio codec", "Audio tracks", "Audio track names", "Audio rate", "Audio bits", "Duration", "TC in", "Sound Mixer", "Scene", "Take", "Reel"],
    # the key/value card of the thumbnail report
    "Thumbnail Report": ["Name", "Duration", "Episode", "Scene", "Shot", "Take", "Camera", "Flag", "Sensor fps", "ASA", "F-stop", "Shutter", "White balance", "Look", "Codec", "Audio codec",
                         "Shooting date", "Location", "Production", "Cinematographer", "Director"],
}
ROLE_LAYOUTS = ["DIT", "Data Manager", "Camera Info", "Timecode Info", "UserInfo", "Audio Info"]
