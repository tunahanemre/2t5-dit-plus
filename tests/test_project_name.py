"""Project names. A name he types is accepted as typed; only a name that cannot be a folder on macOS/exFAT is refused,
and then the refusal carries the fix. The auto-formatted house name is offered by GET /api/project/name-check (the page shows it with "Use" and "Keep my name")."""
import pytest
from conftest import w  # noqa: F401
from dit import db, projects


def test_free_and_lowercase_names_are_accepted_as_typed(w):
    for nm in ("my film", "acme commercial 2026", "2026-11-acme-spot", "Kısa Film", "Ünal & Co", "x"):
        pid = projects.create_project(nm)
        assert db.one("SELECT name FROM project WHERE id=?", (pid,))["name"] == nm                 # keeps his casing, spaces and letters
    assert projects.create_project("2026-11-ACME-COMMERCIAL")                                      # house style still works


def test_only_names_that_cannot_be_a_folder_are_refused_and_say_the_fix(w):
    for bad, frag in (("", "Type a project name"), ("   ", "Type a project name"), ("a/b", "Try a-b"), ("a:b", "Try a-b"), ("..", "dot"), (".hidden", "dot"), ("trailing.", "dot"),
                      ("CON", "reserved"), ("_REPORTS", "reserved"), ("x" * 130, "too long"), ("tab\tname", "Try")):
        with pytest.raises(projects.Refused) as e:
            projects.create_project(bad)
        assert frag in str(e.value), (bad, str(e.value))


def test_a_duplicate_is_refused_whatever_the_case(w):
    projects.create_project("Same Name")
    with pytest.raises(projects.Refused, match="already exists"):
        projects.create_project("same name")


def test_house_format_offer():
    f = projects.house_format_name
    assert f("acme commercial", ym="2026-11") == "2026-11-ACME-COMMERCIAL"
    assert f("2026-11 acme spot") == "2026-11-ACME-SPOT"
    assert f("Kısa film ünal", ym="2026-11") == "2026-11-KISA-FILM-UNAL"
    assert f("", ym="2026-11") == "2026-11-PROJECT"
    assert projects.PROJECT_RE.match(f("whatever you type!", ym="2026-11"))


def test_name_check_route_shape(w):
    import server
    r = server._pnamecheck({"name": "acme commercial"}, None, None)
    assert r["ok"] and not r["house"] and r["formatted"].endswith("-ACME-COMMERCIAL")
    r = server._pnamecheck({"name": "2026-11-ACME-SPOT"}, None, None)
    assert r["ok"] and r["house"]
    r = server._pnamecheck({"name": "a/b"}, None, None)
    assert not r["ok"] and r["fix"] == "a-b" and "Try a-b" in r["error"]
