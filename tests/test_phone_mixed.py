"""Mixed versions (deploy): ONE new node (this tree, slot 0) and ONE old node (a checkout of an older DIT+ named by DIT_OLD_TREE, slot 1), two real processes in a group.
Proves: rows still sync both ways; the new Mac lists the old Mac calmly (no controls, "may need the same DIT+ version", never "away"); an action forwarded to the old Mac answers a calm
501 "older DIT+ ... nothing was done" and changes nothing there. Skipped when DIT_OLD_TREE is not set."""
import os, shutil, sys, subprocess, tempfile
import pytest
from helpers import SANDBOX, wait_for
import test_dual
from test_dual import NodeProc, free_port
from test_phone_dual import seed

OLD = os.environ.get("DIT_OLD_TREE")
pytestmark = pytest.mark.skipif(not OLD or not os.path.isfile(os.path.join(OLD or "", "server.py")), reason="DIT_OLD_TREE (a checkout of an older DIT+) not set")


class OldNode(NodeProc):
    """The same node, started from the OLD tree."""
    def start(self, peer_port=test_dual.DEAD):
        here = test_dual.HERE
        test_dual.HERE = OLD
        try:
            return super().start(peer_port)
        finally:
            test_dual.HERE = here


@pytest.fixture
def mixed():
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="phmixed-", dir=SANDBOX)
    vols = tempfile.mkdtemp(prefix="phmixedvols-")
    w = type("W", (), {})()
    w.root = root
    w.a = NodeProc(root, "macbook", 0, free_port(), vols)
    w.b = OldNode(root, "mini", 1, free_port(), vols)
    for n in (w.a, w.b):
        n.start()
        n.post("/api/settings", {"assets_url": "http://127.0.0.1:9"})
    url = lambda n: "127.0.0.1:%d" % n.port
    assert w.a.post("/api/group/make", {"name": "macbook", "url": url(w.a)})[0] == 200
    code = w.a.post("/api/group/invite", {"url": url(w.a)})[1]["code"]
    st, j, _ = w.b.post("/api/group/accept", {"keeper": "http://" + url(w.a), "code": code, "name": "mini", "url": url(w.b)})
    assert st == 200, j
    for n in (w.a, w.b):
        wait_for(lambda: len([m for m in n.get("/api/group")[1]["members"] if m["url"]]) == 2, 60, what=n.name + " knows both members")
    yield w
    for n in (w.a, w.b):
        n.kill()
    shutil.rmtree(root, ignore_errors=True)


def test_new_and_old_node_still_sync_and_a_forward_to_the_old_one_fails_calmly(mixed):
    w = mixed
    pid = w.a.post("/api/project", {"name": "2026-11-MIX-NEW", "client": "T"})[1]["id"]
    wait_for(lambda: w.b.rows("SELECT 1 FROM project WHERE id=?", (pid,)), 60, what="a project made on the new Mac reaches the old Mac")
    pid_b = w.b.post("/api/project", {"name": "2026-11-MIX-OLD", "client": "T"})[1]["id"]
    wait_for(lambda: w.a.rows("SELECT 1 FROM project WHERE id=?", (pid_b,)), 60, what="a project made on the old Mac reaches the new Mac")
    jid = seed(w.b, "failed", 9, "M001")
    before = w.b.rows("SELECT state FROM job WHERE id=?", (jid,))
    c, j, _ = w.a.get("/api/phone/controls?mac=1")
    assert c == 200 and j["away"] is False and j["jobs"] == [] and "same DIT+ version" in (j.get("error") or ""), j          # listed calmly, with no controls, never "away"
    c, j, _ = w.a.post("/api/mac/1/act", {"verb": "dismiss", "job": jid})
    assert c == 501 and j.get("older") is True and "older DIT+" in j["error"] and "nothing was done" in j["error"], (c, j)      # calm, no crash, no wrong action
    assert w.b.rows("SELECT state FROM job WHERE id=?", (jid,)) == before                                                        # nothing changed over there
    assert w.a.health().get("ok") and w.b.health().get("ok")
