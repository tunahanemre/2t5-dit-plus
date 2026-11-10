"""Batch B7: what a stranger's install does by default (empty maintainer values, no link to the maintainer's asset server), an honest alert digest, project frame rates,
checksum types, Setup wording in error messages, and the calculator's camera search."""
import hashlib, json, os, re, subprocess, sys, urllib.request

import pytest
from conftest import new_project
from helpers import wait_for
from dit import calc, config, db, engine, expect, gear, meta, notify, projects, reports2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLEAN = {k: v for k, v in os.environ.items() if not k.startswith("DIT_")}


def _clean_run(code):
    r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r); " % ROOT + code], capture_output=True, text=True, cwd=ROOT, env={**CLEAN, "HOME": CLEAN.get("HOME", "/tmp")}, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_code_defaults_hold_no_maintainer_values():
    out = _clean_run("import json; from dit import config, guard; print(json.dumps({'ex': config.EXCLUDED_VOLUMES, 'uu': config.EXCLUDED_UUIDS, 'sys': config.SYSTEM_VOLUMES, 'dc': config.DRIVE_COPY_VOLUME,"
                     " 'url': config.DEFAULTS['assets_url'], 'a001': guard.excluded_name('A001'), 'a001b': guard.excluded_name('A001 1'), 'fps': config.flag_fps(), 'co': __import__('dit.reports2', fromlist=['x']).HEADER_DEFAULT['company']}))")
    assert out["ex"] == [] and out["uu"] == [] and out["sys"] == [] and out["dc"] == ""
    assert out["url"] == "" and out["a001"] is False and out["a001b"] is False       # an ARRI / RED first card called A001 is a card
    assert out["fps"] is None and out["co"] == ""


def test_no_asset_link_means_no_network_and_no_gear_sent(w, monkeypatch):
    new_project(w)
    db.set_setting("assets_url", "")
    def boom(*a, **k):
        raise AssertionError("a fresh install must not contact any asset server")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    assert gear.enabled() is False
    assert gear.refresh()["ok"] is False
    uid = gear.add_local("Sony FX3", "Cameras", "Sony", "ILME-FX3", "SN-9")
    assert gear.push_new() == 0
    assert db.one("SELECT sync_state, sync_note FROM gear WHERE uid=?", (uid,))["sync_state"] == "new"        # kept on this Mac, nothing attempted


def test_digest_lists_every_alert_it_marks_sent(w):
    new_project(w)
    db.set_setting("telegram_mode", "everything")             # digest mechanics with arbitrary kinds; the tiers are pinned in test_telegram_tiers.py
    w.tg.fail = True
    for i in range(40):
        lvl = "bad" if i % 10 == 9 else "warn"
        notify.alert("t%d" % i, "alert number %02d " % i + "x" * 90, card_key="Cam A · A%02d" % i, level=lvl, dedupe="d%d" % i)
    notify.flush()
    w.tg.fail = False
    for _ in range(4):
        notify.flush()
    wait_for(lambda: db.one("SELECT COUNT(*) n FROM alert WHERE tg_state='pending'")["n"] == 0, 20, what="queue drained")
    listed = "\n".join(w.tg.texts())
    for i in range(40):
        assert "alert number %02d" % i in listed, "alert %d was marked sent but never listed" % i
    assert db.one("SELECT COUNT(*) n FROM alert WHERE tg_state='sent'")["n"] == 40
    first = w.tg.texts()[0]
    assert first.index("alert number 09") < first.index("alert number 00")                     # problems come first


def test_digest_failure_keeps_unsent_alerts_queued(w):
    new_project(w)
    db.set_setting("telegram_mode", "everything")
    w.tg.fail = True
    for i in range(30):
        notify.alert("t%d" % i, "queued %d " % i + "y" * 100, dedupe="e%d" % i)
    notify.flush()
    assert db.one("SELECT COUNT(*) n FROM alert WHERE tg_state='pending'")["n"] == 30
    w.tg.fail = False


def test_no_telegram_uses_notification_center_and_does_not_retry(w, monkeypatch):
    new_project(w)
    os.remove(config.SECRETS)
    monkeypatch.delenv("DIT_NO_MACOS_NOTIFY", raising=False)
    from dit import macnotify
    shown = []
    monkeypatch.setattr(macnotify, "notify", lambda *a, **k: shown.append(a) or True)
    notify.alert("copy_error", "Copy A failed on clip C001", level="bad", dedupe="mac1")
    assert notify.flush() >= 1 and shown
    assert db.one("SELECT tg_state FROM alert WHERE dedupe='mac1'")["tg_state"] == "mac_sent"
    monkeypatch.setattr(macnotify, "notify", lambda *a, **k: False)                  # macOS refuses (no desktop session): the alert stays on the page, no retry loop
    notify.alert("copy_error", "second", level="bad", dedupe="mac2")
    notify.flush()
    assert db.one("SELECT tg_state FROM alert WHERE dedupe='mac2'")["tg_state"] == "page_only"


def test_frame_rate_is_checked_only_against_a_rate_someone_set():
    assert "fps" not in calc.merge_expected(None, {}, {})
    assert calc.check_settings({"fps": 23.976, "vfr": True}, calc.merge_expected(None), "") == []             # nothing expected: no false difference, no phone-VFR sentence
    exp = calc.merge_expected({"fps": 24})
    assert calc.check_settings({"fps": 25}, exp) and not calc.check_settings({"fps": 24}, exp)
    assert any("variable frame rate" in x for x in calc.check_settings({"fps": 24, "vfr": True}, exp))
    assert meta._fps_off(25, None) is False and meta._fps_off(25, 24) is True and meta._fps_off(24, 24) is False


def test_project_frame_rate_sets_the_clip_flag_and_report_text(w):
    new_project(w)
    day = projects.add_day(w.pid)
    expect.set_("project", w.pid, {"fps": 24})
    rec = {"name": "A001C001.mov", "size": 1000, "file": "A001C001.mov", "technical": {"fps": 25, "fps_flag": False, "duration": 10}, "decode_ok": True}
    job = db.run("INSERT INTO job(project_id,day_id,state,source_path,algo,created) VALUES(?,?,?,?,?,?)", (w.pid, day if isinstance(day, int) else day["id"], "done", "/x", "xxh64", db.now()))
    expect.annotate(job, [rec])
    assert rec["technical"]["fps_flag"] is True and rec["technical"]["fps_expected"] == 24.0
    rec2 = {"name": "B.mov", "size": 1000, "file": "B.mov", "technical": {"fps": 24, "fps_flag": True, "duration": 10}, "decode_ok": True}
    expect.annotate(job, [rec2])
    assert rec2["technical"]["fps_flag"] is False


@pytest.mark.parametrize("algo,fn", [("md5", hashlib.md5), ("sha1", hashlib.sha1)])
def test_md5_and_sha1_are_real_checksum_types(tmp_path, algo, fn):
    p = tmp_path / "f.bin"; p.write_bytes(os.urandom(300000))
    assert engine.hash_file(str(p), algo) == fn(p.read_bytes()).hexdigest()


def test_unknown_checksum_type_is_refused_not_swapped():
    with pytest.raises(ValueError):
        engine.new_hasher("crc32")
    assert set(engine.ALGOS) >= {"xxh64", "xxh128", "md5", "sha1"}


def test_blocked_messages_use_the_words_setup_shows():
    ui = open(os.path.join(ROOT, "ui", "rules.js")).read()
    for label in (engine.LABEL_DUPLICATES, engine.LABEL_PARTIAL):
        assert label in ui, "Setup has no switch called %r" % label
    src = open(os.path.join(ROOT, "dit", "engine.py")).read()
    assert "Allow ingest of duplicates" not in src and "Allow partial offload" not in src


def test_calc_formats_finds_a_partial_name_and_suggests_when_nothing_matches():
    assert calc.formats("alexa 35") and calc.formats("ARRI ALEXA 35")
    assert calc.formats("nonexistent-cam-xyz") == []
    r = subprocess.run([sys.executable, os.path.join(ROOT, "bin", "dit-calc"), "formats", "--camera", "Sony ILME-NOPE"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "no library rows" in r.stderr and "Did you mean" in r.stderr


def test_production_info_appears_once_a_role_is_filled_and_company_is_not_ours(w):
    new_project(w)
    db.set_setting("report_header", {"roles": {"director": "A. Director"}})
    doc = reports2._base("card", 1, w.pid, "T", "", [{"h": "Report Summary", "kv": []}])
    assert any(s["h"] == "Production Info" for s in doc["sections"]) and doc["header"]["company"] == ""
    doc2 = reports2._base("card", 1, w.pid, "T", "", [{"h": "Report Summary", "kv": []}], opts={"production_info": False})
    assert not any(s["h"] == "Production Info" for s in doc2["sections"])
    db.set_setting("report_header", {})
    doc3 = reports2._base("card", 1, w.pid, "T", "", [{"h": "Report Summary", "kv": []}])
    assert not any(s["h"] == "Production Info" for s in doc3["sections"])
