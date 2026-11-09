"""The sync handshake compares the SCHEMA of the replicated tables (dual.schema_sig). It must compare the set of (column name, type) and not the column ORDER:
a database created fresh by this code and one upgraded in place from older code order added columns differently (camera.slug sits before expected_json / updated_at / wslot in one
and after them in the other), yet rows travel as dicts and apply with named columns. A replacement or reinstalled Mac (fresh) must sync with the other Mac (migrated).
  * fresh node + migrated node: every replicated table has the same (name, type) set and at least one differs in order; both offload, and every replicated table ends with the same rows on both;
  * a node with a really different column set (an extra column on one side = a missing one on the other) still stops with "different version": the handshake is not weakened.
Sandbox only; fake cards are disk images."""
import os, shutil, signal, tempfile
import pytest
from helpers import SANDBOX, free_port, wait_for, Imgs
import test_dual as td
from test_dual import NodeProc, offload_one, in_sync, pair  # noqa: F401
from test_syncplus_b1 import OldNode, OLD_TREE
from dit import dual


def _schema(n, t):
    return [(r["name"], r["type"]) for r in n.rows("PRAGMA table_info(%s)" % t)]


@pytest.fixture
def fresh_and_migrated():
    if not os.path.isfile(os.path.join(OLD_TREE, "server.py")):
        pytest.skip("the pre-change worktree is not there")
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="dual-order-", dir=SANDBOX)
    w = type("W", (), {})()
    w.root = root
    w.imgs = {0: Imgs(os.path.join(root, "img0")), 1: Imgs(os.path.join(root, "img1"))}
    w.ports = {0: free_port(), 1: free_port()}
    w.a = NodeProc(root, "macbook", 0, w.ports[0], w.imgs[0].vols)          # created by this code (a replacement / reinstalled Mac)
    w.b = OldNode(root, "mini", 1, w.ports[1], w.imgs[1].vols)              # born on the old code ...
    w.a.start(); w.b.start()
    w.b.kill(signal.SIGTERM)
    w.b = NodeProc(root, "mini", 1, w.ports[1], w.imgs[1].vols)             # ... and upgraded in place by this code
    w.b.start()
    for n in (w.a, w.b):
        n.post("/api/settings", {"assets_url": "http://127.0.0.1:9"})
    yield w
    w.a.kill(); w.b.kill()
    for i in w.imgs.values():
        i.cleanup()
    shutil.rmtree(root, ignore_errors=True)


def test_a_fresh_node_and_a_migrated_node_sync_both_ways(fresh_and_migrated):
    w = fresh_and_migrated
    tables = sorted(dual.PK)
    reordered = []
    for t in tables:
        sa, sb = _schema(w.a, t), _schema(w.b, t)
        assert sorted(sa) == sorted(sb), (t, sa, sb)                       # same columns and types, so a real difference is still a difference
        if sa != sb:
            reordered.append(t)
    assert reordered, "the precondition is gone: no table is ordered differently on the fresh and the migrated node, so this test proves nothing"
    # both Macs offload a card on their own, then the link comes up
    offload_one(w.a, w.imgs[0], pname="2026-11-ORDER-A", tag="A", serial="4201234")
    pb = w.b.post("/api/project", {"name": "2026-11-ORDER-B", "client": "Y"})[1]["id"]                 # the migrated Mac writes its own rows (project, camera, card, a lane) in its own database
    cb = w.b.post("/api/camera", {"project_id": pb, "label": "Cam B", "brand": "Sony", "model": "FX6", "body_serial": "4201235", "operator": "Bo"})[1]["id"]
    w.b.post("/api/card", {"project_id": pb, "camera_id": cb, "card_label": "B01", "operator": "Bo", "volume_name": "CARD1B"})
    assert w.b.post("/api/sync/track", {"project_id": pb, "action": "add", "kind": "video"})[0] == 200
    td.link_up(w)
    in_sync(w, 180)
    names = lambda n: {p["name"] for p in n.get("/api/projects")[1]["projects"]}
    wait_for(lambda: {"2026-11-ORDER-A", "2026-11-ORDER-B"} <= names(w.a) and {"2026-11-ORDER-A", "2026-11-ORDER-B"} <= names(w.b), 120, what="both projects on both Macs")
    # every replicated table: the same primary keys on both Macs once synced
    def keys(n, t):
        return sorted(tuple(str(r[k]) for k in dual.PK[t]) for r in n.rows("SELECT %s FROM %s" % (",".join(dual.PK[t]), t)))
    def same():
        return [t for t in tables if keys(w.a, t) != keys(w.b, t)]
    wait_for(lambda: not same(), 120, what="every replicated table equal on both Macs")
    assert w.a.link()["state"] == "synced" and w.b.link()["state"] == "synced"
    # an edit after the sync crosses both ways too
    w.a.post("/api/project", {"name": "2026-11-ORDER-LATE-A", "client": "X"}); w.b.post("/api/project", {"name": "2026-11-ORDER-LATE-B", "client": "Y"})
    wait_for(lambda: {"2026-11-ORDER-LATE-A", "2026-11-ORDER-LATE-B"} <= names(w.a) & names(w.b), 90, what="late edits both ways")


def test_a_really_different_column_set_still_pauses_the_sync(pair):
    w = pair
    td.link_up(w)
    in_sync(w, 120)
    w.b.kill(signal.SIGTERM)
    import sqlite3
    c = sqlite3.connect(os.path.join(w.b.data, "dit.db"))
    c.execute("ALTER TABLE camera ADD COLUMN not_in_the_other_mac TEXT")      # one Mac has a column the other lacks
    c.commit(); c.close()
    w.b.start(w.ports[0]); w.a.restart(w.ports[1])
    wait_for(lambda: all(n.link().get("state") == "not_syncing" and "different version" in (n.link().get("reason") or "") for n in (w.a, w.b)), 60, what="both nodes paused for the schema")
    for n in (w.a, w.b):
        assert n.get("/api/health")[1].get("ok")
