"""Groups for real (spec 12b, round 3 item 2): THREE server processes (slots 0, 1, 2) form a group with join codes, sync as a mesh over SIGNED requests
(the shared bearer token is refused once a group exists), one member goes offline while the others work and catches up, a rotate is followed by
the stragglers re-keying themselves, a revoked member is locked out. No cards: shared rows (projects, cameras) and the members list carry the proof."""
import json, os, shutil, sqlite3, tempfile, time, urllib.request, urllib.error
import pytest
from helpers import SANDBOX, wait_for
from test_dual import NodeProc, free_port, DEAD, TOKEN
from dit import group


@pytest.fixture
def trio():
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="mesh-", dir=SANDBOX)
    vols = tempfile.mkdtemp(prefix="meshvols-")
    w = type("W", (), {})()
    w.root = root
    w.n = [NodeProc(root, nm, i, free_port(), vols) for i, nm in enumerate(("macbook", "mini", "air"))]
    for n in w.n:
        n.start()
        n.post("/api/settings", {"assets_url": "http://127.0.0.1:9"})
    yield w
    for n in w.n:
        n.kill()
    keep = os.path.join(SANDBOX, "_last-mesh-logs"); os.makedirs(keep, exist_ok=True)
    for f in os.listdir(root):
        if f.endswith(".log"):
            shutil.copy(os.path.join(root, f), os.path.join(keep, f))
    shutil.rmtree(root, ignore_errors=True)


def url(n):
    return "127.0.0.1:%d" % n.port


def form(w):
    a = w.n[0]
    assert a.post("/api/group/make", {"name": "macbook", "url": url(a)})[0] == 200
    for n in w.n[1:]:
        code = a.post("/api/group/invite", {"url": url(a)})[1]["code"]
        st, j, _ = n.post("/api/group/accept", {"keeper": "http://" + url(a), "code": code, "name": n.name, "url": url(n)})
        assert st == 200, j
    for n in w.n:                                                    # everybody learns everybody's address from the members list
        wait_for(lambda: len([m for m in n.get("/api/group")[1]["members"] if m["url"]]) == 3, 60, what=n.name + " knows all members")


def names(n):
    return {p["name"] for p in n.get("/api/projects")[1]["projects"]}


def mk(n, name):
    return n.post("/api/project", {"name": name, "client": "T"})[1]["id"]


def everywhere(nodes, want, timeout=90):
    for n in nodes:
        wait_for(lambda: want <= names(n), timeout, what="%s sees %s" % (n.name, sorted(want - names(n))))


def secret_of(n):
    c = sqlite3.connect("file:%s?mode=ro" % os.path.join(n.data, "dit.db"), uri=True)
    try:
        return c.execute("SELECT v FROM grp_meta WHERE k='secret'").fetchone()[0], int(c.execute("SELECT v FROM grp_meta WHERE k='epoch'").fetchone()[0])
    finally:
        c.close()


def signed(n, path, slot, key, epoch, method="GET", hdr=None, body=b"", to=0):
    h = hdr or group.sign(to, method, path, body, as_slot=slot, key_hex=key, epoch_no=epoch)
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (n.port, path), method=method, headers=h, data=body or None)
    try:
        with urllib.request.urlopen(r, timeout=10) as x:
            return x.status, json.loads(x.read().decode() or "{}"), h
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}"), h


def test_sync_routes_take_signed_requests_only_once_a_group_exists(trio):
    w = trio
    a, b, c = w.n
    assert a.get("/api/node/status", token=TOKEN)[0] == 200                      # no group yet: the hand-made pair's bearer token still works (rollback path)
    form(w)
    assert a.get("/api/node/status", token=TOKEN)[0] == 401                      # the shared bearer token is retired
    assert a.get("/api/node/status")[0] == 401 and a.get("/api/node/changes?cls=0&after=0")[0] == 401
    sec, ep = secret_of(a)
    k1, k2 = group._derive(sec, 1, 0), group._derive(sec, 2, 0)
    st, j, h = signed(a, "/api/node/status", 1, k1, ep)
    assert st == 200 and j["group_epoch"] == ep
    assert signed(a, "/api/node/status", 1, k1, ep, hdr=h)[0] == 401              # replay of the same request
    assert signed(a, "/api/node/status", 1, "ab" * 32, ep)[0] == 401              # a member key from a different group secret
    st, j, _ = signed(a, "/api/node/changes?cls=0&after=0", 1, k1, ep, hdr=group.sign(0, "GET", "/api/node/status", b"", as_slot=1, key_hex=k1, epoch_no=ep))
    assert st == 401                                                              # a signature for another path is no signature for this one
    assert signed(a, "/api/node/status", 7, k1, ep)[0] == 401                    # not a member
    assert signed(a, "/api/node/changes?cls=0&after=0", 2, k2, ep)[0] == 200      # a real member, a real route


def test_three_machines_mesh_one_offline_then_catch_up(trio):
    w = trio
    a, b, c = w.n
    form(w)
    ids = {n.name: mk(n, "2026-11-MESH-" + n.name.upper()) for n in w.n}
    assert [i >> 40 for i in ids.values()] == [0, 1, 2]
    everywhere(w.n, {"2026-11-MESH-MACBOOK", "2026-11-MESH-MINI", "2026-11-MESH-AIR"})
    c.kill()                                                                      # the Air goes away (offline work, no link)
    mk(a, "2026-11-WHILE-AIR-AWAY-A"); mk(b, "2026-11-WHILE-AIR-AWAY-B")
    cam = a.post("/api/camera", {"project_id": ids["macbook"], "label": "Cam A", "brand": "Sony", "model": "ILME-FX6", "body_serial": "S1", "operator": "Ayse"})[1]["id"]
    everywhere([a, b], {"2026-11-WHILE-AIR-AWAY-A", "2026-11-WHILE-AIR-AWAY-B"})   # the two that are up keep syncing with each other
    assert b.rows("SELECT label FROM camera WHERE id=?", (cam,))
    c.start(DEAD)                                                                 # back, no address given by hand: the members list tells it where the others are
    mk(c, "2026-11-AIR-ALONE")
    everywhere(w.n, {"2026-11-WHILE-AIR-AWAY-A", "2026-11-WHILE-AIR-AWAY-B", "2026-11-AIR-ALONE"}, 120)
    assert c.rows("SELECT label FROM camera WHERE id=?", (cam,))
    for n in w.n:
        assert len(names(n)) == 6, (n.name, names(n))
    wait_for(lambda: all(n.link().get("state") == "synced" for n in w.n), 90, what="all three synced")


def test_rotate_while_a_member_is_away_rekeys_it_and_revoke_locks_it_out(trio):
    w = trio
    a, b, c = w.n
    form(w)
    everywhere(w.n, {mk(a, "2026-11-BEFORE-ROTATE") and "2026-11-BEFORE-ROTATE"})
    c.kill()
    assert a.post("/api/group/rotate", {})[0] == 200
    wait_for(lambda: b.get("/api/group")[1]["epoch"] == 2, 60, what="b re-keyed from a")           # the member that was up follows by itself
    mk(a, "2026-11-AFTER-ROTATE")
    c.start(DEAD)                                                                  # still on epoch 1: re-keys on first contact, then syncs
    wait_for(lambda: c.get("/api/group")[1]["epoch"] == 2, 60, what="c re-keyed")
    everywhere([c], {"2026-11-AFTER-ROTATE"}, 90)
    # revoke the Air, then rotate: it cannot re-key (revoked) and cannot sync; the other two carry on
    assert a.post("/api/group/revoke", {"slot": 2})[0] == 200
    assert a.post("/api/group/rotate", {})[0] == 200
    mk(a, "2026-11-AFTER-REVOKE")
    everywhere([b], {"2026-11-AFTER-REVOKE"}, 90)
    wait_for(lambda: any(m["slot"] == 2 and m["revoked_at"] for m in b.get("/api/group")[1]["members"]), 60, what="b learns the revocation from the keeper")
    time.sleep(6)
    assert "2026-11-AFTER-REVOKE" not in names(c)
    wait_for(lambda: "does not accept" in (c.link().get("reason") or "") or c.link().get("state") == "not_syncing", 30, what="c is told no")
