"""Export the synced clips to an editing system: video + the external sound aligned (every linked sound file on its own lane, sequential files end to end), the camera's scratch
audio kept but disabled/muted, scene / shot / take / notes carried as metadata. One bin (event / folder) and ONE sequence per shooting day; a sync clip per video clip inside it.
The Sync+ export (spec `sync_plus`) stacks the cameras instead: one video track per camera (a second track for a camera only where two of its clips overlap), every clip at its
place against the sound it shares with the others, its own sound linked under it; clips that share a sound file sit in one sequence (the day most of them belong to), blocks of
clips follow one another, and no multicam group, clip or group sequence is written.

  fcpx      Final Cut Pro      FCPXML 1.10: <sync-clip> per clip (validated against Apple's DTD), sample-accurate audio offsets
  premiere  Premiere Pro       FCP7 XML (xmeml v5): bin per day, sequence per day, a disabled camera track, one track per sound channel; offsets rounded to frames
  resolve   DaVinci Resolve    the same FCP7 XML (xmeml) or FCPXML, chosen by `resolve_flavor` (default xmeml; see the report for what was really imported)
  avid      Avid Media Composer  ALE with Sound TC (and sync columns), plus an AAF when pyaaf2 is installed (linked media; not imported into Avid here)
  edl       CMX3600 EDL, V + AA events per day (the plain fallback)
Only video clips that HAVE a link are exported (the rest are listed in the warnings). Media is referenced where the verified copy is; nothing is copied or changed."""
from __future__ import annotations
import os, re, json, unicodedata, urllib.parse
from fractions import Fraction
import xml.etree.ElementTree as ET
from . import db, config, avsync, slate as slatem, tc as tcm, export, audit, ale, bwf, names, multicam, syncmedia, syncdrift

TARGETS = {"fcpx": "Final Cut Pro (FCPXML)", "premiere": "Premiere Pro (FCP7 XML)", "resolve": "DaVinci Resolve (FCP7 XML)", "avid": "Avid (ALE + AAF)", "edl": "EDL (CMX3600)"}
OPTIONS = {"multicam": ("auto", "off", "tracks", "fcpx"), "names": (True, False), "drift": ("segments", "off", "correct"), "not_placed": ("end", "omit"), "track_attr": (False, True), "channels_on": ("default", "all"),
           "media": ("raw", "dailies"), "omit_camera_sound": (False, True), "one_per_rate": (False, True), "unsynced_to_end": (False, True)}
SEQ_START = "01:00:00:00"                         # every sequence (day and group) starts at one hour; clip source timecodes are untouched (spec 11.2)
TRACK_NAME_ATTR = "MZ.TrackName"                  # THE carrier of a track name in xmeml. Premiere and Resolve read it (unverified until a real import / the PluralEyes reference): change it HERE only


def _track_el(parent, name=None, named=True):
    """Every xmeml <track> (video AND audio) is made here, so the carrier of the track name and the per-track structure live in ONE place."""
    t = ET.SubElement(parent, "track")
    if named and name:
        t.set(TRACK_NAME_ATTR, str(name))
    return t


def _marker(parent, name, frame, comment=""):
    """A marker (clip or sequence): <marker><name/><comment/><in/><out/></marker>; out -1 = a point marker. One place, like _track_el."""
    mk = ET.SubElement(parent, "marker")
    ET.SubElement(mk, "name").text = name
    ET.SubElement(mk, "comment").text = comment
    ET.SubElement(mk, "in").text = str(int(frame))
    ET.SubElement(mk, "out").text = "-1"
    return mk


FOLDER_CHECK = None                               # SYNC+ sets a callable(spec, folder) -> reason | None: the extra write guard for the export folder (dit/syncexport.py)


def _rewrite_prefix(days, groups, pref):
    """The optional `Path prefix` (for example /Volumes/a system volume -> /Volumes/Shared) in every media link of the file we write; the originals are untouched."""
    a, b = str((pref or {}).get("from") or ""), str((pref or {}).get("to") or "")
    if not a:
        return

    def fix(p):
        return (b + p[len(a):]) if isinstance(p, str) and (p == a or p.startswith(a.rstrip("/") + "/")) else p
    for v in days.values():
        for i in v:
            i["path"] = fix(i["path"])
            for lk in i["links"]:
                lk["path"] = fix(lk["path"])
    for g in groups:
        for s in g["sound"]:
            s["path"] = fix(s["path"])


def seq_rate(items):
    """The rate of a sequence made of clips of several rates: the MOST COMMON one (ties: the first seen), not the first clip's."""
    c = {}
    order = []
    for i in items:
        if i["fps"] not in c:
            order.append(i["fps"])
        c[i["fps"]] = c.get(i["fps"], 0) + 1
    return max(order, key=lambda f: (c[f], -order.index(f)))
GRATE = multicam.G_RATE
RENAME_WARNING = "Channel names are renamed here only; the sound files keep the recorder's own names. If your editing software reads names from the file, it may show those instead."


def clean_options(spec):
    """The export options with defaults; an unknown value is a plain 400, never silently ignored."""
    out = {}
    for k, allowed in OPTIONS.items():
        v = spec.get(k, allowed[0])
        if v not in allowed:
            raise ValueError("Option %s must be one of: %s" % (k, ", ".join(str(a).lower() if isinstance(a, bool) else a for a in allowed)))
        out[k] = v
    return out


# ------------------------------------------------------------------------------------------------------------------------------ collect
def _path(c, m):
    cp = (m.get("copy_paths") or {})
    return cp.get("A") or next(iter(cp.values()), None) or avsync.media_path(c["job_id"], c["rel"]) or m.get("source_path") or c["rel"]


def _quiet_cut(ac, apath, t_wav_s, within=2.0):
    """The quietest moment of the sound file within +-2 s of the planned cut (its 1 kHz envelope; no new decode when it is cached). Falls back to the planned time."""
    try:
        env = avsync.sound_env(ac, apath) if apath else None
        if env is None or not len(env):
            return t_wav_s
        lo, hi = max(0, int((t_wav_s - within) * avsync.COARSE_HZ)), min(len(env), int((t_wav_s + within) * avsync.COARSE_HZ))
        if hi - lo < 20:
            return t_wav_s
        k = avsync.np.convolve(env[lo:hi], avsync.np.ones(50) / 50.0, mode="same")
        return (lo + int(avsync.np.argmin(k[25:-25])) + 25) / float(avsync.COARSE_HZ)
    except Exception:
        return t_wav_s


def drift_pieces(item, lk, ac, apath):
    """Drift as piecewise offsets (no time-stretch, no file change): when the head and the tail of a take were matched and the sound slipped more than a frame, the audio is cut into
    pieces, each carrying the slip at its middle, and each cut is moved to the quietest moment within 2 s. Pieces butt end to end on the timeline. Removing the cuts in the editor
    undoes it. -> [link] (one link when there is nothing to correct)."""
    ds, t2, th = lk.get("drift_samples"), lk.get("drift_t_s"), lk.get("window_start_s") or 0.0
    if not lk.get("drift_flag") or ds is None or not t2 or t2 - th <= 1:
        return [lk]
    lo, hi = lk["seg"]
    rate = lk["rate"]
    per_s = ds / float(t2 - th)                                    # samples of slip per second of the take (linear model, zero at the head window)
    total_frames = abs(per_s * (hi - lo)) / rate * item["fps"]
    n = max(1, int(-(-total_frames // 1)))
    if n <= 1:
        return [lk]
    cuts = [lo + (hi - lo) * k / n for k in range(1, n)]
    adj = []
    for c in cuts:                                                  # planned cut in take time -> moment in the sound file -> quietest moment near it -> back to take time
        wav_t = c + lk["a_at_v0"] / rate + per_s * (c - th) / rate
        q = _quiet_cut(ac, apath, wav_t)
        adj.append(round(c + (q - wav_t), 3))
    edges = [lo] + sorted(min(max(a, lo + 0.04), hi - 0.04) for a in adj) + [hi]
    out = []
    for k in range(n):
        a, b = edges[k], edges[k + 1]
        mid = (a + b) / 2.0
        shift = int(round(per_s * (mid - th)))
        p = {**lk, "seg": [round(a, 3), round(b, 3)], "a_at_v0": lk["a_at_v0"] + shift, "offset_frames": round((lk["a_at_v0"] + shift) / rate * item["fps"], 3), "piece": k + 1, "pieces": n}
        out.append(p)
    return out


def collect(scope, opts=None, sync_plus=False):
    """-> ({day label: [item]}, skipped names, meta). item = one synced video clip with its sound links, times in frames of the clip's own rate.
    sync_plus: clips that share a sound file are filed under one day, and no multicam groups are gathered."""
    opts = opts or clean_options({})
    jobs, label = export.scope_jobs(scope)
    only = None
    if scope.get("kind") == "clip":
        only = {(int(c["job_id"]), c["rel"]) for c in scope.get("clips") or []}
    eff = avsync.effective_all()
    clips = {c["key"]: c for c in avsync.load_clips()}
    days, skipped, unpaired = {}, [], []
    renamed = False
    drifted = []
    lane_map, cam_edges = {}, {}
    if sync_plus:
        from . import synclanes
        for pid in sorted({names._project_of(j) for j in jobs} - {None}):
            lm = synclanes.model(pid)
            for tr in lm["tracks"]["video"]:
                for b in tr["clips"]:
                    lane_map[(b["job_id"], b["rel"])] = (tr["name"] if opts["names"] else tr["label"], tr["pos"])
            for b in lm["no_track"]:
                lane_map[(b["job_id"], b["rel"])] = ("No track", 10 ** 6)
            groups_mc, _mo, _sg = multicam.index(pid)
            for g in groups_mc.values():
                by_m = {(m["vjob"], m["vrel"]): m for m in g["members"]}
                for k_m, m in by_m.items():
                    for ed in m.get("edges") or ():
                        wk = tuple(ed["with"])
                        if wk in by_m:
                            cam_edges.setdefault(k_m, []).append((wk, float(by_m[wk]["start_samples"] - m["start_samples"]) / GRATE, float(ed.get("conf") or 0)))
    for k, c in sorted(clips.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        if c["kind"] != "video" or c["job_id"] not in jobs or (only is not None and k not in only):
            continue
        e = eff.get(k) or {"links": []}
        if not e["links"]:
            if scope.get("only_paired"):
                skipped.append(c["name"])
                continue
            unpaired.append(c["name"])                                  # no recorder sound: goes out with its own camera audio, switched on
        m, t = c["m"], c["m"].get("technical") or {}
        fps = float(t.get("fps") or config.DEFAULTS["fps_standard"])
        label_tc = slatem.get(m, "tc") or t.get("timecode") or "00:00:00:00"
        drop = tcm.is_drop(label_tc)
        dur = float(t.get("duration") or 0)
        links = []
        c = c if c.get("project_id") is not None else {**c, "project_id": names._project_of(c["job_id"])}
        bk = names.book(c["project_id"])
        for lk in sorted(e["links"], key=lambda l: (l.get("lane", 1), l.get("seq", 1), l.get("fam_idx", 0))):
            ac = clips.get((lk["ajob"], lk["arel"]))
            if not ac:
                continue
            s = ac["m"].get("sound") or {}
            chn = names.channel_names(bk, ac)
            ch_on = [True] * len(chn) if opts["channels_on"] == "all" else [names.channel_on(bk, ac, c_["ch"]) for c_ in chn]
            renamed = renamed or any(c_["scope"] not in ("ixml", "default") for c_ in chn) if opts["names"] else renamed
            ch_names = [c_["name"] for c_ in chn] if opts["names"] else [c_["ixml"] or c_["default"] for c_ in chn]
            base = {**lk, "path": _path(ac, ac["m"]), "name": ac["name"], "channels": s.get("channels") or 1, "bits": s.get("bits") or 24, "rate": s.get("rate") or lk["rate"],
                    "a_dur": float(s.get("duration") or 0), "a_start_s": s.get("start_seconds"), "track_names": ch_names, "ch_names": ch_names, "ch_on": ch_on, "ixml": s.get("ixml") or {},
                    "tape": (s.get("ixml") or {}).get("tape"), "job_id": ac["job_id"], "rel": ac["rel"]}
            if opts["drift"] == "correct":
                geo = syncdrift.plan(base, fps)                           # a resampled copy of the sound is written at export time (syncdrift.apply); nothing is decoded here
                if geo:
                    base.update(dc_geo=geo, dc_src=base["path"])
                links.append(base)
            elif opts["drift"] == "segments" and lk.get("drift_flag"):
                pieces = drift_pieces({"fps": fps}, base, ac, avsync.media_path(ac["job_id"], ac["rel"]))
                if len(pieces) > 1:
                    drifted.append("%s (%d pieces)" % (c["name"], len(pieces)))
                links += pieces
            else:
                base["dc_off"] = True                                     # drift (if any) is reported in the result as not corrected
                links.append(base)
        ix = (links[0].get("ixml") or {}) if links else {}
        ca_n = names.camera_names(c["job_id"], m) if opts["names"] else list(t.get("audio_names") or [])
        angle_val = names.angle(bk, c["project_id"], names.angle_of(m, c["card"])) if opts["names"] else names.angle_of(m, c["card"])
        track_pos = None
        if sync_plus and k in lane_map:
            angle_val, track_pos = lane_map[k]
        item = {"key": k, "name": os.path.splitext(c["name"])[0], "file": c["name"], "path": _path(c, m), "fps": fps, "w": t.get("width"), "h": t.get("height"), "dur": dur,
                "dur_frames": int(round(dur * fps)), "tc": label_tc, "drop": drop, "tc_frames": tcm.label_to_frames(label_tc, fps, drop) or 0, "has_audio": bool(t.get("audio")),
                "audio_ch": int(t.get("audio_channels") or 1), "audio_rate": int(t.get("audio_rate") or 48000), "project_id": c["project_id"], "ca_names": ca_n,
                "angle": angle_val, "track_pos": track_pos, "cam_edges": cam_edges.get(k) or [],
                "scene": slatem.get(m, "scene") or ix.get("scene") or "", "shot": slatem.get(m, "shot") or "", "take": slatem.get(m, "take") or ix.get("take") or "",
                "notes": "; ".join(x for x in (slatem.get(m, "caption"), slatem.get(m, "comment"), ix.get("note")) if x), "circled": slatem.circled(m, ix.get("circled")),
                "camera": (m.get("camera") or {}).get("label") or "", "roll": m.get("roll") or "", "reel": t.get("reel") or "", "tape": ix.get("tape") or "", "links": links,
                "card": (multicam.camera_folder(c)[1] or c["card"]) if sync_plus else c["card"], "day": c["day_date"]}
        try:
            from . import locate_report
            item["keywords"] = locate_report.clip_keywords(c["job_id"], c["rel"])
        except Exception:
            item["keywords"] = []
        item["scratch_only"] = not links                                                       # no recorder match: the camera's own sound stays ENABLED (a clip with no recorder is never silent)
        item["raw_path"] = item["path"]
        item["link_mode"], dpath = syncmedia.link_mode(t, c["job_id"], c["rel"], opts["media"])
        if dpath:                                                                              # Dailies mode: the file is the dailies, the name / reel / timecode stay the RAW's
            df = syncmedia.facts(dpath)
            item.update(path=dpath, w=df.get("w") or item["w"], h=df.get("h") or item["h"])
        item["angle_renamed"] = item["angle"] != names.camera_label(m, c["card"])           # a person gave this camera an angle name: it shows wherever the camera is named (the plain day sequence too, not only multicam groups)
        item["shown_as"] = ("%s | %s" % (item["angle"], item["file"])) if item["angle_renamed"] else item["file"]
        d = db.one("SELECT sd.n, sd.date FROM job j JOIN shoot_day sd ON sd.id=j.day_id WHERE j.id=?", (c["job_id"],))
        item["day_label"] = "D%02d %s" % (d["n"], d["date"]) if d else "Day"
        days.setdefault(item["day_label"], []).append(item)
    if sync_plus:
        days = _days_by_shared_sound(days)
    for v in days.values():
        v.sort(key=lambda i: (i["card"] or "", i["camera"], i["tc_frames"], i["name"]))
        if opts["unsynced_to_end"]:                                   # the export option: clips with no sound linked go after the last synced clip, in their order; synced clips keep their order
            v.sort(key=lambda i: not (i["links"] or i.get("cam_edges")))
    if opts["one_per_rate"]:                                          # "One sequence per frame rate": a day with several rates becomes one sequence per rate
        nd = {}
        for dl, items in days.items():
            many = len({i["fps"] for i in items}) > 1
            for i in items:
                nd.setdefault(("%s @ %s fps" % (dl, ("%g" % i["fps"]))) if many else dl, []).append(i)
        days = nd
    groups = export_groups(days, clips, opts) if (opts["multicam"] != "off" and not sync_plus) else []
    return days, skipped, {"label": label, "unpaired": unpaired, "groups": groups, "renamed": renamed, "drifted": drifted}


def options_for(scope):
    """The export options with whether each can be used for this scope and, when not, a plain reason (the dialog shows every option and greys the ones that cannot apply)."""
    out = {k: {"id": k, "values": [v for v in a], "enabled": True, "reason": None} for k, a in OPTIONS.items()}
    try:
        days, _skipped, info = collect(scope, clean_options({}))
    except Exception:
        return list(out.values())
    items = [i for v in days.values() for i in v]
    angles = {i["angle"] for i in items}
    if len(angles) < 2:
        out["multicam"].update(enabled=False, reason="there is only one camera in this scope")
    elif not info.get("groups"):
        out["multicam"].update(enabled=False, reason="no multicam group has been found for these cameras yet")
    if not info.get("drifted") and not any(lk.get("drift_flag") for i in items for lk in i["links"]):
        out["drift"].update(enabled=False, reason="no clip drifts more than a frame")
    if not info.get("renamed"):
        out["names"].update(enabled=False, reason="no name has been changed")
    out["not_placed"].update(enabled=bool(info.get("unpaired")), reason=None if info.get("unpaired") else "every clip has its sound linked")
    out["unsynced_to_end"].update(enabled=bool(info.get("unpaired")), reason=None if info.get("unpaired") else "every clip is synced")
    out["track_attr"].update(enabled=True, reason="unverified in Premiere and Resolve: off unless you ask for it")
    return list(out.values())


def export_groups(days, clips, opts):
    """The multicam groups whose members (two or more) are in this export, with the angles named, the recorder files placed once on the group's timeline and their channels named.
    Group time is samples at 48000; frames are worked out at the group's own rate (a 59.94 angle beside a 23.976 one lands where it should)."""
    items = {i["key"]: i for v in days.values() for i in v}
    pids = sorted({i["project_id"] for i in items.values()} - {None})
    out = []
    for pid in pids:
        groups, _mo, _s = multicam.index(pid)
        bk = names.book(pid)
        for gid, g in sorted(groups.items(), key=lambda kv: (kv[1]["day_id"] or 0, kv[0])):
            mem = [m for m in g["members"] if (m["vjob"], m["vrel"]) in items]
            if len(mem) < 2:
                continue
            fps = float(g["fps"])
            base = min(m["start_samples"] for m in mem)
            angles = []
            for m in sorted(mem, key=lambda m: (m["start_samples"], m["vjob"], m["vrel"])):
                it = items[(m["vjob"], m["vrel"])]
                st = m["start_samples"] - base
                angles.append({"angle": it["angle"], "item": it, "start_samples": st, "start_frames": int(round(st / GRATE * fps)), "dur_frames": int(round(it["dur"] * fps)), "key": it["key"],
                               "edges": m.get("edges") or []})
            span_s = max(a["start_samples"] / GRATE + a["item"]["dur"] for a in angles)
            sound = []
            for s in g["sound"]:
                ac = clips.get((s["ajob"], s["arel"]))
                if not ac:
                    continue
                snd = ac["m"].get("sound") or {}
                chn = names.channel_names(bk, ac)
                ch_on = [True] * len(chn) if opts["channels_on"] == "all" else [names.channel_on(bk, ac, c_["ch"]) for c_ in chn]
                nm = [c_["name"] for c_ in chn] if opts["names"] else [c_["ixml"] or c_["default"] for c_ in chn]
                sound.append({**s, "at_samples": s["at_samples"] - base, "path": _path(ac, ac["m"]), "name": ac["name"], "channels": snd.get("channels") or 1, "bits": snd.get("bits") or 24,
                              "a_dur": float(snd.get("duration") or 0), "a_start_s": snd.get("start_seconds"), "ch_names": nm, "ch_on": ch_on})
            gname = names.group_name(bk, gid, g["name_default"]) if opts["names"] else g["name_default"]
            for a in angles:
                a["item"]["mc"] = {"gid": gid, "group": gname, "angle": a["angle"], "offset_frames": a["start_frames"], "start_samples": a["start_samples"]}
            out.append({"gid": gid, "name": gname, "fps": fps, "span_s": round(span_s, 3), "angles": angles, "sound": sound, "no_recorder": not sound, "anchor": g["anchor"],
                        "span_frames": int(round(span_s * fps)), "day": next((dl for dl, v in days.items() if any(i["key"] == angles[0]["key"] for i in v)), "")})
    return out


# ------------------------------------------------------------------------------------------------------------------------------ stacked layout (Sync+)
def _skey(lk):
    """The sound file a link points at, as it was before any drift-corrected copy replaced it (the copy keeps the recorder file's job and rel)."""
    if lk.get("job_id") is not None and lk.get("rel") is not None:
        return ("f", lk["job_id"], lk["rel"])
    return ("p", lk.get("dc_src") or lk.get("path"))


def _blocks(items):
    """The items in blocks of clips that share a sound file (or camera-to-camera audio sync), directly or through another clip, in the order of their first item."""
    parent = list(range(len(items)))
    by_key = {it["key"]: k for k, it in enumerate(items)}

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k
    first = {}
    for k, it in enumerate(items):
        for lk in it["links"]:
            s = _skey(lk)
            if s in first:
                a, b = root(first[s]), root(k)
                if a != b:
                    parent[max(a, b)] = min(a, b)
            else:
                first[s] = k
        for wk, _ds, _cf in it.get("cam_edges") or ():
            if wk in by_key:
                a, b = root(by_key[wk]), root(k)
                if a != b:
                    parent[max(a, b)] = min(a, b)
    out = {}
    for k, it in enumerate(items):
        out.setdefault(root(k), []).append(it)
    return [out[r] for r in sorted(out)]


def _days_by_shared_sound(days):
    """Clips that share a sound file go into ONE sequence even when their cameras were filed under different days (a camera with a wrong clock): the day most of them belong to
    (a tie: the day listed first)."""
    order = list(days)
    items = [i for v in days.values() for i in v]
    target = {}
    for b in _blocks(items):
        count = {}
        for it in b:
            count[it["day_label"]] = count.get(it["day_label"], 0) + 1
        dl = max(order, key=lambda d: (count.get(d, 0), -order.index(d)))
        for it in b:
            target[id(it)] = dl
    out = {}
    for dl in order:
        mine = [it for it in items if target[id(it)] == dl]
        if mine:
            for it in mine:
                it["day_label"] = dl
            out[dl] = mine
    return out


def _start_vs_sound(lk, geo=None):
    """Seconds from the first sample of the sound (`geo` reference copy when planned, else recorder file) to the clip's first frame."""
    if lk.get("piece"):
        return float(lk["a_at_v0"]) / float(lk["rate"])
    return syncdrift.start_vs_sound(lk, geo)


def _place_block(block):
    """{id(item): seconds from the block's first frame}: every clip at its place against the sound files it shares with the others (or camera-to-camera edges when no recorder sound is
    shared). For each shared sound, sync points are mapped onto the best reference camera's timeline when drift correction is planned, so early, full-length, and late clips line up
    vertically across the whole song. Strongest shared-sound links are followed first."""
    if len(block) == 1:
        return {id(block[0]): 0.0}
    s_cands = {}
    for it in block:
        for lk in it["links"]:
            if not lk.get("piece"):
                s_cands.setdefault(_skey(lk), []).append((it, lk))
    s_geo = {}
    s_ncam = {}
    for s, cands in s_cands.items():
        s_ncam[s] = len({id(it) for it, _ in cands})
        _, lk_ref = max(cands, key=lambda t: (bool(t[1].get("dc_geo")), float(t[1].get("confidence") or 0), float(t[1]["seg"][1]) - float(t[1]["seg"][0])))
        s_geo[s] = lk_ref.get("dc_geo")
    edges = {}
    by_key = {it["key"]: it for it in block}
    cam_adj = {}
    for it in block:
        best = {}
        for lk in it["links"]:
            s = _skey(lk)
            w = (0 if lk.get("piece") else 1, float(lk.get("confidence") or 0), float(lk["seg"][1]) - float(lk["seg"][0]))
            if s not in best or w > best[s][0]:
                best[s] = (w, lk)
        edges[id(it)] = {s: ((2, s_ncam.get(s, 1), 1 if s_geo.get(s) is not None else 0, w[1], w[2]), _start_vs_sound(lk, s_geo.get(s)))
                         for s, (w, lk) in best.items()}
        for wk, d_s, conf in it.get("cam_edges") or ():
            if wk in by_key:
                cam_adj.setdefault(id(it), []).append((id(by_key[wk]), d_s, (1, 0, 0, conf, 0.0)))
    pos, snd = {id(block[0]): 0.0}, {}
    while len(pos) < len(block):
        cand = None
        for it in block:
            u = id(it)
            for s, (w, sv) in edges[u].items():
                if u in pos and s not in snd:
                    c = (w, "s", s, pos[u] - sv)
                elif u not in pos and s in snd:
                    c = (w, "v", u, snd[s] + sv)
                else:
                    continue
                if cand is None or c[0] > cand[0]:
                    cand = c
            if u in pos:
                for v_id, d_s, w in cam_adj.get(u, ()):
                    if v_id not in pos:
                        c = (w, "v", v_id, pos[u] + d_s)
                        if cand is None or c[0] > cand[0]:
                            cand = c
        if cand is None:                                                                     # cannot happen inside one block; a safe end anyway
            for it in block:
                pos.setdefault(id(it), 0.0)
            break
        (snd if cand[1] == "s" else pos)[cand[2]] = cand[3]
    base = min(pos.values())
    return {k: v - base for k, v in pos.items()}


def stack_layout(days):
    """Where every clip sits in its day's stacked sequence (Sync+). -> {day: {fps, tracks: [name], track: {id(item): index}, start_s: {id(item): s}, start: {id(item): sequence
    frame}, length: {id(item): sequence frames}, frames}}. One video track per camera (its angle name), in the camera lane order (or first appearance); a camera gets a second (third ...)
    track only where two of its clips overlap. Blocks of clips that share a sound file follow one another. Read the links BEFORE drift correction replaces them."""
    out = {}
    for dl, items in days.items():
        fps = seq_rate(items)
        start_s, cursor = {}, 0.0
        for b in _blocks(items):
            rel = _place_block(b)
            for it in b:
                start_s[id(it)] = cursor + rel[id(it)]
            cursor = max(start_s[id(it)] + it["dur_frames"] / float(it["fps"]) for it in b)
        start = {id(it): int(round(start_s[id(it)] * fps)) for it in items}
        length = {id(it): max(1, int(round(it["dur_frames"] / float(it["fps"]) * fps))) for it in items}
        cam_ord = {}
        for idx, it in enumerate(items):
            tp = it.get("track_pos")
            rk = (0, tp, idx) if tp is not None else (1, idx, idx)
            if it["angle"] not in cam_ord or rk < cam_ord[it["angle"]]:
                cam_ord[it["angle"]] = rk
        cams = sorted(cam_ord, key=lambda c: cam_ord[c])
        tracks, track = [], {}
        for cam in cams:
            subs = []                                                                        # [end frame, track index] per track of this camera
            for it in sorted((it for it in items if it["angle"] == cam), key=lambda it: start[id(it)]):
                sub = next((s for s in subs if s[0] <= start[id(it)]), None)
                if sub is None:
                    nm = str(cam or "Camera")
                    sub = [0, len(tracks)]
                    tracks.append(nm if not subs else "%s %d" % (nm, len(subs) + 1))
                    subs.append(sub)
                sub[0] = start[id(it)] + length[id(it)]
                track[id(it)] = sub[1]
        out[dl] = {"fps": fps, "tracks": tracks, "track": track, "start_s": start_s, "start": start, "length": length,
                   "frames": max(start[id(it)] + length[id(it)] for it in items)}
    return out


def _seq_layout(days):
    """The day sequence of the DIT+ export: ONE picture track (named for its camera when there is only one), the clips end to end in their order."""
    out = {}
    for dl, items in days.items():
        fps = seq_rate(items)
        angles = []
        for i in items:
            if i["angle"] not in angles:
                angles.append(i["angle"])
        start, length, pos = {}, {}, 0
        for i in items:
            length[id(i)] = max(1, int(round(i["dur_frames"] / float(i["fps"]) * fps)))          # a clip's length in SEQUENCE frames (equal to dur_frames at the sequence rate)
            start[id(i)] = pos
            pos += length[id(i)]
        out[dl] = {"fps": fps, "tracks": [angles[0] if len(angles) == 1 else "Picture"], "track": {id(i): 0 for i in items}, "start": start, "length": length, "frames": pos}
    return out


def sound_tc_label(item, lk):
    """Timecode of the sound at the clip's first frame, written at the clip's frame rate: the 'Sound TC' Avid wants."""
    if lk.get("a_start_s") is None:
        return ""
    sec = lk["a_start_s"] + lk["a_at_v0"] / lk["rate"]
    return tcm.seconds_to_label(max(sec, 0), item["fps"], item["drop"])


# ------------------------------------------------------------------------------------------------------------------------------ FCPXML
def _fd(fps):
    f = tcm.exact(fps)
    for k, (n, d) in tcm.NTSC.items():
        if abs(float(fps) - k) < 0.02:
            return Fraction(d, n)
    return Fraction(1, int(round(f)))


def _t(fr):
    fr = Fraction(fr)
    return "0s" if fr == 0 else ("%ds" % fr.numerator if fr.denominator == 1 else "%d/%ds" % (fr.numerator, fr.denominator))


def _url(p):
    return "file://" + urllib.parse.quote(p, safe="/")


def _md(parent, key, value):
    if value not in (None, ""):
        ET.SubElement(parent, "md", key=key, value=str(value))


def _role(name):
    return "dialogue." + (re.sub(r"[^\w '-]", "", str(name or "")).strip() or "track")      # a role path: "." splits sub-roles and "," separates roles, so those two are dropped here (the full name is on the clip and the angle)


def fcpxml(days, title="2T5 DIT+", groups=None, layout=None):
    """`layout` (stack_layout, Sync+): each day's project stacks the cameras as connected lanes over an empty storyline, and `groups` is not used."""
    groups = groups or []
    root = ET.Element("fcpxml", version="1.10")
    res = ET.SubElement(root, "resources")
    fmt_ids, assets, n = {}, {}, [0]

    def rid():
        n[0] += 1
        return "r%d" % n[0]

    def fmt(i):
        k = (i["fps"], i["w"], i["h"])
        if k not in fmt_ids:
            fid = rid()
            fmt_ids[k] = fid
            ET.SubElement(res, "format", id=fid, name="FFVideoFormat%sp%s" % (i["h"], re.sub(r"\D", "", str(round(i["fps"] * 100)))), frameDuration=_t(_fd(i["fps"])), width=str(i["w"] or 1920), height=str(i["h"] or 1080))
        return fmt_ids[k]

    def asset_v(i):
        if i["path"] not in assets:
            aid = rid()
            assets[i["path"]] = aid
            a = ET.SubElement(res, "asset", id=aid, name=i["file"], start=_t(Fraction(i["tc_frames"]) * _fd(i["fps"])), duration=_t(Fraction(i["dur_frames"]) * _fd(i["fps"])),
                              hasVideo="1", format=fmt(i), hasAudio="1" if i["has_audio"] else "0", audioSources="1" if i["has_audio"] else "0", audioChannels=str(i["audio_ch"]), audioRate=str(i["audio_rate"]))
            ET.SubElement(a, "media-rep", kind="original-media", src=_url(i["path"]))
        return assets[i["path"]]

    def asset_a(lk):
        if lk["path"] not in assets:
            aid = rid()
            assets[lk["path"]] = aid
            a = ET.SubElement(res, "asset", id=aid, name=lk["name"], start="0s", duration=_t(Fraction(int(round(lk["a_dur"] * lk["rate"])), lk["rate"])), hasAudio="1", audioSources="1",
                              audioChannels=str(lk["channels"]), audioRate=str(lk["rate"]))
            ET.SubElement(a, "media-rep", kind="original-media", src=_url(lk["path"]))
        return assets[lk["path"]]

    def meta_of(parent, i):
        mdp = ET.SubElement(parent, "metadata")
        _md(mdp, "com.apple.proapps.studio.scene", i["scene"])
        _md(mdp, "com.apple.proapps.studio.shot", i["shot"])
        _md(mdp, "com.apple.proapps.studio.reel", i["roll"] or i["reel"])
        _md(mdp, "com.apple.proapps.studio.cameraName", i["angle"] if i.get("angle_renamed") else i["camera"])
        _md(mdp, "com.apple.proapps.studio.take", i["take"])
        _md(mdp, "com.apple.proapps.studio.circled", "1" if i["circled"] else None)

    def note_of(i):
        return " · ".join(x for x in (("Angle " + i["angle"]) if i.get("angle_renamed") else "", ("Scene " + i["scene"]) if i["scene"] else "", ("Shot " + i["shot"]) if i["shot"] else "", ("Take " + i["take"]) if i["take"] else "", "CIRCLED" if i["circled"] else "", i["notes"]) if x)

    def sync_clip(parent, i, offset_fr, lane=None, offset_s=None):
        """`offset_fr`: frames of the clip's rate on the parent's timeline, or `offset_s` (seconds, a Fraction); `lane`: the stacked track above the primary storyline."""
        fd = _fd(i["fps"])
        start = Fraction(i["tc_frames"]) * fd
        sc = ET.SubElement(parent, "sync-clip", name=("%s | %s" % (i["angle"], i["name"])) if i.get("angle_renamed") else i["name"], offset=_t(offset_s if offset_s is not None else Fraction(offset_fr) * fd),
                           start=_t(start), duration=_t(Fraction(i["dur_frames"]) * fd), tcStart=_t(start), tcFormat="DF" if i["drop"] else "NDF")
        if lane is not None:
            sc.set("lane", str(lane))
        nt = note_of(i)
        if nt:
            ET.SubElement(sc, "note").text = nt
        ac = ET.SubElement(sc, "asset-clip", ref=asset_v(i), name=i["file"], offset=_t(start), start=_t(start), duration=_t(Fraction(i["dur_frames"]) * fd), tcStart=_t(start),
                           tcFormat="DF" if i["drop"] else "NDF", audioRole="dialogue.camera-scratch")
        if i["has_audio"]:
            for ch in range(1, i["audio_ch"] + 1):                                        # the camera's scratch audio: kept, switched off
                nm = (i.get("ca_names") or [])[ch - 1] if len(i.get("ca_names") or []) >= ch else None
                ET.SubElement(ac, "audio-channel-source", srcCh=str(ch), role=_role(nm) if nm and not re.fullmatch(r"Int \d+", nm) else "dialogue.camera-scratch", active="0", enabled="0")
        flanes = {}
        for lk in i["links"]:
            lo, hi = lk["seg"]
            src_in = lo + lk["a_at_v0"] / lk["rate"]
            fa = Fraction(round(src_in * lk["rate"]), lk["rate"])
            fl = flanes.setdefault((lk.get("lane", 1), lk.get("fam_idx", 0)), len(flanes) + 1)          # mono files of one take play together: a lane each
            a = ET.SubElement(sc, "asset-clip", ref=asset_a(lk), name=lk["name"], lane=str(-fl), offset=_t(start + Fraction(round(lo * lk["rate"]), lk["rate"])),
                              start=_t(fa), duration=_t(Fraction(round((hi - lo) * lk["rate"]), lk["rate"])), srcEnable="audio", audioRole="dialogue")
            for ch in range(1, lk["channels"] + 1):                                     # one role per channel, named by the person (or the mixer); a channel that is off is inactive
                nm = lk["ch_names"][ch - 1] if len(lk.get("ch_names") or []) >= ch else "Tr%d" % ch
                on = lk["ch_on"][ch - 1] if len(lk.get("ch_on") or []) >= ch else True
                ET.SubElement(a, "audio-channel-source", srcCh=str(ch), role=_role(nm), active="1" if on else "0")
        if i.get("keywords"):
            ET.SubElement(sc, "keyword", start=_t(start), duration=_t(Fraction(i["dur_frames"]) * fd), value=", ".join(i["keywords"]), note="AI-estimated, not verified")
        meta_of(sc, i)
        return sc

    def mc_media(g):
        """A multicam media resource: one angle per camera (picture + its scratch audio, switched off unless it is the only sound), one audio angle per recorder lane."""
        first = g["angles"][0]["item"]
        media = ET.SubElement(res, "media", id=rid(), name=g["name"])
        mcm = ET.SubElement(media, "multicam", format=fmt(first), tcStart="0s", tcFormat="NDF")
        ids = {}
        for k, a in enumerate(g["angles"], 1):
            it = a["item"]
            fd = _fd(it["fps"])
            ang = ET.SubElement(mcm, "mc-angle", name=a["angle"], angleID="A%d" % k)
            off = Fraction(a["start_samples"], GRATE)
            if off > 0:
                ET.SubElement(ang, "gap", name="Gap", offset="0s", start="0s", duration=_t(off))
            start = Fraction(it["tc_frames"]) * fd
            ac = ET.SubElement(ang, "asset-clip", ref=asset_v(it), name=it["file"], offset=_t(off), start=_t(start), duration=_t(Fraction(it["dur_frames"]) * fd), tcStart=_t(start),
                               tcFormat="DF" if it["drop"] else "NDF", audioRole="dialogue.camera-scratch")
            if it.get("keywords"):
                ET.SubElement(ac, "keyword", start=_t(start), duration=_t(Fraction(it["dur_frames"]) * fd), value=", ".join(it["keywords"]), note="AI-estimated, not verified")
            on = g["no_recorder"] and k == 1
            if it["has_audio"]:
                for ch in range(1, it["audio_ch"] + 1):
                    ET.SubElement(ac, "audio-channel-source", srcCh=str(ch), role="dialogue.camera-scratch", active="1" if on else "0")
            ids[a["key"]] = "A%d" % k
        lanes = {}
        for s in g["sound"]:
            lanes.setdefault(s["lane"], []).append(s)
        sids = []
        for ln in sorted(lanes):
            ang = ET.SubElement(mcm, "mc-angle", name="Sound %d" % ln, angleID="S%d" % ln)
            gap = ET.SubElement(ang, "gap", name="Sound", offset="0s", start="0s", duration=_t(Fraction(round(g["span_s"] * GRATE), GRATE)))
            fl = {}
            for s in sorted(lanes[ln], key=lambda s: (s.get("fam_idx", 0), s["at_samples"])):
                t0 = max(Fraction(0), Fraction(s["at_samples"], GRATE))
                src_in = max(Fraction(0), Fraction(-s["at_samples"], GRATE))
                end = min(Fraction(round(g["span_s"] * GRATE), GRATE), Fraction(s["at_samples"], GRATE) + Fraction(round(s["a_dur"] * s["rate"]), s["rate"]))
                if end <= t0:
                    continue
                n_ = fl.setdefault(s.get("fam_idx", 0), len(fl) + 1)
                a = ET.SubElement(gap, "asset-clip", ref=asset_a({"path": s["path"], "name": s["name"], "a_dur": s["a_dur"], "rate": s["rate"], "channels": s["channels"]}), name=s["name"], lane=str(-n_),
                                  offset=_t(t0), start=_t(Fraction(round(src_in * s["rate"]), s["rate"])), duration=_t(end - t0), srcEnable="audio", audioRole="dialogue")
                for ch in range(1, s["channels"] + 1):
                    ET.SubElement(a, "audio-channel-source", srcCh=str(ch), role=_role(s["ch_names"][ch - 1] if len(s["ch_names"]) >= ch else "Tr%d" % ch), active="1" if (s["ch_on"][ch - 1] if len(s["ch_on"]) >= ch else True) else "0")
            sids.append("S%d" % ln)
        return media.get("id"), ids, sids

    def mc_clip(parent, g, mid, ids, sids, offset):
        d = Fraction(round(g["span_s"] * GRATE), GRATE)
        mcc = ET.SubElement(parent, "mc-clip", ref=mid, name=g["name"], offset=_t(offset), start="0s", duration=_t(d))
        ET.SubElement(mcc, "mc-source", angleID=ids[g["angles"][0]["key"]], srcEnable="all" if g["no_recorder"] else "video")      # no recorder: the first angle's own sound plays
        for s in sids:
            ET.SubElement(mcc, "mc-source", angleID=s, srcEnable="audio")
        return d

    lib = ET.SubElement(root, "library")
    for dl, items in days.items():
        ev = ET.SubElement(lib, "event", name=dl)
        for i in items:                                                                      # the bin: every synced clip
            sync_clip(ev, i, 0)
        if layout is not None:                                                               # Sync+: the cameras stacked, each clip at its place against the shared sound
            lay = layout[dl]
            proj = ET.SubElement(ev, "project", name=dl + " sequence")
            first = next(i for i in items if i["fps"] == seq_rate(items))
            sfd = _fd(first["fps"])
            tot = max(Fraction(lay["start"][id(i)]) * sfd + Fraction(i["dur_frames"]) * _fd(i["fps"]) for i in items)
            seq = ET.SubElement(proj, "sequence", format=fmt(first), duration=_t(tot), tcStart=_t(Fraction(tcm.label_to_frames(SEQ_START, first["fps"], first["drop"] and tcm.nominal(first["fps"]) in (30, 60)) or 0) * sfd),
                                tcFormat="DF" if first["drop"] else "NDF", audioLayout="stereo", audioRate="48k")
            gap = ET.SubElement(ET.SubElement(seq, "spine"), "gap", name="Gap", offset="0s", start="0s", duration=_t(tot))     # an empty storyline: every camera is a connected lane above it
            for i in sorted(items, key=lambda i: (lay["track"][id(i)], lay["start"][id(i)])):
                sync_clip(gap, i, 0, lane=lay["track"][id(i)] + 1, offset_s=Fraction(lay["start"][id(i)]) * sfd)
            continue
        dgroups = [g for g in groups if g["day"] == dl]
        built = [(g,) + mc_media(g) for g in dgroups]
        for g, mid, ids, sids in built:                                                      # the bin: every multicam clip
            mc_clip(ev, g, mid, ids, sids, 0)
        proj = ET.SubElement(ev, "project", name=dl + " sequence")
        first = next(i for i in items if i["fps"] == seq_rate(items))                        # the sequence takes the most common rate of the day
        grouped = {a["key"] for g in dgroups for a in g["angles"]}
        rest = [i for i in items if i["key"] not in grouped]                                 # clips in no group follow the groups
        tot = sum((Fraction(g["span_s"]).limit_denominator(GRATE) for g in dgroups), Fraction(0)) + sum((Fraction(i["dur_frames"]) * _fd(i["fps"]) for i in rest), Fraction(0))
        seq = ET.SubElement(proj, "sequence", format=fmt(first), duration=_t(tot), tcStart=_t(Fraction(tcm.label_to_frames(SEQ_START, first["fps"], first["drop"] and tcm.nominal(first["fps"]) in (30, 60)) or 0) * _fd(first["fps"])),
                            tcFormat="DF" if first["drop"] else "NDF", audioLayout="stereo", audioRate="48k")
        sp = ET.SubElement(seq, "spine")
        pos = Fraction(0)
        for g, mid, ids, sids in built:
            pos += mc_clip(sp, g, mid, ids, sids, pos)
        for i in rest:
            sync_clip(sp, i, pos / _fd(i["fps"]))
            pos += Fraction(i["dur_frames"]) * _fd(i["fps"])
    return _xml(root, '<!DOCTYPE fcpxml>')


_XML_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿\ud800-\udfff]")      # not allowed in XML 1.0, plus lone surrogates (they cannot be encoded as UTF-8)


def _xml_text(s):
    """A text node or attribute value a name from the card could poison: characters XML cannot hold are dropped, so the file always parses and always encodes."""
    return _XML_BAD.sub("", s) if isinstance(s, str) and s else s


def _edl_text(v):
    """One field of an EDL line: every line break, control, format, line / paragraph separator, surrogate and private-use character becomes a space, so a file name or a note can never start a line of its own."""
    s = "" if v is None else str(v)
    return "".join(" " if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") else ch for ch in s)


def _xml(root, doctype=""):
    for el in root.iter():
        el.text, el.tail = _xml_text(el.text), _xml_text(el.tail)
        for k, v in list(el.attrib.items()):
            el.attrib[k] = _xml_text(v)
    ET.indent(root)
    body = ET.tostring(root, encoding="unicode")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n' + (doctype + "\n" if doctype else "") + body + "\n").encode("utf-8")


# ------------------------------------------------------------------------------------------------------------------------------ xmeml (Premiere, Resolve)
def _rate(parent, fps):
    r = ET.SubElement(parent, "rate")
    ET.SubElement(r, "timebase").text = str(tcm.nominal(fps))
    ET.SubElement(r, "ntsc").text = "TRUE" if tcm.is_ntsc(fps) else "FALSE"


def _tcel(parent, fps, label, drop, frames, reel=None):
    t = ET.SubElement(parent, "timecode")
    _rate(t, fps)
    ET.SubElement(t, "string").text = label
    ET.SubElement(t, "frame").text = str(frames)
    ET.SubElement(t, "displayformat").text = "DF" if drop else "NDF"
    if reel:
        ET.SubElement(ET.SubElement(t, "reel"), "name").text = str(reel)


def _seq_tc(sq, fps, drop):
    """The sequence's start timecode: 01:00:00:00 (spec 11.2). The frame number agrees with the string."""
    d = bool(drop) and tcm.nominal(fps) in (30, 60)
    n = tcm.label_to_frames(SEQ_START, fps, d) or 0
    _tcel(sq, fps, tcm.frames_to_label(n, fps, d), d, n)


def xmeml(days, title="2T5 DIT+", groups=None, track_attr=False, opts=None, layout=None):
    opts = opts or {}
    omit_cam = bool(opts.get("omit_camera_sound"))
    groups = [] if layout is not None else (groups or [])
    root = ET.Element("xmeml", version="5")
    prj = ET.SubElement(root, "project")
    ET.SubElement(prj, "name").text = title
    kids = ET.SubElement(prj, "children")
    fids = {}

    def file_el(parent, key, name, path, fps, kind, **kw):
        """First use: the whole <file>; later uses: a reference by id (the FCP7 convention)."""
        if key in fids:
            ET.SubElement(parent, "file", id=fids[key])
            return
        fids[key] = "file-%d" % (len(fids) + 1)
        f = ET.SubElement(parent, "file", id=fids[key])
        ET.SubElement(f, "name").text = name
        ET.SubElement(f, "pathurl").text = _url(path)
        _rate(f, fps)
        ET.SubElement(f, "duration").text = str(kw["frames"])
        if kw.get("tc"):
            tcf = tcm.label_to_frames(kw["tc"], fps, kw.get("drop", False))          # the frame number always agrees with the string
            _tcel(f, fps, kw["tc"], kw.get("drop", False), tcf if tcf is not None else kw.get("tcf", 0), reel=kw.get("reel"))
        m = ET.SubElement(f, "media")
        if kind == "video":
            v = ET.SubElement(ET.SubElement(m, "video"), "samplecharacteristics")
            _rate(v, fps)
            ET.SubElement(v, "width").text = str(kw.get("w") or 1920)
            ET.SubElement(v, "height").text = str(kw.get("h") or 1080)
        if kw.get("channels"):
            a = ET.SubElement(m, "audio")
            sc = ET.SubElement(a, "samplecharacteristics")
            ET.SubElement(sc, "depth").text = str(kw.get("bits") or 16)
            ET.SubElement(sc, "samplerate").text = str(kw.get("rate") or 48000)
            ET.SubElement(a, "channelcount").text = str(kw["channels"])

    def logging(ci, i):
        li = ET.SubElement(ci, "logginginfo")
        ET.SubElement(li, "scene").text = i["scene"]
        ET.SubElement(li, "shottake").text = "%s%s" % (i["shot"], ("/" + i["take"]) if i["take"] else "") if (i["shot"] or i["take"]) else ""
        ET.SubElement(li, "lognote").text = i["notes"]
        ET.SubElement(li, "good").text = "TRUE" if i["circled"] else "FALSE"
        cm = ET.SubElement(ci, "comments")
        ET.SubElement(cm, "mastercomment1").text = i["angle"] if i.get("angle_renamed") else i["camera"]
        ET.SubElement(cm, "mastercomment2").text = "Scene %s Take %s" % (i["scene"], i["take"])
        if i.get("keywords"):
            ET.SubElement(cm, "mastercomment3").text = "Objects (AI-estimated): " + ", ".join(i["keywords"])

    for dl, items in days.items():
        lay = layout[dl] if layout is not None else None
        fps = lay["fps"] if lay is not None else seq_rate(items)                    # the most common rate of the day, not the first clip's
        # master clips in the day's bin (video file with its own camera audio)
        bin_ = ET.SubElement(kids, "bin")
        ET.SubElement(bin_, "name").text = dl
        bk = ET.SubElement(bin_, "children")
        sq = ET.SubElement(kids, "sequence", id="seq-%s" % re.sub(r"\W", "", dl))
        ET.SubElement(sq, "name").text = dl + " sequence"
        dseq = {id(i): max(1, int(round(i["dur_frames"] / float(i["fps"]) * fps))) for i in items}          # a clip's length in SEQUENCE frames (equal to dur_frames at the sequence rate)
        tot = lay["frames"] if lay is not None else sum(dseq.values())
        ET.SubElement(sq, "duration").text = str(tot)
        _rate(sq, fps)
        _seq_tc(sq, fps, items[0]["drop"])
        media = ET.SubElement(sq, "media")
        vid = ET.SubElement(media, "video")
        vf = ET.SubElement(ET.SubElement(vid, "format"), "samplecharacteristics")
        _rate(vf, fps)
        ET.SubElement(vf, "width").text = str(items[0]["w"] or 1920)
        ET.SubElement(vf, "height").text = str(items[0]["h"] or 1080)
        if lay is not None:
            ntr = len(lay["tracks"])
            vtracks = [_track_el(vid, nm, track_attr) for nm in lay["tracks"]]      # one picture track per camera, named for it, stacked
            aud = ET.SubElement(media, "audio")
            ET.SubElement(aud, "numOutputChannels").text = "2"
            ET.SubElement(ET.SubElement(aud, "format"), "samplecharacteristics").append(_leaf("depth", "24"))
            on_tr = [sorted((i for i in items if lay["track"][id(i)] == t), key=lambda i: lay["start"][id(i)]) for t in range(ntr)]
            tracks = []
            cid = [0]
            for t in range(ntr):
                si = len(tracks)
                tracks.append(_track_el(aud, "Camera scratch" if ntr == 1 else "%s scratch" % lay["tracks"][t], track_attr))
                tracks[si].set("MZ.TrackTargeted", "0")
                a_subs = {}                                                         # key -> [[end_frame, base_track_idx, nch], ...]
                for idx, i in enumerate(on_tr[t]):
                    d = i["dur_frames"]
                    ds = lay["length"][id(i)]
                    pos = lay["start"][id(i)]
                    cid[0] += 1
                    vclip = ET.SubElement(vtracks[t], "clipitem", id="clipitem-%d" % cid[0])
                    ET.SubElement(vclip, "name").text = i.get("shown_as") or i["file"]
                    ET.SubElement(vclip, "enabled").text = "TRUE"
                    ET.SubElement(vclip, "duration").text = str(d)
                    _rate(vclip, i["fps"])
                    ET.SubElement(vclip, "start").text = str(pos)
                    ET.SubElement(vclip, "end").text = str(pos + ds)
                    ET.SubElement(vclip, "in").text = "0"
                    ET.SubElement(vclip, "out").text = str(d)
                    file_el(vclip, "v:" + i["path"], i["file"], i["path"], i["fps"], "video", frames=d, tc=i["tc"], drop=i["drop"], tcf=i["tc_frames"], w=i["w"], h=i["h"],
                            channels=(i["audio_ch"] if i["has_audio"] else 0), bits=16, rate=i["audio_rate"], reel=i.get("reel") or i.get("roll") or None)
                    logging(vclip, i)
                    vid_cid = cid[0]
                    if i["has_audio"] and not (omit_cam and not i.get("scratch_only")):
                        cid[0] += 1
                        sc = ET.SubElement(tracks[si], "clipitem", id="clipitem-%d" % cid[0])
                        ET.SubElement(sc, "name").text = i["file"] + " (camera scratch)"
                        ET.SubElement(sc, "enabled").text = "TRUE" if (i.get("scratch_only") and i.get("link_mode") != "dailies") else "FALSE"
                        ET.SubElement(sc, "duration").text = str(d)
                        _rate(sc, i["fps"])
                        for tag, v in (("start", pos), ("end", pos + ds), ("in", 0), ("out", d)):
                            ET.SubElement(sc, tag).text = str(v)
                        file_el(sc, "v:" + i["path"], i["file"], i["path"], i["fps"], "video", frames=d)
                        st = ET.SubElement(sc, "sourcetrack")
                        ET.SubElement(st, "mediatype").text = "audio"
                        ET.SubElement(st, "trackindex").text = "1"
                    for lk in i["links"]:
                        lo, hi = lk["seg"]
                        s0 = pos + int(round(lo * fps))
                        n = max(1, int(round(hi * fps)) - int(round(lo * fps)))
                        n_src = max(1, int(round(hi * i["fps"])) - int(round(lo * i["fps"])))
                        src_in = int(round((lo + lk["a_at_v0"] / lk["rate"]) * i["fps"]))
                        afr = int(round(lk["a_dur"] * i["fps"]))
                        akey = (lk.get("lane", 1), lk.get("fam_idx", 0))
                        subs = a_subs.setdefault(akey, [])
                        sub = next((sb for sb in subs if sb[0] <= s0 and sb[2] >= lk["channels"]), None)
                        if sub is None:
                            bidx = len(tracks)
                            for ch in range(1, lk["channels"] + 1):
                                nm_t = lk["ch_names"][ch - 1] if len(lk.get("ch_names") or []) >= ch else "Tr%d" % ch
                                tracks.append(_track_el(aud, nm_t, track_attr))
                            sub = [0, bidx, lk["channels"]]
                            subs.append(sub)
                        sub[0] = s0 + n
                        for ch in range(1, lk["channels"] + 1):
                            cid[0] += 1
                            ci = ET.SubElement(tracks[sub[1] + ch - 1], "clipitem", id="clipitem-%d" % cid[0])
                            nm = lk["ch_names"][ch - 1] if len(lk.get("ch_names") or []) >= ch else "Tr%d" % ch
                            ET.SubElement(ci, "name").text = "%s %s" % (lk["name"], nm)
                            ET.SubElement(ci, "enabled").text = "TRUE" if (lk["ch_on"][ch - 1] if len(lk.get("ch_on") or []) >= ch else True) else "FALSE"
                            ET.SubElement(ci, "duration").text = str(afr)
                            _rate(ci, i["fps"])
                            for tag, v in (("start", s0), ("end", s0 + n), ("in", src_in), ("out", src_in + n_src)):
                                ET.SubElement(ci, tag).text = str(v)
                            file_el(ci, "a:" + lk["path"], lk["name"], lk["path"], i["fps"], "audio", frames=afr, tc=sound_tc_label(i, {**lk, "a_at_v0": 0}) or None, drop=i["drop"], tcf=0,
                                    channels=lk["channels"], bits=lk["bits"], rate=lk["rate"])
                            st = ET.SubElement(ci, "sourcetrack")
                            ET.SubElement(st, "mediatype").text = "audio"
                            ET.SubElement(st, "trackindex").text = str(ch)
                            lg = ET.SubElement(ci, "link")
                            ET.SubElement(lg, "linkclipref").text = "clipitem-%d" % vid_cid
                            ET.SubElement(lg, "mediatype").text = "video"
                            ET.SubElement(lg, "trackindex").text = str(t + 1)
                            ET.SubElement(lg, "clipindex").text = str(idx + 1)
            continue
        angles_in_day = []
        for i in items:
            if i["angle"] not in angles_in_day:
                angles_in_day.append(i["angle"])
        vtr = _track_el(vid, angles_in_day[0] if len(angles_in_day) == 1 else "Picture", track_attr)       # one picture track: it is named for its camera when there is only one
        aud = ET.SubElement(media, "audio")
        ET.SubElement(aud, "numOutputChannels").text = "2"
        ET.SubElement(ET.SubElement(aud, "format"), "samplecharacteristics").append(_leaf("depth", "24"))
        # audio track plan: track 1 = the camera scratch (disabled), then lane channels
        lane_ch, tnames = {}, {}
        for i in items:
            for lk in i["links"]:
                key = (lk.get("lane", 1), lk.get("fam_idx", 0))                  # mono files of one take sit side by side, each on its own track
                lane_ch[key] = max(lane_ch.get(key, 0), lk["channels"])
                for ch in range(1, lk["channels"] + 1):
                    tnames.setdefault((key, ch), lk["ch_names"][ch - 1] if len(lk.get("ch_names") or []) >= ch else "Tr%d" % ch)
        base, nxt = {}, 2
        for lane in sorted(lane_ch):
            base[lane] = nxt
            nxt += lane_ch[lane]
        tnm = {base[key] - 1 + ch - 1: nm for (key, ch), nm in tnames.items()}
        tracks = [_track_el(aud, "Camera scratch" if k == 0 else tnm.get(k), track_attr) for k in range(nxt - 1)]
        tracks[0].set("MZ.TrackTargeted", "0")
        pos = 0
        cid = [0]
        for idx, i in enumerate(items):
            d = i["dur_frames"]                                                           # in the CLIP's own frames (duration, in, out)
            ds = dseq[id(i)]                                                              # in sequence frames (start, end)
            cid[0] += 1
            vclip = ET.SubElement(vtr, "clipitem", id="clipitem-%d" % cid[0])
            ET.SubElement(vclip, "name").text = i.get("shown_as") or i["file"]
            ET.SubElement(vclip, "enabled").text = "TRUE"
            ET.SubElement(vclip, "duration").text = str(d)
            _rate(vclip, i["fps"])
            ET.SubElement(vclip, "start").text = str(pos)
            ET.SubElement(vclip, "end").text = str(pos + ds)
            ET.SubElement(vclip, "in").text = "0"
            ET.SubElement(vclip, "out").text = str(d)
            file_el(vclip, "v:" + i["path"], i["file"], i["path"], i["fps"], "video", frames=d, tc=i["tc"], drop=i["drop"], tcf=i["tc_frames"], w=i["w"], h=i["h"],
                    channels=(i["audio_ch"] if i["has_audio"] else 0), bits=16, rate=i["audio_rate"], reel=i.get("reel") or i.get("roll") or None)
            logging(vclip, i)
            vid_cid = cid[0]
            if i["has_audio"] and not (omit_cam and not i.get("scratch_only")):             # the camera scratch audio: switched off when a recorder holds the sound, ON when it is all there is
                cid[0] += 1
                sc = ET.SubElement(tracks[0], "clipitem", id="clipitem-%d" % cid[0])
                ET.SubElement(sc, "name").text = i["file"] + " (camera scratch)"
                ET.SubElement(sc, "enabled").text = "TRUE" if (i.get("scratch_only") and i.get("link_mode") != "dailies") else "FALSE"
                ET.SubElement(sc, "duration").text = str(d)
                _rate(sc, i["fps"])
                for tag, v in (("start", pos), ("end", pos + ds), ("in", 0), ("out", d)):
                    ET.SubElement(sc, tag).text = str(v)
                file_el(sc, "v:" + i["path"], i["file"], i["path"], i["fps"], "video", frames=d)
                st = ET.SubElement(sc, "sourcetrack")
                ET.SubElement(st, "mediatype").text = "audio"
                ET.SubElement(st, "trackindex").text = "1"
            for lk in i["links"]:
                lo, hi = lk["seg"]
                s0 = pos + int(round(lo * fps))                                              # sequence frames (the sequence rate)
                n = max(1, int(round(hi * fps)) - int(round(lo * fps)))                      # end and start each rounded once: pieces of one lane butt exactly
                n_src = max(1, int(round(hi * i["fps"])) - int(round(lo * i["fps"])))        # the same stretch in the clip's own frames (in / out)
                src_in = int(round((lo + lk["a_at_v0"] / lk["rate"]) * i["fps"]))
                afr = int(round(lk["a_dur"] * i["fps"]))
                for ch in range(1, lk["channels"] + 1):
                    cid[0] += 1
                    ci = ET.SubElement(tracks[base[(lk.get("lane", 1), lk.get("fam_idx", 0))] - 1 + ch - 1], "clipitem", id="clipitem-%d" % cid[0])
                    nm = lk["ch_names"][ch - 1] if len(lk.get("ch_names") or []) >= ch else "Tr%d" % ch
                    ET.SubElement(ci, "name").text = "%s %s" % (lk["name"], nm)
                    ET.SubElement(ci, "enabled").text = "TRUE" if (lk["ch_on"][ch - 1] if len(lk.get("ch_on") or []) >= ch else True) else "FALSE"
                    ET.SubElement(ci, "duration").text = str(afr)
                    _rate(ci, i["fps"])
                    for tag, v in (("start", s0), ("end", s0 + n), ("in", src_in), ("out", src_in + n_src)):
                        ET.SubElement(ci, tag).text = str(v)
                    file_el(ci, "a:" + lk["path"], lk["name"], lk["path"], i["fps"], "audio", frames=afr, tc=sound_tc_label(i, {**lk, "a_at_v0": 0}) or None, drop=i["drop"], tcf=0,
                            channels=lk["channels"], bits=lk["bits"], rate=lk["rate"])
                    st = ET.SubElement(ci, "sourcetrack")
                    ET.SubElement(st, "mediatype").text = "audio"
                    ET.SubElement(st, "trackindex").text = str(ch)
                    lg = ET.SubElement(ci, "link")
                    ET.SubElement(lg, "linkclipref").text = "clipitem-%d" % vid_cid
                    ET.SubElement(lg, "mediatype").text = "video"
                    ET.SubElement(lg, "trackindex").text = "1"
                    ET.SubElement(lg, "clipindex").text = str(idx + 1)
            pos += ds
    # one sequence per multicam group: picture track 1..n = the angles, each at its place on the group's timeline; audio = the recorder lanes (named), then each camera's scratch
    # (switched off unless there is no recorder). Premiere and Resolve build the multicam clip from it; the clip name carries the angle (a bin / clip name survives import everywhere).
    for g in groups:
        fps = g["fps"]
        sq = ET.SubElement(kids, "sequence", id="seq-mc-%s" % g["gid"])
        ET.SubElement(sq, "name").text = "%s (multicam)" % g["name"]
        ET.SubElement(sq, "duration").text = str(g["span_frames"])
        _rate(sq, fps)
        _seq_tc(sq, fps, False)
        media = ET.SubElement(sq, "media")
        vid = ET.SubElement(media, "video")
        vf = ET.SubElement(ET.SubElement(vid, "format"), "samplecharacteristics")
        _rate(vf, fps)
        first = g["angles"][0]["item"]
        ET.SubElement(vf, "width").text = str(first["w"] or 1920)
        ET.SubElement(vf, "height").text = str(first["h"] or 1080)
        aud = ET.SubElement(media, "audio")
        ET.SubElement(aud, "numOutputChannels").text = "2"
        ET.SubElement(ET.SubElement(aud, "format"), "samplecharacteristics").append(_leaf("depth", "24"))
        cid = [0]
        for k, a in enumerate(g["angles"], 1):
            it = a["item"]
            vtr = _track_el(vid, a["angle"], track_attr)                                  # one picture track per angle, named for it
            cid[0] += 1
            vc = ET.SubElement(vtr, "clipitem", id="mc%s-v%d" % (g["gid"], k))
            ET.SubElement(vc, "name").text = "%s | %s" % (a["angle"], it["file"])
            ET.SubElement(vc, "enabled").text = "TRUE"
            ET.SubElement(vc, "duration").text = str(it["dur_frames"])
            _rate(vc, it["fps"])
            for tag, v in (("start", a["start_frames"]), ("end", a["start_frames"] + a["dur_frames"]), ("in", 0), ("out", it["dur_frames"])):
                ET.SubElement(vc, tag).text = str(v)
            file_el(vc, "v:" + it["path"], it["file"], it["path"], it["fps"], "video", frames=it["dur_frames"], tc=it["tc"], drop=it["drop"], tcf=it["tc_frames"], w=it["w"], h=it["h"],
                    channels=it["audio_ch"] if it["has_audio"] else 0, bits=16, rate=it["audio_rate"], reel=it.get("reel") or it.get("roll") or None)
            logging(vc, it)
            _marker(vc, "SYNC", 0, ("the group starts %d frames before this clip" % a["start_frames"]) if a["start_frames"] else "the group starts here")     # the common sync point, visible in the editor
        _marker(sq, "SYNC", 0, "group start")
        gl = {}
        for s in g["sound"]:
            key = (s["lane"], s.get("fam_idx", 0))
            gl[key] = max(gl.get(key, 0), s["channels"])
        gbase, nxt = {}, 0
        for key in sorted(gl):
            gbase[key] = nxt
            nxt += gl[key]
        gnm = {}
        for s in g["sound"]:
            for ch in range(1, s["channels"] + 1):
                gnm.setdefault(gbase[(s["lane"], s.get("fam_idx", 0))] + ch - 1, s["ch_names"][ch - 1] if len(s["ch_names"]) >= ch else "Tr%d" % ch)
        atracks = [_track_el(aud, gnm.get(k), track_attr) for k in range(nxt)]
        for s in g["sound"]:
            t0 = max(0.0, s["at_samples"] / GRATE)
            t1 = min(g["span_s"], s["at_samples"] / GRATE + s["a_dur"])
            if t1 <= t0:
                continue
            s0, n = int(round(t0 * fps)), max(1, int(round(t1 * fps)) - int(round(t0 * fps)))
            src_in = int(round((t0 - s["at_samples"] / GRATE) * fps))
            afr = int(round(s["a_dur"] * fps))
            for ch in range(1, s["channels"] + 1):
                cid[0] += 1
                ci = ET.SubElement(atracks[gbase[(s["lane"], s.get("fam_idx", 0))] + ch - 1], "clipitem", id="mc%s-a%d" % (g["gid"], cid[0]))
                ET.SubElement(ci, "name").text = "%s %s" % (s["name"], s["ch_names"][ch - 1] if len(s["ch_names"]) >= ch else "Tr%d" % ch)
                ET.SubElement(ci, "enabled").text = "TRUE" if (s["ch_on"][ch - 1] if len(s["ch_on"]) >= ch else True) else "FALSE"
                ET.SubElement(ci, "duration").text = str(afr)
                _rate(ci, fps)
                for tag, v in (("start", s0), ("end", s0 + n), ("in", src_in), ("out", src_in + n)):
                    ET.SubElement(ci, tag).text = str(v)
                file_el(ci, "a:" + s["path"], s["name"], s["path"], fps, "audio", frames=afr, tc=tcm.seconds_to_label(s["a_start_s"], fps, False) if s.get("a_start_s") is not None else None, drop=False, tcf=0,
                        channels=s["channels"], bits=s["bits"], rate=s["rate"])
                st = ET.SubElement(ci, "sourcetrack")
                ET.SubElement(st, "mediatype").text = "audio"
                ET.SubElement(st, "trackindex").text = str(ch)
        for k, a in enumerate(g["angles"], 1):
            it = a["item"]
            if not it["has_audio"]:
                continue
            if omit_cam and not g["no_recorder"]:
                continue
            tr = _track_el(aud, "%s scratch" % a["angle"], track_attr)
            sc = ET.SubElement(tr, "clipitem", id="mc%s-s%d" % (g["gid"], k))
            ET.SubElement(sc, "name").text = "%s | %s (camera scratch)" % (a["angle"], it["file"])
            ET.SubElement(sc, "enabled").text = "TRUE" if (g["no_recorder"] and k == 1) else "FALSE"
            ET.SubElement(sc, "duration").text = str(it["dur_frames"])
            _rate(sc, it["fps"])
            for tag, v in (("start", a["start_frames"]), ("end", a["start_frames"] + a["dur_frames"]), ("in", 0), ("out", it["dur_frames"])):
                ET.SubElement(sc, tag).text = str(v)
            file_el(sc, "v:" + it["path"], it["file"], it["path"], it["fps"], "video", frames=it["dur_frames"])
            st = ET.SubElement(sc, "sourcetrack")
            ET.SubElement(st, "mediatype").text = "audio"
            ET.SubElement(st, "trackindex").text = "1"
    return _xml(root, "<!DOCTYPE xmeml>")


def _leaf(tag, text):
    e = ET.Element(tag)
    e.text = text
    return e


# ------------------------------------------------------------------------------------------------------------------------------ EDL
def _unique_reel(want, ident, taken):
    """An EDL reel is unique per file: a collision gets a short numeric suffix (the reel-to-file map goes to the JSON)."""
    r, k = want, 1
    while r in taken and taken[r] != ident:
        k += 1
        r = want[:8 - len(str(k))] + str(k)
    taken[r] = ident
    return r


def edl(days, title="2T5 DIT+", reelmap=None):
    reelmap = reelmap if reelmap is not None else {}
    out = ["TITLE: %s" % re.sub(r"[^\w .-]", "_", title)]          # one TITLE per file; the days follow one another on the record side with continuing event numbers
    n, pos = 0, 0
    for dl, items in days.items():
        fps = seq_rate(items)
        drop = bool(next((i["drop"] for i in items if i["fps"] == fps), items[0]["drop"])) and tcm.nominal(fps) in (30, 60)          # drop frame is the SEQUENCE rate's, never another clip's
        out += ["FCM: %s" % ("DROP FRAME" if drop else "NON-DROP FRAME"), "* DAY: %s" % _edl_text(dl), ""]
        hour = tcm.label_to_frames("01:00:00:00", fps, drop)                                                                       # record side starts at 01:00:00:00
        for i in items:
            d = max(1, int(round(i["dur_frames"] / float(i["fps"]) * fps)))
            rec_in, rec_out = tcm.frames_to_label(hour + pos, fps, drop), tcm.frames_to_label(hour + pos + d, fps, drop)
            t0 = i["tc_frames"]
            if i["fps"] != fps or bool(i["drop"] and tcm.nominal(i["fps"]) in (30, 60)) != drop:          # a clip of another rate: its timecode LABEL (own rate, own drop) re-counted at the sequence rate
                t0 = tcm.label_to_frames(tcm.frames_to_label(t0, i["fps"], i["drop"]), fps, drop)
                if t0 is None:
                    t0 = i["tc_frames"]
            src_in, src_out = tcm.frames_to_label(t0, fps, drop), tcm.frames_to_label(t0 + d, fps, drop)
            reel = _unique_reel(re.sub(r"[^A-Z0-9]", "", (i["reel"] or i["roll"] or i["name"]).upper())[:8] or "AX", "%s|%s|%s" % (i.get("card") or "", i.get("camera") or "", os.path.dirname(i.get("raw_path") or i["path"])), reelmap)      # clips of one card share a reel; the same reel name on ANOTHER card / camera gets a suffix
            n += 1
            out += ["%03d  %-8s V     C        %s %s %s %s" % (n, reel, src_in, src_out, rec_in, rec_out), "* FROM CLIP NAME: %s" % _edl_text(i["file"]),
                    "* SCENE %s SHOT %s TAKE %s%s" % (_edl_text(i["scene"]), _edl_text(i["shot"]), _edl_text(i["take"]), " CIRCLED" if i["circled"] else ""), ("* NOTES: " + _edl_text(i["notes"])) if i["notes"] else "* CAMERA: %s" % _edl_text(i["camera"])]
            if i.get("keywords"):
                kws = []
                for k in i["keywords"]:
                    s = re.sub(r"\s+", " ", "".join(ch if 32 <= ord(ch) <= 126 else " " for ch in str(k or ""))).strip()
                    if s:
                        kws.append(s[:64])
                cur = ""
                for kw in kws:
                    cand = ("%s, %s" % (cur, kw)) if cur else kw
                    if len("* KEYWORDS: " + cand) > 80 and cur:
                        out.append("* KEYWORDS: " + cur)
                        cur = kw
                    else:
                        cur = cand
                if cur:
                    out.append("* KEYWORDS: " + cur)
            if i.get("mc"):
                out.append("* MULTICAM GROUP %s ANGLE %s" % (_edl_text(i["mc"]["group"]), _edl_text(i["mc"]["angle"])))
            out.append("")
            for lk in i["links"]:
                lo, hi = lk["seg"]
                a0 = (lk.get("a_start_s") or 0) + lo + lk["a_at_v0"] / lk["rate"]
                a1 = a0 + (hi - lo)
                s_in, s_out = tcm.seconds_to_label(a0, fps, drop), tcm.seconds_to_label(a1, fps, drop)
                r0, r1 = tcm.frames_to_label(hour + pos + int(round(lo * fps)), fps, drop), tcm.frames_to_label(hour + pos + int(round(hi * fps)), fps, drop)
                n += 1
                out += ["%03d  %-8s AA    C        %s %s %s %s" % (n, _unique_reel(re.sub(r"[^A-Z0-9]", "", (lk.get("tape") or lk["name"]).upper())[:8] or "SND", "snd|%s" % lk["path"], reelmap), s_in, s_out, r0, r1),
                        "* FROM CLIP NAME: %s" % _edl_text(lk["name"]), "* SOUND LANE %d (%s), SYNC %s, OFFSET %.2f FRAMES" % (lk.get("lane", 1), _edl_text(lk.get("recorder", "")), _edl_text(lk.get("method")), lk.get("offset_frames", 0)),
                        "* TRACKS: " + "; ".join("%d %s%s" % (c + 1, _edl_text(nm), "" if (lk["ch_on"][c] if len(lk.get("ch_on") or []) > c else True) else " (off)") for c, nm in enumerate(lk.get("ch_names") or [])), ""]
            pos += d
    return ("\n".join(out) + "\n").encode("utf-8")


# ------------------------------------------------------------------------------------------------------------------------------ AAF (best effort, pyaaf2)
def aaf(days, path, layout=None):
    """A linked-media AAF (composition with a video slot and one audio slot per sound channel, source clips pointing at the files by URL; when `layout` is given, one picture slot
    per stacked camera track with each clip at its synced position). pyaaf2 only; returns True/False."""
    try:
        import aaf2
    except ImportError:
        return False
    with aaf2.open(path, "w") as f:
        for dl, items in days.items():
            if layout is not None:
                lay = layout[dl]
                fps = lay["fps"]
                rate = Fraction(tcm.exact(fps)).limit_denominator(1001)
                comp = f.create.CompositionMob(_xml_text(dl + " sequence"))
                f.content.mobs.append(comp)
                for t, tname in enumerate(lay["tracks"]):
                    vslot = comp.create_picture_slot(rate)
                    try:
                        vslot.name = _xml_text(tname)
                    except Exception:
                        pass
                    vseq = f.create.Sequence(media_kind="picture")
                    vslot.segment = vseq
                    vfilled = 0
                    aslots = {}
                    for i in sorted((i for i in items if lay["track"][id(i)] == t), key=lambda i: lay["start"][id(i)]):
                        pos = lay["start"][id(i)]
                        mm = f.create.MasterMob(_xml_text(i["name"]))
                        sm = f.create.SourceMob(_xml_text(i["file"]))
                        f.content.mobs.append(mm)
                        f.content.mobs.append(sm)
                        desc = f.create.ImportDescriptor()
                        loc = f.create.NetworkLocator()
                        loc["URLString"].value = _url(i["path"])
                        desc["Locator"].append(loc)
                        sm.descriptor = desc
                        sm.create_picture_slot(rate)
                        sm.slots[0].segment.length = i["dur_frames"]
                        ms = mm.create_picture_slot(rate)
                        ms.segment = f.create.SourceClip(media_kind="picture", length=i["dur_frames"], start=0, mob_id=sm.mob_id, slot_id=sm.slots[0].slot_id)
                        if pos > vfilled:
                            vseq.components.append(f.create.Filler("picture", pos - vfilled))
                        vseq.components.append(f.create.SourceClip(media_kind="picture", length=lay["length"][id(i)], start=0, mob_id=mm.mob_id, slot_id=ms.slot_id))
                        vfilled = pos + lay["length"][id(i)]
                        for lk in i["links"]:
                            lo, hi = lk["seg"]
                            start_f = pos + int(round(lo * fps))
                            n = max(1, int(round(hi * fps)) - int(round(lo * fps)))
                            src_in = int(round((lo + lk["a_at_v0"] / lk["rate"]) * fps))
                            for ch in range(1, lk["channels"] + 1):
                                key = (lk.get("lane", 1), lk.get("fam_idx", 0), ch)
                                subs = aslots.setdefault(key, [])
                                sub = next((sb for sb in subs if sb[1] <= start_f), None)
                                if sub is None:
                                    sl = comp.create_sound_slot(rate)
                                    try:
                                        sl.name = _xml_text((lk.get("ch_names") or [])[ch - 1])
                                    except Exception:
                                        pass
                                    seq = f.create.Sequence(media_kind="sound")
                                    sl.segment = seq
                                    sub = [seq, 0]
                                    subs.append(sub)
                                seq, filled = sub
                                if start_f > filled:
                                    seq.components.append(f.create.Filler("sound", start_f - filled))
                                smob = f.create.SourceMob(_xml_text(lk["name"]))
                                f.content.mobs.append(smob)
                                d2 = f.create.ImportDescriptor()
                                l2 = f.create.NetworkLocator()
                                l2["URLString"].value = _url(lk["path"])
                                d2["Locator"].append(l2)
                                smob.descriptor = d2
                                smob.create_sound_slot(rate)
                                smob.slots[0].segment.length = int(round(lk["a_dur"] * fps))
                                seq.components.append(f.create.SourceClip(media_kind="sound", length=n, start=max(0, src_in), mob_id=smob.mob_id, slot_id=smob.slots[0].slot_id))
                                sub[1] = start_f + n
                continue
            fps = items[0]["fps"]
            rate = Fraction(tcm.exact(fps)).limit_denominator(1001)
            comp = f.create.CompositionMob(_xml_text(dl + " sequence"))
            f.content.mobs.append(comp)
            vslot = comp.create_picture_slot(rate)
            vseq = f.create.Sequence(media_kind="picture")
            vslot.segment = vseq
            aslots = {}
            pos = 0
            for i in items:
                mm = f.create.MasterMob(_xml_text(i["name"]))
                sm = f.create.SourceMob(_xml_text(i["file"]))
                f.content.mobs.append(mm)
                f.content.mobs.append(sm)
                desc = f.create.ImportDescriptor()
                loc = f.create.NetworkLocator()
                loc["URLString"].value = _url(i["path"])
                desc["Locator"].append(loc)
                sm.descriptor = desc
                sm.create_picture_slot(rate)
                sm.slots[0].segment.length = i["dur_frames"]
                ms = mm.create_picture_slot(rate)
                ms.segment = f.create.SourceClip(media_kind="picture", length=i["dur_frames"], start=0, mob_id=sm.mob_id, slot_id=sm.slots[0].slot_id)
                vseq.components.append(f.create.SourceClip(media_kind="picture", length=i["dur_frames"], start=0, mob_id=mm.mob_id, slot_id=ms.slot_id))
                for lk in i["links"]:
                    for ch in range(1, lk["channels"] + 1):
                        key = (lk.get("lane", 1), lk.get("fam_idx", 0), ch)
                        if key not in aslots:
                            sl = comp.create_sound_slot(rate)
                            try:
                                sl.name = _xml_text((lk.get("ch_names") or [])[ch - 1])                 # the track name, as the slot name (UNVERIFIED in Avid)
                            except Exception:
                                pass
                            seq = f.create.Sequence(media_kind="sound")
                            sl.segment = seq
                            aslots[key] = (seq, 0)
                        seq, filled = aslots[key]
                        lo, hi = lk["seg"]
                        start_f = pos + int(round(lo * fps))
                        if start_f > filled:
                            seq.components.append(f.create.Filler("sound", start_f - filled))
                        n = max(1, int(round((hi - lo) * fps)))
                        smob = f.create.SourceMob(_xml_text(lk["name"]))
                        f.content.mobs.append(smob)
                        d2 = f.create.ImportDescriptor()
                        l2 = f.create.NetworkLocator()
                        l2["URLString"].value = _url(lk["path"])
                        d2["Locator"].append(l2)
                        smob.descriptor = d2
                        smob.create_sound_slot(rate)
                        smob.slots[0].segment.length = int(round(lk["a_dur"] * fps))
                        src_in = int(round((lo + lk["a_at_v0"] / lk["rate"]) * fps))
                        seq.components.append(f.create.SourceClip(media_kind="sound", length=n, start=max(0, src_in), mob_id=smob.mob_id, slot_id=smob.slots[0].slot_id))
                        aslots[key] = (seq, start_f + n)
                pos += i["dur_frames"]
    return True


# ------------------------------------------------------------------------------------------------------------------------------ run
def run(spec):
    """spec: {target, scope{kind,id|clips}, folder?, resolve_flavor?} -> {files, warnings, folder}. Never overwrites (-2, -3 ...), same folder rules as the other exports."""
    target = spec.get("target")
    if target not in TARGETS:
        raise ValueError("target must be one of: " + ", ".join(TARGETS))
    folder = spec.get("folder") or export.remembered_folder()
    if not spec.get("folder") and not os.path.isdir(folder):
        config.makedirs(folder)
    why = export.folder_ok(folder) or (FOLDER_CHECK(spec, folder) if FOLDER_CHECK else None)
    if why:
        raise ValueError(why)
    opts = clean_options(spec)
    sync_plus = bool(spec.get("sync_plus"))
    days, skipped, info = collect(spec["scope"], opts, sync_plus=sync_plus)
    if spec.get("path_prefix"):
        _rewrite_prefix(days, info.get("groups") or [], spec["path_prefix"])
    if not days:
        raise ValueError("no synced clips in that scope yet" + (" (%d video clip(s) have no sound linked)" % len(skipped) if skipped else ""))
    warns = []
    stem = re.sub(r"[^\w .,()+-]+", "_", info["label"]).strip(" .") or "export"
    stem = export._safe(stem) if hasattr(export, "_safe") else stem
    layout = stack_layout(days) if sync_plus else None
    groups_all = info.get("groups") or []
    drift_rows = []
    if opts["drift"] == "correct":
        drift_rows = syncdrift.apply(days, folder, stem, warns, groups=groups_all)
        done = [r for r in drift_rows if r["corrected"]]
        if done:
            warns.append("Drift was corrected on %d of %d drifting clips: the recorder's sound was resampled onto each camera's clock and saved as new files in the folder '%s' beside this export (the recorder files are untouched; the export points at the copies)." % (len(done), len(drift_rows), os.path.basename(os.path.dirname(done[0]["file"]))))
    elif any(lk.get("drift_ppm") is not None for v in days.values() for i in v for lk in i["links"]):
        drift_rows = syncdrift.apply(days, folder, stem, warns, groups=groups_all)           # nothing planned: reports the measured drift as not corrected
    mode = opts["multicam"]
    flavor_fcpx = target == "fcpx" or (target == "resolve" and spec.get("resolve_flavor") == "fcpxml")
    g_fcpx = groups_all if (flavor_fcpx and mode in ("auto", "fcpx")) else []
    g_tracks = groups_all if (target in ("premiere", "resolve") and not flavor_fcpx and mode in ("auto", "tracks")) else []
    if groups_all and mode == "fcpx" and not flavor_fcpx:
        warns.append("Multicam clips (fcpx) only exist in the Final Cut Pro file: this file has the group sequences instead" if target in ("premiere", "resolve") else "Multicam clips are not written to this kind of file: the group is in the ALE columns and the JSON file")
        g_tracks = groups_all if target in ("premiere", "resolve") else []
    if groups_all and target in ("premiere", "resolve") and not flavor_fcpx:
        warns.append("Multicam: %d group sequence(s) were written beside the day sequence; Premiere and Resolve build the multicam clip from them" % len(groups_all))
    for g in groups_all:
        if g["no_recorder"]:
            warns.append("Group %s has no recorder: its sound follows angle %s" % (g["name"], g["angles"][0]["angle"]))
    if info.get("renamed"):
        warns.append(RENAME_WARNING)
    if info.get("drifted"):
        warns.append("Drift over a frame was corrected as separate pieces of sound (cut at quiet moments, nothing stretched, the files are untouched): %s. Delete the cuts to undo it." % ", ".join(info["drifted"][:4]))
    if skipped:
        warns.append("%d video clip(s) are not in the export because no sound is linked yet: %s" % (len(skipped), ", ".join(skipped[:6])))
    if info.get("unpaired"):
        warns.append("%d video clip(s) have no recorder sound linked and go out with their own camera audio: %s" % (len(info["unpaired"]), ", ".join(info["unpaired"][:6])))
    rates = {i["fps"] for v in days.values() for i in v}
    if len(rates) > 1:
        warns.append("Clips have different frame rates (%s): each sequence uses the most common rate of its day. Use One sequence per frame rate to keep every rate as it is." % ", ".join(sorted(("%g" % r) for r in rates)))
    for lm in ("raw (no dailies)", "raw (timecode differed)"):
        bad = [i["name"] for v in days.values() for i in v if i.get("link_mode") == lm]
        if bad:
            warns.append((("%d clips have no dailies: playing RAW." % len(bad)) if len(bad) != 1 else "1 clip has no dailies: playing RAW.") if lm == "raw (no dailies)"
                         else "%d clip%s: the dailies' timecode or length differed from the original, so the RAW is linked." % (len(bad), "" if len(bad) == 1 else "s"))
    unproven = [i["name"] for v in days.values() for i in v for lk in i["links"] if lk.get("no_evidence")]
    if unproven:
        warns.append("%d clip(s) were paired by hand with no proof of the offset (set to 0, check by ear): %s" % (len(unproven), ", ".join(unproven[:5])))
    low = [i["name"] for v in days.values() for i in v for lk in i["links"] if lk.get("confidence", 1) < 0.7 and not lk.get("no_evidence")]
    if low:
        warns.append("%d clip(s) have a sound link with confidence below 0.7: %s" % (len(low), ", ".join(low[:5])))
    drift = [i["name"] for v in days.values() for i in v for lk in i["links"] if lk.get("drift_flag") and not lk.get("piece")]
    if drift:
        warns.append("drift over 1 frame on: %s (the offset is exact at the start of the clip only)" % ", ".join(drift[:5]))
    files = []
    reel_map = {}
    if target == "fcpx":
        files.append(export._write(folder, "%s - Final Cut Pro.fcpxml" % stem, fcpxml(days, groups=g_fcpx, layout=layout)))
    elif target in ("premiere", "resolve"):
        if target == "resolve" and spec.get("resolve_flavor") == "fcpxml":
            files.append(export._write(folder, "%s - Resolve.fcpxml" % stem, fcpxml(days, groups=g_fcpx, layout=layout)))
        else:
            files.append(export._write(folder, "%s - %s.xml" % (stem, "Premiere" if target == "premiere" else "Resolve"), xmeml(days, groups=g_tracks, track_attr=bool(opts["track_attr"]), opts=opts, layout=layout)))
        warns.append("FCP7 XML carries whole frames: a sub-frame sound offset is rounded to the nearest frame (the Final Cut Pro export keeps the exact sample)")
    elif target == "edl":
        files.append(export._write(folder, "%s.edl" % stem, edl(days, reelmap=reel_map)))
        warns.append("EDL: video plus the first two channels of each sound lane as AA events, offsets rounded to frames")
    elif target == "avid":
        data, w = ale.build(export.scope_jobs(spec["scope"])[0], {"groups": ["general", "slate", "format", "user", "objects", "audio", "file", "sync", "sound", "production"], "match": "source_file",
                                                                    **({"only": {int(k): set(v) for k, v in (_only(spec["scope"]) or {}).items()}} if spec["scope"].get("kind") == "clip" else {}),
                                                                    "unsynced_to_end": bool(opts["unsynced_to_end"]), "sync_days": days, "sync_plus": sync_plus})
        files.append(export._write(folder, "%s.ale" % stem, data))
        warns += w
        if any(r["corrected"] for r in drift_rows):
            syn_tc = any(lk.get("dc_synthetic_tc") for v in days.values() for i in v for lk in i["links"] if lk.get("drift_corrected"))
            raw_no_tc = [i["file"] for v in days.values() for i in v for lk in i["links"] if not lk.get("piece") and not lk.get("drift_corrected") and lk.get("a_start_s") is None]
            grp_tail = "where the cameras are stacked on their own tracks, to line the cameras up" if sync_plus else "or the Multicam Group / Angle Offset columns to group cameras"
            msg = ("ALE is a bin metadata log (not an assembled sequence) with whole-frame Sound TC: link or import the video files and the corrected WAV copies, merge the ALE, and run Avid AutoSync by Sound TC "
                   "(each corrected WAV copy embeds matching BWF timecode%s; because each drifting camera has its own resampled WAV copy, use the companion AAF, %s)."
                   % ("; where a sound file had no timecode, a non-overlapping Sound TC starting at 01:00:00:00 was assigned per clip" if syn_tc else "", grp_tail))
            if raw_no_tc:
                msg += " Uncorrected links to untimed audio (%s) keep no source timecode because originals are never modified; their frame offset is in Sync Offset and placed in the AAF." % ", ".join(raw_no_tc[:5])
            warns.append(msg)
        try:
            import aaf2  # noqa: F401
        except ImportError:
            warns.append("AAF was not made: pyaaf2 is not installed")
        else:
            target_p = export._write(folder, "%s.aaf" % stem, b"")          # a free name in the folder; pyaaf2 then fills it (the package never deletes anything)
            try:
                aaf(days, target_p, layout=layout)
                files.append(target_p)
                warns.append("AAF: linked media written with pyaaf2; it has NOT been imported into Avid Media Composer, so treat it as untested until it is")
            except Exception as e:
                warns.append("AAF could not be written (%s); the unfinished file %s was left, remove it by hand" % (e, os.path.basename(target_p)))
    pids = sorted({i["project_id"] for v in days.values() for i in v})
    from . import nle_check
    checks = nle_check.run(target, files, days)
    for p in checks["problems"][:6]:
        warns.append("Check: " + p)
    nv, stale = {}, 0
    last = db.get_setting("nle_names_version", {}) or {}
    for pid in pids:
        v = names.names_version(pid)["version"]
        nv[str(pid)] = v
        stale += names.stale_count(pid, last.get(str(pid), 0)) if str(pid) in last else 0
    db.set_setting("nle_names_version", {**last, **nv})
    audit.log("nle_export", target=target, scope=spec["scope"], files=files, names_version=nv, multicam=len(groups_all), checks_ok=checks["ok"])
    return {"files": files, "warnings": warns, "folder": folder, "clips": sum(len(v) for v in days.values()), "days": list(days), "groups": len(groups_all), "names_version": nv,
            "names_stale": {"count": stale, "since": last}, "drift": drift_rows, "checks": {"ok": checks["ok"], "items": checks["items"], "problems": checks["problems"], "tolerance": checks["tolerance"]}, "options": opts}


def _only(scope):
    o = {}
    for c in scope.get("clips") or []:
        o.setdefault(int(c["job_id"]), []).append(c["rel"])
    return o
