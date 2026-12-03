"""binding a listener must never wait for DNS.

http.server's HTTPServer.server_bind asks socket.getfqdn() for the name of the address it binds. On a network whose resolver is slow (a hosted CI runner took 35 s
for 127.0.0.1) every start of the DIT+ / SYNC+ service, and switching the local-network listener on, waited that long. The app never uses that name."""
import socket
import time

import server


def _slow_dns(monkeypatch, seconds=3.0):
    calls = []

    def slow(name=""):
        calls.append(name)
        time.sleep(seconds)
        return name or "localhost"

    monkeypatch.setattr(socket, "getfqdn", slow)
    return calls


def test_serve_binds_at_once_even_when_the_name_lookup_is_slow(monkeypatch):
    calls = _slow_dns(monkeypatch)
    t0 = time.monotonic()
    s = server.serve("127.0.0.1", 0, server.Handler)
    try:
        took = time.monotonic() - t0
        assert took < 1.0, "binding waited %.1f s for a name lookup" % took
        assert calls == []
        port = s.server_address[1]
        socket.create_connection(("127.0.0.1", port), timeout=5).close()                 # it listens
    finally:
        s.shutdown()
        s.server_close()


def test_the_local_network_listener_class_binds_at_once_too(monkeypatch):
    calls = _slow_dns(monkeypatch)
    t0 = time.monotonic()
    s = server.LanServer(("127.0.0.1", 0), server.LanHandler)
    try:
        assert time.monotonic() - t0 < 1.0
        assert calls == []
    finally:
        s.server_close()
