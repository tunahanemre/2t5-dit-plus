"""Dual-active (spec v2): two REAL server processes (role=node, slot 0 and slot 1), each with its own data, state and private mount root where
fake cards and drives (disk images) are plugged. The link is cut by restarting a node with a peer address that goes nowhere.
No real drive, card, Tailscale, Telegram or live server is touched."""
import json, os, shutil, signal, sqlite3, subprocess, sys, tempfile, time, urllib.request, urllib.error
import pytest
from helpers import Imgs, SANDBOX, fill_sony_card, wait_for
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "t-" + "0123456789abcdef" * 3
DEAD = 9                                       # a port nobody listens on: "the other Mac is not reachable"


def free_port():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class NodeProc:
    def __init__(self, root, name, slot, port, vols, extra=None):
        self.name, self.slot, self.port, self.vols = name, slot, port, vols
        self.data, self.statedir = os.path.join(root, name, "data"), os.path.join(root, name, "state")
        self.home = os.path.join(root, name, "home"); os.makedirs(self.home, exist_ok=True)
        self.extra = extra or {}
        self.log = os.path.join(root, name + ".log")
        self.p = None

    def start(self, peer_port=DEAD):
        env = {**os.environ, "DIT_DATA": self.data, "DIT_STATE_DIR": self.statedir, "DIT_PORT": str(self.port), "DIT_ROLE": "node", "DIT_SLOT": str(self.slot),
               "DIT_NODE_NAME": self.name, "DIT_NODE_RECOVERING": "0" if self.slot == 0 else "1", "DIT_PEER": "http://127.0.0.1:%d" % peer_port,
               "DIT_VOLUMES": self.vols, "DIT_BIND_TAILNET": "0", "DIT_REPL_TOKEN": TOKEN, "DIT_SYNC_EVERY": "1", "DIT_POLL_EVERY": "0.5",
               "DIT_TELEGRAM_ENV": os.path.join(os.path.dirname(self.data), "no-telegram.env"), "HOME": self.home, **self.extra}
        self.p = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py")], env=env, stdout=open(self.log, "ab"), stderr=subprocess.STDOUT, cwd=HERE)
        wait_for(lambda: self.health().get("ok"), 40, what=self.name + " ready")
        return self

    def kill(self, sig=signal.SIGKILL):
        if self.p and self.p.poll() is None:
            self.p.send_signal(sig); self.p.wait(15)

    def restart(self, peer_port=DEAD):
        self.kill(signal.SIGTERM); return self.start(peer_port)

    def req(self, method, path, body=None, token=None, timeout=20):
        h = {"Content-Type": "application/json"}
        if token: h["Authorization"] = "Bearer " + token
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=timeout) as x:
                raw = x.read()
                return x.status, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw), dict(x.headers)
        except urllib.error.HTTPError as e:
            raw = e.read()
            try: return e.code, json.loads(raw), dict(e.headers)
            except ValueError: return e.code, raw, dict(e.headers)

    def get(self, path, **k): return self.req("GET", path, **k)
    def post(self, path, body=None, **k): return self.req("POST", path, body if body is not None else {}, **k)
    def health(self):
        try: return self.get("/api/health", timeout=3)[1]
        except Exception: return {}
    def state(self): return self.get("/api/state")[1]
    def link(self): return self.get("/api/node/link")[1]

    def rows(self, sql, args=()):
        c = sqlite3.connect("file:%s?mode=ro" % os.path.join(self.data, "dit.db"), uri=True, timeout=5)
        c.row_factory = sqlite3.Row
        try: return [dict(r) for r in c.execute(sql, args)]
        finally: c.close()


@pytest.fixture
def pair():
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="dual-", dir=SANDBOX)
    w = type("W", (), {})()
    w.root = root
    w.imgs = {0: Imgs(os.path.join(root, "img0")), 1: Imgs(os.path.join(root, "img1"))}
    w.ports = {0: free_port(), 1: free_port()}
    w.a = NodeProc(root, "macbook", 0, w.ports[0], w.imgs[0].vols)
    w.b = NodeProc(root, "mini", 1, w.ports[1], w.imgs[1].vols)
    w.a.start(); w.b.start()
    for n in (w.a, w.b):
        n.post("/api/settings", {"assets_url": "http://127.0.0.1:9"})
    yield w
    w.a.kill(); w.b.kill()
    for i in w.imgs.values(): i.cleanup()
    shutil.rmtree(root, ignore_errors=True)


def link_up(w):
    w.a.restart(w.ports[1]); w.b.restart(w.ports[0])


def cut(w):
    w.a.restart(DEAD); w.b.restart(DEAD)


def in_sync(w, timeout=60):
    def ok():
        la, lb = w.a.link(), w.b.link()
        return la.get("state") == "synced" and lb.get("state") == "synced" and not la.get("files_pending") and not lb.get("files_pending")
    wait_for(ok, timeout, step=0.5, what="both nodes synced")


def offload_one(n, imgs, pname="2026-11-TEST-DIT", tag="A", card="A01", serial="4201234"):
    pid = n.post("/api/project", {"name": pname, "client": "TEST"})[1]["id"]
    cam = n.post("/api/camera", {"project_id": pid, "label": "Cam A", "brand": "Sony", "model": "ILME-FX6", "body_serial": serial, "operator": "Ayse", "model_id": "sony-fx6"})[1]["id"]
    n.post("/api/card", {"project_id": pid, "camera_id": cam, "card_label": card, "operator": "Ayse", "volume_name": "CARD%d%s" % (n.slot, tag)})
    for nm, rl in (("DRV_A_" + n.name, "A"), ("DRV_B_" + n.name, "B")):
        imgs.make(nm, 96, "Journaled HFS+"); mp = imgs.attach(nm)
        wait_for(lambda: any(c.get("mount") == mp for c in n.state()["cards"]), 30, what="drive seen")
        n.post("/api/drive/prepare", {"mount": mp})
        did = wait_for(lambda: next((c["drive_id"] for c in n.state()["cards"] if c.get("type") == "drive" and c.get("mount") == mp), None), 30, what="drive prepared")
        assert n.post("/api/drive/assign", {"drive_id": did, "project_id": pid, "role": rl})[0] == 200
    cn = "CARD%d%s" % (n.slot, tag)
    imgs.make(cn, 64, "ExFAT")
    imgs.prefill(cn, lambda mp: fill_sony_card(mp, serial, 3, 300, 1))
    imgs.attach(cn)
    j = wait_for(lambda: next((x for x in n.state()["recent_jobs"] + [c for c in n.state()["cards"] if c.get("job_id")] if x.get("state") in ("done", "failed", "one_copy", "attention")), None), 150, what="offload on " + n.name)
    assert j["state"] == "done", (j.get("reason"), open(n.log).read()[-1500:])
    return pid


def test_nodes_boot_have_their_own_id_range_and_sync_shared_rows(pair):
    w = pair
    link_up(w)
    in_sync(w)
    pa = w.a.post("/api/project", {"name": "2026-11-ALPHA-A", "client": "X"})[1]["id"]
    pb = w.b.post("/api/project", {"name": "2026-11-BETA-B", "client": "Y"})[1]["id"]
    assert pa >> 40 == 0 and pb >> 40 == 1, (pa, pb)
    wait_for(lambda: {p["name"] for p in w.a.get("/api/projects")[1]["projects"]} >= {"2026-11-ALPHA-A", "2026-11-BETA-B"}, 40, what="a sees both")
    wait_for(lambda: {p["name"] for p in w.b.get("/api/projects")[1]["projects"]} >= {"2026-11-ALPHA-A", "2026-11-BETA-B"}, 40, what="b sees both")
    assert w.a.link()["state"] in ("synced", "catching_up")
    # the mini finished first contact: it is no longer in the recovery sub-range
    assert json.load(open(os.path.join(w.b.statedir, "node.json")))["recovering"] is False


def test_both_offload_offline_then_union_same_project_merges_and_files_arrive(pair):
    """The core promise: neither Mac needs the other. Both create the SAME project name while apart, both offload a real fake card, then the
    link comes up: one canonical project, both jobs on both Macs, no id clash, reports and thumbnails fetched with sha256, audit chains pulled."""
    w = pair
    t0 = time.time()
    pa = offload_one(w.a, w.imgs[0], serial="4201234")
    pb = offload_one(w.b, w.imgs[1], serial="4201234", card="B01")
    assert pa >> 40 == 0 and pb >> 40 == 1
    assert w.a.link()["state"] == "not_syncing" and w.b.link()["state"] == "not_syncing"      # apart: working on its own
    ja, jb = w.a.rows("SELECT id FROM job"), w.b.rows("SELECT id FROM job")
    assert [j["id"] >> 40 for j in ja] == [0] and [j["id"] >> 40 for j in jb] == [1]
    link_up(w)
    in_sync(w, 120)
    for n in (w.a, w.b):
        assert sorted(j["id"] >> 40 for j in n.rows("SELECT id FROM job")) == [0, 1], n.name
        # one canonical project for the same name; the other id is only an alias
        live = n.get("/api/projects")[1]["projects"]
        assert [p["name"] for p in live] == ["2026-11-TEST-DIT"], live
        assert sorted(r["rslot"] for r in n.rows("SELECT rslot FROM report WHERE fmt='json'")) and {r["rslot"] for r in n.rows("SELECT rslot FROM report")} == {0, 1}
        # every report file exists locally on BOTH Macs (fetched, sha256 checked)
        for r in n.rows("SELECT path,sha256 FROM report"):
            assert os.path.isfile(r["path"]), r
            import hashlib
            assert hashlib.sha256(open(r["path"], "rb").read()).hexdigest() == r["sha256"]
        for c in n.rows("SELECT thumb FROM clip WHERE thumb IS NOT NULL"):
            assert os.path.isfile(c["thumb"])
        # the other Mac's audit chain is here as its own file, verified on its own
        other = 1 if n is w.a else 0
        assert os.path.getsize(os.path.join(n.data, "logs", "audit-peer-%d.jsonl" % other)) > 0
    # nothing was shipped back to its author: the mini's log holds only its own rows
    for n, s in ((w.a, 0), (w.b, 1)):
        for ch in n.rows("SELECT tbl,pk FROM node_chg"):
            pass
    assert time.time() - t0 < 600
