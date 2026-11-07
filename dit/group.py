"""Single-machine mode and groups of N machines (the maintainer, 2026-11-07).

First launch = SINGLE-MACHINE mode: nothing to join, nothing synced, slot 0. Turning it into a GROUP is one click; machines join with a one-time
code (typed or scanned as a QR): single use, time limited, the slot is assigned on join. Members can be revoked and the group secret rotated.
Requests between members are signed (HMAC-SHA256 over method, path, time, body hash) with a key derived per member, so a revoked member's
requests stop verifying at once. No cloud anywhere: members reach each other over Tailscale, the LAN or a phone hotspot, by the address they
registered. A machine that has worked alone for months can join later: its own rows keep their ids (its slot is assigned from the group's
free slots; rows authored under a slot the group already gave to someone else are renumbered by the existing slot-reuse recovery in dual.py,
never merged silently).
"""
from __future__ import annotations
import base64, hashlib, hmac, json, os, secrets, time
from . import db, node, audit

SCHEMA = """
CREATE TABLE IF NOT EXISTS grp_meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS grp_member(slot INTEGER PRIMARY KEY, uuid TEXT NOT NULL, name TEXT, url TEXT, joined TEXT NOT NULL, revoked_at TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS grp_code(code_hash TEXT PRIMARY KEY, created REAL NOT NULL, expires REAL NOT NULL, used_by INTEGER, used_at REAL, made_by TEXT);
"""
CODE_TTL = 600
SKEW = 120
_nonces = {}


class Refused(Exception):
    pass


def ensure():
    db.conn().executescript(SCHEMA)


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
    """Single -> group: this machine becomes member 0 and the keeper of the secret. Only the secret keeper can invite."""
    start_single()
    if mode() == "group":
        return state()
    _set("mode", "group"); _set("group_id", secrets.token_hex(6)); _set("secret", secrets.token_hex(32)); _set("epoch", 1)
    n = node.get() if node.configured() else {"uuid": "single-" + secrets.token_hex(4), "name": name}
    db.run("INSERT INTO grp_member(slot,uuid,name,url,joined) VALUES(?,?,?,?,?)", (0, n.get("uuid"), name or n.get("name") or "this machine", url, time.strftime("%Y-%m-%dT%H:%M:%S")))
    audit.log("group_created", group=_get("group_id"))
    return state()


def _h(s):
    return hashlib.sha256(s.encode()).hexdigest()


def invite(who="owner", ttl=CODE_TTL, url=None):
    """A join code: 12 characters in 3 groups, single use, expires. Only its hash is kept. Returns the code and the text a QR carries."""
    if mode() != "group":
        raise Refused("make this machine a group first")
    raw = secrets.token_hex(6).upper()
    code = "-".join((raw[:4], raw[4:8], raw[8:]))
    db.run("INSERT INTO grp_code(code_hash,created,expires,made_by) VALUES(?,?,?,?)", (_h(code), time.time(), time.time() + ttl, who))
    audit.log("group_invite", by=who, ttl=ttl)
    payload = "dit-join://%s?c=%s&g=%s%s" % ((url or "").replace("http://", "").replace("https://", ""), code, _get("group_id"), "")
    return {"code": code, "expires_in": ttl, "qr_text": payload, "qr_svg": qr_svg(payload)}


def _stream(code, n):
    out, i = b"", 0
    while len(out) < n:
        out += hashlib.sha256(("%s|%d" % (code, i)).encode()).digest(); i += 1
    return out[:n]


def wrap(secret_hex, code):
    """The code is the one-time key that carries the secret to the joining machine (so a passive listener without the code cannot read it)."""
    b = bytes.fromhex(secret_hex)
    return base64.b64encode(bytes(x ^ y for x, y in zip(b, _stream(code, len(b))))).decode()


def unwrap(blob, code):
    b = base64.b64decode(blob)
    return bytes(x ^ y for x, y in zip(b, _stream(code, len(b)))).hex()


def join_request(code, uuid, name, url=None, now=None):
    """Runs on the secret keeper. Accepts a valid unused unexpired code exactly once; assigns the next free slot. -> what the joiner needs."""
    now = now or time.time()
    row = db.one("SELECT * FROM grp_code WHERE code_hash=?", (_h(code.strip().upper()),))
    if not row:
        audit.log("group_join_refused", reason="unknown code", name=name); raise Refused("that code is not valid")
    if row["used_at"] is not None:
        audit.log("group_join_refused", reason="code already used", name=name); raise Refused("that code was already used")
    if row["expires"] < now:
        audit.log("group_join_refused", reason="code expired", name=name); raise Refused("that code has expired: ask for a new one")
    if db.one("SELECT 1 FROM grp_member WHERE uuid=? AND revoked_at IS NULL", (uuid,)):
        raise Refused("this machine is already a member")
    slot = (db.one("SELECT COALESCE(MAX(slot),-1)+1 s FROM grp_member")["s"])
    db.run("INSERT INTO grp_member(slot,uuid,name,url,joined) VALUES(?,?,?,?,?)", (slot, uuid, name, url, time.strftime("%Y-%m-%dT%H:%M:%S")))
    db.run("UPDATE grp_code SET used_by=?, used_at=? WHERE code_hash=?", (slot, now, row["code_hash"]))
    audit.log("group_join", slot=slot, name=name)
    return {"slot": slot, "group_id": _get("group_id"), "epoch": int(_get("epoch", 1)), "secret": wrap(_get("secret"), code.strip().upper()),
            "peers": [{"slot": m["slot"], "name": m["name"], "url": m["url"]} for m in db.q("SELECT * FROM grp_member WHERE revoked_at IS NULL AND slot!=?", (slot,))]}


def accept_join(resp, code, my_uuid, my_name):
    """Runs on the joiner with the keeper's answer: becomes a member under the assigned slot."""
    ensure()
    _set("mode", "group"); _set("group_id", resp["group_id"]); _set("epoch", resp["epoch"]); _set("secret", unwrap(resp["secret"], code.strip().upper())); _set("my_slot", resp["slot"])
    for p in resp.get("peers") or []:
        db.run("INSERT OR REPLACE INTO grp_member(slot,uuid,name,url,joined) VALUES(?,?,?,?,?)", (p["slot"], "peer-%d" % p["slot"], p["name"], p["url"], time.strftime("%Y-%m-%dT%H:%M:%S")))
    db.run("INSERT OR REPLACE INTO grp_member(slot,uuid,name,url,joined) VALUES(?,?,?,?,?)", (resp["slot"], my_uuid, my_name, None, time.strftime("%Y-%m-%dT%H:%M:%S")))
    audit.log("group_joined", slot=resp["slot"])
    return state()


def revoke(slot):
    m = db.one("SELECT * FROM grp_member WHERE slot=?", (int(slot),))
    if not m:
        raise KeyError("no such member")
    if m["slot"] == int(_get("my_slot", 0)):
        raise Refused("a machine cannot revoke itself; leave the group instead")
    db.run("UPDATE grp_member SET revoked_at=? WHERE slot=?", (time.strftime("%Y-%m-%dT%H:%M:%S"), int(slot)))
    audit.log("group_revoke", slot=int(slot))
    return state()


def rotate():
    """New secret, epoch + 1. Every old signature stops verifying; members re-key from the keeper over a request signed with their OLD key (grace of one hour)."""
    _set("prev_secret", _get("secret")); _set("prev_until", time.time() + 3600)
    _set("secret", secrets.token_hex(32)); _set("epoch", int(_get("epoch", 1)) + 1)
    audit.log("group_rotate", epoch=_get("epoch"))
    return state()


def member_key(slot, secret_hex=None):
    s = bytes.fromhex(secret_hex or _get("secret"))
    return hmac.new(s, ("member:%d" % int(slot)).encode(), hashlib.sha256).digest()


def sign(slot, method, path, body=b"", ts=None, secret_hex=None):
    ts = int(ts or time.time())
    nonce = secrets.token_hex(8)
    msg = "|".join((method.upper(), path, str(ts), nonce, hashlib.sha256(body or b"").hexdigest())).encode()
    return {"X-DIT-Group-Slot": str(slot), "X-DIT-Group-Ts": str(ts), "X-DIT-Group-Nonce": nonce, "X-DIT-Group-Sig": hmac.new(member_key(slot, secret_hex), msg, hashlib.sha256).hexdigest()}


def verify(headers, method, path, body=b"", now=None):
    """-> member slot, or raises Refused. Checks: member exists and is not revoked, time within SKEW, nonce unused, signature."""
    try:
        slot, ts, nonce, sig = int(headers["X-DIT-Group-Slot"]), int(headers["X-DIT-Group-Ts"]), headers["X-DIT-Group-Nonce"], headers["X-DIT-Group-Sig"]
    except (KeyError, ValueError):
        raise Refused("unsigned request")
    m = db.one("SELECT * FROM grp_member WHERE slot=?", (slot,))
    if not m or m["revoked_at"]:
        raise Refused("this machine is not (or no longer) a member")
    now = now or time.time()
    if abs(now - ts) > SKEW:
        raise Refused("request time is too far from this machine's clock")
    if nonce in _nonces:
        raise Refused("replayed request")
    msg = "|".join((method.upper(), path, str(ts), nonce, hashlib.sha256(body or b"").hexdigest())).encode()
    if not hmac.compare_digest(hmac.new(member_key(slot), msg, hashlib.sha256).hexdigest(), sig):
        raise Refused("bad signature")
    for k in [k for k, t in _nonces.items() if t < now - 2 * SKEW]:
        del _nonces[k]
    _nonces[nonce] = now
    db.run("UPDATE grp_member SET last_seen=? WHERE slot=?", (time.strftime("%Y-%m-%dT%H:%M:%S"), slot))
    return slot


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
