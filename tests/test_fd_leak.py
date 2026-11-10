"""File handles must not leak (live 2026-11-10: 256-file limit hit, every request 500). Sandbox only."""
import threading
from conftest import *  # noqa
from dit import db


def _fds():
    import os
    return len(os.listdir("/dev/fd"))


def test_request_threads_and_index_calls_do_not_leak_file_handles(w):
    """Live 2026-11-10: the server hit the 256 open-file limit (133 dit.db + 56 index.db handles) and every request answered 500. A request thread's connection is closed when the thread ends,
    and `with index._c() as c` closes its connection."""
    import threading
    from dit import diskindex
    ix = diskindex.DiskIndex()
    for i in range(10):                                             # warm up: the first calls open the fixed handles
        ix.see({"name": "W%d" % i, "mount": "/Volumes/W", "volume_uuid": "W%d" % i, "capacity": 1}, "drive"); ix.gone("/Volumes/W")
    def req():
        db.one("SELECT 1"); db.q("SELECT 1")
    for _ in range(5):
        t = threading.Thread(target=req); t.start(); t.join()
    before, nconn = _fds(), db.open_conn_count()
    for i in range(150):
        t = threading.Thread(target=req); t.start(); t.join()
        ix.see({"name": "X%d" % i, "mount": "/Volumes/X", "volume_uuid": "U%d" % i, "capacity": 1}, "drive"); ix.gone("/Volumes/X")
        ix.serve_summary(); ix.drives()
    assert _fds() - before <= 6, "file handles grew by %d over 150 requests" % (_fds() - before)
    assert db.open_conn_count() - nconn <= 2
