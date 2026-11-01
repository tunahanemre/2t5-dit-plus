"""Re-index (stage -> snapshot -> diff -> swap), after Assets' reindex.py. A plain folder stands in for a drive; nothing outside the test folder is touched."""
import gzip, json, os, sqlite3, time
import pytest
from dit import config, diskindex


def mk(root, files):
    for rel, (data, mt) in files.items():
        p = os.path.join(root, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(data); os.utime(p, (mt, mt))


@pytest.fixture
def ix(tmp_path):
    config.DATA = str(tmp_path / "data")
    os.makedirs(config.DATA + "/index")
    drive = tmp_path / "drive"; drive.mkdir()
    d = diskindex.DiskIndex(str(tmp_path / "data" / "index" / "index.db"))
    key = d.see({"name": "DRV", "mount": str(drive), "hw_serial": "S1", "volume_uuid": "U-1", "capacity": 10 ** 9}, "drive")
    return d, key, str(drive)


def run(d, key):
    assert d.reindex(key, wait=True)["ok"]


def last(d, key):
    return d.snapshots(key)[0]


def test_first_index_then_diff_with_added_removed_changed_moved_renamed_and_a_saved_snapshot(ix):
    d, key, drive = ix
    mk(drive, {"A/one.mov": (b"1" * 1000, 1000), "A/two.mov": (b"2" * 2000, 2000), "A/three.mov": (b"3" * 3000, 3000), "B/four.mov": (b"4" * 4000, 4000), "B/five.mov": (b"5" * 5000, 5000)})
    run(d, key)
    s1 = last(d, key)
    assert s1["state"] == "done" and s1["files"] == 5 and s1["added"] == 5 and not s1["snap_path"]            # nothing to save on the first index
    assert [r["path"] for r in d.search("two")] == ["A/two.mov"]
    # changes: add, remove, change, move (same name + size, other folder), rename (same size + date, other name)
    os.rename(drive + "/B/four.mov", drive + "/A/four.mov")
    os.rename(drive + "/B/five.mov", drive + "/B/fifth.mov")
    os.remove(drive + "/A/one.mov")
    mk(drive, {"A/new.mov": (b"n" * 777, 7777), "A/two.mov": (b"2" * 2500, 2500)})
    run(d, key)
    s2 = last(d, key)
    assert (s2["added"], s2["removed"], s2["changed"], s2["moved"], s2["renamed"]) == (1, 1, 1, 1, 1), s2
    assert s2["files"] == 5 and s2["complete"] == 1
    # the OLD index was saved first, as a compressed snapshot, with the change list beside it
    snap = os.path.join(d.hist_dir, s2["snap_path"]); ch = os.path.join(d.hist_dir, s2["changes_path"])
    assert os.path.isfile(snap) and os.path.isfile(ch)
    old = [l.split("\t")[0] for l in gzip.open(snap, "rt")]
    assert sorted(old) == sorted(["A/one.mov", "A/two.mov", "A/three.mov", "B/four.mov", "B/five.mov"])
    kinds = {l.split("\t")[0] for l in gzip.open(ch, "rt")}
    assert kinds == {"a", "r", "c", "m", "n"}
    # the live index equals the folder; search follows the swap (removed gone, new and renamed found)
    assert not d.search("one") and [r["path"] for r in d.search("new")] == ["A/new.mov"] and [r["path"] for r in d.search("fifth")] == ["B/fifth.mov"] and [r["path"] for r in d.search("four")] == ["A/four.mov"]
    assert d.browse(key, "A")["files"][0]["name"] in ("four.mov", "new.mov", "three.mov", "two.mov")
    # a second run with nothing changed: zero everything, still a complete snapshot row
    run(d, key)
    s3 = last(d, key)
    assert (s3["added"], s3["removed"], s3["changed"], s3["moved"], s3["renamed"]) == (0, 0, 0, 0, 0)


def test_a_scan_that_cannot_read_the_drive_keeps_the_old_index_and_never_reaches_the_swap(ix):
    d, key, drive = ix
    mk(drive, {"keep.mov": (b"k" * 10, 10)})
    run(d, key)
    before = d.drives()[0]["files"]
    bad = []
    for i in range(60):                              # 60 unreadable folders: more than the 50 errors a scan may tolerate
        mk(drive, {"bad%02d/f.mov" % i: (b"b", 20 + i)}); os.chmod(os.path.join(drive, "bad%02d" % i), 0)
        bad.append(os.path.join(drive, "bad%02d" % i))
    try:
        run(d, key)
    finally:
        for b in bad: os.chmod(b, 0o755)
    s = last(d, key)
    assert s["complete"] == 0 and s["state"] == "kept old index" and d.drives()[0]["files"] == before
    assert [r["path"] for r in d.search("keep")] == ["keep.mov"]
    assert sqlite3.connect(d.path).execute("SELECT COUNT(*) FROM ix_swap_pending").fetchone()[0] == 0


def test_a_chunked_swap_that_died_is_put_back_from_its_snapshot(ix, monkeypatch):
    d, key, drive = ix
    mk(drive, {"a/%d.mov" % i: (b"z" * (i + 1), 100 + i) for i in range(30)})
    run(d, key)
    q = lambda sql: sorted(x[0] for x in sqlite3.connect(d.path).execute(sql))
    good = q("SELECT path FROM ix_cur")
    assert len(good) == 30
    monkeypatch.setattr(diskindex, "ATOMIC_MAX_ROWS", 0)               # force the chunked path (marker + commits per chunk)
    for i in range(30, 40): mk(drive, {"a/%d.mov" % i: (b"q" * (i + 1), 500 + i)})
    os.remove(drive + "/a/0.mov"); mk(drive, {"a/1.mov": (b"z" * 99, 999)})

    class Boom(sqlite3.Connection):
        def execute(self, sql, *a):
            if sql.startswith("UPDATE ix_cur SET size"): raise RuntimeError("power cut")
            return super().execute(sql, *a)
    orig_c = d._c
    def bad_c():
        c = sqlite3.connect(d.path, timeout=30, factory=Boom); c.row_factory = sqlite3.Row; c.execute("PRAGMA journal_mode=WAL"); return c
    d._c = bad_c
    run(d, key)                                                        # the scan is fine, the swap dies half way
    d._c = orig_c
    assert q("SELECT drive_key FROM ix_swap_pending") == [key]
    half = q("SELECT path FROM ix_cur")
    assert half != good and "a/39.mov" in half and "a/0.mov" not in half          # half applied: new files in, removed one out, change not applied
    DiskIndex = diskindex.DiskIndex(d.path)                            # the next start: the saved snapshot is put back
    assert q("SELECT drive_key FROM ix_swap_pending") == []
    assert q("SELECT path FROM ix_cur WHERE drive_key='%s'" % key) == good
