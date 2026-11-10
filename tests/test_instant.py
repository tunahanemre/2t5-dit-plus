"""INSTANT (server side): the pushed state (GET /api/state/stream), the fresh state attached to an action's answer (X-DIT-Want-State), and that neither of them opens anything new:
the same headers as every other answer, the same Host guard, the same read-only rules, nothing in SYNC+'s private service."""
import http.client, json, threading, time, urllib.request, urllib.error
import pytest
from conftest import new_project
from dit import config, db
import server


@pytest.fixture
def srv(w):
    server.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    a = server.serve("127.0.0.1", 0, server.Handler)
    b = server.serve("127.0.0.1", 0, server.RO)
    yield a.server_address[1], b.server_address[1]
    a.shutdown(); b.shutdown()


def req(port, method, path, body=None, headers=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None,
                               headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(r, timeout=10) as x:
            return x.status, json.loads(x.read() or b"{}"), dict(x.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}"), dict(e.headers)
        except ValueError:
            return e.code, raw, dict(e.headers)


def frames(port, max_s, host=None, until=None):
    """Read the stream: list of (event, id, data)."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    c.putrequest("GET", "/api/state/stream?max_s=%s" % max_s, skip_host=bool(host))
    if host:
        c.putheader("Host", host)
    c.endheaders()
    r = c.getresponse()
    out = []
    if r.status != 200:
        body = r.read(); c.close()
        return r.status, dict(r.getheaders()), body
    ev, eid, data = None, None, []
    while True:
        line = r.readline()
        if not line:
            break
        line = line.decode().rstrip("\n")
        if line.startswith("event: "): ev = line[7:]
        elif line.startswith("id: "): eid = line[4:]
        elif line.startswith("data: "): data.append(line[6:])
        elif line == "" and ev:
            out.append((ev, eid, json.loads("".join(data)) if data and data[0] != "1" else None)); ev, eid, data = None, None, []
            if until and until(out):
                break
    hdr = dict(r.getheaders()); c.close()
    return 200, hdr, out


def test_state_carries_seq_and_it_never_changes_the_tag(w, srv):
    pa, _ = srv
    new_project(w)
    c1, s1, h1 = req(pa, "GET", "/api/state")
    assert c1 == 200 and isinstance(s1["seq"], int)
    c2, s2, h2 = req(pa, "GET", "/api/state", headers={"If-None-Match": h1["ETag"]})
    assert c2 == 304                                   # seq is added after the tag: an unchanged screen is still a 304
    c3, s3, _ = req(pa, "GET", "/api/state")
    assert s3["seq"] > s1["seq"]                       # every full answer is newer than the one before


def test_stream_says_when_the_state_changed_and_carries_no_state(w, srv):
    pa, _ = srv
    pid = new_project(w)
    got = {}

    def reader():
        got["r"] = frames(pa, 6, until=lambda o: sum(1 for e in o if e[0] == "changed") >= 2)
    t = threading.Thread(target=reader); t.start()
    time.sleep(1.0)
    code, j, _ = req(pa, "POST", "/api/settings", {"keep_awake": not bool(db.get_setting("keep_awake", True))})
    assert code == 200
    t.join(20)
    status, hdr, fr = got["r"]
    assert status == 200 and hdr["Content-Type"].startswith("text/event-stream")
    ch = [f for f in fr if f[0] == "changed"]
    assert len(ch) >= 2 and all(f[2] is None for f in ch)              # a frame is a tap on the shoulder: nothing from the state is in it
    assert ch[0][1].startswith('"') and ch[0][1] != ch[1][1]            # the id is the ETag, quotes included, and it moved
    code, st, h = req(pa, "GET", "/api/state")
    assert h["ETag"] == ch[-1][1]                                      # asking for the state with the last id is a 304: nothing to fetch
    assert req(pa, "GET", "/api/state", headers={"If-None-Match": ch[-1][1]})[0] == 304


def test_stream_answer_headers_match_every_other_answer(w, srv):
    pa, _ = srv
    _c, _j, hs = req(pa, "GET", "/api/state")
    status, hh, _fr = frames(pa, 1)
    assert status == 200
    for k in ("Content-Security-Policy", "X-Content-Type-Options", "Referrer-Policy"):
        assert hh.get(k) == hs.get(k), k
    assert hh["Cache-Control"] == "no-store"


def test_stream_refuses_a_foreign_host_name(w, srv):
    pa, _ = srv
    status, _h, _b = frames(pa, 1, host="evil.example")
    assert status == 403                               # DNS rebinding guard, same as every route


def test_stream_is_not_part_of_the_sync_only_service(w, srv, monkeypatch):
    pa, _ = srv
    monkeypatch.setattr(config, "SYNC_ONLY", True)
    status, _h, _b = frames(pa, 1)
    assert status == 404
    monkeypatch.setattr(config, "SYNC_ONLY", False)


def test_read_only_address_streams_taps_only_and_stays_read_only(w, srv):
    pa, pb = srv
    new_project(w)
    status, _h, fr = frames(pb, 1.2, until=lambda o: len(o) >= 1)
    assert status == 200 and fr[0][0] == "changed" and fr[0][2] is None        # nothing of the state rides on the stream, so nothing new is readable over the tailnet
    code, st, _ = req(pb, "GET", "/api/state")
    assert code == 200 and st["read_only"] is True                              # the state itself is still asked for through the route that applies the viewer rules
    code, j, _ = req(pb, "POST", "/api/settings", {"keep_awake": False}, headers={"X-DIT-Want-State": "1"})
    assert code == 403 and "_state" not in j           # a refusal carries no state, and asking for it opens nothing


def test_action_answer_carries_the_fresh_state_only_when_asked(w, srv):
    pa, _ = srv
    new_project(w)
    new = not bool(db.get_setting("keep_awake", True))
    code, j, _ = req(pa, "POST", "/api/settings", {"keep_awake": new})
    assert code == 200 and "_state" not in j           # nobody asked: the answer is exactly what it was
    code, j, _ = req(pa, "POST", "/api/settings", {"keep_awake": not new}, headers={"X-DIT-Want-State": "1"})
    assert code == 200 and j["_state"]["settings"]["keep_awake"] == (not new) and j["_state"]["seq"] > 0 and j["_state_etag"].startswith('"')
    code, st, h = req(pa, "GET", "/api/state")
    assert j["_state_etag"] == h["ETag"]               # the tag handed over is the tag a poll would see
    code, j, _ = req(pa, "POST", "/api/project/active", {"id": 99999}, headers={"X-DIT-Want-State": "1"})
    assert code >= 400 and "_state" not in j           # a failed action says why and nothing else


def test_state_attached_to_an_action_is_what_get_state_answers(w, srv):
    pa, _ = srv
    new_project(w)
    _c, j, _ = req(pa, "POST", "/api/settings", {"keep_awake": False}, headers={"X-DIT-Want-State": "1"})
    _c, st, _ = req(pa, "GET", "/api/state")
    a, b = dict(j["_state"]), dict(st)
    for k in ("seq", "now", "internal", "link"):
        a.pop(k, None); b.pop(k, None)
    assert a == b
