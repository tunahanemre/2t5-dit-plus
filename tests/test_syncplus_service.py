"""SYNC+ X1 / X1b (the fenced private service) and the DIT+ Sync tab backend (B1 on one node). Sandbox only; no app, no real drive, no real DIT+ data."""
import http.client, json, os, re, signal, sqlite3, subprocess, sys, threading, time, urllib.request
import pytest
from sp_rig import sp, add, make_set, sweep, SP_SANDBOX  # noqa: F401
from dit import config, db, role, node, syncplus, synclanes, avsync, standalone, repl

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FFMPEG = os.environ.get("DIT_VENDOR_FFMPEG", "")


def call(port, method, path, body=None, token=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    h = {"Content-Type": "application/json"}
    if token:
        h["X-DIT-Standalone"] = token
    c.request(method, path, json.dumps(body) if body is not None else None, h)
    r = c.getresponse()
    raw = r.read()
    try:
        return r.status, json.loads(raw.decode() or "{}")
    except ValueError:
        return r.status, raw


@pytest.fixture
def svc(sp, monkeypatch):
    """An in-process service: the real server.boot() with NO seeded role."""
    import server
    monkeypatch.setattr(server, "READY", False)
    monkeypatch.setattr(config, "SYNC_ONLY", True)
    opened = []
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: (opened.append(str(a[0])), real(*a, **k))[1])
    assert role.role() == "unconfigured"                           # nothing seeded a role
    server.boot()
    srv = server.serve("127.0.0.1", 0, server.Handler)
    port = srv.server_address[1]
    tok = syncplus.start(port)
    class S: pass
    s = S(); s.port, s.token, s.opened, s.server = port, tok, opened, server
    yield s
    srv.shutdown()
    for t in threading.enumerate():
        if t.name == "dit-avsync" and hasattr(t, "stop"):
            t.stop()
    syncplus.cleanup()


def test_boot_without_a_role_is_live_and_installs_no_replication(svc, sp):
    server = svc.server
    assert role.role() == "unconfigured" and server._live() and server.READY
    trig = {r["name"] for r in db.q("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert trig and not [t for t in trig if t.startswith("repl_")]
    assert not db.q("SELECT name FROM sqlite_master WHERE name LIKE 'repl_%'")
    # a write to /api/sp/* is not answered 409 and needs no page cookie, only the shell token
    code, b = call(svc.port, "POST", "/api/sp/sessions", {"name": "Via http"}, svc.token)
    assert code == 200 and b["name"] == "Via http", (code, b)
    assert call(svc.port, "POST", "/api/sp/sessions", {"name": "x"}, "wrong")[0] == 401
    assert call(svc.port, "POST", "/api/sp/sessions", {"name": "x"}, None)[0] == 401
    # every database the process opened is inside the SYNC+ folder
    assert svc.opened and all(os.path.realpath(p).startswith(os.path.realpath(sp.data)) for p in svc.opened if p != ":memory:"), svc.opened
    # the Player's token and port files are not made by this service
    assert not os.path.exists(os.path.join(sp.data, "standalone.token")) and not os.path.exists(os.path.join(sp.data, "standalone.port"))
    assert os.path.exists(os.path.join(sp.data, "sync-plus.token")) and oct(os.stat(os.path.join(sp.data, "sync-plus.token")).st_mode & 0o777) == "0o600"
    pid = json.load(open(os.path.join(sp.data, "sync-plus.pid")))
    code, h = call(svc.port, "GET", "/api/health")
    assert code == 200 and h["sync_only"] is True and h["protocol"] == "syncplus-1" and h["nonce"] == pid["nonce"] and h["pid"] == os.getpid()


def sample(pattern):
    s = pattern.strip("^$")
    for _ in range(10):
        s2 = re.sub(r"\(\?:([^()|]*)(?:\|[^()]*)?\)", r"\1", s)
        s2 = re.sub(r"\([^()]*\)", "1", s2)
        if s2 == s:
            break
        s = s2
    return s.replace("\\.", ".").replace("\\", "")


def test_x1b_every_other_route_answers_404(svc):
    server = svc.server
    n = 0
    for method, rx, fn in server.ROUTES:
        if rx.pattern.startswith("^/api/sp/") or rx.pattern in ("^/api/health$", "^/api/about$", "^/api/about/notice$"):
            continue
        path = sample(rx.pattern)
        if not rx.match(path):
            continue
        code, _b = call(svc.port, method, path, {} if method == "POST" else None, svc.token)
        assert code == 404, (method, path, code)
        n += 1
    assert n > 150
    assert call(svc.port, "GET", "/api/live/stream")[0] == 404
    assert call(svc.port, "GET", "/index.html")[0] == 404 and call(svc.port, "GET", "/api/state")[0] == 404
    for m in ("DELETE", "PUT", "PATCH"):
        assert call(svc.port, m, "/api/sp/sessions", None, svc.token)[0] in (404, 405)


def test_boot_assertion_refuses_a_state_path_outside_the_folder(sp, monkeypatch):
    syncplus.assert_fenced()
    for attr in ("DATA", "STATE_DIR"):
        old = getattr(config, attr)
        monkeypatch.setattr(config, attr, "/private/tmp/elsewhere")
        with pytest.raises(RuntimeError):
            syncplus.assert_fenced()
        monkeypatch.setattr(config, attr, old)
    monkeypatch.setenv("DIT_DB_PATH", "/private/tmp/elsewhere/x.db")
    with pytest.raises(RuntimeError):
        syncplus.assert_fenced()
    monkeypatch.setenv("DIT_DB_PATH", os.path.join(sp.data, "sync-plus.db"))
    monkeypatch.setenv("DIT_STANDALONE_DIR", os.path.join(os.path.expanduser("~"), "Library", "Application Support", "2T5 DIT+"))
    with pytest.raises(RuntimeError):
        syncplus.assert_fenced()                                    # the Player's folder is never the SYNC+ folder


def test_lanes_and_track_routes_over_http(svc, sp, monkeypatch):
    monkeypatch.setattr(config, "VOLUMES", "/Volumes")     # test mode points the volumes folder at a private empty one; the off-limits answer is decided from the text of the path, no drive is touched
    make_set(sp)
    pid = sp.session
    code, b = call(svc.port, "POST", "/api/sp/add", {"session": pid, "paths": [sp.media], "target": "auto"}, svc.token)
    assert code == 200 and "batch" in b
    for _ in range(200):
        code, d = call(svc.port, "GET", "/api/sp/batch/" + b["batch"], None, svc.token)
        if d["finished"]:
            break
        time.sleep(0.2)
    assert d["added"] == {"video": 2, "sound": 1}
    code, lan = call(svc.port, "GET", "/api/sp/lanes?session=%d" % pid, None, svc.token)
    assert code == 200 and {t["label"] for t in lan["tracks"]["video"]} == {"A cam", "B cam"}
    blk = lan["tracks"]["video"][0]["clips"][0]
    code, r = call(svc.port, "POST", "/api/sp/track", {"session": pid, "action": "assign", "clips": [{"job_id": blk["job_id"], "rel": blk["rel"]}], "track": "new-video"}, svc.token)
    assert code == 200 and r["inverse"] and r["redo"] and r["log_id"]
    assert call(svc.port, "GET", "/api/sp/undo?session=%d" % pid, None, svc.token)[1]["can_undo"]
    code, u = call(svc.port, "POST", "/api/sp/undo", {"session": pid}, svc.token)
    assert code == 200 and u["ok"]
    assert call(svc.port, "POST", "/api/sp/add", {"session": pid, "paths": ["/Volumes/A001"]}, svc.token) == (409, {"error": "A001 is off limits and cannot be added."})
    # a refused root, a bad session and a path-looking clip key answer plain sentences
    assert call(svc.port, "POST", "/api/sp/add", {"session": 9999, "paths": [sp.media]}, svc.token)[0] == 404
    assert call(svc.port, "GET", "/api/sp/clip/..%2F..%2Fetc/thumb", None, svc.token)[0] in (400, 404)
    assert call(svc.port, "GET", "/api/sp/export/preview?session=%d&target=resolve" % pid, None, svc.token)[0] == 200
    code, s = call(svc.port, "POST", "/api/sp/settings", {"export_folder": os.path.realpath(sp.media)}, svc.token)
    assert code == 400 and s["error"] == "Choose a folder that is not one of your media folders."


# ------------------------------------------------------------------------------------------------------------ the real child process
def child_env(sp_, extra=None):
    env = {"PATH": "/usr/bin:/bin", "HOME": os.path.join(sp_.root, "home"), "LANG": "en_US.UTF-8", "DIT_SYNC_ONLY": "1", "DIT_DATA": sp_.data, "DIT_STATE_DIR": os.path.join(sp_.data, "state"),
           "DIT_DB_PATH": os.path.join(sp_.data, "sync-plus.db"), "DIT_STANDALONE_DIR": sp_.data, "DIT_PORT": "0", "DIT_BIND_TAILNET": "0", "DIT_NO_GUI_OPEN": "1", "DIT_NO_MACOS_NOTIFY": "1",
           "DIT_EXCLUDED_VOLUMES": "STUDIO-SYS-01,A001", "DIT_EXCLUDED_UUIDS": "", "DIT_SYSTEM_VOLUMES": "STUDIO-SYS-02", "DIT_DRIVE_COPY_VOLUME": "STUDIO-SYS-02"}
    if FFMPEG:
        env["DIT_VENDOR_FFMPEG"] = FFMPEG                                    # only the worktree has no bundled ffmpeg
    env.update(extra or {})
    os.makedirs(env["HOME"], exist_ok=True)
    return env


def start_child(sp_, extra=None):
    os.makedirs(sp_.data, exist_ok=True)
    p = subprocess.Popen([sys.executable, os.path.join(ROOT, "server.py")], env=child_env(sp_, extra), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=ROOT)
    pidf = os.path.join(sp_.data, "sync-plus.pid")
    for _ in range(100):
        if os.path.exists(pidf) and os.path.exists(os.path.join(sp_.data, "sync-plus.token")):
            try:
                info = json.load(open(pidf))
                break
            except ValueError:
                pass
        if p.poll() is not None:
            raise AssertionError("child exited: %s" % p.stdout.read().decode()[-2000:])
        time.sleep(0.1)
    else:
        p.terminate()
        raise AssertionError("child did not start")
    return p, info


def test_child_process_env_ephemeral_port_identity_and_parent_death(sp):
    helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])         # stands for the shell
    try:
        p, info = start_child(sp, {"DIT_PARENT_PID": str(helper.pid)})
        assert info["pid"] == p.pid and info["port"] not in (0, 2560, 2561) and info["protocol"] == "syncplus-1"
        assert int(open(os.path.join(sp.data, "sync-plus.port")).read()) == info["port"]
        for _ in range(100):
            try:
                code, h = call(info["port"], "GET", "/api/health")
                if code == 200 and h.get("ok"):
                    break
            except OSError:
                pass
            time.sleep(0.2)
        assert h["sync_only"] is True and h["nonce"] == info["nonce"]
        tok = open(os.path.join(sp.data, "sync-plus.token")).read()
        assert call(info["port"], "GET", "/api/sp/info", None, tok)[0] == 200 and call(info["port"], "GET", "/api/sp/info")[0] == 401
        assert call(info["port"], "GET", "/api/state", None, tok)[0] == 404
        # the env the process really has: only what the shell passed (+ what python adds to itself)
        env = subprocess.run(["/bin/ps", "eww", "-p", str(p.pid)], capture_output=True, text=True).stdout
        assert "DIT_PEER" not in env and "DIT_REPL_TOKEN_FILE" not in env and "TELEGRAM" not in env
        # the data folder holds the db, state and token files; the Player's files are not made
        assert os.path.exists(os.path.join(sp.data, "sync-plus.db")) and not os.path.exists(os.path.join(sp.data, "standalone.token"))
        assert not os.path.exists(os.path.join(sp.root, "home", "Library", "Application Support", "2T5-DIT"))      # nothing in the HOME defaults
        # the child exits by itself when its parent dies
        helper.kill(); helper.wait()
        for _ in range(60):
            if p.poll() is not None:
                break
            time.sleep(0.2)
        assert p.poll() is not None, "the child outlived its parent"
        assert not os.path.exists(os.path.join(sp.data, "sync-plus.token")) and not os.path.exists(os.path.join(sp.data, "sync-plus.pid"))
    finally:
        for q in (helper,):
            if q.poll() is None:
                q.kill()
        try:
            p.terminate(); p.wait(10)
        except Exception:
            pass


def test_child_refuses_the_dit_plus_ports_and_an_old_server_flag(sp):
    for port in ("2560", "2561"):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "server.py")], env=child_env(sp, {"DIT_PORT": port}), capture_output=True, text=True, cwd=ROOT, timeout=60)
        assert r.returncode != 0 and "ephemeral" in (r.stdout + r.stderr)
    r = subprocess.run([sys.executable, os.path.join(ROOT, "server.py")], env={k: v for k, v in child_env(sp).items() if k != "DIT_PORT"}, capture_output=True, text=True, cwd=ROOT, timeout=60)
    assert r.returncode != 0


# ------------------------------------------------------------------------------------------------------------ DIT+ Sync tab backend on a normal (role: primary) server
def test_dit_plus_lanes_hide_and_browse(sp, monkeypatch):
    """The same lanes and track model on a real project: a track is only HIDDEN (no camera row deleted), the page keeps the inverse, a lane change is not a name change."""
    monkeypatch.setattr(config, "SYNC_ONLY", False)
    make_set(sp)
    add(sp, sp.media)
    sweep(sp.session)
    pid = sp.session
    db.run("INSERT INTO camera(project_id,label) VALUES(?,?)", (pid, "C cam"))
    cams0 = db.q("SELECT id,label FROM camera")
    lan = synclanes.lanes(pid, roster=True)
    assert "C cam" in [t["label"] for t in lan["tracks"]["video"]]                 # the camera roster are tracks even when empty
    b = next(c for c in avsync.load_clips(pid) if c["name"] == "B001C001.mov")
    n_log = db.one("SELECT COUNT(*) n FROM sp_log")["n"]                              # (this rig also has SYNC+'s tables because the files were added through SYNC+)
    out = synclanes.track_action(pid, {"action": "remove", "track": "video|B cam"}, "dit")
    assert db.one("SELECT COUNT(*) n FROM sp_log")["n"] == n_log                      # a DIT+ edit writes no sp_log row
    assert out["message"].startswith("Hid track B cam. Its 1 clip now have no track.".replace("now have", "now has")) or out["message"].startswith("Hid track B cam.")
    assert db.q("SELECT id,label FROM camera") == cams0                              # a camera row is never deleted
    assert out["inverse"] and "log_id" not in out
    assert any(x["rel"] == b["rel"] for x in synclanes.lanes(pid, roster=True)["no_track"])
    synclanes.apply_ops(pid, out["inverse"])                                         # the page's Undo
    assert "B cam" in [t["label"] for t in synclanes.lanes(pid, roster=True)["tracks"]["video"] if t["n"]]
    # browse: filters of the Clips tab
    r = synclanes.browse(pid, {"kind": "video"})
    assert r["total"] == 2 and all(x["kind"] == "video" and x["thumb"].startswith("/api/thumb/") for x in r["rows"])
    assert synclanes.browse(pid, {"kind": "sound"})["total"] == 1
    assert synclanes.browse(pid, {"q": "b001"})["total"] == 1
    assert synclanes.browse(pid, {"camera": "A cam"})["total"] == 1
    assert {x["synced"] for x in synclanes.browse(pid, {"kind": "video"})["rows"]} <= {"synced", "candidates", "not_synced"}
    assert all(x["track"] for x in synclanes.browse(pid, {"kind": "video"})["rows"] if x["name"].startswith("A"))
    # a hand placement writes one field, the old node would see a clip user-field change only
    assert not db.q("SELECT 1 FROM track_name WHERE scope='lane' AND ref LIKE 'video|A%'")
