"""A real Offload (dit/engine.py) over plain temp folders: no disk images, no volume guard. Used by test_flush_batched.py and the speed-8 benchmark.
guard.prove / dev / safe_mkdirs are replaced by folder-only versions (the guard has its own tests); everything else is the production code path."""
import os, threading
from dit import config, db, engine, guard


def patch_guard(mp):
    mp.setattr(guard, "prove", lambda root, uuid_check=True: None)
    mp.setattr(guard, "dev", lambda p: 1)

    def mk(root, rel):
        p = os.path.join(root, *[s for s in rel.split("/") if s not in ("", ".")])
        os.makedirs(p, exist_ok=True)
        return p
    mp.setattr(guard, "safe_mkdirs", mk)


def fresh_db(base):
    config.DATA = os.path.join(base, "data")
    config.ensure_dirs()
    db._path = None
    db._local = threading.local()
    db.init(os.path.join(config.DATA, "dit.db"))
    db.run("INSERT INTO job(id,project_id,day_id,state,created,algo) VALUES(1,1,1,'copying','2026-11-08','xxh64')")


def make_source(src, nfiles, size, nsub=1):
    os.makedirs(src, exist_ok=True)
    blob = os.urandom(min(size, 1 << 20)) * (size // min(size, 1 << 20) + 1)
    for i in range(nfiles):
        d = os.path.join(src, "D%02d" % (i % nsub))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "A%05d.dng" % i), "wb") as f:
            f.write(blob[:size - 8] + i.to_bytes(8, "big"))      # every file differs


def make_offload(base, src, settings=None, roles=("A",)):
    dests = {}
    for r in roles:
        root = os.path.join(base, "drive_" + r)
        os.makedirs(os.path.join(root, "P"), exist_ok=True)
        dests[r] = {"root": root, "rel_dir": "P/D01"}
    st = {"reserve_gb": 0, "source_verify": True}
    st.update(settings or {})
    eng = engine.Offload(1, src, dests, "xxh64", settings=st)
    eng.plan()
    return eng
