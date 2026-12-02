"""Avid Log Exchange (ALE) export with options. The header frame rate and format come from the CLIPS, never from a fixed default: a 25 fps shoot
must not be labelled 23.976 (the project default here is 25, config fps_standard, used only when there are no clips at all).
Mixed frame rates in one file are refused unless the person chooses a project rate."""
from __future__ import annotations
import json, os
from collections import Counter
from . import config, db, columns, reports2, slate, categories, csvout

GROUPS = [("general", "General Clip Info"), ("slate", "Slate Info"), ("exposure", "Exposure Info"), ("format", "Format Info"), ("user", "User/QC Info"), ("objects", "Objects"), ("audio", "Audio Info"),
          ("file", "File Info Summary"), ("cdl", "CDL Values"), ("production", "Production Info"), ("extended", "Extended Info"), ("sync", "Sound Sync"), ("sound", "Sound File Info")]
GROUP_COLS = {
    "general": ["Name", "Tracks", "Start", "End", "Tape"],
    "slate": ["Scene", "Take", "Shot", "Episode", "Camera", "Camroll", "Shoot Date"],
    "exposure": ["ASA", "F-Stop", "Shutter", "Whitepoint", "Tint", "Look Name", "Lens", "Focus Distance", "Sensor Fps"],
    "format": ["FPS", "Codec", "Resolution", "Duration", "Frame count", "Filetype"],
    "user": ["Description", "Comments", "Circled Take", "Rating", "Color Label", "Custom 1", "Custom 2", "Custom 3"],
    "objects": ["Keywords"],
    "audio": ["Audio Codec", "Number Of Audio Tracks", "Audio Track Names"],
    "file": ["Source File", "File path", "Drive", "File Size", "Resource count", "Resource summary"],
    "cdl": ["ASC_SOP", "ASC_SAT"],
    "production": ["Production", "Director", "DOP", "Sound Mixer", "Producer", "Location", "Script Supervisor"],
    "extended": ["UUID", "Bin Name", "Checksum", "Import Plugin"],
    "sync": ["Sound TC", "Sound File", "Sync Method", "Sync Offset", "Sync Confidence", "Sync Lane", "Sync Drift", "Angle", "Multicam Group", "Angle Offset"],
    "sound": ["Recorder", "Sound Tracks", "Sample Rate", "Bit Depth", "Peak dBFS", "LUFS", "Circled Sound", "Sound Flags", "Sound QC"],
}
DEFAULT_GROUPS = ["general", "slate", "exposure", "format", "user", "objects", "audio", "file", "production"]
MATCH = ("source_file", "reel_tape", "source_file_tape", "source_noext_tape", "clip_name_tape")
KNOWN_FPS = {23.976: "23.976", 29.97: "29.97", 59.94: "59.94", 47.952: "47.952"}


def fmt_fps(f):
    f = float(f)
    for k, v in KNOWN_FPS.items():
        if abs(f - k) < 0.01:
            return v
    return str(int(round(f))) if abs(f - round(f)) < 0.001 else ("%.3f" % f).rstrip("0")


def video_format(h, fps):
    return {1080: "1080", 720: "720"}.get(h) or ("PAL" if h == 576 and abs(fps - 25) < .01 else "NTSC" if h == 480 else "CUSTOM")


def tc_frames(tc, fps):
    return None


def header_rate(rows, project_fps="auto", allow_mixed=False):
    """-> (fps string, format name, warnings). rows: per-clip dicts with fps / height."""
    fpss = [round(float(r["fps"]), 3) for r in rows if r.get("fps")]
    warn = []
    if project_fps not in (None, "auto", ""):
        chosen = float(project_fps)
        off = sorted({r["name"] for r in rows if r.get("fps") and abs(float(r["fps"]) - chosen) > 0.01})
        if off:
            warn.append("%d clip(s) are not %s fps: %s" % (len(off), fmt_fps(chosen), ", ".join(off[:6])))
    elif not fpss:
        chosen = float(config.DEFAULTS["fps_standard"])
    else:
        cnt = Counter(fpss)
        chosen = cnt.most_common(1)[0][0]
        if len(cnt) > 1:
            off = sorted({r["name"] for r in rows if r.get("fps") and abs(float(r["fps"]) - chosen) > 0.01})
            msg = "clips have different frame rates (%s); off the main rate: %s" % (", ".join(fmt_fps(x) for x in sorted(cnt)), ", ".join(off[:6]))
            if not allow_mixed:
                raise ValueError(msg + ". Choose the project frame rate for this file.")
            warn.append(msg)
    hs = [r["height"] for r in rows if r.get("height")]
    return fmt_fps(chosen), video_format(Counter(hs).most_common(1)[0][0] if hs else 1080, chosen), warn


def _tracks(t):
    n = int(t.get("audio_tracks") or (1 if t.get("audio") else 0))
    return "V" + "".join("A%d" % (i + 1) for i in range(n)) if t.get("width") else "".join("A%d" % (i + 1) for i in range(n))


def _frames(t):
    try:
        return str(int(round(float(t["duration"]) * float(t["fps"]))))
    except Exception:
        return ""


def clip_dicts(job_ids, opts):
    out = []
    hd = db.get_setting("report_header", {}) or {}
    ri = dict(reports2.production_info(hd))
    for jid in job_ids:
        j, dests, clips = reports2._clip_info(jid, opts)
        day = db.one("SELECT * FROM shoot_day WHERE id=?", (j["day_id"],))
        for c in clips:
            t, m = c["tech"], c["meta"]
            copy = (m.get("copy_paths") or {}).get(opts.get("copy") or "A") if opts.get("copy") != "source" else m.get("source_path")
            out.append({"c": c, "t": t, "m": m, "j": j, "day": day, "copy": copy or "", "name": os.path.splitext(c["name"])[0], "fps": t.get("fps"), "height": t.get("height"), "ri": ri,
                        "ncopies": len([d for d in dests if d["state"] == "complete"])})
    return out


def _cell(col, d, o):
    t, m, c, j = d["t"], d["m"], d["c"], d["j"]
    reel = t.get("reel") or j.get("roll") or ""
    fname = c["name"]
    stem = os.path.splitext(fname)[0]
    if col == "Name":
        return stem if o.get("name") != "file_name" else fname
    if col == "Tracks": return _tracks(t)
    if col == "Start": return t.get("timecode") or ""
    if col == "End": return t.get("tc_out") or ""
    if col == "Tape":
        return {"reel_tape": reel, "source_file_tape": fname, "source_noext_tape": stem, "clip_name_tape": stem}.get(o.get("match") or "source_file", reel)
    if col == "Scene":
        sc, tk = columns.U(c, "scene"), columns.U(c, "take")
        return ("%s-%s" % (sc, tk) if sc and tk else sc) if o.get("scene_take") == "combined" else sc
    if col == "Take": return "" if o.get("scene_take") == "combined" else columns.U(c, "take")
    if col == "Shot": return columns.U(c, "shot")
    if col == "Episode": return columns.U(c, "episode")
    if col == "Camera": return (m.get("camera") or {}).get("label") or ""
    if col == "Camroll": return j.get("roll") or ""
    if col == "Shoot Date": return d["day"]["date"]
    if col == "ASA": return str(t.get("asa") or "")
    if col == "F-Stop": return str(t.get("fstop") or "")
    if col == "Shutter": return str(t.get("shutter_angle") or "")
    if col == "Whitepoint": return str(t.get("wb_kelvin") or "")
    if col == "Tint": return str(t.get("tint") or "")
    if col == "Look Name": return str(t.get("look") or "")
    if col == "Lens": return m.get("lens") or t.get("lens_model") or ""
    if col == "Focus Distance": return str(t.get("focus_distance") or "")
    if col == "Sensor Fps": return str(t.get("sensor_fps") or "")
    if col == "FPS": return fmt_fps(t["fps"]) if t.get("fps") else ""
    if col == "Codec": return t.get("codec") or ""
    if col == "Resolution": return ("%sx%s" % (t.get("width"), t.get("height"))) if t.get("width") else ""
    if col == "Duration": return _dur_tc(t)
    if col == "Frame count": return _frames(t)
    if col == "Filetype": return os.path.splitext(fname)[1].lstrip(".").upper()
    if col == "Description": return slate.get(m, "caption")
    if col == "Comments": return slate.get(m, "comment")
    if col == "Circled Take": return "1" if slate.circled(m) else ""
    if col == "Rating": return str(slate.get(m, "rating", 0) or 0)
    if col == "Color Label": return slate.get(m, "label") or ""
    if col in ("Custom 1", "Custom 2", "Custom 3"): return ""
    if col == "Keywords":
        from . import locate_report
        return ", ".join(locate_report.clip_keywords(j["id"], c["rel"]))
    if col == "Audio Codec": return t.get("audio_text") or t.get("audio") or ""
    if col == "Number Of Audio Tracks": return str(t.get("audio_tracks") or "")
    if col == "Audio Track Names": return ", ".join(columns._audio_names(c))
    if col == "Source File": return fname if (o.get("match") or "source_file") == "source_file" else fname
    if col == "File path": return d["copy"]
    if col == "Drive": return (d["copy"].split("/")[2] if d["copy"].startswith("/Volumes/") else "")
    if col == "File Size": return str(c["size"] or "")
    if col == "Resource count": return "1" if d.get("dc_copy") else str(d["ncopies"] + 1)
    if col == "Resource summary": return "1 file resource (drift-corrected copy)" if d.get("dc_copy") else "%d file resources (card + %d cop%s)" % (d["ncopies"] + 1, d["ncopies"], "y" if d["ncopies"] == 1 else "ies")
    if col == "ASC_SOP": return "(1.0000 1.0000 1.0000)(0.0000 0.0000 0.0000)(1.0000 1.0000 1.0000)"
    if col == "ASC_SAT": return "1.0000"
    if col == "Production": return (db.get_setting("report_header", {}) or {}).get("production") or ""
    if col == "Director": return d["ri"].get("Director", "")
    if col == "DOP": return d["ri"].get("Cinematographer", "")
    if col == "Sound Mixer": return d["ri"].get("Sound Mixer", "")
    if col == "Producer": return d["ri"].get("Producer", "")
    if col == "Location": return d["ri"].get("Location", "")
    if col == "Script Supervisor": return d["ri"].get("Script Supervisor", "")
    if col == "UUID": return "%d:%s" % (j["id"], c["rel"])
    if col == "Bin Name": return j.get("card_label") or j["source_name"]
    if col == "Checksum": return c["hash"] or ""
    if col == "Import Plugin": return "2T5 DIT+"
    if col in ("Sound TC", "Sound File", "Sync Method", "Sync Offset", "Sync Confidence", "Sync Lane", "Sync Drift"): return _sync_cell(col, d)
    if col in ("Angle", "Multicam Group", "Angle Offset"): return _mc_cell(col, d)
    if col in ("Recorder", "Sound Tracks", "Sample Rate", "Bit Depth", "Peak dBFS", "LUFS", "Circled Sound", "Sound Flags", "Sound QC"):
        k = {"Sound Tracks": "Tracks", "Bit Depth": "Sample rate", "Sample Rate": "Sample rate", "Circled Sound": "Circled", "Sound Flags": "Flags", "Sound QC": "QC"}.get(col, col)
        v = columns.COLS[k](c, [])
        return v.split(" / ")[1] if col == "Bit Depth" and " / " in v else (v.split(" / ")[0] if col == "Sample Rate" else v)
    return ""


_mc_cache: dict = {}


def _mc_cell(col, d):
    """Angle name, multicam group name and the signed offset (frames, at the clip's rate) from the group start. Empty for a clip that is in no group. Avid builds the groups itself
    (Group Clips works from matching timecode: Sound TC is the practical handle); these columns sort and label."""
    from . import multicam, names
    j = d["j"]
    pid = j["project_id"]
    if pid not in _mc_cache:
        groups, member_of, _s = multicam.index(pid)
        _mc_cache[pid] = (groups, member_of, names.book(pid))
    groups, member_of, bk = _mc_cache[pid]
    k = (d["c"]["job_id"], d["c"]["rel"])
    gid = member_of.get(k)
    if not gid:
        return ""
    g = groups[gid]
    m = next(x for x in g["members"] if (x["vjob"], x["vrel"]) == k)
    if col == "Angle": return names.angle(bk, pid, m["angle_default"])
    if col == "Multicam Group": return names.group_name(bk, gid, g["name_default"])
    fps = d["t"].get("fps") or g["fps"]
    mc_sync = (d.get("sync_item") or {}).get("mc")
    st_smp = mc_sync["start_samples"] if (mc_sync and mc_sync.get("gid") == gid and mc_sync.get("start_samples") is not None) else m["start_samples"]
    return "%.2f" % (st_smp / multicam.G_RATE * float(fps))


def _sync_cell(col, d):
    """The sound-sync columns of a VIDEO clip: the first linked sound file (Sound TC is the sound's timecode at the clip's first frame, at the clip's rate)."""
    if d.get("sync_item") is not None:
        it = d["sync_item"]
        lks = [l for l in it["links"] if not l.get("piece")] or list(it["links"])
        if not lks:
            return ""
        lk0 = lks[0]
        if col == "Sound File": return " + ".join(l["name"] for l in lks)
        if col == "Sync Method": return lk0.get("method") or ""
        if col == "Sync Offset": return " + ".join("%.2f" % (l.get("offset_frames") or 0) for l in lks)
        if col == "Sync Confidence": return "%.2f" % (lk0.get("confidence") or 0)
        if col == "Sync Lane": return str(lk0.get("lane") or "")
        if col == "Sync Drift":
            if any(l.get("drift_corrected") for l in lks) and all(l.get("drift_corrected") or not l.get("drift_frames") for l in lks):
                return "0.00"
            return "" if lk0.get("drift_frames") is None else "%.2f" % lk0["drift_frames"]
        if lk0.get("a_start_s") is None or not it.get("fps"):
            return ""
        from . import tc as tcm
        sec = float(lk0["a_start_s"]) + float(lk0["a_at_v0"]) / float(lk0["rate"] or 48000)
        return tcm.seconds_to_label(max(sec, 0.0), it["fps"], it["drop"])
    lk = ((d["c"].get("link") or {}).get("links") or [None])[0]
    if not lk:
        return ""
    if col == "Sound File": return " + ".join(l["other"]["name"] for l in d["c"]["link"]["links"])
    if col == "Sync Method": return lk.get("method") or ""
    if col == "Sync Offset": return "%.2f" % (lk.get("offset_frames") or 0)
    if col == "Sync Confidence": return "%.2f" % (lk.get("confidence") or 0)
    if col == "Sync Lane": return str(lk.get("lane") or "")
    if col == "Sync Drift": return "" if lk.get("drift_frames") is None else "%.2f" % lk["drift_frames"]
    r = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (lk["other"]["job_id"], lk["other"]["rel"]))
    s = (json.loads(r["meta_json"]).get("sound") or {}) if r else {}
    fps = d["t"].get("fps")
    if s.get("start_seconds") is None or not fps:
        return ""
    from . import tc as tcm
    sec = s["start_seconds"] + (lk.get("offset_samples") or 0) / (lk.get("rate") or 48000)
    return tcm.seconds_to_label(max(sec, 0), fps, tcm.is_drop(d["t"].get("timecode") or ""))


def _dur_tc(t):
    try:
        fps = float(t["fps"]); fr = round(fps); n = int(round(float(t["duration"]) * fps))
        return "%02d:%02d:%02d:%02d" % (n // fr // 3600, n // fr // 60 % 60, n // fr % 60, n % fr)
    except Exception:
        return ""


def _apply_sync_days(rows, sync_days):
    """When nle.run passes drift-corrected `days`, update video rows to reference the corrected copies and replace/augment sound rows with the corrected WAV files."""
    from . import tc as tcm
    v_items = {it["key"]: it for v in sync_days.values() for it in v}
    if not any(lk.get("drift_corrected") for it in v_items.values() for lk in it["links"]):
        return rows
    still_raw = {}
    dc_by_path = {}
    for it in v_items.values():
        for lk in it["links"]:
            if lk.get("piece"):
                continue
            skey = (lk.get("job_id"), lk.get("rel"))
            if lk.get("drift_corrected"):
                ent = dc_by_path.setdefault(lk["path"], {"lk": lk, "skey": skey, "items": []})
                ent["items"].append(it)
            else:
                still_raw.setdefault(skey, []).append((it, lk))
    out = []
    for r in rows:
        rk = (r["j"]["id"], r["c"]["rel"])
        if rk in v_items and not r["m"].get("sound"):
            out.append({**r, "sync_item": v_items[rk]})
            continue
        if r["m"].get("sound"):
            my_copies = [dc for dc in dc_by_path.values() if dc["skey"] == rk]
            if not my_copies:
                out.append(r)
                continue
            if rk in still_raw:
                keep_v = {(it["key"][0], it["key"][1]) for it, _ in still_raw[rk]}
                orig_links = [l for l in ((r["c"].get("link") or {}).get("links") or []) if (l["other"]["job_id"], l["other"]["rel"]) in keep_v]
                out.append({**r, "c": {**r["c"], "link": {**(r["c"].get("link") or {}), "links": orig_links}}})
            for dc in my_copies:
                lk, it0 = dc["lk"], dc["items"][0]
                p, fname = lk["path"], lk["name"]
                stem = os.path.splitext(fname)[0]
                fps_c = float(it0["fps"] or 25.0)
                start_tc = tcm.seconds_to_label(lk["a_start_s"], fps_c, it0["drop"]) if lk.get("a_start_s") is not None else ""
                end_tc = tcm.seconds_to_label(lk["a_start_s"] + lk["a_dur"], fps_c, it0["drop"]) if lk.get("a_start_s") is not None else ""
                bits_out = 16 if int(lk.get("bits") or 24) <= 16 else 24
                rate, ch = int(lk["rate"]), int(lk.get("channels") or 1)
                sz = os.path.getsize(p) if os.path.exists(p) else 0
                t_dc = {"fps": fps_c, "codec": "pcm_s%dle" % bits_out, "duration": lk["a_dur"], "timecode": start_tc, "tc_out": end_tc, "audio": "Linear PCM",
                        "audio_text": "%d ch, Linear PCM, %d Hz" % (ch, rate), "audio_tracks": ch, "reel": lk.get("tape") or ""}
                s_orig = r["m"].get("sound") or {}
                m_dc = {**r["m"], "technical": t_dc, "sound": {**s_orig, "rate": rate, "channels": ch, "bits": bits_out, "duration": lk["a_dur"], "start_seconds": lk.get("a_start_s")}}
                c_dc = {**r["c"], "name": fname, "size": sz, "hash": "", "tech": t_dc, "meta": m_dc,
                        "link": {"state": "matched", "links": [{"other": {"job_id": x["key"][0], "rel": x["key"][1], "name": x["file"]}, "method": lk.get("method"),
                                                                "offset_frames": lk.get("offset_frames"), "offset_samples": lk.get("a_at_v0"), "confidence": lk.get("confidence"),
                                                                "lane": lk.get("lane"), "drift_frames": 0.0, "drift_corrected": True, "rate": rate} for x in dc["items"]]}}
                out.append({**r, "c": c_dc, "t": t_dc, "m": m_dc, "copy": p, "name": stem, "fps": fps_c, "ncopies": 0, "dc_copy": True})
            continue
        out.append(r)
    return out


def build(job_ids, opts=None):
    """-> (bytes, warnings). opts: groups, project_fps ('auto' or a number), allow_mixed_fps, copy (A/B/D/source), match, scene_take, name."""
    o = dict(opts or {})
    _mc_cache.clear()
    groups = [g for g in (o.get("groups") or DEFAULT_GROUPS) if g in GROUP_COLS]
    if "general" not in groups:
        groups.insert(0, "general")                            # always
    rows = clip_dicts(job_ids, o)
    if o.get("sync_days"):
        rows = _apply_sync_days(rows, o["sync_days"])
    if o.get("unsynced_to_end"):                                   # the export option: clips with no sound / picture linked go last, synced clips keep their order
        rows.sort(key=lambda r: not ((r["c"].get("link") or {}).get("links")))
    fps, vf, warn = header_rate(rows, o.get("project_fps", "auto"), bool(o.get("allow_mixed_fps")))
    cols = [c for g in groups for c in GROUP_COLS[g]]
    if o.get("sync_plus"):                                         # the Sync+ export stacks the cameras on tracks: no multicam group columns
        cols = [c for c in cols if c not in ("Angle", "Multicam Group", "Angle Offset")]
    o2 = {**o, "match": o.get("match") if o.get("match") in MATCH else "source_file"}
    for r in rows:
        if not r["copy"]:
            warn.append("%s: no file path for copy %s" % (r["name"], o.get("copy") or "A"))
    lines = ["Heading", "FIELD_DELIM\tTABS", "VIDEO_FORMAT\t%s" % vf, "FPS\t%s" % fps, "", "Column", "\t".join(cols), "", "Data"]
    for r in rows:
        lines.append("\t".join(str(_cell(c, r, o2) or "").replace("\t", " ").replace("\r", " ").replace("\n", " ") for c in cols))
    return ("\n".join(lines) + "\n").encode("utf-8"), warn
