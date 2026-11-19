"""F4 (wording and first run): what a person reads must not carry the maintainer's machine, drive or show names, nor British "colour"."""
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
BANNED = re.compile(r"MacBook|Mac mini|WS-0\d|Show|tailnet|2T5 Assets|A001|ARCH0|tailnet-example|studio-mac", re.I)


def _ui_files():
    return [p for p in UI.iterdir() if p.suffix in (".js", ".html", ".css")]


def test_ui_text_has_no_internal_names():
    hits = []
    for p in _ui_files():
        for n, line in enumerate(p.read_text().splitlines(), 1):
            m = BANNED.search(re.sub(r"\.tailnet\b", ".net_", line))             # `v.tailnet` is the name of an API field in code, not a word the person reads
            if m:
                hits.append("%s:%d %s" % (p.name, n, m.group(0)))
    assert not hits, hits


def test_ui_and_messages_use_color_not_colour():
    for p in _ui_files():
        for n, line in enumerate(p.read_text().splitlines(), 1):
            # c.colour is the stored field name of a camera row; only the visible words matter
            assert "colour" not in line.lower().replace("c.colour", ""), "%s:%d" % (p.name, n)


def test_server_messages_do_not_name_the_makers_machines():
    from dit import chain, projects, repl
    for mod in (chain, projects, repl):
        src = Path(mod.__file__).read_text()
        for m in re.finditer(r'(?:Refused|ValueError|alert)\(\s*"([^"]*)"', src):
            assert not BANNED.search(m.group(1)), m.group(1)


def test_gear_source_is_off_until_set(tmp_path):
    from dit import config, db, gear
    db.init(str(tmp_path / "g.db"))
    assert config.DEFAULTS["assets_url"] == ""
    assert gear.refresh() == {"ok": False, "n": 0, "error": "no gear source set"}     # no network call without a source
    assert gear.push_new() == 0
    # the Gear card only draws when a source is set
    js = (UI / "app.js").read_text()
    assert "${gear.assets_url ? `<h2 class=\"sec\">Gear</h2>" in js


def test_existing_install_keeps_its_gear_source(tmp_path, monkeypatch):
    from dit import config, db
    monkeypatch.setenv("DIT_NO_GUI_OPEN", "1")
    monkeypatch.setattr(config, "LEGACY_ASSETS_URL", "https://gear.example.test:8450")      # the Mac's launch file sets DIT_ASSETS_URL; the code names no host
    db.init(str(tmp_path / "a.db"))
    assert db.get_setting("assets_url") == ""                       # new install: no source
    db.run("INSERT INTO gear(uid,name,origin,sync_state,fetched) VALUES('u1','Cam','assets','synced','x')")
    db.init(str(tmp_path / "a.db"))                                 # next start, gear already came from the source
    assert db.get_setting("assets_url") == config.LEGACY_ASSETS_URL


def test_first_run_rows_do_not_send_a_bundle_user_to_brew(monkeypatch):
    from dit import firstrun
    monkeypatch.setattr(firstrun, "_has_installer", lambda: False)
    py = firstrun.p_python_runtime()["how"]
    assert py["kind"] == "info" and "brew" not in (py.get("note") or "") and "command" not in py
    parts = firstrun._py_how(["xxhash"]) if not firstrun._wheelhouse() else None
    if parts:
        assert parts["kind"] == "info" and "install.sh" not in str(parts)
    note = firstrun.p_notifications()["how"]["note"]
    assert "Dock launcher" not in note
    monkeypatch.setenv("DIT_SLATE_OCR", __file__)
    assert "Reading clapperboards (slates)" not in firstrun.p_clt()["needed_for"]
    monkeypatch.delenv("DIT_SLATE_OCR")
    assert "Reading clapperboards (slates)" in firstrun.p_clt()["needed_for"]
