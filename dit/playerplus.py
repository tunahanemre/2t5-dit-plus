"""2T5 Player+ service side: the private player-only boot, the route allow-list and the shell handshake (shape borrowed from dit/syncplus.py).

Player+ starts its own copy of this server with DIT_PLAYER_ONLY=1 (and DIT_STANDALONE_APP=1). Everything outside the allow-list answers 404: no hub, no volume watcher, no offload, no card
formatting, no drive eject, no replication, no tailnet. What stays is /api/standalone/* (opening files, playing, frames, sound, exports) and the two RAW decoder installs.
The Finder default-handler switch (/api/standalone/finder-open) is refused: it belongs to DIT+'s embedded Player and would move a file-type default that Player+ never asked for.
"""
from __future__ import annotations
import json, logging, os, re, secrets, threading, time

from . import appfence, config, standalone

log = logging.getLogger("dit.playerplus")

PROTOCOL = "player-1"
SETUP_OK = ("redline", "art_cmd")                          # the only installs this app does: the two decoders (Rosetta and Command Line Tools are only reported)
_SETUP_RX = re.compile(r"^/api/setup/deps/([a-z0-9_]+)/install$")
STATIC_NO = {"index.html", "calc.html", "sync-plus.html", "m.html", "ready.html"}      # pages of the other apps: the Player's own page is standalone.html

NONCE = None
PARENT_EXIT = lambda: os._exit(0)                           # tests replace it


def folder():
    d = os.environ.get("DIT_STANDALONE_DIR")
    if not d:
        raise RuntimeError("DIT_STANDALONE_DIR is not set")
    return d


def appdir(*a):
    return os.path.join(folder(), *a)


def assert_fenced():
    appfence.fence(folder(), "Player+")
    appfence.scope_decoders(folder())


def route_ok(method, path):
    """True when this service answers `path` at all in player-only mode (everything else is a 404 before any handler runs)."""
    if path == "/api/health" or (method == "GET" and path in ("/api/about", "/api/about/notice")):
        return True
    if path.startswith("/api/standalone/"):
        return path.rstrip("/") != "/api/standalone/finder-open"
    if method == "GET":
        return path in ("/api/setup/deps", "/api/setup/gates")
    if method == "POST":
        m = _SETUP_RX.match(path)
        return bool(m) and m.group(1) in SETUP_OK
    return False


def static_ok(path):
    return os.path.basename(path) not in STATIC_NO and path != "/sw.js" and not path.startswith("/m/")


def _write_private(path, data):
    tmp = path + ".tmp-%d" % os.getpid()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(data)
    os.rename(tmp, path)


def start(port):
    """Server start: the standalone token (dit/standalone.py writes standalone.token, 0600), a nonce and our own pid file, the parent watcher. Returns the token."""
    global NONCE
    tok = standalone.start(port)
    NONCE = secrets.token_hex(8)
    _write_private(appdir("player-plus.pid"), json.dumps({"pid": os.getpid(), "ppid": os.getppid(), "nonce": NONCE, "port": int(port), "protocol": PROTOCOL, "started": int(time.time())}))
    pp = os.environ.get("DIT_PARENT_PID")
    if pp and pp.isdigit():
        threading.Thread(target=_watch_parent, args=(int(pp), os.getppid()), daemon=True, name="pp-parent").start()
    return tok


def cleanup():
    for n in ("standalone.token", "standalone.port", "player-plus.pid"):
        try:
            os.unlink(appdir(n))
        except OSError:
            pass


def _watch_parent(pid, ppid0):
    """The child exits by itself when its parent dies (polled every 2 s): no orphan service survives a crashed shell."""
    while True:
        time.sleep(2.0)
        alive = True
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            alive = False
        except PermissionError:
            pass
        if not alive or os.getppid() != ppid0:
            cleanup()
            PARENT_EXIT()
            return


def build_stamp():
    try:
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "BUILD")) as f:
            return f.read().strip()[:120]
    except OSError:
        return ""


def health(ready):
    return {"ok": bool(ready), "player_only": True, "protocol": PROTOCOL, "nonce": NONCE, "build": build_stamp(), "pid": os.getpid(), "ppid": os.getppid()}


class StubHub:
    """All the proxy / decoder worker asks of a hub: nothing is copying, there are no volumes."""
    live = True
    running: dict = {}
    vols: dict = {}


def start_worker():
    """The job worker that runs a decoder install (a `setup` job). A minimal Worker on a stub hub: it is never fed a copy, a dailies job or a card."""
    from . import dailies
    w = dailies.Worker(StubHub())
    w.start()
    return w
