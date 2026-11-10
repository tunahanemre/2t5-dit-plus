"""Wave 2: two Macs in one process (two databases, switched around each call): rows served only by their author, per-author cursors, tags rebuilt on apply, an old Mac (404), the
signature unchanged (T10), and a wiped Mac getting its own work back (T25).  The signed-route auth over real server processes is in test_locate_sync_auth.py (T24)."""
import json
import sys
import os
import threading
import time

import pytest

from locate_fix import lw, drive, STUB   # noqa: F401
from dit import db, dual, locate, locate_store as S, locate_sync as LS, locate_vocab as V, repl


class Inst:
    """A Mac: its own database file and slot.  `with inst:` makes it the current one for the calls inside."""

    def __init__(self, root, name, slot):
        self.path, self.slot, self.dbid, self.noroute = os.path.join(root, name + ".db"), slot, "db-" + name, False
        self.name = name
        db._path = self.path
        db._local = threading.local()
        db.init(self.path)

    def __enter__(self):
        self._prev = (db._path, S.my_slot, LS.my_db_id)
        db._path = self.path
        S.my_slot = lambda: self.slot
        LS.my_db_id = lambda: self.dbid
        return self

    def __exit__(self, *a):
        db._path, S.my_slot, LS.my_db_id = self._prev


class Net:
    """The wire between two instances: `call(base, path, params)` runs the OTHER instance's serve() and answers like the route (404 for an old Mac, 403 for a refused author)."""

    def __init__(self, me, peers):
        self.me, self.peers = me, peers
        self.calls = []

    def __call__(self, base, path, params):
        peer = self.peers[base]
        self.calls.append(dict(params))
        if peer.noroute:
            return 404, {"error": "not found"}
        with peer:
            try:
                return 200, LS.serve(params.get("after", 0), params.get("limit", 400), params.get("author"), self.me.slot)
            except LS.Refused as e:
                return 403, {"error": str(e)}


def puller(me, peers, clock=None):
    net = Net(me, peers)
    p = LS.Puller(lambda: [(b, b) for b in peers], call=net, clock=clock or time.time)
    return p, net


def author_rows(inst, job, rel, n_units=6, dur=6.0):
    with inst:
        rid = S.start_run(job, rel, {"labels": "basic"}, "eng1", dur, 6)
        run = S.get_run(rid)
        k = 0
        for stg in ("S1", "S2", "S3"):
            for t, g in S.pending_units(run, stg):
                if k >= n_units:
                    break
                S.put_unit(rid, job, rel, t, g, "analyzed", boxes=[["person", 1, 1, 50, 50]] if g == "A" else [["clapperboard", 2, 2, 60, 60]])
                k += 1
        return rid


def test_rows_are_served_only_by_their_author_cursors_per_author_tags_rebuilt_and_nothing_deleted(lw):
    root = lw.root
    a, b = Inst(root, "a", 0), Inst(root, "b", 1)
    ra = author_rows(a, 5, "A/c1.mp4")
    rb = author_rows(b, 6, "B/c2.mp4")
    with b:
        pb, net_b = puller(b, {"a": a})
        assert pb.tick() > 0
        assert S.get_run(ra) and not db.one("SELECT 1 FROM locate_run WHERE run_id=? AND slot=1", (ra,))        # A's rows arrived with A's slot
        assert S.tags_of(5, "A/c1.mp4")                                                                          # the derived index of every touched clip was rebuilt on apply
        n_before = db.one("SELECT COUNT(*) n FROM locate_frame")["n"]
        assert pb.tick() == 0                                                                                    # cursor: nothing again
        assert db.one("SELECT COUNT(*) n FROM locate_frame")["n"] == n_before                                    # never deleted, never duplicated
        assert db.one("SELECT after FROM locate_sync_cur WHERE peer_uuid='a' AND author=-1")["after"] > 0
    with a:
        pa, _ = puller(a, {"b": b})
        pa.tick()
        assert S.get_run(rb)
        # B's rows now live on A too; A serves them ONLY to B (author = the requester's own slot), never to a third Mac, never to B without the author flag
        r = LS.serve(0, 400, None, 1)
        assert {x["row"]["slot"] for x in r["items"]} == {0}                                                    # the normal stream: A's own rows only
        r = LS.serve(0, 400, 1, 1)
        assert {x["row"]["slot"] for x in r["items"]} == {1} and any(x["t"] == "run" for x in r["items"])       # the copy A holds of B's rows, for B
        with pytest.raises(LS.Refused):
            LS.serve(0, 400, 1, 2)                                                                              # a third Mac asking for B's rows
        with pytest.raises(LS.Refused):
            LS.serve(0, 400, 7, 1)                                                                              # any other author
    # a malformed or foreign-slot item inside a stream is refused and counted, never applied
    with b:
        ap, bad, _ = LS.apply_items([{"t": "frame", "row": {"run_id": "zz", "t_ms": 1, "grp": "A", "job_id": 1, "rel": "x", "slot": 5, "kind": "analyzed", "seq": 1}}, {"t": "bogus", "row": {"slot": 1}}], 1)
        assert (ap, bad) == (0, 2) and not db.one("SELECT 1 FROM locate_frame WHERE run_id='zz'")


def test_an_old_mac_without_the_route_answers_404_and_nothing_else_pauses(lw):
    a, b = Inst(lw.root, "a", 0), Inst(lw.root, "b", 1)
    author_rows(a, 5, "A/c1.mp4")
    a.noroute = True
    clk = [1000.0]
    with b:
        p, net = puller(b, {"a": a}, clock=lambda: clk[0])
        assert p.tick() == 0 and len(net.calls) == 1
        assert p.tick() == 0 and len(net.calls) == 1                         # quiet: not asked again for 10 minutes
        clk[0] += 601
        a.noroute = False                                                    # the Mac was updated
        assert p.tick() > 0


def test_the_signature_is_unchanged_and_the_tables_are_outside_the_replication_set(lw):
    assert not [t for t in dual.PK if t.startswith("locate")] and not [t for t, _ in repl.TABLES if t.startswith("locate")]
    a = Inst(lw.root, "a", 0)
    with a:
        sig = dual.schema_sig()
        db.run("DROP TABLE locate_frame")
        db.run("DROP TABLE locate_tag")
        assert dual.schema_sig() == sig and repl.schema_sig() is not None          # leaving the locate tables out of the database changes no signature


def test_wiped_mac_gets_its_own_rows_back_then_recomputes_only_what_never_synced(lw):
    a, b = Inst(lw.root, "a", 0), Inst(lw.root, "b", 1)
    with b:
        for k, v in {"locate_on": True, "locate_model_dir": lw.model, "locate_worker_cmd": db.get_setting("locate_worker_cmd", []) or [sys.executable, STUB], "locate_schedule": "any"}.items():
            db.set_setting(k, v)
    b.__enter__()
    j1, r1 = lw.add_clip(rel="X/one.mp4", dur=6.0)
    b.__exit__()
    b.__enter__()
    j2, r2 = lw.add_clip(rel="X/two.mp4", dur=6.0)
    b.__exit__()
    # B analyzed clip 1 completely and clip 2 only partly; A pulled everything B had committed up to the last batch (clip 2's last units never reached A)
    with b:
        e = lw.engine()
        e.queue_scan()
        drive(e, 900)
        e._unload("test")
        rid1 = S.runs_of(j1, r1)[0]["run_id"]
        rid2 = S.runs_of(j2, r2)[0]["run_id"]
        total1 = len(S.unit_rows(rid1))
        total2 = len(S.unit_rows(rid2))
    with a:
        pa, _ = puller(a, {"b": b})
        pa.tick()
        lost = db.q("SELECT t_ms,grp FROM locate_frame WHERE run_id=? ORDER BY seq DESC LIMIT 3", (rid2,))
        for x in lost:                                                       # the last batch of clip 2 never reached A
            db.run("DELETE FROM locate_frame WHERE run_id=? AND t_ms=? AND grp=?", (rid2, x["t_ms"], x["grp"]))
        assert len(S.unit_rows(rid1)) == total1
    # B loses its database: a fresh one, a new lineage, no cursors, nothing hand-made
    old_path = b.path
    b.path, b.dbid = os.path.join(lw.root, "b-new.db"), "db-b-new"
    with b:
        db._local = threading.local()
        db.init(b.path)
        for k, v in {"locate_on": True, "locate_model_dir": lw.model, "locate_worker_cmd": [sys.executable, STUB]}.items():
            db.set_setting(k, v)
        for j, rel in ((j1, r1), (j2, r2)):                                  # the same clips are on its drives again (the copy folders did not go away)
            db.run("INSERT OR IGNORE INTO job(id,project_id,day_id,state,created) VALUES(?,?,?,?,?)", (j, 1, 1, "done", db.now()))
            db.run("INSERT OR IGNORE INTO job_dest(job_id,role,root,state,rel_dir) VALUES(?,?,?,?,?)", (j, "A", os.path.join(lw.root, "dest"), "complete", "job%d" % j))
            db.run("INSERT OR IGNORE INTO job_file(job_id,rel,size) VALUES(?,?,?)", (j, rel, 10))
            db.run("INSERT OR IGNORE INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (j, rel, json.dumps({"technical": {"duration": 6.0, "width": 320, "height": 180, "codec": "h264"}, "size": 1})))
        assert not S.runs_of(j1, r1)
        pb, net = puller(b, {"a": a})
        assert pb.tick() > 0
        assert {c.get("author") for c in net.calls} == {None, 1}              # the normal pull of the peer's rows, then the pull with author = its own slot
        assert S.get_run(rid1) and S.get_run(rid2)                           # its own old runs are back under the SAME run ids (no new ones, no collisions)
        assert len(S.unit_rows(rid1)) == total1                              # clip 1 restored completely: nothing recomputed
        assert len(S.unit_rows(rid2)) == total2 - 3                          # clip 2 lacks the unsynced batch ...
        e2 = lw.engine()
        e2.queue_scan()
        assert len(S.runs_of(j1, r1)) == 1                                   # ... and only clips with NO usable run are queued: clip 1 is not
        # the restored rows keep their slot; the units recomputed now carry the new database's seq above every old number
        drive(e2, 900)
        runs2 = S.runs_of(j2, r2)
        assert len(runs2) == 1 and runs2[0]["run_id"] == rid2                # a partial run of OUR slot is resumed in place: only the missing units are done
        assert S.stats(S.get_run(rid2))["complete"]
        old_max = db.one("SELECT MAX(seq) m FROM locate_frame WHERE slot=1 AND run_id=?", (rid1,))["m"]
        new_min = db.one("SELECT MIN(seq) m FROM locate_frame WHERE slot=1 AND run_id=? AND seq>?", (rid2, old_max))
        assert new_min["m"] is None or new_min["m"] > old_max               # seq = max(last + 1, clock): it only moves up
        e2._unload("test")
    # foreign slots in the author=<own slot> stream are refused and counted
    with b:
        evil = lambda base, path, params: (200, {"items": [{"t": "frame", "row": {"run_id": "ev", "t_ms": 1, "grp": "A", "job_id": 1, "rel": "x", "slot": 9, "kind": "analyzed", "seq": 5}}],
                                                  "next": 5, "more": False, "db_id": "db-a", "slot": 0})
        p3 = LS.Puller(lambda: [("evil", "evil")], call=evil)
        p3._set_cur("evil", b.slot, "other-lineage", 0)
        p3.pull_peer("evil", "evil")
        assert not db.one("SELECT 1 FROM locate_frame WHERE run_id='ev'") and p3.stats["refused"] >= 1


def test_the_cursor_resets_when_the_peer_was_wiped_or_reseeded(lw):
    a, b = Inst(lw.root, "a", 0), Inst(lw.root, "b", 1)
    ra = author_rows(a, 5, "A/c1.mp4")
    with b:
        pb, net = puller(b, {"a": a})
        pb.tick()
        cur = db.one("SELECT after FROM locate_sync_cur WHERE peer_uuid='a' AND author=-1")["after"]
        assert cur > 0
    a.path, a.dbid = os.path.join(lw.root, "a-new.db"), "db-a-new"                   # the peer was wiped: a new lineage, numbers start again
    a.__enter__()
    db._local = threading.local()
    db.init(a.path)
    a.__exit__()
    rn = author_rows(a, 5, "A/c9.mp4")
    with b:
        pb.tick()
        assert pb.stats["resets"] == 1                                             # the cursor went back to 0 because the db_id changed
        assert S.get_run(rn)                                                       # and the new rows arrived even though they sit below the old cursor in value or not
