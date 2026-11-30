"""Host-name rules of the page listeners (DNS rebinding), the window credential, the routes that need the page token, keeper addresses and constant-time compares on non-ASCII input."""
import http.client, json, socket, threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
import pytest
from helpers import free_port
import server
from dit import config, group, repl, role, driveformat as df

TOKEN = "tok-for-the-host-tests"


class Web:
    def __init__(self, handler, mp):
        mp.setattr(server, "READY", True)
        mp.setattr(server, "PAGE_TOKEN", TOKEN)
        self.srv = ThreadingHTTPServer(("127.0.0.1", free_port()), handler)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def call(self, method, path, host=None, origin=None, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            h = {"Host": host if host is not None else "127.0.0.1:%d" % self.port}
            if origin: h["Origin"] = origin
            h.update(headers or {})
            data = None
            if body is not None:
                data = json.dumps(body); h["Content-Type"] = "application/json"
            c.putrequest(method, path, skip_host=True)
            for k, v in h.items():
                c.putheader(k, v)
            if data is not None:
                c.putheader("Content-Length", str(len(data)))
            c.endheaders(data.encode() if data is not None else None)
            r = c.getresponse()
            raw = r.read()
            try:
                return r.status, json.loads(raw or b"{}")
            except ValueError:
                return r.status, raw
        finally:
            c.close()

    def close(self):
        self.srv.shutdown(); self.srv.server_close()


@pytest.fixture
def own(monkeypatch):
    """This Mac's own names, fixed: its host name, a Bonjour name and a tailnet name."""
    monkeypatch.setattr(server, "own_names", lambda: frozenset({"studio-mac", "studio-mac.local", "studio-mac.tailnet-example.ts.net"}))


@pytest.fixture
def web(monkeypatch, own):
    ws = []
    def mk(h):
        w = Web(h, monkeypatch); ws.append(w); return w
    yield mk
    for w in ws:
        w.close()


@pytest.mark.parametrize("handler", ["Handler", "RO"])
def test_a_rebound_name_is_refused_on_every_listener_class(web, handler):
    w = web(getattr(server, handler))
    for bad in ("evil.local", "evil.local:2560", "attacker", "x.tailnet-example.ts.net", "x.example.com", "studio-mac.evil.com", "studio-mac.local.evil.com"):
        st, _ = w.call("GET", "/api/health", host=bad)
        assert st == 403, bad
        st, _ = w.call("GET", "/api/window", host=bad, origin="http://" + bad, headers={"X-DIT-Window": "1"})
        assert st == 403, bad


def test_the_real_own_names_work(web):
    w = web(server.Handler)
    for good in ("127.0.0.1:%d" % w.port, "localhost:%d" % w.port, "[::1]:%d" % w.port, "studio-mac:%d" % w.port, "Studio-Mac.local:%d" % w.port, "studio-mac.tailnet-example.ts.net", "100.64.0.103", "studio-mac.local."):
        st, _ = w.call("GET", "/api/about", host=good)
        assert st == 200, good


def test_an_empty_tailscale_answer_is_cached_for_seconds_not_minutes(monkeypatch):
    clock = {"now": 1000.0}
    answers = [set(), {"studio-mac.tailnet-example.ts.net", "studio-mac"}]
    calls = []
    monkeypatch.setattr(server.time, "time", lambda: clock["now"])
    monkeypatch.setattr(server, "_tailnet_self_names", lambda: calls.append(1) or answers[min(len(calls) - 1, 1)])
    monkeypatch.setattr(server.phone, "local_name", lambda: "")
    monkeypatch.setattr(server.socket, "gethostname", lambda: "box.local")
    monkeypatch.setitem(server._OWN, "t", 0.0)
    assert "studio-mac.tailnet-example.ts.net" not in server.own_names()          # Tailscale was not up yet: empty answer
    clock["now"] += 10
    server.own_names(); assert len(calls) == 1                              # still the cached answer inside 15 s
    clock["now"] += 10                                                      # 20 s later: asked again
    assert "studio-mac.tailnet-example.ts.net" in server.own_names() and len(calls) == 2
    clock["now"] += 200                                                     # a real answer stays for the full 5 minutes
    server.own_names(); assert len(calls) == 2
    clock["now"] += 200
    server.own_names(); assert len(calls) == 3


def test_a_port_that_is_not_a_port_number_is_refused(web, monkeypatch):
    monkeypatch.setattr(server, "own_names", lambda: frozenset({"studio-mac", "localhost"}))
    for bad in ("127.0.0.1:user@example.com", "localhost:evil.com", "localhost:", "localhost:80x", "localhost:-1", "localhost:+80", "localhost:65536", "localhost:８０",
                "studio-mac:1_0", "[::1]x", "[::1]:evil", "[::1]:99999", "[::1]@evil.com"):
        assert server._host_ok(bad) is False, bad
    w = web(server.Handler)
    for bad in ("127.0.0.1:user@example.com", "localhost:evil.com"):
        st, _ = w.call("GET", "/api/health", host=bad)
        assert st == 403, bad
    for good in ("localhost:0", "localhost:65535", "127.0.0.1:2560", "[::1]:2560", "[::1]", "studio-mac:80", "::1"):
        assert server._host_ok(good) is True, good


def test_the_window_credential_needs_an_own_name_and_a_host_header(web):
    w = web(server.Handler)
    ok = w.call("GET", "/api/window", headers={"X-DIT-Window": "1"})
    assert ok[0] == 200 and ok[1]["token"] == TOKEN
    st, j = w.call("GET", "/api/window", host="evil.local", origin="http://evil.local", headers={"X-DIT-Window": "1"})
    assert st == 403 and "token" not in j
    assert server._host_ok("", strict=True) is False and server._host_ok("") is True        # the window route insists on a Host; the global check lets an HTTP/1.0 client through


def test_rebinding_cannot_reach_the_token_and_so_cannot_switch_remote_actions_on(web):
    w = web(server.Handler)
    st, _ = w.call("POST", "/api/settings", host="evil.local", origin="http://evil.local", body={"remote_actions": True})
    assert st == 403
    st, _ = w.call("POST", "/api/phone/pair/start", host="evil.local", origin="http://evil.local", body={})
    assert st == 403


@pytest.mark.parametrize("path", ["/api/project", "/api/drive/assign", "/api/drive/unassign", "/api/drive/prepare", "/api/project-root/migrate", "/api/project-root/undo", "/api/luts", "/api/export", "/api/export/nle", "/api/job/7/cancel"])
def test_the_state_changing_routes_that_had_no_token_now_need_the_page_token(web, path):
    assert server._page_path(path)
    w = web(server.Handler)
    st, j = w.call("POST", path, body={})
    assert st == 403 and j.get("code") == "window_token"


def test_project_root_migrate_only_plans_unless_told_otherwise(monkeypatch):
    seen = []
    monkeypatch.setattr(server, "HUB", SimpleNamespace(running=[]))
    monkeypatch.setattr(server.projroot, "migrate", lambda roots=None, dry_run=False: seen.append(dry_run) or {"batch": None, "drives": {}})
    h = SimpleNamespace(headers={}, path="/api/project-root/migrate")
    server._project_root_migrate({}, {}, h)
    server._project_root_migrate({}, {"dry_run": True}, h)
    server._project_root_migrate({}, {"dry_run": False}, h)
    assert seen == [True, True, False]


@pytest.mark.parametrize("url,ok", [
    ("http://10.0.0.5:2560", True), ("http://100.64.0.103:2560", True), ("http://127.0.0.1:2560", True), ("http://localhost:2560", True),
    ("http://mac.tailnet-example.ts.net:2560", True),
    ("http://evil.local:2560", False), ("http://studio:2560", False), ("http://8.8.8.8:2560", False), ("ftp://10.0.0.5", False), ("http://evil.example.com:2560", False),
])
def test_keeper_and_member_addresses_stay_private_or_tailnet(url, ok):
    assert server._keeper_addr_ok(url) is ok
    assert group.member_url_ok(url) is (ok and url.startswith("http://") and ":" in url.split("//")[1])


def test_non_ascii_credentials_are_a_clean_refusal(monkeypatch):
    monkeypatch.setattr(role, "token", lambda: "secret-token")
    with pytest.raises(repl.AuthError):
        repl.check_token({"Authorization": "Bearer sécret"})
    repl.check_token({"Authorization": "Bearer secret-token"})
    f = dict(device="d", volume_uuid="u", serial="s", mount="/m", capacity=1, fs_raw="x", volume_name="n")
    tok = df.make_token(f, "sess")
    assert df.check_token(f, "sess", tok[:-40] + "é" * 40, set()) == "changed"
    assert df.check_token(f, "sess", tok, set()) is None
