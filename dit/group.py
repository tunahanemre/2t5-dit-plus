"""Single-machine mode and groups of N machines (the maintainer, 2026-11-07).

First launch = SINGLE-MACHINE mode: nothing to join, nothing synced, slot 0. Turning it into a GROUP is one click; machines join with a one-time
code (typed or scanned as a QR): single use, time limited, the slot is assigned on join. Members can be revoked and the group secret rotated.
Requests between members are signed (HMAC-SHA256 over method, path, time, body hash, sender and receiver) with a PAIR key: one key per pair of
members, derived from a master that only the keeper (the machine that made the group) holds. A member holds only the keys of its own pairs, so
it can never sign as another member, and a revoked member (revoke also rotates) cannot fetch new keys. The shared bearer token is not used. No cloud anywhere: members reach each other over Tailscale, the LAN or a phone hotspot, by the address they
registered. A machine that has worked alone for months can join later: its own rows keep their ids (its slot is assigned from the group's
free slots; rows authored under a slot the group already gave to someone else are renumbered by the existing slot-reuse recovery in dual.py,
never merged silently).
"""
from __future__ import annotations
import base64, hashlib, hmac, json, logging, os, secrets, threading, time
from . import config, db, node, audit

log = logging.getLogger("dit.group")

SCHEMA = """
CREATE TABLE IF NOT EXISTS grp_meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS grp_member(slot INTEGER PRIMARY KEY, uuid TEXT NOT NULL, name TEXT, url TEXT, joined TEXT NOT NULL, revoked_at TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS grp_pairkey(peer INTEGER NOT NULL, epoch INTEGER NOT NULL, key TEXT NOT NULL, PRIMARY KEY(peer, epoch));
CREATE TABLE IF NOT EXISTS grp_master(epoch INTEGER PRIMARY KEY, secret TEXT NOT NULL, retired_at REAL);
CREATE TABLE IF NOT EXISTS grp_code(code_hash TEXT PRIMARY KEY, created REAL NOT NULL, expires REAL NOT NULL, used_by INTEGER, used_at REAL, made_by TEXT);
"""
CODE_TTL = 600
SKEW = 120
PREV_GRACE = 30 * 86400          # after a rotate a member that was away may still ask the KEEPER for its new keys with its old pair key (30 days); no other route accepts an old epoch
_nonces = {}
_nonce_lock = threading.Lock()
_BOOT = time.time()              # a request stamped before this process started is refused: a captured request cannot be replayed after a restart (audit L1)


class Refused(Exception):
    pass


class Stale(Refused):
    """The RECEIVER is on an older key epoch than the sender: it must re-key (it does so on its own next contact)."""


_ensured = None


def ensure():
    global _ensured
    if _ensured != db._path:                      # once per database file, not on every read
        with db._wlock:                           # schema creation takes the same write lock as every other writer (audit L8)
            db.conn().executescript(SCHEMA)
            if "wrap_key" not in [r[1] for r in db.conn().execute("PRAGMA table_info(grp_code)").fetchall()]:
                db.conn().execute("ALTER TABLE grp_code ADD COLUMN wrap_key TEXT")        # the join code's wrapping key (derived, never the code itself)
        _ensured = db._path
        _migrate_legacy()


def _get(k, d=None):
    ensure()
    r = db.one("SELECT v FROM grp_meta WHERE k=?", (k,))
    return r["v"] if r else d


def _set(k, v):
    ensure()
    db.run("INSERT INTO grp_meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))


def mode():
    return _get("mode", "single")


def start_single():
    """First launch. Idempotent. Slot 0 is this machine; nothing is shared with anyone."""
    ensure()
    if _get("mode") is None:
        _set("mode", "single"); _set("created", time.strftime("%Y-%m-%dT%H:%M:%S"))
        audit.log("group_single_mode")
    return state()


def state():
    ensure()
    m = _get("mode", "single")
    members = db.q("SELECT slot,uuid,name,url,joined,revoked_at,last_seen FROM grp_member ORDER BY slot")
    return {"mode": m, "group_id": _get("group_id"), "epoch": int(_get("epoch", 0)), "members": members, "this_slot": node.slot() if node.configured() else 0,
            "codes_open": db.one("SELECT COUNT(*) n FROM grp_code WHERE used_at IS NULL AND expires>?", (time.time(),))["n"]}


def make_group(name=None, url=None):
    """Single -> group: this machine becomes member 0 and the keeper: it alone holds the master secret the pair keys are derived from."""
    start_single()
    if mode() == "group":
        return state()
    _set("mode", "group"); _set("group_id", secrets.token_hex(6)); _set("secret", secrets.token_hex(32)); _set("epoch", 1)
    n = node.get() if node.configured() else {"uuid": "single-" + secrets.token_hex(4), "name": name}
    me = node.slot() if node.configured() else 0
    _set("my_slot", me); _set("keeper_slot", me)
    db.run("INSERT INTO grp_member(slot,uuid,name,url,joined) VALUES(?,?,?,?,?)", (me, n.get("uuid"), name or n.get("name") or "this machine", url, time.strftime("%Y-%m-%dT%H:%M:%S")))
    _set("key_design", "pair1")
    audit.log("group_created", group=_get("group_id"))
    return state()


def _h(s):
    return hashlib.sha256(s.encode()).hexdigest()


def keeper_slot():
    return int(_get("keeper_slot", 0) or 0)


def is_keeper():
    return mode() == "group" and my_slot() == keeper_slot() and _get("secret") is not None


def _derive(master_hex, a, b):
    lo, hi = sorted((int(a), int(b)))
    return hmac.new(bytes.fromhex(master_hex), ("pair:%d:%d" % (lo, hi)).encode(), hashlib.sha256).hexdigest()


def _master_for(ep):
    """Keeper only: the master of an epoch (the current one, or a retired one inside the grace)."""
    if ep == epoch():
        return _get("secret")
    r = db.one("SELECT secret, retired_at FROM grp_master WHERE epoch=?", (int(ep),))
    if r and (r["retired_at"] or 0) > time.time() - PREV_GRACE:
        return r["secret"]
    return None


def _migrate_legacy():
    """A group made by the first dual-active build had ONE shared secret on every member. A non-keeper keeps only its pair key with the keeper (derived once
    from that secret) and drops the secret itself. The KEEPER rotates once on its first start with this design (unless it already rotated under it), so every
    pair key is fresh and nobody who held the old shared secret can derive one (audit N3). `key_design=pair1` marks a group that is done."""
    try:
        if _get("mode") != "group" or _get("key_design") == "pair1":
            return
        me, k = int(_get("my_slot", 0) or 0), int(_get("keeper_slot", 0) or 0)
        if me != k:
            if _get("secret") is not None:
                ep = int(_get("epoch", 1) or 1)
                db.run("INSERT OR REPLACE INTO grp_pairkey(peer,epoch,key) VALUES(?,?,?)", (k, ep, _derive(_get("secret"), me, k)))
                db.run("UPDATE grp_meta SET v=NULL WHERE k IN ('secret','prev_secret')")
            _set("key_design", "pair1")
            return
        if _get("secret") is None:
            return
        if _get("rotated_at") is None:
            rotate()
        _set("key_design", "pair1")
    except Exception:
        pass


_fetch_last = {}


def pair_key(peer, ep=None, fetch=True):
    """The key shared with one other member, at an epoch (default: the current one). The keeper derives it; a member holds its own pairs and asks the
    keeper once for a pair it does not hold yet."""
    peer = int(peer); ep = int(ep or epoch())
    if is_keeper():
        m = _master_for(ep)
        if not m:
            raise Refused("no key for epoch %d" % ep)
        return _derive(m, my_slot(), peer)
    r = db.one("SELECT key FROM grp_pairkey WHERE peer=? AND epoch=?", (peer, ep))
    if r:
        return r["key"]
    if fetch and peer != keeper_slot():
        with _nonce_lock:                                   # at most one ask of the keeper per member per 30 s: an unsigned caller naming a valid slot cannot pin handler threads (audit N7)
            if time.time() - _fetch_last.get(peer, 0) < 30:
                raise Refused("no key for member %d yet" % peer)
            _fetch_last[peer] = time.time()
        fetch_pair(peer)
        r = db.one("SELECT key FROM grp_pairkey WHERE peer=? AND epoch=?", (peer, ep))
        if r:
            return r["key"]
    raise Refused("no key for member %d yet" % peer)


def invite(who="owner", ttl=CODE_TTL, url=None):
    """A join code: 20 characters in 5 groups, single use, expires. Only its hash is kept. Returns the code and the text a QR carries."""
    if mode() != "group":
        raise Refused("make this machine a group first")
    if not is_keeper():
        raise Refused("only the machine that made the group (slot %s) can invite" % keeper_slot())
    raw = secrets.token_hex(10).upper()
    code = "-".join(raw[i:i + 4] for i in range(0, 20, 4))
    db.run("INSERT INTO grp_code(code_hash,created,expires,made_by,wrap_key) VALUES(?,?,?,?,?)", (_h(code), time.time(), time.time() + ttl, who, wrap_key_of(code)))
    audit.log("group_invite", by=who, ttl=ttl)
    payload = "dit-join://%s?c=%s&g=%s%s" % ((url or "").replace("http://", "").replace("https://", ""), code, _get("group_id"), "")
    return {"code": code, "expires_in": ttl, "qr_text": payload, "qr_svg": qr_svg(payload)}


def _stream(code, n):
    out, i = b"", 0
    while len(out) < n:
        out += hashlib.sha256(("%s|%d" % (code, i)).encode()).digest(); i += 1
    return out[:n]


def wrap_key_of(code):
    """The key that carries the pair keys, derived from the code. The code itself is never sent: the joiner sends only code_id (a hash) and a proof."""
    return hashlib.sha256(("dit-join-wrap|" + code.strip().upper()).encode()).hexdigest()


def code_id_of(code):
    return _h(code.strip().upper())


def join_proof(wrap_key, uuid):
    """Proves the joiner knows the code without sending it (the keeper stored the wrapping key at invite time)."""
    return hmac.new(bytes.fromhex(wrap_key), ("join|%s" % uuid).encode(), hashlib.sha256).hexdigest()


def wrap(secret_hex, code, key=None):
    """The wrapping key (derived from the one-time code, which is never sent) carries a secret to the other machine, so a passive listener cannot read it."""
    b = bytes.fromhex(secret_hex)
    nonce = secrets.token_bytes(16)                       # a fresh nonce per wrapped key: no two blobs share a keystream (v1 reused one, so XORing two blobs gave the XOR of two keys)
    ks = _stream("%s|%s" % (key or wrap_key_of(code), nonce.hex()), len(b))
    ct = bytes(x ^ y for x, y in zip(b, ks))
    return WRAP_V3 + base64.b64encode(nonce + ct + _wrap_tag(key or wrap_key_of(code), nonce, ct)).decode()


WRAP_V2 = "v2."
WRAP_V3 = "v3."                                        # v2 + a MAC: flipped bits in transit are refused, not stored as a wrong key (XOR alone is malleable)


def _wrap_tag(wk, nonce, ct):
    mk = hashlib.sha256(("dit-wrap-mac|%s" % wk).encode()).digest()
    return hmac.new(mk, nonce + ct, hashlib.sha256).digest()


def unwrap(blob, code):
    if isinstance(blob, str) and blob.startswith(WRAP_V3):
        raw = base64.b64decode(blob[len(WRAP_V3):])
        if len(raw) < 16 + 32:
            raise ValueError("the wrapped key is damaged")
        nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
        wk = wrap_key_of(code)
        if not hmac.compare_digest(tag, _wrap_tag(wk, nonce, ct)):
            raise ValueError("the wrapped key does not check out (damaged in transit, or the wrong code)")
        return bytes(x ^ y for x, y in zip(ct, _stream("%s|%s" % (wk, nonce.hex()), len(ct)))).hex()
    if isinstance(blob, str) and blob.startswith(WRAP_V2):
        raw = base64.b64decode(blob[len(WRAP_V2):])
        nonce, b = raw[:16], raw[16:]
        return bytes(x ^ y for x, y in zip(b, _stream("%s|%s" % (wrap_key_of(code), nonce.hex()), len(b)))).hex()
    b = base64.b64decode(blob)                           # v1 (an older Mac that has not updated yet)
    return bytes(x ^ y for x, y in zip(b, _stream(wrap_key_of(code), len(b)))).hex()


SLOT_LIMIT = 2 ** 22                                                           # the id range per node is slot << 40 (dual.py): a slot beyond this would overflow it


def member_url_ok(url):
    """A member address a PEER hands us is stored only when it is plain http to a tailnet (100.64.0.0/10), private / local address or a name from DIT_HOST_SUFFIXES
    (.local, a VPN host suffix ...), with a numeric port. Scheme-less 'host:port' (how members register themselves) is read as http."""
    import ipaddress, urllib.parse
    if not isinstance(url, str) or not url.strip() or len(url) > 300:
        return False
    u = url.strip()
    try:
        p = urllib.parse.urlparse(u if "://" in u else "http://" + u)
        port = p.port
        host = p.hostname or ""
    except ValueError:
        return False
    if p.scheme != "http" or not host or port is None or not 0 < port < 65536 or p.username is not None or p.password is not None or p.path not in ("", "/") or p.query or p.fragment:
        return False
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return config.host_name_ok(host)


def join_request(code, uuid, name, url=None, now=None, want_slot=None, code_id=None, proof=None):
    """Runs on the keeper. Accepts a valid unused unexpired code exactly once (claimed in ONE transaction: concurrent redeemers cannot both win); assigns the
    next free slot. -> what the joiner needs: its pair keys with every current member, carried under the code."""
    if not is_keeper():
        raise Refused("only the machine that made the group (slot %s) accepts joins" % keeper_slot())
    now = now or time.time()
    code = (code or "").strip().upper()
    if not code and not code_id:
        raise Refused("that code is not valid")
    if want_slot is not None and (type(want_slot) is not int or not 0 <= want_slot < SLOT_LIMIT):
        raise Refused("the slot asked for is not valid")                      # before the code is claimed: a bad request must not burn a good code
    if url is not None and not member_url_ok(url):
        raise Refused("the address given is not a tailnet or local network address with a port")
    row = db.one("SELECT * FROM grp_code WHERE code_hash=?", (_h(code) if code else str(code_id),))
    if not row:
        audit.log("group_join_refused", reason="unknown code", name=name); raise Refused("that code is not valid")
    wk = row["wrap_key"] or (wrap_key_of(code) if code else None)
    if wk is None:
        raise Refused("that code was made by an older version: ask for a new one")
    if not code and not hmac.compare_digest(str(proof or "").encode("utf-8", "replace"), str(join_proof(wk, uuid)).encode("utf-8", "replace")):
        audit.log("group_join_refused", reason="bad proof", name=name); raise Refused("that code is not valid")
    if row["used_at"] is not None:
        audit.log("group_join_refused", reason="code already used", name=name); raise Refused("that code was already used")
    if row["expires"] < now:
        audit.log("group_join_refused", reason="code expired", name=name); raise Refused("that code has expired: ask for a new one")
    if db.one("SELECT 1 FROM grp_member WHERE uuid=? AND revoked_at IS NULL", (uuid,)):
        raise Refused("this machine is already a member")

    def claim(c):
        cur = c.execute("UPDATE grp_code SET used_at=? WHERE code_hash=? AND used_at IS NULL AND expires>=?", (now, row["code_hash"], now))
        if cur.rowcount != 1:
            return None                                                         # somebody else claimed it a moment ago
        sl = c.execute("SELECT COALESCE(MAX(slot),-1)+1 s FROM grp_member").fetchone()["s"]
        if want_slot is not None and not c.execute("SELECT 1 FROM grp_member WHERE slot=?", (int(want_slot),)).fetchone():
            sl = int(want_slot)                              # a machine that already holds history keeps the slot its rows were written under
        c.execute("INSERT INTO grp_member(slot,uuid,name,url,joined) VALUES(?,?,?,?,?)", (sl, uuid, name, url, time.strftime("%Y-%m-%dT%H:%M:%S")))
        c.execute("UPDATE grp_code SET used_by=? WHERE code_hash=?", (sl, row["code_hash"]))
        return sl
    slot = db.tx(claim)
    if slot is None:
        audit.log("group_join_refused", reason="code already used (race)", name=name); raise Refused("that code was already used")
    audit.log("group_join", slot=slot, name=name)
    keys = {str(m["slot"]): wrap(_derive(_get("secret"), slot, m["slot"]), code, key=wk) for m in db.q("SELECT slot FROM grp_member WHERE revoked_at IS NULL AND slot!=?", (slot,))}
    return {"slot": slot, "keeper_slot": keeper_slot(), "group_id": _get("group_id"), "epoch": epoch(), "keys": keys,
            "peers": [{"slot": m["slot"], "name": m["name"], "url": m["url"]} for m in db.q("SELECT * FROM grp_member WHERE revoked_at IS NULL AND slot!=?", (slot,))]}


def accept_join(resp, code, my_uuid, my_name, my_url=None):
    """Runs on the joiner with the keeper's answer: becomes a member under the assigned slot, holding only the keys of its own pairs."""
    ensure()
    if node.configured() and int(resp["slot"]) != node.slot():
        raise Refused("the group gave this Mac slot %s but its data was written under slot %s (that slot is taken in the group). Nothing was changed." % (resp["slot"], node.slot()))
    code = code.strip().upper()
    _set("mode", "group"); _set("group_id", resp["group_id"]); _set("epoch", resp["epoch"]); _set("my_slot", resp["slot"]); _set("keeper_slot", resp.get("keeper_slot", 0))
    db.run("UPDATE grp_meta SET v=NULL WHERE k IN ('secret','prev_secret')")
    for peer, blob in (resp.get("keys") or {}).items():
        db.run("INSERT OR REPLACE INTO grp_pairkey(peer,epoch,key) VALUES(?,?,?)", (int(peer), int(resp["epoch"]), unwrap(blob, code)))
    for p in resp.get("peers") or []:
        db.run("INSERT OR REPLACE INTO grp_member(slot,uuid,name,url,joined) VALUES(?,?,?,?,?)", (p["slot"], "peer-%d" % p["slot"], p["name"], p["url"], time.strftime("%Y-%m-%dT%H:%M:%S")))
    db.run("INSERT OR REPLACE INTO grp_member(slot,uuid,name,url,joined) VALUES(?,?,?,?,?)", (resp["slot"], my_uuid, my_name, my_url, time.strftime("%Y-%m-%dT%H:%M:%S")))
    audit.log("group_joined", slot=resp["slot"])
    return state()


def revoke(slot):
    """Revoke a member AND rotate: its keys stop working at once on every machine that has the revocation, and it cannot fetch the new keys."""
    m = db.one("SELECT * FROM grp_member WHERE slot=?", (int(slot),))
    if not m:
        raise KeyError("no such member")
    if not is_keeper():
        raise Refused("only the machine that made the group (slot %s) can revoke members" % keeper_slot())
    if m["slot"] == int(_get("my_slot", 0)):
        raise Refused("a machine cannot revoke itself; leave the group instead")
    db.run("UPDATE grp_member SET revoked_at=? WHERE slot=?", (time.strftime("%Y-%m-%dT%H:%M:%S"), int(slot)))
    audit.log("group_revoke", slot=int(slot))
    return rotate()


def rotate():
    """Keeper only: a new master, epoch + 1. Every pair key changes. Members re-key from the keeper over a request signed with their OLD pair key with it
    (accepted for PREV_GRACE, and only on that one route, and never for a revoked member)."""
    if not is_keeper():
        raise Refused("only the machine that made the group (slot %s) can rotate the keys" % keeper_slot())
    old, ep = _get("secret"), epoch()
    db.run("INSERT OR REPLACE INTO grp_master(epoch,secret,retired_at) VALUES(?,?,?)", (ep, old, time.time()))
    db.run("DELETE FROM grp_master WHERE retired_at<?", (time.time() - PREV_GRACE,))
    _set("secret", secrets.token_hex(32)); _set("epoch", ep + 1); _set("rotated_at", time.time())
    audit.log("group_rotate", epoch=_get("epoch"))
    return state()


def auto_rotate_due(now=None):
    """Scheduled rotation (setting group_rotate, OFF by default: then nothing rotates and keys never expire). Only the keeper rotates; the clock starts when the
    switch is first seen on (or at the last rotate), and stops when it is switched off. Returns True when it rotated."""
    if not db.get_setting("group_rotate") or not is_keeper():
        if _get("rotate_clock"):
            _set("rotate_clock", "")
        return False
    now = now or time.time()
    days = db.get_setting("group_rotate_days") or 30
    start = _get("rotate_clock")
    if not start:
        _set("rotate_clock", now); return False
    last = max(float(start), float(_get("rotated_at", 0) or 0))
    if now - last < float(days) * 86400:
        return False
    rotate(); _set("rotate_clock", now); audit.log("group_rotate_scheduled", days=days)
    return True


def epoch():
    return int(_get("epoch", 0) or 0)


def my_slot():
    return int(_get("my_slot", node.slot() if node.configured() else 0))


def enabled():
    """True when this machine is in a group (not single-machine mode) and holds its keys: node sync routes then accept SIGNED requests only."""
    try:
        if _get("mode", "single") != "group":
            return False
        return _get("secret") is not None or bool(db.one("SELECT 1 FROM grp_pairkey WHERE peer=? AND epoch=?", (keeper_slot(), epoch())))
    except Exception:
        return False


def slot_of_url(base):
    b = (base or "").rstrip("/").replace("http://", "").replace("https://", "")
    for m in db.q("SELECT slot,url FROM grp_member WHERE url IS NOT NULL AND url!=''"):
        if m["url"].rstrip("/").replace("http://", "").replace("https://", "") == b:
            return m["slot"]
    return None


def _msg(method, path, ts, nonce, body, frm, to):
    return "|".join((method.upper(), path, str(ts), nonce, hashlib.sha256(body or b"").hexdigest(), str(frm), str(to))).encode()


def sign(to_slot, method, path, body=b"", ts=None, as_slot=None, key_hex=None, epoch_no=None):
    """Headers for a request to member `to_slot`, signed with the pair key of (me, to_slot). `as_slot`/`key_hex` exist for tests and for the first re-key."""
    ts = int(ts or time.time())
    nonce = secrets.token_hex(8)
    me = my_slot() if as_slot is None else int(as_slot)
    ep = epoch() if epoch_no is None else int(epoch_no)
    key = key_hex or pair_key(to_slot, ep)
    return {"X-DIT-Group-Slot": str(me), "X-DIT-Group-To": str(int(to_slot)), "X-DIT-Group-Ts": str(ts), "X-DIT-Group-Nonce": nonce, "X-DIT-Group-Epoch": str(ep),
            "X-DIT-Group-Sig": hmac.new(bytes.fromhex(key), _msg(method, path, ts, nonce, body, me, to_slot), hashlib.sha256).hexdigest()}


def verify_ex(headers, method, path, body=b"", now=None, allow_old_epoch=False):
    """-> (member slot, epoch it was signed at), or raises Refused. Checks: addressed to this machine, sender exists and is not revoked, time within SKEW, nonce unused
    and the request is not older than this process, key epoch (an old epoch is refused except on the keeper's re-key route), signature with the PAIR key."""
    try:
        slot, ts, nonce, sig = int(headers["X-DIT-Group-Slot"]), int(headers["X-DIT-Group-Ts"]), headers["X-DIT-Group-Nonce"], headers["X-DIT-Group-Sig"]
        to = int(headers.get("X-DIT-Group-To") if headers.get("X-DIT-Group-To") is not None else -1)
    except (KeyError, ValueError, TypeError):
        raise Refused("unsigned request")
    if to != my_slot():
        raise Refused("this request was signed for a different member")
    m = db.one("SELECT * FROM grp_member WHERE slot=?", (slot,))
    if not m or m["revoked_at"]:
        raise Refused("this machine is not (or no longer) a member")
    now = now or time.time()
    if abs(now - ts) > SKEW:
        raise Refused("request time is too far from this machine's clock")
    if ts < _BOOT - 1:
        raise Refused("request is older than this process (possible replay)")
    try:
        ep = int(headers.get("X-DIT-Group-Epoch") or epoch())
    except ValueError:
        ep = epoch()
    mine = epoch()
    if ep > mine:
        raise Stale("the receiving Mac is on an older group key (epoch %d, sender %d): it re-keys on its own next contact" % (mine, ep))
    if ep < mine and not allow_old_epoch:
        raise Stale("the sender is on an older group key (epoch %d, here %d): it must re-key" % (ep, mine))
    key = None
    if is_keeper():
        m_ = _master_for(ep)
        key = _derive(m_, my_slot(), slot) if m_ else None
    else:
        try:
            key = pair_key(slot, ep)                                  # a member that does not hold this pair yet asks the keeper once
        except Refused:
            raise Refused("no key for this member yet")
    if not key:
        raise Refused("the group key was rotated and this Mac's key is too old: join again with a new code")
    if not hmac.compare_digest(hmac.new(bytes.fromhex(key), _msg(method, path, ts, nonce, body, slot, to), hashlib.sha256).hexdigest().encode(), str(sig or "").encode("utf-8", "replace")):
        raise Refused("bad signature")
    with _nonce_lock:
        if nonce in _nonces:
            raise Refused("replayed request")
        for k in [k for k, t in _nonces.items() if t < now - 2 * SKEW]:
            del _nonces[k]
        _nonces[nonce] = now
    db.run("UPDATE grp_member SET last_seen=? WHERE slot=?", (time.strftime("%Y-%m-%dT%H:%M:%S"), slot))
    return slot, ep


def verify(headers, method, path, body=b"", now=None):
    return verify_ex(headers, method, path, body, now)[0]


def rekey_serve(headers, method, path, body=b"", now=None):
    """Keeper only. A member that is behind asks for its keys at the current epoch, signed with its OLD pair key with the keeper. A revoked member is refused
    (verify checks that first). The answer carries the new pair key with the keeper, wrapped under the old one."""
    if not is_keeper():
        raise Refused("ask the machine that made the group (slot %s) to re-key" % keeper_slot())
    slot, ep = verify_ex(headers, method, path, body, now, allow_old_epoch=True)
    old = pair_key(slot, ep)
    return {"epoch": epoch(), "slot": slot, "key": wrap(pair_key(slot), old)}


def rekey_apply(resp, old_epoch=None):
    """Member: take the new pair key with the keeper (wrapped under the old one); older keys are dropped, other pairs are asked for when needed."""
    ks = keeper_slot()
    oe = int(old_epoch or epoch())
    old = db.one("SELECT key FROM grp_pairkey WHERE peer=? AND epoch=?", (ks, oe))
    if not old:
        raise Refused("no old key to open the answer with")
    new = unwrap(resp["key"], old["key"])
    db.run("INSERT OR REPLACE INTO grp_pairkey(peer,epoch,key) VALUES(?,?,?)", (ks, int(resp["epoch"]), new))
    db.run("DELETE FROM grp_pairkey WHERE epoch<?", (int(resp["epoch"]),))
    _set("epoch", int(resp["epoch"]))
    audit.log("group_rekeyed", epoch=int(resp["epoch"]))
    return epoch()


def fetch_pair(peer):
    """Member: ask the keeper for the pair key with another member (signed with my pair key with the keeper; the answer is wrapped under it)."""
    from . import dual
    base = keeper_url()
    if not base:
        raise Refused("the machine that made the group has no address on record")
    code, j, _ = dual._call(base, "/api/group/pairkey", method="POST", body={"peer": int(peer)}, timeout=8)
    if code != 200 or "key" not in j:
        raise Refused((j or {}).get("error") or "the keeper did not give the key")
    db.run("INSERT OR REPLACE INTO grp_pairkey(peer,epoch,key) VALUES(?,?,?)", (int(peer), int(j["epoch"]), unwrap(j["key"], pair_key(keeper_slot(), int(j["epoch"]), fetch=False))))


def pairkey_serve(headers, method, path, body, now=None):
    """Keeper only: the pair key between the (verified, current-epoch) requester and another current member, wrapped under the requester's key with the keeper."""
    if not is_keeper():
        raise Refused("ask the machine that made the group (slot %s)" % keeper_slot())
    slot, ep = verify_ex(headers, method, path, body, now)
    peer = int(json.loads(body.decode() or "{}")["peer"])
    if peer == slot or not db.one("SELECT 1 FROM grp_member WHERE slot=? AND revoked_at IS NULL", (peer,)):
        raise Refused("no such member")
    return {"epoch": ep, "key": wrap(pair_key_for(slot, peer), pair_key(slot))}


def pair_key_for(a, b):
    """Keeper only: the key of any pair."""
    return _derive(_get("secret"), a, b)


def keeper_url():
    m = db.one("SELECT url FROM grp_member WHERE slot=?", (keeper_slot(),))
    u = (m or {}).get("url")
    return (u if (u or "").startswith("http") else "http://" + u) if u else None


def rekey_from_keeper():
    """Member: find out the current epoch from the keeper's answer and re-key. Returns True when the epoch moved."""
    from . import dual
    base = keeper_url()
    if not base or is_keeper():
        return False
    before = epoch()
    code, j, _ = dual._call(base, "/api/group/rekey", method="POST", body={}, timeout=10)
    if code == 200 and "key" in j:
        rekey_apply(j, before)
        return epoch() != before
    return False


def members_payload():
    return {"epoch": epoch(), "keeper_slot": int(_get("keeper_slot", 0)), "slot": my_slot(),
            "members": db.q("SELECT slot,uuid,name,url,revoked_at FROM grp_member ORDER BY slot")}


def merge_members(p, from_slot):
    """Learn the member list from a peer: unknown members are added (address and all); an address is taken from the member itself or when none is known;
    a REVOCATION is believed only when it comes from the keeper (the machine that made the group)."""
    ensure()
    keeper = int(p.get("keeper_slot", 0))
    n = 0
    for m in p.get("members") or []:
        if m.get("url") is not None and not member_url_ok(m["url"]):
            log.warning("member %s: address from slot %s dropped (not a tailnet / LAN http address with a port)", m.get("slot"), from_slot)
            m = {**m, "url": None}                            # the member is kept, the address is not
        ex = db.one("SELECT * FROM grp_member WHERE slot=?", (int(m["slot"]),))
        if not ex:
            db.run("INSERT INTO grp_member(slot,uuid,name,url,joined,revoked_at) VALUES(?,?,?,?,?,?)",
                   (int(m["slot"]), m.get("uuid") or "peer-%d" % m["slot"], m.get("name"), m.get("url"), time.strftime("%Y-%m-%dT%H:%M:%S"), m.get("revoked_at") if from_slot == keeper else None)); n += 1
            continue
        if int(m["slot"]) == my_slot():
            continue
        if m.get("url") and (not ex["url"] or int(m["slot"]) == from_slot) and m["url"] != ex["url"]:
            db.run("UPDATE grp_member SET url=? WHERE slot=?", (m["url"], int(m["slot"]))); n += 1
        if int(m["slot"]) == from_slot and m.get("uuid") and ex["uuid"] != m["uuid"]:
            db.run("UPDATE grp_member SET uuid=? WHERE slot=?", (m["uuid"], int(m["slot"]))); n += 1
        if from_slot == keeper and m.get("revoked_at") and not ex["revoked_at"]:
            db.run("UPDATE grp_member SET revoked_at=? WHERE slot=?", (m["revoked_at"], int(m["slot"]))); n += 1
    return n


def peer_urls():
    out = []
    for m in db.q("SELECT slot,url FROM grp_member WHERE revoked_at IS NULL AND url IS NOT NULL AND url!='' AND slot!=?", (my_slot(),)):
        u = m["url"]
        out.append(u if u.startswith("http") else "http://" + u)
    return out


def qr_svg(text, px=4):
    """A QR code as inline SVG, from reportlab's encoder (already a dependency): no network, no extra package."""
    from reportlab.graphics.barcode import qrencoder as q
    for ver in range(2, 20):
        try:
            c = q.QRCode(ver, q.QRErrorCorrectLevel.M); c.addData(text); c.make(); break
        except Exception:
            continue
    n = c.getModuleCount()
    cells = "".join("<rect x='%d' y='%d' width='1' height='1'/>" % (x + 2, y + 2) for y in range(n) for x in range(n) if c.isDark(y, x))
    return "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 %d %d' width='%d' height='%d' shape-rendering='crispEdges'><rect width='100%%' height='100%%' fill='#fff'/><g fill='#000'>%s</g></svg>" % (n + 4, n + 4, (n + 4) * px, (n + 4) * px, cells)


def door_action(verb, a):
    if verb == "group.invite":
        r = invite(a.get("by", "door"), int(a.get("ttl", CODE_TTL)), a.get("url"))
        return {"code": r["code"], "expires_in": r["expires_in"], "summary": "made a join code (single use, %d min)" % (r["expires_in"] // 60)}, None
    if verb == "group.revoke":
        revoke(a["slot"]); return {"summary": "revoked member %s" % a["slot"]}, None
    if verb == "group.rotate":
        rotate(); return {"summary": "rotated the group secret"}, None
    raise Refused("unknown group action")
