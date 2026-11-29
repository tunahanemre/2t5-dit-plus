"""Per-file metadata records: technical data read from the file plus our own chain-of-custody fields.
Stored in the database (clip table) and as one JSON per media file on every complete copy drive, in a `_METADATA` folder
BESIDE the camera folders (never inside them). Missing fields stay empty; nothing is guessed; media files are never edited."""
from __future__ import annotations
import json, os, queue, threading, time, logging, concurrent.futures as cf
from . import db, meta, guard, config, soundclip, thumbs as thumbs_mod

log = logging.getLogger("dit.clipmeta")


def meta_rel(rel_dir):
    return os.path.dirname(rel_dir) + "/_METADATA/" + os.path.basename(rel_dir)


def build(job_id, read_root_dir, tele=None):
    """Probe every media file of the job (from a verified copy) and fill the clip table. Returns list of records."""
    job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    proj = db.one("SELECT * FROM project WHERE id=?", (job["project_id"],))
    day = db.one("SELECT * FROM shoot_day WHERE id=?", (job["day_id"],))
    cam = db.one("SELECT * FROM camera WHERE id=?", (job["camera_id"],)) if job.get("camera_id") else None
    card = db.one("SELECT * FROM card WHERE id=?", (job["card_id"],)) if job.get("card_id") else None
    gear_cam = db.one("SELECT * FROM gear WHERE uid=?", (cam["gear_uid"],)) if cam and cam.get("gear_uid") else None
    lenses = [g for g in db.q("SELECT g.* FROM camera_lens l JOIN gear g ON g.uid=l.gear_uid WHERE l.camera_id=?", (cam["id"],))] if cam else []
    dests = {d["role"]: d for d in db.q("SELECT * FROM job_dest WHERE job_id=?", (job_id,))}
    files = db.q("SELECT f.rel,f.size,f.src_hash,f.mtime_ns FROM job_file f WHERE f.job_id=? AND f.src_hash IS NOT NULL ORDER BY f.rel", (job_id,))
    media = [f for f in files if meta.is_media(f["rel"])]
    tdir = config.path("thumbs", str(job_id))
    mode = db.get_setting("thumb_mode", "fpl")
    cap = float(db.get_setting("thumb_cap_gb", 5)) * 1e9
    seq_skip = _sequence_middles(media)                    # frame files in the middle of a sequence folder: one clip, first and last frame decoded
    seq_holes = sequence_holes(media)                      # ...and the frame numbers are checked for holes (name-only)
    clock = {"start": time.time(), "budget": db.num_setting("decode_budget_min", 10) * 60.0, "from": next((r for r, d in dests.items()
             if d.get("root") and os.path.join(d["root"], d.get("rel_dir") or "") == read_root_dir), None)}

    def one(f):
        p = os.path.join(read_root_dir, f["rel"])
        m = meta.probe(p)
        th = []
        snd = None
        if soundclip.is_wav(f["rel"]) or soundclip.is_coded(f["rel"]):                    # a sound file gets the same record a video clip does: header facts, QC, a waveform for the thumbnail (an mp3 / m4a / aac / flac master: what ffprobe said, so it can be matched)
            try:
                snd, th = soundclip.describe(p, m, tdir, "%s/%s" % (job_id, f["rel"])) if soundclip.is_wav(f["rel"]) else soundclip.describe_coded(p, m)
            except Exception as e:
                snd = {"ok": False, "error": "sound analysis failed: %s" % e, "chips": [{"id": "corrupt", "level": "bad", "text": "Sound analysis failed: %s" % e}]}
        m["_sound"] = snd
        old = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (job_id, f["rel"]))
        prev = json.loads(old["meta_json"]) if old and old["meta_json"] else {}
        dec = None
        if snd is None:
            dec = _decode_one(f, p, m, tdir, "%s/%s" % (job_id, f["rel"]), mode, prev, _thumb_bytes() < cap, seq_skip.get(f["rel"]), clock)
            th = dec.pop("_thumbs")
            dec = dec["rec"]
            if dec is not None:
                dec = {k: v for k, v in dec.items() if k != "seq_holes"}      # a reused result must not carry an old hole report
                if f["rel"] in seq_holes:
                    dec["seq_holes"] = seq_holes[f["rel"]]
        m["_decode"] = dec
        m["_prev"] = {k: prev.get(k) for k in ("mark_in", "mark_out", "poster_override", "user", "slate_read")}      # typed fields and the slate reading survive a new probe (also over the thumbnail cap)
        if tele:
            tele.item("metadata")
            if th:
                tele.item("thumbs")
        return f, m, th
    if tele:
        tele.phase("metadata", of=len(media))
        tele.phase_state["thumbs"]["of"] = len(media)
    recs = []
    with cf.ThreadPoolExecutor(3) as ex:
        for f, m, th in ex.map(one, media):
            copy_paths = {r: os.path.join(d["root"] or "", d["rel_dir"] or "", f["rel"]) for r, d in dests.items() if d.get("root") and d["state"] == "complete"}
            lens = m.get("lens") or ("; ".join(g["name"] for g in lenses) if len(lenses) == 1 else None)
            rec = {
                "schema": "2t5-dit-clip/1", "file": f["rel"], "name": os.path.basename(f["rel"]), "size": f["size"],
                "technical": {k: m.get(k) for k in ("container", "codec", "width", "height", "fps", "fps_flag", "fps_expected", "duration", "timecode", "tc_out", "reel", "audio",
                                                   "date", "camera", "lens", "body_serial", "body_make", "body_model", "body_uuid", "note", "readable",
                                                   "profile", "pix_fmt", "bit_depth", "transfer", "primaries", "video_bps", "vfr", "sar", "dar", "make", "model", "software", "firmware",
                                                   "audio_text", "audio_tracks", "audio_channels", "audio_rate", "audio_bits", "audio_names", "asa", "fstop", "shutter_angle",
                                                   "wb_kelvin", "tint", "look", "sensor_fps", "lens_model", "focus_distance", "nd", "gps", "scene", "shot", "take", "episode",
                                                   "recorder_model", "camera_orientation", "raw_family")} | _rate(f["size"], m.get("duration")),
                "project": proj["name"], "shooting_day": "D%02d" % day["n"], "date": day["date"],
                "camera": {"label": cam["label"], "asset_uid": cam.get("gear_uid"), "asset_code": gear_cam and gear_cam.get("code"),
                           "brand": cam.get("brand"), "model": cam.get("model"), "serial": cam.get("body_serial")} if cam else None,
                "lens": lens, "operator": job.get("operator"),
                "card": {"label": job.get("card_label"), "serial": card and card.get("serial"), "volume_uuid": job.get("source_uuid"), "volume_name": job.get("source_name")},
                "roll": job.get("roll"), "checksum": {"algo": job["algo"], "value": f["src_hash"]}, "copied_at": job.get("finished") or db.now(),
                "source_path": "%s/%s" % (job.get("source_path"), f["rel"]), "copy_paths": copy_paths,
                "identity": job.get("identity"), "identity_reason": job.get("identity_reason"),
                "thumbs": [{k: x[k] for k in ("kind", "frame", "sha256", "w")} | {"file": os.path.basename(x["path"])} for x in th], "thumb_mode": mode,
            }
            if m.get("_decode") is not None:                  # first AND last picture decoded from the verified copy (a checksum cannot see a recording damaged before the copy)
                rec["decode"] = m["_decode"]
                rec["decode_ok"] = {"ok": True, "failed": False}.get(m["_decode"]["state"])     # kept for old readers; warn / pending / not_checked read as None
            rec.update({k: v for k, v in (m.get("_prev") or {}).items() if v is not None})
            if m.get("_sound") is not None:
                rec["sound"] = m["_sound"]
            recs.append(rec)
            # The probe is slow: a typed edit, the proxy state or a slate reading may have been saved since `prev` was read. The row is created here if new, its thumbnail updated,
            # and the record is merged into whatever is saved NOW inside db.update_meta's one transaction (never a blind overwrite of meta_json).
            db.run("INSERT INTO clip(job_id,rel,meta_json,thumb) VALUES(?,?,?,?) ON CONFLICT(job_id,rel) DO UPDATE SET thumb=COALESCE(excluded.thumb,thumb)",
                   (job_id, f["rel"], json.dumps(rec), next((x["path"] for x in th if x["kind"] in ("poster", "p50")), None)))
            db.update_meta(job_id, f["rel"], lambda cur, rec=rec: merge_probe(cur, rec))
    try:
        store_counts(job_id, recs)
    except Exception:
        pass
    try:                                                  # card-level sound checks (timecode overlaps between takes), then wake the sound/video matching
        iss = soundclip.tc_issues(job_id)
        for r in recs:
            if r.get("sound") and iss.get(r["file"]):
                r["sound"]["chips"] = (r["sound"].get("chips") or []) + [{"id": "tc", "level": "warn", "text": t} for t in iss[r["file"]]]
                refresh_record(job_id, r["file"], r)
        from . import avsync, camprofile
        avsync.kick()
        tech = {r["file"]: r["technical"] for r in recs}
        every = [{"rel": f["rel"], "size": f["size"], "tech": tech.get(f["rel"]) or {}} for f in db.q("SELECT rel,size FROM job_file WHERE job_id=?", (job_id,))]
        texts = {}
        for f in every:
            if f["rel"].upper().endswith("MISC/VERSION.TXT"):
                try:
                    texts[f["rel"]] = open(os.path.join(read_root_dir, f["rel"]), errors="ignore").read(8192)
                except OSError:
                    pass
        camprofile.record(job_id, every, texts)         # "Detected: GoPro HERO12 Black ..." for the card and its clips (or "unknown pattern" with the evidence saved)
    except Exception:
        pass
    return recs


PROBE_KEEPS = ("mark_in", "mark_out", "poster_override", "user", "slate_read")       # typed fields and the slate reading: what is saved now wins over what the probe read earlier


def merge_probe(cur, rec):
    """A fresh probe record laid over the clip's CURRENT saved record: every key the probe made is replaced, every key it did not make (proxy state, agent fills ...) is kept,
    and the typed fields in PROBE_KEEPS keep their current value when there is one."""
    out = {**(cur or {}), **rec}
    for k in PROBE_KEEPS:
        if (cur or {}).get(k) is not None:
            out[k] = cur[k]
    return out


def _rate(size, duration):
    """Clip bitrate and GB per recorded minute, from the file size and the duration already read: no extra I/O."""
    try:
        d = float(duration)
    except (TypeError, ValueError):
        return {}
    if d <= 0 or not size:
        return {}
    return {"bitrate_mbps": round(size * 8 / d / 1e6, 2), "gb_per_min": round(size / d * 60 / 1e9, 4)}


def _thumb_bytes():
    tot = 0
    for r, _, fs in os.walk(config.path("thumbs")):
        for f in fs:
            try: tot += os.path.getsize(os.path.join(r, f))
            except OSError: pass
    return tot


def write_to_drive(job_id, role, recs):
    """One JSON per media file under <drive>/<meta_rel>/. A record that exists is never replaced: a changed record is
    written as <name>.json.rN. Returns number written."""
    d = db.one("SELECT * FROM job_dest WHERE job_id=? AND role=?", (job_id, role))
    if not d or not d.get("root") or guard.prove(d["root"]):
        return 0
    base = meta_rel(d["rel_dir"])
    n = 0
    for rec in recs:
        rel = base + "/" + rec["file"] + ".json"
        folder = guard.safe_mkdirs(d["root"], os.path.dirname(rel))
        target = os.path.join(d["root"], rel)
        body = json.dumps({**rec, "copy_path_here": os.path.join(d["root"], d["rel_dir"], rec["file"])}, indent=1, sort_keys=True)
        k = 1
        while os.path.exists(target):
            try:
                if open(target).read() == body:
                    target = None
                    break
            except OSError:
                pass
            k += 1
            target = os.path.join(d["root"], rel + ".r%d" % k)
        if target is None:
            continue
        with open(target + ".partial", "w") as f:
            f.write(body); f.flush(); os.fsync(f.fileno())
        os.rename(target + ".partial", target)
        try: os.chmod(target, 0o444)
        except OSError: pass
        n += 1
    return n


_KEEP = ("user", "proxy", "slate_read", "slate_suggest", "slate_claim", "slate_agent")      # written by people / other workers meanwhile: a refresh of the build record never drops them


def refresh_record(job_id, rel, rec):
    """Replace the build record of a clip with a newer version of it (flags, sound chips) without losing what others wrote to the row since."""
    def fn(cur):
        keep = {k: cur[k] for k in _KEEP if k in cur}
        cur.clear(); cur.update(rec); cur.update(keep)
    try:
        db.update_meta(job_id, rel, fn)
    except KeyError:
        pass


def set_poster(job_id, rel, frame=None, mark_in=None, mark_out=None):
    """Store a poster override / in-out marks on the clip record and cut that clip's thumbnails again from the first verified copy. Never touches the card."""
    from . import thumbs as T
    c = db.one("SELECT meta_json, thumb FROM clip WHERE job_id=? AND rel=?", (job_id, rel))
    if not c:
        raise KeyError("no such clip")
    m = json.loads(c["meta_json"] or "{}")
    for k, v in (("poster_override", frame), ("mark_in", mark_in), ("mark_out", mark_out)):
        if v is None:
            m.pop(k, None)
        else:
            m[k] = int(v)
    d = db.one("SELECT root, rel_dir FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL ORDER BY role LIMIT 1", (job_id,))
    if not d or guard.prove(d["root"]):
        raise ValueError("no connected verified copy to cut the frames from")
    th = T.make(os.path.join(d["root"], d["rel_dir"], rel), config.path("thumbs", str(job_id)), "%s/%s" % (job_id, rel), m.get("technical") or {},
                db.get_setting("thumb_mode", "fpl"), m.get("mark_in"), m.get("mark_out"), m.get("poster_override"))
    m["thumbs"] = [{k: x[k] for k in ("kind", "frame", "sha256", "w")} | {"file": os.path.basename(x["path"])} for x in th]
    poster = next((x["path"] for x in th if x["kind"] in ("poster", "p50")), None)

    def fn(cur):                                      # the (slow) frame cutting is done; only these keys are written, on top of whatever the record holds now
        for k in ("poster_override", "mark_in", "mark_out"):
            if k in m:
                cur[k] = m[k]
            else:
                cur.pop(k, None)
        cur["thumbs"] = m["thumbs"]
    db.update_meta(job_id, rel, fn)
    if poster:
        db.run("UPDATE clip SET thumb=? WHERE job_id=? AND rel=?", (poster, job_id, rel))
    return {"ok": True, "thumbs": m["thumbs"]}


# ====================================================================================================================== decode check (card safety)
def _sequence_middles(media):
    """rels of frame files that sit in the middle of a sequence folder (.ari / .dpx / .exr, more than two in one folder): the first and last frame stand for the clip."""
    groups = {}
    for f in media:
        ext = os.path.splitext(f["rel"])[1].lower()
        if ext in thumbs_mod.SEQ_EXT:
            groups.setdefault((os.path.dirname(f["rel"]), ext), []).append(f["rel"])
    out = {}
    for rels in groups.values():
        if len(rels) > 2:
            rels.sort()
            for r in rels[1:-1]:
                out[r] = True
    return out


def sequence_holes(media):
    """Frames missing inside a sequence folder (.ari / .dpx / .exr): the frame counter is in the file name, so a dropped or unwritten frame shows as a hole in the numbers.
    Name-only and cheap. -> {rel of the clip's first frame: "clip A001C003: frames 120-121 missing"}. A folder whose names have no trailing number is skipped."""
    import re
    groups = {}
    for f in media:
        rel = f["rel"]
        ext = os.path.splitext(rel)[1].lower()
        if ext not in thumbs_mod.SEQ_EXT:
            continue
        m = re.search(r"(\d+)$", os.path.splitext(os.path.basename(rel))[0])
        if m:
            groups.setdefault((os.path.dirname(rel), ext), []).append((int(m.group(1)), rel))
    out = {}
    for (d, _ext), fr in groups.items():
        if len(fr) < 2:
            continue
        fr.sort()
        have = {n for n, _r in fr}
        runs, a = [], None
        for n in range(fr[0][0], fr[-1][0] + 1) if fr[-1][0] - fr[0][0] < 2_000_000 else []:
            if n not in have:
                a = n if a is None else a
                last = n
            elif a is not None:
                runs.append((a, last)); a = None
        if a is not None:
            runs.append((a, last))
        if not runs:
            continue
        n_missing = sum(b - a + 1 for a, b in runs)
        txt = ", ".join(("%d" % a) if a == b else "%d-%d" % (a, b) for a, b in runs[:3]) + (" and %d more gap%s" % (len(runs) - 3, "" if len(runs) == 4 else "s") if len(runs) > 3 else "")
        out[fr[0][1]] = "clip %s: frame%s %s missing (%d in all)" % (os.path.basename(d) or os.path.splitext(os.path.basename(fr[0][1]))[0], "" if n_missing == 1 and len(runs) == 1 else "s", txt, n_missing)
    return out


def _decode_key(f):
    return "%s:%s:%s:%s" % (f.get("src_hash"), f.get("size"), f.get("mtime_ns"), thumbs_mod.DECODE_V)


def _decode_one(f, p, m, tdir, key, mode, prev, cap_ok, seq_mid, clock):
    """Thumbnails + decode result of one media file. -> {"_thumbs": [...], "rec": decode record or None}."""
    from . import power
    ck = _decode_key(f)
    if seq_mid:
        return {"_thumbs": [], "rec": {"v": thumbs_mod.DECODE_V, "state": "seq", "why": "a frame of a sequence: its first and last frame stand for the clip", "key": ck, "at": db.now(), "from": clock.get("from")}}
    over = (time.time() - clock["start"]) > clock["budget"]
    gate_ok = power.gate(light=False)[0]
    args = (p, m, tdir, key, mode, prev.get("mark_in"), prev.get("mark_out"), prev.get("poster_override"))
    pd = prev.get("decode") or {}
    if pd.get("key") == ck and pd.get("state") in ("ok", "warn", "failed") and not over:       # the same bytes were decoded by the same decoder before (a second copy arrived, a drive came back): keep the result
        th = thumbs_mod.check(*args, save=cap_ok, inline_raw=gate_ok, verify=False)[0] if cap_ok else []
        return {"_thumbs": th, "rec": dict(pd, reused=True)}
    if over:                                                # past the per-job budget: thumbnails only now, the idle worker decodes the rest
        th = thumbs_mod.check(*args, save=cap_ok, verify=False)[0] if cap_ok else []
        rep = {"v": thumbs_mod.DECODE_V, "state": "pending", "why": "queued: the decode check continues when the Mac is idle", "family": None, "first": None, "last": None, "at": db.now()}
        if not (os.path.splitext(p)[1].lower() in thumbs_mod.SOUND_EXT):
            rep["queued"] = True
    else:
        th, rep = thumbs_mod.check(*args, save=cap_ok, inline_raw=gate_ok)
        if rep and rep["state"] == "pending" and not gate_ok:
            rep["why"] = "waiting: %s" % (power.gate(light=False)[1] or "battery")
    if rep is not None:
        rep["key"], rep["from"] = ck, clock.get("from")
    return {"_thumbs": th, "rec": rep}


def _first_msg(d):
    for k, label in (("first", "first frame"), ("last", "last frame")):
        x = (d or {}).get(k)
        if x and x.get("state") in ("failed", "warn"):
            return "%s: %s" % (label, x.get("msg") or "could not be decoded")
    return None


def clip_kind(rec):
    """video | sound | still | seq : what a clip record counts as in the decode summary."""
    if rec.get("sound") is not None:
        return "sound"
    d = rec.get("decode") or {}
    if d.get("still"):
        return "still"
    if d.get("state") == "seq":
        return "seq"
    return "video"


def clip_state(rec):
    """-> (state, text). state: ok | warn | failed | not_checked | pending. A record with no `decode` key (a job from before this check) is not_checked, never ok."""
    k = clip_kind(rec)
    if k == "sound":
        ids = {c.get("id") for c in (rec["sound"].get("chips") or [])}
        txt = next((c.get("text") for c in (rec["sound"].get("chips") or []) if c.get("id") in ("corrupt", "unfinalized", "truncated")), None)
        if "corrupt" in ids:
            return "failed", txt or "unreadable"
        if ids & {"unfinalized", "truncated"}:
            return "failed", txt
        if "stray_bytes" in ids:
            return "warn", next(c["text"] for c in rec["sound"]["chips"] if c.get("id") == "stray_bytes")
        return "ok", None
    d = rec.get("decode")
    if d is None:
        return "not_checked", "checked before the decode check existed"
    st = d.get("state")
    if d.get("seq_holes") and st in ("ok", "warn"):
        return "warn", d["seq_holes"]
    if st == "seq":
        return "ok", None
    if st in ("failed", "warn"):
        return st, _first_msg(d)
    if st == "ok":
        return "ok", None
    return st if st in ("not_checked", "pending") else "not_checked", d.get("why")


def counts_of(recs):
    c = {"ok": 0, "warn": 0, "failed": 0, "not_checked": 0, "pending": 0, "total": 0}
    snd = {"ok": 0, "truncated": 0, "unreadable": 0, "warn": 0}
    stills, seq_frames, seq_dirs, failed = 0, 0, set(), []
    waiting_battery = False
    for r in recs:
        k = clip_kind(r)
        st, txt = clip_state(r)
        if k == "sound":
            if st == "ok": snd["ok"] += 1
            elif st == "warn": snd["warn"] += 1
            else:
                ids = {x.get("id") for x in (r["sound"].get("chips") or [])}
                snd["unreadable" if "corrupt" in ids else "truncated"] += 1
                failed.append(r.get("file"))
            continue
        if k == "still":
            stills += 1
            continue
        if k == "seq":
            seq_frames += 1
            seq_dirs.add(os.path.dirname(r.get("file") or ""))
            continue
        c["total"] += 1
        c[st] += 1
        if st == "failed":
            failed.append(r.get("file"))
        if st == "pending" and "battery" in str((r.get("decode") or {}).get("why") or ""):
            waiting_battery = True
    out = dict(c, failed_rels=failed[:50], sound=snd, stills=stills, sequences={"clips": len(seq_dirs), "frames_not_decoded": seq_frames}, waiting_battery=waiting_battery)
    return out


def summary_line(c):
    n = c["total"]
    snd = c.get("sound") or {}
    sn = sum(snd.get(k, 0) for k in ("ok", "truncated", "unreadable", "warn"))
    parts = []
    if n or not sn:
        s = "Decode check: %d of %d clips OK" % (c["ok"], n)
        if c["warn"]:
            s += ", %d decoded with warnings" % c["warn"]
        s += ", %d failed, %d not checked" % (c["failed"], c["not_checked"])
        if c["pending"]:
            s += ", %d waiting" % c["pending"]
        parts.append(s)
    if sn:
        bad = []
        if snd.get("truncated"): bad.append("%d truncated" % snd["truncated"])
        if snd.get("unreadable"): bad.append("%d unreadable" % snd["unreadable"])
        if snd.get("warn"): bad.append("%d with notes" % snd["warn"])
        parts.append("Sound files: %d of %d OK%s." % (snd["ok"], sn, (", " + ", ".join(bad)) if bad else ""))
    if c.get("stills"):
        parts.append("%d stills not checked." % c["stills"])
    sq = c.get("sequences") or {}
    if sq.get("clips"):
        parts.append("Sequences: %d clips checked on first and last frame (%d frames not decoded individually)." % (sq["clips"], sq["frames_not_decoded"]))
    return " ".join(parts)


def chip_text(c):
    """The tile chip: never empty."""
    n = c["total"] + sum((c.get("sound") or {}).values())
    if c["failed"] or (c.get("sound") or {}).get("truncated") or (c.get("sound") or {}).get("unreadable"):
        return "Decode: %d failed" % (c["failed"] + (c.get("sound") or {}).get("truncated", 0) + (c.get("sound") or {}).get("unreadable", 0))
    if c["pending"]:
        return "Decode: waiting for battery" if c.get("waiting_battery") else "Decode: checking %d of %d" % (c["total"] - c["pending"] - c["not_checked"], c["total"])
    if c["not_checked"] and not c["ok"] and not c["warn"]:
        return "Decode: not checked"
    if c["not_checked"]:
        return "Decode: %d not checked" % c["not_checked"]
    return "Decode: all OK" if n else "Decode: not checked"


def _recs_of(job_id):
    out = []
    for r in db.q("SELECT rel, meta_json FROM clip WHERE job_id=? ORDER BY rel", (job_id,)):
        try:
            m = json.loads(r["meta_json"] or "{}")
        except ValueError:
            continue
        m.setdefault("file", r["rel"])
        out.append(m)
    return out


def store_counts(job_id, recs=None):
    """Write the decode counts into job.decode_json (only when they changed): the tile and the clearance validity check read this, never the clip rows."""
    c = counts_of(recs if recs is not None else _recs_of(job_id))
    c["summary"] = summary_line(c)
    c["chip"] = chip_text(c)
    new = json.dumps(c, sort_keys=True)
    cur = db.one("SELECT decode_json FROM job WHERE id=?", (job_id,))
    if cur is not None and cur["decode_json"] != new:
        db.run("UPDATE job SET decode_json=? WHERE id=?", (new, job_id))
    return c


def job_counts(job_id):
    """The stored counts (cheap), or None for a job that never had a decode check."""
    r = db.one("SELECT decode_json FROM job WHERE id=?", (job_id,))
    try:
        return json.loads(r["decode_json"]) if r and r["decode_json"] else None
    except ValueError:
        return None


def decode_summary(job_id, state=None, limit=200, offset=0):
    """GET /api/job/<id>/decode"""
    recs = _recs_of(job_id)
    c = counts_of(recs)
    rows = []
    for r in recs:
        k = clip_kind(r)
        if k in ("seq",):
            continue
        st, txt = clip_state(r)
        if state and st != state:
            continue
        d = r.get("decode") or {}
        rows.append({"rel": r.get("file"), "kind": k, "state": st, "family": d.get("family"), "first": d.get("first"), "last": d.get("last"), "why": txt if st in ("not_checked", "pending") else None,
                     "message": txt if st in ("failed", "warn") else None, "at": d.get("at")})
    rows.sort(key=lambda x: ({"failed": 0, "warn": 1, "pending": 2, "not_checked": 3, "ok": 4}.get(x["state"], 5), x["rel"] or ""))
    from . import power
    ok, why = power.gate(light=False)
    return {"job_id": job_id, "summary": summary_line(c), "chip": chip_text(c), "counts": {k: c[k] for k in ("ok", "warn", "failed", "not_checked", "pending", "total")},
            "stills": {"not_checked": c["stills"]}, "sound": c["sound"], "sequences": c["sequences"], "from": next((x.get("decode", {}).get("from") for x in recs if x.get("decode")), None),
            "power": {"waiting": not ok, "why": why}, "can_recheck_here": authored_here(job_id), "clips": rows[offset:offset + limit], "total_rows": len(rows)}


def authored_here(job_id):
    from . import node
    try:
        return node.slot() < 0 or node.slot_of(job_id) == node.slot()
    except Exception:
        return True


def decode_alerts(job_id):
    """One decode_failed alert per job for CONFIRMED failures (never a timeout), one decode_warn at info level; resolved when a recheck makes the job clean."""
    from . import notify, takes
    job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    if not job:
        return
    c = counts_of(_recs_of(job_id))
    key = takes.card_key(job)
    if c["failed_rels"]:
        names = ", ".join(os.path.basename(x) for x in c["failed_rels"][:5])
        more = len(c["failed_rels"]) - 5
        notify.alert("decode_failed", "%d clip%s did not decode: %s%s. The copies match the card byte for byte, so the damage is on the card or came in while it was read. Keep the card and try another reader before it is formatted." % (
            len(c["failed_rels"]), "" if len(c["failed_rels"]) == 1 else "s", names, (" and %d more" % more) if more > 0 else ""), card_key=key, level="bad", dedupe="decode:%s" % job_id, job_id=job_id)
    else:
        notify.resolve("decode:%s" % job_id)
    if c["warn"]:
        notify.alert("decode_warn", "%d clip%s decoded with messages from the decoder." % (c["warn"], "" if c["warn"] == 1 else "s"), card_key=key, level="info", dedupe="decodewarn:%s" % job_id, telegram=False, job_id=job_id)
    else:
        notify.resolve("decodewarn:%s" % job_id)
    try:                                                   # a signed job whose clips now fail the decode check is no longer valid (one alert), valid again resolves it
        from . import clearance
        clearance.after_settle(job_id)
    except Exception:
        log.exception("clearance validity")


def _copy_root(job_id):
    for d in db.q("SELECT root, rel_dir, role FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL ORDER BY role", (job_id,)):
        if not guard.prove(d["root"]):
            return os.path.join(d["root"], d["rel_dir"] or ""), d["role"]
    return None, None


def run_recheck(job_id, rels=None, override=False, retry_slow=True):
    """Decode again (synchronously) the clips of a job that failed, are pending or were never checked (or `rels`). Writes through db.update_meta. -> number decoded."""
    from . import power
    root, role = _copy_root(job_id)
    if root is None:
        return 0
    tdir = config.path("thumbs", str(job_id))
    mode = db.get_setting("thumb_mode", "fpl")
    n = 0
    for r in _recs_of(job_id):
        rel = r.get("file")
        if rels is not None and rel not in rels:
            continue
        if clip_kind(r) != "video" and not (rels is not None and clip_kind(r) in ("still",)):
            continue
        st, _ = clip_state(r)
        if rels is None and st in ("ok", "warn"):
            continue
        if not override and not power.gate(light=False)[0]:
            continue
        slow_before = st == "pending" and "slow" in str((r.get("decode") or {}).get("why") or "")
        tech = r.get("technical") or {}
        p = os.path.join(root, rel)
        th, rep = thumbs_mod.check(p, tech, tdir, "%s/%s" % (job_id, rel), mode, r.get("mark_in"), r.get("mark_out"), r.get("poster_override"), save=True, inline_raw=True,
                                   timeout=thumbs_mod.TIMEOUT * (2 if slow_before else 1))
        if rep is None:
            continue
        if rep["state"] == "pending" and "slow" in str(rep.get("why")) and (slow_before or not retry_slow):
            rep.update(state="not_checked", why="timed out twice (slow drive or busy Mac)")
        rep["key"], rep["from"] = (r.get("decode") or {}).get("key"), role

        def fn(cur, rep=rep, th=th):
            cur["decode"] = rep
            cur["decode_ok"] = {"ok": True, "failed": False}.get(rep["state"])
            if th:
                cur["thumbs"] = [{k: x[k] for k in ("kind", "frame", "sha256", "w")} | {"file": os.path.basename(x["path"])} for x in th]
        try:
            db.update_meta(job_id, rel, fn)
            if th:
                poster = next((x["path"] for x in th if x["kind"] in ("poster", "p50")), None)
                if poster:
                    db.run("UPDATE clip SET thumb=? WHERE job_id=? AND rel=?", (poster, job_id, rel))
        except KeyError:
            continue
        n += 1
    store_counts(job_id)
    decode_alerts(job_id)
    try:
        from . import audit
        audit.log("decode_rechecked", job=job_id, clips=n)
    except Exception:
        pass
    return n


def _busy():
    return bool(db.one("SELECT 1 x FROM job WHERE state='running' LIMIT 1"))


class DecodeWorker:
    """The idle decode worker: one thread, one job at a time. Waits while an offload runs and while the battery floor holds (the charger wakes it)."""
    def __init__(self):
        self.q, self.t, self.lock, self.wake, self.stop_ev = queue.Queue(), None, threading.Lock(), threading.Event(), threading.Event()
        self.waiting = None
        self._listener = lambda why: self.wake.set()

    def submit(self, job_id, rels=None, override=False):
        with self.lock:
            self.stop_ev.clear()
            if self.t is None or not self.t.is_alive():
                self.t = threading.Thread(target=self._loop, daemon=True, name="dit-decode")
                self.t.start()
            try:
                from . import power
                if self._listener not in power.LISTENERS:
                    power.LISTENERS.append(self._listener)
            except Exception:
                pass
        self.q.put((job_id, rels, override))

    def stop(self):
        """End the thread now (it would otherwise sleep on the empty queue)."""
        self.stop_ev.set()
        self.wake.set()
        self.q.put(None)

    def idle(self, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            if self.q.unfinished_tasks == 0:
                return True
            time.sleep(0.1)
        return False

    def _loop(self):
        from . import power
        while not self.stop_ev.is_set():
            try:
                item = self.q.get(timeout=300)           # nothing to do: sleep until work (or stop()) arrives; a 5 minute wake-up only re-checks the stop flag
            except queue.Empty:
                continue
            if item is None:                             # stop() sentinel
                self.q.task_done()
                continue
            job_id, rels, override = item
            try:
                while _busy() and not self.stop_ev.is_set():
                    time.sleep(2)
                while not override and not power.gate(light=False)[0] and not self.stop_ev.is_set():
                    self.waiting = power.gate(light=False)[1]
                    self.wake.wait(15)
                    self.wake.clear()
                self.waiting = None
                if not self.stop_ev.is_set():
                    run_recheck(job_id, rels, override)
            except Exception:
                log.exception("decode worker, job %s", job_id)
            finally:
                self.q.task_done()


WORKER = DecodeWorker()


def recheck_decode(job_id, rels=None, override_power=False):
    """Queue a decode again. -> {"queued": n, "waiting": text or None}. Only the Mac that offloaded the card may do this (its clip rows are replicas elsewhere)."""
    from . import power
    if not authored_here(job_id):
        raise PermissionError("Run this on the Mac that offloaded the card")
    todo = [r.get("file") for r in _recs_of(job_id) if (rels is None and clip_kind(r) == "video" and clip_state(r)[0] not in ("ok", "warn")) or (rels is not None and r.get("file") in rels)]
    ok, why = power.gate(light=False, override=bool(override_power))
    if todo:
        WORKER.submit(job_id, todo, bool(override_power))
    return {"queued": len(todo), "waiting": None if ok else why}


def kick_pending(job_id):
    """After the metadata step: clips that are pending (queued, battery, slow) go to the idle worker."""
    c = job_counts(job_id) or {}
    if c.get("pending"):
        WORKER.submit(job_id, None, False)
