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
PREV_GRACE = 30 * 86400          # after a rotate the previous secret is still accepted for 30 days (a machine that was away re-keys by itself on its first contact)
_nonces = {}


class Refused(Exception):
    pass


class Stale(Refused):
    """The RECEIVER is on an older key epoch than the sender: it must re-key (it does so on its own next contact)."""


_ensured = None


def ensure():
    global _ensured
    if _ensured != db._path:                      # once per database file, not on every read
        db.conn().executescript(SCHEMA)
        _ensured = db._path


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
    me = node.slot() if node.configured() else 0
    _set("my_slot", me); _set("keeper_slot", me)
    db.run("INSERT INTO grp_member(slot,uuid,name,url,joined) VALUES(?,?,?,?,?)", (me, n.get("uuid"), name or n.get("name") or "this machine", url, time.strftime("%Y-%m-%dT%H:%M:%S")))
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


def join_request(code, uuid, name, url=None, now=None, want_slot=None):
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
    if want_slot is not None and not db.one("SELECT 1 FROM grp_member WHERE slot=?", (int(want_slot),)):
        slot = int(want_slot)                               # a machine that already holds history keeps the slot its rows were written under
    db.run("INSERT INTO grp_member(slot,uuid,name,url,joined) VALUES(?,?,?,?,?)", (slot, uuid, name, url, time.strftime("%Y-%m-%dT%H:%M:%S")))
    db.run("UPDATE grp_code SET used_by=?, used_at=? WHERE code_hash=?", (slot, now, row["code_hash"]))
    audit.log("group_join", slot=slot, name=name)
    return {"slot": slot, "keeper_slot": int(_get("keeper_slot", 0)), "group_id": _get("group_id"), "epoch": int(_get("epoch", 1)), "secret": wrap(_get("secret"), code.strip().upper()),
            "peers": [{"slot": m["slot"], "name": m["name"], "url": m["url"]} for m in db.q("SELECT * FROM grp_member WHERE revoked_at IS NULL AND slot!=?", (slot,))]}


def accept_join(resp, code, my_uuid, my_name, my_url=None):
    """Runs on the joiner with the keeper's answer: becomes a member under the assigned slot."""
    ensure()
    if node.configured() and int(resp["slot"]) != node.slot():
        raise Refused("the group gave this Mac slot %s but its data was written under slot %s (that slot is taken in the group). Nothing was changed." % (resp["slot"], node.slot()))
    _set("mode", "group"); _set("group_id", resp["group_id"]); _set("epoch", resp["epoch"]); _set("secret", unwrap(resp["secret"], code.strip().upper())); _set("my_slot", resp["slot"]); _set("keeper_slot", resp.get("keeper_slot", 0))
    for p in resp.get("peers") or []:
        db.run("INSERT OR REPLACE INTO grp_member(slot,uuid,name,url,joined) VALUES(?,?,?,?,?)", (p["slot"], "peer-%d" % p["slot"], p["name"], p["url"], time.strftime("%Y-%m-%dT%H:%M:%S")))
    db.run("INSERT OR REPLACE INTO grp_member(slot,uuid,name,url,joined) VALUES(?,?,?,?,?)", (resp["slot"], my_uuid, my_name, my_url, time.strftime("%Y-%m-%dT%H:%M:%S")))
    audit.log("group_joined", slot=resp["slot"])
    return state()


def revoke(slot):
    m = db.one("SELECT * FROM grp_member WHERE slot=?", (int(slot),))
    if not m:
        raise KeyError("no such member")
    if _get("keeper_slot") is not None and int(_get("keeper_slot")) != my_slot():
        raise Refused("only the machine that made the group (slot %s) can revoke members" % _get("keeper_slot"))
    if m["slot"] == int(_get("my_slot", 0)):
        raise Refused("a machine cannot revoke itself; leave the group instead")
    db.run("UPDATE grp_member SET revoked_at=? WHERE slot=?", (time.strftime("%Y-%m-%dT%H:%M:%S"), int(slot)))
    audit.log("group_revoke", slot=int(slot))
    return state()


def rotate():
    """New secret, epoch + 1. Every old signature stops verifying; members re-key from the keeper over a request signed with their OLD key (grace of one hour)."""
    _set("prev_secret", _get("secret")); _set("prev_until", time.time() + PREV_GRACE)
    _set("secret", secrets.token_hex(32)); _set("epoch", int(_get("epoch", 1)) + 1)
    audit.log("group_rotate", epoch=_get("epoch"))
    return state()


def member_key(slot, secret_hex=None):
    s = bytes.fromhex(secret_hex or _get("secret"))
    return hmac.new(s, ("member:%d" % int(slot)).encode(), hashlib.sha256).digest()


def epoch():
    return int(_get("epoch", 0) or 0)


def my_slot():
    return int(_get("my_slot", node.slot() if node.configured() else 0))


def enabled():
    """True when this machine is in a group (not single-machine mode) and holds its secret: node sync routes then accept SIGNED requests only."""
    try:
        return _get("mode", "single") == "group" and _get("secret") is not None
    except Exception:
        return False


def sign(slot, method, path, body=b"", ts=None, secret_hex=None, epoch_no=None):
    ts = int(ts or time.time())
    nonce = secrets.token_hex(8)
    msg = "|".join((method.upper(), path, str(ts), nonce, hashlib.sha256(body or b"").hexdigest())).encode()
    return {"X-DIT-Group-Slot": str(slot), "X-DIT-Group-Ts": str(ts), "X-DIT-Group-Nonce": nonce, "X-DIT-Group-Epoch": str(epoch_no if epoch_no is not None else epoch()),
            "X-DIT-Group-Sig": hmac.new(member_key(slot, secret_hex), msg, hashlib.sha256).hexdigest()}


def verify_ex(headers, method, path, body=b"", now=None):
    """-> (member slot, the secret it verified with), or raises Refused. Checks: member exists and is not revoked, time within SKEW, nonce unused,
    key epoch (the current secret; after a rotate the previous one for PREV_GRACE), signature."""
    try:
        slot, ts, nonce, sig = int(headers["X-DIT-Group-Slot"]), int(headers["X-DIT-Group-Ts"]), headers["X-DIT-Group-Nonce"], headers["X-DIT-Group-Sig"]
    except (KeyError, ValueError, TypeError):
        raise Refused("unsigned request")
    m = db.one("SELECT * FROM grp_member WHERE slot=?", (slot,))
    if not m or m["revoked_at"]:
        raise Refused("this machine is not (or no longer) a member")
    now = now or time.time()
    if abs(now - ts) > SKEW:
        raise Refused("request time is too far from this machine's clock")
    if nonce in _nonces:
        raise Refused("replayed request")
    try:
        ep = int(headers.get("X-DIT-Group-Epoch") or epoch())
    except ValueError:
        ep = epoch()
    mine = epoch()
    if ep > mine:
        raise Stale("the receiving Mac is on an older group key (epoch %d, sender %d): it re-keys on its own next contact" % (mine, ep))
    secret = _get("secret")
    if ep < mine:
        if not _get("prev_secret") or float(_get("prev_until", 0) or 0) < now:
            raise Refused("the group key was rotated and this Mac's key is too old: join again with a new code")
        secret = _get("prev_secret")
    msg = "|".join((method.upper(), path, str(ts), nonce, hashlib.sha256(body or b"").hexdigest())).encode()
    if not hmac.compare_digest(hmac.new(member_key(slot, secret), msg, hashlib.sha256).hexdigest(), sig):
        raise Refused("bad signature")
    for k in [k for k, t in _nonces.items() if t < now - 2 * SKEW]:
        del _nonces[k]
    _nonces[nonce] = now
    db.run("UPDATE grp_member SET last_seen=? WHERE slot=?", (time.strftime("%Y-%m-%dT%H:%M:%S"), slot))
    return slot, secret


def verify(headers, method, path, body=b"", now=None):
    return verify_ex(headers, method, path, body, now)[0]


def rekey_serve(headers, method, path, body=b"", now=None):
    """Any member that holds the CURRENT secret can hand it to a member that is one rotate behind: the answer is wrapped to that member's OLD key,
    so only that member (and not a revoked one: verify refuses it) can read it."""
    slot, used = verify_ex(headers, method, path, body, now)
    return {"epoch": epoch(), "slot": slot, "secret": wrap(_get("secret"), member_key(slot, used).hex())}


def rekey_apply(resp):
    old = _get("secret")
    new = unwrap(resp["secret"], member_key(my_slot(), old).hex())
    _set("prev_secret", old); _set("prev_until", time.time() + PREV_GRACE)
    _set("secret", new); _set("epoch", int(resp["epoch"]))
    audit.log("group_rekeyed", epoch=int(resp["epoch"]))
    return epoch()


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
