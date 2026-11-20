"""2T5 Player+ / Sync+ standalone service side: the Player+ route allow-list (walked over the whole route table), the fence, the branding. No app, no real drive, no DIT+ data."""
import os

import pytest

from dit import appfence, config, playerplus


def test_route_allow_list_matrix():
    ok = playerplus.route_ok
    assert ok("GET", "/api/health")
    assert ok("GET", "/api/standalone/info") and ok("POST", "/api/standalone/open") and ok("GET", "/api/standalone/abcd/frame")
    assert not ok("GET", "/api/standalone/finder-open") and not ok("POST", "/api/standalone/finder-open")      # the default-handler switch belongs to DIT+'s embedded Player
    assert ok("GET", "/api/setup/deps") and ok("GET", "/api/setup/gates")
    assert ok("POST", "/api/setup/deps/redline/install") and ok("POST", "/api/setup/deps/art_cmd/install")
    for dep in ("ffmpeg", "python_parts", "python_sync", "python_aaf", "braw_sdk", "slate_ai"):
        assert not ok("POST", "/api/setup/deps/%s/install" % dep)
    assert not ok("POST", "/api/setup/done")
    for p in ("/api/state", "/api/volumes", "/api/job", "/api/jobs", "/api/settings", "/api/volume/eject", "/api/drive/format/run", "/api/live/stream", "/api/repl/fence", "/api/uninstall"):
        assert not ok("GET", p) and not ok("POST", p), p


def test_route_table_walk_only_allowed_routes_answer():
    """Every route in server.py is either on the allow-list or refused: nothing that offloads, formats or ejects can be reached in player-only mode."""
    import server
    allowed = []
    for method, rx, fn in server.ROUTES:
        pat = rx.pattern[1:-1]
        probe = pat.replace("(.+)", "x").replace("([a-z0-9_]+)", "redline").replace("([0-9a-f]{16})", "0123456789abcdef")
        probe = __import__("re").sub(r"\(\?:[^)]*\)|\([^)]*\)", "1", probe)
        if playerplus.route_ok(method, probe):
            allowed.append((method, pat))
    for method, pat in allowed:
        assert pat in ("/api/health", "/api/about", "/api/about/notice") or pat.startswith("/api/standalone/") or pat.startswith("/api/setup/"), (method, pat)
    assert any(p.startswith("/api/standalone/") for _, p in allowed)


def test_static_pages_of_other_apps_are_refused():
    assert playerplus.static_ok("/standalone.html") and playerplus.static_ok("/player.js") and playerplus.static_ok("/assets/brand/favicon-32.png")
    for p in ("/index.html", "/calc.html", "/sync-plus.html", "/m.html", "/m/x", "/sw.js"):
        assert not playerplus.static_ok(p), p


def test_fence_refuses_state_outside_the_app_folder(tmp_path, monkeypatch):
    root = tmp_path / "2T5 Player+"
    root.mkdir()
    monkeypatch.setattr(config, "DATA", str(root))
    monkeypatch.setattr(config, "STATE_DIR", str(root / "state"))
    monkeypatch.setattr(config, "PRIVATE_DIR", str(root / "state" / "private"))
    monkeypatch.setattr(config, "SECRETS", str(root / "state" / "t.env"))
    monkeypatch.setattr(config, "REPL_TOKEN_FILE", str(root / "state" / "r.env"))
    monkeypatch.setattr(config, "DATA_GUARD", None)
    monkeypatch.setattr(config, "PEER", None)
    monkeypatch.setenv("DIT_DB_PATH", str(root / "player.db"))
    appfence.fence(str(root), "Player+")                                       # all inside: fine
    monkeypatch.setattr(config, "SECRETS", os.path.join(os.path.expanduser("~"), "Library", "Application Support", "2T5-DIT", "secrets", "dit-telegram.env"))
    with pytest.raises(RuntimeError, match="secrets"):
        appfence.fence(str(root), "Player+")
    monkeypatch.setattr(config, "SECRETS", str(root / "state" / "t.env"))
    monkeypatch.setattr(config, "PEER", "http://other:2561")
    with pytest.raises(RuntimeError, match="PEER"):
        appfence.fence(str(root), "Player+")
    monkeypatch.setattr(config, "PEER", None)
    monkeypatch.setenv("DIT_DB_PATH", str(tmp_path / "elsewhere.db"))
    with pytest.raises(RuntimeError, match="database"):
        appfence.fence(str(root), "Player+")


def test_fence_refuses_a_dit_plus_folder(tmp_path):
    d = tmp_path / "2T5 DIT+"
    d.mkdir()
    with pytest.raises(RuntimeError, match="DIT\\+ folder"):
        appfence.fence(str(d), "Player+")


def test_decoders_come_from_the_app_folder_only(tmp_path):
    from dit import decoders
    old = list(decoders.DECODER_DIRS), os.environ.get("DIT_DECODERS_DIR")
    try:
        appfence.scope_decoders(str(tmp_path))
        assert [os.path.basename(os.path.dirname(d)) if d.endswith("decoders") and "vendor" in d else d for d in decoders.DECODER_DIRS][-1] == str(tmp_path / "decoders")
        assert not any(".2t5-dit" in d or "2T5-DIT" in d for d in decoders.decoder_dirs())
    finally:
        decoders.DECODER_DIRS = old[0]
        os.environ.pop("DIT_DECODERS_DIR", None) if old[1] is None else os.environ.__setitem__("DIT_DECODERS_DIR", old[1])


def test_branding_only_touches_the_named_pages():
    assert appfence.brand("standalone.html", b"<title>2T5 DIT+ Player</title> DIT+ Player") == b"<title>2T5 Player+</title> Player+"
    assert appfence.brand("sync-plus.html", b"<title>2T5 SYNC+</title> SYNC+") == b"<title>2T5 Sync+</title> Sync+"
    assert appfence.brand("index.html", b"2T5 DIT+ Player SYNC+") == b"2T5 DIT+ Player SYNC+"
    js = appfence.brand("sync-plus.js", b"text: '2T5 DIT+ is not set up on this Mac yet. Open 2T5 DIT+ once to set it up, then open SYNC+ again.' text: 'Open 2T5 DIT+' toast('Open 2T5 DIT+ from your Applications folder.', 4000) SYNC+")
    assert b"DIT+" not in js and b"SYNC+" not in js and b"Sync+" in js
