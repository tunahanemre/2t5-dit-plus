"""The clip record of a SOUND file (the counterpart of what meta.probe + thumbs give a video clip): header facts, bext/iXML, start timecode, track names, wild / room tone /
false start flags, recorder identity, QC numbers and chips, waveform thumbnail. Built from the verified copy while the clip row is made; never edits the file."""
from __future__ import annotations
import os
from . import bwf, soundqc, tc as tcm, db, config

WAV_EXT = {".wav", ".bwf"}


def is_wav(rel):
    return os.path.splitext(rel)[1].lower() in WAV_EXT


def is_coded(rel):
    return soundqc.is_coded_name(rel)


def describe_coded(path, probe):
    """-> (sound dict, []) for a sound file that is not a RIFF wave (mp3, m4a, aac, flac, aiff, caf): what ffprobe said (`probe`, from meta.probe) as the same sound record, so the file enters the
    match pool like a recorder file. No timecode, no iXML, no QC numbers (nothing to read them from); the decoder delay is in `skip` and `frames` is counted after it."""
    rate = int(probe.get("audio_rate") or 0)
    ch = int(probe.get("audio_channels") or 0)
    dur = float(probe.get("duration") or 0)
    if not rate or not ch or not dur:
        probe["note"] = "sound file not readable: no audio stream found"
        return {"ok": False, "error": "no audio stream found", "chips": [{"id": "corrupt", "level": "bad", "text": "No audio stream found"}]}, []
    skip = soundqc.coded_skip(path)
    frames = max(0, int(round(dur * rate)) - skip)
    snd = {"ok": True, "rate": rate, "bits": probe.get("audio_bits"), "channels": ch, "float": True, "frames": frames, "duration": round(frames / float(rate), 6), "start_seconds": None,
           "tc_samples": None, "tc_source": None, "tc_fps": None, "tc_label": None, "drop": False, "bext": None, "ixml": None, "tc_fps_source": "assumed", "flags": {}, "recorder": {},
           "problems": [], "tracks": None, "chips": [], "track_names": ["Tr%d" % (i + 1) for i in range(ch)], "coded": probe.get("codec") or os.path.splitext(path)[1].lstrip("."), "skip": skip}
    probe.update(audio_tracks=ch, readable=True)
    return snd, []


def tc_fps_of(info):
    ix = info.get("ixml") or {}
    f = ix.get("tc_fps")
    return float(f) if f else float(db.get_setting("fps_standard", 25))


def describe(path, probe, tdir=None, key="", qc=True):
    """-> (sound dict | None, thumbs list). `probe` is the dict meta.probe made (it is updated in place with the fields reports and ALE read: timecode, tc_out, scene, take ...)."""
    info = bwf.read(path)
    if not info.get("ok"):
        probe["note"] = "sound file not readable: %s" % info.get("error")
        return {"ok": False, "error": info.get("error"), "chips": soundqc.chips(info, None, db.get_setting("project_sample_rate", 48000))}, []
    fm, ix, bx = info["format"], info.get("ixml") or {}, info.get("bext") or {}
    fps = tc_fps_of(info)
    drop = str(ix.get("tc_flag") or "").strip().upper() in ("DF", "DROP", "DROPFRAME", "DROP FRAME")        # exact: "NDF" contains "DF" but is non-drop
    label = tcm.seconds_to_label(info["start_seconds"], fps, drop) if info.get("start_seconds") is not None else None
    tracks = None
    if qc:
        tracks = soundqc.analyze(path, info, lufs=True)
    names = {t["ch"]: t["name"] for t in ix.get("tracks") or []}
    chips = soundqc.chips(info, tracks, db.get_setting("project_sample_rate", 48000))
    snd = {"ok": True, "rate": fm["rate"], "bits": fm["bits"], "channels": fm["channels"], "float": fm["float"], "frames": info["frames"], "duration": info["duration"],
           "start_seconds": info.get("start_seconds"), "tc_samples": info.get("tc_samples"), "tc_source": info.get("tc_source"), "tc_fps": fps, "tc_label": label, "drop": drop,
           "bext": {k: bx.get(k) for k in ("description", "originator", "originator_ref", "date", "time", "version")} if bx else None,
           "ixml": {k: ix.get(k) for k in ("project", "scene", "take", "tape", "note", "circled", "wild_track", "false_start", "no_good", "tc_rate_text", "tc_flag", "file_uid", "ubits", "file_set", "file_sample_rate", "master_speed", "current_speed")} | {"tracks": ix.get("tracks") or []} if ix else None,
           "tc_fps_source": "read" if ix.get("tc_fps") else "assumed",
           "flags": info["flags"], "recorder": info["recorder"], "problems": info["problems"], "tracks": tracks, "chips": chips,
           "track_names": [names.get(i + 1) or "Tr%d" % (i + 1) for i in range(fm["channels"])]}
    probe.update(timecode=label, duration=probe.get("duration") or info["duration"], audio_rate=fm["rate"], audio_bits=fm["bits"], audio_channels=fm["channels"], audio_tracks=fm["channels"],
                 audio_names=snd["track_names"], codec=probe.get("codec") or ("pcm_f32le" if fm["float"] else "pcm_s%dle" % fm["bits"]), readable=True)
    if probe.get("duration") and label:
        probe["tc_out"] = tcm.seconds_to_label(info["start_seconds"] + info["duration"], fps, drop)
    if ix.get("scene"):
        probe["scene"] = ix["scene"]
    if ix.get("take"):
        probe["take"] = ix["take"]
    if info["recorder"].get("model") or info["recorder"].get("make"):
        probe["recorder_model"] = " ".join(x for x in (info["recorder"].get("make"), info["recorder"].get("model")) if x)
    if info["recorder"].get("serial"):
        probe["body_serial"] = info["recorder"]["serial"]
    th = []
    if tdir:
        try:
            th = soundqc.waveform_jpg_as_thumb(path, info, tdir, key)
        except Exception:
            th = []
    return snd, th


def tc_issues(job_id):
    """Card-level timecode checks across the files of one offload: overlapping starts (the recorder's clock went backwards between takes). -> {rel: [sentence]}."""
    import json
    rows = db.q("SELECT rel, meta_json FROM clip WHERE job_id=?", (job_id,))
    spans = []
    for r in rows:
        s = (json.loads(r["meta_json"] or "{}").get("sound") or {})
        if s.get("start_seconds") is not None and s.get("duration"):
            spans.append((s["start_seconds"], s["start_seconds"] + s["duration"], r["rel"]))
    spans.sort()
    out = {}
    for (a0, a1, ra), (b0, b1, rb) in zip(spans, spans[1:]):
        if b0 < a1 - 0.5 and b0 >= a0 and ra != rb:
            out.setdefault(rb, []).append("Timecode overlaps %s (starts %.1f s before it ends)" % (os.path.basename(ra), a1 - b0))
    return out
