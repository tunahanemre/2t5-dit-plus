"""B1 on two REAL nodes (the tests/test_dual.py harness): the DIT+ Sync tab's track model in a dual-active pair.
  * `lane` track rows (add / hide) and hand-placement fields replicate; a hand placement on a clip offloaded on the OTHER Mac stays on this Mac and says so (`Placed on this Mac only`);
  * a hide never touches a camera row;
  * a node running the code from BEFORE this change (d830397, PROTOCOL 4, a sandbox worktree) next to this release (PROTOCOL 5): sync pauses cleanly on both sides (nothing lost, no errors) and resumes once both run 5.
Sandbox only; fake cards are disk images; no real drive."""
import json, os, shutil, signal, sys, tempfile, time
import pytest
from helpers import SANDBOX, free_port, wait_for, Imgs
import test_dual as td
from test_dual import pair, NodeProc, offload_one, link_up, in_sync  # noqa: F401

OLD_TREE = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/ui2-merge-wt"       # feature/ui2 d830397: the code before the lane model


def lanes(n, pid):
    return n.get("/api/sync/lanes?project_id=%d" % pid)[1]


def test_lane_rows_and_hand_placements_replicate_and_other_macs_clips_stay_local(pair):
    w = pair
    pa = offload_one(w.a, w.imgs[0], serial="4201234")
    link_up(w)
    in_sync(w, 120)
    wait_for(lambda: w.b.rows("SELECT job_id, rel FROM clip"), 60, what="the clips arrived on the mini")
    clips = w.a.rows("SELECT job_id, rel FROM clip ORDER BY rel")
    assert len(clips) >= 3
    cams_before = w.a.rows("SELECT id, label FROM camera ORDER BY id")
    # 1. a track added on A (a `lane` row) shows on B
    r = w.a.post("/api/sync/track", {"project_id": pa, "action": "add", "kind": "video"})
    assert r[0] == 200 and r[1]["track"]["label"] == "Camera 1", r
    wait_for(lambda: any(t["label"] == "Camera 1" for t in lanes(w.b, pa)["tracks"]["video"]), 60, what="the added track on B")
    assert w.b.rows("SELECT scope, ref, field, name FROM track_name WHERE scope='lane'")
    # 2. hiding a track replicates, and it never touches a camera row; the inverse (the window's Undo) brings it back
    label = next(t["label"] for t in lanes(w.a, pa)["tracks"]["video"] if t["n"])
    h = w.a.post("/api/sync/track", {"project_id": pa, "action": "remove", "track": "video|%s" % label})
    assert h[0] == 200 and h[1]["message"].startswith("Hid track "), h
    wait_for(lambda: lanes(w.b, pa)["no_track"], 60, what="the hidden track on B")
    assert w.a.rows("SELECT id, label FROM camera ORDER BY id") == cams_before and w.b.rows("SELECT id, label FROM camera ORDER BY id") == cams_before
    assert w.a.post("/api/sync/ops", {"project_id": pa, "ops": h[1]["inverse"]})[0] == 200
    wait_for(lambda: not lanes(w.b, pa)["no_track"], 60, what="the track back on B")
    # a lane change is not a name change: the stale-export counter does not move
    assert w.a.get("/api/names?project_id=%d" % pa)[1]["export_stale"]["count"] == 0
    # 3. a hand placement on a clip offloaded on A replicates to B (the clip row is A's own)
    c0, c1, c2 = clips[0], clips[1], clips[2]
    assert w.a.post("/api/clip/fields", {"job_id": c0["job_id"], "rel": c0["rel"], "fields": {"angle": "Placed A"}})[0] == 200
    def on_b():
        row = next((r for r in w.b.rows("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (c0["job_id"], c0["rel"]))), None)
        return row and ((json.loads(row["meta_json"]).get("user") or {}).get("angle") or {}).get("v") == "Placed A"
    wait_for(on_b, 60, what="the hand placement on B")
    assert any(t["label"] == "Placed A" for t in lanes(w.b, pa)["tracks"]["video"])
    # 4. a hand placement made on B for a clip offloaded on A stays on B and says so
    rr = w.b.post("/api/clip/fields", {"job_id": c1["job_id"], "rel": c1["rel"], "fields": {"angle": "Placed B only"}})
    assert rr[0] == 200 and rr[1].get("other_mac") is True, rr
    blk = next(b for t in lanes(w.b, pa)["tracks"]["video"] for b in t["clips"] if b["rel"] == c1["rel"])
    assert blk["other_mac"] is True and blk["placed_by_hand"] and blk["track"] == "video|Placed B only"
    time.sleep(6)                                                           # several sync rounds
    arow = w.a.rows("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (c1["job_id"], c1["rel"]))[0]
    assert not ((json.loads(arow["meta_json"]).get("user") or {}).get("angle") or {}).get("v"), "an edit to the other Mac's clip must not be written back"
    assert w.a.link()["state"] == "synced" and w.b.link()["state"] == "synced"


class OldNode(NodeProc):
    """A node that runs the code from BEFORE the lane model (a worktree at feature/ui2 d830397)."""
    def start(self, peer_port=td.DEAD):
        keep = td.HERE
        td.HERE = OLD_TREE
        try:
            self.extra = {**self.extra, "DIT_VENDOR_FFMPEG": os.environ.get("DIT_VENDOR_FFMPEG", "")} if os.environ.get("DIT_VENDOR_FFMPEG") else self.extra
            return super().start(peer_port)
        finally:
            td.HERE = keep


@pytest.fixture
def mixed_pair():
    if not os.path.isfile(os.path.join(OLD_TREE, "server.py")):
        pytest.skip("the pre-change worktree is not there")
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="dual-old-", dir=SANDBOX)
    w = type("W", (), {})()
    w.root = root
    w.imgs = {0: Imgs(os.path.join(root, "img0")), 1: Imgs(os.path.join(root, "img1"))}
    w.ports = {0: free_port(), 1: free_port()}
    # Both data folders are born on the OLD code and the MacBook is then upgraded in place, like the live Macs: the sync handshake compares the column ORDER of the replicated tables
    # (schema_sig), and a freshly created database orders an added column differently from a migrated one, so a fresh node and a migrated node would never agree on the schema.
    w.a = OldNode(root, "macbook", 0, w.ports[0], w.imgs[0].vols)
    w.b = OldNode(root, "mini", 1, w.ports[1], w.imgs[1].vols)              # stays on the old code
    w.a.start(); w.b.start()
    for n in (w.a, w.b):
        n.post("/api/settings", {"assets_url": "http://127.0.0.1:9"})
    w.a.kill(signal.SIGTERM)
    w.a = NodeProc(root, "macbook", 0, w.ports[0], w.imgs[0].vols)          # new code, same data folder
    w.a.start()
    yield w
    w.a.kill(); w.b.kill()
    for i in w.imgs.values():
        i.cleanup()
    shutil.rmtree(root, ignore_errors=True)


def _names(n):
    return {p["name"] for p in n.get("/api/projects")[1]["projects"]}


def _log_errors(n):
    """Lines of the node's server log that report a failure (a traceback, an exception, an 'internal error' state)."""
    try:
        txt = open(n.log, errors="replace").read()
    except OSError:
        return []
    return [l for l in txt.splitlines() if "Traceback" in l or "internal error" in l or "Exception" in l]


def test_a_node_on_the_old_code_pauses_sync_cleanly_and_resumes_when_both_are_on_the_new_protocol(mixed_pair):
    """The release is PROTOCOL 5, the old node (d830397) is PROTOCOL 4: the pair does NOT sync, by design. The pause is clean:
    both say `not_syncing` (and why), no row is lost or half-applied on either side, nothing errors, both keep working on their own,
    and the moment the old node runs the new code too (same data folder) every row crosses both ways."""
    w = mixed_pair
    from dit import dual
    assert dual.PROTOCOL == 5
    # rows written on each side BEFORE the link exists
    pa = w.a.post("/api/project", {"name": "2026-11-LANES-A", "client": "X"})[1]["id"]
    w.a.post("/api/camera", {"project_id": pa, "label": "Cam A", "brand": "Sony", "model": "FX6", "body_serial": "1", "operator": "x"})
    assert w.b.post("/api/project", {"name": "2026-11-FROM-OLD", "client": "Z"})[0] == 200
    td.link_up(w)
    # 1. both sides pause, say so, and say why
    wait_for(lambda: all(n.link().get("state") == "not_syncing" and "different version" in (n.link().get("reason") or "") for n in (w.a, w.b)), 60, what="both nodes paused for the version")
    # 2. new-code node keeps writing (lane rows: add, add, hide; and a later project) while paused
    for body in ({"action": "add", "kind": "video"}, {"action": "add", "kind": "sound"}, {"action": "remove", "track": "video|Camera 1"}):
        assert w.a.post("/api/sync/track", {"project_id": pa, **body})[0] == 200
    assert w.a.post("/api/project", {"name": "2026-11-AFTER-LANES", "client": "Y"})[0] == 200
    assert w.b.post("/api/project", {"name": "2026-11-OLD-WHILE-PAUSED", "client": "Z"})[0] == 200
    lane_rows = w.a.rows("SELECT scope, ref, field, name FROM track_name WHERE scope='lane'")
    assert lane_rows
    time.sleep(6)                                                          # several sync rounds: still paused, nothing crossed, nothing half-applied
    for n in (w.a, w.b):
        assert n.link()["state"] == "not_syncing" and n.get("/api/health")[1].get("ok")
    assert w.b.rows("SELECT 1 FROM track_name WHERE scope='lane'") == [] and not (_names(w.b) & {"2026-11-LANES-A", "2026-11-AFTER-LANES"})
    assert not (_names(w.a) & {"2026-11-FROM-OLD", "2026-11-OLD-WHILE-PAUSED"})
    # 3. no row lost: every row is still on the Mac that wrote it
    assert {"2026-11-LANES-A", "2026-11-AFTER-LANES"} <= _names(w.a) and {"2026-11-FROM-OLD", "2026-11-OLD-WHILE-PAUSED"} <= _names(w.b)
    assert w.a.rows("SELECT scope, ref, field, name FROM track_name WHERE scope='lane'") == lane_rows
    # 4. no errors on either side
    assert _log_errors(w.a) == [] and _log_errors(w.b) == [], (_log_errors(w.a), _log_errors(w.b))
    # 5. the old Mac gets the new code (same data folder, same port): sync resumes by itself and everything crosses both ways
    w.b.kill(signal.SIGTERM)
    w.b = td.NodeProc(w.root, "mini", 1, w.ports[1], w.imgs[1].vols)
    w.b.start(w.ports[0])
    td.in_sync(w, 120)
    wait_for(lambda: {"2026-11-LANES-A", "2026-11-AFTER-LANES"} <= _names(w.b) and {"2026-11-FROM-OLD", "2026-11-OLD-WHILE-PAUSED"} <= _names(w.a), 90, what="every row crossed after the upgrade")
    wait_for(lambda: w.b.rows("SELECT 1 FROM track_name WHERE scope='lane'"), 60, what="the lane rows on the upgraded node")
    assert w.a.link()["state"] == "synced" and w.b.link()["state"] == "synced" and w.b.get("/api/health")[1].get("ok")
    assert _log_errors(w.a) == [] and _log_errors(w.b) == [], (_log_errors(w.a), _log_errors(w.b))
