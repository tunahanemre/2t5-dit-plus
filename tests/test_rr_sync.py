"""Release-review fixes for the two-Mac sync (fix/rr-sync): away clock, peer names, parked stamps, avsync token, report collections, sound-card alert."""
import json, os, sys, threading, time
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_dual_rules import macs                    # noqa: F401  (fixture)
from dit import db, dual, clipsets, api, avsync, changetoken, power


# ------------------------------------------------------------------------------------------------ security-peer-name-unvalidated
@pytest.mark.parametrize("v,want", [
    ("Edit Suite", "Edit Suite"),
    ("The maintainer’s MacBook Pro", "The maintainer’s MacBook Pro"),
    ("Işık Mini", "Işık Mini"),
    ("Cart 🎬 One", "Cart 🎬 One"),
    (dual.enc_name("The maintainer’s Işık 🎬"), "The maintainer’s Işık 🎬"),          # the pct: form still decodes
    ("a\x00b\x1b[31mc\x7fd e", "ab[31mcde"),
    ("  padded  ", "padded"),
    ("x" * 5000, "x" * 200),
    (dual.enc_name("y" * 5000), "y" * 200),
    ("", None), ("\x00\x01", None), (None, None), (7, None), (["a"], None), ({"a": 1}, None), (True, None), (1.5, None),
])
def test_clean_name(v, want):
    assert dual.clean_name(v) == want


def _sync():
    s = dual.NodeSync(["http://127.0.0.1:9"])
    return s


def test_note_stores_only_clean_peer_names(macs):
    macs.a.use()
    s = _sync()
    base = "http://127.0.0.1:9"
    s._reached = (base, {"uuid": "u1", "slot": 1, "name": 123, "computer_name": ["x"], "display_name": "Big" + "z" * 1_000_000, "version": "1", "protocol": dual.PROTOCOL})
    s._note(None)
    e = s.pinfo[base]
    assert e["name"] is None and e["computer_name"] is None and e["display_name"] == "Big" + "z" * 197
    m = dual.mac_entry(e)
    assert isinstance(m["name"], str) and len(m["name"]) == 200 and (m["name"] or "").strip()
    assert len(db.one("SELECT v FROM node_meta WHERE k=?", ("peer_seen:" + base,))["v"]) < 2000


# ------------------------------------------------------------------------------------------------ sync-data-4
def test_away_clock_runs_when_status_answers_but_the_sync_calls_fail(macs):
    macs.a.use()
    s = _sync()
    base = "http://127.0.0.1:9"
    ps = {"uuid": "u1", "slot": 1, "name": "B", "protocol": dual.PROTOCOL}
    s._reached = (base, ps)
    s._set(state="not_syncing", code="away", reason="x")           # what _lost() sets after a failed data call
    s._note(None)
    first = s.pinfo[base]["down_since"]
    assert dual.mac_entry(s.pinfo[base])["state"] == "away"
    s.pinfo[base]["down_since"] = first - 120                      # two minutes of failing ticks
    s._note(None)
    m = dual.mac_entry(s.pinfo[base])
    assert s.pinfo[base]["down_since"] == first - 120 and m["state"] == "away" and m["away_s"] >= 120      # not reset by the next tick (the page alerts after 60 s)
    s._set(state="synced", code="ok", reason="")                   # a sync works again: the clock is gone
    s._note(None)
    assert "down_since" not in s.pinfo[base] and dual.mac_entry(s.pinfo[base])["away_s"] == 0


# ------------------------------------------------------------------------------------------------ sync-data-3
def _coll_row():
    cid = clipsets.create_smart("Mine", {"scene": "1"})["id"]
    return dict(db.one("SELECT * FROM collection WHERE id=?", (cid,)))


def test_a_delete_stamp_whose_parent_is_not_here_yet_is_parked_and_applied_later(macs):
    macs.a.use()
    row = _coll_row()
    stamped = {**row, "deleted_at": dual.stamp(), "deleted_by": 0}
    macs.b.use()
    cnt, _ = dual.apply_items([{"tbl": "collection", "row": stamped}], 2, None)         # owner is slot 0, the sender slot 2: stamps only, and the row is not here
    assert cnt["refused"] == 1 and len(cnt["retry"]) == 1
    dual._park("uuid-2", cnt["retry"])
    dual._park("uuid-2", cnt["retry"])                                                  # parking twice keeps one
    assert len(json.loads(db.one("SELECT v FROM node_meta WHERE k='park:uuid-2'")["v"])) == 1
    assert dual.retry_parked("uuid-2", 2, None) == 0                                    # parent still missing: stays parked
    assert db.one("SELECT v FROM node_meta WHERE k='park:uuid-2'")["v"]
    cnt, _ = dual.apply_items([{"tbl": "collection", "row": row}], 0, None)             # the parent arrives from its owner
    assert cnt["applied"] == 1 and db.one("SELECT deleted_at FROM collection WHERE id=?", (row["id"],))["deleted_at"] is None
    assert dual.retry_parked("uuid-2", 2, None) == 1
    assert db.one("SELECT deleted_at FROM collection WHERE id=?", (row["id"],))["deleted_at"] == stamped["deleted_at"]
    assert db.one("SELECT v FROM node_meta WHERE k='park:uuid-2'")["v"] is None          # nothing left parked


def test_permanent_refusals_are_not_parked(macs):
    macs.b.use()
    cnt, _ = dual.apply_items([{"tbl": "event", "row": {"id": (1 << 40) + 5}}], 0, None)      # a row in another Mac's id range sent by the wrong peer: permanent
    assert cnt["refused"] == 1 and not cnt.get("retry")


# ------------------------------------------------------------------------------------------------ sync-data-5
def test_the_skip_token_is_the_one_read_before_the_pass(monkeypatch):
    epoch = [1]
    runs = []
    monkeypatch.setattr(changetoken, "db_epoch", lambda: epoch[0])
    monkeypatch.setattr(power, "gate", lambda light=False, override=False: (True, ""))
    monkeypatch.setattr(avsync, "load_clips", lambda *a, **k: [])
    def sweep(**k):
        runs.append(1)
        epoch[0] += 1                                                # a peer batch commits while the pass runs
    monkeypatch.setattr(avsync, "sweep", sweep)
    from dit import multicam
    monkeypatch.setattr(multicam, "sweep", lambda **k: None)
    monkeypatch.setattr(db, "get_setting", lambda k, d=None: d)
    w = avsync.Worker(type("H", (), {"live": True, "running": None})())
    calls = [0]
    class Wake:
        def wait(self, t):
            calls[0] += 1
            if calls[0] > 3:
                w.stop_ev.set()
            return False
        def clear(self): pass
        def set(self): pass
    monkeypatch.setattr(avsync, "_wake", Wake())
    w.run()
    assert len(runs) == 3, runs                                       # every pass saw a newer commit than the one before: none is skipped


# ------------------------------------------------------------------------------------------------ sync-data-6
def _reports(n):
    for i in range(n):
        db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,rslot) VALUES('card',?,1,'html','/x/a.html','h',?,0)", ("job%d" % i, db.now()))


def test_concurrent_lists_make_one_collection_per_report(macs, monkeypatch):
    macs.a.use()
    _reports(3)
    orig = api.report_title
    monkeypatch.setattr(api, "report_title", lambda *a: (time.sleep(0.05), orig(*a))[1])
    bar = threading.Barrier(6)
    errs = []
    def go():
        try:
            bar.wait()
            clipsets.ensure_report_collections()
        except Exception as e:
            errs.append(e)
    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errs, errs
    assert db.one("SELECT COUNT(*) n FROM collection WHERE kind='report'")["n"] == 3


def test_existing_duplicates_are_hidden_with_the_delete_stamp_and_nothing_is_removed(macs):
    macs.a.use()
    _reports(1)
    for _ in range(3):
        db.run("INSERT INTO collection(name,kind,source_json,ckey,created) VALUES('R','report','{}','report:card:job0:0',?)", (db.now(),))
    ids = [r["id"] for r in db.q("SELECT id FROM collection ORDER BY id")]
    assert clipsets.ensure_report_collections() == 0
    rows = {r["id"]: r for r in db.q("SELECT id,deleted_at FROM collection")}
    assert len(rows) == 3 and rows[ids[0]]["deleted_at"] is None and rows[ids[1]]["deleted_at"] and rows[ids[2]]["deleted_at"]
    stamps = {i: rows[i]["deleted_at"] for i in ids}
    assert clipsets.ensure_report_collections() == 0                                      # idempotent
    assert {r["id"]: r["deleted_at"] for r in db.q("SELECT id,deleted_at FROM collection")} == stamps
    # the other Mac's report collection (other slot in its ckey) is never touched
    db.run("INSERT INTO collection(name,kind,source_json,ckey,created) VALUES('R','report','{}','report:card:jobZ:1',?)", (db.now(),))
    db.run("INSERT INTO collection(name,kind,source_json,ckey,created) VALUES('R','report','{}','report:card:jobZ:1',?)", (db.now(),))
    clipsets.ensure_report_collections()
    assert db.one("SELECT COUNT(*) n FROM collection WHERE ckey='report:card:jobZ:1' AND deleted_at IS NULL")["n"] == 2


# ------------------------------------------------------------------------------------------------ sync-data-7
from helpers_lite import lite                                                           # noqa: E402,F401
from test_sync_followups import sound_on, mos_picture, finished_ago, active             # noqa: E402
from dit import syncstatus                                                              # noqa: E402


def test_alert_not_resolved_when_another_card_of_the_day_finishes_late(lite):
    sound_on(lite, "SNDD2", "2026-11-08")
    vj, _ = mos_picture(lite, "ARRI1", "2026-11-07")
    avsync.sweep()
    finished_ago(vj, 3600)
    assert syncstatus.raise_sound_card_alerts(force=True) == {"raised": 1, "resolved": 0}
    vj2, _ = mos_picture(lite, "ARRI2", "2026-11-07")
    avsync.sweep()
    finished_ago(vj2, 60)                                                               # a second picture card of the same day finished 1 minute ago
    assert syncstatus.raise_sound_card_alerts(force=True) == {"raised": 0, "resolved": 0}
    assert len(active("sync_sound_card")) == 1
    finished_ago(vj2, 3600)
    assert syncstatus.raise_sound_card_alerts(force=True) == {"raised": 0, "resolved": 0}      # still one alert, no re-raise
