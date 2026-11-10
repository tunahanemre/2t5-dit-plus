"""A drive's role (Camera card / Backup drive / Ignore / Off limits) is the same on both Macs.
Two real server processes (tests/test_dual.py's pair): the defaults are seeded on each Mac with the same keys, a role set from the window on one Mac reaches the other through the
existing dual sync, and the seeded defaults are not duplicated by the sync. Sandbox only; no drive is plugged in."""
from helpers import wait_for
from test_dual import pair, link_up, in_sync  # noqa: F401


def _role(n, name):
    r = n.rows("SELECT role, source FROM drive_choice WHERE name=?", (name,))
    return (r[0]["role"], r[0]["source"]) if r else None


def test_a_role_set_on_one_mac_reaches_the_other_and_back(pair):
    w = pair
    assert _role(w.a, "A001") == ("off_limits", "default") and _role(w.b, "A001") == ("off_limits", "default")      # both Macs seeded the same defaults
    link_up(w)
    in_sync(w)
    assert len(w.a.rows("SELECT 1 FROM drive_choice")) == len(w.b.rows("SELECT 1 FROM drive_choice")), "the seeded rows must not be duplicated by the sync"
    key = next(d["key"] for d in w.a.get("/api/drives/all")[1]["drives"] if d["name"] == "STUDIO-SYS-01")
    code, r, _ = w.a.post("/api/drives/%s/role" % key, {"role": "target"})                                         # his click on Mac A: STUDIO-SYS-01 becomes a backup drive
    assert code == 200, r
    wait_for(lambda: _role(w.b, "STUDIO-SYS-01") == ("target", "user"), 60, what="the role reaches Mac B")
    code, r, _ = w.b.post("/api/drives/%s/role" % key, {"role": "ignore"})                                         # and he changes his mind on Mac B
    assert code == 200, r
    wait_for(lambda: _role(w.a, "STUDIO-SYS-01") == ("ignore", "user"), 60, what="the role reaches Mac A")
    in_sync(w)
    ra = w.a.rows("SELECT drive_key, role, name FROM drive_choice ORDER BY drive_key")
    rb = w.b.rows("SELECT drive_key, role, name FROM drive_choice ORDER BY drive_key")
    assert ra == rb
    assert next(d for d in w.b.get("/api/drives/all")[1]["drives"] if d["name"] == "STUDIO-SYS-01")["role"] == "ignore"   # the all-drives view on B shows what A set


def test_a_role_cannot_be_set_by_an_agent(pair):
    w = pair
    key = next(d["key"] for d in w.a.get("/api/drives/all")[1]["drives"] if d["name"] == "A001")
    code, r, _ = w.a.post("/api/drives/%s/role" % key, {"role": "target"}, token="x" * 40)                         # an Authorization header = an agent, not the window
    assert code in (400, 401, 403, 409) and _role(w.a, "A001") == ("off_limits", "default"), (code, r)
