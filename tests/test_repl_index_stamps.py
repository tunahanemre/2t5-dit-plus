"""BC-5: the primary-to-standby index copy carries the remove / restore stamps of a drive, and the larger (newer) side wins."""
import os, sqlite3
from dit import config, diskindex, repl
from test_index_remove import see, ix  # noqa: F401  (fixtures)


def _stamps(path, key):
    c = sqlite3.connect(path)
    try:
        return c.execute("SELECT removed_at, restored_at FROM ix_drive WHERE key=?", (key,)).fetchone()
    finally:
        c.close()


def test_a_remove_changes_the_index_fingerprint_and_reaches_the_standby(w, tmp_path, monkeypatch):
    pa = str(tmp_path / "primary" / "index.db"); pb = str(tmp_path / "standby" / "index.db")
    a, b = diskindex.DiskIndex(pa), diskindex.DiskIndex(pb)
    key, m = see(a, tmp_path, "CARD-R", "card")
    key_b, _ = see(b, tmp_path, "CARD-R", "card", mount=m)
    assert key == key_b
    monkeypatch.setattr(config, "path", lambda *x: pa if x == ("index", "index.db") else os.path.join(str(tmp_path), *x))
    before = repl.index_sig()
    a.forget([key])
    after = repl.index_sig()
    assert before != after                                          # the standby notices a remove although no snapshot or drive count changed
    dr = {"removed_at": _stamps(pa, key)[0], "restored_at": _stamps(pa, key)[1]}
    assert dr["removed_at"]
    c = sqlite3.connect(pb); c.row_factory = sqlite3.Row
    repl.Replicator._merge_stamps(c, key, dr); c.commit(); c.close()
    assert _stamps(pb, key)[0] == dr["removed_at"]
    # an older stamp from the primary never undoes a newer one made on the standby
    c = sqlite3.connect(pb); c.execute("UPDATE ix_drive SET removed_at='9999-01-01T00:00:00' WHERE key=?", (key,)); c.commit()
    repl.Replicator._merge_stamps(c, key, dr); c.commit(); c.close()
    assert _stamps(pb, key)[0] == "9999-01-01T00:00:00"
