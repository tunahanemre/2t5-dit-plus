"""The alerts drawer's Undo: POST /api/alert/<id>/restore brings a dismissed alert back; /api/state carries job_id for 'Show'."""
import json, urllib.request, urllib.error
import pytest
from dit import db, notify
import server


def req(port, method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=10) as x:
            return x.status, json.loads(x.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture
def srv(w):
    server.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    a = server.serve("127.0.0.1", 0, server.Handler)
    b = server.serve("127.0.0.1", 0, server.RO)
    yield a.server_address[1], b.server_address[1]
    a.shutdown(); b.shutdown()


def active(aid): return db.one("SELECT active FROM alert WHERE id=?", (aid,))["active"]


def test_dismiss_then_restore(w, srv):
    pa, pb = srv
    aid = notify.alert("disk_nearly_full", "X has only 3 GB free.", card_key="X", level="warn", dedupe="lowspace:1:0", telegram=False)
    assert req(pa, "POST", "/api/alert/%d/dismiss" % aid, {})[1] == {"ok": True} and active(aid) == 0
    code, j = req(pa, "POST", "/api/alert/%d/restore" % aid, {})
    assert code == 200 and j == {"ok": True, "restored": True} and active(aid) == 1
    assert req(pa, "POST", "/api/alert/%d/restore" % aid, {})[1]["restored"] is False       # already active: nothing changes


def test_restore_does_not_duplicate_a_condition_that_came_back(w, srv):
    pa, pb = srv
    a1 = notify.alert("copy_error", "boom", level="bad", dedupe="err:9", telegram=False)
    req(pa, "POST", "/api/alert/%d/dismiss" % a1, {})
    a2 = notify.alert("copy_error", "boom again", level="bad", dedupe="err:9", telegram=False)       # the same condition raised again after the dismiss
    assert a2 and a2 != a1
    j = req(pa, "POST", "/api/alert/%d/restore" % a1, {})[1]
    assert j["restored"] is False and active(a1) == 0 and active(a2) == 1


def test_restore_unknown_and_read_only(w, srv):
    pa, pb = srv
    assert req(pa, "POST", "/api/alert/99999/restore", {})[0] == 400
    aid = notify.alert("x", "t", level="info", telegram=False)
    req(pa, "POST", "/api/alert/%d/dismiss" % aid, {})
    assert req(pb, "POST", "/api/alert/%d/restore" % aid, {})[0] == 403 and active(aid) == 0       # the read-only page cannot undo either


def test_state_alert_rows_carry_job_id_for_show(w, srv):
    pa, pb = srv
    notify.alert("camera_mismatch", "m", card_key="Cam X", level="warn", job_id=None, telegram=False)
    rows = req(pa, "GET", "/api/state")[1]["alerts"]
    assert rows and {"id", "kind", "level", "text", "card_key", "created", "job_id"} <= set(rows[0])
