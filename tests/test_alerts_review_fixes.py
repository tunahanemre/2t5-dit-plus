"""BC-3: Undo only brings back an alert a person dismissed, not one that ended by itself. dp-02: old failures stay in the page's alert list behind routine rows.
dp-07: a waiting card is info, not a warning and never red; see test_alert_severity.py."""
import json, urllib.request, urllib.error
import pytest
from dit import db, notify, api
import server
from test_alert_restore import req, srv, active   # noqa: F401  (fixture reuse)


def test_restore_refuses_an_alert_that_resolved_by_itself(w, srv):
    pa, _ = srv
    server._DISMISSED.clear()                       # another test's database reused this id
    aid = notify.alert("gap", "gap", level="warn", dedupe="gap:1", telegram=False)
    notify.resolve("gap:1")
    code, j = req(pa, "POST", "/api/alert/%d/restore" % aid, {})
    assert code == 200 and j["restored"] is False and active(aid) == 0


def test_restore_still_works_after_a_dismiss(w, srv):
    pa, _ = srv
    aid = notify.alert("gap", "gap", level="warn", dedupe="gap:2", telegram=False)
    req(pa, "POST", "/api/alert/%d/dismiss" % aid, {})
    assert req(pa, "POST", "/api/alert/%d/restore" % aid, {})[1]["restored"] is True and active(aid) == 1


def test_an_old_failure_is_not_pushed_out_by_routine_rows(w):
    bad = notify.alert("verification_failed", "bad one", level="bad", dedupe="v:1", telegram=False)
    for i in range(50):
        notify.alert("safe", "safe %d" % i, level="ok", dedupe="safe:%d" % i, telegram=False)
    rows = api.state(w.hub)["alerts"]
    assert bad in [r["id"] for r in rows]
    assert len([r for r in rows if r["level"] == "ok"]) == 40
    assert [r["id"] for r in rows] == sorted((r["id"] for r in rows), reverse=True)
