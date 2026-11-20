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


# Format a BACKUP drive (2026-11-09): exactly these routes may carry the word "format" (method + path). Nothing else with format, erase, delete, wipe or remove in its name may exist.
FORMAT_ROUTES = {("POST", "review"), ("GET", "review"), ("POST", "arm"), ("POST", "run"), ("POST", "cancel"), ("GET", "status"), ("GET", "eligible"), ("POST", "checked")}
FORMAT_RX = re.compile(r"^\^?/api/drive/format/(review|arm|run|cancel|status|eligible|checked)\$?$")


def format_route_allowed(method, pattern, fn_name):
    m = FORMAT_RX.match(pattern)
    return bool(m) and (method, m.group(1)) in FORMAT_ROUTES and fn_name.startswith("_fmt") and not re.search(r"delete|remove|erase|wipe|clear(?!ance)", fn_name, re.I)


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
        if format_route_allowed(m, rx.pattern, fn.__name__):          # only the Format routes of docs/FORMAT-API.md, by exact path, method and handler name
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
    # Since 2026-11-11 any usable name is accepted as typed ("bad name" is fine); only a name that cannot be a folder is refused (a slash)
    assert req(pa, "POST", "/api/project", {"name": "a/b"})[0] == 400
    assert req(pa, "POST", "/api/project", {"name": "bad name"})[0] == 200
    db.set_setting("remote_actions", True)
    assert req(pb, "POST", "/api/mac/0/act", {"verb": "stop", "job": 999})[0] == 403          # 'remote actions' no longer means any tailnet device (2026-11-19): a PAIRED phone only (tests/test_phone.py)
    from dit import phone
    code = phone.start_pairing()["code"]
    tok = json.loads(req(pb, "POST", "/api/phone/pair", {"code": code, "name": "t"})[1])["token"]
    assert req(pb, "POST", "/api/mac/0/act", {"verb": "stop", "job": 999}, {"X-DIT-Phone": tok, "X-DIT-Request-Id": "http-test-0001"})[0] == 404          # authorized, reached the action: no such job


def test_only_the_listed_format_routes_are_allowed_and_any_other_format_route_still_fails():
    ok = [("POST", r"^/api/drive/format/review$", "_fmt_review"), ("GET", r"^/api/drive/format/review$", "_fmt_review_get"), ("POST", r"^/api/drive/format/arm$", "_fmt_arm"), ("POST", r"^/api/drive/format/run$", "_fmt_run"),
          ("POST", r"^/api/drive/format/cancel$", "_fmt_cancel"), ("GET", r"^/api/drive/format/status$", "_fmt_status"), ("GET", r"^/api/drive/format/eligible$", "_fmt_eligible"), ("POST", r"^/api/drive/format/checked$", "_fmt_checked")]
    for m, p, f in ok:
        assert format_route_allowed(m, p, f), (m, p)
    bad = [("POST", r"^/api/drive/format$", "_fmt_x"), ("POST", r"^/api/card/format$", "_fmt_card"), ("POST", r"^/api/drive/format-card$", "_fmt_card"), ("POST", r"^/api/drive/format/wipe$", "_fmt_wipe"),
           ("POST", r"^/api/drive/format/review/extra$", "_fmt_review"), ("POST", r"^/api/drive/format/erase$", "_fmt_erase"), ("POST", r"^/api/volume/format$", "_fmt_volume"), ("DELETE", r"^/api/drive/format/review$", "_fmt_review"),
           ("GET", r"^/api/drive/format/arm$", "_fmt_arm"), ("GET", r"^/api/drive/format/run$", "_fmt_run"), ("POST", r"^/api/drive/format/status$", "_fmt_status"), ("POST", r"^/api/drive/(\w+)/format/review$", "_fmt_review"),
           ("POST", r"^/api/drive/format/review$", "_delete_all"), ("POST", r"^/api/drive/format/review$", "format_review"), ("POST", r"^/api/card/(\d+)/erase$", "_fmt_erase"), ("POST", r"^/api/disk/delete$", "_fmt_x")]
    for m, p, f in bad:
        assert not format_route_allowed(m, p, f), (m, p, f)
        # and the test's own rule rejects each of them as a route (the generic word check is what fails)
        assert re.search(r"delete|remove|erase|format|wipe|clear(?!ance)", p + f, re.I)
    # the real server holds the allowed set and nothing more with those words
    seen = {(m, FORMAT_RX.match(rx.pattern).group(1)) for m, rx, fn in server.ROUTES if FORMAT_RX.match(rx.pattern)}
    assert seen == FORMAT_ROUTES
