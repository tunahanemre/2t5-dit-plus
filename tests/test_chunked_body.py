"""NATIVE POST-BODY (2026-11-11): a POST body sent as Transfer-Encoding: chunked (what Go's reverse proxy sends for the Wails window's requests, whose length is unknown) read as EMPTY,
so project create answered "Type a project name first." with the name typed. The server now reads chunked bodies. Raw sockets, a real server on a private port."""
import json, socket
import pytest
import server
from conftest import new_project


@pytest.fixture
def srv(w):
    server.HUB = w.hub
    a = server.serve("127.0.0.1", 0, server.Handler)
    yield a.server_address[1]
    a.shutdown()


def raw_post(port, path, chunks, keep=False, extra=""):
    s = socket.create_connection(("127.0.0.1", port), timeout=20)
    body = b"".join(b"%x\r\n" % len(c) + c + b"\r\n" for c in chunks) + b"0\r\n\r\n"
    s.sendall(("POST %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n%s\r\n" % (path, port, extra)).encode() + body)
    buf = b""
    while b"\r\n\r\n" not in buf:
        buf += s.recv(65536)
    head, _, rest = buf.partition(b"\r\n\r\n")
    n = int([l.split(b":")[1] for l in head.split(b"\r\n") if l.lower().startswith(b"content-length")][0])
    while len(rest) < n:
        rest += s.recv(65536)
    s.close()
    return int(head.split()[1]), json.loads(rest.decode())


def test_chunked_post_body_is_read_in_pieces(w, srv):
    j = json.dumps({"name": "2026-11-CHUNKED", "client": "T", "daily_gb": 200}).encode()
    code, r = raw_post(srv, "/api/project", [j[:10], j[10:25], j[25:]])        # split mid-token on purpose
    assert code == 200 and r.get("id"), (code, r)
    code, r = raw_post(srv, "/api/project", [j])
    assert code == 400 and "already" in json.dumps(r).lower(), (code, r)             # the first create really stored the name


def test_chunked_empty_and_oversize_bodies_behave_like_content_length(w, srv):
    code, r = raw_post(srv, "/api/project", [])                                  # no bytes: the same answer as an empty Content-Length body
    assert code == 400 and "project name" in r["error"].lower(), (code, r)
    big = json.dumps({"name": "2026-11-BIGCHUNK", "notes": "x" * 2_100_000}).encode()
    code, r = raw_post(srv, "/api/project", [big[i:i + 500_000] for i in range(0, len(big), 500_000)])
    assert code == 400 and "too large" in r["error"].lower(), (code, r)           # the 2 MB cap holds for chunked bodies too
