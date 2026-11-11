"""NATIVE WINDOW POST-BODY regression (fix/native-post-body, 2026-11-11; with the name typed, in the native app only, every POST dead since the app was installed).
REAL window path: the app binary built with -tags nativeprobe runs its WKWebView HIDDEN (StartHidden, never ordered to the front), the page does the same fetch POSTs the DIT page does (JSON body, Content-Type,
X-DIT-Want-State) through WKWebView's custom-scheme handler -> Wails asset server -> app Handler() -> reverse proxy -> a REAL server on a private port and private data. Nothing touches the live servers.
Checks: every POST reached the server with its whole body (project create, a 200 KB body, project switch, settings, drive assign/choose, folder chooser route, /_native/shell), answers equal a direct HTTP call.
Prints the PROBE JSON (what the Go handler received per request) so a failing run shows the cause. Not collected by pytest. Needs macOS + go + the Wails module in the Go cache.
usage: DIT_VENV_PY=<server python> python3 tests/native_post_probe.py            (BEFORE=1 only prints, never fails: used to prove the cause on an unfixed tree)"""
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


def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        return 200, json.loads(urllib.request.urlopen(r, timeout=30).read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


os.makedirs(SANDBOX, exist_ok=True)
root = tempfile.mkdtemp(prefix="npp-", dir=SANDBOX)
imgs = Imgs(os.path.join(root, "img"))
py = os.environ.get("DIT_VENV_PY", SB + "/av-venv/bin/python")
env = dict(os.environ, HOME=root, DIT_RESERVE_GB="0", DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1", DIT_ROLE="primary", DIT_STATE_DIR=os.path.join(root, "state"), DIT_DATA=os.path.join(root, "data"),
           DIT_VOLUMES=imgs.vols, DIT_PORT=str(PORT), DIT_BIND_TAILNET="0", DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = None
try:
    app_dir = os.path.join(HERE, "..", "app")
    exe = os.path.join(root, "probe-app")
    b = subprocess.run(["go", "build", "-tags", "production nativeprobe", "-o", exe, "."], cwd=app_dir, capture_output=True, text=True,
                       env=dict(os.environ, CGO_LDFLAGS="-framework UniformTypeIdentifiers -mmacosx-version-min=11.0", GOFLAGS="-mod=mod", GOPROXY="off"))
    ok("probe app builds", b.returncode == 0, b.stderr[-800:])
    if b.returncode:
        sys.exit(1)
    srv = subprocess.Popen([py, os.path.join(HERE, "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
    wait_for(lambda: srv.poll() is None and call("GET", "/health")[1].get("ok"), 60, what="server")
    penv = dict(os.environ, HOME=root, DIT_APP_PORT=str(PORT), DIT_APP_NO_LAUNCHD="1", DIT_NO_GUI_OPEN="1")
    p = subprocess.run([exe, "--native-probe"], env=penv, capture_output=True, text=True, timeout=120)
    line = [l for l in p.stdout.splitlines() if l.startswith("{")][-1:] or ["{}"]
    P = json.loads(line[0]); print("PROBE", json.dumps(P)[:4000])
    R = (P.get("result") or {}); S = R.get("steps", {})
    ok("page ran in the native scheme (not http)", R.get("scheme", "").startswith(("http", "wails")) and R.get("scheme") not in ("http:", "https:"), R.get("scheme"))
    rec = {(r["method"], r["path"]): r for r in P.get("received", [])}
    pr = rec.get(("POST", "/api/project"), {})
    print("HANDLER SAW for POST /api/project:", pr)
    names = [x["name"] for x in call("GET", "/projects")[1].get("projects", [])]
    ok("project create: the server got the name", "2026-11-PROBE" in names and (S.get("create", {}).get("status") == 200), "server projects=%s step=%s" % (names, S.get("create")))
    ok("project create with a 200 KB body reached the server", "2026-11-PROBE-BIG" in names, S.get("createBig"))
    pid = (S.get("create", {}).get("j") or {}).get("id")
    cur = call("GET", "/state")[1].get("project") or {}
    ok("project switch (active) reached the server", pid is not None and cur.get("id") == pid, "active=%s want=%s step=%s" % (cur.get("id"), pid, S.get("active")))
    ok("settings reached the server (auto_open_day was true, the window set it false)", (call("GET", "/state")[1].get("settings") or {}).get("auto_open_day") is False, "step=%s" % S.get("setting"))
    for nm, path, body in (("drive assign", "/drive/assign", {"drive_id": 999999, "project_id": pid if pid is not None else 1, "role": "A"}), ("drive role choose", "/drives/nosuchdrive/choose", {"role": "A"}), ("folder chooser route", "/fs/choose", {"start": "/tmp"})):
        st, j = call("POST", path, body)
        key = {"drive assign": "assign", "drive role choose": "choose", "folder chooser route": "fschoose"}[nm]
        got = S.get(key, {})
        ok(nm + ": the server read the same body as a direct call (same status + answer)", got.get("status") == st and json.dumps(got.get("j"), sort_keys=True) == json.dumps(j, sort_keys=True), "native=%s direct=%s" % (got, (st, j)))
    ok("/_native/shell reads its body in the window (reveal of a file nobody granted is refused BY NAME)", "not opened or saved" in json.dumps(S.get("shell")), S.get("shell"))
    ok("every POST had a body the handler could read (bytes > 0)", all(r["body_bytes"] > 0 for r in P.get("received", []) if r["path"].startswith("/api/") and r["path"] != "/api/projects"), json.dumps(P.get("received"))[:600])
finally:
    if srv and srv.poll() is None:
        srv.terminate()
        try: srv.wait(10)
        except Exception: srv.kill()
bad = [k for k, v in T.items() if not v]
print("\n%d checks, %d failed. headless browsers: 0 (hidden WKWebView, one instance)" % (len(T), len(bad)))
sys.exit(0 if (INFO_ONLY or not bad) else 1)
