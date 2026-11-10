"""A soft-deleted project's clips and collections are not shown anywhere (Clips tab, export, rules, slate, sync, live), and the sync never asks the peer for the files of a deleted
project; a file the peer answers 404 for stops being requested hot (3 tries, then once an hour), logged once."""
import logging, os
import pytest
from helpers_lite import seed, tech
from test_dual_rules import macs
from dit import api, clipsets, db, dual, visible

CLIPS = [{"rel": "CLIPS/A001_C001.mov", "size": 10_000_000, "tech": tech(4.0), "meta": {"shooting_day": "D01"}}]


def _world(macs):
    macs.a.use(); visible.reset(); clipsets.reset_cache()
    j1 = seed(macs, CLIPS, pname="2026-11-REAL-KEEP"); p1 = macs.pid
    j2 = seed(macs, [dict(CLIPS[0], rel="CLIPS/B001_C001.mov")], pname="2026-11-ZZZ-AUTO-DELETE-X"); p2 = macs.pid          # another card: the library lists a card offloaded twice once
    db.run("UPDATE job SET card_label='B001', source_name='CARD_B001' WHERE id=?", (j2,))
    return j1, p1, j2, p2


def _report(pid, path, rev=1):
    return db.run("INSERT INTO report(level,ref,rev,fmt,path,created,project_id,rslot) VALUES(?,?,?,?,?,?,?,?)", ("card", "job%d" % pid, rev, "html", path, db.now(), pid, 0))


def test_library_and_collections_skip_a_deleted_project(macs):
    j1, p1, j2, p2 = _world(macs)
    assert {c["job_id"] for c in api.library_page(None, 100, 0)["clips"]} == {j1, j2}
    col = db.run("INSERT INTO collection(name,kind,source_json,project_id,created) VALUES(?,?,?,?,?)", ("Of the test project", "smart", '{"filter": {"card": "a001"}}', p2, db.now()))
    keep = db.run("INSERT INTO collection(name,kind,source_json,project_id,created) VALUES(?,?,?,?,?)", ("Of the real project", "smart", '{"filter": {"card": "a001"}}', p1, db.now()))
    assert {c["id"] for c in clipsets.list_collections()} >= {col, keep}
    dual.delete_project(p2); visible.reset(); clipsets.reset_cache()
    lib = api.library_page(None, 100, 0)
    assert {c["job_id"] for c in lib["clips"]} == {j1} and lib["total"] == 1
    assert api.library_page(None, 100, 0, job=j2)["clips"] == [] and len(api.library_page(None, 100, 0, job=j1)["clips"]) == 1
    ids = {c["id"] for c in clipsets.list_collections()}
    assert keep in ids and col not in ids
    dual.restore_project(p2); visible.reset(); clipsets.reset_cache()           # Undo brings it all back
    assert {c["job_id"] for c in api.library_page(None, 100, 0)["clips"]} == {j1, j2} and col in {c["id"] for c in clipsets.list_collections()}


def test_an_unsettled_job_of_a_deleted_project_stays_visible(macs):
    macs.a.use(); visible.reset()
    j = seed(macs, CLIPS, pname="2026-11-ZZZ-RUNNING", job_state="copying"); pid = macs.pid
    dual.delete_project(pid); visible.reset()
    assert [c["job_id"] for c in api.library_page(None, 100, 0)["clips"]] == [j]          # the safety rule of visible.py: a job still copying is never hidden


class _Sync(dual.NodeSync):
    def __init__(self):
        super().__init__([])
        self.asked = []
        self.answer = dual.PeerMissing("filemeta 404")

    def fetch_file(self, base, rel, sha):
        self.asked.append(rel)
        if self.answer:
            raise self.answer


def _wanted(macs, tmp_ok=False):
    j1, p1, j2, p2 = _world(macs)
    _report(p1, os.path.join(macs.a.data, "reports", "REAL", "card", "a_r1.html"))
    _report(p2, os.path.join(macs.a.data, "reports", "TEST", "card", "a_r1.html"))
    return j1, p1, j2, p2


def test_sync_files_does_not_ask_for_files_of_a_deleted_project_or_a_deleted_report(macs):
    j1, p1, j2, p2 = _wanted(macs)
    extra = _report(p1, os.path.join(macs.a.data, "reports", "REAL", "card", "gone_r1.html"), rev=2)
    db.run("UPDATE report SET deleted_at=? WHERE id=?", (dual.stamp(None), extra))          # a soft-deleted report row of a live project
    for jid in (j1, j2):
        db.run("UPDATE clip SET thumb=? WHERE job_id=?", (os.path.join(macs.a.data, "thumbs", str(jid), "0_poster.jpg"), jid))
    dual.delete_project(p2); visible.reset()
    s = _Sync(); s.answer = None
    s.sync_files("http://peer")
    asked = " ".join(s.asked)
    assert "REAL/card/a_r1.html" in asked and "thumbs/%d/" % j1 in asked
    assert "TEST" not in asked and "thumbs/%d/" % j2 not in asked and "gone_r1" not in asked


def test_a_404_file_is_marked_missing_after_three_tries_then_asked_rarely_and_logged_once(macs, caplog, monkeypatch):
    _wanted(macs)
    s = _Sync()
    clock = [1000.0]
    monkeypatch.setattr(dual.time, "time", lambda: clock[0])
    with caplog.at_level(logging.INFO, logger="dit.dual"):
        for _ in range(3):
            s.sync_files("http://peer"); clock[0] += 8
        n = len(s.asked)
        assert s.st["files_pending"] == 0 and s.files_missing >= 2 and s.files_dirty is False          # nothing is "catching up" for a file that does not exist
        for _ in range(20):                                                                                   # the next cycles, minutes apart: no new asks
            s.sync_files("http://peer"); clock[0] += 8
        assert len(s.asked) == n
        clock[0] += dual.MISS_RETRY_S + 1                                                                    # an hour later: one more try per file, still quiet
        s.sync_files("http://peer")
        assert len(s.asked) > n
        s.sync_files("http://peer")
        assert len(s.asked) > n
    warns = [r for r in caplog.records if r.levelno >= logging.WARNING and "marked missing" in r.getMessage()]
    assert len(warns) == len({w.getMessage() for w in warns}) == s.files_missing                          # one line per file, never repeated
    assert not [r for r in caplog.records if "filemeta 404" in r.getMessage() and r.levelno == logging.INFO]     # and no per-cycle flood


def test_a_file_that_arrives_is_forgotten(macs, monkeypatch):
    _wanted(macs)
    s = _Sync()
    s.sync_files("http://peer"); s.sync_files("http://peer")
    assert s._miss
    s.answer = None
    s.sync_files("http://peer")
    assert s._miss == {} or not any(m["n"] for m in s._miss.values())          # a successful fetch clears the file's 404 count (the stub writes nothing, so the file stays wanted and is asked again)
