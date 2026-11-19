"""Paired phones (the DIT+ iPhone companion: pairing, controls and the local-network listener; same Wi-Fi plus Tailscale).

WHO MAY ACT FROM A PHONE
  A phone acts only with a PAIRED-DEVICE TOKEN, and only while "Remote actions" is on, on the tailnet listener or on the optional local-network listener (the third listener,
  setting `phone_lan`, off by default). "Remote actions" no longer means "any device on the tailnet": a peer with no token is read-only whatever the switch says.
  The token is a header (`X-DIT-Phone`), never `Authorization` / `X-DIT-Agent` (those mean "an agent" and are refused on drive choices by `_human_only`), and never a cookie: a header is
  not sent by a forged cross-site request, and a later native app can send it too.

PAIRING (the same on both listeners)
  The Mac's own window (loopback, page token) asks for a code: 8 characters from an alphabet with no 0 O 1 I L, shown as XXXX-XXXX, valid 5 minutes, ONE use, held only in memory
  (a restart ends it) and only as a salted hash; 5 wrong tries lock it; one active code at a time. The phone sends the code once to POST /api/phone/pair and receives a 256-bit
  token that the server keeps as sha256(salt:dev:token) only. Revoking switches a device off; nothing is deleted. Tokens and codes are never logged, audited or returned twice.
  Pairing over a venue Wi-Fi is plain http: the code is the only secret on the wire and lives 5 minutes, one use.

EVERY ACTION
  carries a request id (`X-DIT-Request-Id`, 8 to 64 of A-Z a-z 0-9 _ -): the same id from the same device acts once and gets the first answer back (10 minutes). Every action runs inside
  `audit.via("phone", device=...)`, so each audit line it writes says via=phone and the device, and one `phone_action` line records the request and the answer.

NOTHING HERE DELETES, FORMATS OR ERASES. The code is scanned by tests/test_scenarios.py::test_static_no_delete_or_format_code_in_the_package like the rest of the package.
"""
from __future__ import annotations
import hashlib, hmac, ipaddress, logging, re, secrets, subprocess, threading, time, uuid
from . import audit, db

log = logging.getLogger("dit.phone")

HEADER = "X-DIT-Phone"
RID_HEADER = "X-DIT-Request-Id"
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"          # no 0 O 1 I L
CODE_LEN = 8
CODE_TTL_S = 300
MAX_TRIES = 5
UNDO_S = 300                                        # a phone may undo a "Remove from list" for 5 minutes; later only the Mac can
IDEM_TTL_S = 600
_RID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_lk = threading.RLock()
_code = {"hash": None, "expires": 0.0, "tries": 0, "state": "none"}
_flood = {}                                          # source address -> recent claim times
_seen = {}
_idem = {}                                           # (device id, request id) -> {"state", "t", "res"}


# ---------------------------------------------------------------------------------------------------------------- devices
def _salt():
    s = db.get_setting("phone_salt", None)
    if not s:
        s = secrets.token_hex(16)
        db.set_setting("phone_salt", s)
    return s


def _h(kind, value):
    return hashlib.sha256((_salt() + ":" + kind + ":" + value).encode()).hexdigest()


def _devices():
    v = db.get_setting("phone_devices", None)
    return v if isinstance(v, list) else []


def _save(devs):
    db.set_setting("phone_devices", devs)


def norm_code(code):
    return "".join(c for c in str(code or "").upper() if c.isalnum())


def start_pairing(now=None):
    """The Mac's own window asks for a code. -> {code: "XXXX-XXXX", expires_in_s, expires_at}. An earlier code is retired."""
    now = now or time.time()
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
    with _lk:
        _code.update(hash=_h("code", raw), expires=now + CODE_TTL_S, tries=0, state="active")
    audit.log("phone_pair_started")
    return {"code": raw[:4] + "-" + raw[4:], "expires_in_s": CODE_TTL_S, "expires_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now + CODE_TTL_S))}


def pairing_state(now=None):
    now = now or time.time()
    with _lk:
        if _code["state"] == "active" and now > _code["expires"]:
            _code["state"] = "expired"
        return {"state": _code["state"], "expires_in_s": max(0, int(_code["expires"] - now)) if _code["state"] == "active" else 0}


def cancel_pairing():
    with _lk:
        _code.update(hash=None, state="none")


def claim(code, device_name, ip, kind, now=None):
    """The phone sends the code once. -> (http code, body, token or None). The token is returned only here."""
    now = now or time.time()
    with _lk:
        recent = [t for t in _flood.get(ip, []) if now - t < 60]
        recent.append(now)
        _flood[ip] = recent
        if len(_flood) > 500:
            for k in [k for k, v in _flood.items() if not v or now - v[-1] > 60]:
                _flood.pop(k, None)
        if len(recent) > 30:
            return 429, {"error": "too many tries: wait a minute"}, None
        if _code["state"] != "active":
            return 403, {"error": "no pairing is in progress: start one on the Mac (Setup, Phone)"}, None
        if now > _code["expires"]:
            _code["state"] = "expired"
            return 403, {"error": "this code has expired: start a new one on the Mac"}, None
        n = norm_code(code)
        if len(n) != CODE_LEN or not hmac.compare_digest(_h("code", n), _code["hash"]):
            _code["tries"] += 1
            if _code["tries"] >= MAX_TRIES:
                _code["state"] = "locked"
                audit.log("phone_pair_locked", ip=ip)
                return 403, {"error": "too many wrong tries: the code is locked, start a new one on the Mac"}, None
            return 403, {"error": "wrong code (%d tries left)" % (MAX_TRIES - _code["tries"])}, None
        _code.update(hash=None, state="used")
        name = "".join(c for c in str(device_name or "") if c.isprintable())[:40].strip() or "Phone"
        token = secrets.token_urlsafe(32)
        did = uuid.uuid4().hex[:10]
        t = db.now()
        devs = _devices()
        devs.append({"id": did, "name": name, "token_hash": _h("dev", token), "created": t, "last_seen": t, "last_ip": ip, "kind": kind, "revoked": False})
        _save(devs)
    audit.log("phone_paired", device=name, device_id=did, kind=kind, ip=ip)
    return 200, {"ok": True, "device": {"id": did, "name": name}}, token


def device_for(headers, ip=None, touch=True):
    """The non-revoked paired device whose token the X-DIT-Phone header carries, else None."""
    tok = (headers.get(HEADER) or "").strip()
    if not tok or len(tok) > 200:
        return None
    hv = _h("dev", tok)
    with _lk:
        for d in _devices():
            if not d.get("revoked") and hmac.compare_digest(d["token_hash"], hv):
                if touch and time.time() - _seen.get(d["id"], 0) > 300:
                    _seen[d["id"]] = time.time()
                    devs = _devices()
                    for x in devs:
                        if x["id"] == d["id"]:
                            x["last_seen"], x["last_ip"] = db.now(), ip
                    _save(devs)
                return {"id": d["id"], "name": d["name"], "kind": d.get("kind")}
    return None


def devices():
    return [{"id": d["id"], "name": d["name"], "created": d["created"], "last_seen": d.get("last_seen"), "kind": d.get("kind"), "revoked": bool(d.get("revoked"))} for d in _devices()]


def revoke(did, by="mac"):
    """Switch a device off (the Mac's window, or the phone itself). Nothing is deleted. -> the device row or None."""
    with _lk:
        devs = _devices()
        hit = next((d for d in devs if d["id"] == did and not d.get("revoked")), None)
        if not hit:
            return None
        hit["revoked"] = True
        _save(devs)
    audit.log("phone_forgotten", device=hit["name"], device_id=did, by=by)
    return {"id": hit["id"], "name": hit["name"]}


# ------------------------------------------------------------------------------------------------------------ request ids
def rid_ok(rid):
    return bool(rid) and bool(_RID.match(rid))


def idem_begin(dev_id, rid):
    """-> ("new", None) | ("replay", (code, body)) | ("busy", None). The same request id from the same device acts once."""
    now = time.monotonic()
    with _lk:
        for k in [k for k, v in _idem.items() if now - v["t"] > IDEM_TTL_S]:
            _idem.pop(k, None)
        if len(_idem) > 2000:
            for k in sorted(_idem, key=lambda k: _idem[k]["t"])[:500]:
                _idem.pop(k, None)
        e = _idem.get((dev_id, rid))
        if e is None:
            _idem[(dev_id, rid)] = {"state": "pending", "t": now, "res": None}
            return "new", None
        return ("replay", e["res"]) if e["state"] == "done" else ("busy", None)


def idem_done(dev_id, rid, res):
    with _lk:
        e = _idem.get((dev_id, rid))
        if e is not None:
            e.update(state="done", res=res, t=time.monotonic())


def idem_abort(dev_id, rid):
    with _lk:
        _idem.pop((dev_id, rid), None)


# ---------------------------------------------------------------------------------------------- what a phone may POST (default deny)
_ID = r"(\d+)"
_KEY = r"(?:k[0-9a-f]+|d(?::|%3A)\d+)"
POST_ALLOWED = [re.compile(p) for p in (
    r"^/api/drives/k[0-9a-f]+/(?:copy|start)$",              # start an offload for a card the Mac recognised
    r"^/api/drives/" + _KEY + r"/choose$",                    # pick what a new drive is
    r"^/api/drive/assign$",                                  # pick the backup drive (Copy A / Copy B)
    r"^/api/project/active$", r"^/api/day$", r"^/api/card$",
    r"^/api/job/\d+/(?:resolve|retry|pause|resume|cancel)$",  # resolve = which camera and card name; pause = Stop; resume = Restart; cancel only when nothing was copied
    r"^/api/job/\d+/(?:dismiss|undismiss|start-over)$",
    r"^/api/phone/eject$", r"^/api/phone/forget$",
    r"^/api/mac/\d+/act$",                                  # the one door for every control on this Mac or on the other Mac of the group (dit/phonepeer.py)
    r"^/api/alert/\d+/(?:dismiss|restore)$",
)]
PUBLIC_POST = ("/api/phone/pair",)                             # the code is the credential
# GETs a phone on the local network may read BEFORE it is paired: the page itself, the live screen and the alerts (plan 2.2). Everything else needs the token.
LAN_PUBLIC_GET = ("/api/health", "/api/live/stream", "/api/state", "/api/alerts", "/api/phone/status")


def post_allowed(path):
    return any(rx.match(path) for rx in POST_ALLOWED)


def body_refusal(path, body):
    """What a phone may not ask for inside an allowed route (the overrides stay on the Mac). -> the sentence, or None."""
    b = body or {}
    if re.match(r"^/api/drives/" + _KEY + r"/choose$", path):
        if b.get("role") not in ("card", "target", "ignore"):
            return "a phone can answer card, backup drive or ignore"
        if b.get("confirm_card_layout") or b.get("confirm_leave_off_limits"):
            return "this needs your confirmation on the Mac (it changes how a drive is treated)"
    if path == "/api/drive/assign":
        if b.get("force"):
            return "swapping a drive that is in use is done on the Mac"
        if b.get("role") not in ("A", "B"):
            return "a phone can set Copy A or Copy B"
    if re.match(r"^/api/job/\d+/cancel$", path) and "reason" in b:
        b.pop("reason", None)                                # the reason text is ours ("cancelled from the phone"), not free text from the network
    return None


# ------------------------------------------------------------------------------------------------------------------ addresses
_NETS = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8")]
_TAILNET = ipaddress.ip_network("100.64.0.0/10")


def private_source(ip):
    """True for an address on a private network of this Mac (RFC 1918, link-local, loopback). A public address, a tailnet address and anything that does not parse are refused."""
    try:
        a = ipaddress.ip_address(str(ip).split("%")[0])
    except ValueError:
        return False
    return any(a in n for n in _NETS)


_SKIP_IF = re.compile(r"^(lo|utun|awdl|llw|bridge|gif|stf|ap|anpi|vmenet|vnic|pktap|ipsec|ppp)")


def lan_ip():
    """-> (address, interface) of this Mac's own private IPv4 on an ACTIVE Wi-Fi / Ethernet interface (the default-route interface first), else (None, None). Never a tailnet address, never
    a bridge (Internet Sharing), never loopback. The iPhone's Personal Hotspot gives the Mac 172.20.10.x: that is a private address like any other."""
    try:
        out = subprocess.run(["/sbin/ifconfig"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return None, None
    cands = []
    for blk in re.split(r"\n(?=\S)", out):
        m = re.match(r"^(\w+\d*):", blk)
        if not m or _SKIP_IF.match(m.group(1)) or "status: inactive" in blk:
            continue
        for a in re.findall(r"\n\s+inet (\d+\.\d+\.\d+\.\d+) ", "\n" + blk):
            ip = ipaddress.ip_address(a)
            if ip in _TAILNET or ip.is_loopback or not private_source(a):
                continue
            cands.append((a, m.group(1)))
    if not cands:
        return None, None
    try:
        r = subprocess.run(["/sbin/route", "-n", "get", "default"], capture_output=True, text=True, timeout=5).stdout
        dflt = (re.search(r"interface:\s*(\S+)", r) or [None, None])[1]
    except Exception:
        dflt = None
    cands.sort(key=lambda c: (c[1] != dflt, not c[1].startswith("en"), c[1]))
    return cands[0]


_NAME = {"t": 0.0, "v": None}


def local_name():
    """This Mac's Bonjour name, like My-MacBook.local (what the phone types or scans), else None."""
    if time.time() - _NAME["t"] < 60 and _NAME["v"] is not None:
        return _NAME["v"] or None
    n = ""
    try:
        n = subprocess.run(["/usr/sbin/scutil", "--get", "LocalHostName"], capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:
        pass
    n = re.sub(r"[^A-Za-z0-9-]", "", n)
    _NAME.update(t=time.time(), v=(n + ".local") if n else "")
    return _NAME["v"] or None
