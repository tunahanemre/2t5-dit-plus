"""Card safety A: cleared to format. Rows, effective state, blockers, ticks, skip path, validity, door, routes. No disk images: a temp folder stands in for the card."""
import json, os, time, urllib.request, urllib.error
import pytest
from helpers_lite import lite, seed, tech
from dit import db, clearance, clipmeta, door, notify, gaps, safetyreport, engine, role
import server


T0 = 1_700_000_000_000_000_000        # whole seconds: the test volume keeps no finer file times


class Hub:
    """The part of chain.Hub the clearance code uses."""
    def __init__(self, card):
        self.card = card
        self.vols = {card: {"volume_uuid": "U1", "name": "CARD", "mount": card}}
        self.here = True
        self.running = {}

    def source_is_job_card(self, job, need_known=True):
        return self.here and os.path.isdir(job.get("source_path") or "")


def make(lite, monkeypatch, decode="ok", n=2):
    monkeypatch.setattr(clearance.guard, "prove", lambda root, **k: None)            # the copy drives count as connected
    meta = {"decode": {"v": 1, "state": decode, "first": {"state": decode, "msg": "Invalid data found"}} if decode == "failed" else {"v": 1, "state": decode}}
    clips = [{"rel": "CLIPS/C%04d.MP4" % i, "size": 100, "tech": tech(), "meta": meta} for i in range(1, n + 1)]
    jid = seed(lite, clips)
    card = os.path.join(lite.root, "card"); os.makedirs(os.path.join(card, "CLIPS"), exist_ok=True)
    for c in clips:
        p = os.path.join(card, c["rel"]); open(p, "wb").write(b"x" * 100); os.utime(p, ns=(T0, T0))
    db.run("UPDATE job_file SET mtime_ns=? WHERE job_id=?", (T0, jid))
    db.run("UPDATE job SET meta_done=1, source_path=?, source_uuid='U1', total_files=? WHERE id=?", (card, n, jid))
    db.run("UPDATE job_dest SET mhl_ok=1, mhl_path='x.mhl' WHERE job_id=?", (jid,))
    clipmeta.store_counts(jid)
    return jid, card, Hub(card)


def wait_check(jid, hub, state="clean"):
    clearance.recheck_card(hub, jid, force=True)
    for _ in range(100):
        r = clearance.recheck_state(jid)
        if r and r["state"] != "checking":
            break
        time.sleep(0.05)
    assert clearance.recheck_state(jid)["state"] == state, clearance.recheck_state(jid)


def body(jid, p, **kw):
    return {"job_id": jid, "signed_by": ["Ayse Yilmaz"], "note": "", "seen": [w["id"] for w in p["warnings"] if w["level"] != "info"], "basis_hash": p["basis_hash"], **kw}


@pytest.fixture(autouse=True)
def _clean():
    clearance._RECHECK.clear()
    yield
    clearance._RECHECK.clear()


def test_clean_card_can_sign_and_the_record_is_complete(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    p = clearance.panel(hub, jid)
    assert p["status"] == "blocked" and [b["id"] for b in p["blockers"]] == ["card.recheck_unfinished"] and p["blockers"][0]["skippable"]
    with pytest.raises(clearance.Conflict) as e:
        clearance.sign(hub, body(jid, p))                                              # no fresh card check: one is started and the person is asked to try again
    assert e.value.extra.get("state") == "checking"
    wait_check(jid, hub)
    p = clearance.panel(hub, jid)
    assert p["status"] == "can_sign" and p["card_recheck"]["state"] == "clean" and "same 2 files (name, size and time)" in p["card_recheck"]["text"]
    r = clearance.sign(hub, body(jid, p, note="second reader too"))
    assert r["ok"] and r["clearance"]["who"] == ["Ayse Yilmaz"]
    row = db.one("SELECT * FROM card_clearance WHERE id=?", (r["id"],))
    assert row["via"] == "page" and row["volume_uuid"] == "U1" and row["basis_hash"] == p["basis_hash"] and json.loads(row["saw_json"]) == []
    assert clearance.panel(hub, jid)["status"] == "cleared" and clearance.tile(jid)["text"].startswith("Cleared to format in the camera · Ayse Yilmaz")
    from dit import audit
    assert any(l for l in audit.tail(20) if l.get("a") == "card_cleared" and l.get("sha256"))               # the audit line carries a digest of the row
    assert db.get_setting("clearance_last_signer") == "Ayse Yilmaz" and not db.q("SELECT 1 FROM alert WHERE kind LIKE 'clearance%' AND active=1")      # no alert for a sign


def test_names_and_text_limits(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    wait_check(jid, hub)
    p = clearance.panel(hub, jid)
    for bad in ([], [""], ["A"], ["x" * 61], ["Ayse\x07Yilmaz"], ["Ayse Yilmaz", "ayse  yilmaz"], ["A B", "C D", "E F"]):
        with pytest.raises(ValueError):
            clearance.sign(hub, body(jid, p, signed_by=bad))
    with pytest.raises(ValueError):
        clearance.sign(hub, body(jid, p, note="n" * 501))
    r = clearance.sign(hub, body(jid, p, signed_by=["Ayse Yilmaz", "Bora Kaya"]))
    assert json.loads(db.one("SELECT who_json FROM card_clearance WHERE id=?", (r["id"],))["who_json"]) == ["Ayse Yilmaz", "Bora Kaya"]


def test_findings_need_one_tick_per_group_and_a_changed_basis_is_refused(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch, decode="failed")
    wait_check(jid, hub)
    p = clearance.panel(hub, jid)
    ids = [w["id"] for w in p["warnings"]]
    assert "decode.failed" in ids and p["status"] == "can_sign"
    with pytest.raises(clearance.Conflict) as e:
        clearance.sign(hub, body(jid, p, seen=[]))
    assert e.value.extra["missing"] == ids and "Tick every warning" in str(e.value)
    with pytest.raises(clearance.Conflict) as e:                                      # a stale panel: something changed while the person looked
        clearance.sign(hub, body(jid, p, basis_hash="0000"))
    assert "panel" in e.value.extra
    r = clearance.sign(hub, body(jid, p, seen=ids + ["not.a.server.id"]))
    assert json.loads(db.one("SELECT seen_json FROM card_clearance WHERE id=?", (r["id"],))["seen_json"]) == ids      # only ids the server computed are stored


def test_basis_hash_ignores_prose_and_sync_but_notices_a_new_warning(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    wait_check(jid, hub)
    h1 = clearance.panel(hub, jid)["basis_hash"]
    assert clearance.panel(hub, jid)["basis_hash"] == h1
    db.update_meta(jid, "CLIPS/C0001.MP4", lambda cur: cur.update(decode={"v": 1, "state": "failed", "first": {"state": "failed", "msg": "x"}}))
    clipmeta.store_counts(jid)
    assert clearance.panel(hub, jid)["basis_hash"] != h1


def test_new_changed_and_reused_name_files_block_and_cannot_be_skipped(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    open(os.path.join(card, "CLIPS", "C0003.MP4"), "wb").write(b"y")
    wait_check(jid, hub, "new_files")
    p = clearance.panel(hub, jid)
    assert p["status"] == "blocked" and any(b["id"] == "card.new_files" and not b["skippable"] for b in p["blockers"])
    with pytest.raises(clearance.Conflict):
        clearance.sign(hub, body(jid, p, skipped=["card.new_files"], skip_reason="ignore it"))
    os.remove(os.path.join(card, "CLIPS", "C0003.MP4"))                                # (test cleanup of our own temp file)
    p1 = os.path.join(card, "CLIPS", "C0001.MP4")                                       # a formatted and re-shot card: the same name, another size
    open(p1, "wb").write(b"z" * 55); os.utime(p1, ns=(T0, T0))
    wait_check(jid, hub, "changed_files")
    assert any(b["id"] == "card.changed_files" for b in clearance.panel(hub, jid)["blockers"])
    open(p1, "wb").write(b"x" * 100); os.utime(p1, ns=(T0 + 5_000_000_000, T0 + 5_000_000_000))                    # the same name and size, another time
    wait_check(jid, hub, "changed_files")
    assert clearance.tile(jid)["text"] == "Cannot clear: 1 file not offloaded"


def test_old_name_only_check_would_have_called_a_reused_card_clean(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    p1 = os.path.join(card, "CLIPS", "C0001.MP4"); open(p1, "wb").write(b"z" * 55)
    assert engine.card_unseen_files(jid, card) == []                                   # names only: reads clean
    assert engine.card_changes(jid, card)["changed"] == ["CLIPS/C0001.MP4"]


def test_skip_path_needs_a_typed_reason_and_is_printed(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    hub.here = False                                                                    # the card is in the other Mac's reader
    p = clearance.panel(hub, jid)
    assert [b["id"] for b in p["blockers"] if b["skippable"]] == ["card.not_here"] and p["status"] == "blocked" and "sign on that Mac" in p["blockers"][0]["text"]
    with pytest.raises(clearance.Conflict):
        clearance.sign(hub, body(jid, p))
    with pytest.raises(ValueError):
        clearance.sign(hub, body(jid, p, skipped=["card.not_here"], skip_reason="ok"))
    r = clearance.sign(hub, body(jid, p, skipped=["card.not_here"], skip_reason="card already left the set"))
    assert r["skipped"] == ["card.not_here"]
    row = db.one("SELECT skipped_json, skip_reason FROM card_clearance WHERE id=?", (r["id"],))
    assert json.loads(row["skipped_json"]) == ["card.not_here"] and row["skip_reason"] == "card already left the set"
    assert "card not checked" in clearance.tile(jid)["text"]
    assert "signed without: card check (reason: card already left the set)" in safetyreport.cleared_text(jid)[1]


def test_decode_pending_is_a_skippable_blocker_not_a_tick(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch, decode="pending")
    wait_check(jid, hub)
    p = clearance.panel(hub, jid)
    assert any(b["id"] == "decode.pending" and b["skippable"] for b in p["blockers"]) and not [w for w in p["warnings"] if w["id"].startswith("decode")]


def test_withdraw_resign_and_the_two_mac_rules(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    wait_check(jid, hub)
    p = clearance.panel(hub, jid)
    a = clearance.sign(hub, body(jid, p))["id"]
    # a second sign on the other Mac, then one withdraw that SAW both: both go
    ts = {"kind": "sign", "job_id": jid, "saw_json": "[]", "who_json": json.dumps(["Bora Kaya"]), "via": "page", "host": "MacBook", "ts": db.now(), "ts_utc": "2099-01-01T00:00:00.000Z"}
    b = clearance._insert(ts)
    with pytest.raises(KeyError):
        clearance.withdraw(hub, {"job_id": jid, "who": "Ayse Yilmaz", "reason": "not mine", "clearance_ids": [99999]})
    with pytest.raises(ValueError):
        clearance.withdraw(hub, {"job_id": jid, "who": "Ayse Yilmaz", "reason": "x"})
    r = clearance.withdraw(hub, {"job_id": jid, "who": "Ayse Yilmaz", "reason": "Second card was not offloaded", "clearance_ids": [a]})
    assert sorted(r["withdrew"]) == sorted([a, b]) and clearance.panel(hub, jid)["status"] == "withdrawn"                # one row withdraws every active sign
    assert db.q("SELECT 1 FROM alert WHERE kind='clearance_withdrawn' AND active=1")
    with pytest.raises(clearance.Conflict):
        clearance.withdraw(hub, {"job_id": jid, "who": "Ayse Yilmaz", "reason": "again"})                              # already withdrawn
    p = clearance.panel(hub, jid)
    c = clearance.sign(hub, body(jid, p))["id"]                                                                          # re-sign works; its saw_json lists the withdraw
    assert json.loads(db.one("SELECT saw_json FROM card_clearance WHERE id=?", (c,))["saw_json"]) == [r["id"]]
    assert clearance.panel(hub, jid)["status"] == "cleared"


def test_disputed_when_a_withdraw_and_a_sign_never_saw_each_other_and_is_not_cleared(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    base = {"job_id": jid, "who_json": json.dumps(["X Y"]), "via": "page", "host": "H", "ts": db.now(), "ts_utc": "2099-01-01T00:00:00.000Z"}
    s1 = clearance._insert({**base, "kind": "sign", "saw_json": "[]"})
    w = clearance._insert({**base, "kind": "withdraw", "withdraws_json": json.dumps([s1]), "note": "wrong card"})
    assert clearance.status_of(jid)["status"] == "withdrawn"
    s2 = clearance._insert({**base, "kind": "sign", "saw_json": "[]"})                 # signed on the other Mac without seeing the withdraw
    st = clearance.status_of(jid)
    assert st["status"] == "disputed" and "disagree" in st["reason"] and clearance.tile(jid)["text"] == "Two people disagree. Check on set."
    assert clearance.panel(hub, jid)["status"] == "disputed"
    r = clearance.withdraw(hub, {"job_id": jid, "who": "Ayse Yilmaz", "reason": "start again", "all": True})            # resolves the whole set
    assert clearance.status_of(jid)["status"] == "withdrawn" and s2 in r["withdrew"]
    # a withdraw row of ANOTHER job never counts for this one
    other = seed(lite, [{"rel": "X/Y.MP4", "size": 1, "tech": tech()}], pname="2026-11-OTHER")
    clearance._insert({**base, "job_id": other, "kind": "withdraw", "withdraws_json": json.dumps([s2]), "note": "x"})
    assert clearance.status_of(jid)["status"] == "withdrawn"                           # unchanged
    s3 = clearance._insert({**base, "kind": "sign", "saw_json": json.dumps([w, r["id"]])})
    assert clearance.status_of(jid)["status"] in ("cleared", "invalid")                 # saw every withdraw: not disputed


def test_a_cleared_job_that_stops_being_valid_is_invalid_and_valid_again_without_a_new_sign(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    wait_check(jid, hub)
    clearance.sign(hub, body(jid, clearance.panel(hub, jid)))
    assert clearance.status_of(jid)["status"] == "cleared"
    db.run("UPDATE job_dest SET reason='re-verify found a problem: C0001.MP4 differs' WHERE job_id=? AND role='B'", (jid,))
    st = clearance.status_of(jid)
    assert st["status"] == "invalid" and st["reason"] == "a copy failed its re-check"
    clearance.after_settle(jid); clearance.after_settle(jid)
    assert len(db.q("SELECT 1 FROM alert WHERE kind='clearance_invalid' AND active=1")) == 1                           # raised once
    assert clearance.tile(jid)["text"] == "Clearance no longer valid: a copy failed its re-check. Do not format."
    assert "No longer valid" in safetyreport.cleared_text(jid)[0]
    db.run("UPDATE job_dest SET reason=NULL WHERE job_id=?", (jid,))
    assert clearance.status_of(jid)["status"] == "cleared"
    clearance.after_settle(jid)
    assert not db.q("SELECT 1 FROM alert WHERE kind='clearance_invalid' AND active=1")
    # clips that fail the decode check after the sign
    db.update_meta(jid, "CLIPS/C0001.MP4", lambda cur: cur.update(decode={"v": 1, "state": "failed", "first": {"state": "failed", "msg": "x"}}))
    clipmeta.store_counts(jid)
    st = clearance.status_of(jid)
    assert st["status"] == "invalid" and st["reason"] == "1 clip failed the decode check since"


def test_legacy_rows_are_not_a_checked_clearance_and_migration_is_idempotent(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    for who in ("Ayse", "Bora"):
        db.run("INSERT INTO format_clear(ts,job_id,card_label,who,note) VALUES(?,?,?,?,?)", (db.now(), jid, "A001", who, "old"))
    assert clearance.migrate_legacy() == 1 and clearance.migrate_legacy() == 0
    st = clearance.status_of(jid)
    assert st["status"] == "legacy" and json.loads(st["eff"]["newest"]["who_json"]) == ["Ayse", "Bora"]
    assert clearance.tile(jid)["text"] == "Recorded before the clearance checks existed · Ayse, Bora"
    assert safetyreport.cleared_text(jid)[0] == "Before checks"
    assert clearance.closing(db.one("SELECT day_id d FROM job WHERE id=?", (jid,))["d"])["not_cleared"][0]["status"] == "legacy"      # counts as not cleared


def test_append_only_and_peer_apply_never_rewrites(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    r = clearance._insert({"kind": "sign", "job_id": jid, "saw_json": "[]", "who_json": '["A B"]', "via": "page", "ts": db.now(), "ts_utc": "t"})
    for sql in ("UPDATE card_clearance SET note='x'", "DELETE FROM card_clearance"):
        with pytest.raises(Exception):
            db.run(sql)
    from dit import dual
    row = db.one("SELECT * FROM card_clearance WHERE id=?", (r,))
    with dual.applying():
        dual._insert_ignore(db.conn(), "card_clearance", {**row, "who_json": '["Mallory"]', "note": "rewritten"}, list(row))
    assert db.one("SELECT who_json, note FROM card_clearance WHERE id=?", (r,)) == {"who_json": '["A B"]', "note": None}


def test_door_cannot_sign_can_read_withdraw_and_explain(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    wait_check(jid, hub)
    p = clearance.panel(hub, jid)
    clearance.sign(hub, body(jid, p))
    n = db.one("SELECT COUNT(*) n FROM card_clearance")["n"]
    with pytest.raises(door.Denied) as e:
        door._do(hub, "card.clearance", {"job_id": jid, "signed_by": ["Dit Agent"]}, "dit")
    assert e.value.code == 409 and db.one("SELECT COUNT(*) n FROM card_clearance")["n"] == n and not db.q("SELECT 1 FROM format_clear")
    assert door.read(hub, "clearance", {"job": jid})["status"] == "cleared" and door.read(hub, "decode", {"job": jid})["counts"]["total"] == 2
    res, _ = door._do(hub, "clearance.withdraw", {"job_id": jid, "who": "Dit Agent", "reason": "asked by the DIT"}, "dit")
    assert db.one("SELECT via FROM card_clearance WHERE kind='withdraw'")["via"] == "door:dit" and "entered by the dit agent" in clearance._history(jid)[-1]["entered_by"]
    assert door.WRITE_VERBS["card.clearance"] == 1
    for never in ("volume.format", "file.delete", "card.format"):
        with pytest.raises(door.Denied):
            door.act(hub, "dit", "full", never, {})


def test_tile_and_replug_sentences(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    assert clearance.tile(jid)["text"] == "Not cleared to format in the camera"
    assert clearance.replug(jid, {})["text"] == "Verified, not cleared to format in the camera yet."
    wait_check(jid, hub)
    clearance.sign(hub, body(jid, clearance.panel(hub, jid)))
    v = {"volume_uuid": "U1", "recheck": {"state": "clean", "uuid_match": "equal", "n_new": 0, "n_changed": 0, "missing_on_card": 0}}
    assert clearance.replug(jid, v)["text"].startswith("Cleared to format in the camera on") and clearance.replug(jid, v)["level"] == "ok"
    assert "cannot be proven. Not cleared." in clearance.replug(jid, {"volume_uuid": None, "recheck": {"state": "clean", "uuid_match": "unknown"}})["text"]          # name-only match is never enough
    assert clearance.replug(jid, {"volume_uuid": "OTHER", "recheck": {"state": "clean", "uuid_match": "different"}}) is None
    t = clearance.replug(jid, {"recheck": {"state": "new_files", "uuid_match": "equal", "n_new": 12}})["text"]
    assert "12 files that were not in that offload. Do not format it." in t
    assert "differ from the offload (other size or time). Do not format it." in clearance.replug(jid, {"recheck": {"state": "changed_files", "uuid_match": "equal", "n_changed": 3}})["text"]
    assert "formatted or emptied" in clearance.replug(jid, {"volume_uuid": "U1", "recheck": {"state": "clean", "uuid_match": "equal", "missing_on_card": 2}})["text"]


def test_plug_check_lists_once_and_state_does_not_relist(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    calls = []
    real = engine.card_changes
    monkeypatch.setattr(engine, "card_changes", lambda *a, **k: calls.append(1) or real(*a, **k))
    v = hub.vols[card]
    clearance.plug_check(hub, v, jid)
    assert v["recheck"]["state"] == "clean" and v["recheck"]["uuid_match"] == "equal"
    from dit import api
    for _ in range(10):
        api.job_card(hub, db.one("SELECT * FROM job WHERE id=?", (jid,)))
    assert len(calls) == 1                                                              # ten polls, one listing


def test_closing_lists_and_day_close_counts(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    day = db.one("SELECT day_id d FROM job WHERE id=?", (jid,))["d"]
    c = clearance.closing(day)
    assert c["verified"] == 1 and c["cleared"] == 0 and c["not_cleared"][0]["status"] == "none"
    wait_check(jid, hub)
    clearance.sign(hub, body(jid, clearance.panel(hub, jid)))
    c = clearance.closing(day)
    assert c["cleared"] == 1 and c["not_cleared"] == []


def test_card_report_rows_and_csv_guard(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch, decode="failed")
    wait_check(jid, hub)
    p = clearance.panel(hub, jid)
    clearance.sign(hub, body(jid, p, note='=HYPERLINK("http://x","y")'))
    kv = dict(safetyreport.kv_rows(jid))
    assert kv["Decode check"].startswith("Decode check: 0 of 2 clips OK, 2 failed") and kv["Cleared to format in the camera"].startswith("Yes: Ayse Yilmaz")
    sec = safetyreport.section(jid)
    assert sec["h"] == "Card safety" and sec["table"]["rows"][0][3] == "first frame: Invalid data found"
    assert safetyreport.guard_cell('=HYPERLINK("x")') == "'=HYPERLINK(\"x\")" and safetyreport.guard_cell("@x") == "'@x" and safetyreport.guard_cell("plain") == "plain"
    csv_text = safetyreport.card_safety_csv(db.one("SELECT day_id d FROM job WHERE id=?", (jid,))["d"]).decode()
    assert csv_text.splitlines()[0].startswith('"job","camera","card","cleared_by"') and "Yes" in csv_text
    from dit import reports
    doc = reports.card_doc(jid)
    assert any(s["h"] == "Card safety" for s in doc["sections"]) and any("did not decode" in f for f in doc["flags"])
    rep = next(s for s in doc["sections"] if s["h"] == "Report Summary")
    assert {"Decode check", "Clip and reel gaps", "Cleared to format in the camera"} <= {k for k, _ in rep["kv"]}
    day_doc = reports.day_doc(db.one("SELECT day_id d FROM job WHERE id=?", (jid,))["d"])
    assert "Cleared" in next(s for s in day_doc["sections"] if s["h"] == "Cards")["table"]["cols"]
    assert any("Cleared to format in the camera" in str(s) for s in day_doc["sections"])


# ---------------------------------------------------------------- routes (a real listener, a fake hub, no images)
def req(port, method, path, body=None, headers=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(r, timeout=10) as x:
            return x.status, json.loads(x.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture
def srv(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    hub.live = True
    server.HUB = hub
    a = server.serve("127.0.0.1", 0, server.Handler)
    b = server.serve("127.0.0.1", 0, server.RO)
    yield jid, hub, a.server_address[1], b.server_address[1]
    a.shutdown(); b.shutdown()


POSTS = lambda jid: [("/api/clearance/sign", {"job_id": jid, "signed_by": ["Ayse Yilmaz"]}), ("/api/clearance/withdraw", {"job_id": jid, "who": "Ayse Yilmaz", "reason": "test"}),
                     ("/api/clearance/%d/recheck-card" % jid, {}), ("/api/job/%d/decode/recheck" % jid, {}), ("/api/gaps/explain", {"project_id": 1, "keys": ["x"], "who": "Ayse Yilmaz", "note": "abc"}),
                     ("/api/gaps/reopen", {"id": 1, "who": "Ayse Yilmaz", "note": "abc"})]


def test_every_post_needs_the_page_token_and_is_refused_on_the_read_only_address(srv, monkeypatch):
    jid, hub, pa, pb = srv
    monkeypatch.setattr(server, "PAGE_TOKEN", "tok123")
    ck = {"Cookie": "dit_page_%d=tok123" % pa}
    for path, b in POSTS(jid):
        assert req(pa, "POST", path, b)[0] == 403, path                                  # no cookie
        assert req(pa, "POST", path, b, ck)[0] != 403, path                              # with the cookie it reaches the code
    db.set_setting("remote_actions", True)                                               # even with remote actions ON the tailnet address is refused: a signature is given in this Mac's own window
    for path, b in POSTS(jid):
        assert req(pb, "POST", path, b)[0] == 403, path


def test_routes_end_to_end_and_status_codes(srv):
    jid, hub, pa, pb = srv
    assert req(pa, "POST", "/api/clearance/sign", {"job_id": jid, "signed_by": ["Ayse Yilmaz"]})[0] == 409                      # the card check starts, try again
    wait_check(jid, hub)
    code, p = req(pa, "GET", "/api/clearance/%d" % jid)
    assert code == 200 and p["status"] == "can_sign" and req(pb, "GET", "/api/clearance/%d" % jid)[0] == 200                       # reads work on the tailnet address
    assert req(pa, "POST", "/api/clearance/sign", {"job_id": jid, "signed_by": ["A"], "basis_hash": p["basis_hash"]})[0] == 400
    assert req(pa, "POST", "/api/clearance/sign", {"job_id": jid, "signed_by": ["Ayse Yilmaz"], "basis_hash": "bad"})[0] == 409
    code, r = req(pa, "POST", "/api/clearance/sign", {"job_id": jid, "signed_by": ["Ayse Yilmaz"], "basis_hash": p["basis_hash"]})
    assert code == 200 and r["ok"]
    assert req(pa, "GET", "/api/clearances?job=%d" % jid)[1]["clearances"][0]["state"] == "cleared"
    assert req(pa, "GET", "/api/clearance/99999")[0] == 404
    assert req(pa, "GET", "/api/job/%d/decode" % jid)[1]["counts"]["total"] == 2 and req(pa, "GET", "/api/job/99999/decode")[0] == 404
    assert req(pa, "POST", "/api/job/%d/decode/recheck" % jid, {"rels": ["../../etc/passwd"]})[0] == 400
    assert req(pa, "POST", "/api/job/%d/decode/recheck" % jid, {"rels": ["/abs/x.mp4"]})[0] == 400
    assert req(pa, "POST", "/api/job/%d/decode/recheck" % jid, {"rels": ["CLIPS/not-in-job.mp4"]})[0] == 400
    day = db.one("SELECT day_id d FROM job WHERE id=?", (jid,))["d"]
    assert req(pa, "GET", "/api/day/%d/closing" % day)[1]["cleared"] == 1
    code, r = req(pa, "POST", "/api/day/close", {"id": day})
    assert code == 200 and r["cleared"] == 1 and "not_cleared" in r
    assert "1 card verified, 1 cleared to format in the camera" in db.one("SELECT text FROM alert WHERE kind='day_summary'")["text"]


def test_fenced_mac_answers_409_for_sign_withdraw_explain_reopen(srv, monkeypatch):
    jid, hub, pa, pb = srv
    monkeypatch.setattr(role, "role", lambda: "fenced")
    for path, b in (POSTS(jid)[0], POSTS(jid)[1], POSTS(jid)[4], POSTS(jid)[5]):
        assert req(pa, "POST", path, b)[0] == 409, path


def test_hostile_text_is_stored_but_escaped_in_html(srv):
    jid, hub, pa, pb = srv
    wait_check(jid, hub)
    p = req(pa, "GET", "/api/clearance/%d" % jid)[1]
    req(pa, "POST", "/api/clearance/sign", {"job_id": jid, "signed_by": ["Ayse <script>"], "note": "<img src=x onerror=1>", "basis_hash": p["basis_hash"]})
    from dit import reports
    import re as _re
    html = _re.sub(r"<script>.*?</script>", "", reports.render_html(reports.card_doc(jid)).decode(), flags=_re.S)      # the report's own hashed inline script (the Copy buttons) is the only script allowed
    assert "<script>" not in html and "<img src=x" not in html and "&lt;script&gt;" in html
