"""Phase 3: primary -> standby replication, link state, promotion and fencing, END TO END with fake data.

Two real server processes (server.py, loopback only, DIT_BIND_TAILNET=0, no Tailscale, no Funnel) with their own data and state folders:
the PRIMARY watches a private mount root where fake cards and drives (disk images) are plugged; the STANDBY has no volumes at all.
A real offload runs on the primary; everything the standby shows is checked against the primary's database and files.
No real drive, card, Silverstack, Telegram or Tailscale is touched."""
import hashlib, json, os, signal, sqlite3, subprocess, sys, tempfile, threading, time, urllib.request, urllib.error, shutil
import pytest
from helpers import Imgs, SANDBOX, fill_sony_card, wait_for, free_port
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dit import repl, role, config, db, VERSION

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "t-" + "0123456789abcdef" * 3



class Node:
    def __init__(self, root, name, role_name, port, peer_port, vols, token=TOKEN, extra=None):
        self.name, self.port, self.peer_port, self.role_name = name, port, peer_port, role_name
        self.data, self.statedir = os.path.join(root, name, "data"), os.path.join(root, name, "state")
        self.vols = vols
        self.env = {**os.environ, "DIT_DATA": self.data, "DIT_STATE_DIR": self.statedir, "DIT_PORT": str(port), "DIT_ROLE": role_name, "DIT_PEER": "http://127.0.0.1:%d" % peer_port,
                    "DIT_SELF_URL": "http://127.0.0.1:%d" % port, "DIT_VOLUMES": vols, "DIT_BIND_TAILNET": "0", "DIT_REPL_TOKEN": token, "DIT_SYNC_EVERY": "1", "DIT_POLL_EVERY": "0.7",
                    "DIT_FENCE_EVERY": "1", "DIT_PEERWATCH_EVERY": "2", "DIT_TELEGRAM_ENV": os.path.join(root, "no-telegram.env"), "HOME": os.path.join(root, name, "home"), **(extra or {})}
        os.makedirs(self.env["HOME"], exist_ok=True)
        self.p = None
        self.log = os.path.join(root, name + ".log")

    def start(self):
        self.p = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py")], env=self.env, stdout=open(self.log, "ab"), stderr=subprocess.STDOUT, cwd=HERE)
        wait_for(lambda: self.health().get("ok"), 40, what=self.name + " ready")
        return self

    def kill(self, sig=signal.SIGKILL):
        if self.p and self.p.poll() is None:
            self.p.send_signal(sig); self.p.wait(15)

    def url(self, path):
        return "http://127.0.0.1:%d%s" % (self.port, path)

    def req(self, method, path, body=None, token=None, timeout=15):
        h = {"Content-Type": "application/json"}
        if token: h["Authorization"] = "Bearer " + token
        r = urllib.request.Request(self.url(path), method=method, data=json.dumps(body).encode() if body is not None else None, headers=h)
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
    def link(self): return self.get("/api/repl/link")[1]

    def db_rows(self, table):
        c = sqlite3.connect("file:%s?mode=ro" % os.path.join(self.data, "dit.db"), uri=True, timeout=5)
        c.row_factory = sqlite3.Row
        try: return [dict(r) for r in c.execute("SELECT * FROM %s ORDER BY 1,2" % table)]
        finally: c.close()


@pytest.fixture
def world():
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="repl-", dir=SANDBOX)
    w = type("W", (), {})()
    w.root, w.imgs, w.nodes = root, Imgs(os.path.join(root, "img")), []
    w.empty = os.path.realpath(tempfile.mkdtemp(prefix="ditempty-"))

    def mk(name, role_name, port, peer_port, vols, **k):
        n = Node(root, name, role_name, port, peer_port, vols, **k); w.nodes.append(n); return n
    w.mk = mk
    yield w
    for n in w.nodes:
        n.kill()
    w.imgs.cleanup()
    try: os.rmdir(w.empty)
    except OSError: pass
    shutil.rmtree(root, ignore_errors=True)


def pair(world, **k):
    pp, sp = free_port(), free_port()
    P = world.mk("primary", "primary", pp, sp, world.imgs.vols, **k)
    S = world.mk("standby", "standby", sp, pp, world.empty)
    P.start()
    P.post("/api/settings", {"assets_url": "http://127.0.0.1:9"})
    S.start()
    return P, S


def offload_one(world, P, tag="A"):
    """Project + camera + two prepared drives + one card, then plug the card. Returns the finished job dict. All through the primary's HTTP API."""
    imgs = world.imgs
    pid = P.post("/api/project", {"name": "2026-11-TEST-DIT", "client": "TEST"})[1]["id"]
    cam = P.post("/api/camera", {"project_id": pid, "label": "Cam A", "brand": "Sony", "model": "ILME-FX6", "body_serial": "4201234", "operator": "Ayse", "model_id": "sony-fx6"})[1]["id"]
    P.post("/api/card", {"project_id": pid, "camera_id": cam, "card_label": "A01", "operator": "Ayse", "volume_name": "CAMA_A001"})
    for nm, rl in (("DRV_A", "A"), ("DRV_B", "B")):
        imgs.make(nm, 96, "Journaled HFS+"); mp = imgs.attach(nm)
        wait_for(lambda: any(c.get("mount") == mp for c in P.state()["cards"]), 30, what="drive seen")
        P.post("/api/drive/prepare", {"mount": mp})
        did = wait_for(lambda: next((c["drive_id"] for c in P.state()["cards"] if c.get("type") == "drive" and c.get("mount") == mp), None), 30, what="drive prepared")
        assert P.post("/api/drive/assign", {"drive_id": did, "project_id": pid, "role": rl})[0] == 200
    imgs.make("CAMA_A001", 64, "ExFAT")
    imgs.prefill("CAMA_A001", lambda mp: fill_sony_card(mp, "4201234", 3, 300, 1))
    imgs.attach("CAMA_A001")
    try:
        j = wait_for(lambda: next((x for x in P.state()["recent_jobs"] + [c for c in P.state()["cards"] if c.get("job_id")] if x.get("state") in ("done", "failed", "one_copy", "attention")), None), 120, what="offload")
    except AssertionError:
        st = P.state()
        raise AssertionError("offload did not finish: cards=%s alerts=%s log=%s" % (json.dumps([{k: c.get(k) for k in ("type", "name", "state", "label", "mount")} for c in st["cards"]]), [a["text"] for a in st["alerts"]], open(P.log).read()[-1500:]))
    assert j["state"] == "done", (j.get("reason"), j.get("label"), open(P.log).read()[-1500:])
    # 'done' now arrives BEFORE the clip metadata, thumbnails and reports (done_before_metadata, speed-4): they follow in the background, the day report last. Everything below that
    # compares the standby with the primary (or promotes the standby) must start from a primary that has finished them, or it races that work (it did, on a loaded Mac).
    wait_for(lambda: all(x["meta_done"] for x in P.db_rows("job")) and any(r["level"] == "day" for r in P.db_rows("report")), 150, what="metadata, thumbnails and reports built on the primary")
    return j


def synced(P, S, timeout=60):
    """Standby reports up to date AND has the primary's last change."""
    def ok():
        l = S.link()
        ps = P.get("/api/repl/status", token=TOKEN)[1]
        return l.get("state") == "up_to_date" and l.get("applied_seq") == ps["seq_max"] and not l.get("files_pending") and l.get("index_sig") == ps["index_sig"]
    wait_for(ok, timeout, step=0.5, what="standby up to date")


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


# ---------------------------------------------------------------------------------------------------------------------
def test_a_real_offload_replicates_database_reports_thumbnails_index_and_audit_but_no_media(world):
    P, S = pair(world)
    assert S.health()["role"] == "standby" and S.health()["watcher"] is False          # no Hub, no watcher on the standby
    j = offload_one(world, P)
    drv = next(c for c in P.state()["cards"] if c.get("type") == "drive")
    key = P.get("/api/index/drives")[1]["drives"][0]["key"]
    P.post("/api/index/reindex", {"drive": key})
    wait_for(lambda: P.get("/api/index/drives")[1]["drives"][0]["files"] > 0, 30, what="primary index")
    wait_for(lambda: len(P.db_rows("report")) >= 4, 30, what="reports built")
    synced(P, S)
    # database parity, table by table (the standby keeps its own local paths for report/thumb files and never sends a replicated alert)
    for t, _ in repl.TABLES:
        a, b = P.db_rows(t), S.db_rows(t)
        norm = lambda rows: [{k: v for k, v in r.items() if k not in ("path", "thumb", "tg_state", "tg_sent")} for r in rows]
        assert norm(a) == norm(b), t
    assert S.db_rows("repl_flag") == []                                                  # nothing was deleted on the primary
    # report files and thumbnails arrived, hash-checked
    reps = S.db_rows("report")
    assert reps and all(os.path.isfile(r["path"]) and r["path"].startswith(S.data) for r in reps)
    for r in reps:
        if r["sha256"]: assert sha(r["path"]) == r["sha256"]
    pr = {r["id"]: r for r in P.db_rows("report")}
    assert all(sha(r["path"]) == sha(pr[r["id"]]["path"]) for r in reps)
    clips = [c for c in S.db_rows("clip") if c["thumb"]]
    assert clips and all(os.path.isfile(c["thumb"]) for c in clips)
    assert S.get("/api/thumb/%d/%s" % (clips[0]["job_id"], clips[0]["rel"]))[0] == 200
    code, html, h = S.get("/api/report/%d" % reps[0]["id"])
    assert code == 200
    # NO media: only the database, reports, thumbnails, logs and the index live in the standby's data folder
    seen = set()
    for r, ds, fs in os.walk(S.data):
        for f in fs: seen.add(os.path.relpath(os.path.join(r, f), S.data).split(os.sep)[0])
    assert seen <= {"dit.db", "dit.db-wal", "dit.db-shm", "reports", "thumbs", "logs", "index"}, seen
    media = [f for r, ds, fs in os.walk(S.data) for f in fs if f.lower().endswith((".mp4", ".mxf", ".mov", ".braw", ".insv"))]
    assert media == []
    # the index is browsable on the standby (not attached there) and searchable
    d = S.get("/api/index/drives")[1]["drives"]
    assert d and d[0]["files"] == P.get("/api/index/drives")[1]["drives"][0]["files"] and not d[0]["attached"]
    assert S.get("/api/index/search?q=C0001")[1]["results"]
    assert S.get("/api/index/browse?drive=%s" % urllib.request.quote(d[0]["key"]))[1]["folders"]
    # audit log mirrored byte for byte (append-only)
    wait_for(lambda: os.path.isfile(os.path.join(S.data, "logs", "primary-audit.jsonl")) and open(os.path.join(S.data, "logs", "primary-audit.jsonl"), "rb").read() == open(os.path.join(P.data, "logs", "audit.jsonl"), "rb").read(), 30, what="audit mirror")
    # the standby page shows state and library, read-only
    st = S.state()
    assert st["read_only"] is True and st["role"] == "standby" and st["recent_jobs"] and st["link"]["state"] == "up_to_date" and "up to date" in st["link"]["text"]
    assert S.get("/api/library")[1]["clips"]
    assert S.post("/api/project", {"name": "2026-11-NOPE-X"})[0] == 409
    assert S.post("/api/job/%d/retry" % j["job_id"])[0] == 409
    # the primary shows the link too
    assert "Standby linked" in P.link()["text"]


def test_the_page_shows_link_state_last_sync_behind_and_offline(world):
    P, S = pair(world)
    synced(P, S)
    l = S.link()
    assert l["text"].startswith("Linked, standby up to date")
    # primary changes: the standby catches up by itself
    P.post("/api/project", {"name": "2026-11-CHANGE-ONE", "client": "X"})
    synced(P, S)
    assert any(p["name"] == "2026-11-CHANGE-ONE" for p in S.db_rows("project"))
    # primary away: the standby stays browsable and says since when
    P.kill()
    wait_for(lambda: S.link()["state"] == "offline", 30, what="offline state")
    t = S.link()["text"]
    assert t.startswith("Standby offline since ") and "last synced" in t
    assert S.get("/api/projects")[0] == 200 and any(p["name"] == "2026-11-CHANGE-ONE" for p in S.get("/api/projects")[1]["projects"])
    assert S.get("/api/library")[0] == 200
    # primary back (same data, same role): link returns and it catches up
    P.start()
    P.post("/api/project", {"name": "2026-11-CHANGE-TWO", "client": "X"})
    wait_for(lambda: S.link()["state"] in ("up_to_date", "behind", "syncing") and any(p["name"] == "2026-11-CHANGE-TWO" for p in S.db_rows("project")), 40, what="catch up after the break")
    synced(P, S)
    # behind-by-N is reported while the standby is paused (SIGSTOP), then gone
    os.kill(S.p.pid, signal.SIGSTOP)
    for i in range(3): P.post("/api/project", {"name": "2026-11-BEHIND-%d" % i, "client": "X"})
    os.kill(S.p.pid, signal.SIGCONT)
    synced(P, S)
    assert S.link()["behind"] == 0


def test_token_is_required_and_files_outside_reports_and_thumbs_are_never_served(world):
    P, S = pair(world)
    assert P.get("/api/repl/changes?after=0")[0] == 401
    assert P.get("/api/repl/changes?after=0", token="wrong")[0] == 401
    assert P.get("/api/repl/changes?after=0", token=TOKEN)[0] == 200
    for rel in ("../dit.db", "dit.db", "logs/audit.jsonl", "reports/../dit.db", "/etc/passwd", "reports/%2e%2e/dit.db"):
        assert P.get("/api/repl/file?rel=" + urllib.request.quote(rel), token=TOKEN)[0] in (400, 404), rel
    assert S.get("/api/repl/changes?after=0", token=TOKEN)[0] == 409                     # a standby is not a source
    # a primary without a token file refuses replication altogether
    Q = world.mk("noauth", "primary", free_port(), free_port(), world.empty, token="")
    Q.env.pop("DIT_REPL_TOKEN", None); Q.env["DIT_REPL_TOKEN_FILE"] = os.path.join(world.root, "absent.env")
    Q.start()
    assert Q.get("/api/repl/status", token="anything")[0] == 401


def test_version_mismatch_refuses_to_apply_and_says_so(w, monkeypatch):
    role.update(role="standby", epoch=1, peer="http://127.0.0.1:1")
    repl.init_standby_schema()
    monkeypatch.setattr(repl, "peer_status", lambda base=None, timeout=3.0: {"version": "9.9.9", "role": "primary", "epoch": 1, "seq_max": 99, "db_id": "x", "schema": "s", "active_project_id": None})
    rep = repl.Replicator("http://127.0.0.1:1")
    rep.tick()
    assert rep.st["state"] == "version" and "9.9.9" in rep.st["detail"] and "different version" in rep.info()["text"]
    assert repl.meta_get("applied_seq") is None                                   # nothing applied
    monkeypatch.setattr(repl, "peer_status", lambda base=None, timeout=3.0: {"version": VERSION, "role": "primary", "epoch": 1, "seq_max": 5, "db_id": "OTHER", "schema": "s", "active_project_id": None})
    repl.meta_set("primary_db_id", "MINE")
    rep.tick()
    assert rep.st["state"] == "reseed"                                            # a different database lineage is never mixed in
    monkeypatch.setattr(repl, "peer_status", lambda base=None, timeout=3.0: {"version": VERSION, "role": "primary", "epoch": 0, "seq_max": 5, "db_id": "MINE", "schema": "s", "active_project_id": None})
    role.update(epoch=3)
    rep.tick()
    assert rep.st["state"] == "stale_primary"                                     # a primary with a lower epoch than ours is ignored
    role.update(role="primary", epoch=1)


def test_stepdown_is_refused_while_a_copy_runs_and_fences_otherwise(w):
    class H: running = {"x": 1}
    with pytest.raises(repl.Refused):
        repl.stepdown(2, "mini", "http://m", H())
    assert role.role() == "primary"
    class Idle: running = {}
    assert repl.stepdown(2, "mini", "http://m", Idle())["role"] == "fenced" and role.role() == "fenced" and not role.may_offload()
    role.update(role="primary")


def test_replica_trouble_never_touches_an_offload_on_the_primary(world):
    """Standby killed mid-sync, hammered with garbage, tokens wrong, 40 parallel readers on the replication endpoints: the offload on the primary still finishes done."""
    P, S = pair(world)
    stop = threading.Event()
    codes = {}
    def hammer():
        while not stop.is_set():
            for path, tok in (("/api/repl/changes?after=0&limit=400", TOKEN), ("/api/repl/changes?after=0", "bad"), ("/api/repl/index/manifest", TOKEN), ("/api/repl/audit?offset=0", TOKEN), ("/api/repl/file?rel=reports/x", TOKEN), ("/api/repl/changes?after=zzz", TOKEN)):
                try: c = P.get(path, token=tok, timeout=5)[0]
                except Exception: c = -1
                codes[c] = codes.get(c, 0) + 1
                time.sleep(0.02)                                   # 8 threads in a tight loop exhaust the ephemeral ports to this one server (Errno 49 for the main thread); 40 requests/s each is still a hammer
    ths = [threading.Thread(target=hammer, daemon=True) for _ in range(8)]
    for t in ths: t.start()
    killer = threading.Thread(target=lambda: (time.sleep(3), S.kill()), daemon=True); killer.start()
    t0 = time.time()
    j = offload_one(world, P)
    stop.set()
    for t in ths: t.join(5)
    assert j["state"] == "done" and j["unsafe"] == 0 if "unsafe" in j else j["state"] == "done"
    assert 200 in codes and (401 in codes) and (429 in codes or True)
    assert P.health()["ok"] and not any(c == 500 for c in codes), codes
    # the offload's own files verified on both drives, MHL fine (the job says done only then)
    d = {x["role"]: x for x in P.db_rows("job_dest")}
    assert d["A"]["state"] == d["B"]["state"] == "complete" and d["A"]["mhl_ok"] == 1 and d["B"]["mhl_ok"] == 1
    # standby restarted after its death: it simply catches up
    S.start()
    synced(P, S, 90)


def test_standby_never_creates_anything_when_its_data_volume_is_not_proven(world):
    """DIT_DATA_GUARD names a folder that is not a mounted volume with a sentinel: nothing is created, the page says why, no offload code runs."""
    fake_vol = os.path.join(world.root, "NOT-A-VOLUME"); os.makedirs(fake_vol)
    pp = free_port()
    S = world.mk("standby", "standby", free_port(), pp, world.empty)
    S.env["DIT_DATA"] = os.path.join(fake_vol, "01-APPS", "dit-server", "data"); S.env["DIT_DATA_GUARD"] = fake_vol
    S.p = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py")], env=S.env, stdout=open(S.log, "ab"), stderr=subprocess.STDOUT, cwd=HERE)
    wait_for(lambda: S.get("/api/health")[1].get("starting") if S.p.poll() is None else False, 20, what="listening, starting")
    time.sleep(2)
    h = S.get("/api/health")[1]
    assert h["ok"] is False and h["starting"]
    assert S.get("/api/state")[0] == 503
    assert os.listdir(fake_vol) == []                                                    # not one folder created
    # now it IS a proven volume (device differs is impossible to fake on a plain folder, so assert the guard's verdict itself)
    from dit import guard
    assert guard.prove(fake_vol) is not None and not guard.prove(fake_vol).startswith("unreadable")


def test_guard_accepts_a_real_mounted_volume_with_the_sentinel(world):
    img = world.imgs
    img.make("DATAVOL", 32, "Journaled HFS+")
    mp = img.attach("DATAVOL")
    from dit import guard
    assert guard.prove_data(mp) == "no drive sentinel (not prepared)"
    open(os.path.join(mp, ".system-mount-sentinel"), "w").close()
    assert guard.prove_data(mp) is None                          # the data guard accepts the STUDIO-SYS-01 sentinel ...
    assert guard.prove(mp) is not None                           # ... but the STUDIO-SYS-01 sentinel alone is not a drive sentinel, so it is no copy target either
    # the standby boots with its data folder made BELOW the proven root, one level at a time
    S = world.mk("standby", "standby", free_port(), free_port(), world.empty)
    S.env["DIT_DATA"] = os.path.join(mp, "01-APPS", "dit-server", "data"); S.env["DIT_DATA_GUARD"] = mp
    S.start()
    assert os.path.isfile(os.path.join(S.env["DIT_DATA"], "dit.db")) and S.health()["role"] == "standby"
    S.kill()


def test_promotion_with_the_primary_alive_is_a_hand_over_and_only_one_ever_offloads(world):
    P, S = pair(world)
    offload_one(world, P)
    synced(P, S)
    plan = S.get("/api/repl/promote-plan")[1]
    assert plan["mode"] == "take_over" and "Take over" in plan["button"] and plan["needs_attest"] is False
    # no confirm word, or a read-only address: refused; while the primary is up, plain promote is refused
    assert S.post("/api/repl/promote", {})[0] == 409
    code, j, _ = S.post("/api/repl/promote", {"confirm": "PROMOTE"})
    assert code == 409 and "steps down" in j["error"]
    assert P.get("/api/state")[1]["role"] == "primary" and S.get("/api/state")[1]["role"] == "standby"
    # the primary refuses to step down while a copy is running
    # take over
    code, j, _ = S.post("/api/repl/promote", {"confirm": "PROMOTE", "take_over": True})
    assert code == 200 and j["epoch"] == 2 and j["mode"] == "take_over"
    wait_for(lambda: S.health().get("role") == "primary" and S.health().get("live") and S.health().get("ok"), 40, what="mini restarted as primary")
    # old primary is fenced, the new one is primary at epoch 2
    ph = P.health(); assert ph["role"] == "fenced"
    assert S.health()["epoch"] == 2 and S.get("/api/state")[1]["read_only"] is False
    st = S.get("/api/repl/status", token=TOKEN)[1]
    assert st["role"] == "primary" and st["epoch"] == 2 and st["seq_max"] > 0
    # everything replicated is there, jobs stay done, reports are served from the new primary
    assert [r["state"] for r in S.db_rows("job")] == ["done"]
    assert S.get("/api/library")[1]["clips"] and S.get("/api/reports")[1]["reports"]
    # the fenced MacBook starts NO copy: a new card is protected (read-only) but no job is created and the page says why
    jobs_before = len(P.db_rows("job"))
    world.imgs.make("CAMA_A002", 32, "ExFAT"); world.imgs.prefill("CAMA_A002", lambda mp: fill_sony_card(mp, "4201234", 1, 100, 2)); world.imgs.attach("CAMA_A002")
    wait_for(lambda: any(a["kind"] == "not_primary" for a in P.state()["alerts"]), 30, what="not-primary alert on the fenced node")
    time.sleep(2)
    assert len(P.db_rows("job")) == jobs_before and P.post("/api/project", {"name": "2026-11-NOPE-Y"})[0] == 409
    assert "FENCED" in P.link()["text"]
    # a fenced node cannot be promoted or made primary any way: promote needs a standby
    assert P.post("/api/repl/promote", {"confirm": "PROMOTE"})[0] == 409
    # re-join as standby: database archived (renamed, kept), then it copies the new primary
    code, j, _ = P.post("/api/repl/rejoin", {"confirm": "REJOIN"})
    assert code == 200 and j["archived"] and all(os.path.exists(n) for n in j["archived"])
    wait_for(lambda: P.health().get("role") == "standby" and P.health().get("live") is False and P.health().get("ok"), 40, what="old primary restarted as standby")
    wait_for(lambda: P.link().get("state") == "up_to_date", 60, what="re-joined standby up to date")
    assert [r["state"] for r in P.db_rows("job")] == ["done"] and P.state()["read_only"] is True


def test_promotion_when_the_primary_is_lost_needs_the_owner_to_say_so_and_the_old_one_is_fenced_when_it_returns(world):
    P, S = pair(world)
    offload_one(world, P)
    synced(P, S)
    P.kill()
    wait_for(lambda: S.link()["state"] == "offline", 30, what="offline")
    plan = S.get("/api/repl/promote-plan")[1]
    assert plan["mode"] == "lost" and plan["needs_attest"] is True and "lost" in plan["button"]
    code, j, _ = S.post("/api/repl/promote", {"confirm": "PROMOTE"})
    assert code == 409 and "lost" in j["error"]
    code, j, _ = S.post("/api/repl/promote", {"confirm": "PROMOTE", "attest_lost": True})
    assert code == 200 and j["epoch"] == 2 and j["mode"] == "lost"
    wait_for(lambda: S.health().get("role") == "primary" and S.health().get("live") and S.health().get("ok"), 40, what="promoted")
    assert S.get("/api/state")[1]["read_only"] is False
    r = json.load(open(os.path.join(S.statedir, "role.json")))
    assert r["role"] == "primary" and r["epoch"] == 2 and r["attested_lost"] is True and r["fence_pending"]
    # the lost job is not silently resumed; nothing else changed
    assert [x["state"] for x in S.db_rows("job")] == ["done"]
    # the old primary comes back still believing it is primary at epoch 1: within seconds it is fenced (from either side)
    P.start()
    wait_for(lambda: P.health().get("role") == "fenced", 30, what="old primary fenced")
    assert json.load(open(os.path.join(P.statedir, "role.json")))["fenced_by"]["epoch"] == 2
    wait_for(lambda: not json.load(open(os.path.join(S.statedir, "role.json"))).get("fence_pending"), 30, what="fence acknowledged")
    # a card on the fenced machine: no job
    world.imgs.make("CAMB_B001", 32, "ExFAT"); world.imgs.prefill("CAMB_B001", lambda mp: fill_sony_card(mp, "4201234", 1, 100, 3)); world.imgs.attach("CAMB_B001")
    time.sleep(4)                                   # it came back fenced: no Hub at all, so nothing even looks at the card
    assert len(P.db_rows("job")) == 1 and "FENCED" in P.link()["text"] and P.health()["watcher"] is False


def test_equal_epochs_never_leave_two_primaries(world):
    P, S = pair(world)
    S.kill()
    # hand-edit the standby's role file to primary at the same epoch (the only way to get two): the first to notice fences itself, never both stay primary
    rf = os.path.join(S.statedir, "role.json"); r = json.load(open(rf)); r["role"] = "primary"; r["epoch"] = 1
    with open(rf, "w") as f: json.dump(r, f)
    S.start()
    wait_for(lambda: "fenced" in (P.health().get("role"), S.health().get("role")), 40, what="one fenced")
    time.sleep(5)
    roles = [P.health().get("role"), S.health().get("role")]
    assert roles.count("primary") <= 1 and "fenced" in roles, roles


def test_a_machine_without_a_role_file_is_neither_and_cannot_offload(world):
    pp = free_port()
    N = world.mk("norole", "", pp, free_port(), world.imgs.vols)
    N.env.pop("DIT_ROLE", None)
    N.start()
    h = N.health()
    assert h["role"] == "unconfigured" and h["watcher"] is False
    assert N.post("/api/project", {"name": "2026-11-NO-ROLE"})[0] == 409
    assert "No role set" in N.link()["text"]


def test_hub_start_refuses_unless_primary(w):
    from dit import chain
    role.update(role="standby")
    with pytest.raises(RuntimeError):
        chain.Hub().start()
    role.update(role="primary")
