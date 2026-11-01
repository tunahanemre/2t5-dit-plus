"""Per-file metadata records: technical data read from the file plus our own chain-of-custody fields.
Stored in the database (clip table) and as one JSON per media file on every complete copy drive, in a `_METADATA` folder
BESIDE the camera folders (never inside them). Missing fields stay empty; nothing is guessed; media files are never edited."""
from __future__ import annotations
import json, os, concurrent.futures as cf
from . import db, meta, guard, config


def meta_rel(rel_dir):
    return os.path.dirname(rel_dir) + "/_METADATA/" + os.path.basename(rel_dir)


def build(job_id, read_root_dir):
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
    thumbs = config.path("thumbs", str(job_id))
    cap = float(db.get_setting("thumb_cap_gb", 5)) * 1e9
    def one(f):
        p = os.path.join(read_root_dir, f["rel"])
        m = meta.probe(p)
        th = None
        if _thumb_bytes() < cap:
            th = meta.thumbnail(p, thumbs, "%s/%s" % (job_id, f["rel"]))
        return f, m, th
    recs = []
    with cf.ThreadPoolExecutor(3) as ex:
        for f, m, th in ex.map(one, media):
            copy_paths = {r: os.path.join(d["root"] or "", d["rel_dir"] or "", f["rel"]) for r, d in dests.items() if d.get("root") and d["state"] == "complete"}
            lens = m.get("lens") or ("; ".join(g["name"] for g in lenses) if len(lenses) == 1 else None)
            rec = {
                "schema": "2t5-dit-clip/1", "file": f["rel"], "name": os.path.basename(f["rel"]), "size": f["size"],
                "technical": {k: m.get(k) for k in ("container", "codec", "width", "height", "fps", "fps_flag", "duration", "timecode", "tc_out", "reel", "audio",
                                                   "date", "camera", "lens", "body_serial", "note", "readable")},
                "project": proj["name"], "shooting_day": "D%02d" % day["n"], "date": day["date"],
                "camera": {"label": cam["label"], "asset_uid": cam.get("gear_uid"), "asset_code": gear_cam and gear_cam.get("code"),
                           "brand": cam.get("brand"), "model": cam.get("model"), "serial": cam.get("body_serial")} if cam else None,
                "lens": lens, "operator": job.get("operator"),
                "card": {"label": job.get("card_label"), "serial": card and card.get("serial"), "volume_uuid": job.get("source_uuid"), "volume_name": job.get("source_name")},
                "roll": job.get("roll"), "checksum": {"algo": job["algo"], "value": f["src_hash"]}, "copied_at": job.get("finished") or db.now(),
                "source_path": "%s/%s" % (job.get("source_path"), f["rel"]), "copy_paths": copy_paths,
                "identity": job.get("identity"), "identity_reason": job.get("identity_reason"),
            }
            recs.append(rec)
            db.run("INSERT INTO clip(job_id,rel,meta_json,thumb) VALUES(?,?,?,?) ON CONFLICT(job_id,rel) DO UPDATE SET meta_json=excluded.meta_json, thumb=COALESCE(excluded.thumb,thumb)",
                   (job_id, f["rel"], json.dumps(rec), th))
    return recs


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
