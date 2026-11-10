"""Tailscale facts for the "which Mac is this" popup. READ ONLY: the only command ever run is `tailscale status --json`.
Never `up`, `down`, `set`, `login`, `logout`, `ping` or anything else that changes the tailnet or sends a probe. tests/test_macs.py fails if another argv is ever built.

The CLI is found by FIXED ABSOLUTE PATHS (the same list as server.tailnet_ip / firstrun.p_tailscale): the Tailscale.app bundle, then Homebrew. No PATH lookup, no shell.
The answer is cached for a few seconds, so a popup opened twice, or several Macs asked for in a row, run the command once.
Only an allow-list of fields of ONE matched device leaves this module: never the raw JSON, never User / emails, AuthURL or Health."""
from __future__ import annotations
import datetime as dt
import ipaddress, json, os, subprocess, threading, time

CANDS = ("/Applications/Tailscale.app/Contents/MacOS/Tailscale", "/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale")
ARGV_TAIL = ("status", "--json")                 # the one and only subcommand
TTL = float(os.environ.get("DIT_TS_TTL", "5"))
_lock = threading.Lock()
_cache = {"t": 0.0, "v": None}


TEST_CLI = os.environ.get("DIT_TSINFO_TEST_CLI")          # tests only: an absolute path to a fake `tailscale` script (never a PATH lookup)


def cli():
    if TEST_CLI and os.path.isabs(TEST_CLI) and os.path.isfile(TEST_CLI) and os.access(TEST_CLI, os.X_OK):
        return TEST_CLI
    for c in CANDS:
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def cli_env():
    """Environment for every Tailscale CLI call. DIT+ runs under launchd with a bare env: without TAILSCALE_BE_CLI=1 (or a TERM) the app binary tries to start the GUI and fails."""
    return {**os.environ, "TAILSCALE_BE_CLI": "1"}


def argv(path):
    """The only command line this module ever runs."""
    if path not in CANDS and path != TEST_CLI:
        raise ValueError("not a known Tailscale path")
    return [path, *ARGV_TAIL]


def _when(s):
    """RFC3339 -> epoch seconds; the zero date Tailscale prints for 'never' -> None."""
    if not s or str(s).startswith("0001-"):
        return None
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _dev(d):
    ips = [str(x) for x in (d.get("TailscaleIPs") or [])]
    return {"host": d.get("HostName"), "dns": (d.get("DNSName") or "").rstrip("."), "ipv4": next((i for i in ips if ":" not in i), None),
            "ipv6": next((i for i in ips if ":" in i), None), "ips": ips, "online": bool(d.get("Online")), "last_seen": _when(d.get("LastSeen")),
            "os": d.get("OS") or None, "direct": bool(d.get("CurAddr")), "relay": d.get("Relay") or None,
            "latency_ms": None}        # `status --json` carries no latency; asking for one would need `tailscale ping`, a probe, so it stays empty


def _run():
    path = cli()
    if not path:
        return {"installed": False, "state": "missing", "message": "Tailscale is not installed on this Mac.", "self": None, "peers": []}
    try:
        r = subprocess.run(argv(path), capture_output=True, timeout=4, stdin=subprocess.DEVNULL, env=cli_env())
        j = json.loads(r.stdout.decode(errors="replace") or "null")
    except (OSError, subprocess.SubprocessError, ValueError):
        j = None
    if not isinstance(j, dict):
        return {"installed": True, "state": "unreachable", "message": "Tailscale did not answer. Open it from the menu bar.", "self": None, "peers": []}
    st = {"Running": "running", "NeedsLogin": "logged_out", "NeedsMachineAuth": "logged_out", "Stopped": "stopped", "Starting": "starting"}.get(j.get("BackendState") or "", "stopped")
    msg = {"running": "", "logged_out": "Tailscale is signed out. Open it from the menu bar.", "stopped": "Tailscale is turned off on this Mac.",
           "starting": "Tailscale is starting."}[st]
    me = _dev(j["Self"]) if isinstance(j.get("Self"), dict) else None
    peers = [_dev(p) for p in (j.get("Peer") or {}).values() if isinstance(p, dict)]
    return {"installed": True, "state": st, "message": msg, "self": me, "peers": peers}


def read(force=False):
    with _lock:
        if not force and _cache["v"] is not None and time.time() - _cache["t"] < TTL:
            return _cache["v"]
        v = _run()
        _cache.update(t=time.time(), v=v)
        return v


def _host_of(url):
    u = str(url or "").split("://", 1)[-1].split("/", 1)[0]
    if u.startswith("["):
        return u[1:].split("]")[0]
    return u.rsplit(":", 1)[0] if u.count(":") == 1 else u


def match(ts, url):
    """The tailnet device at `url`, the address the PAIRING recorded (never a name or URL the peer itself supplied). None when it is not on the tailnet."""
    if not ts or not ts.get("peers"):
        return None
    host = _host_of(url).lower()
    if not host:
        return None
    try:
        ipaddress.ip_address(host)
        for p in ts["peers"]:
            if host in [i.lower() for i in p["ips"]]:
                return p
        return None
    except ValueError:
        short = host.split(".")[0]
        for p in ts["peers"]:
            if host == (p["dns"] or "").lower() or short == (p["host"] or "").lower() or short == (p["dns"] or "").split(".")[0].lower():
                return p
    return None


def public(dev):
    """The allow-list a device leaves with (the popup shows exactly these)."""
    if not dev:
        return None
    return {k: dev.get(k) for k in ("host", "dns", "ipv4", "ipv6", "online", "last_seen", "os", "direct", "relay", "latency_ms")}
