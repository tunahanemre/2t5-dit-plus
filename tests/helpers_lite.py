"""Light fixture for the data-layer tests: a database plus seeded rows, no disk images, no watcher thread."""
import json, os, shutil, tempfile, threading
import pytest
from helpers import SANDBOX
from dit import config, db, role, node


@pytest.fixture
def lite():
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="l-", dir=SANDBOX)
    config.DATA = os.path.join(root, "data")
    config.STATE_DIR = os.path.join(root, "state")
    role.reset_cache(); node.reset_cache(); role.seed("primary")
    config.ensure_dirs()
    db._path = None; db._local = threading.local()
    db.init(os.path.join(config.DATA, "dit.db"))
    from dit import gaps
    gaps.reset()         # a fresh database starts at project 1 again: the last test's cached gap report must not answer for it
    class L: pass
    l = L(); l.root = root
    yield l
    shutil.rmtree(root, ignore_errors=True)


def jpeg(path, colour=(80, 120, 200), size=(440, 248)):
    from PIL import Image
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGB", size, colour).save(path, "JPEG")
    return path


def seed(l, clips, pname="2026-11-TEST-R4", cam="Cam A", day_date="2026-11-07", roles=("A", "B"), extra_files=(), job_state="done", copies=None):
    """clips: list of dicts {rel, size, tech{...}, user{...}, meta{...extra...}}. extra_files: [(rel, size)] non-media files of the same job.
    copies: {rel: number of verified copies} (default every complete role)."""
    pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", (pname, "T", db.now()))
    did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, day_date))
    cid = db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (pid, cam, "Sony", "FX6"))
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,source_name,card_label,camera_id,roll,algo,total_files,total_bytes,source_verified,source_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, did, job_state, db.now(), "CARD_A001", "A001", cid, "A001", "xxh64", len(clips) + len(extra_files), sum(c["size"] for c in clips) + sum(s for _, s in extra_files), 1, "/Volumes/CARD_A001"))
    for r in roles:
        os.makedirs(os.path.join(l.root, "vol" + r), exist_ok=True)
        db.run("INSERT INTO job_dest(job_id,role,root,state,rel_dir,verified_files) VALUES(?,?,?,?,?,?)", (jid, r, os.path.join(l.root, "vol" + r), "complete", "P/D01/A001", len(clips)))
    allf = [(c["rel"], c["size"]) for c in clips] + list(extra_files)
    for rel, size in allf:
        db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state,mtime_ns) VALUES(?,?,?,?,?,?)", (jid, rel, size, "h" + str(abs(hash(rel)) % 10**8), "done", 1000))
        n = (copies or {}).get(rel, len(roles))
        for i, r in enumerate(roles):
            db.run("INSERT INTO job_file_dest(job_id,rel,role,state,hash) VALUES(?,?,?,?,?)", (jid, rel, r, "verified" if i < n else "failed", "h"))
    for i, c in enumerate(clips):
        tdir = os.path.join(l.root, "thumbs", str(jid))
        th = []
        for kind, fr in (("first", 0), ("poster", 12), ("last", 24)):
            fn = "%s_%s.jpg" % (i, kind); jpeg(os.path.join(tdir, fn), (30 * i % 255, 90, 160))
            th.append({"kind": kind, "frame": fr, "sha256": "x", "w": 440, "file": fn})
        m = {"schema": "2t5-dit-clip/1", "file": c["rel"], "size": c["size"], "technical": c.get("tech") or {}, "camera": {"label": cam}, "thumbs": th, "thumb_mode": "fpl",
             "checksum": {"algo": "xxh64", "value": "h"}, "source_path": "/Volumes/CARD_A001/" + c["rel"], "copy_paths": {}, **(c.get("meta") or {})}
        if c.get("user"): m["user"] = c["user"]
        db.run("INSERT INTO clip(job_id,rel,meta_json,thumb) VALUES(?,?,?,?)", (jid, c["rel"], json.dumps(m), os.path.join(tdir, "%s_poster.jpg" % i)))
    l.pid, l.did, l.jid, l.cid = pid, did, jid, cid
    return jid


def tech(dur=4.0, fps=25, w=1920, h=1080, codec="h264", tc="10:00:00:00", **kw):
    return {"duration": dur, "fps": fps, "width": w, "height": h, "codec": codec, "timecode": tc, "readable": True, "audio": "pcm_s16le 1 ch", **kw}
