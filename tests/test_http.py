import json, os, re, urllib.request, urllib.error, threading
import pytest
from conftest import new_project
from dit import db, projects
import server


def req(port, method, path, body=None, headers=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(r, timeout=10) as x:
            return x.status, x.read(), dict(x.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


@pytest.fixture
def srv(w):
    server.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    a = server.serve("127.0.0.1", 0, server.Handler)
    b = server.serve("127.0.0.1", 0, server.RO)
    yield a.server_address[1], b.server_address[1]
    a.shutdown(); b.shutdown()


def test_pages_headers_and_no_delete_route_at_all(w, srv):
    pa, pb = srv
    code, body, h = req(pa, "GET", "/")
    assert code == 200 and b"2T5 DIT" in body and "no-cache" in h["Cache-Control"] and h["ETag"] and "default-src 'self'" in h["Content-Security-Policy"]
    assert req(pa, "GET", "/api/state")[0] == 200
    # not one route on the server can delete, erase or format: none is named so, and DELETE/PUT/PATCH are refused everywhere
    # (the maintainer 2026-11-07: reports and projects CAN be deleted, as a synced tombstone; files go to reports/_deleted/. Those four POST routes are the only
    # exception; nothing erases, formats or removes media or a disk.)
    tomb = re.compile(r"^\^?/api/(project|report)/.*/(delete|restore)\$?$")
    for m, rx, fn in server.ROUTES:
        if tomb.match(rx.pattern):
            assert m == "POST", rx.pattern
            continue
        if rx.pattern.lstrip("^").startswith("/api/calc/"):          # the calculator door: "formats" there means camera recording formats; read-only maths, no disk is touched
            assert m == "GET" or rx.pattern.strip("^$") in ("/api/calc/plan", "/api/calc/check"), rx.pattern
            continue
        assert not re.search(r"delete|remove|erase|format|wipe|clear(?!ance)", rx.pattern + fn.__name__, re.I), rx.pattern
    for p in ("/api/job/1", "/api/project", "/api/drive/assign", "/api/report/1", "/", "/api/anything"):
        for meth in ("DELETE", "PUT", "PATCH"):
            assert req(pa, meth, p, {} if meth != "DELETE" else None)[0] == 405, (meth, p)
    # footage is served only for clips the job copied (and on the tailnet only when tailnet_media is on): see tests/test_b5_security.py
    assert req(pa, "GET", "/..%2f..%2fetc%2fpasswd")[0] == 404


def test_cross_origin_post_refused_and_tailnet_listener_is_read_only(w, srv):
    pa, pb = srv
    assert req(pa, "POST", "/api/project", {"name": "2026-11-ACME-X"}, {"Origin": "http://evil.example"})[0] == 403
    code, body, _ = req(pb, "POST", "/api/project", {"name": "2026-11-ACME-X"})
    assert code == 403 and b"read-only" in body
    assert req(pb, "GET", "/api/state")[0] == 200
    assert json.loads(req(pb, "GET", "/api/state")[1])["read_only"] is True
    code, body, _ = req(pa, "POST", "/api/project", {"name": "2026-11-ACME-X", "client": "ACME"})
    assert code == 200 and db.one("SELECT 1 FROM project WHERE name='2026-11-ACME-X'")
    assert req(pa, "POST", "/api/project", {"name": "bad name"})[0] == 400
    db.set_setting("remote_actions", True)
    assert req(pb, "POST", "/api/project/active", {"id": 1})[0] == 200
