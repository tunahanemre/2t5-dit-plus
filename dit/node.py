"""This Mac's identity in a dual-active pair. One file on the INTERNAL disk: `<STATE_DIR>/node.json`.

    {"slot": 0 | 1 | ..., "uuid": "...", "name": "...", "hwid": "...", "peer": "http://...", "recovering": bool, "recovery": "none|asked|running|done"}

* `slot` is the id range this Mac owns: id = slot << 40 | counter (see dual.py). The Mac that already holds the history is slot 0 so its existing ids stay unchanged.
* `recovering` is true from the moment a node file is first written until the first contact with the other Mac settles who this is
  (never seen before = a new slot, or a wiped/reinstalled Mac that restores its rows). While it is true the allocator hands out ids from
  the RECOVERY sub-range (slot << 40 | 2^39 | n), which an earlier install can never have used, so an offload never waits for the other Mac.
* No node file = not a node: the old primary / standby machinery is untouched (rollback path).
"""
from __future__ import annotations
import hashlib, json, os, socket, threading, time, uuid
from . import config

_lock = threading.RLock()
_cache = None
SLOT_BITS = 40
SUB = 1 << 39                      # the recovery sub-range starts here, inside the slot


def _file():
    return os.path.join(config.STATE_DIR, "node.json")


def reset_cache():
    global _cache
    with _lock:
        _cache = None


def _read():
    try:
        with open(_file()) as f:
            d = json.load(f)
        return d if isinstance(d.get("slot"), int) else None
    except (OSError, ValueError):
        return None


def _write(d):
    os.makedirs(config.STATE_DIR, exist_ok=True)           # internal disk, never a guarded volume
    tmp = _file() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1, sort_keys=True)
        f.flush(); os.fsync(f.fileno())
    os.rename(tmp, _file())


def get():
    global _cache
    with _lock:
        if _cache is None:
            _cache = _read() or {}
        return dict(_cache)


def configured():
    return isinstance(get().get("slot"), int)


def slot():
    """This Mac's slot, or -1 when it is not a node (then nothing in the id / sync layer is active)."""
    s = get().get("slot")
    return s if isinstance(s, int) else -1


def hwid():
    try:
        return hashlib.sha1(("%s|%s" % (socket.gethostname(), uuid.getnode())).encode()).hexdigest()[:12]
    except Exception:
        return "unknown"


_GENERIC = {"", "mac", "macbook", "localhost", "macbook-pro", "macbook-air", "imac", "mac-mini", "macmini", "mac-studio"}


def default_name(host=None, model=None):
    """A name a person can tell apart on the link bar ('Synced with Mac Studio'). The host name is used when it is specific (a named host); a generic one
    ('Mac', 'localhost', a bare model name) is replaced by the model family when the Mac says it (review sync-9)."""
    h = (host if host is not None else socket.gethostname()).split(".")[0]
    if h.strip().lower() not in _GENERIC:
        return h
    try:
        m = model if model is not None else __import__("subprocess").run(["/usr/sbin/sysctl", "-n", "hw.model"], capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:
        m = ""
    for pre, nm in (("MacBookPro", "MacBook Pro"), ("MacBookAir", "MacBook Air"), ("MacBook", "MacBook"), ("Macmini", "Mac mini"), ("MacStudio", "Mac Studio"), ("iMac", "iMac"), ("MacPro", "Mac Pro")):
        if m.startswith(pre):
            return nm
    return h or "This Mac"


def seed(slot_no, name=None, peer=None, recovering=True):
    """First-time identity. Only when there is no file; the file wins afterwards."""
    with _lock:
        if _read():
            reset_cache()
            return get()
        d = {"slot": int(slot_no), "uuid": uuid.uuid4().hex, "name": name or default_name(), "hwid": hwid(),
             "peer": peer or config.PEER, "recovering": bool(recovering), "recovery": "none", "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
        _write(d)
        reset_cache()
        return get()


def update(**kw):
    with _lock:
        d = _read() or get()
        d.update(kw)
        _write(d)
        reset_cache()
        return get()


_cname = {"v": None, "done": False}


def computer_name():
    """The macOS Computer Name (System Settings > General > Sharing), read once with `scutil --get ComputerName` and kept for the life of the process.
    Never written: the app only reads it. None when it cannot be read (not a Mac, no scutil)."""
    with _lock:
        if not _cname["done"]:
            _cname["done"] = True
            try:
                out = __import__("subprocess").run(["/usr/sbin/scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=3, stdin=__import__("subprocess").DEVNULL).stdout.strip()
                _cname["v"] = out or None
            except Exception:
                _cname["v"] = None
        return _cname["v"]


def display_name():
    """The name shown for THIS Mac: the one the person typed in the app, else the macOS Computer Name, else the stored node name."""
    n = get()
    return (n.get("display_name") or "").strip() or computer_name() or n.get("name") or "This Mac"


def set_display_name(name):
    """The app's own name for this Mac (never the macOS Computer Name). Empty resets to the Computer Name. Returns the name now shown.
    name_at is the time of the edit: another Mac that sees two answers for the same Mac keeps the newer one."""
    s = " ".join(str(name or "").split())[:32]
    update(display_name=s or None, name_at=time.time())
    return display_name()


def new_uuid():
    """The one-time 'this is a new install of this slot' choice: a fresh uuid, same slot, recovery sub-range again."""
    return update(uuid=uuid.uuid4().hex, recovering=True, recovery="none", hwid=hwid())


def id_range():
    """[lo, hi) the allocator draws from right now."""
    s = slot()
    if s < 0:
        return (1, 1 << 62)
    base = s << SLOT_BITS
    if get().get("recovering"):
        return (base + SUB, base + (1 << SLOT_BITS))
    return (max(base, 1), base + SUB)


def slot_of(id_):
    return int(id_) >> SLOT_BITS
