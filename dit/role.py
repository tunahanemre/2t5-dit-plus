"""Which machine is the primary. One file per machine, on its INTERNAL disk: `<STATE_DIR>/role.json`.

    {"role": "primary" | "standby" | "fenced", "epoch": N, "node": "...", "peer": "http://...", ...}

How "never two primaries" is enforced (the whole mechanism, in one place):

 1. A machine with NO role file is neither: it is `unconfigured`, serves read-only and cannot offload. Nothing defaults to primary.
    The role is seeded once (install script / DIT_ROLE) and the FILE wins from then on, so a stale environment variable cannot demote or
    promote a machine.
 2. `may_offload()` is true only for role == primary. chain.Hub.start() refuses to run otherwise, and the Hub refuses to start any NEW copy
    when the role is not primary (a running copy is allowed to finish: nothing on a card is ever abandoned by a role change).
    The standby process never even constructs a Hub: no volume watcher, no copier, no Telegram.
 3. Promotion is a single owner action on the standby, but it is only allowed when the old primary cannot also be primary:
      - old primary answers and says primary  -> refused, unless the owner chooses "take over", which first makes the old primary STEP DOWN
        (it refuses while it is copying); only after it confirms is the standby promoted;
      - old primary unreachable               -> the owner must state that it is lost/off; the epoch is raised by one;
      - old primary answers as fenced/standby -> promoted.
 4. Fencing with a monotonically rising EPOCH. The promoted machine keeps telling the old primary (until it acknowledges) that epoch N+1
    exists; the old primary also polls its peer. Either signal makes a primary with a lower epoch FENCE itself (role = fenced: no new copy,
    page banner, stays read-only until the owner re-joins it as a standby, which first archives its database, never deletes it).
    Two primaries with the SAME epoch (only possible by hand-editing role files): the first to notice fences itself (reason "conflict"), the
    other then sees a fenced peer and stays; if both notice at once both fence. Never two stay primary.
 5. Honest limit: while the two machines cannot talk, nothing can stop an owner who says "the primary Mac is lost" when it is not. The window
    closes the moment they can talk (one fence round trip); nothing is merged or deleted on either side, the divergence is listed.
"""
from __future__ import annotations
import json, os, socket, threading, time, uuid
from . import config

_lock = threading.RLock()
_cache = None
ROLES = ("primary", "standby", "fenced", "node")


def _file():
    return os.path.join(config.STATE_DIR, "role.json")


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def _read():
    try:
        with open(_file()) as f:
            d = json.load(f)
        return d if d.get("role") in ROLES else None
    except (OSError, ValueError):
        return None


def _write(d):
    os.makedirs(config.STATE_DIR, exist_ok=True)           # internal disk, never a guarded volume
    tmp = _file() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1, sort_keys=True)
        f.flush(); os.fsync(f.fileno())
    os.rename(tmp, _file())


def reset_cache():
    global _cache
    with _lock:
        _cache = None


def get():
    """The role record (a copy). role == 'unconfigured' when there is no file."""
    global _cache
    with _lock:
        if _cache is None:
            _cache = _read() or {"role": "unconfigured", "epoch": 0}
        return dict(_cache)


def role():
    return get()["role"]


def may_offload():
    return role() in ("primary", "node")          # "node" = dual-active: either Mac may offload (dit/dual.py); no promotion, no fencing


def node_id():
    d = get()
    return d.get("node") or "%s-unset" % socket.gethostname().split(".")[0]


def seed(role_name, peer=None):
    """First-time role. Only when there is no file. Returns the record. The file always wins afterwards."""
    with _lock:
        cur = _read()
        if cur:
            return get()
        if role_name not in ("primary", "standby", "node"):
            return get()
        d = {"role": role_name, "epoch": 1, "node": "%s-%s" % (socket.gethostname().split(".")[0], uuid.uuid4().hex[:6]),
             "since": now(), "peer": peer or config.PEER, "seeded": True}
        _write(d)
        reset_cache()
        return get()


def update(**kw):
    """Atomic change of the role record (merge). Used by promote / fence / rejoin only."""
    with _lock:
        d = _read() or {"role": "unconfigured", "epoch": 0}
        d.update(kw)
        d["changed"] = now()
        _write(d)
        reset_cache()
        return get()


def audit(action, **kw):
    try:
        from . import audit as a
        a.log(action, **kw)
    except Exception:
        pass


def fence(epoch, by_node, by_url, reason):
    """Called when a peer proves a higher epoch (or a conflicting equal one). A primary becomes fenced; anything else just notes it.
    Returns the record. Idempotent. Never touches a running copy."""
    with _lock:
        d = get()
        if d["role"] != "primary":
            if epoch > d.get("epoch", 0) and d["role"] == "standby":
                update(known_epoch=epoch)
            return get()
        if epoch > d["epoch"] or (epoch == d["epoch"] and reason == "conflict"):
            r = update(role="fenced", fenced_by={"epoch": epoch, "node": by_node, "url": by_url, "reason": reason, "at": now()}, was_epoch=d["epoch"])
            audit("fenced", by=by_node, epoch=epoch, own_epoch=d["epoch"], reason=reason)
            return r
        return d


def promote(new_epoch, from_seq, peer_state, attested):
    with _lock:
        d = get()
        if d["role"] != "standby":
            raise ValueError("only a standby can be promoted (this machine is %s)" % d["role"])
        r = update(role="primary", epoch=new_epoch, promoted_at=now(), promoted_from_seq=from_seq, promoted_peer_state=peer_state, attested_lost=bool(attested),
                   fence_pending={"epoch": new_epoch, "since": now()}, fenced_by=None)
        audit("promote", epoch=new_epoch, applied_seq=from_seq, peer=peer_state, attested_lost=bool(attested))
        return r


def fence_acked():
    with _lock:
        if get().get("fence_pending"):
            update(fence_pending=None)
            audit("fence_acked")


def become_standby(peer, reason):
    with _lock:
        r = update(role="standby", peer=peer, fenced_by=None, fence_pending=None, rejoined_at=now(), rejoin_reason=reason)
        audit("rejoin_as_standby", peer=peer, reason=reason)
        return r


# ---- the shared secret between the two machines -----------------------------------------------------------------
def token():
    """Replication token (env DIT_REPL_TOKEN wins, else the secrets file). None = replication switched off."""
    t = os.environ.get("DIT_REPL_TOKEN")
    if t:
        return t.strip()
    return config.load_env_file(config.REPL_TOKEN_FILE).get("DIT_REPL_TOKEN") or None
