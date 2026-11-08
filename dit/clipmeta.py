"""Per-file metadata records: technical data read from the file plus our own chain-of-custody fields.
Stored in the database (clip table) and as one JSON per media file on every complete copy drive, in a `_METADATA` folder
BESIDE the camera folders (never inside them). Missing fields stay empty; nothing is guessed; media files are never edited."""
from __future__ import annotations
import json, os, concurrent.futures as cf
from . import db, meta, guard, config, soundclip, thumbs as thumbs_mod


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
    def one(f):
        p = os.path.join(read_root_dir, f["rel"])
        m = meta.probe(p)
        th = []
        snd = None
        if soundclip.is_wav(f["rel"]):                    # a sound file gets the same record a video clip does: header facts, QC, a waveform for the thumbnail
            try:
                snd, th = soundclip.describe(p, m, tdir, "%s/%s" % (job_id, f["rel"]))
            except Exception as e:
                snd = {"ok": False, "error": "sound analysis failed: %s" % e, "chips": [{"id": "corrupt", "level": "bad", "text": "Sound analysis failed: %s" % e}]}
        m["_sound"] = snd
        old = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (job_id, f["rel"]))
        prev = json.loads(old["meta_json"]) if old and old["meta_json"] else {}
        if snd is None and _thumb_bytes() < cap:
            th = thumbs_mod.make(p, tdir, "%s/%s" % (job_id, f["rel"]), m, mode, prev.get("mark_in"), prev.get("mark_out"), prev.get("poster_override"))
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
                                                   "date", "camera", "lens", "body_serial", "note", "readable",
                                                   "profile", "pix_fmt", "bit_depth", "transfer", "primaries", "video_bps", "vfr", "make", "model", "software", "firmware",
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
                "decode_ok": (bool(th) if (m.get("readable") and m.get("width")) else None),     # frame 1 decoded from the verified copy (a checksum cannot see a corrupt recording)
            }
            rec.update({k: v for k, v in (m.get("_prev") or {}).items() if v is not None})
            if m.get("_sound") is not None:
                rec["sound"] = m["_sound"]
            recs.append(rec)
            # The probe is slow: a typed edit, the proxy state or a slate reading may have been saved since `prev` was read. The row is created here if new, its thumbnail updated,
            # and the record is merged into whatever is saved NOW inside db.update_meta's one transaction (never a blind overwrite of meta_json).
            db.run("INSERT INTO clip(job_id,rel,meta_json,thumb) VALUES(?,?,?,?) ON CONFLICT(job_id,rel) DO UPDATE SET thumb=COALESCE(excluded.thumb,thumb)",
                   (job_id, f["rel"], json.dumps(rec), next((x["path"] for x in th if x["kind"] in ("poster", "p50")), None)))
            db.update_meta(job_id, f["rel"], lambda cur, rec=rec: merge_probe(cur, rec))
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
