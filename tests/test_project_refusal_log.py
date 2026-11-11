"""A refused POST /api/project leaves one server log line with the evidence (with the name in the field)."""
import logging
import pytest
from conftest import w  # noqa: F401
import server
from dit import projects


class _H:
    def __init__(self, headers):
        self.headers = headers


def test_line_has_time_reason_name_length_keys_agent_and_referer():
    s = projects.refusal_log_line("Type a project name first.", {"name": "", "client": "SECRET-CLIENT", "daily_gb": 5}, {"User-Agent": "2T5-DIT WKWebView", "Referer": "http://127.0.0.1:2561/"}, when="2026-11-11T11:40:00")
    assert s.startswith("project create refused at 2026-11-11T11:40:00: Type a project name first.")
    assert "name_len=0" in s and "body_keys=client,daily_gb,name" in s
    assert "user_agent=2T5-DIT WKWebView" in s and "referer=http://127.0.0.1:2561/" in s
    assert "SECRET-CLIENT" not in s                                  # values are never logged, except the name


def test_missing_name_and_missing_headers():
    s = projects.refusal_log_line("Type a project name first.", {"client": "x"}, {})
    assert "name_len=missing" in s and "user_agent=-" in s and "referer=-" in s


def test_the_route_writes_it_when_it_refuses_and_still_refuses(w, caplog):
    with caplog.at_level(logging.WARNING, logger="dit.http"):
        with pytest.raises(projects.Refused):
            server._pc({}, {"name": "   ", "client": "c"}, _H({"User-Agent": "UA-X", "Referer": "http://r/"}))
    msgs = [r.getMessage() for r in caplog.records]
    assert any("project create refused" in m and "Type a project name first." in m and "name_len=3" in m and "user_agent=UA-X" in m and "referer=http://r/" in m for m in msgs), msgs


def test_a_good_create_logs_nothing(w, caplog, monkeypatch):
    monkeypatch.setattr(server, "HUB", type("Hub", (), {"reconcile_jobs": lambda self: None})())
    with caplog.at_level(logging.WARNING, logger="dit.http"):
        server._pc({}, {"name": "2026-11-LOGTEST"}, _H({}))
    assert not [r for r in caplog.records if "project create refused" in r.getMessage()]
