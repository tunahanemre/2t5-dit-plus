"""Server hardening: the minimal state for an unpaired phone, frame headers, a clean 400 for a bad body, the cap on open event streams, safe report links."""
import http.client, json, threading, time
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
import pytest
from helpers import free_port
import server
from dit import doclook, phone, db, role, node, changetoken, api, reportdoc

TOKEN = "tok-for-the-http-tests"


def _bind(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", free_port()), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(server, "READY", True)
    monkeypatch.setattr(server, "PAGE_TOKEN", TOKEN)
    monkeypatch.setattr(server, "_live", lambda: True)
    made = []
    def mk(handler=server.Handler):
        s = _bind(handler); made.append(s); return s
    yield mk
    for s in made:
        s.shutdown(); s.server_close()


def _req(srv, method, path, body=None, headers=None, raw=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    try:
        h = dict(headers or {})
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        c.putrequest(method, path)
        for k, v in h.items():
            c.putheader(k, v)
        if data is not None and "Content-Length" not in h:
            c.putheader("Content-Length", str(len(data)))
        c.endheaders(data)
        r = c.getresponse()
        b = r.read()
        return r.status, r, b
    finally:
        c.close()


def test_every_answer_refuses_to_be_framed(web):
    s = web()
    for path in ("/api/about", "/", "/api/nothing-here"):
        st, r, _b = _req(s, "GET", path)
        csp = r.getheader("Content-Security-Policy") or ""
        assert "frame-ancestors 'none'" in csp, (path, st)
        assert r.getheader("X-Frame-Options") == "DENY", path
    assert "frame-ancestors 'none'" in server.APP_CSP


def test_the_report_page_csp_keeps_frame_ancestors():
    import inspect
    src = inspect.getsource(server._report)
    assert "frame-ancestors 'none'" in src


def test_a_bad_content_length_is_one_fixed_sentence(web):
    s = web()
    checked = 0
    for bad in ("12abc", "-5", "1e3", "0x10", "é", "1_0", "+5"):
        try:
            st, _r, b = _req(s, "POST", "/api/phone/pair/cancel", headers={"X-DIT-Page": TOKEN, "Content-Length": bad.encode("latin-1", "replace").decode("latin-1")}, raw=b"")
        except Exception:
            continue                                                       # the client library may refuse to send it at all
        assert st == 400 and json.loads(b)["error"] == "the Content-Length is not a number", (bad, st, b)
        assert "invalid literal" not in b.decode()
        checked += 1
    assert checked >= 4


def test_a_content_length_that_is_not_plain_ascii_digits_is_refused():
    for bad in ("1_0", "+5", "-0", "１２", "١٢", "1 2", "0x10", "1.0"):
        h = SimpleNamespace(headers={"Content-Length": bad}, path="/api/anything", _chunked=lambda: False)
        with pytest.raises(ValueError) as e:
            server.Handler._body_read(h)
        assert str(e.value) == "the Content-Length is not a number", bad
    h = SimpleNamespace(headers={"Content-Length": "2"}, path="/api/anything", _chunked=lambda: False, rfile=__import__("io").BytesIO(b"{}"))
    assert server.Handler._body_read(h) == {}


def test_a_deeply_nested_or_broken_body_is_a_clean_400_not_a_500(web):
    s = web()
    hdr = {"X-DIT-Page": TOKEN, "Content-Type": "application/json"}
    deep = b'{"a":' + b"[" * 100000 + b"]" * 100000 + b"}"
    for raw in (deep, b'{"a": ', b"\xff\xfe\x00not utf8", b"[1,2]", b"nope"):
        st, _r, b = _req(s, "POST", "/api/phone/pair/cancel", headers=hdr, raw=raw)
        assert st == 400, (raw[:20], st, b[:200])
        err = json.loads(b)["error"]
        assert err == "the body must be a JSON object" and "Expecting" not in err and "recursion" not in err.lower()


def test_open_event_streams_are_capped_per_source_and_in_all(web, monkeypatch):
    gate, started = threading.Event(), threading.Semaphore(0)
    def hold(self, qs):
        started.release(); gate.wait(20)
        self.close_connection = True
        self._send(200, {"ok": True})
    monkeypatch.setattr(server.Handler, "_sse", hold)
    monkeypatch.setattr(server, "STREAMS_MAX_PER_SOURCE", 2)
    monkeypatch.setattr(server, "STREAMS_MAX_TOTAL", 3)
    s = web(server.RO)
    out = []
    ths = [threading.Thread(target=lambda: out.append(_req(s, "GET", "/api/live/stream")[0])) for _ in range(2)]
    for t in ths: t.start()
    for _ in range(2): assert started.acquire(timeout=10)
    st, r, b = _req(s, "GET", "/api/live/stream")                           # a third from the same source
    assert st == 429 and json.loads(b)["code"] == "too_many_streams" and r.getheader("Retry-After")
    assert server._STREAMS["total"] == 2 and server._STREAMS["by"] == {"127.0.0.1": 2}
    gate.set()
    for t in ths: t.join(10)
    assert out == [200, 200]
    deadline = time.time() + 5                                                  # the client has its 200 before the server's finally frees the slot: wait for the release
    while time.time() < deadline and (server._STREAMS["total"] or server._STREAMS["by"]):
        time.sleep(0.02)
    assert server._STREAMS["total"] == 0 and server._STREAMS["by"] == {}      # every slot given back


def test_the_streams_of_the_mac_own_window_are_not_counted(web, monkeypatch):
    monkeypatch.setattr(server.Handler, "_sse", lambda self, qs: self._send(200, {"ok": True}))
    monkeypatch.setattr(server, "STREAMS_MAX_PER_SOURCE", 0)
    s = web(server.Handler)
    assert _req(s, "GET", "/api/live/stream")[0] == 200


def _rich_state():
    return {"version": "9.9", "now": "t", "project": {"name": "2026-11-ACME-X", "client": "ACME"}, "day": {"n": 1}, "cards": [{"name": "A001", "mount": "/Volumes/A001"}], "settings": {"export_folder": "/Users/x"},
            "pending_drives": [{"name": "BackupDrive"}], "link": {"node": "Studio Mac"}, "live": True, "role": "primary",
            "alerts": [{"id": 3, "kind": "card_done", "level": "ok", "text": "Card A safe to eject", "card_key": "c:A001", "created": "t0", "tg_state": "x", "job_id": 5, "project_deleted": False}]}


def _state_for(monkeypatch, lan, paired):
    monkeypatch.setattr(api, "state", lambda hub: _rich_state())
    monkeypatch.setattr(changetoken, "state_token", lambda hub, extra: None)
    monkeypatch.setattr(server, "_os_user", lambda: "The maintainer")
    monkeypatch.setattr(server, "_live", lambda: True)
    monkeypatch.setattr(role, "role", lambda: "primary")
    monkeypatch.setattr(node, "configured", lambda: False)
    monkeypatch.setattr(db, "get_setting", lambda k, d=None: d)
    monkeypatch.setattr(phone, "device_for", lambda headers, ip=None, touch=True: {"id": "d1", "name": "iPhone"} if paired else None)
    h = SimpleNamespace(lan=lan, read_only=True, headers={}, client_address=("192.168.1.9", 5555))
    code, body, _tag = server._state_build(h, None)
    assert code == 200
    return json.loads(body)


def test_an_unpaired_phone_on_the_lan_gets_only_the_minimal_state(monkeypatch):
    st = _state_for(monkeypatch, lan=True, paired=False)
    assert set(st) == {"version", "now", "role", "live", "read_only", "minimal", "paired", "alerts", "seq"}
    assert st["version"] == "9.9" and st["role"] == "primary" and st["live"] is True and st["minimal"] is True
    assert st["alerts"] == [{"id": 3, "kind": "card_done", "level": "ok", "text": "Card A safe to eject", "created": "t0"}]
    text = json.dumps(st)
    for leak in ("The maintainer", "ACME", "A001", "Backup", "Studio Mac", "/Users/x", "/Volumes", "os_user", "settings", "card_key"):
        assert leak not in text.replace("Card A safe", ""), leak


def test_a_paired_phone_and_the_tailnet_keep_the_full_state(monkeypatch):
    for lan, paired in ((True, True), (False, False)):
        st = _state_for(monkeypatch, lan=lan, paired=paired)
        assert st["project"]["name"] == "2026-11-ACME-X" and st["os_user"] == "The maintainer" and "cards" in st and not st.get("minimal")


@pytest.mark.parametrize("href,ok", [("/api/report/3", True), ("#sec1", True), ("https://example.com/x", True), ("http://example.com", True),
                                      ("javascript:alert(1)", False), ("JaVaScRiPt:alert(1)", False), ("data:text/html,x", False), ("//evil.com/x", False), ("file:///etc/passwd", False), ("", False), (None, False), ("/a\nb", False),
                                      ("/\\evil.com", False), ("/a\\b", False), ("https://example.com\\@evil.com", False), ("#a\\b", False)])
def test_report_links_allow_only_local_anchor_and_http_targets(href, ok):
    assert bool(doclook.safe_href(href)) is ok


def test_a_report_section_link_with_a_script_target_is_not_a_link():
    sec = {"h": "Objects", "links": [{"label": "bad", "count": 1, "href": "javascript:alert(1)"}, {"label": "good", "count": 2, "href": "/api/report/9"}], "paras": []}
    parts = []
    reportdoc._section_html(sec, parts)
    out = "".join(parts)
    assert "javascript:" not in out and "href='/api/report/9'" in out and "bad 1" in out
