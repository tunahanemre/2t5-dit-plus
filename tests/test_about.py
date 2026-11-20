"""About card backend: GET /api/about, GET /api/about/notice?name=, the health flags. Read-only; notices only from Contents/Resources/Notices (DIT_NOTICES_DIR in tests)."""
import os

import pytest

from dit import about, config


@pytest.fixture
def notices(tmp_path, monkeypatch):
    d = tmp_path / "Notices"
    d.mkdir()
    (d / "Blackmagic-RAW-SDK-License.rtf").write_text(r"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\f0\pard Licence text\par Second \'e9 line\par}")
    (d / "COPYING.txt").write_text("plain notice text\n")
    (d / ".hidden").write_text("no")
    (tmp_path / "secret.txt").write_text("outside")
    monkeypatch.setenv("DIT_NOTICES_DIR", str(d))
    return d


def test_info_shape_and_listed_notices(notices):
    i = about.info()
    assert i["app"] == "dit-plus" and i["version"] and set(i) >= {"app", "version", "build", "commit", "components", "notices"}
    assert [c["name"] for c in i["components"]] == ["Python", "ffmpeg", "Blackmagic RAW"] and i["components"][0]["version"]
    assert sorted(n["file"] for n in i["notices"]) == ["Blackmagic-RAW-SDK-License.rtf", "COPYING.txt"]        # a hidden file is not listed


def test_app_id_follows_the_service_mode(monkeypatch):
    monkeypatch.setattr(config, "SYNC_ONLY", True)
    assert about.app_id() == "sync-plus"
    monkeypatch.setattr(config, "SYNC_ONLY", False)
    monkeypatch.setattr(config, "PLAYER_ONLY", True, raising=False)
    assert about.app_id() == "player-plus"


def test_notice_text_reads_only_listed_files(notices):
    listed = {n["name"]: n["file"] for n in about.notices()}
    t = about.notice_text("Blackmagic RAW SDK License")
    assert t is not None and "Licence text" in t and "Second é line" in t and "\\rtf" not in t and "fonttbl" not in t
    assert about.notice_text("COPYING.txt") == "plain notice text\n"                                          # the file name works too
    for bad in ("../secret", "../secret.txt", "..", "/etc/passwd", "COPYING.txt/../../secret.txt", "", ".hidden", "nope", "a\x00b", "x" * 300, None, 5):
        assert about.notice_text(bad) is None, bad
    assert listed


def test_no_notices_folder_means_an_empty_list(monkeypatch, tmp_path):
    monkeypatch.setenv("DIT_NOTICES_DIR", str(tmp_path / "missing"))
    assert about.notices() == [] and about.notice_text("anything") is None


def test_routes_and_health_flags(notices, monkeypatch):
    import server
    playerplus = pytest.importorskip("dit.playerplus")           # the standalone Player+ service exists on the public line only
    assert playerplus.route_ok("GET", "/api/about") and playerplus.route_ok("GET", "/api/about/notice") and not playerplus.route_ok("POST", "/api/about")
    out = {fn.__name__: fn for _m, rx, fn in server.ROUTES if rx.pattern in ("^/api/about$", "^/api/about/notice$")}
    assert set(out) == {"_about", "_about_notice"}
    assert out["_about"]({}, None, None)["app"] == "dit-plus"
    code, body, ctype = out["_about_notice"]({"name": "COPYING.txt"}, None, None)
    assert code == 200 and body == b"plain notice text\n" and ctype.startswith("text/plain")
    assert out["_about_notice"]({"name": "../x"}, None, None)[0] == 404
    hl = next(fn for _m, rx, fn in server.ROUTES if rx.pattern == "^/api/health$")
    monkeypatch.setattr(config, "PLAYER_ONLY", True, raising=False)
    assert hl({}, None, None)["about"] is True and "update" not in hl({}, None, None)
    monkeypatch.setattr(config, "PLAYER_ONLY", False, raising=False)
    monkeypatch.setattr(config, "SYNC_ONLY", True)
    assert hl({}, None, None)["about"] is True


def test_sync_only_health_says_about(monkeypatch):
    import server
    hl = next(fn for _m, rx, fn in server.ROUTES if rx.pattern == "^/api/health$")
    monkeypatch.setattr(config, "SYNC_ONLY", True)
    assert hl({}, None, None)["about"] is True
