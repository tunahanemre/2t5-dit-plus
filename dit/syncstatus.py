"""What the sync is doing, in words a person (and the card-safety panel) can read: reasons and "explained" states for every clip that has no sound or no picture (D6, D11),
the timecode health of each camera and recorder over a day (D1, D3), the per-card status JSON and the per-roll sound report (D8), and the alerts (D7).

Everything here READS the av_sync rows and the clip records; the only writes are alerts. Sync status is ADVISORY: media safety (two verified copies) never depends on it."""
from __future__ import annotations
import html, json, logging, os
from . import avsync, db, notify, slate as slatem, names, tc as tcm

log = logging.getLogger("dit.syncstatus")

SOUND_CARD_WAIT = "waiting for the sound card: no sound card offloaded for this day"
EXPLAINED_SOUND = {"roomtone": "room tone", "wild": "wild track", "falsestart": "false start", "nogood": "marked no good"}
HIGHSPEED_RATIO = 1.01


# ------------------------------------------------------------------------------------------------------------------------------ explained / reasons
def sound_flags(m):
    """wild / roomtone / falsestart / nogood of a sound clip: what the file says (iXML flags and notes) plus what a person set on the clip."""
    f = dict((m.get("sound") or {}).get("flags") or {})
    out = {k: bool(f.get(k)) for k in EXPLAINED_SOUND}
    for k in ("wild", "roomtone", "falsestart"):
        if slatem.get_own(m, k, False):
            out[k] = True
    return out


def explained_sound(c, backups):
    """(key, text) when a sound file is not expected to match any picture, else None."""
    if c["key"] in backups:
        keep = backups[c["key"]]
        return "backup", "backup copy of %s" % os.path.basename(keep[1])
    fl = sound_flags(c["m"])
    for k in ("roomtone", "wild", "falsestart", "nogood"):
        if fl[k]:
            return k, "%s: no picture expected" % EXPLAINED_SOUND[k]
    return None


def _has_audio(m):
    return bool((m.get("technical") or {}).get("audio")) and os.path.splitext(m.get("file") or "")[1].lower() not in avsync.NO_AUDIO_DECODE


def recorder_mode(project_id, day_id, ctx=None):
    """The production's answer to "Separate sound recorder?" (expected setting `sound_recorder`, project level, a shooting day may override): 'yes', 'no' or '' (not set)."""
    k = (project_id, day_id)
    if ctx is not None and k in ctx:
        return ctx[k]
    try:
        from . import expect
        v = str(expect.effective(project_id, day_id).get("sound_recorder") or "").lower()
    except Exception:
        v = ""
    v = v if v in ("yes", "no") else ""
    if ctx is not None:
        ctx[k] = v
    return v


def _sound_card_state(c, pool, ctx=None):
    """For a picture clip with no camera audio and no recorder file in its window: 'nosound' (nobody expects a recorder), 'waiting' (a recorder is in use but no sound card of THIS day
    has been offloaded) or 'open' (the day's sound is here and no file covers this clip: an ordinary unmatched picture). A recorder is "in use" when the production says Yes, or
    when it is not set and the project already holds a sound file on any day."""
    mode = recorder_mode(c["project_id"], c.get("day_id"), ctx)
    if mode == "no":
        return "nosound"
    if mode != "yes" and not pool:
        return "nosound"
    return "open" if any(a.get("day_id") == c.get("day_id") for a in pool or ()) else "waiting"


def _near_sound(c, pool):
    return [a for a in pool if avsync._eligible(c, a) and avsync.combined(avsync.evidence(c, a)) >= avsync.CAND_MIN]


def waiting_for_sound_card(c, pool, ctx=None):
    """True when this picture clip (no camera audio, no recorder file in its window) belongs to a day for which no sound card has been offloaded yet, and a recorder is in use."""
    return pool is not None and not _has_audio(c["m"]) and not _near_sound(c, pool) and _sound_card_state(c, pool, ctx) == "waiting"


def explained_video(c, pool=None, ctx=None):
    """(key, text) when a picture clip is not expected to have recorder sound: marked MOS (by a person or read from the slate), high-speed (sensor rate differs from the playback
    rate), or no camera audio and no recorder expected (the production says No, or no sound exists in the project). A clip whose DAY has no sound card yet is NOT explained: it waits
    for the sound card (waiting_for_sound_card) and raises the day alert."""
    m, t = c["m"], c["m"].get("technical") or {}
    rd = m.get("slate_read") or {}
    if slatem.get_own(m, "mos", False) or rd.get("mos"):
        return "mos", "marked MOS (shot without sound)"
    sf, f = t.get("sensor_fps"), t.get("fps")
    try:
        if sf and f and float(sf) / float(f) > HIGHSPEED_RATIO:
            return "highspeed", "high-speed picture (sensor %s, plays %s): no sync expected" % (sf, f)
    except (TypeError, ValueError, ZeroDivisionError):
        pass
    if pool is not None and not _has_audio(m):
        if not _near_sound(c, pool) and _sound_card_state(c, pool, ctx) == "nosound":
            return "nosound", ("no sound expected (separate sound recorder: No)" if recorder_mode(c["project_id"], c.get("day_id"), ctx) == "no" else "no camera audio and no sound recorder in this project")
    return None


def video_reason(c, info):
    """One plain sentence for a picture clip that is not placed: why."""
    m, t = c["m"], c["m"].get("technical") or {}
    ext = os.path.splitext(c["rel"])[1].lower()
    if info and info.get("waiting"):
        return info["waiting"]
    best = max([x.get("score", 0) for x in (info or {}).get("cands", [])] or [0])
    if ext in avsync.NO_AUDIO_DECODE:
        return "RAW picture: its audio cannot be read here, so only timecode and slate can match it"
    if not t.get("audio") and not t.get("timecode"):
        return "no timecode and no camera audio to match on"
    if not t.get("audio"):
        return "no camera audio, so it cannot be matched by sound (timecode and slate found nothing)"
    amb = next((x["ambiguous"] for x in (info or {}).get("cands", []) if x.get("ambiguous")), None)
    if amb:
        return amb
    if best >= avsync.CAND_MIN:
        return "weak match (best %.2f, needs %.2f)" % (best, avsync.MATCH_MIN)
    return "no sound file found that fits it"


def sound_reason(c, info, any_video):
    amb = next((x["ambiguous"] for x in (info or {}).get("cands", []) if x.get("ambiguous")), None)
    if amb:
        return amb
    if info and info.get("cands"):
        return "weak match (best %.2f, needs %.2f)" % (max(x["score"] for x in info["cands"]), avsync.MATCH_MIN)
    if not any_video:
        return "waiting for the picture (no video of this shoot is here yet)"
    return "no picture found that fits it"


def annotate_unmatched(raw=None):
    """avsync.unmatched() with a reason, `explained` and `waiting` on every entry. -> {'video': [...], 'sound': [...]}"""
    clips = avsync.load_clips()
    idx = avsync.link_index()
    by = {c["key"]: c for c in clips}
    pools = {}
    for c in clips:
        pools.setdefault(c["project_id"], {"video": [], "sound": []})[c["kind"] if c["kind"] in ("video", "sound") else "video"].append(c)
    sound_pool = {p: [a for a in d["sound"] if (a["m"].get("sound") or {}).get("rate")] for p, d in pools.items()}
    backups = {p: avsync.backup_copies(sound_pool[p]) for p in sound_pool}
    out = {"video": [], "sound": []}
    ctx = {}
    for kind in ("video", "sound"):
        for r in (raw or avsync.unmatched())[kind]:
            c = by.get((r["job_id"], r["rel"]))
            if not c:
                continue
            info = idx[kind].get(c["key"]) or {}
            ex = explained_video(c, sound_pool.get(c["project_id"]), ctx) if kind == "video" else explained_sound(c, backups.get(c["project_id"], {}))
            waiting = (info.get("waiting") if kind == "video" else None)
            reason = ex[1] if ex else (video_reason(c, info) if kind == "video" else sound_reason(c, info, bool(pools.get(c["project_id"], {}).get("video"))))
            wc = kind == "video" and not ex and not waiting and waiting_for_sound_card(c, sound_pool.get(c["project_id"]), ctx)
            if wc:
                reason = SOUND_CARD_WAIT
            out[kind].append({**r, "reason": reason, "explained": ex[0] if ex else None, "waiting": waiting, **({"waiting_sound_card": True} if wc else {})})
    return out


# ------------------------------------------------------------------------------------------------------------------------------ timecode health (D1, D3)
def _tc_mode():
    return str(db.get_setting("timecode_mode", "jammed") or "jammed")


def _slope(points):
    """Least-squares slope of (t seconds, error seconds) -> seconds of error per hour."""
    n = len(points)
    if n < 2:
        return 0.0
    mt = sum(p[0] for p in points) / n
    me = sum(p[1] for p in points) / n
    den = sum((p[0] - mt) ** 2 for p in points)
    return (sum((p[0] - mt) * (p[1] - me) for p in points) / den * 3600.0) if den else 0.0


def health(day_id=None, project_id=None, job_id=None):
    """{cameras: [{camera, recorder, pairs, offset_s, slope_s_per_h, last_good, verdict, chips}], tc: ok|warn|bad|unknown, mode}. Judged only against the timecode mode the production
    chose: hour-per-roll / unjammed / none are never reported as 'jam lost'."""
    mode = _tc_mode()
    eff = avsync.effective_cached()
    # perf-08: only the clips this answer is about are read (by primary key), not every clip of the project: the pictures of the card / day that HAVE links, and the sound files they link to
    if job_id is not None:
        jobs_ok = {int(job_id)}
    elif day_id is not None or project_id is not None:
        jobs_ok = {r["id"] for r in db.q("SELECT id FROM job WHERE " + " AND ".join(x for x, v in (("day_id=?", day_id), ("project_id=?", project_id)) if v is not None), tuple(v for v in (day_id, project_id) if v is not None))}
    else:
        jobs_ok = None
    cand = [k for k, e in eff.items() if e["links"] and (jobs_ok is None or k[0] in jobs_ok)]
    need = set(cand) | {(l["ajob"], l["arel"]) for k in cand for l in eff[k]["links"]}
    clips = {c["key"]: c for c in avsync.load_clips(keys=need) if project_id is None or c["project_id"] == project_id}
    project_rate = int(db.get_setting("project_sample_rate", 48000) or 48000)
    groups = {}
    for k, e in eff.items():
        v = clips.get(k)
        if not v or v["kind"] != "video" or (day_id is not None and v["day_id"] != day_id) or (job_id is not None and v["job_id"] != job_id):
            continue
        cam = (v["m"].get("camera") or {}).get("label") or v["card"] or "camera"
        vs, fps, _d = avsync.video_tc(v)
        for lk in e["links"]:
            a = clips.get((lk["ajob"], lk["arel"]))
            if not a:
                continue
            g = groups.setdefault((cam, lk.get("recorder") or "recorder"), {"pts": [], "rates": set(), "assumed": False, "srates": set(), "fps": set(), "cam": cam, "rec": lk.get("recorder")})
            s = avsync._snd(a)
            if lk.get("tc_error_s") is not None and vs is not None:
                g["pts"].append((vs, float(lk["tc_error_s"])))
            g["fps"].add(round(float(fps), 3) if fps else None)
            if s.get("tc_fps"):
                g["rates"].add(round(float(s["tc_fps"]), 3))
            if s.get("tc_fps_source") == "assumed":
                g["assumed"] = True
            if s.get("rate"):
                g["srates"].add(int(s["rate"]))
    out, worst = [], "unknown"
    rank = {"unknown": 0, "ok": 1, "warn": 2, "bad": 3}
    for (cam, rec), g in sorted(groups.items(), key=lambda kv: str(kv[0])):
        pts = sorted(g["pts"])
        chips, verdict, level = [], "ok", "ok"
        frame = 1.0 / (max([f for f in g["fps"] if f] or [25]))
        offset = round(pts[-1][1], 3) if pts else None
        slope = round(_slope(pts), 3) if len(pts) >= 2 else 0.0
        last_good = None
        for t, e in pts:
            if abs(e) <= frame:
                last_good = tcm.seconds_to_label(t, max([f for f in g["fps"] if f] or [25]), False)[:5]
            else:
                break
        for sr in sorted(g["srates"]):                                   # a 48048 / 47952 Hz file has the same ~0.1% slope as a 24 vs 23.976 camera: its own verdict
            if sr != project_rate and 0.0005 <= abs(sr - project_rate) / project_rate <= 0.0015:
                chips.append({"id": "sample_rate_pull", "level": "warn", "text": "%s: sample rate %d, project %d (a pull-up / pull-down file)" % (rec, sr, project_rate)})
                verdict, level = "sample rate off", "warn"
        if mode in ("none", "hour-per-roll", "record-run"):
            if verdict == "ok":
                verdict, level = "not judged (production chose %s)" % mode.replace("-", " "), "unknown"
        elif pts:
            mx = max(abs(e) for _t, e in pts)
            rate_pair = [abs(float(a) - float(b)) / max(float(a), float(b)) for a in g["fps"] if a for b in g["rates"] if b]
            mism = any(0.0007 <= r <= 0.0015 for r in rate_pair)
            if len(pts) >= 3 and mism and 2.0 <= abs(slope) <= 6.0 and verdict == "ok":
                verdict, level = "rate mismatch", "warn"
                chips.append({"id": "rate_mismatch", "level": "warn", "text": "%s and %s: timecode rates differ (%s vs %s), error grows %.1f s/h" % (cam, rec, "/".join(str(x) for x in sorted(g["fps"]) if x), "/".join(str(x) for x in sorted(g["rates"])), abs(slope))})
            elif len(pts) >= 3 and abs(slope) >= 0.1 and verdict == "ok":
                verdict, level = "clock drifting", "warn"
                chips.append({"id": "clock_drift", "level": "warn", "text": "%s: clock drifting %.1f s/h against %s (now %.2f s out)" % (cam, abs(slope), rec, pts[-1][1])})
            elif mx > frame and verdict == "ok":
                verdict, level = "jam lost", "bad" if mx > 0.5 else "warn"
                chips.append({"id": "jam_lost", "level": level, "text": "%s: timecode is %.2f s out against %s%s" % (cam, mx, rec, (" since after %s" % last_good) if last_good else "")})
        if g["assumed"] and verdict == "ok":
            verdict, level = "assumed rate", "warn"
            chips.append({"id": "assumed_rate", "level": "warn", "text": "%s: the recorder did not say its timecode rate, the project rate was assumed" % rec})
        elif g["assumed"]:
            chips.append({"id": "assumed_rate", "level": "warn", "text": "%s: timecode rate assumed from the project" % rec})
        out.append({"camera": cam, "recorder": rec, "pairs": len(pts), "offset_s": offset, "slope_s_per_h": slope, "last_good": last_good, "verdict": verdict, "level": level, "chips": chips})
        if rank.get(level, 0) > rank[worst]:
            worst = level
        elif level == "ok" and rank[worst] == 0:
            worst = "ok"
    return {"cameras": out, "tc": worst, "mode": mode}


# ------------------------------------------------------------------------------------------------------------------------------ the card JSON (D8) and report
def card(job_id):
    """GET /api/sync/card: counts, chips and the first 20 items that need a person. ADVISORY: it never blocks clearing a card."""
    job_id = int(job_id)
    j = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    if not j:
        raise KeyError("no such job")
    # perf-08: this card's own clips (primary-key range), the project's SOUND files (SQL prefilter: a picture's JSON is never parsed) and one "is there any picture" probe, instead of
    # parsing every clip of the project twice per call. The link index is built from the entries that touch this card only.
    mine = avsync.load_clips(job_id=job_id)
    eff_all = avsync.effective_cached()
    idx = avsync.link_index({k: e for k, e in eff_all.items() if k[0] == job_id or any(l["ajob"] == job_id for l in e["links"]) or any(c["ajob"] == job_id for c in e["cands"])})
    sound_pool = [a for a in avsync.load_clips(j["project_id"], sound_only=True) if (a["m"].get("sound") or {}).get("rate")]
    backups = avsync.backup_copies(sound_pool)
    anyv = any(c["kind"] == "video" for c in mine) or avsync.any_clip_of_kind(j["project_id"], "video")
    ctx = {}
    video = {"clips": 0, "matched": 0, "candidates": 0, "not_placed": 0, "waiting": 0, "waiting_sound_card": 0, "explained": {"mos": 0, "highspeed": 0, "nosound": 0}}
    sound = {"files": 0, "matched": 0, "unmatched": 0, "waiting": 0, "explained": {"wild": 0, "roomtone": 0, "falsestart": 0, "nogood": 0, "backup": 0}}
    items = []
    for c in mine:
        if c["kind"] == "video":
            video["clips"] += 1
            info = idx["video"].get(c["key"]) or {"state": "unmatched", "links": [], "cands": []}
            if info["state"] == "matched":
                video["matched"] += 1
                continue
            ex = explained_video(c, sound_pool, ctx)
            if ex:
                video["explained"][ex[0]] = video["explained"].get(ex[0], 0) + 1
                continue
            if info.get("pending") or info.get("waiting"):
                video["waiting"] += 1
                continue
            if waiting_for_sound_card(c, sound_pool, ctx):
                video["waiting_sound_card"] += 1
                items.append({"job_id": c["job_id"], "rel": c["rel"], "name": c["name"], "kind": "video", "state": "waiting_sound_card", "reason": SOUND_CARD_WAIT, "explained": None})
                continue
            video["candidates" if info["state"] == "candidates" else "not_placed"] += 1
            items.append({"job_id": c["job_id"], "rel": c["rel"], "name": c["name"], "kind": "video", "state": info["state"], "reason": video_reason(c, info), "explained": None})
        elif c["kind"] == "sound" and (c["m"].get("sound") or {}).get("rate"):
            sound["files"] += 1
            info = idx["sound"].get(c["key"]) or {"state": "unmatched", "links": [], "cands": []}
            if info["state"] == "matched":
                sound["matched"] += 1
                continue
            ex = explained_sound(c, backups)
            if ex:
                sound["explained"][ex[0]] = sound["explained"].get(ex[0], 0) + 1
                continue
            if not anyv:
                sound["waiting"] += 1                                  # nothing to match against yet: the picture has not been offloaded
                continue
            sound["unmatched"] += 1
            items.append({"job_id": c["job_id"], "rel": c["rel"], "name": c["name"], "kind": "sound", "state": info["state"], "reason": sound_reason(c, info, anyv), "explained": None})
    h = health(day_id=j["day_id"], project_id=j["project_id"])
    drift = 0
    eff = avsync.effective_cached()
    for c in mine:
        e = eff.get(c["key"])
        if e and any(l.get("drift_flag") for l in e["links"]):
            drift += 1
    mc = {"groups": 0, "angles": 0, "not_placed": 0}
    try:
        from . import multicam
        mc = multicam.counts(j["project_id"], job_id=job_id)
    except Exception:
        log.exception("multicam counts")
    chips = [ch for cam in h["cameras"] for ch in cam["chips"]]
    if drift:
        chips.append({"id": "drift", "level": "warn", "text": "%d clip(s) drift more than 1 frame over the take" % drift})
    kind = "mixed" if video["clips"] and sound["files"] else ("sound" if sound["files"] else "picture")
    return {"job_id": job_id, "card": j.get("card_label") or j.get("source_name"), "kind": kind, "video": video, "sound": sound, "multicam": mc,
            "health": {"tc": h["tc"], "drift_clips": drift, "chips": chips}, "advisory": True, "items": items[:20], "items_total": len(items), "updated": db.now()}


def _tcs(s):
    return (s or {}).get("tc_label") or ""


def report(job_id=None, day_id=None):
    """The sound report per roll (a sound card = a job that holds sound files): header, track assignment table, files with their state."""
    if job_id is None and day_id is None:
        raise KeyError("job_id or day_id")
    from . import reports2
    jobs = [db.one("SELECT * FROM job WHERE id=?", (int(job_id),))] if job_id is not None else db.q("SELECT * FROM job WHERE day_id=? ORDER BY id", (int(day_id),))
    jobs = [j for j in jobs if j]
    if not jobs:
        raise KeyError("no such job or day")
    pid = jobs[0]["project_id"]
    clips = avsync.load_clips(pid)
    idx = avsync.link_index()
    sound_pool = [a for a in clips if a["kind"] == "sound" and (a["m"].get("sound") or {}).get("rate")]
    backups = avsync.backup_copies(sound_pool)
    book = names.Book(pid)
    hd = db.get_setting("report_header", {}) or {}
    ri = dict(reports2.production_info(hd))
    proj = db.one("SELECT name FROM project WHERE id=?", (pid,))
    mode = _tc_mode()
    rolls = []
    for j in jobs:
        files = [a for a in sound_pool if a["job_id"] == j["id"]]
        if not files:
            continue
        day = db.one("SELECT date FROM shoot_day WHERE id=?", (j["day_id"],))
        first = files[0]
        s0 = avsync._snd(first)
        rec = s0.get("recorder") or {}
        rows, matched, unmatched, explained = [], 0, 0, 0
        plots, heads = [], []
        for a in files:
            s = avsync._snd(a)
            info = idx["sound"].get(a["key"]) or {"state": "unmatched", "links": []}
            ex = explained_sound(a, backups)
            state = "matched" if info["state"] == "matched" else ("explained" if ex else info["state"])
            matched += state == "matched"
            explained += state == "explained"
            unmatched += state not in ("matched", "explained")
            fl = sound_flags(a["m"])
            rows.append({"name": a["name"], "rel": a["rel"], "tc_in": s.get("tc_label"), "tc_out": (a["m"].get("technical") or {}).get("tc_out"), "dur": s.get("duration"),
                         "state": state, "reason": ex[1] if ex else None, "linked": [l["other"]["name"] for l in info.get("links", [])], "flags": [EXPLAINED_SOUND[k] for k in EXPLAINED_SOUND if fl[k]],
                         "chips": [c["text"] for c in (s.get("chips") or [])], "scene": (s.get("ixml") or {}).get("scene"), "take": (s.get("ixml") or {}).get("take"),
                         "circled": bool(slatem.circled(a["m"], (s.get("ixml") or {}).get("circled"))), "note": (s.get("ixml") or {}).get("note") or ""})
            plots.append([{"ch": c["ch"], "name": c["name"], "default": c["default"], "on_in_exports": names.channel_on(book, a, c["ch"])} for c in names.channel_names(book, a)])
            rows[-1]["tracks"] = plots[-1]
            rc = s.get("recorder") or {}
            heads.append({"recorder": " ".join(str(x) for x in (rc.get("make"), rc.get("model")) if x) or "unknown", "sample_rate": s.get("rate"), "bit_depth": s.get("bits")})
        tracks = plots[0]
        plot_changes = any(json.dumps(p, sort_keys=True) != json.dumps(tracks, sort_keys=True) for p in plots[1:])        # a mixer re-plots tracks from scene to scene: then every file shows its own
        head_warn = []
        for key, label in (("recorder", "recorder"), ("sample_rate", "sample rate"), ("bit_depth", "bit depth")):
            vals = list(dict.fromkeys(str(h[key]) for h in heads if h[key] is not None))
            if len(vals) > 1:
                head_warn.append("The files of this roll do not share one %s (%s); the header shows the first file's." % (label, ", ".join(vals)))
        tcs = [r["tc_in"] for r in rows if r["tc_in"]]
        rolls.append({"job_id": j["id"], "roll": j.get("card_label") or j.get("source_name"),
                      "header": {"production": hd.get("production") or (proj or {}).get("name"), "date": (day or {}).get("date"), "mixer": ri.get("Sound Mixer") or "",
                                 "recorder": " ".join(str(x) for x in (rec.get("make"), rec.get("model")) if x) or "unknown", "serial": rec.get("serial"),
                                 "sample_rate": s0.get("rate"), "bit_depth": s0.get("bits"), "timecode_rate": s0.get("tc_fps"), "timecode_rate_source": s0.get("tc_fps_source", "unknown"), "timecode_mode": mode},
                      "tracks": tracks, "plot_changes": plot_changes, "header_warnings": head_warn, "files": rows, "matched": matched, "unmatched": unmatched, "explained": explained, "tc_range": [min(tcs), max(tcs)] if tcs else None})
    return {"rolls": rolls, "names_version": book.max_id()}


def render(rep, fmt="json"):
    """-> (bytes, content type). csv/html escape everything that came from a file or a name."""
    if fmt == "json":
        return json.dumps(rep, indent=1, default=str).encode(), "application/json"
    if fmt == "csv":
        import csv, io
        b = io.StringIO()
        w = csv.writer(b)
        for r in rep["rolls"]:
            w.writerow(_csv_row(["Roll", r["roll"], "Recorder", r["header"]["recorder"], "Date", r["header"]["date"], "Mixer", r["header"]["mixer"]]))
            for hw in r.get("header_warnings") or []:
                w.writerow(_csv_row(["Note", hw]))
            if r.get("plot_changes"):
                w.writerow(_csv_row(["Track plot changes during this roll: the tracks of each file are listed below it."]))
            else:
                w.writerow(["Track", "Name", "On in exports"])
                for t in r["tracks"]:
                    w.writerow(_csv_row([t["ch"], t["name"], "yes" if t["on_in_exports"] else "no"]))
            w.writerow(["File", "Scene", "Take", "Circled", "TC in", "TC out", "State", "Linked clips", "Flags", "Sync reason", "Note from the mixer"])
            for f in r["files"]:
                w.writerow(_csv_row([f["name"], f["scene"] or "", f["take"] or "", "yes" if f.get("circled") else "", f["tc_in"] or "", f["tc_out"] or "", f["state"], " + ".join(f["linked"]), ", ".join(f["flags"]), f["reason"] or "", f.get("note") or ""]))
                if r.get("plot_changes"):
                    w.writerow(_csv_row(["", "Tracks: " + "; ".join("%s %s%s" % (t["ch"], t["name"], "" if t["on_in_exports"] else " (off)") for t in f.get("tracks") or [])]))
            w.writerow([])
        return b.getvalue().encode("utf-8"), "text/csv"
    if fmt == "html":
        e = html.escape
        out = []                                         # the kit page (dit/doclook.py) wraps this body: logo, title, Dark/Light/Blue/System, footer
        for r in rep["rolls"]:
            hd = r["header"]
            out.append("<h2>Roll %s</h2><p>%s</p>" % (e(str(r["roll"])), e(" · ".join(str(x) for x in (hd["production"], hd["date"], "Mixer: " + str(hd["mixer"]) if hd["mixer"] else "", hd["recorder"], "%s Hz" % hd["sample_rate"], "%s fps timecode (%s)" % (hd["timecode_rate"], hd["timecode_rate_source"]), hd["timecode_mode"]) if x))))
            for hw in r.get("header_warnings") or []:
                out.append("<p><b>Note:</b> %s</p>" % e(hw))
            if r.get("plot_changes"):
                out.append("<p>The track plot changes during this roll: each file lists its own tracks.</p>")
            else:
                out.append("<table><tr><th>Track</th><th>Name</th><th>On in exports</th></tr>" + "".join("<tr><td>%d</td><td>%s</td><td>%s</td></tr>" % (t["ch"], e(t["name"]), "yes" if t["on_in_exports"] else "no") for t in r["tracks"]) + "</table>")
            out.append("<table><tr><th>File</th><th>Scene</th><th>Take</th><th>Circled</th><th>TC in</th><th>TC out</th><th>State</th><th>Linked clips</th><th>Flags</th><th>Note from the mixer</th>" + ("<th>Tracks</th>" if r.get("plot_changes") else "") + "</tr>" + "".join(
                "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>%s</tr>" % (
                    e(f["name"]), e(f["scene"] or ""), e(f["take"] or ""), "yes" if f.get("circled") else "", e(f["tc_in"] or ""), e(f["tc_out"] or ""), e(f["state"]), e(" + ".join(f["linked"])), e(", ".join(f["flags"])), e(f.get("note") or ""),
                    ("<td>%s</td>" % e("; ".join("%s %s%s" % (t["ch"], t["name"], "" if t["on_in_exports"] else " (off)") for t in f.get("tracks") or [])) if r.get("plot_changes") else ""))
                for f in r["files"]) + "</table>")
        from . import doclook, brand
        out.append(brand.footer_html())
        return doclook.page("Sound report", "".join(out), eyebrow="2T5 DIT+"), "text/html; charset=utf-8"
    raise ValueError("format must be json, csv or html")


def _csv(s):
    """Spreadsheet formula injection: a cell that starts with = + - @ (or a tab or carriage return, which some spreadsheets skip before reading a formula) is made text."""
    s = str(s if s is not None else "")
    return ("'" + s) if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def _csv_row(cells):
    """Every cell of a row goes through _csv: the recorder, mixer, scene, take and timecode all come from files on the card."""
    return [_csv(c) if isinstance(c, str) else c for c in cells]


# ------------------------------------------------------------------------------------------------------------------------------ alerts (D7)
KINDS = {
    "sync_unmatched_picture": ("%d picture clip(s) on card %s have no sound yet", "video", "not_placed"),
    "sync_unmatched_sound": ("%d sound file(s) on card %s match no picture", "sound", "unmatched"),
    "sync_waiting": ("Sync on card %s is waiting for a file on the other Mac (%d clip(s))", "video", "waiting"),
    "sync_not_placed": ("%d clip(s) of card %s are not placed in a multicam group", "multicam", "not_placed"),
}


_day_alert_at = [0.0]
_day_memo: dict = {}                      # project_id -> (db_epoch, {day_id: {job_id}}) of the last look


def raise_sound_card_alerts(force=False):
    """Housekeeping (called with the gap alerts, every 20 s; it looks at most once a minute): a shooting day whose picture clips are waiting for a sound card (a recorder is in use, no
    sound file of that day has been offloaded) raises ONE info alert "No sound card offloaded for D03 (date)" once the newest card of that day finished `gap_alert_after_min`
    minutes ago (the gap alerts' wait: an out-of-order offload is normal). It resolves by itself when a sound file of the day arrives, when the production says No recorder, or
    when the clips are explained. Drawer only, no Telegram. -> {'raised': n, 'resolved': n}"""
    import time as _t
    now = _t.time()
    out = {"raised": 0, "resolved": 0}
    if not force and now - _day_alert_at[0] < 60:
        return out
    _day_alert_at[0] = now
    from . import visible
    after = db.num_setting("gap_alert_after_min", 20) * 60
    seen, live = set(), set()
    for p in db.q("SELECT DISTINCT project_id FROM job WHERE state IN ('done','one_copy','attention') AND finished IS NOT NULL AND finished > ?", (_t.strftime("%Y-%m-%dT%H:%M:%S", _t.localtime(now - 3 * 86400)),)):
        pid = p["project_id"]
        if visible.project_settled(pid):
            continue
        seen.add(pid)
        from . import changetoken
        ep = changetoken.db_epoch()
        memo = _day_memo.get(pid)
        if memo and ep is not None and memo[0] == ep:
            days = memo[1]                                         # perf-07: nothing was committed since the last look: the answer is the same, only the clock moved
        else:
            clips = avsync.load_clips(pid)
            idx = avsync.link_index()
            pool = [a for a in clips if a["kind"] == "sound" and (a["m"].get("sound") or {}).get("rate")]
            ctx, days = {}, {}
            for c in clips:
                if c["kind"] != "video" or c.get("day_id") is None:
                    continue
                info = idx["video"].get(c["key"]) or {}
                if info.get("state") == "matched" or info.get("pending") or info.get("waiting") or explained_video(c, pool, ctx):
                    continue
                if waiting_for_sound_card(c, pool, ctx):
                    days.setdefault(c["day_id"], set()).add(c["job_id"])
            _day_memo[pid] = (ep, days)
        for day_id, jobs in days.items():
            r = db.one("SELECT MAX(finished) f FROM job WHERE id IN (%s) AND finished IS NOT NULL" % ",".join("?" * len(jobs)), tuple(jobs))
            try:
                t_fin = _t.mktime(_t.strptime((r["f"] or "")[:19], "%Y-%m-%dT%H:%M:%S"))
            except (ValueError, TypeError):
                continue
            dd = "sync:day:%s:sound_card" % day_id
            live.add(dd)                                           # the day still waits for a sound card: an alert that is already up stays up (a late card of the day must not resolve and re-raise it)
            if now - t_fin < after:
                continue
            d = db.one("SELECT n, date FROM shoot_day WHERE id=?", (day_id,)) or {}
            text = "No sound card offloaded for D%02d (%s): %d picture card(s) wait for it" % (d.get("n") or 0, d.get("date") or "?", len(jobs))
            if notify.alert("sync_sound_card", text, card_key="D%02d" % (d.get("n") or 0), level="info", dedupe=dd, project_id=pid, telegram=False):
                out["raised"] += 1
    for a in db.q("SELECT dedupe, project_id FROM alert WHERE kind='sync_sound_card' AND active=1"):
        if a["project_id"] in seen and a["dedupe"] not in live:
            notify.resolve(a["dedupe"])
            out["resolved"] += 1
    return out


def run_alerts(project_id=None):
    """Raise (once, deduped) and resolve the sync alerts of every job with clips. Drawer only: no Telegram, level info, carries the card label and no job id (so a card tile
    never grows). Resolved when the count reaches zero. Returns {'raised': n, 'resolved': n}."""
    raised = resolved = 0
    q = "SELECT DISTINCT j.id, j.project_id FROM job j JOIN clip c ON c.job_id=j.id" + (" WHERE j.project_id=?" if project_id else "")
    has_sound = {}
    for r in db.q(q, (project_id,) if project_id else ()):
        try:
            st = card(r["id"])
        except Exception:
            log.exception("sync card for alerts")
            continue
        if r["project_id"] not in has_sound:                  # a project shot without a sound recorder has nothing to wait for: its pictures are never "unmatched"
            has_sound[r["project_id"]] = avsync.any_clip_of_kind(r["project_id"], "sound")
        label = st["card"] or "job %d" % r["id"]
        j = db.one("SELECT project_id FROM job WHERE id=?", (r["id"],))
        counts = {"sync_unmatched_picture": (st["video"]["not_placed"] + st["video"]["candidates"]) if has_sound[r["project_id"]] else 0, "sync_unmatched_sound": st["sound"]["unmatched"], "sync_waiting": st["video"]["waiting"],
                  "sync_not_placed": st["multicam"].get("not_placed", 0)}
        for kind, n in counts.items():
            dk = "sync:%s:%s" % (r["id"], kind)
            if n > 0:
                fmt = KINDS[kind][0]
                text = fmt % ((n, label) if kind != "sync_waiting" else (label, n))
                if notify.alert(kind, text, card_key=label, level="info", dedupe=dk, project_id=j["project_id"] if j else None, telegram=False):
                    raised += 1
            elif db.one("SELECT 1 FROM alert WHERE dedupe=? AND active=1", (dk,)):
                notify.resolve(dk)
                resolved += 1
        hk = "sync:%s:sync_tc_jam" % r["id"]
        bad = [ch for ch in st["health"]["chips"] if ch["id"] in ("jam_lost", "clock_drift", "rate_mismatch")]
        if bad:
            if notify.alert("sync_tc_jam", bad[0]["text"], card_key=label, level="info", dedupe=hk, project_id=j["project_id"] if j else None, telegram=False):
                raised += 1
        elif db.one("SELECT 1 FROM alert WHERE dedupe=? AND active=1", (hk,)):
            notify.resolve(hk)
            resolved += 1
        dk = "sync:%s:sync_drift" % r["id"]
        if st["health"]["drift_clips"] > 0:
            if notify.alert("sync_drift", "%d clip(s) of card %s drift more than 1 frame over the take" % (st["health"]["drift_clips"], label), card_key=label, level="info", dedupe=dk,
                            project_id=j["project_id"] if j else None, telegram=False):
                raised += 1
        elif db.one("SELECT 1 FROM alert WHERE dedupe=? AND active=1", (dk,)):
            notify.resolve(dk)
            resolved += 1
    return {"raised": raised, "resolved": resolved}
