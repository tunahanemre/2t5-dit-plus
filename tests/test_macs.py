"""The Mac icons' backend (fix/rel-icons): the state codes, the display name, the Tailscale reader, the loopback-only routes, and a real 2-node sync with odd names.
No real Tailscale is touched: a fake CLI script records what it is asked."""
import json, os, stat, sys, time
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dit import dual, node, config, tsinfo
from helpers import SANDBOX, wait_for, free_port, Imgs

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "fake_tailscale.sh")
TSJ = {"BackendState": "Running", "User": {"1": {"LoginName": "someone@example.com"}}, "AuthURL": "https://login.tailscale.com/x", "Health": ["secret"],
       "Self": {"HostName": "edit-suite", "DNSName": "edit-suite.tailnet-example.ts.net.", "TailscaleIPs": ["100.64.0.1", "fd7a::1"], "Online": True, "OS": "macOS"},
       "Peer": {"nodekey:aa": {"HostName": "dit-cart", "DNSName": "dit-cart.tailnet-example.ts.net.", "TailscaleIPs": ["100.64.0.2", "fd7a::2"], "Online": False, "OS": "macOS",
                               "LastSeen": "2026-11-09T10:00:00Z", "CurAddr": "", "Relay": "fra", "UserID": 1, "PublicKey": "nodekey:aa"},
                "nodekey:bb": {"HostName": "laptop", "DNSName": "laptop.tailnet-example.ts.net.", "TailscaleIPs": ["100.64.0.3"], "Online": True, "OS": "macOS", "CurAddr": "1.2.3.4:41641", "Relay": "fra"}}}


@pytest.fixture
def fakets(tmp_path, monkeypatch):
    os.chmod(FAKE, os.stat(FAKE).st_mode | stat.S_IXUSR)
    log, js = tmp_path / "args.log", tmp_path / "ts.json"
    js.write_text(json.dumps(TSJ)); log.write_text("")
    monkeypatch.setenv("FAKE_TS_LOG", str(log)); monkeypatch.setenv("FAKE_TS_JSON", str(js))
    monkeypatch.setattr(tsinfo, "TEST_CLI", FAKE)
    monkeypatch.setitem(tsinfo._cache, "v", None)
    return log


def test_tailscale_only_ever_runs_status_json(fakets):
    ts = tsinfo.read(force=True)
    assert ts["state"] == "running"
    tsinfo.read(); tsinfo.read()                                   # cached: no second run inside the TTL
    lines = [x for x in fakets.read_text().splitlines() if x.strip()]
    assert lines == ["status --json"], lines
    with pytest.raises(ValueError):
        tsinfo.argv("/usr/bin/env")                                # no other program
    assert tsinfo.argv(FAKE)[1:] == ["status", "--json"]
    # no PATH lookup anywhere in the module, no shell, no other subcommand word
    src = open(tsinfo.__file__).read()
    assert "shutil.which" not in src and "shell=True" not in src
    for bad in ('"up"', '"down"', '"set"', '"login"', '"logout"', '"ping"', '"switch"', '"cert"', '"file"'):
        assert bad not in src, bad


def test_device_fields_are_an_allow_list_and_matched_on_the_pairing_address(fakets):
    ts = tsinfo.read(force=True)
    dev = tsinfo.match(ts, "http://100.64.0.2:2560")
    assert dev["host"] == "dit-cart"
    pub = tsinfo.public(dev)
    assert set(pub) == {"host", "dns", "ipv4", "ipv6", "online", "last_seen", "os", "direct", "relay", "latency_ms"}
    assert pub["direct"] is False and pub["relay"] == "fra" and pub["online"] is False and pub["last_seen"] > 0 and pub["dns"] == "dit-cart.tailnet-example.ts.net"
    blob = json.dumps(pub)
    for leak in ("someone@example.com", "login.tailscale.com", "secret", "nodekey", "1.2.3.4"):
        assert leak not in blob
    assert tsinfo.match(ts, "http://dit-cart.tailnet-example.ts.net:2560")["host"] == "dit-cart"
    assert tsinfo.match(ts, "http://192.168.1.9:2560") is None                       # not on the tailnet: no guess from a name
    assert tsinfo.match(ts, "") is None


def test_tailscale_missing_or_signed_out_is_said_plainly(monkeypatch, tmp_path):
    monkeypatch.setattr(tsinfo, "TEST_CLI", None); monkeypatch.setattr(tsinfo, "CANDS", ("/nonexistent/tailscale",)); monkeypatch.setitem(tsinfo._cache, "v", None)
    r = tsinfo.read(force=True)
    assert r["state"] == "missing" and "not installed" in r["message"]
    js = tmp_path / "o.json"; js.write_text(json.dumps({"BackendState": "NeedsLogin"})); log = tmp_path / "l"; log.write_text("")
    monkeypatch.setenv("FAKE_TS_LOG", str(log)); monkeypatch.setenv("FAKE_TS_JSON", str(js)); monkeypatch.setattr(tsinfo, "TEST_CLI", FAKE)
    r = tsinfo.read(force=True)
    assert r["state"] == "logged_out" and "signed out" in r["message"] and r["self"] is None


@pytest.mark.parametrize("e,state,code,cause", [
    ({"up": True, "state": "synced", "code": "ok"}, "connected", "ok", None),
    ({"up": True, "state": "catching_up", "code": "catching_up"}, "connected", "catching_up", None),
    ({"up": False, "state": "not_syncing", "code": "away"}, "away", "away", "Not reachable from this Mac"),
    ({"up": True, "state": "not_syncing", "code": "paused_version", "reason": "the other Mac is on a different version"}, "paused", "paused_version", "Different version, sync paused"),
    ({"up": True, "state": "not_syncing", "code": "clock"}, "paused", "clock", "Clocks differ"),
    ({"up": True, "state": "not_syncing", "code": "held"}, "paused", "held", "Some changes held"),
])
def test_state_codes_drive_the_icon_not_the_text(e, state, code, cause):
    m = dual.mac_entry({"base": "http://h:1", "name": "B", **e})
    assert (m["state"], m["code"], m["cause"]) == (state, code, cause)
    assert (m["note"] == "Catching up") == (code == "catching_up")


def test_away_seconds_count_from_the_first_miss():
    m = dual.mac_entry({"base": "http://h:1", "up": False, "down_since": time.time() - 90})
    assert 89 <= m["away_s"] <= 92 and m["code"] == "away"
    assert dual.mac_entry({"base": "http://h:1", "up": True, "state": "synced", "code": "ok"})["away_s"] == 0


def test_display_name_rules(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "STATE_DIR", str(tmp_path)); node.reset_cache()
    node.seed(0, name="stored-name", peer="http://127.0.0.1:9")
    cn = node.computer_name()
    assert node.display_name() == (cn or "stored-name")
    assert node.set_display_name("  Edit   Suite  ") == "Edit Suite"
    assert node.set_display_name("x" * 80) == "x" * 32
    t0 = time.time()
    assert node.set_display_name("") == (cn or "stored-name")                       # empty = the Computer Name
    assert node.get()["name_at"] <= time.time() + 1 and node.get()["name_at"] >= t0 - 1
    for odd in ("The maintainer’s MacBook Pro", "Işık Mini", "Cart 🎬 One"):
        assert node.set_display_name(odd) == odd
        assert json.loads(json.dumps({"display_name": node.display_name()}))["display_name"] == odd
    node.reset_cache()


def test_the_team_list_and_the_tailscale_details_are_loopback_only(tmp_path, monkeypatch):
    import server
    h_tail = type("H", (), {"read_only": True, "headers": {}})()
    h_local = type("H", (), {"read_only": False, "headers": {}})()
    for fn, q in ((server._nmacs, {}), (server._nmac, {"id": "self"}), (server._nname, {})):
        r = fn(q, {"name": "x"}, h_tail)
        assert isinstance(r, tuple) and r[0] == 403, fn.__name__
    link = dual.link_info(None)
    assert "macs" not in link                                              # /api/node/link keeps exactly its old fields
    assert server._nmacs({}, {}, h_local)["macs"][0]["self"] is True


# ---------------------------------------------------------------- a real 2-node (bearer) pair
from test_dual import NodeProc


@pytest.fixture
def two(tmp_path_factory):
    import tempfile
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="macs-", dir=SANDBOX)
    env = {"DIT_NO_GUI_OPEN": "1", "DIT_NO_MACOS_NOTIFY": "1"}
    imgs = {0: Imgs(os.path.join(root, "i0")), 1: Imgs(os.path.join(root, "i1"))}
    ports = {0: free_port(), 1: free_port()}
    a = NodeProc(root, "macbook", 0, ports[0], imgs[0].vols, extra=env)
    b = NodeProc(root, "mini", 1, ports[1], imgs[1].vols, extra=env)
    a.start(); b.start(); a.restart(ports[1]); b.restart(ports[0])          # point each at the other
    yield a, b
    a.kill(); b.kill()


@pytest.mark.parametrize("odd", ["The maintainer’s MacBook Pro", "Işık Mini", "Cart 🎬 One"])
def test_odd_NODE_names_do_not_break_sync(odd):
    """The stored node name goes into the X-DIT-Name request header (dual._call; owned by fix/rel-security, which percent-encodes it). Until that merges
    this is expected to FAIL for names that http.client cannot encode as latin-1 (curly quote, emoji); the display name (JSON body) is covered above."""
    import tempfile
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="macsn-", dir=SANDBOX)
    env = {"DIT_NO_GUI_OPEN": "1", "DIT_NO_MACOS_NOTIFY": "1"}
    imgs = {0: Imgs(os.path.join(root, "i0")), 1: Imgs(os.path.join(root, "i1"))}
    ports = {0: free_port(), 1: free_port()}
    a = NodeProc(root, "macbook", 0, ports[0], imgs[0].vols, extra=env)
    b = NodeProc(root, "mini", 1, ports[1], imgs[1].vols, extra=dict(env, DIT_NODE_NAME=odd))
    try:
        a.start(); b.start(); a.restart(ports[1]); b.restart(ports[0])
        wait_for(lambda: a.link().get("state") == "synced" and b.link().get("state") == "synced", 40, what="both synced with node name %r" % odd)
    finally:
        a.kill(); b.kill()


def test_bearer_pair_roster_codes_and_odd_names_over_a_real_sync(two):
    a, b = two
    wait_for(lambda: a.link().get("state") == "synced", 60, what="a synced")
    code, j, _ = a.get("/api/node/macs")
    assert code == 200 and len(j["macs"]) == 2 and j["macs"][0]["self"] and not j["macs"][1]["self"]
    assert j["macs"][1]["code"] == "ok" and j["macs"][1]["state"] == "connected"
    assert "macs" not in a.link()
    for odd in ("The maintainer’s MacBook Pro", "Işık Mini", "Cart 🎬 One"):
        code, r, _ = b.post("/api/node/name", {"name": odd})
        assert code == 200 and r["display_name"] == odd, r
        wait_for(lambda: a.get("/api/node/macs")[1]["macs"][1]["name"] == odd, 30, what="a sees %r" % odd)
        wait_for(lambda: a.link().get("state") == "synced", 30, what="still synced with %r" % odd)
        # the rename is "not synced yet" until a has read it, then it is confirmed
        wait_for(lambda: b.get("/api/node/macs")[1]["macs"][0]["pending_for"] == [], 30, what="confirmed")
    code, r, _ = b.post("/api/node/name", {"name": "y" * 33})
    assert code == 400
    # a's own name is the macOS Computer Name of the machine running the test (any length, any text), so give a a known name first
    code, r, _ = a.post("/api/node/name", {"name": "Alpha Mac"})
    assert code == 200 and r["display_name"] == "Alpha Mac", r
    wait_for(lambda: b.get("/api/node/macs")[1]["macs"][1]["name"] == "Alpha Mac", 30, what="b sees Alpha Mac")
    code, r, _ = b.post("/api/node/name", {"name": "alpha mac"})
    assert code == 409                                                     # best-effort duplicate check
    b.kill()
    wait_for(lambda: a.get("/api/node/macs")[1]["macs"][1]["code"] == "away", 60, what="away")
    m = a.get("/api/node/macs")[1]["macs"][1]
    assert m["state"] == "away" and m["cause"] == "Not reachable from this Mac" and m["last_seen"]
