"""WINDOW CREDENTIAL through the REAL native path (fix/sync-zoom-window-token, 2026-11-11; the maintainer: the red line "this action is only taken from the 2T5 DIT+ window itself: reload the window and try again" in the native app).
Same rig as native_post_probe.py (app binary built with -tags nativeprobe, hidden WKWebView, custom scheme handler -> Wails -> app Handler() -> reverse proxy -> a REAL server on a private port) but with the page token ON.
The page (tests PROBE html in app/probe_on.go) loads the real ui/window-token.js. Steps: does the scheme handler keep the cookie? then a guarded POST through the wrapper (renews silently), then the SERVER IS RESTARTED
(new token) while the page waits, then a guarded POST again (stale credential -> 403 window_token -> renew -> retry once -> 200). Outside callers (no header, an agent with Authorization) stay refused.
BEFORE=1 only prints. Nothing touches the live servers. usage: DIT_VENV_PY=<server python> python3 tests/native_window_token_probe.py"""
import json, os, socket, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import SANDBOX, Imgs, quiet_first_run, wait_for

HERE = os.path.dirname(os.path.abspath(__file__))
SB = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server"
with socket.socket() as _k:
    _k.bind(("127.0.0.1", 0)); PORT = _k.getsockname()[1]
T = {}
INFO_ONLY = os.environ.get("BEFORE") == "1"


def ok(name, cond, info=""):
    T[name] = bool(cond); print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


def raw(method, path, body=None, headers=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers=dict({"Content-Type": "application/json"}, **(headers or {})))
    try:
        resp = urllib.request.urlopen(r, timeout=30)
        return resp.status, json.loads(resp.read().decode() or "{}"), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}"), e.headers


os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="nwt-", dir=SANDBOX)
imgs = Imgs(os.path.join(root, "img"))
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1", DIT_ROLE="primary", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"),
           DIT_VOLUMES=imgs.vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
env.pop("DIT_PAGE_TOKEN", None)                       # the token is ON: a fresh random one at every launch, exactly like the live server
quiet_first_run(env["DIT_STATE_DIR"])
gate = os.path.join(root, "gate")
srv = None


def start():
    p = subprocess.Popen([py, os.path.join(HERE, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "a"), stderr=subprocess.STDOUT)
    wait_for(lambda: p.poll() is None and raw("GET", "/api/health")[1].get("ok"), 60, what="server")
    return p


try:
    app_dir = os.path.join(HERE, "..", "app")
    exe = os.path.join(root, "probe-app")
    b = subprocess.run(["go", "build", "-tags", "production nativeprobe", "-o", exe, "."], cwd=app_dir, capture_output=True, text=True,
                       env=dict(os.environ, CGO_LDFLAGS="-framework UniformTypeIdentifiers -mmacosx-version-min=11.0", GOFLAGS="-mod=mod", GOPROXY="off"))
    ok("probe app builds", b.returncode == 0, b.stderr[-800:])
    if b.returncode:
        sys.exit(1)
    srv = start()
    # outside callers first (before the window runs): no credential
    s, j, _ = raw("POST", "/api/settings", {"auto_open_day": False})
    ok("an outside caller with no cookie and no header is refused (agent protection)", s == 403 and j.get("code") == "window_token", (s, j))
    s, j, _ = raw("GET", "/api/window")
    ok("GET /api/window without X-DIT-Window is refused", s == 403, (s, j))
    s, j, _ = raw("GET", "/api/window", headers={"X-DIT-Window": "1", "Authorization": "Bearer door-token"})
    ok("GET /api/window with an agent's Authorization is refused", s == 403, (s, j))
    s, j, _ = raw("GET", "/api/window", headers={"X-DIT-Window": "1", "X-DIT-Agent": "dit"})
    ok("GET /api/window with X-DIT-Agent is refused", s == 403, (s, j))
    s, j, _ = raw("GET", "/api/window", headers={"X-DIT-Window": "1", "Origin": "http://evil.example"})
    ok("GET /api/window from another origin is refused", s == 403, (s, j))
    s, j, hd = raw("GET", "/api/window", headers={"X-DIT-Window": "1"})
    tok1 = j.get("token")
    ok("the window gets a credential (and the cookie again)", s == 200 and tok1 and "dit_page_" in (hd.get("Set-Cookie") or ""), (s, j))
    s, j, _ = raw("POST", "/api/settings", {"auto_open_day": False}, headers={"X-DIT-Page": "wrong"})
    ok("a wrong header token is refused", s == 403 and j.get("code") == "window_token", (s, j))
    s, j, _ = raw("POST", "/api/settings", {"auto_open_day": False}, headers={"X-DIT-Page": tok1})
    ok("the right header token is accepted", s == 200, (s, j))

    penv = dict(os.environ, HOME=root, DIT_APP_PORT=str(PORT), DIT_APP_NO_LAUNCHD="1", DIT_NO_GUI_OPEN="1", DIT_PROBE_GATE=gate)
    proc = subprocess.Popen([exe, "--native-probe"], env=penv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait_for(lambda: os.path.exists(gate + ".ready"), 90, what="page at the gate")
    except Exception as e:
        print("gate not reached:", e)
    # THE RESTART: the live deploys restart the server, a new launch makes a new token
    srv.terminate()
    try: srv.wait(15)
    except Exception: srv.kill()
    srv = start()
    s, j, _ = raw("GET", "/api/window", headers={"X-DIT-Window": "1"})
    tok2 = j.get("token")
    ok("a restart makes a new credential", bool(tok2) and tok2 != tok1, (tok1, tok2))
    open(gate, "w").write("go")
    out, err = proc.communicate(timeout=120)
    line = [l for l in out.splitlines() if l.startswith("{")][-1:] or ["{}"]
    P = json.loads(line[0]); R = (P.get("result") or {}); S = R.get("steps", {})
    print("STEPS", json.dumps({k: S.get(k) for k in ("cookiePage", "cookieOnly", "guard1", "afterRestartRaw", "guard2")}))
    ok("page ran in the native scheme", R.get("scheme") == "wails:", R.get("scheme"))
    print("INFO the native scheme handler kept the cookie:", S.get("cookieOnly", {}).get("status") == 200)
    ok("a guarded POST from the window works (cookie or silent renewal)", S.get("guard1", {}).get("status") == 200, S.get("guard1"))
    ok("after the server restart the old credential is refused with code window_token", S.get("afterRestartRaw", {}).get("status") == 403 and S.get("afterRestartRaw", {}).get("code") == "window_token", S.get("afterRestartRaw"))
    ok("after the restart the window renews by itself and the action is taken (no reload)", S.get("guard2", {}).get("status") == 200 and S.get("guard2", {}).get("renewed", 0) > S.get("guard1", {}).get("renewed", 0), S.get("guard2"))
    ok("the settings change after the restart really landed", (raw("GET", "/api/state")[1].get("settings") or {}).get("keep_awake") is False)
finally:
    if srv and srv.poll() is None:
        srv.terminate()
        try: srv.wait(10)
        except Exception: srv.kill()
bad = [k for k, v in T.items() if not v]
print("\n%d checks, %d failed. headless browsers: 0 (hidden WKWebView, one instance)" % (len(T), len(bad)))
sys.exit(0 if (INFO_ONLY or not bad) else 1)
