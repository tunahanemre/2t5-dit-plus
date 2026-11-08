"""speed-8: batched drive flush (copy_flush=batched, the default) versus the old per-file F_FULLFSYNC (copy_flush=per_file).
The tests record the ORDER of flush / read-back / rename / journal calls on a real Offload over temp folders, and simulate power loss by failing a flush or by
starting a second Offload (a resumed job) on what the first left behind. The rule they prove: a file is read back, renamed or journaled 'verified' only after
its data (and then its rename) is durable; an unflushed file is never treated as verified."""
import errno, os
import pytest
from flush_harness import patch_guard, fresh_db, make_source, make_offload
from dit import db, engine, flush


@pytest.fixture
def env(tmp_path, monkeypatch):
    patch_guard(monkeypatch)
    fresh_db(str(tmp_path))
    return tmp_path


class Rec:
    """Records the order of the calls that matter, on one Offload."""
    def __init__(self, eng, mp):
        self.ev = []
        fl = eng.flusher
        real_full, real_fsync = fl._full, fl._fsync
        fl._full = lambda fd: (self.ev.append("full"), real_full(fd))[1]
        fl._fsync = lambda fd: (self.ev.append("fsync"), real_fsync(fd))[1]
        real_fp = flush._fsync_path
        def fp(path, flag=os.O_RDONLY):
            self.ev.append(("fsync_dir" if os.path.isdir(path) else "fsync_path", path))
            return real_fp(path, flag)
        mp.setattr(flush, "_fsync_path", fp)
        real_hash = engine.hash_file
        def hf(path, *a, **k):
            self.ev.append(("readback", path))
            return real_hash(path, *a, **k)
        mp.setattr(engine, "hash_file", hf)
        real_rename = os.rename
        def rn(a, b, *x, **k):
            if a.endswith(".partial"):
                self.ev.append(("rename", b))
            return real_rename(a, b, *x, **k)
        mp.setattr(os, "rename", rn)
        real_fin = engine.Offload._finish_file
        def fin(s, role, rel, final, digest):
            self.ev.append(("verified", rel))
            return real_fin(s, role, rel, final, digest)
        mp.setattr(engine.Offload, "_finish_file", fin)

    def idx(self, pred):
        return [i for i, e in enumerate(self.ev) if pred(e)]


def states(role="A"):
    return {r["rel"]: r["state"] for r in db.q("SELECT rel,state FROM job_file_dest WHERE job_id=1 AND role=?", (role,))}


def src_of(tmp, n=6, size=300_000):
    src = str(tmp / "card")
    make_source(src, n, size, nsub=2)
    return src


def tree(root):
    out = {}
    for dp, _, fs in os.walk(root):
        for f in fs:
            out[os.path.relpath(os.path.join(dp, f), root)] = open(os.path.join(dp, f), "rb").read()
    return out


def test_default_is_batched(env):
    eng = make_offload(str(env), src_of(env))
    assert eng.flusher.mode == "batched"
    assert make_offload(str(env), src_of(env), {"copy_flush": "per_file"}).flusher.mode == "per_file"
    assert flush.Flusher("nonsense").mode == "batched"


def test_batched_order_data_flush_before_every_readback_rename_flush_before_every_verified(env, monkeypatch):
    eng = make_offload(str(env), src_of(env))
    rec = Rec(eng, monkeypatch)
    eng.copy_all()
    n_fsync, n_full_copy = rec.ev.count("fsync"), rec.ev.count("full")
    assert n_fsync == 6 and n_full_copy == 0            # copying: a plain fsync per file, no drive flush yet (below the batch size)
    assert set(states().values()) == {"written"}
    eng.verify_all()
    last_fsync = max(rec.idx(lambda e: e == "fsync"))
    first_full = min(rec.idx(lambda e: e == "full"))
    reads = rec.idx(lambda e: isinstance(e, tuple) and e[0] == "readback")
    renames = rec.idx(lambda e: isinstance(e, tuple) and e[0] == "rename")
    vers = rec.idx(lambda e: isinstance(e, tuple) and e[0] == "verified")
    assert len(reads) == len(renames) == len(vers) == 6
    assert last_fsync < first_full < min(reads)           # 1. the drive flush comes after every file's data fsync and before the first read-back
    last_rename = max(renames)
    dir_syncs = rec.idx(lambda e: isinstance(e, tuple) and e[0] == "fsync_dir")
    fulls_after = [i for i in rec.idx(lambda e: e == "full") if i > last_rename]
    assert dir_syncs and min(dir_syncs) > last_rename      # 2. the renames are made durable (directories, then one drive flush) ...
    assert fulls_after and min(fulls_after) > max(dir_syncs)
    assert min(vers) > min(fulls_after)                    #    ... before any file is journaled 'verified'
    assert rec.ev.count("full") == 2                       # one flush before the read-back, one after the renames (per_file would do 6)
    assert set(states().values()) == {"verified"}
    assert tree(str(env / "drive_A" / "P" / "D01")) == tree(str(env / "card"))


def test_per_file_fallback_flushes_every_file_and_has_no_deferral(env, monkeypatch):
    eng = make_offload(str(env), src_of(env), {"copy_flush": "per_file"})
    rec = Rec(eng, monkeypatch)
    eng.copy_all()
    assert rec.ev.count("full") == 6                    # the old behaviour: a drive flush after every file
    eng.verify_all()
    assert rec.ev.count("full") == 6 and not rec.idx(lambda e: isinstance(e, tuple) and e[0] in ("fsync_dir", "fsync_path"))
    assert set(states().values()) == {"verified"}


def test_batch_size_triggers_a_flush_while_copying(env, monkeypatch):
    eng = make_offload(str(env), src_of(env, 6, 300_000))
    eng.flusher.batch_bytes = 700_000                    # every third file
    rec = Rec(eng, monkeypatch)
    eng.copy_all()
    assert rec.ev.count("full") == 2
    eng.verify_all()
    assert set(states().values()) == {"verified"}


def test_a_volume_that_refuses_the_batched_flush_falls_back_to_per_file(env, monkeypatch):
    eng = make_offload(str(env), src_of(env))
    eng.flusher.batch_bytes = 1
    calls = []
    def refuse(fd):
        calls.append(fd)
        raise OSError(errno.ENOTSUP, "not supported")
    eng.flusher._full = refuse
    eng.copy_all()
    assert "A" in eng.flusher.demoted                    # demoted on the first batched flush; the rest of the files went per-file (plain fsync is the best that volume does)
    eng.verify_all()
    assert set(states().values()) == {"verified"}
    assert tree(str(env / "drive_A" / "P" / "D01")) == tree(str(env / "card"))


def test_power_loss_after_copy_resume_flushes_before_the_readback_and_never_trusts_written(env, monkeypatch):
    src = src_of(env)
    eng1 = make_offload(str(env), src)
    eng1.copy_all()                                      # ... power is lost here: files fsynced, no drive flush, journal says 'written'
    assert set(states().values()) == {"written"}
    eng2 = make_offload(str(env), src)                   # the resumed job: a new process, an empty Flusher
    rec = Rec(eng2, monkeypatch)
    eng2.verify_all()
    partials = [e[1] for e in rec.ev if isinstance(e, tuple) and e[0] == "fsync_path"]
    reads = rec.idx(lambda e: isinstance(e, tuple) and e[0] == "readback")
    assert len(partials) == 6 and all(p.endswith(".partial") for p in partials)
    first_full = min(rec.idx(lambda e: e == "full"))
    assert max(rec.idx(lambda e: isinstance(e, tuple) and e[0] == "fsync_path")) < first_full < min(reads)
    assert set(states().values()) == {"verified"}


def test_a_failed_flush_before_the_readback_verifies_nothing_and_renames_nothing(env, monkeypatch):
    src = src_of(env)
    eng = make_offload(str(env), src)
    eng.copy_all()
    def boom(path):
        raise OSError(errno.EIO, "Input/output error")
    monkeypatch.setattr(flush, "_full_path", boom)
    eng.flusher._full = lambda fd: (_ for _ in ()).throw(OSError(errno.EIO, "Input/output error"))
    rec = Rec(eng, monkeypatch)
    rec.ev.clear()
    eng.verify_all()
    assert "A" in eng.dead
    assert not rec.idx(lambda e: isinstance(e, tuple) and e[0] in ("readback", "rename", "verified"))
    assert set(states().values()) == {"written"}         # still unverified: a resume reads them back again
    final_names = [f for _, _, fs in os.walk(str(env / "drive_A")) for f in fs if not f.endswith(".partial")]
    assert final_names == []


def test_power_loss_between_rename_and_the_rename_flush_leaves_files_written_not_verified(env, monkeypatch):
    src = src_of(env)
    eng = make_offload(str(env), src)
    eng.copy_all()
    real = flush._fsync_path
    def bad_dir(path, flag=os.O_RDONLY):
        if os.path.isdir(path):
            raise OSError(errno.EIO, "Input/output error")
        return real(path, flag)
    monkeypatch.setattr(flush, "_fsync_path", bad_dir)
    eng.verify_all()                                     # renamed, but the rename could not be made durable
    assert "A" in eng.dead and set(states().values()) == {"written"}
    monkeypatch.setattr(flush, "_fsync_path", real)      # resume on the same folders
    eng2 = make_offload(str(env), src)
    eng2.verify_all()                                    # finds the final names, re-reads them, flushes, THEN journals
    assert set(states().values()) == {"verified"}
    assert tree(str(env / "drive_A" / "P" / "D01")) == tree(str(env / "card"))


def test_commit_in_groups_of_commit_files(env, monkeypatch):
    monkeypatch.setattr(flush, "COMMIT_FILES", 4)
    eng = make_offload(str(env), src_of(env, 10, 50_000))
    rec = Rec(eng, monkeypatch)
    eng.copy_all(); eng.verify_all()
    vers = rec.idx(lambda e: isinstance(e, tuple) and e[0] == "verified")
    fulls = rec.idx(lambda e: e == "full")
    assert len(vers) == 10 and len([i for i in fulls if i > min(rec.idx(lambda e: isinstance(e, tuple) and e[0] == "rename"))]) == 3     # 4 + 4 + 2
    assert set(states().values()) == {"verified"}


def test_two_destinations(env, monkeypatch):
    src = src_of(env)
    eng = make_offload(str(env), src, roles=("A", "B"))
    eng.copy_all(); eng.verify_all()
    assert set(states("A").values()) == set(states("B").values()) == {"verified"}
    assert tree(str(env / "drive_A" / "P" / "D01")) == tree(str(env / "drive_B" / "P" / "D01")) == tree(str(env / "card"))
