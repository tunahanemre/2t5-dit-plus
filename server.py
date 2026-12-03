#!/usr/bin/env python3
"""2T5 DIT server. Binds 127.0.0.1:PORT (actions allowed) and, when the machine has one, its tailnet address (read-only; a paired phone with
remote_actions on may do its short list of buttons). Never 0.0.0.0, never Funnel. There is NO delete route and no handler for DELETE/PUT/PATCH."""
from __future__ import annotations
import hashlib, json, logging, mimetypes, os, re, socket, socketserver, subprocess, sys, threading, time, urllib.parse, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dit import syncplus, synclanes, syncroutes, syncexport, names, playerplus, appfence
from dit import about, changetoken, firstrun, player, proxy, dailies, luts, power, decoders, homecopy, config, db, chain, notify, api, projects, reports, gear, audit, ident, cameras, diskindex, volumes, guard, repl, role, node, dual, calc, live, expect, reports2, logos, reports3, slate, slatereader, slateagent, slateai, export, joblog, wildcards, ale, csvout, clipmeta, choice, door, group, avsync, nle, standalone, clipsets, filmstrip, nleicons, fsbrowse, mediafacts, browserapi, activity, locate, locate_api, locate_sync, VERSION

from dit import relink                                       # Relink Media
from dit import updates, selfupdate, installer as _installer                          # daily update check (reports only) and the click-only install
from dit import phone, phoneops, phonepeer                           # the phone companion: paired devices, controls, preconditions (docs/PHONE-API.md)
from dit import projroot                                     # project folder at the drive root
from dit import driveformat, formatselftest           # format a BACKUP drive (never a card): dit/driveformat.py is the only file with the erase call (docs/FORMAT-API.md)

PORT = int(os.environ.get("DIT_PORT", "2560"))
UI =os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")
HUB = None
IDX = None
FMT = None                        # the drive-format controller (primary / node roles only)
READY = True                     # main() sets it False until the data volume is proven and the role's parts are running
BOOT = {"why": ""}
log = logging.getLogger("dit.http")
TOKEN_POST = {"/api/group/rekey", "/api/group/pairkey", "/api/group/join-request", "/api/calc/plan", "/api/calc/check", "/api/repl/fence", "/api/repl/stepdown", "/api/node/accept", "/api/node/act"}                       # machine-to-machine, bearer token, allowed on the tailnet listener
OWNER_POST = {"/api/uninstall", "/api/uninstall/plan", "/api/update/install", "/api/update/dismiss", "/api/phone/pair/start", "/api/phone/pair/cancel", "/api/phone/device/revoke", "/api/slate-ai/key", "/api/export/open", "/api/group/make", "/api/group/invite", "/api/group/revoke", "/api/group/rotate", "/api/group/accept", "/api/repl/promote", "/api/repl/rejoin", "/api/repl/reseed", "/api/node/choose"}   # the owner, on THIS machine's loopback listener only


FORMAT_POST = {"/api/drive/format/review", "/api/drive/format/arm", "/api/drive/format/run", "/api/drive/format/cancel", "/api/drive/format/checked", "/api/project/delivery"}     # format a backup drive: the page token AND the owner (this Mac's own window), never the tailnet, never a door verb
FORMAT_GET = {"/api/drive/format/review", "/api/drive/format/status", "/api/drive/format/eligible"}
FORMAT_ORIGIN_REQUIRED = FORMAT_POST - {"/api/project/delivery"}      # Origin must be present on these (the global check lets a header-less request through)
CARD_SAFETY_POST = {"/api/clearance/sign", "/api/clearance/withdraw", "/api/gaps/explain", "/api/gaps/reopen"}     # card safety: a signature is given in this Mac's own window (page token AND owner)
CARD_SAFETY_POST_RX = re.compile(r"^/api/(clearance/\d+/recheck-card|job/\d+/decode/recheck)$")


def _owner_path(path):
    """Owner-only POSTs: the fixed list, plus the first-run check (install an item, mark this Mac done): they change THIS Mac, so never over the tailnet, and a standby Mac may use them too."""
    return path in OWNER_POST or path in FORMAT_POST or path in CARD_SAFETY_POST or bool(CARD_SAFETY_POST_RX.match(path)) or path in ("/api/setup/done", "/api/slates/ai/key", "/api/slates/ai/test", "/api/slate-ai/test") or bool(re.match(r"^/api/setup/deps/[a-z0-9_]+/install$", path))


def _live():
    """True only for a process that may act: a real Hub AND the primary role (a fenced machine is read-only from the moment it is fenced).
    SYNC+'s private service (DIT_SYNC_ONLY) has no role at all: it is always live, and its only credential is the shell token."""
    if config.SYNC_ONLY or config.PLAYER_ONLY:
        return True
    return bool(getattr(HUB, "live", True)) and role.may_offload()



_OWN = {"t": 0.0, "v": frozenset()}


def _tailnet_self_names():
    """This Mac's own tailnet names (short name and MagicDNS FQDN) from the Tailscale CLI; empty when there is none."""
    import json as _json
    for exe in ("/Applications/Tailscale.app/Contents/MacOS/Tailscale", "/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale"):
        if os.path.exists(exe):
            try:
                out = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=3, stdin=subprocess.DEVNULL, env={**os.environ, "TAILSCALE_BE_CLI": "1"}).stdout
                me = (_json.loads(out) or {}).get("Self") or {}
                return {str(me.get("DNSName") or "").strip().lower().rstrip("."), str(me.get("HostName") or "").strip().lower()} - {""}
            except Exception:
                return set()
    return set()


def own_names():
    """The exact host names THIS Mac answers to (lower case, no trailing dot): its host name (full and short), its Bonjour name (<LocalHostName>.local), its tailnet short name and MagicDNS name.
    Exact names only, never a wildcard: a page on a name of its own cannot be one of these. Kept 5 minutes; when the Tailscale lookup came back empty (not running yet, slow, failed) only 15 seconds,
    so the tailnet name works soon after Tailscale is up."""
    if _OWN["t"] and time.time() - _OWN["t"] < _OWN.get("ttl", 300):
        return _OWN["v"]
    names_ = set()
    try:
        hn = socket.gethostname().strip().lower().rstrip(".")
        if hn:
            names_.update({hn, hn.split(".")[0]})
    except Exception:
        pass
    try:
        ln = phone.local_name()
        if ln:
            names_.add(ln.strip().lower().rstrip("."))
    except Exception:
        pass
    ts = _tailnet_self_names()
    names_ |= ts
    names_ |= {x.strip().lower().rstrip(".") for x in os.environ.get("DIT_OWN_HOSTS", "").split(",") if x.strip()}      # a launch file may name more
    _OWN.update(t=time.time(), v=frozenset(names_), ttl=300 if ts else 15)
    return _OWN["v"]


def _host_name_of(host):
    """The host name of a Host header, or "" when the header is not a plain host[:port] (anything after the colon that is not a port number 0-65535 in ASCII digits, junk after a bracketed address)."""
    h = (host or "").strip().lower()

    def port_ok(p):
        return p.isascii() and p.isdigit() and int(p) <= 65535
    if h.startswith("["):
        end = h.find("]")
        if end < 0:
            return h
        rest = h[end + 1:]
        if rest and not (rest.startswith(":") and port_ok(rest[1:])):
            return ""
        return h[1:end]
    if h.count(":") == 1:
        h, p = h.rsplit(":", 1)
        if not port_ok(p):
            return ""
    return h.rstrip(".")


def _host_ok(host, strict=False):
    """Only this machine's own names are served: an IP literal, localhost, this Mac's exact own names (own_names()) and the endings the launch file adds (DIT_HOST_SUFFIXES, except .local).
    A rebinding page can only bring a name of its own, so any other *.local, single-label or *.ts.net name is refused. strict: a Host header must be present (the window credential)."""
    if not host:
        return not strict
    h = _host_name_of(host)
    if not h:
        return False
    try:
        import ipaddress; ipaddress.ip_address(h.strip("[]")); return True
    except ValueError:
        pass
    if h == "localhost" or h in own_names():
        return True
    extra = tuple(s for s in config.HOST_SUFFIXES if s not in (".local", ".ts.net"))
    return bool(extra) and h.endswith(extra)



def _forwarded(headers):
    """Any forwarding or Tailscale identity header: a request that came through a proxy or the tailnet is never a window click."""
    for k in headers.keys():
        kl = k.lower()
        if kl.startswith("x-forwarded-") or kl.startswith("tailscale-") or kl in ("forwarded", "x-real-ip", "via"):
            return True
    return False


def _keeper_addr_ok(url):
    """The join exchange travels over plain http: only a private / tailnet / local address may be the keeper (audit M5)."""
    import ipaddress
    u = urllib.parse.urlparse(url if "://" in (url or "") else "http://" + (url or ""))
    if u.scheme not in ("http", "https"):
        return False                                    # file:, ftp: and the rest are never a keeper
    h = u.hostname or ""
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return config.host_name_ok(h)


class NeedsForce(ValueError):
    """A refusal the person can overrule: the page shows the text and a button that repeats the request with force=true."""


class ReadOnlyHub(chain.Hub):
    """The Hub of a process that must not offload (standby, fenced, no role): same read API for the page, nothing started."""
    live = False

    class _NoWatcher:
        @staticmethod
        def is_alive(): return False

    def __init__(self):
        super().__init__(volumes_dir=config.VOLUMES)
        self.watcher = self._NoWatcher()

    def start(self):
        db.init()
        try:
            from dit import dailies
            dailies.reap_orphans()                 # a standby / fenced machine runs no queue, but a killed server's encoders (Player exports) must still be ended
        except Exception:
            pass

    def stop(self):
        pass

    def active_project(self):
        pid = (repl.REPLICATOR.active_project_id if repl.REPLICATOR else None) or db.get_setting("active_project_id")
        return super().active_project(pid)         # the same rules as the live Hub: open, and never a deleted project


def tailnet_ip():
    """This machine's tailnet address: the 100.64.0.0/10 address on a local interface (no CLI, no GUI session needed),
    else the Tailscale CLI. None when the tailnet is down."""
    import ipaddress
    try:
        out = subprocess.run(["/sbin/ifconfig"], capture_output=True, text=True, timeout=5).stdout
        for m in re.finditer(r"inet (\d+\.\d+\.\d+\.\d+)", out):
            a = ipaddress.ip_address(m.group(1))
            if a in ipaddress.ip_network("100.64.0.0/10"):
                return str(a)
    except Exception:
        pass
    for exe in ("/Applications/Tailscale.app/Contents/MacOS/Tailscale", "/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale"):
        if os.path.exists(exe):
            try:
                out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=5, env={**os.environ, "TAILSCALE_BE_CLI": "1"}).stdout.split()
                if out and out[0].startswith("100."):
                    return out[0]
            except Exception:
                pass
    return None


def route(method, pattern):
    def deco(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn)); return fn
    return deco


ROUTES = []
SENT = object()                  # a route that has already written its own response returns this
J = lambda **k: k


def _compressible(ctype):
    c = (ctype or "").split(";")[0].strip().lower()
    return c.startswith("text/") or c in ("application/json", "application/javascript", "text/javascript", "image/svg+xml", "application/xml")


def _gzip(data):
    import gzip
    return gzip.compress(bytes(data), compresslevel=5, mtime=0)


# One page token per launch (DIT_PAGE_TOKEN=off turns the check off: tests only). The loopback page gets it as a cookie with the page itself; the actions that
# change what the app does or where data goes (settings, groups, deletes, owner actions) need it. An agent that has only its door token cannot use them:
# it must go through the door, which is rights-checked and audit-logged. This is a speed bump against the wrong route, not a wall against a same-user process
# that deliberately fetches the page first.
_pt = os.environ.get("DIT_PAGE_TOKEN")
PAGE_TOKEN = None if _pt == "off" else (_pt or __import__("secrets").token_urlsafe(24))
# Settings that decide where data goes or who may act: loopback owner only, even when 'remote actions' is on.
OWNER_SETTINGS = {"telegram_mode", "nudge_on", "nudge_state", "drive_format_enabled", "card_format_allowed", "format_countdown_s", "tailnet_media", "slate_ai_provider", "slate_ai_mode", "slate_ai_base_url", "slate_ai_model", "slate_agent_fill", "drive_copy_enabled", "remote_actions", "export_folder",
                  "assets_url", "group_rotate", "group_rotate_days", "phone_lan", "phone_stale_hours", "phone_start_over",
                  "clearance_verify_max_hours", "day_close_requires_clearance", "decode_budget_min", "gap_alert_after_min", "timecode_mode", "sync_multicam", "media_mode",
                  "locate_model_dir", "locate_worker_python", "locate_worker_cmd", "braw_runtime_dir"}      # card-safety knobs and the ones that change deliverables: this Mac's own window only
_PAGE_PATH = re.compile(r"^/api/((project|report)/\d+/(delete|restore)|collections/\d+/(hide|restore)|job/\d+/discard-duplicate|job/\d+/(dismiss|undismiss|start-over|cancel)|mac/\d+/act|drives/k[0-9a-f]+/copy-again)$")
# What goes into client deliverables (track names, multicam groups, hand sync): window-only on this Mac's own address, never over the tailnet even with remote actions on,
# refused on a fenced machine (not an owner path, so the fence check below still applies).
_LOCAL_WRITE = re.compile(r"^/api/(fs/(mkdir|rename)|foldertree/(project/\d+(/full|/legacy)?|templates(/[^/]+/hide)?)|camera/\d+/slug|job/\d+/choose|names|relink/(search|apply|undo|find-moved|search/[0-9a-f]+/cancel)|mc/(regroup|split|nudge|rename|release)|sync/(pair|unpair|nudge|release|track|ops)|locate/(settings(/default)?|analyze|run|start|setup|fix|pause|resume|stop|schedule|report/refresh))$")
# The answer to "what is this drive?" is a per-Mac note (nothing in it syncs and it starts no offload): taken on this Mac's own address, also while this Mac is a standby (it used to
# answer 409 "not the primary" and the popup could never be closed). Over the tailnet it is refused with the owner sentence. Starting the copy stays primary-only.
_DRIVE_LOCAL = re.compile(r"^/api/drives/(?:k[0-9a-f]+|d(?::|%3A)\d+)/(choose|forget|role)$")
_DECODE = threading.BoundedSemaphore(2)                    # at most two footage decodes at once for the GET routes (frames, audio previews, slate images)


_PAGE_EXACT = {"/api/settings", "/api/node/name", "/api/volume/eject", "/api/phone/eject", "/api/index/forget", "/api/index/restore", "/api/report/logo", "/api/report/logo/drop", "/api/fs/choose",
               "/api/project", "/api/drive/assign", "/api/drive/unassign", "/api/drive/prepare", "/api/project-root/migrate", "/api/project-root/undo", "/api/luts", "/api/export", "/api/export/nle"}      # index forget/restore and the logo store are the person's clicks, not an agent's: they need the page cookie too (sec-2). eject = door verb drive.eject (privileged). The other privileged verbs: report/project delete+restore (_PAGE_PATH), group.* (OWNER_POST), drive_copy.lock/unlock (a setting, so /api/settings); card.clearance has no page route (door only)


_SP_STATIC_NO = {"index.html", "calc.html", "standalone.html"}          # DIT+'s own pages are not served by SYNC+'s private service


def _sp_static_ok(path):
    return os.path.basename(path) not in _SP_STATIC_NO


def _page_path(path):
    return _owner_path(path) or path in _PAGE_EXACT or bool(_PAGE_PATH.match(path)) or bool(_LOCAL_WRITE.match(path))


def _tailnet_media_refused(h):
    """Footage, frames and sound are the client's material: the tailnet listener serves them only when the owner switched 'tailnet_media' on."""
    if h.read_only and not db.get_setting("tailnet_media", False):
        return 403, {"error": "this Mac does not share footage over the tailnet (switch 'tailnet_media' on, on that Mac itself, to allow it)"}
    return None


def _decoding(h, fn):
    """Run one decode (ffmpeg / RAW) under the shared cap. Over the tailnet it also waits for the battery floor. 503 = try again in a moment."""
    if h.read_only:
        ok, why = power.gate(light=True)
        if not ok: return 503, {"error": why or "waiting for power"}
    if not _DECODE.acquire(timeout=3):
        return 503, {"error": "busy decoding other frames: try again in a moment"}
    try:
        return fn()
    finally:
        _DECODE.release()


STREAMS_MAX_PER_SOURCE, STREAMS_MAX_TOTAL = 8, 64               # open event streams on the phone listeners
_STREAMS = {"total": 0, "by": {}}
_STREAMS_LOCK = threading.Lock()
APP_CSP = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'"       # no page of this server may be framed by another site


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"                          # keep-alive: the page polls every 1.5 s, one connection instead of one per request
    timeout = 120                                          # a stalled client cannot hold a thread forever (audit L4)
    server_version = "2T5-DIT+/" + VERSION
    read_only = False
    lan = False                                            # the local-network listener (class LAN): read-only until a phone is paired, private source addresses only
    _consumed = True
    _last = None                                           # (status, body) of the last JSON answer: a phone action's answer is kept under its request id
    _bodyj = None                                          # the parsed body of this request (cached by _body)

    def _page_ok(self):
        if PAGE_TOKEN is None: return True
        hv = self.headers.get("X-DIT-Page")                # the window credential as a header (ui/window-token.js): the cookie goes stale on a restart and a native window may not keep it
        try:
            if hv and __import__("hmac").compare_digest(hv.encode("utf-8", "replace"), PAGE_TOKEN.encode("utf-8")): return True
        except Exception:
            pass
        ck = self.headers.get("Cookie") or ""
        name = "dit_page_%d" % self.server.server_address[1]
        for part in ck.split(";"):
            k, _, v = part.strip().partition("=")
            try:
                if k == name and v and __import__("hmac").compare_digest(v.encode("utf-8", "replace"), PAGE_TOKEN.encode("utf-8")): return True
            except Exception:
                continue                                   # a malformed cookie is simply "no": never an exception
        return False

    def log_message(self, *a): pass

    def _send(self, code, body, ctype="application/json", extra=(), cache="no-store"):
        if not isinstance(body, (bytes, bytearray)):
            self._last = (code, body)
            body = json.dumps(body, default=str).encode()
        enc = []
        if len(body) > 1400 and _compressible(ctype) and "gzip" in (self.headers.get("Accept-Encoding") or "") and not any(k.lower() == "content-range" for k, _v in extra):
            body = _gzip(body); enc = [("Content-Encoding", "gzip")]
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Vary", "Accept-Encoding")
        for k, v in enc: self.send_header(k, v)
        if self.command == "POST" and not self._consumed:        # a body we never read would corrupt the next request on a kept-alive connection
            self.close_connection = True; self.send_header("Connection", "close")
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        if not any(k.lower() == "content-security-policy" for k, _v in extra):      # a route may state its own (the report page: one hashed inline script); two headers would AND together
            self.send_header("Content-Security-Policy", APP_CSP)
        for k, v in extra: self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _file(self, fb):
        """Stream a file from disk with HTTP Range support (video scrubbing): 200 with Accept-Ranges, 206 for a byte range, 416 for an impossible one."""
        try:
            size = os.path.getsize(fb.path)
        except OSError:
            return self._send(404, {"error": "file gone"})
        a, b, code = 0, size - 1, 200
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"^bytes=(\d*)-(\d*)$", rng.strip())
            if not m or (not m.group(1) and not m.group(2)):
                return self._send(416, {"error": "bad range"}, extra=[("Content-Range", "bytes */%d" % size)])
            if m.group(1):
                a = int(m.group(1)); b = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:
                a = max(0, size - int(m.group(2))); b = size - 1
            if a > b or a >= size:
                return self._send(416, {"error": "range not satisfiable"}, extra=[("Content-Range", "bytes */%d" % size)])
            code = 206
        self.send_response(code)
        for k, v in (("Content-Type", fb.ctype), ("Content-Length", str(b - a + 1)), ("Accept-Ranges", "bytes"), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                     ("X-Frame-Options", "DENY"), ("Content-Security-Policy", "frame-ancestors 'none'")):
            self.send_header(k, v)
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (a, b, size))
        self.end_headers()
        try:
            with open(fb.path, "rb") as f:
                f.seek(a)
                left = b - a + 1
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk: break
                    self.wfile.write(chunk); left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True

    def _chunked(self):
        return "chunked" in (self.headers.get("Transfer-Encoding") or "").lower()

    def _read_chunked(self, limit):
        """NATIVE POST-BODY (2026-11-11): a body that arrives as Transfer-Encoding: chunked (Go's reverse proxy sends one when the length is unknown, as the Wails window's WKWebView requests are)
        used to read as EMPTY ({}), so 'Type a project name first.' with the name typed. Read it chunk by chunk, same size limits as a Content-Length body."""
        out = bytearray()
        while True:
            line = self.rfile.readline(65537).split(b";")[0].strip()
            if not line: raise ValueError("bad chunked body")
            try:
                size = int(line, 16)
            except ValueError:
                raise ValueError("bad chunked body") from None
            if size < 0: raise ValueError("bad chunked body")
            if size == 0:
                while self.rfile.readline(65537).strip(): pass            # trailers, up to the blank line
                return bytes(out)
            if len(out) + size > limit: raise ValueError("body too large")
            out += self.rfile.read(size)
            self.rfile.readline(65537)                                    # the CRLF after the chunk

    def _body(self):
        if self._bodyj is not None:                          # a phone action reads it once to fingerprint the request id; the route gets the same object
            return self._bodyj
        j = self._body_read()
        self._bodyj = j
        return j

    def _body_read(self):
        cl = (self.headers.get("Content-Length") or "0").strip() or "0"
        if not (cl.isascii() and cl.isdigit()):                                        # ASCII digits only: no sign, no underscore, no full-width digits
            raise ValueError("the Content-Length is not a number")                   # a fixed sentence: nothing of Python's own error text goes back
        n = int(cl)
        _p = urllib.parse.urlparse(self.path).path
        _lim = 20_000_000 if _p == "/api/luts" else 3_000_000 if _p == "/api/report/logo" else 2_000_000      # a 2 MB logo is 2.7 MB as base64
        if n > _lim: raise ValueError("body too large")
        if self._chunked() and not n:
            raw = self._read_chunked(_lim); n = len(raw)
        else:
            raw = self.rfile.read(n) if n else b"{}"
        self._consumed = True
        self._raw = raw if n else b""                     # exactly the bytes the sender signed (an empty body is signed as empty)
        try:                                                                            # the size is capped above; the depth by the parser's own limit (a RecursionError, never a 500)
            j = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, RecursionError):                                           # bad JSON, bad UTF-8 or too deep: one fixed sentence
            raise ValueError("the body must be a JSON object") from None
        if not isinstance(j, dict): raise ValueError("the body must be a JSON object")
        return j

    def _dispatch(self, method):
        self._bodyj = None
        self._raw = b""
        self._consumed = method != "POST" or not ((self.headers.get("Content-Length") or "").strip().lstrip("0") or self._chunked())
        u = urllib.parse.urlparse(self.path)
        path, qs = u.path, {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if not _host_ok(self.headers.get("Host")):               # DNS rebinding: a page on evil.example that resolves to this Mac sends Host: evil.example (audit H3)
            return self._send(403, {"error": "this address is not one of this machine's own names"})
        self._last = None
        if self.lan:                                                  # the local-network listener: private source addresses only, and only while the switch is on
            if not phone.private_source(self.client_address[0]) or not db.get_setting("phone_lan", False):
                self.close_connection = True
                return self._send(403, {"error": "this listener answers phones on this Mac's own private network only"})
            if method == "GET" and path.startswith("/api/") and path not in phone.LAN_PUBLIC_GET and not phone.device_for(self.headers, self.client_address[0]):
                return self._send(403, {"error": "pair this phone first: the Mac (Setup, Phone) shows a code", "code": "not_paired"})        # before pairing: the page, the live screen and the alerts only
        if config.SYNC_ONLY and path.startswith("/api/") and not path.startswith("/api/sp/") and path not in ("/api/health", "/api/about", "/api/about/notice"):
            return self._send(404, {"error": "not found"})                    # SYNC+'s private service answers its own routes only (X1b walks the whole route table)
        if config.SYNC_ONLY and method == "GET" and not path.startswith("/api/") and path.rstrip("/") not in ("",) and not _sp_static_ok(path):
            return self._send(404, {"error": "not found"})
        if config.PLAYER_ONLY and path.startswith("/api/") and not playerplus.route_ok(method, path):
            return self._send(404, {"error": "not found"})                    # Player+'s private service answers its own routes only (an explicit allow-list, dit/playerplus.py)
        if config.PLAYER_ONLY and method == "GET" and not path.startswith("/api/") and path.rstrip("/") not in ("",) and not playerplus.static_ok(path):
            return self._send(404, {"error": "not found"})
        if not READY and path != "/api/health":
            return self._send(503, {"error": "starting: %s" % (BOOT["why"] or "please wait")}) if path.startswith("/api/") else self._static(path)
        if method == "GET" and path == "/_native/shell":     # the page asks once whether the Mac app's shell is in front (ui/links.js). Only the app answers 'yes' (X-DIT-Shell: 1); a browser gets an empty 'no' instead of a 404 in its console
            return self._send(204, b"")
        if method == "GET" and not path.startswith("/api/"):
            return self._static(path)
        if method == "GET" and path == "/api/live/stream":
            return self._capped_stream(self._sse, qs)
        if method == "GET" and path == "/api/state/stream":              # INSTANT: the state pushed when it changes (read-only, same answer and same viewer rules as GET /api/state)
            return self._capped_stream(self._sse_state, qs)
        if method not in ("GET", "POST"):
            return self._send(405, {"error": "no such method: this server has no delete, replace or edit route"}, extra=[("Allow", "GET, POST")])
        if method == "POST":
            origin = self.headers.get("Origin")
            if origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"):
                return self._send(403, {"error": "cross-origin request refused"})
            if path in FORMAT_POST:                                                # format a backup drive: from the window itself only (page token + owner are enforced below)
                if path in FORMAT_ORIGIN_REQUIRED and not origin:
                    return self._send(403, {"error": "this action is only taken from the 2T5 DIT+ window itself (no Origin)"})
                if _forwarded(self.headers):
                    return self._send(403, {"error": "a forwarded request cannot format a drive"})
            live = _live() or (role.role() == "fenced" and bool(re.match(r"^/api/job/\d+/pause$", path)))      # a fenced machine may still PAUSE a running copy, nothing else
            phone_ctx = None
            if self.read_only and path in phone.PUBLIC_POST:                                                  # the pairing exchange: the code is the credential (dit/phone.py)
                pass
            elif self.read_only and phone.post_allowed(path):                                                 # a PAIRED phone, with Remote actions on, may do exactly this list (default deny)
                phone_ctx = self._phone_gate(path)
                if phone_ctx is None:
                    return
                if not live and path != "/api/phone/forget":
                    return self._send(409, {"error": "this machine is not the primary (role: %s): it is read-only and starts no offload" % role.role()})
            elif path in TOKEN_POST or path.startswith("/api/standalone/") or path.startswith("/api/sp/"):       # finder-open: /api/standalone/* checks loopback + its own token inside dit/standalone.py; /api/sp/* the same, in dit/syncplus.py (no 409 "not live", no page cookie: the shell token is the credential)
                pass
            elif (_owner_path(path) or _LOCAL_WRITE.match(path) or _DRIVE_LOCAL.match(path)) and self.read_only:
                return self._send(403, {"error": "this is an owner action: do it on this machine itself (its own address), not over the tailnet"})
            elif not self.read_only and _page_path(path) and not self._page_ok():
                return self._send(403, {"error": "this action is only taken from the 2T5 DIT+ window itself (an agent uses its door)", "code": "window_token"})      # the window renews its credential and retries by itself (ui/window-token.js): nobody is asked to reload
            else:
                if self.read_only and path != "/api/settings":                                                  # Remote actions never means "any device": a phone does only the list above, nothing else is taken over a network address (/api/settings answers for itself: it names the owner settings)
                    return self._send(403, {"error": "this address is read-only: a paired phone can start, stop and eject, everything else is done on the Mac the cards are plugged into"})
                if not live and not _DRIVE_LOCAL.match(path) and (not _owner_path(path) or path in CARD_SAFETY_POST or path in FORMAT_POST or CARD_SAFETY_POST_RX.match(path)):     # a card-safety record is never written on a standby, fenced or unconfigured Mac
                    return self._send(409, {"error": "this machine is not the primary (role: %s): it is read-only and starts no offload" % role.role()})
            if phone_ctx:
                return self._phone_call(phone_ctx, path, qs)
        return self._run_routes(method, path, qs)

    def _phone_gate(self, path):
        """A phone's action: -> (device, request id), or None after the refusal has been sent. Needs: no proxy headers, no agent header, 'Remote actions' on (leaving, `forget`, works either way), a
        paired-device token, and a request id."""
        ip = self.client_address[0]
        if _forwarded(self.headers):
            self._send(403, {"error": "a forwarded request cannot act as a phone", "code": "forwarded"})
            return None
        if self.headers.get("Authorization") or self.headers.get("X-DIT-Agent"):
            self._send(403, {"error": "a phone does not use the agent door: this is the person's own action", "code": "agent"})
            return None
        dev = phone.device_for(self.headers, ip)
        if not dev:
            self._send(403, {"error": "this phone is not paired: open Setup, Phone on the Mac for a code, then pair from More", "code": "not_paired"})
            return None
        if path == "/api/phone/forget":
            return dev, None
        if not db.get_setting("remote_actions", False):
            self._send(403, {"error": "actions from phones are off on this Mac: switch 'Remote actions' on in Setup, Phone", "code": "remote_actions_off"})
            return None
        rid = self.headers.get(phone.RID_HEADER)
        if not phone.rid_ok(rid):
            self._send(400, {"error": "every phone action carries a request id (X-DIT-Request-Id, 8 to 64 letters, digits, - or _)", "code": "request_id"})
            return None
        return dev, rid

    def _phone_call(self, ctx, path, qs):
        """Run a phone action once: the same request id acts once and answers the same again (a refusal is NOT kept: the preconditions are checked live every time, so a retry in the same sheet can
        succeed); every audit line it writes says via=phone and the device; one line records the verb and the answer."""
        dev, rid = ctx
        try:
            self._body()                                                       # read once; _body() keeps it for the route
        except (ValueError, KeyError):
            return self._send(400, {"error": "the body must be a JSON object"})
        fp = hashlib.sha256(path.encode() + b"|" + (self._raw or b"")).hexdigest()[:16]
        if rid is not None:
            state, saved = phone.idem_begin(dev["id"], rid, fp)
            if state == "replay":
                code, body = saved
                return self._send(code, {**body, "replayed": True} if isinstance(body, dict) else body)
            if state == "busy":
                return self._send(409, {"error": "this request is already being done", "code": "busy"})
            if state == "mismatch":
                return self._send(422, {"error": "this request id was already used for a different action", "code": "request_id_reused"})
        done = False
        try:
            with audit.via("phone", device=dev["name"], device_id=dev["id"]):
                self._run_routes("POST", path, qs)
                code = self._last[0] if self._last else 0
                if path != "/api/phone/forget":
                    try: asked = json.loads(self._raw.decode() or "{}")
                    except ValueError: asked = {}
                    audit.log("phone_action", path=path, rid=rid, status=code, kind="lan" if self.lan else "tailnet", **{k: asked[k] for k in ("verb", "job", "mount", "key") if isinstance(asked, dict) and k in asked})
            if rid is not None and self._last and 200 <= self._last[0] < 300:
                phone.idem_done(dev["id"], rid, self._last)                        # only a success is replayed
                done = True
        finally:
            if rid is not None and not done:
                phone.idem_abort(dev["id"], rid)                                   # a refusal or an error frees the id (F1, F2)
            raise
        if rid is not None:
            if self._last:
                phone.idem_done(dev["id"], rid, self._last)
            else:
                phone.idem_abort(dev["id"], rid)

    def _run_routes(self, method, path, qs):
        ctag = None
        if method == "GET" and COND_GET.match(path):
            ep = changetoken.db_epoch()            # read BEFORE the work: a write during it makes the next poll a miss, never a stale hit
            if ep:
                ctag = '"c%s"' % hashlib.md5(json.dumps([path, sorted(qs.items()) if isinstance(qs, dict) else str(qs), ep, bool(self.read_only)], default=str).encode()).hexdigest()[:16]
                if self.headers.get("If-None-Match") == ctag:
                    return self._send(304, b"", "application/json", [("ETag", ctag)], cache="no-cache")
        for m, rx, fn in ROUTES:
            if m == method:
                mt = rx.match(path)
                if mt:
                    try:
                        body = self._body() if method == "POST" else {}
                        res = fn(*mt.groups(), q=qs, body=body, h=self)
                        if res is SENT: return
                        if method == "POST" and isinstance(res, dict) and self.headers.get("X-DIT-Want-State") == "1" and not config.SYNC_ONLY and path not in FORMAT_POST and not path.startswith(("/api/standalone/", "/api/sp/")) and "_state" not in res:
                            try:                                                    # INSTANT: the page asked for the fresh state with the answer, so it paints the result without waiting for its next poll
                                _c, _b, _t = _state_build(self, None)
                                res = {**res, "_state": json.loads(_b), "_state_etag": _t}
                            except Exception:
                                log.exception("fresh state for %s", path)       # the action itself succeeded: the page falls back to polling
                        if ctag and not isinstance(res, tuple) and not isinstance(res, player.FileBody):
                            return self._send(200, res, "application/json", [("ETag", ctag)], cache="no-cache")
                        if isinstance(res, player.FileBody): return self._file(res)
                        if isinstance(res, tuple): return self._send(*res)
                        return self._send(200, res)
                    except repl.AuthError as e:
                        return self._send(401, {"error": str(e), **getattr(e, "extra", {})})
                    except repl.Busy as e:
                        return self._send(429, {"error": str(e)})
                    except repl.Refused as e:
                        return self._send(409, {"error": str(e)})
                    except (projects.Refused, group.Refused) as e:
                        return self._send(400, {"error": str(e), "can_force": True} if isinstance(e, projects.RefusedForce) else {"error": str(e)})
                    except KeyError as e:
                        a = e.args[0] if e.args else ""
                        return self._send(400, {"error": ("this request is missing '%s'" % a) if isinstance(a, str) and re.fullmatch(r"\w+", a) else str(a or e)})
                    except ValueError as e:
                        if isinstance(e, choice.NeedsConfirm):
                            return self._send(400, {"error": str(e), "confirm": e.flag, "confirm_label": e.label})
                        return self._send(400, {"error": str(e), "can_force": True} if isinstance(e, NeedsForce) else {"error": str(e)})
                    except Exception as e:
                        log.exception("route %s", path)
                        return self._send(500, {"error": "server error: %s" % type(e).__name__})
        self._send(404, {"error": "not found"})

    def _capped_stream(self, fn, qs):
        """The two event streams are open to a phone before it is paired: on the phone listeners only so many stay open at once, in all and from one address (429 beyond). The Mac's own window is not counted."""
        if not self.read_only:
            return fn(qs)
        src = self.client_address[0]
        with _STREAMS_LOCK:
            if _STREAMS["total"] >= STREAMS_MAX_TOTAL or _STREAMS["by"].get(src, 0) >= STREAMS_MAX_PER_SOURCE:
                over = True
            else:
                over = False
                _STREAMS["total"] += 1
                _STREAMS["by"][src] = _STREAMS["by"].get(src, 0) + 1
        if over:
            self.close_connection = True
            return self._send(429, {"error": "too many live streams are open: close one and try again", "code": "too_many_streams"}, extra=[("Retry-After", "5")])
        try:
            return fn(qs)
        finally:
            with _STREAMS_LOCK:
                _STREAMS["total"] -= 1
                n = _STREAMS["by"].get(src, 1) - 1
                if n > 0:
                    _STREAMS["by"][src] = n
                else:
                    _STREAMS["by"].pop(src, None)

    def _sse(self, qs):
        """Server-Sent Events: one `data:` frame every 1/hz s (default 5 Hz, 1..10) built from the engine's own counters. Nothing is
        written to the database and no file is read. `max_s` ends the stream (tests); otherwise it runs until the page goes away."""
        try:
            hz = max(1.0, min(float(qs.get("hz", 5) or 5), 10.0))
            end = time.monotonic() + float(qs["max_s"]) if qs.get("max_s") else None
        except ValueError:
            return self._send(400, {"error": "hz and max_s are numbers"})
        self.send_response(200)
        for k, v in (("Content-Type", "text/event-stream"), ("Cache-Control", "no-store"), ("Connection", "close"), ("X-Accel-Buffering", "no"),
                     ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Content-Security-Policy", "frame-ancestors 'none'")):
            self.send_header(k, v)
        self.end_headers()
        self.close_connection = True
        try:
            self.wfile.write(b"retry: 1000\n\n")
            last_key, last_w = None, 0.0
            while end is None or time.monotonic() < end:
                t0 = time.monotonic()
                snap = live.shared_snapshot(HUB, 0.5 / hz) if HUB is not None else {"t": time.time(), "jobs": [], "finished": [], "queue": [], "peer": live.peer_view()}
                snap = {**snap, "dailies": dailies.live_view(), "drives_pending": len(HUB.pending_drives()) if HUB is not None else 0}          # running proxy / dailies jobs, same channel as the offload progress
                idle = not snap.get("jobs") and not snap.get("dailies")
                key = json.dumps({**snap, "t": 0}, default=str, sort_keys=True)
                # nothing running and nothing changed: one frame every 2 s keeps the page "live"; the 5 Hz stream is for a running copy (review speed-7)
                if not (idle and key == last_key and t0 - last_w < 2.0):
                    self.wfile.write(b"data: " + json.dumps(snap, default=str).encode() + b"\n\n")
                    self.wfile.flush()
                    last_key, last_w = key, t0
                time.sleep(max(0.0, (1.0 if idle else 1.0 / hz) - (time.monotonic() - t0)))
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _sse_state(self, qs):
        """Server-Sent Events: `event: changed` (id = the ETag of the new /api/state answer) whenever the state changes, checked twice a second (every 2 s when nothing has moved for a while);
        `event: ping` every 10 s so the page can tell a quiet stream from a dead one. A frame carries NO state: the page then asks GET /api/state, which applies every rule it already has
        (Host guard, read-only viewer, 304). Nothing is written and no data is exposed that GET /api/state does not give. `max_s` ends the stream (tests). A page that cannot use it keeps polling."""
        try:
            end = time.monotonic() + float(qs["max_s"]) if qs.get("max_s") else None
        except ValueError:
            return self._send(400, {"error": "max_s is a number"})
        if HUB is None:
            return self._send(503, {"error": "starting"})
        self.send_response(200)
        for k, v in (("Content-Type", "text/event-stream"), ("Cache-Control", "no-store"), ("Connection", "close"), ("X-Accel-Buffering", "no"),
                     ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"), ("X-Frame-Options", "DENY"),
                     ("Content-Security-Policy", APP_CSP)):
            self.send_header(k, v)
        self.end_headers()
        self.close_connection = True
        try:
            self.wfile.write(b"retry: 1500\n\n")
            tag, last_w, last_chg = None, time.monotonic(), time.monotonic()
            while end is None or time.monotonic() < end:
                t0 = time.monotonic()
                code, body, tag2 = _state_build(self, tag)
                if code == 200:
                    self.wfile.write(b"event: changed\nid: " + tag2.encode() + b"\ndata: 1\n\n")        # the id is the ETag: a page that already holds it asks for nothing
                    self.wfile.flush()
                    tag, last_w, last_chg = tag2, t0, t0
                elif t0 - last_w >= 10.0:
                    self.wfile.write(b"event: ping\ndata: 1\n\n")
                    self.wfile.flush()
                    last_w = t0
                time.sleep(0.5 if t0 - last_chg < 10.0 else 2.0)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _static(self, path):
        if path in ("/", ""): path = "/standalone.html" if config.PLAYER_ONLY else ("/sync-plus.html" if config.SYNC_ONLY else "/index.html")
        elif path in ("/m", "/m/"): path = "/m.html"            # the phone page: same server, same listeners, a read-only page
        elif path == "/m/sw.js": path = "/sw.js"                # kit service worker (round 2), served under /m/ so it can only control the phone page; the page CSP ('self') applies to it
        p = os.path.normpath(os.path.join(UI, path.lstrip("/")))
        if not (p == UI or p.startswith(UI.rstrip(os.sep) + os.sep)) or not os.path.isfile(p):
            return self._send(404, {"error": "not found"})
        ct = mimetypes.guess_type(p)[0] or "application/octet-stream"
        st = os.stat(p)
        if self.lan and os.path.basename(p) == "m.html":            # the local-network icon is its own Home Screen app: its own name and manifest, so the two icons never share a pairing by mistake (plan 2.5)
            with open(p, "rb") as f:
                data = f.read().replace(b'content="2T5 DIT+"', b'content="2T5 DIT+ LAN"').replace(b'href="/m-manifest.json"', b'href="/m-manifest-lan.json"').replace(b"<title>2T5 DIT+</title>", b"<title>2T5 DIT+ LAN</title>")
            self._send(200, data, ct, extra=[("ETag", '"%x-%x-lan"' % (st.st_mtime_ns, st.st_size))], cache="no-cache")
            return SENT
        if config.STANDALONE_APP and os.path.basename(p) in appfence.BRANDED:      # the standalone apps show their own names (2T5 Player+, 2T5 Sync+) on the pages they share with the embedded copies
            with open(p, "rb") as f:
                data = appfence.brand(os.path.basename(p), f.read())
            self._send(200, data, ct, extra=[("ETag", '"%x-%x-sa"' % (st.st_mtime_ns, len(data)))], cache="no-cache")
            return SENT
        return self._validated(p, st, ct, cookie=not self.read_only and PAGE_TOKEN is not None)

    def _validated(self, p, st, ct, cookie=False):
        """Send a file the browser may keep but must re-check: ETag from its size + mtime, 304 when unchanged (a reload or an app launch costs headers, not 500 KB)."""
        etag = '"%x-%x"' % (st.st_mtime_ns, st.st_size)
        extra = [("ETag", etag)]
        if cookie:
            extra.append(("Set-Cookie", "dit_page_%d=%s; Path=/; HttpOnly; SameSite=Strict" % (self.server.server_address[1], PAGE_TOKEN)))
        if etag in [x.strip() for x in (self.headers.get("If-None-Match") or "").split(",")]:
            self._send(304, b"", ct, extra=extra, cache="no-cache")
            return SENT
        with open(p, "rb") as f:
            data = f.read()
        self._send(200, data, ct, extra=extra, cache="no-cache")
        return SENT

    def do_GET(self): self._dispatch("GET")
    def do_POST(self): self._dispatch("POST")
    def do_DELETE(self): self._dispatch("DELETE")
    def do_PUT(self): self._dispatch("PUT")
    def do_PATCH(self): self._dispatch("PATCH")


class RO(Handler):
    read_only = True


# ---------------- read routes ------------------------------------------------
@route("GET", "/api/window")
def _window_credential(q, body, h):
    """The window credential, for the page itself (ui/window-token.js): handed out only to a caller on this Mac's own address that is not an agent (no Authorization, no X-DIT-Agent) and that says it is the page
    (X-DIT-Window: 1, a header another site cannot send without a CORS preflight, which this server never grants). Same threat model as the cookie: a speed bump against the wrong route, not a wall against a same-user
    process that deliberately asks. An agent keeps using its door (rights-checked, audit-logged). Also sets the cookie again, so a browser tab behaves as before."""
    if h.read_only: return 403, {"error": "this address is read-only: the window credential is only given on this Mac itself", "code": "window_owner"}
    if h.headers.get("Authorization") or h.headers.get("X-DIT-Agent") or h.headers.get("X-DIT-Window") != "1":
        return 403, {"error": "the window credential is only given to the 2T5 DIT+ window itself (an agent uses its door)", "code": "window_agent"}
    origin = h.headers.get("Origin")
    if origin and urllib.parse.urlparse(origin).netloc != h.headers.get("Host"):
        return 403, {"error": "cross-origin request refused", "code": "window_agent"}
    if not _host_ok(h.headers.get("Host"), strict=True):
        return 403, {"error": "the window credential is only given on one of this Mac's own names", "code": "window_agent"}
    if PAGE_TOKEN is None: return {"token": "", "off": True}
    return 200, {"token": PAGE_TOKEN}, "application/json", [("Set-Cookie", "dit_page_%d=%s; Path=/; HttpOnly; SameSite=Strict" % (h.server.server_address[1], PAGE_TOKEN))]

@route("GET", "/api/about")
def _about(q, body, h):
    """The About card (ui/about.js): app, version, build, commit, components (Python, ffmpeg, BRAW) and the bundled notices' names. Read-only; the same in all three apps."""
    from dit import about
    return about.info()


@route("GET", "/api/about/notice")
def _about_notice(q, body, h):
    """The text of ONE bundled notice (Contents/Resources/Notices only; the name must be a listed one)."""
    from dit import about
    t = about.notice_text(q.get("name") or "")
    if t is None:
        return 404, {"error": "no such notice"}
    return 200, t.encode("utf-8"), "text/plain; charset=utf-8"


@route("GET", "/api/health")
def _health(q, body, h):
    if config.PLAYER_ONLY:
        return {"version": VERSION, "about": True, **playerplus.health(READY)}                       # nothing else: no role, no volumes, no jobs
    if config.SYNC_ONLY:
        return {"ok": bool(READY), "version": VERSION, "about": True, **syncplus.health()}         # nothing else: no role, no volumes, no jobs
    if not READY: return {"ok": False, "starting": BOOT["why"] or True, "version": VERSION, "role": role.role()}
    return {"ok": True, "about": True, "update": True, "version": VERSION, "schema": db.schema_version(), "role": role.role(), "live": bool(getattr(HUB, "live", True)), "epoch": role.get().get("epoch"), "now": db.now(), "watcher": HUB.watcher.is_alive(), "ascmhl": __import__("dit.mhl", fromlist=["x"]).available(), "unmounted_diskutil": __import__("dit.unmounted", fromlist=["x"]).STATS, "volumes": len(HUB.vols), "running": list(HUB.running)}

class _SettingsStore:
    """The tiny get/set store dit/updates.py needs, on the settings table."""
    def get(self, k, d=None): return db.get_setting(k, d)
    def set(self, k, v): db.set_setting(k, v)


def _update_status():
    s = _SettingsStore()
    r = updates._result(s, VERSION)
    try:
        selfupdate.preflight(s, VERSION, busy=lambda: bool(HUB.running))
        installable = True
    except selfupdate.UpdateError as e:
        installable = e.code == "busy"                     # busy only waits; every other refusal means this copy cannot install
    return {"enabled": updates.enabled(s), "current": VERSION, "tag": r["tag"], "url": r["url"], "available": r["available"], "installable": bool(r["available"] and installable), "size": r.get("size", 0), "last_result": selfupdate.last_result()}


@route("GET", "/api/braw/runtimes")
def _braw_runtimes(q, body, h):
    """The Blackmagic RAW copies this Mac can use, which one is in use, and the owner's choice ('Use a newer Blackmagic RAW from...': off by default). Reads files only."""
    rts = decoders.braw_runtimes()
    cur = decoders.braw_lib()
    return {"runtimes": rts, "in_use": next((r["id"] for r in rts if r["dir"] == cur), None), "chosen": db.get_setting("braw_runtime_dir", "") or "",
            "bundled": any(r["id"] == "bundled" for r in rts)}


@route("GET", "/api/update")
def _update_get(q, body, h):
    return _update_status()                              # reads what the daily check stored: no network


@route("POST", "/api/update/dismiss")
def _update_dismiss(q, body, h):
    updates.dismiss(_SettingsStore())
    return {"ok": True}


@route("POST", "/api/update/install")
def _update_install(q, body, h):
    """The ONLY way an update is downloaded or installed: a click in this Mac's own window (page token + owner, see OWNER_POST)."""
    s = _SettingsStore()
    try:
        selfupdate.preflight(s, VERSION, busy=lambda: bool(HUB.running))
        started = selfupdate.start_updater(s, VERSION)
    except selfupdate.UpdateError as e:
        return 409, {"ok": False, "code": e.code, "error": e.text}
    return {"ok": True, **started}


@route("POST", "/api/uninstall/plan")
def _uninstall_plan(q, body, h):
    """what an uninstall removes and what stays, in words. Changes nothing. Owner action: this Mac's own window only (OWNER_POST)."""
    out = _installer.uninstall_plan()
    try:
        _installer.uninstall_preflight(busy=lambda: bool(HUB.running))
        out["possible"], out["why_not"] = True, None
    except _installer.InstallError as e:
        out["possible"], out["why_not"] = False, str(e)
    return {"ok": True, **out}


@route("POST", "/api/uninstall")
def _uninstall(q, body, h):
    """{confirm: true, data: "keep"} stops the app's own service and moves its launch file aside; {confirm: true, data: "bin", confirm_data: true} also moves the data folder to the Bin.
    The work runs in a separate one-shot job (the service stops itself). The audit line is written first."""
    body = body or {}
    data = body.get("data", "keep")
    if body.get("confirm") is not True or data not in ("keep", "bin"):
        return 400, {"ok": False, "error": "confirm the uninstall (confirm: true, data: keep or bin)"}
    if data == "bin" and body.get("confirm_data") is not True:
        return 400, {"ok": False, "error": "moving the data to the Bin needs its own confirmation: reports and history go with it (confirm_data: true)"}
    try:
        _installer.uninstall_preflight(busy=lambda: bool(HUB.running))
        audit.log("uninstall_requested", data=data)                 # BEFORE anything moves (with data=bin the audit file goes to the Bin with the data folder)
        started = _installer.start_uninstaller(data=data)
    except _installer.InstallError as e:
        return 409, {"ok": False, "error": str(e)}
    return {"ok": True, **started, "next": "Drag the 2T5 DIT+ app to the Bin to finish."}


def _update_alert(r):
    if r.get("available") and r.get("tag"):
        notify.alert("update_available", "Update available: 2T5 DIT+ %s. Open About to install it." % r["tag"], level="info", dedupe="update:%s" % r["tag"], telegram=False)


_STATE_TAGS: dict = {}          # state_token -> ETag of the full answer made at that token

# GET routes whose answer is a pure function of the database (and the query): they answer 304 from the database change token without running (perf-07). Anything that reads
# memory, a file or the clock (alerts + Telegram queue, clearance + card re-check, live progress, media) is NOT listed.
COND_GET = re.compile(r"^/api/(sync/(state|unmatched|card|report|health)|names|gaps)$")


_STATE_SEQ = __import__("itertools").count(1)       # INSTANT: every full state answer carries seq; a page drops any state older than the newest it has applied (a late poll never undoes a pushed one)


def _os_user():
    """The macOS account this server runs as = the person using DIT+ on this Mac. The page keys the layout it saves (tab order, section order) by it (ui/layoutstore.js). Never leaves this Mac."""
    try:
        import getpass
        return re.sub(r"[^A-Za-z0-9._-]", "_", getpass.getuser() or "")[:64] or "user"
    except Exception:
        return "user"


def _unpaired_lan(h):
    """True for a request on the local-network listener from a phone that is not paired (yet)."""
    try:
        return bool(getattr(h, "lan", False)) and not phone.device_for(h.headers, h.client_address[0], touch=False)
    except Exception:
        return bool(getattr(h, "lan", False))


MINIMAL_ALERT_KEYS = ("id", "kind", "level", "text", "created")


def _minimal_state(st):
    """What a phone that has not paired may read from /api/state: the version, this Mac's role, whether it is live and the alerts' words. No user name, project, settings, cards, drive names or paths."""
    return {"version": st.get("version"), "now": st.get("now"), "role": st.get("role"), "live": st.get("live"), "read_only": True, "minimal": True, "paired": False,
            "alerts": [{k: a.get(k) for k in MINIMAL_ALERT_KEYS} for a in (st.get("alerts") or []) if isinstance(a, dict)][:40]}


def _state_build(h, inm):
    """The /api/state answer for handler h, as (code, body_bytes, tag). 304 (no body) when `inm` (the tag the caller holds) is still current. Shared by GET /api/state, the push stream
    (GET /api/state/stream) and the fresh state attached to a POST answer, so all three say exactly the same thing to the same viewer."""
    # perf-07: when nothing the answer is made of has moved since the answer the page holds (database commits, volumes, link, gap warm-up, re-checks; see dit/changetoken.py),
    # answer 304 BEFORE doing any of the work. A running copy, or any change, gives the full answer.
    mini = _unpaired_lan(h)
    extra = [bool(h.read_only), role.role(), node.configured(), _live(), db.get_setting("remote_actions", False), mini]
    ctok = changetoken.state_token(HUB, extra)
    if ctok and inm and _STATE_TAGS.get(ctok) == inm:
        return 304, b"", inm
    st = {**api.state(HUB), "os_user": _os_user(), "read_only": bool((h.read_only and not db.get_setting("remote_actions", False)) or not _live()), "role": role.role(), "dual": node.configured(), "drive_choice": not h.read_only}
    if mini:
        st = _minimal_state(st)
    # An unchanged screen answers 304 with no body (review speed-7: ~48 KB/s per idle window). The tag ignores the clock and the 'N s ago' link text, which change every second.
    lk = st.get("link") or {}
    # Free space on the internal disk moves by a few bytes all the time; only the rounded percent counts.
    key = {**st, "now": 0, "internal": {"pct": (st.get("internal") or {}).get("pct")}, "link": {k: v for k, v in lk.items() if k not in ("text", "synced_at", "checked_at", "last_ok", "at")}}
    tag = '"%s"' % hashlib.md5(json.dumps(key, default=str, sort_keys=True).encode()).hexdigest()[:16]      # seq is added AFTER the tag: it never makes an unchanged screen look changed
    if ctok:
        if len(_STATE_TAGS) > 16:
            _STATE_TAGS.clear()
        _STATE_TAGS[ctok] = tag
    if inm == tag:
        return 304, b"", tag
    st["seq"] = next(_STATE_SEQ)
    return 200, json.dumps(st, default=str).encode(), tag


@route("GET", "/api/state")
def _state(q, body, h):
    code, body_bytes, tag = _state_build(h, h.headers.get("If-None-Match"))
    return code, body_bytes, "application/json", [("ETag", tag)]

@route("GET", "/api/projects")
def _projects(q, body, h):
    if node.configured():
        return {"projects": db.q("SELECT * FROM project WHERE %s AND id NOT IN (SELECT alias_id FROM alias WHERE tbl='project') ORDER BY name DESC" % dual.LIVE), "active": db.get_setting("active_project_id")}
    return {"projects": db.q("SELECT * FROM project ORDER BY name DESC"), "active": db.get_setting("active_project_id")}

@route("GET", "/api/project/(\\d+)")
def _project(pid, q, body, h): return api.project_detail(int(pid))

@route("GET", "/api/project/(\\d+)/earlier")
def _project_earlier(pid, q, body, h):
    """Earlier versions of a project that lost the newest-wins merge between the two Macs (nothing is lost, it is listed here)."""
    return {"versions": dual.row_history("project", int(pid)) if node.configured() else []}

@route("GET", "/api/job/(\\d+)")
def _job(jid, q, body, h):
    j = db.one("SELECT * FROM job WHERE id=?", (int(jid),))
    if not j: return 404, {"error": "no such job"}
    return {"job": api.job_card(HUB, j), "files": db.q("SELECT f.rel,f.size,f.src_hash,(SELECT GROUP_CONCAT(role||':'||state) FROM job_file_dest d WHERE d.job_id=f.job_id AND d.rel=f.rel) copies FROM job_file f WHERE f.job_id=? ORDER BY f.rel LIMIT 5000", (int(jid),)),
            "events": db.q("SELECT ts,kind,text FROM event WHERE job_id=? ORDER BY id", (int(jid),))}

@route("GET", "/api/library")
def _library(q, body, h):
    try:
        limit, offset = int(q.get("limit") or 300), int(q.get("offset") or 0)
        job = int(q["job"]) if q.get("job") not in (None, "") else None
    except ValueError:
        return 400, {"error": "limit, offset and job are whole numbers"}
    return api.library_page(q.get("q"), limit, offset, job)

def _offline_pic(h):
    """The Resolve-style 'Media Offline' picture (red). Not cached: it must turn back into the real frame the moment the clip is relinked or its drive returns."""
    return h._send(200, relink.offline_svg(), "image/svg+xml", cache="no-store") or SENT

# ---------------- Relink Media: offline clips, relink by folder, find moved files, undo ----------------
@route("GET", "/api/relink/missing")
def _relink_missing(q, body, h):
    pid = int(q["project_id"]) if q.get("project_id") not in (None, "") else None
    m = relink.missing_clips(pid)
    return {"missing": m, "count": len(m), "drives": relink.drives_with_missing()}

@route("GET", "/api/relink/clip")
def _relink_clip(q, body, h):
    jid, rel = proxy.parse_id(q.get("clip_id") or "")
    return relink.info(jid, rel)

@route("POST", "/api/relink/search")
def _relink_search(q, body, h):
    """{folder, clips: [{job_id, rel}, ...] | all_missing: true, project_id?} -> {id}. Poll GET /api/relink/search/<id>."""
    try:
        sid = relink.start_search(body.get("folder"), [(c["job_id"], c["rel"]) for c in body.get("clips") or []], bool(body.get("all_missing")), body.get("project_id"))
    except fsbrowse.Protected as e:
        return 403, {"error": str(e)}
    except FileNotFoundError as e:
        return 404, {"error": str(e)}
    return {"id": sid}

@route("GET", "/api/relink/search/([0-9a-f]+)")
def _relink_search_get(sid, q, body, h):
    try: return relink.get(sid)
    except KeyError: return 404, {"error": "no such search"}

@route("POST", "/api/relink/search/([0-9a-f]+)/cancel")
def _relink_search_cancel(sid, q, body, h):
    try: return relink.cancel(sid)
    except KeyError: return 404, {"error": "no such search"}

@route("POST", "/api/relink/apply")
def _relink_apply(q, body, h):
    """{search, picks: [{job_id, rel, path}]} applies the confirmed results of a search plus the picks the person made (ambiguous / unverified). Database only."""
    try: return relink.apply_search(body.get("search"), body.get("picks"))
    except KeyError: return 404, {"error": "no such search"}

@route("POST", "/api/relink/find-moved")
def _relink_find_moved(q, body, h):
    try: return {"id": relink.start_find_moved(body.get("drive"))}
    except fsbrowse.Protected as e: return 403, {"error": str(e)}
    except FileNotFoundError as e: return 404, {"error": str(e)}

@route("POST", "/api/relink/undo")
def _relink_undo(q, body, h):
    try: return relink.undo(body.get("batch") or "")
    except KeyError as e: return 404, {"error": str(e.args[0])}

@route("GET", "/api/relink/log")
def _relink_log(q, body, h): return {"batches": relink.history()}

@route("GET", "/api/thumb/(\\d+)/(.+)")
def _thumb(jid, rel, q, body, h):
    if relink.is_offline(int(jid), urllib.parse.unquote(rel)) and q.get("kind") != "slate":      # the Media Offline picture instead of the last cached frame (the PDF / HTML reports read the files themselves and keep the real thumbnail: they record what was copied)
        return _offline_pic(h)
    c = db.one("SELECT thumb, meta_json FROM clip WHERE job_id=? AND rel=?", (int(jid), urllib.parse.unquote(rel)))
    if c and q.get("kind") == "slate":                        # the frame the slate was read from (small thumbnail)
        sp = slatereader.thumb_path(int(jid), ((json.loads(c["meta_json"] or "{}")).get("slate_read") or {}).get("thumb"))
        if not sp: return 404, {"error": "no slate frame"}
        return 200, open(sp, "rb").read(), "image/jpeg"
    path = c and c["thumb"]
    if c and q.get("kind"):                                   # first / poster / last / p10 / p50 / p90
        m = json.loads(c["meta_json"] or "{}")
        t = next((x for x in m.get("thumbs") or [] if x["kind"] == q["kind"]), None)
        path = os.path.join(os.path.dirname(c["thumb"] or ""), t["file"]) if t and c["thumb"] else None
    if not path or not os.path.isfile(path): return 404, {"error": "no thumbnail"}
    return h._validated(path, os.stat(path), "image/png" if path.lower().endswith(".png") else "image/jpeg")        # ETag + 304: a thumbnail is fetched once, then only re-checked

# ---------------- built-in player, proxies / dailies, LUTs, power (docs/player-api.md) ----------------
@route("GET", "/api/clips/([^/]+)/play")
def _play(cid, q, body, h): return player.play_doc(cid, request_proxy=False)       # a GET never queues work or writes: the Build button (POST /api/clips/<id>/proxy) starts a proxy

@route("GET", "/api/clips/([^/]+)/media")
def _media(cid, q, body, h):
    activity.touch("player")                                   # the object finder's governor: the player is in use, optional GPU work pauses between prompts
    return _tailnet_media_refused(h) or player.media(cid, q.get("kind"))

@route("GET", "/api/clips/([^/]+)/frame")
def _frame(cid, q, body, h):
    activity.touch("player")
    if _tailnet_media_refused(h): return _tailnet_media_refused(h)
    try: f = int(q["f"]); w = int(q.get("w") or 640)
    except (KeyError, ValueError): return 400, {"error": "f (frame number) and w (pixels) are whole numbers"}
    def go():
        data, err = player.frame(cid, f, w, q.get("lut"))
        if err: return err[0], {"error": err[1]}
        return 200, data, "image/jpeg"
    return _decoding(h, go)

@route("POST", "/api/clips/([^/]+)/proxy")
def _clip_proxy(cid, q, body, h):
    jid, rel = proxy.parse_id(cid)
    return {"ok": True, "proxy": proxy.request(jid, rel, now=True)}

# ---- 2T5 SYNC+: /api/sp/* (all logic, token and loopback check in dit/syncroutes.py + dit/syncplus.py). Only reachable in DIT_SYNC_ONLY mode ----
@route("GET", "/api/sp/(.+)")
def _sp_get(rest, q, body, h): return syncroutes.dispatch("GET", rest, q, body, h) if config.SYNC_ONLY else (404, {"error": "not found"})

@route("POST", "/api/sp/(.+)")
def _sp_post(rest, q, body, h): return syncroutes.dispatch("POST", rest, q, body, h) if config.SYNC_ONLY else (404, {"error": "not found"})
# ---- end SYNC+ ----

# ---- finder-open: the Player app's standalone routes (all logic, token and loopback check in dit/standalone.py) ----
@route("GET", "/api/standalone/(.+)")
def _sa_get(rest, q, body, h): return standalone.dispatch("GET", rest, q, body, h)

@route("POST", "/api/standalone/(.+)")
def _sa_post(rest, q, body, h): return standalone.dispatch("POST", rest, q, body, h)
# ---- end finder-open ----

@route("GET", "/api/luts")
def _luts(q, body, h): return luts.listing()

@route("GET", "/api/luts/([A-Za-z0-9_.-]+)\\.cube")
def _lut_file(lid, q, body, h):
    p = luts.file_for(lid)
    if not p: return 404, {"error": "no such LUT"}
    return 200, open(p, "rb").read(), "text/plain; charset=utf-8"

@route("POST", "/api/luts")
def _lut_upload(q, body, h):
    """Upload a project show LUT: {name, cube: "<.cube text>"}. Validated (size line, row count, ranges); stored in the app data folder."""
    e = luts.add_show(body.get("name"), body.get("cube") or "")
    if body.get("make_default"): db.set_setting("show_lut_id", e["id"])
    return {"ok": True, "lut": e}

@route("GET", "/api/report/logos")
def _logos(q, body, h): return {"logos": logos.listing()}

@route("POST", "/api/report/logo")
def _logo_add(q, body, h):
    """Add a report logo from a picture the person chose or dropped: {name, data: base64}. PNG, JPG or SVG under 2 MB; stored in the app data folder."""
    if h.read_only: return 403, {"error": "logos are added on this Mac itself, not over the tailnet"}
    out = logos.add(body.get("name"), body.get("data")); audit.log("report_logo_add", name=str(body.get("name") or "")[:80])
    return {"ok": True, "logos": out}

@route("POST", "/api/report/logo/drop")
def _logo_drop(q, body, h):
    """Take a logo off the header list (the picture file stays in the data folder: this server never erases a file)."""
    if h.read_only: return 403, {"error": "logos are changed on this Mac itself, not over the tailnet"}
    out = logos.drop(body.get("path")); audit.log("report_logo_off", path=str(body.get("path") or "")[:200])
    return {"ok": True, "logos": out}

@route("GET", "/api/decoders")
def _decoders(q, body, h):
    st = decoders.status()
    for fam in ("braw", "r3d", "arri"):
        if fam in st: st[fam]["needs"] = firstrun.gate(fam)          # null when it can run, else {error:"needs_decoder", dep, how...}
    return {"decoders": st, "ffmpeg": meta_vendor()}

def meta_vendor():
    from dit import meta as _m
    return {k: {"path": v["path"], "ok": v["ok"], "sha256": v["sha256"]} for k, v in _m.vendor_status().items()}

@route("GET", "/api/proxy-presets")
def _presets(q, body, h): return {"presets": dailies.presets()}

@route("POST", "/api/proxy-presets")
def _preset_save(q, body, h): return {"ok": True, "preset": dailies.save_preset(body)}

@route("POST", "/api/proxies")
def _proxies(q, body, h):
    """Queue a proxies / dailies job: {clip_ids:[...] and / or roll: <job id | card label>, preset: <id> or an inline preset, dest: {mode:"default"|"custom", path}, name, top}."""
    p = body.get("preset")
    preset = dailies.get_preset(p) if isinstance(p, str) else dailies.normalize({**(p or {}), "base": (p or {}).get("base")})
    files = dailies.expand_selection(body.get("clip_ids"), body.get("roll"))
    local = [(j, r) for j, r in files if proxy.source_path(j, r)]
    if files and not local:
        return 409, {"error": "the media of these clips is on the other Mac: make the proxies there"}
    jid = dailies.create_job(preset, local, body.get("dest"), body.get("name"), top=bool(body.get("top")))
    return {"ok": True, "job": dailies.job_view(jid), "skipped_other_mac": len(files) - len(local)}

@route("GET", "/api/proxy-jobs")
def _pjobs(q, body, h): return dailies.queue_view()

@route("GET", "/api/queue")
def _queue(q, body, h): return {**dailies.queue_view(with_clips=q.get("clips") != "0", kinds=("dailies", "player", "setup") if q.get("all") else ("dailies",)), "power": power.status()}

@route("POST", "/api/queue/(stop-all|pause-all|resume-all)")
def _queue_all(what, q, body, h):
    if what == "stop-all": return dailies.stop_all()
    return dailies.set_all(what == "pause-all")

@route("POST", "/api/queue/(\\d+)/(move|pause|resume|cancel|retry|stop|start-now)")
def _queue_op(pid, action, q, body, h): return dailies.op(int(pid), action, body.get("to"))

@route("GET", "/api/power")
def _power(q, body, h): return power.status()

@route("POST", "/api/power")
def _power_set(q, body, h):
    ps = body.get("power_saver") or body
    return power.set_settings(ps.get("on"), ps.get("auto"), ps.get("floor_pct"))

@route("GET", "/api/reports")
def _reports(q, body, h):
    if node.configured():
        rows = db.q("SELECT id,level,ref,rev,fmt,sha256,created,project_id,rslot,path FROM report WHERE %s ORDER BY created DESC, id DESC LIMIT 300" % dual.LIVE)
    else:
        rows = db.q("SELECT id,level,ref,rev,fmt,sha256,created,project_id,path FROM report ORDER BY id DESC LIMIT 300")
    for r in rows: r["name"] = os.path.basename(r.pop("path") or "") or None      # REPORT-LINKS: the file name for the button's tooltip (the full path stays on the server)
    names = {}
    for r in rows:                                   # a readable name per report (cached per level+ref), the raw level and ref stay for the buttons
        k = (r["level"], r["ref"])
        if k not in names: names[k] = api.report_title(*k)
        r["title"] = names[k]
    return {"reports": rows, **api.report_groups(rows)}

@route("GET", "/api/report/(\\d+)")
def _report(rid, q, body, h):
    r = db.one("SELECT * FROM report WHERE id=?", (int(rid),))
    if not r or not os.path.isfile(r["path"]): return 404, {"error": "no such report"}
    ct = {"html": "text/html; charset=utf-8", "pdf": "application/pdf", "csv": "text/csv", "json": "application/json"}[r["fmt"]]
    disp = "attachment" if q.get("download") == "1" else "inline"   # REPORT-LINKS: a browser SAVES json/csv (download=1) instead of showing them
    data = open(r["path"], "rb").read()
    hdr = [("Content-Disposition", '%s; filename="%s"' % (disp, os.path.basename(r["path"])))]
    if r["fmt"] == "html":                                                          # the report's ONE inline script (the Copy buttons) runs here by its hash; nothing else may script, and nothing may leave (only the font sheet)
        import re as _re, hashlib as _h, base64 as _b
        ms, _i = [], data.find(b"<script>")                                         # plain find() calls: linear however the file is built
        while _i != -1:
            _j = data.find(b"</script>", _i + 8)
            if _j == -1:
                break
            ms.append(data[_i + 8:_j])
            _i = data.find(b"<script>", _j + 9)
        # the 2T5 document page has three or four inline scripts (theme before paint, table roles, theme toggle, Copy buttons): each runs by its own hash
        sp = "'self'" if not ms else " ".join(sorted({"'sha256-%s'" % _b.b64encode(_h.sha256(x).digest()).decode() for x in ms}))
        hdr.append(("Content-Security-Policy", "default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:; frame-ancestors 'none'; script-src " + sp))
    return 200, data, ct, hdr

@route("GET", "/api/report/(\\d+)/where")
def _report_where(rid, q, body, h):
    """REPORT-LINKS: where a report file lives, for the native window's shell (it opens or saves the file). Only files under DATA/reports are named."""
    r = db.one("SELECT id,fmt,path FROM report WHERE id=?", (int(rid),))
    if not r or not r["path"] or not os.path.isfile(r["path"]): return 404, {"error": "no such report file on this Mac"}
    base, real = os.path.realpath(config.path("reports")), os.path.realpath(r["path"])
    if not real.startswith(base + os.sep): return 403, {"error": "not a report file"}
    return {"id": r["id"], "fmt": r["fmt"], "name": os.path.basename(real), "path": real}

@route("GET", "/api/gear")
def _gear(q, body, h): return {"gear": gear.list_gear(q.get("group")), "last_refresh": db.get_setting("gear_last_refresh"), "assets_url": gear.assets_url(), "pending": db.one("SELECT COUNT(*) n FROM gear WHERE sync_state='new'")["n"]}

@route("GET", "/api/alerts")
def _alerts(q, body, h): return {"alerts": db.q("SELECT * FROM alert ORDER BY id DESC LIMIT 200"), "telegram": notify.status()}

@route("GET", "/api/audit")
def _audit(q, body, h): return {"chain": audit.verify_chain(), "tail": audit.tail(int(q.get("n", 100)))}

@route("GET", "/api/camera-catalogue")
def _catalogue(q, body, h): return cameras.listing()

@route("GET", "/api/camera-rules")
def _rules(q, body, h): return {"rules": ident.FORMAT_RULES}

@route("GET", "/api/index/drives")
def _ixd(q, body, h):
    """?show=live|removed|all (default live) &kind=card|backup drive|ignored|unknown &away_days=N (not attached for more than N days). Each row has kind_label, never_card, days_away, removed."""
    ad = q.get("away_days")
    if ad not in (None, ""):
        if not re.fullmatch(r"\d{1,5}", ad): raise ValueError("away_days is a whole number of days")
        ad = int(ad)
    else: ad = None
    return {"drives": IDX.drives(show=q.get("show") or "live", kind=q.get("kind") or None, away_days=ad)}

def _ix_archive(q):
    a = q.get("archive")
    if a in (None, ""): return None
    if not re.fullmatch(r"\d{1,12}", a): raise ValueError("archive is an archive number")
    return int(a)

def _ix_flag(q, k): return str(q.get(k) or "").lower() in ("1", "true", "yes")

@route("GET", "/api/index/browse")
def _ixb(q, body, h):
    """?drive=<key>&path= [&archive=<id>] [&include_archives=1]. With archive the read-only archived list is browsed (drive is then optional). include_archives adds `archives` (the drive's archived lists)."""
    arch = _ix_archive(q)
    try: return IDX.browse(q["drive"] if arch is None else q.get("drive") or "", q.get("path", ""), archive=arch, include_archives=_ix_flag(q, "include_archives"))
    except LookupError as e: return 404, {"error": str(e)}

@route("GET", "/api/index/search")
def _ixs(q, body, h):
    """?q= [&include_archives=1] [&archive=<id>]. Each hit carries name, attached, icon, facts (codec, duration, resolution), thumb, where_now and archived (+ archive_id, archive_label, note)."""
    arch = _ix_archive(q)
    try: return {"results": IDX.search(q.get("q", ""), include_archives=_ix_flag(q, "include_archives"), archive=arch)}
    except LookupError as e: return 404, {"error": str(e)}

@route("GET", "/api/index/file")
def _ixf(q, body, h):
    """One file's details: ?drive=<key>&path= [&archive=<id>] [&probe=1]. probe=1 reads the file's own technical facts with ffprobe, only when its drive is plugged in (read-only, one file)."""
    probe = _ix_flag(q, "probe")
    if probe and h.read_only and _tailnet_media_refused(h): return _tailnet_media_refused(h)       # an ffprobe of client footage: tailnet_media decides, like frames
    try:
        if probe and h.read_only: return _decoding(h, lambda: IDX.file_detail(q["drive"], q.get("path", ""), archive=_ix_archive(q), probe=True))
        return IDX.file_detail(q["drive"], q.get("path", ""), archive=_ix_archive(q), probe=probe)
    except LookupError as e: return 404, {"error": str(e)}

@route("GET", "/api/index/icon/([A-Za-z0-9_+-]{1,16})\\.png")
def _ixicon(ext, q, body, h):
    png = mediafacts.type_icon_png(ext)
    if not png: return 404, {"error": "no icon for this type (the page draws its own)"}
    return 200, png, "image/png", [("Cache-Control", "max-age=86400")]

def _ix_int(q, k):
    v = q.get(k)
    if v in (None, ""): return None
    if not re.fullmatch(r"\d{1,15}", v): raise ValueError("%s is a whole number" % k)
    return int(v)

def _ix_day(q, k, end=False):
    """YYYY-MM-DD (local day) -> epoch seconds; `end` = the last second of that day."""
    v = q.get(k)
    if v in (None, ""): return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v): raise ValueError("%s is a date like 2026-11-09" % k)
    t = time.mktime(time.strptime(v, "%Y-%m-%d"))
    return int(t + 86399) if end else int(t)

@route("GET", "/api/index/find")
def _ixfind(q, body, h):
    """The file browser's list (docs/BROWSER-API.md). ?drive=<key> &path=<folder, everything below> &archive=<id> &include_archives=1 &q= &kind=video|audio|image|doc|other &ext= &min_size= &max_size= (bytes)
    &from= &to= (YYYY-MM-DD) &sort=name|size|mtime|kind|path|drive &order=asc|desc &limit= &offset=. Reads the saved lists only."""
    arch = _ix_archive(q)
    kind = q.get("kind") or None
    if kind not in (None, "video", "audio", "image", "doc", "other"): raise ValueError("kind is video, audio, image, doc or other")
    ext = q.get("ext") or None
    if ext and not re.fullmatch(r"[A-Za-z0-9_+-]{1,16}", ext): raise ValueError("ext is an extension without the dot")
    try:
        return IDX.find(q=q.get("q", ""), drive=q.get("drive") or None, path=q.get("path", ""), archive=arch, include_archives=_ix_flag(q, "include_archives"), kind=kind, ext=ext,
                        min_size=_ix_int(q, "min_size"), max_size=_ix_int(q, "max_size"), mtime_from=_ix_day(q, "from"), mtime_to=_ix_day(q, "to", True),
                        sort=q.get("sort") or "name", order=q.get("order") or "asc", limit=_ix_int(q, "limit") or 200, offset=_ix_int(q, "offset") or 0)
    except LookupError as e: return 404, {"error": str(e)}

@route("GET", "/api/browser/cards")
def _bwcards(q, body, h):
    """Copied cards (offloads), newest first, for the browser's sidebar. ?project=<id> &limit=. Reads DIT+'s database only."""
    r = browserapi.cards(_ix_int(q, "project"), _ix_int(q, "limit") or 300)
    r["not_copied"] = r.get("not_copied", []) + browserapi.live_waiting_cards(HUB, _ix_int(q, "project"))      # a plugged card that waits with NO job (no backup drive) is still "Not copied yet"
    return r

@route("GET", "/api/browser/card/(\\d+)/files")
def _bwcard(jid, q, body, h):
    """The files of one copied card as browser rows (name, path, size, mtime, icon, facts, thumb, copies). Reads DIT+'s database only; the card itself is never opened."""
    try: return browserapi.card_files(int(jid))
    except LookupError as e: return 404, {"error": str(e)}

@route("GET", "/api/index/([^/]+)/archives")
def _ixar(drive, q, body, h): return IDX.archives(urllib.parse.unquote(drive))

@route("GET", "/api/index/snapshots")
def _ixh(q, body, h): return {"snapshots": IDX.snapshots(q["drive"])}


# ---------------- action routes (loopback, or tailnet when switched on) ------------
@route("POST", "/api/project")
def _pc(q, body, h):
    try:
        pid = projects.create_project(body.get("name"), body.get("client", ""), body.get("descr", ""), body.get("daily_gb", 200), details=body.get("details"), notes=body.get("notes", ""))
    except projects.Refused as e:
        log.warning(projects.refusal_log_line(str(e), body, h.headers)); raise
    if body.get("activate", True): projects.set_active(pid)
    HUB.reconcile_jobs(); return {"id": pid}

@route("GET", "/api/project/name-check")
def _pnamecheck(q, body, h):
    """What the new-project form needs before it creates anything: is the typed name usable as a folder (ok / error), is it already house style, and the auto-formatted version to offer."""
    raw = q.get("name") or ""
    out = {"name": raw.strip(), "house": False, "formatted": projects.house_format_name(raw) if raw.strip() else "", "ok": True, "error": None}
    try:
        n = projects.validate_project_name(raw); out["house"] = bool(projects.PROJECT_RE.match(n))
    except projects.Refused as e:
        out["ok"] = False; out["error"] = str(e); out["fix"] = projects.sanitize_project_name(raw) if raw.strip() else ""
    return out


@route("GET", "/api/project/defaults")
def _pdefaults(q, body, h): return projects.defaults()                  # the last company / DIT / DOP, as plain values for the new-project form

@route("POST", "/api/project/(\\d+)/details")
def _pdetails(pid, q, body, h):
    """Edit the project's details at any time (production company, client, producer, director, DOP, DIT, 1st AC, location, notes). Never blocked by a running copy."""
    return {"ok": True, "details": projects.update_details(int(pid), body or {})}

@route("POST", "/api/project/(\\d+)/rename")
def _prename(pid, q, body, h):
    """Rename a project at any time; folders already copied on backup drives keep their existing names."""
    r = projects.rename_project(int(pid), (body or {}).get("name", ""))
    HUB.reconcile_jobs()
    return {"ok": True, **r}

@route("GET", "/api/project/(\\d+)/report-defaults")
def _prdef_get(pid, q, body, h):
    return {"ok": True, "defaults": projects.report_defaults(int(pid))}

@route("POST", "/api/project/(\\d+)/report-defaults")
def _prdef_set(pid, q, body, h):
    return {"ok": True, "defaults": projects.update_report_defaults(int(pid), body or {})}

@route("POST", "/api/project/active")
def _pa(q, body, h): projects.set_active(int(body["id"])); HUB.reconcile_jobs(); return {"ok": True}

@route("POST", "/api/day")
def _day(q, body, h): return {"id": projects.add_day(int(body["project_id"]), body.get("date"), body.get("label", ""))}

def open_cards_full(day_id):
    return db.q("SELECT id,state,card_label,source_name FROM job WHERE day_id=? AND state NOT IN ('done','cancelled')", (day_id,))


@route("POST", "/api/day/close")
def _dayclose(q, body, h):
    from dit import clearance, gaps
    did = int(body["id"]); d = db.one("SELECT * FROM shoot_day WHERE id=?", (did,))
    if not d: raise ValueError("no such day")
    open_cards = db.q("SELECT id,state FROM job WHERE day_id=? AND state NOT IN ('done','cancelled')", (did,))
    if open_cards and not body.get("force"):                  # the handover goes to post: not while a card is still copying or not safe (send force to close anyway)
        raise NeedsForce("%d %s of this day %s not finished and safe yet (%s). Finish or cancel %s first, or close the day anyway." % (len(open_cards), "card" if len(open_cards) == 1 else "cards", "is" if len(open_cards) == 1 else "are", ", ".join(sorted({c["state"] for c in open_cards})), "it" if len(open_cards) == 1 else "them"))
    finishing = db.q("SELECT id,state,card_label,source_name FROM job WHERE day_id=? AND state='done' AND id IN (%s)" % (",".join(str(int(j)) for j in list(HUB.running)) or "0"), (did,))    # still in the hub: thumbnails, clip lists and reports not finished
    if finishing and not body.get("force"):                   # a card is safe but its clip list, thumbnails and reports are still being made: the hand-off would miss it
        raise NeedsForce("%d card(s) of this day are safe but their clip lists and reports are still being made. Wait a minute and close the day again, or close it anyway (the hand-off will say which cards are missing)." % len(finishing))
    left_out = ["%s (%s)" % (c.get("card_label") or c.get("source_name"), "still copying or not safe" if c["state"] != "done" else "clip lists and reports not finished") for c in list(open_cards_full(did)) + list(finishing)]
    cl = clearance.closing(did)
    if cl["not_cleared"] and db.get_setting("day_close_requires_clearance", False) is True and not body.get("force"):
        raise NeedsForce("%d verified card(s) of this day are not cleared to format in the camera yet (%s). Clear them first, or close the day anyway." % (len(cl["not_cleared"]), ", ".join(str(x["card"] or x["job"]) for x in cl["not_cleared"][:6])))
    db.run("UPDATE shoot_day SET status='closed', closed=? WHERE id=?", (db.now(), did))
    reports.build_day_reports(did); folders = reports.handover(did, incomplete=left_out)
    jobs = db.q("SELECT state,total_bytes FROM job WHERE day_id=?", (did,))
    if cl["gaps_open"] or cl["gaps_unexplained_cards"]:
        notify.alert("gaps_at_close", "Day D%02d closed with %d open gap%s%s. They are listed in the day report." % (d["n"], cl["gaps_open"], "" if cl["gaps_open"] == 1 else "s",
                     (" and expected cards missing: " + ", ".join(cl["gaps_unexplained_cards"])) if cl["gaps_unexplained_cards"] else ""), card_key="end of day", level="warn", dedupe="gapsclose:%d" % did, project_id=d["project_id"])
    notify.alert("day_summary", "Day D%02d closed: %d card(s), %.1f GB. %d card%s verified, %d cleared to format in the camera.%s Day report and Resolve handover folder written." % (d["n"], len(jobs), sum(j["total_bytes"] for j in jobs) / 1e9,
                 cl["verified"], "" if cl["verified"] == 1 else "s", cl["cleared"], "" if all(j["state"] in ("done", "cancelled") for j in jobs) else " Cards outstanding: %d." % sum(1 for j in jobs if j["state"] not in ("done", "cancelled"))),
                 card_key="end of day", level="ok", dedupe="day:%d" % did, project_id=d["project_id"])
    return {"ok": True, "handover": folders, "not_cleared": cl["not_cleared"], "gaps_open": cl["gaps_open"], "verified": cl["verified"], "cleared": cl["cleared"]}

@route("GET", "/api/day/(\\d+)/closing")
def _dayclosing(did, q, body, h):
    from dit import clearance
    if not db.one("SELECT 1 FROM shoot_day WHERE id=?", (int(did),)): return 404, {"error": "no such day"}
    return clearance.closing(int(did))

@route("POST", "/api/camera")
def _cam(q, body, h):
    return {"id": projects.add_camera(int(body["project_id"]), body["label"], body.get("brand", ""), body.get("model", ""), body.get("body_serial", ""), body.get("gear_uid"), body.get("operator", ""),
                                        body.get("formats", ""), body.get("colour", ""), body.get("body_match_ok", False), body.get("lenses", []), body.get("model_id") or None)}

@route("POST", "/api/card")
def _card(q, body, h):
    return {"id": projects.add_card(int(body["project_id"]), body.get("camera_id"), body["card_label"], body.get("operator", ""), body.get("serial", ""), body.get("volume_uuid", ""), body.get("volume_name", ""),
                                     body.get("brand", ""), body.get("model", ""), body.get("capacity"), body.get("gear_uid"))}

@route("POST", "/api/drive/prepare")
def _dp(q, body, h): HUB.prepare_drive(body["mount"], bool(body.get("confirm_card_layout"))); return {"ok": True}

@route("POST", "/api/volume/eject")
def _veject(q, body, h):
    """The Eject button on a verified card or an idle backup drive (door.eject_volume has the safety checks)."""
    _human_only(h)
    try: return door.eject_volume(HUB, body["mount"])
    except door.Denied as e: return e.code, {"error": str(e)}
    except (ValueError, KeyError) as e: return 400, {"error": str(e.args[0]) if e.args else str(e)}

@route("POST", "/api/drive/assign")
def _da(q, body, h):
    projects.assign_drive(int(body["drive_id"]), int(body["project_id"]), body["role"], bool(body.get("force")))
    if not body.get("defer_reconcile"): HUB.reconcile_jobs()
    return {"ok": True}

@route("POST", "/api/drive/unassign")
def _dua(q, body, h):
    n = projects.unassign_drive(int(body["project_id"]), body["role"]); HUB.reconcile_jobs(); return {"ok": True, "drive": n}

# ---- every new drive asks once (dit/choice.py; docs/DRIVE-ASK-ONCE.md) ----
def _human_only(h):
    if h.headers.get("Authorization") or h.headers.get("X-DIT-Agent"):
        raise projects.Refused("choosing what a drive is belongs to the person at the keyboard: an agent can read what is pending but cannot answer")
    audit.log("drive_click", path=h.path.split("?")[0])

@route("GET", "/api/drives/pending")
def _dpend(q, body, h): return HUB.pending_drives()                    # a bare list: new drives (needs_choice) and remembered cards waiting for Copy (kind "start")

@route("GET", "/api/drives/known")
def _dknown(q, body, h): return choice.remembered(HUB)                 # a bare list: Setup -> Drives

@route("GET", "/api/drives/all")
def _dall(q, body, h):
    """EVERY drive the app knows (plugged in and remembered), with role, free space, format protection and the last-seen Mac. Read only; a drive set to Off limits shows name and role only."""
    from dit import alldrives
    return alldrives.listing(HUB, lambda n, u, s: driveformat.protected_name(n) or driveformat.protected_uuid(u, s), fresh=bool((q or {}).get("fresh")))      # ?fresh=1: he opened a dropdown, the Drives tab or the file browser (dit/unmounted.py rescans at most every 10 s)

@route("POST", "/api/drive/mount")
def _dmount(q, body, h):
    """Mount a drive that is connected but not mounted (feat/copy-dropdowns, 2026-11-11). ONLY from his click: the person at the keyboard, audit-logged, never automatic. `diskutil mount <volume>`,
    nothing else (no format, no repair, no SMART). Refused for camera cards, Off limits drives, this Mac's system disk and the STUDIO-SYS-* system drives."""
    _human_only(h)
    from dit import alldrives, unmounted
    key = str((body or {}).get("key") or "").replace("%3A", ":")
    d = next((x for x in alldrives.listing(HUB)["drives"] if x["key"] == key), None)
    if not d:
        return 404, {"error": "That drive is not in the list any more. Reload the page."}
    if d["role"] in ("card", "off_limits", "system") or unmounted.never_offer(d["name"]):
        return 403, {"error": "%s cannot be mounted from here." % d["name"]}
    if d["state"] != "unmounted" or not d.get("mountable") or not d.get("device"):
        return 409, {"error": "%s is not waiting to be mounted (it is %s)." % (d["name"], "already mounted" if d["state"] == "ready" else "not connected")}
    ok, text = unmounted.mount(d["device"], d.get("uuid"), d["name"])
    if not ok:
        return 409, {"error": text}
    return {"ok": True, "name": d["name"], "text": text}

@route("GET", "/api/drives/remembered")
def _drem(q, body, h): return {"drives": choice.remembered(HUB), "card_start": db.get_setting("card_start", "ask")}

@route("POST", "/api/drives/(k[0-9a-f]+|d(?::|%3A)\\d+)/choose")
def _dchoose(key, q, body, h):
    _human_only(h)
    key = key.replace("%3A", ":")
    try: return HUB.choose_drive(key, body.get("role"), body.get("project_id"), body.get("copy"), bool(body.get("confirm_card_layout")), bool(body.get("confirm_leave_off_limits")))
    except KeyError as e: return 404, {"error": e.args[0]}

@route("POST", "/api/drives/(k[0-9a-f]+)/(?:copy|start)")
def _dcopy(key, q, body, h):
    _human_only(h)
    try: return HUB.copy_card(key, (body or {}).get("mount"))
    except KeyError as e: return 404, {"error": e.args[0]}

@route("POST", "/api/drives/(k[0-9a-f]+)/copy-again")
def _dcopy_again(key, q, body, h):
    """the second step from the 'already copied' warning. A typed reason is required; the copy is a new roll. The person's click only."""
    _human_only(h)
    try: return HUB.copy_again(key, (body or {}).get("mount"), (body or {}).get("reason"))
    except KeyError as e: return 404, {"error": e.args[0]}

@route("POST", "/api/job/(\\d+)/discard-duplicate")
def _job_discard_dup(jid, q, body, h):
    """'Remove this unfinished duplicate' (his click only, page token). Refused unless the original holds every file byte-identical by checksum; audit-logged."""
    _human_only(h)
    try: return HUB.discard_duplicate(int(jid), "user")
    except KeyError as e: return 404, {"error": e.args[0]}

@route("POST", "/api/drives/(k[0-9a-f]+)/forget")
def _dforget(key, q, body, h):
    _human_only(h)
    try: return HUB.forget_drive(key)
    except KeyError as e: return 404, {"error": e.args[0]}

@route("POST", "/api/drives/(k[0-9a-f]+|d(?::|%3A)\\d+)/role")
def _drole(key, q, body, h):
    """Setup -> Drives: change the remembered role. Never touches the volume; a drive that becomes 'target' still needs Prepare (POST /api/drive/prepare)."""
    _human_only(h)
    key = key.replace("%3A", ":")
    try: return HUB._rechoose(key, body.get("role"), bool(body.get("confirm_card_layout")), bool(body.get("confirm_leave_off_limits")))               # same as /choose on a remembered drive
    except KeyError as e: return 404, {"error": e.args[0]}

@route("POST", "/api/volume/mark-card")
def _mc(q, body, h): HUB.mark_card(body["mount"]); return {"ok": True}       # raises ValueError (400, plain words) for a volume that is not attached, or that can never be a card

# ---- take drives / cards off the Disks page: a soft remove of INDEX rows only, with Undo; the person at the keyboard, never an agent ----
def _index_keys(body):
    keys = body.get("drives")
    if not isinstance(keys, list) or not keys or len(keys) > 500 or not all(isinstance(k, str) and 0 < len(k) <= 300 for k in keys):
        raise ValueError("drives is a list of 1 to 500 drive keys")
    return keys

@route("POST", "/api/index/forget")
def _ixforget(q, body, h):
    _human_only(h)
    keys = _index_keys(body)
    def busy(mount):
        reading = set(HUB.copying())                 # a verified card whose job is only building reports is free
        for jid in list(HUB.running):
            if (jid in reading and db.one("SELECT 1 FROM job j WHERE j.id=? AND j.source_path=?", (jid, mount))) or db.one("SELECT 1 FROM job_dest WHERE job_id=? AND root=?", (jid, mount)):
                return True
        return False
    r = IDX.forget(keys, busy)
    if r["refused"] and not r["removed"]:
        return 409, {"error": "; ".join("%s: %s" % (x["name"], x["reason"]) for x in r["refused"]), **r}
    return r

@route("POST", "/api/index/restore")
def _ixrestore(q, body, h):
    _human_only(h)
    return IDX.restore(_index_keys(body))

# ---- format a BACKUP drive (never a card): docs/FORMAT-API.md. Every route: this Mac's own window (page cookie + loopback + Origin + no forwarding headers), the person, never an agent or a door verb. ----
def _fmt_gate(h):
    if h.read_only:
        raise driveformat.FormatError(403, "owner", "Format is taken on this Mac itself, in its own window.")
    if _forwarded(h.headers):
        raise driveformat.FormatError(403, "forwarded", "A forwarded request cannot format a drive.")
    if PAGE_TOKEN is not None and not h._page_ok():
        raise driveformat.FormatError(403, "page", "This is only taken from the 2T5 DIT+ window itself.")
    if h.headers.get("Authorization") or h.headers.get("X-DIT-Agent"):
        raise driveformat.FormatError(403, "agent", "Formatting a drive belongs to the person at the keyboard: an agent has no way to do it.")
    if FMT is None:
        raise driveformat.FormatError(409, "not_primary", "This Mac does not format drives (it is not the active Mac).")
    audit.log("drive_click", path=h.path.split("?")[0])


def _fmt(h, fn):
    try:
        _fmt_gate(h)
        return fn()
    except driveformat.FormatError as e:
        return e.status, {"error": e.text, "code": e.code, **e.extra}

@route("POST", "/api/drive/format/review")
def _fmt_review(q, body, h): return _fmt(h, lambda: FMT.review(body.get("drive"), origin=h.headers.get("Origin")))

@route("GET", "/api/drive/format/review")
def _fmt_review_get(q, body, h): return _fmt(h, lambda: FMT.get(session=q.get("session"), ref=q.get("drive")))

@route("POST", "/api/drive/format/arm")
def _fmt_arm(q, body, h): return _fmt(h, lambda: FMT.arm(body))

@route("POST", "/api/drive/format/run")
def _fmt_run(q, body, h): return _fmt(h, lambda: FMT.run(body))

@route("POST", "/api/drive/format/cancel")
def _fmt_cancel(q, body, h): return _fmt(h, lambda: FMT.cancel(body))

@route("POST", "/api/drive/format/checked")
def _fmt_checked(q, body, h): return _fmt(h, lambda: FMT.checked(body))

@route("GET", "/api/drive/format/status")
def _fmt_status(q, body, h): return _fmt(h, lambda: FMT.status(q.get("session")))

@route("GET", "/api/drive/format/eligible")
def _fmt_eligible(q, body, h): return _fmt(h, lambda: {"drives": FMT.eligible(refresh=bool(q.get("refresh"))), "disk_utility": FMT.disk_utility_rows()})

@route("POST", "/api/project/delivery")
def _proj_delivery(q, body, h):
    """Mark a project Delivered / Archived with where the other copy is (LTO tape ID, Cloud location, Post-house receipt, Other), who and when; or withdraw the note. Append-only, replicated."""
    try:
        _fmt_gate(h)
        return driveformat.set_delivery(body)
    except driveformat.FormatError as e:
        return e.status, {"error": e.text, "code": e.code}
    except (ValueError, KeyError, TypeError) as e:
        return 400, {"error": str(e.args[0]) if e.args else str(e)}

@route("POST", "/api/job/(\\d+)/retry")
def _retry(jid, q, body, h): HUB.retry(int(jid)); return {"ok": True}

@route("GET", "/api/job/(\\d+)/log")
def _joblog(jid, q, body, h):
    try:
        return 200, joblog.build(int(jid)).encode(), "text/plain; charset=utf-8"
    except KeyError:
        return 404, {"error": "no such job"}

@route("GET", "/api/wildcards")
def _wc(q, body, h):
    return {"template": db.get_setting("dest_template", None), "tokens": {**wildcards.JOB_TOKENS, **wildcards.CLIP_TOKENS}, "problems": wildcards.validate(q["template"]) if q.get("template") else []}

@route("GET", "/api/wildcards/preview")
def _wc_preview(q, body, h):
    """Live example for the wizard: the template resolved with a real job (the one asked for, else the newest), the tokens with their example value, and what is missing and why."""
    tpl = q.get("template") or ""
    j = db.one("SELECT * FROM job WHERE id=?", (int(q["job"]),)) if q.get("job") else db.one("SELECT * FROM job ORDER BY id DESC LIMIT 1")
    problems = wildcards.validate(tpl) if tpl else []
    if not j:
        return {"job": None, "problems": problems, "path": None, "missing": [], "tokens": [{"token": t, "label": l, "group": "job", "example": "", "have": None, "of": None} for t, l in wildcards.JOB_TOKENS.items()]
                + [{"token": t, "label": l, "group": "clip", "example": "", "have": 0, "of": 0} for t, l in wildcards.CLIP_TOKENS.items()]}
    proj, day = db.one("SELECT name FROM project WHERE id=?", (j["project_id"],)), db.one("SELECT * FROM shoot_day WHERE id=?", (j["day_id"],))
    cam = db.one("SELECT label FROM camera WHERE id=?", (j["camera_id"],)) if j.get("camera_id") else None
    ctx = {"project": proj["name"], "day": day["n"] if day else None, "date": day["date"] if day else None, "camera": chain.slug(cam["label"]) if cam else None, "operator": chain.slug(j.get("operator") or "NoOperator"),
           "roll": j.get("roll") or "ROLL", "card": j.get("card_label"), "volume": j.get("source_name"), "source_folder": j.get("source_name")}
    metas = [json.loads(c["meta_json"] or "{}") for c in db.q("SELECT meta_json FROM clip WHERE job_id=?", (j["id"],))]
    path, missing = (wildcards.resolve(tpl, ctx, metas) if tpl and not problems else (None, []))
    return {"job": j["id"], "card": j.get("card_label") or j.get("source_name"), "problems": problems, "path": path, "missing": missing, "tokens": wildcards.describe(ctx, metas)}

@route("POST", "/api/job/(\\d+)/pause")
def _pause(jid, q, body, h): HUB.pause(int(jid)); return {"ok": True}

@route("POST", "/api/job/(\\d+)/cancel")
def _cancel(jid, q, body, h):
    HUB.cancel_job(int(jid), (body.get("reason") or "cancelled by you")); return {"ok": True}

@route("POST", "/api/job/(\\d+)/resume")
def _resume(jid, q, body, h):
    db.run("UPDATE job SET state='queued', reason=NULL WHERE id=? AND state='paused'", (int(jid),)); HUB.schedule(int(jid)); return {"ok": True}

@route("POST", "/api/job/(\\d+)/auto-identity")
def _auto_identity(jid, q, body, h):
    """The rule 'add / pick the camera the card's own files name, then file the card' for a card already in _UNRESOLVED (also what runs once on the existing cards after the deploy). Human only."""
    _human_only(h)
    try:
        j = HUB.auto_identity(int(jid))
    except (ValueError, projects.Refused) as e:
        return 400, {"error": str(e.args[0]) if e.args else str(e)}
    return {"ok": True, "job": j["id"], "identity": j["identity"]}

@route("POST", "/api/job/(\\d+)/undo-auto-camera")
def _undo_auto_camera(jid, q, body, h):
    try:
        j = HUB.undo_auto_camera(int(jid))
    except (ValueError, projects.Refused) as e:
        return 400, {"error": str(e.args[0]) if e.args else str(e)}
    return {"ok": True, "job": j["id"], "identity": j["identity"]}

@route("GET", "/api/project-root")
def _project_root_status(q, body, h):
    """What is still in the old layout (_DIT-OFFLOADS wrapper, drive-level proxies) on the connected drives, and the last migration (for Undo). Read only."""
    return {"old_layout": projroot.status(), "last": projroot.last_batch(), "busy": bool(HUB.running)}

@route("POST", "/api/project-root/migrate")
def _project_root_migrate(q, body, h):
    """move the old layout to <drive>/<project>/{00-ASSETs/05-PROXIES, 01-DOCs/DIT-REPORTs} (same-volume renames only; a taken name stops that project). The call only plans unless the body says {"dry_run": false}.
    Refused while an offload runs. Human only."""
    _human_only(h)
    dry = (body or {}).get("dry_run", True) is not False         # a plan unless the body says dry_run: false
    if HUB.running and not dry:
        return 409, {"error": "an offload is running: wait until it is finished"}
    try:
        return {"ok": True, **projroot.migrate((body or {}).get("roots") or None, dry_run=dry)}
    except (ValueError, OSError) as e:
        return 400, {"error": str(e)}

@route("POST", "/api/project-root/undo")
def _project_root_undo(q, body, h):
    """Put the last migration back (renames reversed, DB paths restored; nothing copied or deleted). Human only."""
    _human_only(h)
    if HUB.running:
        return 409, {"error": "an offload is running: wait until it is finished"}
    try:
        return {"ok": True, **projroot.undo((body or {}).get("batch"))}
    except (ValueError, OSError) as e:
        return 400, {"error": str(e)}

@route("POST", "/api/job/(\\d+)/refile")
def _refile(jid, q, body, h):
    """Move a resolved card's folders on every connected copy to where its layout says (a same-volume rename; nothing re-copied; the MHL path follows). Human only."""
    _human_only(h)
    try:
        HUB.move_to_layout(int(jid))
    except (ValueError, OSError, projects.Refused) as e:
        return 400, {"error": str(e.args[0]) if e.args else str(e)}
    return {"ok": True, "job": int(jid)}

@route("POST", "/api/job/(\\d+)/resolve-detected")
def _resolve_detected(jid, q, body, h):
    """'Add <detected camera> as Cam A and file this card under it': the one prefilled step when the card's own files name the camera but the project has none."""
    try:
        j = HUB.resolve_detected(int(jid))
    except (ValueError, projects.Refused) as e:
        return 400, {"error": str(e.args[0]) if e.args else str(e)}
    return {"ok": True, "job": j["id"], "identity": j["identity"]}

@route("POST", "/api/job/(\\d+)/resolve")
def _resolve(jid, q, body, h):
    j = HUB.resolve_identity(int(jid), int(body["camera_id"]), body.get("card_label"), body.get("operator"), bool(body.get("write_id_file")))
    return {"ok": True, "job": j["id"], "identity": j["identity"]}

# ---- project folder structure builder (docs/FOLDERS-API.md) ----
def _ft_state(pid):
    from dit import foldertree as ft
    p = db.one("SELECT id,name FROM project WHERE id=?", (pid,))
    if not p:
        raise KeyError("project")
    cur = ft.current(pid)
    legacy_tpl = ft.legacy_tpl(pid)
    out = {"project_id": pid, "project": p["name"], "has_structure": bool(cur and not cur["legacy"]), "legacy": bool(cur is None or cur["legacy"]), "legacy_tpl": legacy_tpl,
           "legacy_example": None, "rev": cur["rev"] if cur else 0, "tree": cur["tree"] if cur and not cur["legacy"] else None, "started_from": cur["started_from"] if cur else None,
           "apply_from_day": cur["apply_from_day"] if cur else None, "roll_reset_daily": bool(cur and cur["roll_reset_daily"]),
           "conflict": [{"id": h["id"], "rev": h["rev"], "who": h["who"], "created": h["created"], "tree": json.loads(h["json"] or "{}")} for h in (cur["conflict"] if cur else [])],
           "from_legacy": ft.from_legacy(legacy_tpl) if (cur is None or cur["legacy"]) else None, "pieces": _ft_pieces(), "cameras": [{"id": c["id"], "label": c["label"], "slug": c.get("slug"),
           "locked": projects.camera_slug_locked(c["id"])} for c in db.q("SELECT * FROM camera WHERE project_id=? ORDER BY id", (pid,))]}
    return out


def _ft_pieces():
    from dit import wildcards
    primary = ["project", "day_dir", "roll_dir", "date", "cam_slug", "card", "kind", "operator"]
    lab = {**wildcards.JOB_TOKENS, **wildcards.CLIP_TOKENS, **wildcards.TREE_TOKENS}
    rows = [{"token": t, "label": lab[t], "group": "main" if t in primary else "more"} for t in primary]
    rows += [{"token": t, "label": l, "group": "more"} for t, l in lab.items() if t not in primary and t != "folder_structure"]
    return rows


@route("GET", "/api/foldertree/project/(\\d+)")
def _ft_get(pid, q, body, h):
    return _ft_state(int(pid))

@route("POST", "/api/foldertree/preview")
def _ft_preview(q, body, h):
    from dit import foldertree as ft
    tree = body.get("tree")
    pid = body.get("project_id")
    name = (db.one("SELECT name FROM project WHERE id=?", (int(pid),)) or {}).get("name") if pid else None
    v = ft.validate(tree, name)
    out = {"problems": v["problems"], "warnings": v["warnings"], "notes": v["notes"], "count": v["count"], "fixed": v["fixed"], "examples": [], "pieces": _ft_pieces()}
    out["diff"] = None
    if pid and not v["problems"]:                               # what saving would change, with how many offloads sit in each folder that is renamed, moved or removed (nothing is written)
        cur = ft.current(int(pid))
        if cur and not cur["legacy"]:
            out["diff"] = ft.diff(cur["tree"], tree, int(pid), name)
    if v["problems"]:
        return out
    proj = name or ft.SAMPLE["project"]
    ctx = ft.sample_ctx(proj)
    j = db.one("SELECT * FROM job WHERE id=?", (int(body["job"]),)) if body.get("job") else None
    if j:                                                       # an example from a real card: its camera, day, operator and card label
        cam = db.one("SELECT * FROM camera WHERE id=?", (j["camera_id"],)) if j.get("camera_id") else None
        day = db.one("SELECT * FROM shoot_day WHERE id=?", (j["day_id"],))
        if cam and day:
            from dit import cardinfo
            ctx = ft.make_ctx(proj, day["n"], day["date"], ft.slug_of(cam["label"]) if not cam.get("slug") else cam["slug"], j.get("kind") or "RV", int(j.get("roll_no") or 1), camera=chain.slug(cam["label"]),
                              operator=chain.slug(j.get("operator") or "NoOperator"), roll=j.get("roll") or "R001", card=j.get("card_label") or "", volume=j.get("source_name") or "")
    for r, lab in (("footage", "Camera cards"), ("sound", "Sound cards"), ("stills", "Photos")):
        kind = ft.KIND_OF_ROLE[r]
        c2 = dict(ctx, kind=kind, roll_dir=ft.roll_dir(int(ctx.get("day") or 1), kind, ctx.get("cam_slug") or "CAM", int(ctx.get("roll_no") or 1)))
        try:
            rel, miss = ft.landing(tree, r, c2, proj)
            out["examples"].append({"role": r, "label": lab, "path": rel, "not_filled": miss})
        except ft.TreeError as e:
            out["examples"].append({"role": r, "label": lab, "path": None, "error": str(e)})
    out["next"] = []
    try:
        c3 = dict(ctx, day=int(ctx.get("day") or 1) + 1, day_dir=ft.day_dir(int(ctx.get("day") or 1) + 1, ctx["date"]), cam_slug="CAMB")
        c3["roll_dir"] = ft.roll_dir(int(c3["day"]), "RV", "CAMB", 1)
        out["next"].append({"label": "Next day, other camera", "path": ft.landing(tree, "footage", c3, proj)[0]})
    except (ft.TreeError, ValueError, KeyError):
        pass
    return out

@route("POST", "/api/foldertree/project/(\\d+)")
def _ft_save(pid, q, body, h):
    from dit import foldertree as ft
    try:
        r = ft.save(int(pid), body.get("tree"), body.get("expect_rev"), "page", apply_from_day=body.get("apply_from_day"), roll_reset_daily=body.get("roll_reset_daily"), started_from=body.get("started_from"))
    except ft.Conflict:
        return 409, {"error": "The structure was changed elsewhere.", **_ft_state(int(pid))}
    except ft.TreeError:
        v = ft.validate(body.get("tree"), (db.one("SELECT name FROM project WHERE id=?", (int(pid),)) or {}).get("name"))
        return 422, {"error": (v["problems"] or [{"msg": "This structure cannot be saved."}])[0]["msg"], "problems": v["problems"]}
    return {"ok": True, "rev": r["rev"], "diff": r["diff"]}

@route("POST", "/api/foldertree/project/(\\d+)/full")
def _ft_full(pid, q, body, h):
    from dit import foldertree as ft
    cur = ft.current(int(pid))
    if not cur or cur["legacy"]:
        raise ValueError("This project has no folder structure yet. Switch to one first.")
    full = ft.with_full(cur["tree"])
    if body.get("preview"):
        return {"count": ft.full_count(cur["tree"])}
    r = ft.save(int(pid), full, body.get("expect_rev", cur["rev"]), "page", started_from=cur["started_from"])
    return {"ok": True, "rev": r["rev"], "added": ft.full_count(cur["tree"]), "diff": r["diff"]}

@route("POST", "/api/foldertree/project/(\\d+)/legacy")
def _ft_legacy(pid, q, body, h):
    from dit import foldertree as ft
    return {"ok": True, "rev": ft.use_original_layout(int(pid), "page")["rev"]}

@route("GET", "/api/foldertree/templates")
def _ft_templates(q, body, h):
    from dit import foldertree as ft
    return {"templates": [{"id": t["id"], "name": t["name"], "builtin": t["builtin"], "tree": t["tree"]} for t in ft.templates()], "default": db.get_setting("default_folder_template", "2T5")}

@route("POST", "/api/foldertree/templates")
def _ft_tpl_save(q, body, h):
    from dit import foldertree as ft
    return {"ok": True, "id": ft.save_template(body.get("name"), body.get("tree"), body.get("id"))}

@route("POST", "/api/foldertree/templates/([^/]+)/hide")
def _ft_tpl_hide(tid, q, body, h):
    from dit import foldertree as ft
    ft.delete_template(urllib.parse.unquote(tid))
    return {"ok": True}

@route("POST", "/api/camera/(\\d+)/slug")
def _cam_slug(cid, q, body, h):
    return {"ok": True, "slug": projects.set_camera_slug(int(cid), body.get("slug"), bool(body.get("confirm")))}

@route("POST", "/api/job/(\\d+)/choose")
def _choose(jid, q, body, h):
    return HUB.choose_role(int(jid), body.get("action"))

@route("GET", "/api/card/(\\d+)")
def _cardrec(jid, q, body, h):
    from dit import cardinfo
    j = db.one("SELECT * FROM job WHERE id=?", (int(jid),))
    if not j:
        return 404, {"error": "no such job"}
    rec = cardinfo.for_job(j)
    return {"job_id": j["id"], "card": rec, "line": cardinfo.line(rec)}

@route("POST", "/api/reverify")
def _rv(q, body, h):
    if body.get("job_ids"): ids = body["job_ids"]
    elif body.get("day_id"): ids = [j["id"] for j in db.q("SELECT id FROM job WHERE day_id=?", (int(body["day_id"]),))]
    else: raise ValueError("send day_id (a shoot day) or job_ids (a list of cards) to verify again")
    if not isinstance(ids, list): raise ValueError("job_ids is a list of card numbers")
    return HUB.reverify([int(i) for i in ids], True)

def _ix_busy(mount): return any((db.one("SELECT 1 FROM job_dest WHERE job_id=? AND root=?", (jid, mount))) for jid in HUB.running)

@route("POST", "/api/index/reindex")
def _rx(q, body, h): return IDX.reindex(body["drive"], _ix_busy, mode=body.get("mode") or "refresh", project=body.get("project"))

@route("POST", "/api/index/([^/]+)/reindex")
def _rx2(drive, q, body, h):
    """{mode: refresh | new_project, project}. refresh = the same project, read again. new_project = the old list is kept as a read-only archive of `project`, then a fresh list starts. Both only read the drive."""
    return IDX.reindex(urllib.parse.unquote(drive), _ix_busy, mode=body.get("mode") or "refresh", project=body.get("project"))

@route("POST", "/api/report/build")
def _rb(q, body, h):
    lvl = body["level"]
    if lvl == "card": reports.build_job_reports(int(body["id"]))
    elif lvl == "day": reports.build_day_reports(int(body["id"]))
    elif lvl == "project": reports.build_project_report(int(body["id"]))
    elif lvl == "clip": reports.build_clip_report(int(body["job_id"]), body["rel"])
    elif lvl == "preset": reports2.build_for_job(int(body["id"]), body.get("preset") or "Auto per card")
    elif lvl in ("thumbs", "clips"):
        doc = reports2.thumb_doc(int(body["id"]), opts=body.get("opts")) if lvl == "thumbs" else reports2.clips_doc(int(body["id"]), body.get("layout") or "Standard", opts=body.get("opts"))
        reports.issue(doc, reports._roots_for_job(int(body["id"])))
    elif lvl == "volume": reports.issue(reports2.volume_doc(int(body["id"]), body["role"]), reports._roots_for_job(int(body["id"])))
    elif lvl == "contact": reports.issue(reports3.contact_doc(int(body["id"]), opts=body.get("opts")), reports._roots_for_job(int(body["id"])))
    elif lvl == "shootday":
        d = db.one("SELECT project_id FROM shoot_day WHERE id=?", (int(body["id"]),))
        reports.issue(reports3.shootday_doc(int(body["id"]), opts=body.get("opts")), reports._roots_for_project(d["project_id"]))
    try:                                                                       # only a report someone asked for in the app (this route) is a Telegram completion; automatic ones are not
        notify.alert("report_built", "Report built (%s%s)." % (lvl, (" #%s" % body["id"]) if body.get("id") is not None else ""), level="ok", dedupe="reportbuilt:%s:%s" % (lvl, body.get("id", body.get("job_id"))))
    except Exception:
        pass
    return {"ok": True}

@route("GET", "/api/export/options")
def _export_opts(q, body, h):
    return {"reports": export.NAMES, "formats": export.FORMATS, "filename_presets": export.PRESETS, "folder": export.remembered_folder(), "layouts": list(reports2.layouts()),
            "ale": {"groups": ale.GROUPS, "match": list(ale.MATCH), "default_groups": ale.DEFAULT_GROUPS}, "csv": csvout.DEFAULTS}

@route("POST", "/api/export/open")
def _export_open(q, body, h):
    """Open (or Reveal in Finder) a file the export just made, on THIS Mac only: loopback listener, never over the tailnet. The path must be an existing regular
    file in a folder the export itself would write to; `open` is given the path as one argument, nothing goes through a shell."""
    p = os.path.realpath(str(body.get("path") or ""))
    if not os.path.isfile(p) or os.path.basename(p).startswith("."):
        return 400, {"error": "that file does not exist"}
    bad = export.folder_ok(os.path.dirname(p))
    if bad:
        return 400, {"error": bad}
    if not body.get("reveal") and os.path.splitext(p)[1].lower() not in (".html", ".pdf", ".csv", ".ale", ".txt", ".json", ".xml", ".fcpxml", ".edl", ".aaf", ".zip", ".xlsx", ".md", ".png", ".jpg", ".jpeg"):
        return 400, {"error": "only documents this app makes can be opened from here (a program or disk image is never opened)"}
    if os.environ.get("DIT_NO_GUI_OPEN"):   # tests/sandboxes: never pop Finder on his screen
        audit.log("export_open_skipped", file=os.path.basename(p), reveal=bool(body.get("reveal")))
        return {"ok": True, "skipped": "DIT_NO_GUI_OPEN"}
    r = subprocess.run(["/usr/bin/open"] + (["-R"] if body.get("reveal") else []) + [p], capture_output=True, text=True, timeout=15)
    if r.returncode != 0:
        return 500, {"error": (r.stderr or "open failed").strip()[:200]}
    audit.log("export_open", file=os.path.basename(p), reveal=bool(body.get("reveal")))
    return {"ok": True}

@route("POST", "/api/export")
def _export(q, body, h):
    try:
        return export.run(body)
    except (ValueError, KeyError) as e:
        return 400, {"error": str(e)}

@route("POST", "/api/export/nle")
def _export_nle(q, body, h):
    """One action, one target: fcpx | premiere | resolve | avid | edl. Exports the synced clips (video + external sound aligned, camera scratch disabled, slate as metadata)."""
    try:
        return nle.run(body)
    except (ValueError, KeyError) as e:
        return 400, {"error": str(e)}

@route("GET", "/api/export/nle/targets")
def _nle_targets(q, body, h):
    try:
        import aaf2; has_aaf = True
    except ImportError:
        has_aaf = False
    res = {"targets": nle.TARGETS, "aaf": has_aaf, "aaf_needs": None if has_aaf else firstrun.gate("aaf_export")}
    scope = None
    if q.get("project_id"): scope = {"kind": "project", "id": int(q["project_id"])}
    elif q.get("day_id"): scope = {"kind": "day", "id": int(q["day_id"])}
    elif q.get("job_id"): scope = {"kind": "job", "id": int(q["job_id"])}
    if scope: res["options"] = nle.options_for(scope)               # every option with enabled + a plain reason when it cannot apply to this scope
    return res

# ---------------- first-run check (docs/first-run.md) ----------------------
@route("GET", "/api/setup/deps")
def _setup_deps(q, body, h):
    if q.get("refresh") in ("1", "true"):
        return _decoding(h, lambda: (200, firstrun.deps_doc(refresh=True)))          # a refresh runs the tool checks: same cap as the decoders
    return firstrun.deps_doc(refresh=False)

@route("GET", "/api/setup/gates")
def _setup_gates(q, body, h): return {"gates": firstrun.gates()}

@route("POST", "/api/setup/deps/([a-z0-9_]+)/install")
def _setup_install(dep, q, body, h): return firstrun.queue_install(dep)

@route("POST", "/api/setup/done")
def _setup_done(q, body, h): return firstrun.mark_done()

def _sync_call(fn):
    try:
        return fn()
    except (ValueError, KeyError) as e:
        return 400, {"error": str(e)}

@route("GET", "/api/sync/state")
def _sync_state(q, body, h):
    return avsync.state_of(int(q["job_id"]), q["rel"]) if q.get("job_id") else {"unmatched": avsync.unmatched()}

@route("GET", "/api/sync/unmatched")
def _sync_unmatched(q, body, h):
    return avsync.unmatched()

@route("POST", "/api/sync/pair")
def _sync_pair(q, body, h):
    """Pair a video clip with a sound file by hand ({vjob,vrel,ajob,arel,[offset_samples|offset_frames],[replace]}). Locks the clip against the automatic matching."""
    return _sync_call(lambda: {"ok": True, "link": avsync.pair(int(body["vjob"]), body["vrel"], int(body["ajob"]), body["arel"], body.get("offset_samples"), body.get("offset_frames"), bool(body.get("replace")))})

@route("POST", "/api/sync/unpair")
def _sync_unpair(q, body, h):
    return _sync_call(lambda: {"ok": True, "links": avsync.unpair(int(body["vjob"]), body["vrel"], body.get("ajob"), body.get("arel"))})

@route("POST", "/api/sync/nudge")
def _sync_nudge(q, body, h):
    return _sync_call(lambda: {"ok": True, "link": avsync.nudge(int(body["vjob"]), body["vrel"], int(body["ajob"]), body["arel"], body.get("delta_frames"), body.get("delta_samples"), body.get("set_samples"))})

@route("POST", "/api/sync/release")
def _sync_release(q, body, h):
    return _sync_call(lambda: {"ok": avsync.release(int(body["vjob"]), body["vrel"])})

# ---------------- sync status, track names, multicam (dit/syncstatus.py, dit/names.py, dit/multicam.py) ----------------
def _int(q, k, req=True):
    v = q.get(k)
    if v in (None, ""):
        if req: raise KeyError(k)
        return None
    try: return int(v)
    except (TypeError, ValueError): raise ValueError("%s must be a number" % k)

def _write_call(fn):
    """The write routes of names / multicam: 400 for a bad value, 422 for a name that clashes, plain sentences, never a stack."""
    from dit import names as _n
    try:
        return fn()
    except _n.NameError_ as e:
        return e.code, {"ok": False, "error": str(e)}
    except (ValueError, KeyError) as e:
        a = e.args[0] if e.args else ""
        return 400, {"ok": False, "error": str(a or e)}
    except (TypeError, AttributeError):
        return 400, {"ok": False, "error": "One of the values has the wrong shape (a list where a number or a name belongs, or the other way round). Nothing was changed."}

@route("GET", "/api/sync/card")
def _sync_card(q, body, h):
    """The sync status of one card: ADVISORY (advisory true), info only. The cleared-to-format panel reads this exact shape; sync never holds up clearing a card."""
    from dit import syncstatus
    try: return syncstatus.card(_int(q, "job_id"))
    except KeyError as e: return 404, {"error": str(e.args[0] if e.args else e)}
    except ValueError as e: return 400, {"error": str(e)}

@route("GET", "/api/sync/report")
def _sync_report(q, body, h):
    from dit import syncstatus
    try:
        rep = syncstatus.report(_int(q, "job_id", False), _int(q, "day_id", False))
        data, ct = syncstatus.render(rep, q.get("fmt") or "json")
    except KeyError as e: return 404, {"error": str(e.args[0] if e.args else e)}
    except ValueError as e: return 400, {"error": str(e)}
    if ct.startswith("application/json"): return rep
    return 200, data, ct                                       # csv / html: the escaped text itself

@route("GET", "/api/sync/health")
def _sync_health(q, body, h):
    from dit import syncstatus
    try: return syncstatus.health(_int(q, "day_id", False), _int(q, "project_id", False))
    except ValueError as e: return 400, {"error": str(e)}

# ---------------- DIT+ Sync tab: lanes, track edits, clip browser (dit/synclanes.py; docs/SYNCPLUS-API.md section 2) ----------------
def _lane_call(fn):
    try:
        return fn()
    except synclanes.Refused as e:
        return e.code, {"error": str(e)}
    except names.NameError_ as e:
        return e.code, {"ok": False, "error": str(e)}

@route("GET", "/api/sync/lanes")
def _sync_lanes(q, body, h):
    return _lane_call(lambda: synclanes.lanes(_int(q, "project_id"), _int(q, "day_id", False), roster=True))

@route("POST", "/api/sync/track")
def _sync_track(q, body, h):
    return _lane_call(lambda: synclanes.track_action(int(body["project_id"]), body, "dit"))

@route("POST", "/api/sync/ops")
def _sync_ops(q, body, h):
    def go():
        synclanes.apply_ops(int(body["project_id"]), body.get("ops"))
        return {"ok": True}
    return _lane_call(go)

@route("GET", "/api/sync/browse")
def _sync_browse(q, body, h):
    return _lane_call(lambda: synclanes.browse(_int(q, "project_id"), q))

@route("GET", "/api/names")
def _names_get(q, body, h):
    from dit import names as _n
    try:
        r = _n.listing(_int(q, "project_id"), q.get("recorder"), _int(q, "job_id", False))
        last = (db.get_setting("nle_names_version", {}) or {}).get(str(_int(q, "project_id")))
        r["export_stale"] = {"count": _n.stale_count(_int(q, "project_id"), last) if last is not None else 0, "since": last}
        return r
    except KeyError as e: return 400, {"error": "this request is missing '%s'" % (e.args[0] if e.args else "")}
    except ValueError as e: return 400, {"error": str(e)}

@route("POST", "/api/names")
def _names_post(q, body, h):
    """Rename a channel / angle / group (a row, never a file edit). One row, or {rows:[...]} (at most 200). name "" resets. -> {ok, effective, previous, supersedes, overridden_by?}"""
    from dit import names as _n
    def one(b):
        return _n.set_name(b["project_id"], b["scope"], b["ref"], b.get("ch", 0), b.get("name", ""), b.get("from_name"), b.get("swap_with"), b.get("on"), who="owner", via="page")
    def go():
        if isinstance(body.get("rows"), list):
            if len(body["rows"]) > _n.MAX_ROWS: raise ValueError("At most %d names in one request" % _n.MAX_ROWS)
            return {"ok": True, "results": [one(r) for r in body["rows"]]}
        return one(body)
    return _write_call(go)

@route("GET", "/api/mc/groups")
def _mc_groups(q, body, h):
    from dit import multicam
    try: return multicam.groups_payload(_int(q, "project_id"), _int(q, "day_id", False))
    except KeyError as e: return 400, {"error": "this request is missing '%s'" % (e.args[0] if e.args else "")}
    except ValueError as e: return 400, {"error": str(e)}

@route("GET", "/api/mc/state")
def _mc_state(q, body, h):
    from dit import multicam
    try: return multicam.state_of(_int(q, "job_id"), q.get("rel") or "")
    except KeyError as e: return 400, {"error": "this request is missing '%s'" % (e.args[0] if e.args else "")}
    except ValueError as e: return 400, {"error": str(e)}

@route("POST", "/api/mc/regroup")
def _mc_regroup(q, body, h):
    from dit import multicam
    return _write_call(lambda: multicam.regroup(body.get("members"), body.get("anchor"), body.get("name"), "owner", "page"))

@route("POST", "/api/mc/split")
def _mc_split(q, body, h):
    from dit import multicam
    return _write_call(lambda: multicam.split(body["gid"], int(body["vjob"]), body["vrel"], "owner", "page"))

@route("POST", "/api/mc/nudge")
def _mc_nudge(q, body, h):
    from dit import multicam
    return _write_call(lambda: multicam.nudge(body["gid"], int(body["vjob"]), body["vrel"], body.get("delta_frames"), body.get("delta_samples"), body.get("set_samples"), "owner", "page"))

@route("POST", "/api/mc/rename")
def _mc_rename(q, body, h):
    from dit import multicam
    return _write_call(lambda: multicam.rename(body["gid"], body.get("name", ""), "owner", "page"))

@route("POST", "/api/mc/release")
def _mc_release(q, body, h):
    from dit import multicam
    return _write_call(lambda: multicam.release(body["gid"], "owner", "page"))

@route("GET", "/api/audio/(\\d+)/(.+)")
def _audio(jid, rel, q, body, h):
    """Play a sound clip in the page: the mix (default) or one track (?track=3), as MP3 made from the verified copy and cached. Byte ranges are honoured so the player can seek."""
    from dit import soundqc, bwf
    if _tailnet_media_refused(h): return _tailnet_media_refused(h)
    rel = urllib.parse.unquote(rel)
    p = avsync.media_path(int(jid), rel)
    if not p: return 404, {"error": "no connected verified copy to play from"}
    info = bwf.read(p)
    track = q.get("track") or "mix"
    if not info.get("ok") or not (track == "mix" or track.isdigit()): return 400, {"error": "cannot play that"}
    dst = os.path.join(config.path("thumbs", str(int(jid))), "preview-%s-%s.mp3" % (hashlib.sha1(rel.encode()).hexdigest()[:12], track))
    if not os.path.isfile(dst):
        r = _decoding(h, lambda: None if soundqc.preview(p, info, track, dst) else (500, {"error": "could not make a preview"}))
        if r: return r
    data = open(dst, "rb").read()
    rng = re.match(r"bytes=(\d*)-(\d*)", h.headers.get("Range") or "")
    if rng and (rng.group(1) or rng.group(2)):
        a = int(rng.group(1) or 0); b = int(rng.group(2)) if rng.group(2) else len(data) - 1
        b = min(b, len(data) - 1)
        return 206, data[a:b + 1], "audio/mpeg", [("Content-Range", "bytes %d-%d/%d" % (a, b, len(data))), ("Accept-Ranges", "bytes")]
    return 200, data, "audio/mpeg", [("Accept-Ranges", "bytes")]

@route("GET", "/api/peaks/(\\d+)/(.+)")
def _peaks(jid, rel, q, body, h):
    """Min / max per bin per channel of a sound clip for the window the Sync lanes show (dit/peaks.py). t0, t1 in seconds (default the whole clip), n bins (default 600, at most 4000). Read-only."""
    from dit import bwf, peaks
    if _tailnet_media_refused(h): return _tailnet_media_refused(h)
    p = avsync.media_path(int(jid), urllib.parse.unquote(rel))
    if not p: return 404, {"error": "no connected verified copy to read from"}
    info = bwf.read(p)
    try:
        t0, t1, n = float(q.get("t0") or 0), float(q.get("t1") or 1e9), int(q.get("n") or 600)
    except ValueError:
        return 400, {"error": "t0 and t1 are seconds, n is a whole number"}
    try:
        r = _decoding(h, lambda: peaks.window(p, info, t0, t1, n))
    except ValueError as e:
        return 404, {"error": str(e)}
    return r if isinstance(r, tuple) else (200, r, "application/json", [("Cache-Control", "no-cache")])

def _with_circled(u):
    """`circled` and `flag` are separate stored fields since 2026-11-08; the user dict already carries both under their own names."""
    return u

@route("POST", "/api/clip/fields")
def _clip_fields(q, body, h):
    """Edit slate / review fields of one clip: scene shot take episode flag label rating caption comment. The newest edit of a field wins."""
    u = _with_circled(slate.set_fields(int(body["job_id"]), body["rel"], body["fields"]))
    return {"ok": True, "user": u, **slate.other_mac_note([int(body["job_id"])])}

@route("POST", "/api/job/(\\d+)/slates")
def _job_slates(jid, q, body, h):
    """Read the slates of a finished job again (background; fills only EMPTY scene / shot / take). Normally this runs by itself after every offload."""
    try:
        return {"ok": True, "queued": slatereader.rescan(int(jid), bool((body or {}).get("force", True)))}
    except ValueError as e:
        return 400, {"error": str(e)}

@route("POST", "/api/clip/fields/bulk")
def _clip_fields_bulk(q, body, h):
    """The same fields set on many clips at once. All clips are checked first; nothing is changed when one is unknown."""
    clips = [(int(c["job_id"]), c["rel"]) for c in body["clips"]]
    for jid, rel in clips:
        if not db.one("SELECT 1 FROM clip WHERE job_id=? AND rel=?", (jid, rel)):
            return 400, {"error": "no such clip: %s" % rel}
    for k, v in body["fields"].items():
        slate.clean(k, v)                                         # refuses a bad value before anything is written
    return {"ok": True, "n": len(clips), "users": [_with_circled(slate.set_fields(jid, rel, body["fields"])) for jid, rel in clips], **slate.other_mac_note([j for j, _ in clips])}

@route("GET", "/api/report/furniture")
def _rfurn(q, body, h):
    hd = db.get_setting("report_header", {}) or {}
    pid = int(q["project"]) if q.get("project") else None
    return {"layouts": reports2.layouts(), "presets": reports2.presets(), "columns": list(reports2.COLS), "roles": [[k, l] for k, l in reports2.ROLES], "auto": db.get_setting("report_preset", "Auto per card"),
            "custom": {"header": hd, "layouts": db.get_setting("report_layouts", {}) or {}, "presets": db.get_setting("report_presets", {}) or {}},
            "project_defaults": projects.report_defaults(pid) if pid else None,
            "header": {k: v for k, v in reports2.header(pid).items() if k != "logos"} if pid else None}

@route("POST", "/api/clip/poster")
def _poster(q, body, h):
    """Per-clip poster override (a frame number) and in / out marks; the thumbnails of that clip are cut again from the verified copy."""
    return clipmeta.set_poster(int(body["job_id"]), body["rel"], body.get("frame"), body.get("mark_in"), body.get("mark_out"))

@route("POST", "/api/gear/refresh")
def _gr(q, body, h): return gear.refresh()

@route("POST", "/api/gear/add")
def _ga(q, body, h): return {"uid": gear.add_local(body["name"], body.get("group", "Cameras"), body.get("brand", ""), body.get("model", ""), body.get("serial", ""))}

@route("POST", "/api/gear/import")
def _gi(q, body, h):
    if h.read_only: return 403, {"error": "loopback only"}
    return {"n": gear.upsert_items(body.get("items", []))}

@route("POST", "/api/settings")
def _set(q, body, h):
    if any(str(k).startswith("locate_") for k in body):
        raise ValueError("locate settings use /api/locate/settings")
    unknown = sorted(k for k in body if k not in config.DEFAULTS and k != "active_project_id")       # active_project_id is handled below, it has no default
    if unknown: raise ValueError("no such setting: %s" % ", ".join(unknown))              # never 'Saved' for a name that saves nothing
    if h.read_only and OWNER_SETTINGS & set(body):
        return 403, {"error": "these settings decide where data goes or who may act: change them on this machine itself, not over the tailnet (%s)" % ", ".join(sorted(OWNER_SETTINGS & set(body)))}
    if h.read_only:                                                                          # 2026-11-19: no setting at all is changed over a network address, not even by a paired phone
        return 403, {"error": "this address is read-only: settings are changed on the Mac itself"}
    if "card_format_allowed" in body:                                       # the card switch is the person at this Mac's own window: never an agent, never a forwarded request (the tailnet listener is refused above, it is an OWNER setting)
        if h.headers.get("Authorization") or h.headers.get("X-DIT-Agent"):
            return 403, {"error": "Allowing card formats belongs to the person at the keyboard: an agent cannot change it.", "code": "agent"}
        if _forwarded(h.headers):
            return 403, {"error": "A forwarded request cannot change this setting.", "code": "forwarded"}
        if not isinstance(body["card_format_allowed"], bool): raise ValueError("card_format_allowed is on or off")
    todo = []
    active_change = None
    for k, v in body.items():
        if k == "active_project_id":                                  # null clears the active project; an id sets it (same checks as the project picker)
            if v is not None and (isinstance(v, bool) or not isinstance(v, int)): raise ValueError("active_project_id is a project id, or null to clear it")
            active_change = (v,)                                          # applied after the whole body is valid: a refused save changes nothing
            continue
        if k in config.DEFAULTS:
            if k == "report_layouts":
                bad = [c for n, cols in (v or {}).items() for c in cols if c not in reports2.COLS]
                if bad: raise ValueError("unknown report column: %s" % ", ".join(sorted(set(bad))))
            if k == "report_presets":
                for n, p in (v or {}).items():
                    if p.get("layout") not in reports2.layouts() and p.get("layout") not in (v or {}) : raise ValueError("preset %s: unknown layout %s" % (n, p.get("layout")))
                    if set(p.get("kinds") or []) - {"card", "thumbs", "clips", "volume", "contact"}: raise ValueError("preset %s: unknown report kind" % n)
            if k == "queue_parallel" and (isinstance(v, bool) or v not in (1, 2)): raise ValueError("queue_parallel is 1 or 2 encodes at a time")
            if k == "auto_dailies_preset" and v:
                dailies.get_preset(v)                                  # KeyError (400) when the preset does not exist
            if k == "algo" and v not in chain.engine.ALGOS: raise ValueError("checksum type is one of: %s" % ", ".join(chain.engine.ALGOS))
            if k == "timecode_mode" and v not in ("jammed", "record-run", "hour-per-roll", "none"): raise ValueError("timecode_mode is jammed, record-run, hour-per-roll or none")
            if k == "sync_multicam" and not isinstance(v, bool): raise ValueError("sync_multicam is on or off")
            if k == "telegram_mode" and v not in notify.MODES: raise ValueError("telegram_mode is 'important' (completions and failures only) or 'everything'")
            if k == "media_mode" and v not in ("raw", "dailies"): raise ValueError("media_mode is raw or dailies")
            if k == "day_close_requires_clearance" and not isinstance(v, bool): raise ValueError("day_close_requires_clearance is on or off")
            for nk, lo, hi, what in (("clearance_verify_max_hours", 0.5, 720, "hours, 0.5 to 720"), ("gap_alert_after_min", 1, 1440, "minutes, 1 to 1440"), ("decode_budget_min", 0, 240, "minutes, 0 to 240 (0 leaves the whole decode check to the idle worker)")):
                if k == nk and (isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not lo <= v <= hi): raise ValueError("%s is a number of %s" % (nk, what))
            if k == "clearance_last_signer" and (not isinstance(v, str) or len(v) > 80): raise ValueError("clearance_last_signer is a name of up to 80 characters")
            if k == "card_start" and v not in ("auto", "ask"): raise ValueError("card_start is 'auto' (a remembered card starts copying when inserted) or 'ask' (it waits for Copy this card)")
            if k in ("make_proxies", "queue_hold", "queue_paused") and not isinstance(v, bool): raise ValueError("%s is on or off" % k)
            if k == "dest_template" and v:
                bad = wildcards.validate(v)
                if bad: raise ValueError("destination template: " + "; ".join(bad))
            if k == "group_rotate_days" and (isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 365): raise ValueError("group_rotate_days is a whole number of days, 1 to 365")
            if k == "group_rotate" and not isinstance(v, bool): raise ValueError("group_rotate is on or off")
            if k == "read_slates" and not isinstance(v, bool): raise ValueError("read_slates is on or off")
            if k == "slate_agent_fill" and not isinstance(v, bool): raise ValueError("slate_agent_fill is on or off")
            if k == "slate_ai_provider" and v not in slateai.PROVIDERS: raise ValueError("slate_ai_provider is one of: " + ", ".join(slateai.PROVIDERS))
            if k == "slate_ai_mode" and v not in slateai.MODES: raise ValueError("slate_ai_mode is cli or api_key")
            if k == "slate_ai_model" and (not isinstance(v, str) or len(v) > 80 or not re.fullmatch(r"[A-Za-z0-9._:/\-]*", v)): raise ValueError("slate_ai_model is a model name")
            if k == "slate_ai_base_url" and (not isinstance(v, str) or (v and not re.fullmatch(r"https?://[A-Za-z0-9._:\-/\[\]]+", v))): raise ValueError("slate_ai_base_url is an http(s) address")
            if k == "nudge_on" and not isinstance(v, bool): raise ValueError("nudge_on is on or off")
            if k == "nudge_state" and (not isinstance(v, dict) or len(json.dumps(v)) > 2000 or not isinstance(v.get("days", []), list)): raise ValueError("nudge_state is a small object {days, shown, snooze}")
            if k == "ui_order" and (not isinstance(v, dict) or len(json.dumps(v)) > 20000): raise ValueError("ui_order is a small object {page: [section ids]}")
            if k == "ui_layout":
                if not isinstance(v, dict) or len(json.dumps(v)) > 40000 or any(not isinstance(u, str) or not isinstance(e, dict) or not isinstance(e.get("rail", []), list) or not isinstance(e.get("sections", {}), dict) or any(not isinstance(x, str) or len(x) > 40 for x in e.get("rail", [])) for u, e in v.items()):
                    raise ValueError("ui_layout is {macOS user: {rail: [tab ids], sections: {page: [section ids]}, cols: {list key: {w: [px]}}}}")
                if any(not isinstance(e.get("view", ""), str) or not re.fullmatch(r"[A-Za-z0-9_-]{0,40}", e.get("view", "")) for e in v.values()):          # the page he was on, a page id
                    raise ValueError("ui_layout view is a page id")
                for u, e in v.items():                                                                  # cols: the column widths a person set, per list; px numbers only
                    cw = e.get("cols", {})
                    if not isinstance(cw, dict) or len(cw) > 200 or any(not isinstance(ck, str) or len(ck) > 200 or not isinstance(ce, dict) or any(
                            not isinstance(n, (int, float)) or isinstance(n, bool) or not 0 < n <= 5000 for n in (ce.get("w", []) if isinstance(ce.get("w", []), list) else [-1]) + list((ce.get("m") or {}).values() if isinstance(ce.get("m", {}), dict) else [-1])) for ck, ce in cw.items()):
                        raise ValueError("ui_layout cols is {list key: {w: [column widths in px]}} or {m: {column: px}}")
            if k == "braw_runtime_dir" and (not isinstance(v, str) or (v and v not in [r["dir"] for r in decoders.braw_runtimes() if r["compatible"]])): raise ValueError("braw_runtime_dir is empty (the copy inside the app) or a Blackmagic RAW copy on this Mac that this app can use")
            if k in ("phone_lan", "phone_start_over", "remote_actions") and not isinstance(v, bool): raise ValueError("%s is on or off" % k)
            if k == "phone_stale_hours" and (isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not 1 <= v <= 720): raise ValueError("phone_stale_hours is a number of hours, 1 to 720")
            if k in ("reserve_gb",) and (not isinstance(v, (int, float)) or v < 0): raise ValueError("reserve_gb must be a number of GB, 0 or more")
            if k == "reserve_gb_by_role" and (not isinstance(v, dict) or any(r not in ("A", "B", "D") or not isinstance(g, (int, float)) or g < 0 for r, g in v.items())): raise ValueError("reserve_gb_by_role is {\"A\": GB, \"B\": GB}")
            if k == "report_preset" and v not in reports2.presets() and v not in (body.get("report_presets") or {}): raise ValueError("unknown preset %s" % v)
            todo.append((k, v))
    if active_change is not None:                                                            # the whole body was valid: now the active project (its own checks may still refuse), then the rest
        if active_change[0] is None:
            db.set_setting("active_project_id", None); audit.log("project_active", project="")
            if repl.REPLICATOR: repl.REPLICATOR.active_project_id = None
        else:
            projects.set_active(active_change[0])
    for k, v in todo:                                                                        # the whole body was valid: now write it
        db.set_setting(k, v); audit.log("setting", key=k, value=v)
        if k == "card_format_allowed": audit.log("card_format_switch", on=bool(v), host=socket.gethostname(), origin=h.headers.get("Origin"))
        if k == "slate_agent_fill" and v or k == "slate_ai_provider" and v != "none": slateagent.kick("setting-on")          # switched on / an AI chosen: clips that were waiting get their turn (debounced)
        if k == "phone_lan": audit.log("phone_lan_switch", on=bool(v))
    if "phone_lan" in body:
        lan_sync(force=True)                                                                  # off closes the port (and every open connection) before this answer is sent; on binds it now
    return {"ok": True}

@route("POST", "/api/alert/(\\d+)/dismiss")
def _ad(aid, q, body, h):
    a = db.one("SELECT active, created FROM alert WHERE id=?", (int(aid),))
    db.run("UPDATE alert SET active=0 WHERE id=?", (int(aid),))
    if a and a["active"]:                                                    # only a person's Dismiss can be undone: remember it (no schema change, the table is replicated)
        now = time.monotonic()
        for k in [k for k, (t, _) in _DISMISSED.items() if now - t > _UNDO_SECS]: _DISMISSED.pop(k, None)
        _DISMISSED[int(aid)] = (now, a["created"])
    return {"ok": True}

_DISMISSED = {}                                                             # alert id -> (time of the Dismiss, the alert's created stamp: an id reused by another database never matches)
_UNDO_SECS = 600

@route("POST", "/api/alert/(\\d+)/restore")
def _alr(aid, q, body, h):
    """Undo of a Dismiss (the alerts drawer, a few minutes). Brings the same row back unless the same condition has since raised a fresh active alert."""
    a = db.one("SELECT id,dedupe,active,created FROM alert WHERE id=?", (int(aid),))
    if not a: raise ValueError("no such alert")
    if a["active"]: return {"ok": True, "restored": False, "reason": "already active"}
    t = _DISMISSED.get(int(aid))
    if t is None or t[1] != a["created"] or time.monotonic() - t[0] > _UNDO_SECS:                       # resolved by itself (the condition cleared) or dismissed long ago: not brought back
        return {"ok": True, "restored": False, "reason": "this alert ended by itself or was dismissed a while ago"}
    if a["dedupe"] and db.one("SELECT id FROM alert WHERE dedupe=? AND active=1", (a["dedupe"],)): return {"ok": True, "restored": False, "reason": "the same alert is active again"}
    db.run("UPDATE alert SET active=1 WHERE id=?", (int(aid),)); return {"ok": True, "restored": True}


# ---------------- replication (primary Mac -> standby Mac) ----------------------------------------------
# Token-checked, read-only on the primary, isolated from the offload path (dit/repl.py). The standby asks; the primary never calls out
# except from its own threads (peer watch, fence notifier).
def _tok(h): repl.check_token(h.headers)

def _nauth(h):
    """Node-to-node routes. In a group: SIGNED requests only (HMAC with the member's key, time, nonce, key epoch); the shared bearer token is refused.
    Without a group (a pair set up by hand, the rollback path): the bearer token as before."""
    if group.enabled():
        try:
            slot = group.verify(h.headers, h.command, h.path, getattr(h, "_raw", b""))
        except group.Refused as e:
            err = repl.AuthError(str(e)); err.extra = {"group_epoch": group.epoch(), "stale": isinstance(e, group.Stale)}
            raise err
        if h.headers.get("X-DIT-Slot") not in (None, "", str(slot)):
            raise repl.AuthError("the slot in the request does not match the signing member")
        return slot
    repl.check_token(h.headers)


def _need_primary():
    if role.role() != "primary": raise repl.Refused("this machine is %s, not the primary: nothing to replicate from here" % role.role())

@route("GET", "/api/repl/status")
def _rstatus(q, body, h): _tok(h); repl.note_pull(h.headers); return repl.status(HUB)

@route("GET", "/api/repl/changes")
def _rchanges(q, body, h):
    _tok(h); _need_primary(); after = int(q.get("after", 0)); repl.note_pull(h.headers, after)
    return repl.changes(after, max(1, min(int(q.get("limit", repl.BATCH)), repl.BATCH)))

@route("GET", "/api/repl/file")
def _rfile(q, body, h):
    _tok(h); _need_primary()
    try: b, sha = repl.file_bytes(q.get("rel", ""))
    except FileNotFoundError: return 404, {"error": "no such file"}
    except ValueError as e: return 400, {"error": str(e)}
    return 200, b, "application/octet-stream", [("X-Sha256", sha)]

@route("GET", "/api/repl/index/manifest")
def _rixm(q, body, h): _tok(h); _need_primary(); return repl.index_manifest()

@route("GET", "/api/repl/index/drive")
def _rixd(q, body, h): _tok(h); _need_primary(); return repl.index_page(q["key"], int(q.get("offset", 0)), min(int(q.get("limit", 20000)), 50000), q.get("sig"))

@route("GET", "/api/repl/audit")
def _raud(q, body, h):
    _tok(h); _need_primary(); b, total = repl.audit_chunk(int(q.get("offset", 0)))
    return 200, b, "application/octet-stream", [("X-Total", str(total))]

# ---------------- calculator door (read-only, loopback and tailnet, no token): same numbers as bin/dit-calc ----------------
def _door_agent(h):
    """-> (agent, rights): anonymous (None, None) when no token is sent; a wrong token is a 401."""
    try:
        return door.authenticate(h.headers)
    except door.Denied as e:
        raise repl.AuthError(str(e))

@route("GET", "/api/door/read/([\\w.]+)")
def _door_read(what, q, body, h):
    ag, rights = _door_agent(h)
    if what == "whoami": return {"agent": ag, "rights": rights or "read (anonymous)"}
    try: return door.read(HUB, what, q)
    except KeyError as e: return 404, {"error": str(e)}

@route("POST", "/api/door/act")
def _door_act(q, body, h):
    if h.read_only: return 403, {"error": "the agent door works on this machine's own address only (loopback), never over the tailnet"}
    ag, rights = _door_agent(h)
    try: return door.act(HUB, ag, rights, body.get("verb", ""), body.get("args") or {})
    except door.Denied as e: return e.code, {"error": str(e)}

# ---------------- agents fill unreadable slates (dit/slateagent.py, docs/slate-agents.md) ----------------
@route("GET", "/api/door/slates/pending")
def _slates_pending(q, body, h):
    """Clips whose slate was found but whose scene / shot / take is empty, with frames, what OCR half-read, the neighbours' values. Reads need no token."""
    try: lim = max(1, min(int(q.get("limit", 20)), 100))
    except ValueError: return 400, {"error": "limit is a number"}
    clips = slateagent.pending(1000 if q.get("count") in ("1", "true") else lim, q.get("project"), q.get("include_checked") in ("1", "true"), q.get("scope", "mine"))
    if q.get("count") in ("1", "true"):                       # light form for the page: how many, and are we online
        return {"enabled": slateagent.enabled(), "n": len(clips), "online": slateagent.online_cached(), "clips": [{"job_id": c["job_id"], "rel": c["rel"]} for c in clips]}
    return {"enabled": slateagent.enabled(), "n": len(clips), "online": slateagent.online_cached(), "clips": clips}

# ---- the AI the user chose reads unreadable slates (dit/slateai.py): provider, key in the Keychain, test, run
@route("GET", "/api/slate-ai/status")
def _ai_status(q, body, h): return {**slateai.status(), "agent": slateagent.status(), "agent_fill": slateagent.enabled()}

@route("POST", "/api/(?:slate-ai|slates/ai)/key")                  # /api/slates/ai/* = the names the page (Setup: Slates) calls; /api/slate-ai/* = the first names. Same handlers.
def _ai_key(q, body, h):
    """Save (or, with an empty key, remove) an API key in the macOS Keychain. This Mac's own address only. The key is never stored elsewhere, logged or returned."""
    p = (body or {}).get("provider")
    try: slateai.key_set(p, (body or {}).get("key", ""))
    except ValueError as e: return 400, {"error": str(e)}
    audit.log("slate_ai_key", provider=p, saved=bool(((body or {}).get("key") or "").strip()))
    return {"ok": True, "provider": p, "key_saved": bool(slateai.key_get(p)), "key_set": slateai.keys_set(refresh=True)}

@route("POST", "/api/(?:slate-ai|slates/ai)/test")
def _ai_test(q, body, h): return slateai.test_sample()

@route("POST", "/api/slate-ai/run")
def _ai_run(q, body, h):
    ok, why = slateai.ready()
    if not ok: return 409, {"error": why}
    if slateai._last["running"]: return 409, {"error": "a run is already going"}
    slateagent._state["proc"] = slateai.Job(only=(body or {}).get("only"), dry=bool((body or {}).get("dry_run")), max_clips=int((body or {}).get("max_clips", 8)))
    return {"ok": True, "started": True}

@route("GET", "/api/door/slates/status")
def _slates_status(q, body, h): return slateagent.status()

@route("GET", "/api/door/slates/([^/]+)/(frame|crop)")
def _slates_image(cid, kind, q, body, h):
    if _tailnet_media_refused(h): return _tailnet_media_refused(h)
    def go():
        try:
            jid, rel = proxy.parse_id(cid)
            t = float(q.get("t", 0))
            j = slateagent.frame_jpeg(jid, rel, t, int(q.get("w", slateagent.FRAME_W))) if kind == "frame" else slateagent.crop_jpeg(jid, rel, t)
        except (KeyError, ValueError) as e:
            return 404, {"error": str(e)}
        return 200, j, "image/jpeg"
    return _decoding(h, go)

def _slate_verb(verb, cid, body, h):
    if h.read_only: return 403, {"error": "the agent door works on this machine's own address only (loopback), never over the tailnet"}
    ag, rights = _door_agent(h)
    try: return door.act(HUB, ag, rights, verb, {**(body or {}), "clip_id": cid})
    except door.Denied as e: return e.code, {"error": str(e)}

@route("POST", "/api/door/slates/([^/]+)/claim")
def _slates_claim(cid, q, body, h): return _slate_verb("slate.claim", cid, body, h)

@route("POST", "/api/door/slates/([^/]+)/fill")
def _slates_fill(cid, q, body, h): return _slate_verb("slate.fill", cid, body, h)

@route("POST", "/api/door/slates/([^/]+)/skip")
def _slates_skip(cid, q, body, h): return _slate_verb("slate.skip", cid, body, h)

def _slate_person(fn, *a):
    try: return fn(*a)
    except slateagent.Refused as e: return e.code, {"error": str(e)}

@route("POST", "/api/clip/([^/]+)/slate/accept-suggestion")
def _slate_accept(cid, q, body, h): return _slate_person(slateagent.accept_suggestion, cid, (body or {}).get("fields"))

@route("POST", "/api/clip/([^/]+)/slate/dismiss-suggestion")
def _slate_dismiss(cid, q, body, h): return _slate_person(slateagent.dismiss_suggestion, cid)

@route("POST", "/api/clip/([^/]+)/slate/restore-suggestion")
def _slate_restore(cid, q, body, h): return _slate_person(slateagent.restore_suggestion, cid)

@route("POST", "/api/clip/([^/]+)/slate/undo-agent")
def _slate_undo(cid, q, body, h): return _slate_person(slateagent.undo_agent, cid)

@route("GET", "/api/group")
def _grp(q, body, h): return group.state()

@route("POST", "/api/group/make")
def _grp_make(q, body, h): return group.make_group(body.get("name"), body.get("url"))

@route("POST", "/api/group/invite")
def _grp_inv(q, body, h): return group.invite("owner", int(body.get("ttl", group.CODE_TTL)), body.get("url"))

@route("POST", "/api/group/join-request")
def _grp_join(q, body, h):
    """Called by a joining machine; the one-time code is the credential (single use, time limited)."""
    if "code" in body: return 400, {"error": "the join code must never be sent: update the other machine to this version of 2T5 DIT+ and try again"}
    try: return group.join_request(None, body["uuid"], body.get("name") or "machine", body.get("url"), want_slot=body.get("want_slot"), code_id=body["code_id"], proof=body.get("proof"))
    except group.Refused as e: return 403, {"error": str(e)}

@route("POST", "/api/group/accept")
def _grp_accept(q, body, h):
    """On the joining machine: ask the keeper (its address) with the code, then become a member under the slot it assigns."""
    import urllib.request as ur
    if not _keeper_addr_ok(body.get("keeper")): return 400, {"error": "the address of the machine that made the group must be on this network or the tailnet (a private, tailnet or .local address, or a host ending the launch file allows), not a public one"}
    n = node.get() if node.configured() else {"uuid": db.get_setting("machine_uuid") or __import__("uuid").uuid4().hex}
    if not db.get_setting("machine_uuid"): db.set_setting("machine_uuid", n["uuid"])
    r = ur.Request(body["keeper"].rstrip("/") + "/api/group/join-request", method="POST", headers={"Content-Type": "application/json"},
                   data=json.dumps({"code_id": group.code_id_of(body["code"]), "proof": group.join_proof(group.wrap_key_of(body["code"]), n["uuid"]), "uuid": n["uuid"], "name": body.get("name") or socket.gethostname(), "url": body.get("url"), "want_slot": node.slot() if node.configured() else None}).encode())
    try:
        with ur.urlopen(r, timeout=15) as x: resp = json.loads(x.read().decode())
    except Exception as e:
        raise repl.Refused("the keeper refused or is not reachable: %s" % getattr(e, "reason", e))
    return group.accept_join(resp, body["code"], n["uuid"], body.get("name") or socket.gethostname(), body.get("url"))

@route("GET", "/api/group/members")
def _grp_members(q, body, h):
    _nauth(h)
    return group.members_payload()

@route("POST", "/api/group/rekey")
def _grp_rekey(q, body, h):
    if not group.enabled(): return 409, {"error": "this machine is not in a group"}
    try: return group.rekey_serve(h.headers, h.command, h.path, h._raw)
    except group.Refused as e: raise repl.AuthError(str(e))

@route("POST", "/api/group/pairkey")
def _grp_pairkey(q, body, h):
    if not group.enabled(): return 409, {"error": "this machine is not in a group"}
    try: return group.pairkey_serve(h.headers, h.command, h.path, h._raw)
    except group.Refused as e: raise repl.AuthError(str(e))

@route("POST", "/api/group/revoke")
def _grp_rev(q, body, h): return group.revoke(int(body["slot"]))

@route("POST", "/api/group/rotate")
def _grp_rot(q, body, h): return group.rotate()

@route("GET", "/api/live")
def _live_now(q, body, h): return live.snapshot(HUB) if HUB is not None else {"jobs": [], "finished": [], "queue": [], "peer": live.peer_view()}

@route("GET", "/api/live/files")
def _live_files(q, body, h):
    r = (getattr(HUB, "running", {}) or {}).get(int(q.get("job", 0)))
    return {"files": r["progress"].tele.files_listing() if r else []}

@route("GET", "/api/live/speed-history")
def _live_hist(q, body, h):
    return {"rows": db.q("SELECT * FROM disk_speed ORDER BY id DESC LIMIT ?", (min(int(q.get("n", 200)), 2000),))}

@route("GET", "/api/expect")
def _exp_get(q, body, h):
    sc, ref = q.get("scope", "project"), int(q["id"])
    mine = expect.get(sc, ref)
    if sc == "project": eff = expect.effective(ref)
    elif sc == "day": eff = expect.effective(db.one("SELECT project_id FROM shoot_day WHERE id=?", (ref,))["project_id"], ref)
    else:
        c = db.one("SELECT project_id FROM camera WHERE id=?", (ref,)); eff = expect.effective(c["project_id"], None, ref)
    return {"scope": sc, "id": ref, "set_here": mine, "effective": eff, "predicted": expect.predicted(eff, db.one("SELECT * FROM camera WHERE id=?", (ref,)) if sc == "camera" else None)}

@route("POST", "/api/expect")
def _exp_set(q, body, h):
    res = (expect.merge_ if body.get("merge") else expect.set_)(body.get("scope", "project"), int(body["id"]), body.get("settings") or {})
    audit.log("expect_set", scope=body.get("scope"), id=body["id"], settings=res)
    return {"ok": True, "set_here": res}


# ---------------- card safety: cleared to format, decode check, gap check (spec 2026-11-08) ----------------
def _cs_err(fn):
    """Run a card-safety action and map its refusals: Conflict -> 409 (with the fresh panel / blockers), unknown id -> 404, bad input -> 400 (ValueError is mapped by the caller)."""
    from dit import clearance
    try:
        return fn()
    except clearance.Conflict as e:
        return 409, {"error": str(e), **getattr(e, "extra", {})}
    except KeyError as e:
        a = str(e.args[0]) if e.args else ""
        if re.fullmatch(r"\w+", a):
            return 400, {"error": "this request is missing '%s'" % a}
        return 404, {"error": a or "not found"}
    except PermissionError as e:
        return 409, {"error": str(e)}

@route("GET", "/api/clearance/(\\d+)")
def _clr_get(jid, q, body, h):
    from dit import clearance
    return _cs_err(lambda: clearance.panel(HUB, int(jid)))

@route("POST", "/api/clearance/(\\d+)/recheck-card")
def _clr_recheck(jid, q, body, h):
    from dit import clearance
    return _cs_err(lambda: clearance.recheck_card(HUB, int(jid), force=bool(body.get("force"))))

@route("POST", "/api/clearance/sign")
def _clr_sign(q, body, h):
    from dit import clearance
    return _cs_err(lambda: clearance.sign(HUB, body))

@route("POST", "/api/clearance/withdraw")
def _clr_wd(q, body, h):
    from dit import clearance
    return _cs_err(lambda: clearance.withdraw(HUB, body))

@route("GET", "/api/clearances")
def _clr_list(q, body, h):
    from dit import clearance
    return {"clearances": clearance.list_(q.get("project"), q.get("day"), q.get("job"), q.get("state"))}

@route("GET", "/api/job/(\\d+)/decode")
def _decode_get(jid, q, body, h):
    if not db.one("SELECT 1 FROM job WHERE id=?", (int(jid),)): return 404, {"error": "no such job"}
    return clipmeta.decode_summary(int(jid), q.get("state"), min(int(q.get("limit", 200)), 1000), int(q.get("offset", 0)))

@route("POST", "/api/job/(\\d+)/decode/recheck")
def _decode_recheck(jid, q, body, h):
    if not db.one("SELECT 1 FROM job WHERE id=?", (int(jid),)): return 404, {"error": "no such job"}
    rels = body.get("rels")
    if rels is not None:
        if not isinstance(rels, list) or len(rels) > 1000: raise ValueError("rels must be a list of at most 1000 files")
        known = {r["rel"] for r in db.q("SELECT rel FROM clip WHERE job_id=?", (int(jid),))}
        for r in rels:
            if not isinstance(r, str) or r.startswith("/") or ".." in r.split("/") or "\x00" in r or r not in known:
                raise ValueError("that file is not part of this offload")
    return _cs_err(lambda: clipmeta.recheck_decode(int(jid), rels, bool(body.get("override_power"))))

@route("GET", "/api/gaps")
def _gaps_get(q, body, h):
    from dit import gaps
    return gaps.compute(int(q["project"]), q.get("camera"), q.get("day"))

@route("POST", "/api/gaps/explain")
def _gaps_explain(q, body, h):
    from dit import gaps, safetyutil
    if safetyutil.is_fenced(): return 409, {"error": "This Mac is fenced; do it on the active Mac."}
    return _cs_err(lambda: gaps.explain(int(body["project_id"]), body.get("camera_label", ""), body.get("scope", "clip"), body.get("keys"), body.get("title"), body.get("who"), body.get("note")))

@route("POST", "/api/gaps/reopen")
def _gaps_reopen(q, body, h):
    from dit import gaps, safetyutil
    if safetyutil.is_fenced(): return 409, {"error": "This Mac is fenced; do it on the active Mac."}
    return _cs_err(lambda: gaps.reopen(int(body["id"]), body.get("who"), body.get("note")))

@route("GET", "/api/calc/running")
def _crun(q, body, h): return expect.running(int(q["project"]))

@route("GET", "/api/calc/card-minutes")
def _ccm(q, body, h): return {"gb_min": float(q["gb_min"]), "minutes": expect.card_minutes(float(q["gb_min"]))}

@route("GET", "/api/calc/library")
def _clib(q, body, h): return calc.load()

@route("GET", "/api/calc/cameras")
def _ccams(q, body, h): return {"cameras": calc.cameras(), "library": calc.load()["version"]}

@route("GET", "/api/calc/formats")
def _cfmt(q, body, h): return {"formats": calc.formats(q.get("camera")), "library": calc.load()["version"]}

@route("GET", "/api/calc/rate")
def _crate(q, body, h): return calc.rate(q.get("camera"), q.get("codec"), q.get("res"), q.get("fps"), q.get("setting"), int(q.get("audio_ch", 0) or 0))

@route("POST", "/api/calc/plan")
def _cplan(q, body, h):
    return calc.plan(body.get("cameras") or [], hours_per_day=float(body.get("hours_per_day", 1)), card_gb=float(body.get("card_gb", 512)), copies=int(body.get("copies", 2)),
                     drive_mbs=(float(body["drive_mbs"]) if body.get("drive_mbs") else None), days=int(body.get("days", 1)))

@route("POST", "/api/calc/check")
def _ccheck(q, body, h):
    return {"flags": calc.check_settings(body.get("tech") or {}, calc.merge_expected(body.get("expected")), body.get("label") or "")}

# ---------------- dual-active node API (dit/dual.py): token-checked, read-only except accept / choose / delete ----------------
def _need_node():
    if role.role() != "node": raise repl.Refused("this machine is not a dual-active node")

@route("GET", "/api/node/status")
def _nstatus(q, body, h):
    _nauth(h); _need_node(); st = dual.status()
    st["you"] = dual.note_peer(h.headers.get("X-DIT-Slot"), h.headers.get("X-DIT-Uuid"), h.headers.get("X-DIT-Name"))
    try: dual.PEER_READ[str(h.headers.get("X-DIT-Slot"))] = time.time()          # that Mac has just read our hello (names included): the "Not synced to ... yet" note ends
    except Exception: pass
    return st

@route("GET", "/api/node/changes")
def _nchanges(q, body, h):
    _nauth(h); _need_node()
    return dual.changes(int(q.get("cls", 0)), int(q.get("after", 0)), max(1, min(int(q.get("limit", dual.BATCH)), dual.BATCH)))

@route("GET", "/api/node/recovery")
def _nrecovery(q, body, h):
    _nauth(h); _need_node()
    return dual.recovery_rows(q["tbl"], int(q.get("after", 0)), int(q["slot"]))

@route("GET", "/api/node/filemeta")
def _nfilemeta(q, body, h):
    _nauth(h); _need_node()
    try: return dual.file_meta(q.get("rel", ""))
    except FileNotFoundError: return 404, {"error": "no such file"}
    except ValueError as e: return 400, {"error": str(e)}

@route("GET", "/api/node/file")
def _nfile(q, body, h):
    _nauth(h); _need_node()
    try: b, total = dual.file_range(q.get("rel", ""), int(q.get("off", 0)), int(q.get("len", dual.CHUNK)))
    except FileNotFoundError: return 404, {"error": "no such file"}
    except ValueError as e: return 400, {"error": str(e)}
    return 200, b, "application/octet-stream", [("X-Total", str(total))]

@route("GET", "/api/node/audit")
def _naudit(q, body, h):
    _nauth(h); _need_node(); b, total = dual.audit_chunk(int(q.get("offset", 0)), q.get("of"))
    return 200, b, "application/octet-stream", [("X-Total", str(total))]

@route("POST", "/api/node/accept")
def _naccept(q, body, h):
    _nauth(h); _need_node(); dual.accept_peer(h.headers.get("X-DIT-Slot"), h.headers.get("X-DIT-Uuid")); return {"ok": True}

@route("POST", "/api/node/choose")
def _nchoose(q, body, h):
    _need_node(); return {"ok": True, "node": dual.choose(bool(body.get("restore")))}

@route("GET", "/api/node/link")
def _nlink(q, body, h): return dual.link_info(HUB)

# ---------------- object finder (dit/locate*.py, spec 2026-11-10). Local routes: GET anywhere the page is; every POST is window-only on THIS Mac (_LOCAL_WRITE: never over the tailnet, refused on a fenced Mac).
def _loc(fn, *a, **k):
    try:
        return fn(*a, **k)
    except locate_api.ApiError as e:
        return e.status, {"error": e.message}
    except locate_sync.Refused as e:
        return 403, {"error": str(e)}

@route("GET", "/api/locate/changes")
def _locate_changes(q, body, h):
    """The node route: the rows this Mac authored (or, with author = the requester's own slot, the copy it holds of the requester's rows). Signed in a group, bearer for the hand-made pair."""
    slot = _nauth(h); _need_node()
    rs = int(slot) if slot is not None else ((1 - node.slot()) if node.slot() in (0, 1) else None)
    try: au = int(q["author"]) if q.get("author") not in (None, "") else None
    except ValueError: return 400, {"error": "author is a slot number"}
    return _loc(locate_sync.serve, int(q.get("after", 0) or 0), int(q.get("limit", locate_sync.PAGE) or locate_sync.PAGE), au, rs)

@route("GET", "/api/locate/state")
def _locate_state(q, body, h): return locate_api.state()

@route("GET", "/api/locate/settings")
def _locate_settings(q, body, h):
    res = _loc(locate_api.settings_get, int(q["project"]) if q.get("project") not in (None, "") else None)
    if h.read_only and isinstance(res, dict) and isinstance(res.get("model"), dict):
        res = {**res, "model": {**res["model"], "dir": "", "python": ""}}
    return res

@route("GET", "/api/locate/clips")
def _locate_clips(q, body, h): return _loc(locate_api.clips_by_id, [x for x in (q.get("ids") or "").split(",") if x][:300])

@route("GET", "/api/locate/clip")
def _locate_clip(q, body, h): return _loc(locate_api.clip_detail, q.get("id") or "")

@route("GET", "/api/locate/boxes")
def _locate_boxes(q, body, h): return _loc(locate_api.boxes, q.get("clip") or "")

@route("GET", "/api/locate/estimate")
def _locate_estimate(q, body, h): return _loc(locate_api.estimate, q)

@route("GET", "/api/locate/doctor")
def _locate_doctor(q, body, h):
    if h.read_only:
        return 403, {"error": "loopback only"}
    sfs = (h.headers.get("Sec-Fetch-Site") or "").lower()
    if sfs and sfs not in ("same-origin", "none"):
        return 403, {"error": "same-origin only"}
    return locate_api.doctor()

@route("GET", "/api/locate/search")
def _locate_search(q, body, h): return _loc(locate_api.search, q.get("q"), int(q["project"]) if q.get("project") not in (None, "") else None)

@route("GET", "/api/locate/index")
def _locate_index(q, body, h): return _loc(locate_api.index, int(q["project"]) if q.get("project") not in (None, "") else None)

@route("POST", "/api/locate/settings")
def _locate_settings_post(q, body, h): return _loc(locate_api.settings_set, body)

@route("POST", "/api/locate/settings/default")
def _locate_settings_default(q, body, h): return _loc(locate_api.settings_default, body)

@route("POST", "/api/locate/start")
def _locate_start(q, body, h): return _loc(locate_api.start, body)

@route("POST", "/api/locate/setup")
def _locate_setup(q, body, h): return _loc(locate_api.start, {**body, "consent": bool(body.get("consent"))})

@route("POST", "/api/locate/fix")
def _locate_fix(q, body, h): return _loc(locate_api.fix)

@route("GET", "/api/locate/log")
def _locate_log(q, body, h): return locate_api.log_tail(int(q.get("n", 60) or 60))

@route("POST", "/api/locate/analyze")
def _locate_analyze(q, body, h): return _loc(locate_api.analyze, body)

@route("POST", "/api/locate/run")
def _locate_run(q, body, h): return _loc(locate_api.run, body)

@route("POST", "/api/locate/pause")
def _locate_pause(q, body, h): return _loc(locate_api.control, "pause")

@route("POST", "/api/locate/resume")
def _locate_resume(q, body, h): return _loc(locate_api.control, "resume")

@route("POST", "/api/locate/stop")
def _locate_stop(q, body, h): return _loc(locate_api.control, "stop", body)

@route("POST", "/api/locate/schedule")
def _locate_schedule(q, body, h): return _loc(locate_api.schedule_set, body)

@route("POST", "/api/locate/report/refresh")
def _locate_report_refresh(q, body, h): return _loc(locate_api.report_refresh, body)

@route("GET", "/api/node/macs")
def _nmacs(q, body, h):
    """The team as a list (this Mac first) for the header icons. Loopback only: the tailnet listener never serves the roster."""
    if h.read_only: return 403, {"error": "the team list is shown on the Mac itself"}
    return {"macs": dual.macs_info()}

@route("POST", "/api/node/name")
def _nname(q, body, h):
    """Rename THIS Mac inside the app (the macOS Computer Name is never touched; this release renames only the Mac you are on). Trimmed, at most 32 characters,
    empty = the Computer Name. The other Macs read the new name from this Mac's hello on their next look. Loopback only."""
    if h.read_only: return 403, {"error": "rename a Mac on that Mac itself, not over the tailnet"}
    if not node.configured(): return 409, {"error": "this Mac is not set up to pair yet"}
    nm = " ".join(str(body.get("name") or "").split())
    if len(nm) > dual.NAME_MAX: return 400, {"error": "Use at most %d characters." % dual.NAME_MAX}
    if nm:
        for m in dual.macs_info():
            if not m["self"] and (m["name"] or "").strip().lower() == nm.lower():          # best effort: the names this Mac knows about
                return 409, {"error": "Another Mac in the team is already called %s." % m["name"]}
    shown = node.set_display_name(nm)
    audit.log("node_renamed", name=shown)
    try:
        if dual.SYNC is not None: dual.SYNC.kick.set()
    except Exception: pass
    return {"ok": True, "display_name": shown, "computer_name": node.computer_name(), "custom": bool(nm)}

@route("GET", "/api/node/mac")
def _nmac(q, body, h):
    """Everything the icon popup shows about one Mac: status and cause, sync, the connection, the Tailscale device (allow-listed fields of ONE device, read with
    `tailscale status --json` only) and the DIT+ port / version / sync version. ?id= is the Mac's id from `macs` of /api/node/link, or `self`. Loopback only."""
    if h.read_only: return 403, {"error": "these details are shown on the Mac itself, not over the tailnet"}
    from dit import tsinfo
    want = q.get("id") or "self"
    macs = dual.macs_info()
    m = next((x for x in macs if x["self"]), None) if want == "self" else next((x for x in macs if str(x["id"]) == want), None)
    if m is None: return 404, {"error": "no such Mac in this team"}
    ts = tsinfo.read()
    out = {"mac": m, "tailscale": {"installed": ts["installed"], "state": ts["state"], "message": ts.get("message") or "", "device": None}}
    if ts["state"] in ("running", "starting"):
        dev = ts.get("self") if m["self"] else tsinfo.match(ts, m.get("url"))          # the address the pairing recorded, never a name the peer sent
        out["tailscale"]["device"] = tsinfo.public(dev)
        if dev is None and not m["self"]: out["tailscale"]["message"] = "Not on the Tailscale network (it may be on the same Wi-Fi)."
    pt = (str(m.get("url") or "").rsplit(":", 1) + [""])[1].split("/")[0]
    out["dit"] = {"port": PORT if m["self"] else (int(pt) if pt.isdigit() else None), "version": m.get("version"), "sync_version": m.get("protocol")}
    out["sync"] = None if m["self"] else {"state": m.get("sync_state"), "last_sync": m.get("synced_at"), "rows_waiting": m.get("rows_waiting"), "files_waiting": m.get("files_waiting")}
    return out

@route("GET", "/api/node/diskindex")
def _ndiskindex(q, body, h):
    _nauth(h); _need_node()
    return dual.serve_diskindex(q.get("drive"), int(q.get("after", 0)), int(q.get("limit", 5000)))

@route("GET", "/api/index/peer-drives")
def _ixpd(q, body, h): return {"drives": IDX.peer_drives()}

@route("GET", "/api/index/peer-search")
def _ixps(q, body, h): return {"results": IDX.peer_search(q.get("q", ""))}

@route("GET", "/api/hidden_offloads")
def _hidoff(q, body, h): return api.hidden_offloads(HUB)         # read-only: the settled jobs of soft-deleted projects the Offload page does not list (no row limit)

@route("GET", "/api/trash")
def _trash(q, body, h):
    """Projects and report revisions that were deleted and can still be restored (Undo list in the page)."""
    if not node.configured(): return {"projects": [], "reports": []}
    notlive = "NOT " + dual.LIVE
    return {"projects": api.deleted_projects(),            # + hidden_offloads / unfinished_visible per project (post-deploy 2026-11-09)
            "reports": db.q("SELECT MIN(id) id,level,ref,rev,GROUP_CONCAT(fmt) fmts,MAX(deleted_at) deleted_at FROM report WHERE %s GROUP BY level,ref,rslot,rev ORDER BY deleted_at DESC LIMIT 100" % notlive)}

@route("POST", "/api/project/(\\d+)/delete")
def _pdel(pid, q, body, h): dual.delete_project(int(pid)); return {"ok": True, "undo": "/api/project/%s/restore" % pid}

@route("POST", "/api/project/(\\d+)/restore")
def _prest(pid, q, body, h): dual.restore_project(int(pid)); return {"ok": True}

@route("POST", "/api/report/(\\d+)/delete")
def _rdel(rid, q, body, h): dual.delete_report(int(rid)); return {"ok": True, "undo": "/api/report/%s/restore" % rid}

@route("POST", "/api/report/(\\d+)/restore")
def _rrest(rid, q, body, h): dual.restore_report(int(rid)); return {"ok": True}

# ---------------- UI round 2: collections, filmstrip, NLE icons, folder browse (feature/ui2-api, 2026-11-09) ----------------
def _n_or_400(q, key, default, lo, hi):
    try: v = int(q.get(key) or default)
    except ValueError: raise ValueError("%s is a whole number" % key)
    return max(lo, min(v, hi))

@route("GET", "/api/collections")
def _col_list(q, body, h):
    """Every live collection: [{id, name, kind: report|smart|manual, source, count, created_at}]. ?deleted=1 also lists the deleted ones (flag `deleted`) for an Undo list."""
    return clipsets.list_collections(include_deleted=q.get("deleted") == "1")

@route("GET", "/api/collections/(\\d+)/clips")
def _col_clips(cid, q, body, h):
    try: return clipsets.clips(int(cid), _n_or_400(q, "limit", 300, 1, 20000), _n_or_400(q, "offset", 0, 0, 10**9), q.get("q"))
    except LookupError as e: return 404, {"error": str(e)}

@route("POST", "/api/collections")
def _col_make(q, body, h):
    if body.get("clips") is not None: return clipsets.create_manual(body.get("name"), body.get("clips"))
    return clipsets.create_smart(body.get("name"), body.get("filter"), body.get("project_id"))

@route("POST", "/api/collections/per")
def _col_per(q, body, h): return clipsets.create_per(body.get("by"), body.get("project_id"))

@route("POST", "/api/collections/(\\d+)/hide")
def _col_hide(cid, q, body, h):
    try: clipsets.delete(int(cid))
    except LookupError as e: return 404, {"error": str(e)}
    return {"ok": True, "undo": "/api/collections/%s/restore" % cid}

@route("POST", "/api/collections/(\\d+)/restore")
def _col_rest(cid, q, body, h):
    try: clipsets.restore(int(cid))
    except LookupError as e: return 404, {"error": str(e)}
    return {"ok": True}

@route("GET", "/api/clip/([^/]+)/filmstrip")
def _filmstrip(cid, q, body, h):
    activity.touch("filmstrip")
    if _tailnet_media_refused(h): return _tailnet_media_refused(h)
    if (h.headers.get("Sec-Fetch-Site") or "same-origin") not in ("same-origin", "none"):      # a GET can start the ffmpeg build: never from another site's <img>/link
        return 403, {"error": "cross-site request refused"}
    try: return filmstrip.status(cid, q.get("n") or 24)
    except KeyError: return 404, {"error": "no such clip"}

@route("GET", "/api/clip/([^/]+)/filmstrip/(\\d+)\\.jpg")
def _filmstrip_frame(cid, idx, q, body, h):
    activity.touch("filmstrip")
    if _tailnet_media_refused(h): return _tailnet_media_refused(h)
    try:
        _j, _f, *_x = filmstrip._take(cid)
        if filmstrip.offline(_j, _f): return _offline_pic(h)
        p = filmstrip.frame_file(cid, int(idx))
    except KeyError: p = None
    if not p: return 404, {"error": "no such frame (not cut yet)"}
    return h._validated(p, os.stat(p), "image/jpeg")

@route("GET", "/api/nle/icons")
def _nle_icons(q, body, h): return nleicons.listing()

@route("GET", "/api/nle/icons/(resolve|premiere|avid|fcp)\\.png")
def _nle_icon_file(name, q, body, h):
    p = nleicons.file_for(name)
    if not p or not os.path.isfile(p): return 404, {"error": "that app is not installed on this Mac"}
    return h._validated(p, os.stat(p), "image/png")

@route("GET", "/api/fs/browse")
def _fs_browse(q, body, h):
    if h.read_only: return 403, {"error": "folders are browsed on the Mac itself"}
    try: return fsbrowse.browse(q.get("path") or "")
    except fsbrowse.Protected as e: return 403, {"error": str(e)}
    except FileNotFoundError as e: return 404, {"error": str(e)}

@route("POST", "/api/fs/choose")
def _fs_choose(q, body, h): return fsbrowse.choose(body.get("start") or "")

@route("GET", "/api/fs/mkdir-policy")
def _fs_mkdir_policy(q, body, h):
    ro = bool((h and h.read_only) or not _live())
    drives = IDX.drives(show="live") if IDX is not None else []
    return {"read_only": ro, "drives": {d["key"]: fsbrowse.mkdir_policy_for_drive(d, hub=HUB, read_only=ro) for d in drives}}

def _fs_write_call(fn, body, h):
    ro = bool(h and getattr(h, "read_only", False))
    try:
        return fn(
            path=body.get("path") or "",
            name=body.get("name") if "name" in body else body.get("new_name", ""),
            drive=body.get("drive") or None,
            confirm_ignore=bool(body.get("confirm_ignore")),
            hub=HUB,
            idx=IDX,
            read_only=ro,
        )
    except fsbrowse.Protected as e:
        out = {"error": str(e)}
        if getattr(e, "read_only_view", False):
            out["read_only_view"] = True
        return 403, out
    except fsbrowse.UnpluggedDrive as e:
        return 409, {"error": str(e), "unplugged": True}
    except fsbrowse.DuplicateFolderName as e:
        return 409, {"error": str(e), "exists": True, "suggestion": e.suggestion}
    except fsbrowse.BadFolderName as e:
        return 400, {"error": str(e), "illegal": True, "fix": e.fix}
    except FileNotFoundError as e:
        return 404, {"error": str(e)}

@route("POST", "/api/fs/mkdir")
def _fs_mkdir(q, body, h):
    return _fs_write_call(fsbrowse.mkdir, body, h)

@route("POST", "/api/fs/rename")
def _fs_rename(q, body, h):
    return _fs_write_call(fsbrowse.rename, body, h)

@route("GET", "/api/repl/link")
def _rlink(q, body, h): return repl.link_info(HUB)

@route("GET", "/api/repl/promote-plan")
def _rplan(q, body, h): return repl.promote_plan()

@route("POST", "/api/repl/fence")
def _rfence(q, body, h):
    _tok(h)
    r = role.fence(int(body["epoch"]), body.get("node"), body.get("url") or config.PEER, body.get("reason") or "peer")
    return {"ok": True, "role": r["role"], "epoch": r.get("epoch")}

@route("POST", "/api/repl/stepdown")
def _rstep(q, body, h):
    _tok(h)
    return repl.stepdown(int(body["epoch"]), body.get("node"), body.get("url") or config.PEER, HUB)

def restart_process():
    """Re-exec this process (same PID, so launchd sees nothing): the role's normal boot path then runs from scratch."""
    def go():
        time.sleep(0.6)
        os.execv(sys.executable, [sys.executable] + sys.argv)
    threading.Thread(target=go, daemon=True, name="dit-restart").start()

def _confirm(body, word):
    if body.get("confirm") != word: raise repl.Refused("send confirm=%s" % word)

@route("POST", "/api/repl/promote")
def _rpromote(q, body, h):
    _confirm(body, "PROMOTE")
    return repl.promote(bool(body.get("attest_lost")), bool(body.get("take_over")), restart=restart_process)

@route("POST", "/api/repl/rejoin")
def _rrejoin(q, body, h):
    _confirm(body, "REJOIN")
    r = role.get()
    if r["role"] != "fenced": raise repl.Refused("only a fenced machine can re-join as a standby (this one is %s)" % r["role"])
    if getattr(HUB, "running", None): raise repl.Refused("a copy is still running here; wait for it to finish")
    peer = (r.get("fenced_by") or {}).get("url") or r.get("peer") or config.PEER
    if not peer: raise repl.Refused("no address for the new primary is known: set DIT_PEER")
    names = repl.archive_database("superseded-epoch%s" % r.get("epoch"))
    role.become_standby(peer, "owner re-join after fencing; old database archived (renamed, kept): %s" % ", ".join(os.path.basename(n) for n in names))
    role.update(epoch=(r.get("fenced_by") or {}).get("epoch", r.get("epoch")))
    restart_process()
    return {"ok": True, "archived": names, "restarting": True}

@route("POST", "/api/repl/reseed")
def _rreseed(q, body, h):
    _confirm(body, "RESEED")
    if role.role() != "standby": raise repl.Refused("only a standby can be re-seeded")
    if repl.REPLICATOR: repl.REPLICATOR.stop.set()
    names = repl.archive_database("reseeded")
    restart_process()
    return {"ok": True, "archived": names, "restarting": True}


class QuickServer(ThreadingHTTPServer):
    """http.server's HTTPServer.server_bind also calls socket.getfqdn(host), a reverse DNS lookup for a name this app never uses. On a network with a slow resolver
    that made every start of the service, and switching the local-network listener on, wait for it (35 s measured on a hosted runner, for 127.0.0.1)."""
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = str(self.server_address[0]), self.server_address[1]


def serve(host, port, handler, cls=QuickServer):
    srv = cls((host, port), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True, name="http-%s" % host).start()
    log.info("listening on %s:%d (%s)", host, port, "read-only" if handler.read_only else "actions")
    return srv


# ---------------- the phone companion (docs/PHONE-API.md) ----------------
def _kind(h):
    return "lan" if h.lan else ("tailnet" if h.read_only else "loopback")


def _denied(fn):
    """Run a phone / owner action: a refusal from the guards is its status and words, never a 500."""
    try:
        return fn()
    except door.Denied as e:
        return e.code, {"error": str(e)}
    except KeyError as e:
        return 404, {"error": str(e.args[0]) if e.args else "not found"}
    except ValueError as e:
        return 400, {"error": str(e.args[0]) if e.args else str(e)}


def _phone_device(h):
    """The paired device behind this request, or None. A request on this Mac's own loopback address is the person at the window: it has no device."""
    return phone.device_for(h.headers, h.client_address[0], touch=False)


def _paired_or_403(h):
    if h.read_only and not _phone_device(h):
        return 403, {"error": "this phone is not paired: open Setup, Phone on the Mac for a code", "code": "not_paired"}
    return None


@route("POST", "/api/phone/pair")
def _phone_pair(q, body, h):
    code, out, token = phone.claim(body.get("code"), body.get("name"), h.client_address[0], _kind(h))
    if token is None:
        return code, out
    return {**out, "token": token, "kind": _kind(h), "note": "keep this token on the phone: it is shown once and the Mac keeps only a hash of it"}


@route("GET", "/api/phone/status")
def _phone_status(q, body, h):
    dev = _phone_device(h)
    ra = bool(db.get_setting("remote_actions", False))
    return {"paired": bool(dev), "device": dev["name"] if dev else None, "kind": _kind(h), "remote_actions": ra, "can_act": bool(dev and ra and _live()), "primary": bool(role.may_offload()), "role": role.role(),
            "lan": bool(db.get_setting("phone_lan", False)), "version": VERSION, "stale_hours": float(db.get_setting("phone_stale_hours", 6) or 6), "start_over": bool(db.get_setting("phone_start_over", False))}


@route("POST", "/api/phone/forget")
def _phone_forget(q, body, h):
    dev = _phone_device(h)
    if not dev:
        return 403, {"error": "this phone is not paired", "code": "not_paired"}
    phone.revoke(dev["id"], by="phone")
    return {"ok": True, "forgot": dev["name"]}


@route("GET", "/api/phone/controls")
def _phone_controls(q, body, h):
    """The buttons of THIS Mac (default) or of another Mac of the group (?mac=<slot>, asked live over the signed node link: an unreachable Mac answers away:true with no controls)."""
    r = _paired_or_403(h)
    if r: return r
    if q.get("mac") not in (None, "") and str(q.get("mac")) != str(phonepeer.my_slot()):
        try: slot = int(q["mac"])
        except ValueError: return 400, {"error": "mac is a number (the Mac's slot)"}
        return phonepeer.remote_controls(slot)
    return phonepeer.controls_here(HUB)


@route("GET", "/api/phone/hidden")
def _phone_hidden(q, body, h):
    """The jobs THIS Mac's phones took off the list, with whether this phone can still undo it (5 minutes). For the phone's More tab."""
    r = _paired_or_403(h)
    if r: return r
    out = []
    for x in phoneops.dismissed_rows():
        if not phoneops.is_own(x["job_id"]):
            continue
        age = phoneops._ts_age_s(x["at"])
        out.append({"job": x["job_id"], "card": x.get("card_label") or x.get("source_name") or "Job %s" % x["job_id"], "state": x.get("state"), "at": x["at"], "undo_ok": age is not None and age <= phone.UNDO_S, "undo_left_s": max(0, int(phone.UNDO_S - age)) if age is not None else 0})
    return {"jobs": out}


@route("GET", "/api/phone/pairing")
def _phone_pairing(q, body, h):
    """The state of the code on the Mac's screen (none / active / used / expired / locked), so the panel can say 'locked' when wrong tries locked it. Window only."""
    if h.read_only: return 403, {"error": "this is shown on the Mac itself"}
    return phone.pairing_state()


@route("GET", "/api/phone/macs")
def _phone_macs(q, body, h):
    """This Mac and the other Macs of the group, for the one page that controls both."""
    r = _paired_or_403(h)
    if r: return r
    return {"macs": phonepeer.macs(), "this": phonepeer.my_slot()}


@route("POST", "/api/mac/(\\d+)/act")
def _mac_act(slot, q, body, h):
    """One door for every control, on THIS Mac or on another Mac of the group (slot in the path): start, stop, restart, cancel, retry, dismiss, undismiss, start-over, eject. On another Mac the action is
    forwarded over the signed node link and RUNS there, after that Mac checks the same preconditions live (dit/phonepeer.py)."""
    _human_only(h)
    verb = (body or {}).get("verb")
    if verb not in phonepeer.VERBS:
        return 400, {"error": "verb is one of: " + ", ".join(phonepeer.VERBS)}
    args = {k: body[k] for k in ("job", "key", "mount") if k in body}
    a = audit.actor() or {}
    slot = int(slot)
    if slot == phonepeer.my_slot():
        return _denied(lambda: phonepeer.perform(HUB, verb, args, who=a.get("device") or "this Mac's window", via="phone" if a.get("via") == "phone" else "mac"))
    origin = {"kind": "phone" if a.get("via") == "phone" else "mac", "device": a.get("device"), "mac": phonepeer.this_mac()["name"]}
    rid = h.headers.get(phone.RID_HEADER) or uuid.uuid4().hex
    return phonepeer.forward(slot, verb, args, origin, rid)


@route("GET", "/api/node/controls")
def _node_controls(q, body, h):
    """The other Mac asks what it may do here (signed, group members only): this Mac's jobs and drives with their reasons. Read only."""
    _nauth(h); _need_node()
    return phonepeer.controls_here(HUB)


@route("POST", "/api/node/act")
def _node_act(q, body, h):
    """An action from the other Mac of the group (signed). It RUNS here: this Mac checks its own switches and the same preconditions at this moment, acts, and audits via=other-mac (with the
    phone's name when a phone started it). A phone's action also needs THIS Mac's 'Remote actions' on."""
    slot = _nauth(h); _need_node()
    b = body or {}
    org = b.get("origin") if isinstance(b.get("origin"), dict) else {}
    kind = "mac" if org.get("kind") == "mac" and not org.get("device") else "phone"        # anything but an explicit window click is a phone: the stricter rule (a request that names a device is a phone, F8)
    if kind == "phone" and not db.get_setting("remote_actions", False):
        return 403, {"error": "actions from phones are off on this Mac: switch 'Remote actions' on in Setup, Phone here", "code": "remote_actions_off"}
    verb = b.get("verb")
    if verb not in phonepeer.VERBS:
        return 400, {"error": "verb is one of: " + ", ".join(phonepeer.VERBS)}
    args = b.get("args") if isinstance(b.get("args"), dict) else {}
    device = "".join(c for c in str(org.get("device") or "") if c.isprintable())[:40]
    frm = "".join(c for c in str(org.get("mac") or "Mac %s" % slot) if c.isprintable())[:60]
    who = ("%s via %s" % (device, frm)) if device else frm
    rid, key = str(b.get("rid") or ""), "peer%s:%s" % (slot, device)                    # per phone: two phones on the other Mac never share a request id
    use = {k: args[k] for k in ("job", "key", "mount") if k in args}
    fp = hashlib.sha256(json.dumps([verb, use], sort_keys=True, default=str).encode()).hexdigest()[:16]
    tracked = phone.rid_ok(rid)
    if tracked:
        st, saved = phone.idem_begin(key, rid, fp)
        if st == "replay":
            return saved[0], {**saved[1], "replayed": True}
        if st == "busy":
            return 409, {"error": "this request is already being done", "code": "busy"}
        if st == "mismatch":
            return 422, {"error": "this request id was already used for a different action", "code": "request_id_reused"}
    out, ok = None, False
    try:
        with audit.via("other-mac", from_mac=frm, from_slot=slot, device=device, origin=kind):
            res = _denied(lambda: phonepeer.perform(HUB, verb, use, who=who, via="phone" if kind == "phone" else "mac"))
            code = res[0] if isinstance(res, tuple) else 200
            audit.log("node_act", verb=verb, status=code, **use)
        out = res if isinstance(res, tuple) else (200, res)
        if tracked and 200 <= out[0] < 300:
            phone.idem_done(key, rid, out)                                             # only a success is replayed
            ok = True
        return out
    finally:
        if tracked and not ok:
            phone.idem_abort(key, rid)                                                 # a refusal or an error frees the id (F1, F2)


@route("GET", "/api/phone/safe")
def _phone_safe(q, body, h):
    """'Safe / Not safe yet: why' for one drive (?drive=<mount>) or for every connected card and drive. Read only; the same function runs again when the Eject arrives."""
    r = _paired_or_403(h)
    if r: return r
    if q.get("drive"):
        return _denied(lambda: phoneops.eject_check(HUB, q["drive"]))
    return {"drives": phoneops.ejectable(HUB)}


@route("POST", "/api/phone/eject")
def _phone_eject(q, body, h):
    """The phone's own door to the Mac's eject guard (`diskutil eject` only; never erases). Refused with the reason while anything is unsafe."""
    _human_only(h)
    a = audit.actor() or {}
    return _denied(lambda: phoneops.eject(HUB, str((body or {}).get("mount") or ""), device=a.get("device")))


@route("POST", "/api/job/(\\d+)/dismiss")
def _job_dismiss(jid, q, body, h):
    """'Remove from list': a flag on the job record in a per-Mac table, only for a STALE job (phoneops.stale_check). No file, copy, report, MHL or audit line is touched."""
    _human_only(h)
    a = audit.actor() or {}
    return _denied(lambda: phoneops.dismiss(HUB, int(jid), device=a.get("device"), via=a.get("via") or "mac"))


@route("POST", "/api/job/(\\d+)/undismiss")
def _job_undismiss(jid, q, body, h):
    _human_only(h)
    a = audit.actor() or {}
    return _denied(lambda: phoneops.undismiss(int(jid), device=a.get("device"), via=a.get("via") or "mac"))


@route("POST", "/api/job/(\\d+)/start-over")
def _job_start_over(jid, q, body, h):
    """Abandon a stopped job (kept, marked) and copy the same card again into a new folder. Off until the owner switches it on in Setup, Phone."""
    _human_only(h)
    a = audit.actor() or {}
    return _denied(lambda: phoneops.start_over(HUB, int(jid), device=a.get("device")))


@route("GET", "/api/jobs/dismissed")
def _jobs_dismissed(q, body, h):
    if h.read_only: return 403, {"error": "this list is shown on the Mac itself"}
    return {"jobs": phoneops.dismissed_rows()}


def _qr(url):
    try:
        return group.qr_svg(url)
    except Exception:
        log.exception("qr")
        return ""


def _setup_view():
    tip = tailnet_ip()
    nm = phone.local_name()
    on = bool(db.get_setting("phone_lan", False))
    lan_port = LAN.get("port") or PORT
    lan_url = ("http://%s:%d/m/" % (nm, lan_port)) if (on and nm) else None
    ip_url = ("http://%s:%d/m/" % (LAN["ip"], lan_port)) if (on and LAN.get("srv") is not None and LAN.get("ip")) else None
    tail_url = ("http://%s:%d/m/" % (tip, PORT)) if tip else None
    return {"remote_actions": bool(db.get_setting("remote_actions", False)), "phone_lan": on, "phone_start_over": bool(db.get_setting("phone_start_over", False)), "stale_hours": float(db.get_setting("phone_stale_hours", 6) or 6),
            "tailnet": {"ip": tip, "url": tail_url, "qr_svg": _qr(tail_url) if tail_url else "", "home_screen_name": "2T5 DIT+"},
            "lan": {"on": on, "listening": LAN.get("srv") is not None, "ip": LAN.get("ip") if LAN.get("srv") is not None else None, "interface": LAN.get("iface"), "why": LAN.get("why"), "name": nm,
                    "url": lan_url, "ip_url": ip_url, "qr_svg": _qr(lan_url or ip_url) if (lan_url or ip_url) else "", "home_screen_name": "2T5 DIT+ LAN"},
            "devices": phone.devices(), "pairing": phone.pairing_state(), "hidden_jobs": phoneops.dismissed_rows()}


@route("GET", "/api/phone/setup")
def _phone_setup(q, body, h):
    """The Mac's own Setup, Phone panel: the switches, the addresses with a QR to scan, the paired phones, the jobs taken off the list. Owner only: never over a network address."""
    if h.read_only: return 403, {"error": "this is shown on the Mac itself, not over a network address"}
    return _setup_view()


@route("POST", "/api/phone/pair/start")
def _phone_pair_start(q, body, h):
    """Owner (window + page token): a code, XXXX-XXXX, 5 minutes, one use. The phone opens the address (scan the QR), adds it to the Home Screen, opens it and types the code in More."""
    _human_only(h)
    return {**phone.start_pairing(), **{k: v for k, v in _setup_view().items() if k in ("tailnet", "lan")}}


@route("POST", "/api/phone/pair/cancel")
def _phone_pair_cancel(q, body, h):
    phone.cancel_pairing()
    return {"ok": True}


@route("POST", "/api/phone/device/revoke")
def _phone_device_revoke(q, body, h):
    r = phone.revoke(str((body or {}).get("id") or ""), by="mac")
    if not r:
        return 404, {"error": "no such paired phone"}
    return {"ok": True, "forgot": r["name"]}


# ---- the local-network listener: the third listener, off by default (setting phone_lan), ONE private interface address, never 0.0.0.0, read-only until a phone is paired ----
class LanHandler(RO):
    lan = True


class LanServer(QuickServer):
    """Refuses a connection whose source is not a private address of this Mac's network at accept time, and can cut every open connection when the switch goes off or the address changes."""
    daemon_threads = True

    def __init__(self, *a, **k):
        self._conns = set()
        self._cl = threading.Lock()
        super().__init__(*a, **k)

    def get_request(self):
        sock, addr = super().get_request()
        if not phone.private_source(addr[0]):
            log.warning("local-network listener refused a non-private source %s", addr[0])
            sock.close()
            raise OSError("refused: not a private address")
        return sock, addr

    def process_request_thread(self, request, client_address):
        with self._cl:
            self._conns.add(request)
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._cl:
                self._conns.discard(request)

    def kick(self):
        with self._cl:
            cs = list(self._conns)
        for s in cs:
            try: s.shutdown(socket.SHUT_RDWR)
            except OSError: pass


LAN = {"srv": None, "ip": None, "iface": None, "port": None, "why": "off", "probed": 0.0}
LAN_EVENT = threading.Event()
_LAN_LOCK = threading.RLock()


def lan_stop(why="off"):
    with _LAN_LOCK:
        s = LAN["srv"]
        LAN.update(srv=None, ip=None, iface=None, port=None, why=why)
    if s is not None:
        try:
            s.shutdown()
            s.server_close()
        except Exception:
            log.exception("lan close")
        s.kick()
        log.info("local-network listener closed (%s)", why)
        audit.log("phone_lan_closed", note=why)


def lan_sync(force=False):
    """One pass: the listener exists exactly while the switch is on AND this Mac has a private Wi-Fi / Ethernet / hotspot address; it follows an address change by closing and binding the new
    one. The switch going off closes it (and every open connection) before this returns."""
    with _LAN_LOCK:
        if not db.get_setting("phone_lan", False) or config.SYNC_ONLY:
            if LAN["srv"] is not None:
                lan_stop("switched off")
            LAN["why"] = "off"
            return
        if not force and time.monotonic() - LAN["probed"] < (5.0 if LAN["srv"] is not None else 15.0):       # no address yet: look every 15 s, not every second (F22)
            return
        LAN["probed"] = time.monotonic()
        ip, iface = phone.lan_ip()
        if not ip:
            if LAN["srv"] is not None:
                lan_stop("no private network address")
            LAN["why"] = "this Mac has no Wi-Fi, Ethernet or hotspot address on a private network"
            return
        if LAN["srv"] is not None and LAN["ip"] == ip:
            return
        if LAN["srv"] is not None:
            lan_stop("the address changed")
        try:
            srv = serve(ip, PORT, LanHandler, LanServer)
        except OSError as e:
            LAN["why"] = "could not listen on %s: %s" % (ip, e)
            log.warning("local-network bind %s failed: %s", ip, e)
            return
        LAN.update(srv=srv, ip=ip, iface=iface, port=srv.server_address[1], why="listening")
        audit.log("phone_lan_open", ip=ip, interface=iface, note="read-only until a phone is paired")


def lan_loop():
    while True:
        try:
            if READY:
                lan_sync()
        except Exception:
            log.exception("lan_sync")
        LAN_EVENT.wait(1.0)
        LAN_EVENT.clear()


def tailnet_loop():
    """Bind the tailnet address (read-only listener) whenever it exists. Never 0.0.0.0, never Funnel, no Tailscale configuration touched."""
    bound = None
    while True:
        ip = tailnet_ip()
        if ip and ip != bound:
            try:
                serve(ip, PORT, RO); bound = ip
            except OSError as e:
                log.warning("tailnet bind %s failed: %s", ip, e)
        time.sleep(30)


def boot_sync_only():
    """2T5 SYNC+'s private service (DIT_SYNC_ONLY=1): the database and the sync worker, NOTHING else. No chain.Hub (volume watcher, offload), no diskindex, no dual, no repl (so no change-log
    triggers on this database), no role (none is seeded), no slate agent, no tailnet listener, no first-run check, no group, no home copy, no clearance."""
    global HUB, READY
    from logging.handlers import RotatingFileHandler
    syncplus.assert_fenced()                                 # every state path inside the SYNC+ folder, or the service does not start
    config.ensure_dirs()
    logging.getLogger().addHandler(RotatingFileHandler(config.path("logs", "server.log"), maxBytes=5_000_000, backupCount=3))
    syncplus.install_guards()                                # ffmpeg / ffprobe only ever open a file path
    db.init()
    syncplus.init_schema()
    syncexport.install()
    HUB = syncplus.StubHub()                                 # live=True, running={}: all the sync worker asks of a hub
    live.HUB = None
    syncplus.start_worker()
    READY = True
    log.info("ready: SYNC+ service, data=%s", config.DATA)


def boot_player_only():
    """2T5 Player+'s private service (DIT_PLAYER_ONLY=1): the database (settings only) and a job worker for the decoder installs, NOTHING else. No chain.Hub (volume watcher, offload, card
    formatting, drive eject), no diskindex, no dual, no repl, no role, no slate agent, no tailnet listener, no first-run check, no group, no home copy."""
    global HUB, READY
    from logging.handlers import RotatingFileHandler
    playerplus.assert_fenced()                               # every state path inside the Player+ folder, or the service does not start
    config.ensure_dirs()
    logging.getLogger().addHandler(RotatingFileHandler(config.path("logs", "server.log"), maxBytes=5_000_000, backupCount=3))
    syncplus.install_guards()                                # ffmpeg / ffprobe only ever open a file path (same whitelist as Sync+)
    db.init()
    HUB = playerplus.StubHub()
    live.HUB = None
    playerplus.start_worker()
    READY = True
    log.info("ready: Player+ service, data=%s", config.DATA)


def boot():
    """Everything that needs the data volume and the role. Runs after the listeners are up; READY flips when it is done."""
    global HUB, IDX, READY, FMT
    if config.PLAYER_ONLY:
        return boot_player_only()
    if config.SYNC_ONLY:
        return boot_sync_only()
    from logging.handlers import RotatingFileHandler
    while True:                                           # a guarded data volume that is not mounted: wait, never create anything
        try:
            config.ensure_dirs(); break
        except OSError as e:
            BOOT["why"] = str(e); log.warning("waiting for the data volume: %s", e); time.sleep(10)
    logging.getLogger().addHandler(RotatingFileHandler(config.path("logs", "server.log"), maxBytes=5_000_000, backupCount=3))
    if role.role() == "primary" and (role.get().get("peer") or config.PEER) and role.token():
        repl.PeerWatch().once(timeout=2.0)                # ONE bounded look at the other machine BEFORE the copier starts: a returning old primary must not offload first
    mode = role.role()
    r = role.get()
    if mode == "node" and not node.configured():
        node.seed(int(os.environ.get("DIT_SLOT", "0")), name=os.environ.get("DIT_NODE_NAME"), peer=config.PEER, recovering=os.environ.get("DIT_NODE_RECOVERING", "1") != "0")
    config.DB_INTERNAL = (mode == "node")
    if config.DATA_GUARD and mode == "node":
        try:
            mv = homecopy.migrate_to_internal()
            if mv.get("moved"): log.info("database moved to the internal disk: %s", mv)
        except OSError as e:
            BOOT["why"] = "database move failed: %s" % e; raise
    db.init()
    group.start_single()                                  # first launch = single-machine mode: slot 0, nothing shared, until the owner makes a group
    if mode == "node":
        dual.migrate(backup_dir=config.path("backups"))        # idempotent; VACUUM INTO copy first when the database already has data
    else:
        repl.prepare_for_role(mode, r.get("epoch", 0))        # BEFORE anything else writes: primary gets the change-log triggers, everyone else none
    if mode in ("primary", "node"):
        try:
            from dit import clearance as _clr
            _clr.migrate_legacy()                         # the names-only format_clear rows become 'recorded before the checks existed' signs; idempotent, the old table stays
        except Exception:
            log.exception("clearance migration")
        if mode == "primary" and repl.meta_get("promoted_boot_epoch") != str(r["epoch"]) and r.get("promoted_from_seq") is not None and r.get("promoted_at"):
            repl.on_promoted_boot(); repl.meta_set("promoted_boot_epoch", r["epoch"])
        HUB = chain.Hub()
        live.HUB = HUB
        if mode == "node" and homecopy.home_dir():
            homecopy.HOME = homecopy.HomeCopy(homecopy.home_dir()); homecopy.HOME.start()
        HUB.start()
        try:                                                  # ONE scan of the connected-but-not-mounted drives at start (one `diskutil list`, in the background): the event-driven scan has no event after a restart
            from dit import unmounted as _unm
            _unm.snapshot()
        except Exception:
            log.exception("start scan of unmounted drives")
        IDX = diskindex.DiskIndex()
        HUB.indexer = IDX
        orig = HUB._attach
        def attach_and_index(mount):
            orig(mount)
            v = HUB.vols.get(mount)
            if v and v.get("kind") in ("card", "drive") and not guard.is_drive_copy(v.get("name")):       # the Drive copy is never indexed (no walks of a live upload channel)
                key = IDX.see(v, v["kind"])
                busy = lambda m: any(db.one("SELECT 1 FROM job_dest WHERE job_id=? AND root=?", (jid, m)) for jid in HUB.running)
                threading.Timer(15.0, lambda: IDX.reindex(key, busy)).start()
        HUB._attach = attach_and_index
        orig_d = HUB._detach
        HUB._detach = lambda m: (IDX.gone(m), orig_d(m))
        dual.INDEX = IDX
        FMT = driveformat.Controller(HUB, IDX)          # an interrupted format (marker on the internal disk) is quarantined here, at start
        FMT.selftest_blocks = formatselftest.blocks
        formatselftest.start_in_background()
        if mode == "node":
            peers = [x.strip() for x in (os.environ.get("DIT_PEERS") or config.PEER or "").split(",") if x.strip()]
            dual.SYNC = dual.NodeSync(peers)
            dual.SYNC.start()
        else:
            repl.PeerWatch().start()
            if r.get("fence_pending"):
                repl.FenceNotifier().start()
    else:
        HUB = ReadOnlyHub()
        HUB.start()
        IDX = diskindex.DiskIndex()
        if mode == "standby":
            repl.init_standby_schema()
            if config.PEER and role.token():
                repl.REPLICATOR = repl.Replicator(r.get("peer") or config.PEER)
                repl.REPLICATOR.start()
            else:
                BOOT["why"] = "standby without a peer address or token: nothing will replicate"
    READY = True
    if mode in ("primary", "node") and os.environ.get("DIT_SLATE_AGENT", "1") != "0":
        slateagent.AUTO = True                            # event-driven runner for unreadable slates; ONE kick at start-up, then only real events
        slateagent.kick("start")
    if mode in ("primary", "node") and os.environ.get("DIT_TEST_MODE") != "1":
        updates.start_background(_SettingsStore(), VERSION, busy=lambda: bool(HUB.running), on_result=_update_alert)       # one check per 24 h, errors silent, opt-out setting update_check / DIT_UPDATE_CHECK=0
    firstrun.invalidate()
    threading.Thread(target=lambda: firstrun.items(refresh=True), daemon=True, name="firstrun-launch-check").start()      # re-check at every launch (once, in the background): a tool that went missing since last time shows at once
    log.info("ready: role=%s epoch=%s data=%s", mode, r.get("epoch"), config.DATA)


def main_sync_only():
    """SYNC+'s service: the port comes from the shell (an EPHEMERAL one, never 2560 or 2561: those are the DIT+ servers), loopback only, no tailnet, no role, no Player token."""
    global READY, PORT
    if int(os.environ.get("DIT_PORT", "-1")) in (2560, 2561, -1):
        raise SystemExit("DIT_SYNC_ONLY needs an ephemeral DIT_PORT from the shell (not 2560 or 2561)")
    syncplus.assert_fenced()
    READY = False
    BOOT["why"] = "starting"
    srv = serve("127.0.0.1", PORT, Handler)
    PORT = srv.server_address[1]
    syncplus.start(PORT)                                     # token, nonce, own port / pid files, parent watcher
    try:
        boot()
    except Exception:
        log.exception("SYNC+ service could not start")
        syncplus.cleanup()
        raise SystemExit(2)
    while True:
        time.sleep(3600)


def main_player_only():
    """Player+'s service: the port comes from the shell (an EPHEMERAL one, never 2560 or 2561), loopback only, no tailnet, no role. Token and nonce are written by dit/playerplus.start()."""
    global READY, PORT
    if int(os.environ.get("DIT_PORT", "-1")) in (2560, 2561, -1):
        raise SystemExit("DIT_PLAYER_ONLY needs an ephemeral DIT_PORT from the shell (not 2560 or 2561)")
    playerplus.assert_fenced()
    READY = False
    BOOT["why"] = "starting"
    srv = serve("127.0.0.1", PORT, Handler)
    PORT = srv.server_address[1]
    playerplus.start(PORT)                                   # token, nonce, own port / pid files, parent watcher
    try:
        boot()
    except Exception:
        log.exception("Player+ service could not start")
        playerplus.cleanup()
        raise SystemExit(2)
    while True:
        time.sleep(3600)


def main():
    global READY
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", handlers=[logging.StreamHandler()])
    if config.PLAYER_ONLY:
        return main_player_only()
    if config.SYNC_ONLY:
        return main_sync_only()
    if role.role() == "unconfigured" and os.environ.get("DIT_ROLE") in ("primary", "standby", "node"):
        role.seed(os.environ["DIT_ROLE"], config.PEER)    # first start only; the role FILE wins from then on
    READY = False
    BOOT["why"] = "starting"
    try:                                                                    # finder-open: the per-launch token of the Player app (dit/standalone.py)
        standalone.start(PORT)
        standalone.COPYING = lambda: bool(getattr(HUB, "running", None))
    except OSError:
        log.exception("standalone token")
    serve("127.0.0.1", PORT, Handler)
    if os.environ.get("DIT_BIND_TAILNET", "1") != "0":
        threading.Thread(target=tailnet_loop, daemon=True, name="tailnet").start()
    if os.environ.get("DIT_BIND_LAN", "1") != "0":                    # the local-network listener exists only while the owner's switch (setting phone_lan) is on: lan_loop only watches the switch
        threading.Thread(target=lan_loop, daemon=True, name="phone-lan").start()
    boot()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
