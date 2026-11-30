"""Dual-active rules, in-process, on private databases (no server, no network): ids, authored-only log, last-write-wins, quarantine, delete
stamps, idempotence, no-echo, same-name merge, migration. The two-process end-to-end tests are in test_dual.py."""
import json, os, re, shutil, sqlite3, sys, tempfile, threading
import pytest
from helpers import SANDBOX
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dit import config, db, node, dual, audit

NEW_ROW = dict(status="open", daily_gb=200, notes=None, deleted_at=None, restored_at=None, deleted_by=None)


class Mac:
    """One private database + node identity; `use()` makes it the process-wide current one."""
    def __init__(self, root, slot, recovering=False):
        self.root, self.slot = root, slot
        self.data, self.state = os.path.join(root, "data%d" % slot), os.path.join(root, "state%d" % slot)
        os.makedirs(self.data); os.makedirs(self.state)
        self.recovering = recovering
        self.ready = False

    def use(self):
        config.DATA, config.STATE_DIR = self.data, self.state
        node.reset_cache()
        db._path = None
        db._local = threading.local()
        if not self.ready:
            os.makedirs(os.path.join(self.data, "logs"), exist_ok=True)
            os.makedirs(os.path.join(self.data, "reports"), exist_ok=True)
            node.seed(self.slot, name="mac%d" % self.slot, peer="http://127.0.0.1:9", recovering=self.recovering)
            db.init(os.path.join(self.data, "dit.db"))
            dual.migrate()
            self.ready = True
        else:
            db.init(os.path.join(self.data, "dit.db"))
        return self


@pytest.fixture
def macs():
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="rules-", dir=SANDBOX)
    saved = (config.DATA, config.STATE_DIR)
    m = type("M", (), {})()
    m.root = root
    m.a, m.b = Mac(root, 0), Mac(root, 1)
    yield m
    config.DATA, config.STATE_DIR = saved
    node.reset_cache(); db._path = None; db._local = threading.local()
    shutil.rmtree(root, ignore_errors=True)


def proj(name, **k):
    return db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", (name, k.get("client", ""), db.now()))


def serve_all(cls=None):
    """Everything this Mac would serve to its peer, as the peer receives it."""
    items = []
    for c in (0, 1, 2) if cls is None else (cls,):
        j = dual.changes(c, 0, 5000)
        items += j["items"]
    return items


def test_ids_come_from_this_macs_range_and_a_foreign_id_is_refused_at_runtime(macs):
    macs.b.use()                                      # slot 1; a fresh node starts in the recovery sub-range? only when recovering=True
    pid = proj("2026-11-X")
    assert pid >> 40 == 1 and pid == (1 << 40)
    with pytest.raises(sqlite3.IntegrityError):
        db.run("INSERT INTO project(id,name,created) VALUES(?,?,?)", (7, "2026-11-Y", db.now()))      # slot 0's range
    with pytest.raises(sqlite3.IntegrityError):
        db.conn().execute("INSERT INTO project(name,created) VALUES('Z',?)", (db.now(),))              # a path that bypasses the allocator
    # self-healing: the next id is MAX(id)+1 inside the range, whatever happened before
    db.run("INSERT INTO project(id,name,created) VALUES(?,?,?)", ((1 << 40) + 500, "2026-11-BIG", db.now()))
    assert proj("2026-11-NEXT") == (1 << 40) + 501


def test_recovery_sub_range_until_first_contact_settles_then_normal_range(macs):
    r2 = os.path.join(macs.root, "r2"); os.makedirs(r2)
    m = Mac(r2, 1, recovering=True).use()
    pid = proj("2026-11-REC")
    assert pid >= (1 << 40) + (1 << 39), pid          # an earlier install can never have used this part
    node.update(recovering=False)
    p2 = proj("2026-11-NORM")
    # since 2026-11-10 an id is NEVER reused or lowered (db._with_id: above the largest id present and the id_hwm mark), so the first normal id continues above the recovery row
    # inside the same slot range, instead of dropping back to the start of the slot
    assert (1 << 40) <= p2 < (2 << 40) and p2 > pid


def test_reseed_and_serving_only_include_rows_this_mac_authored(macs):
    macs.a.use()
    pa = proj("2026-11-A")
    macs.b.use()
    pb = proj("2026-11-B")
    # the mini also holds a COPY of the MacBook's row (applied from the peer): it must never be shipped back
    items = [i for i in (macs.a.use() and serve_all()) if i["tbl"] == "project"]
    macs.b.use()
    cnt, _ = dual.apply_items(items, 0, dual.now_utc())
    assert cnt["applied"] == 1 and {r["name"] for r in db.q("SELECT name FROM project")} == {"2026-11-A", "2026-11-B"}
    dual.reseed()
    logged = {r["pk"] for r in db.q("SELECT pk FROM node_chg WHERE tbl='project'")}
    assert logged == {str(pb)}, logged                 # C2: reseed logs only authored rows
    served = {i["pk"] for i in serve_all() if i["tbl"] == "project"}
    assert served == {str(pb)}                         # and so does changes()
    assert pa not in {int(x) for x in served}


def test_apply_is_idempotent_and_does_not_echo(macs):
    macs.a.use()
    pid = proj("2026-11-ONE")
    db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-07"))
    items = serve_all()
    macs.b.use()
    log0 = db.one("SELECT COUNT(*) n FROM node_chg")["n"]
    dual.apply_items(items, 0, dual.now_utc())
    snap = [db.q("SELECT * FROM %s ORDER BY 1" % t) for t in ("project", "shoot_day")]
    dual.apply_items(items, 0, dual.now_utc())
    dual.apply_items(items, 0, dual.now_utc())
    assert snap == [db.q("SELECT * FROM %s ORDER BY 1" % t) for t in ("project", "shoot_day")]
    assert db.one("SELECT COUNT(*) n FROM node_chg")["n"] == log0           # applying never writes the change log (no echo)


def test_last_write_wins_keeps_the_loser_in_history_and_ties_break_by_slot(macs):
    macs.a.use()
    pid = proj("2026-11-LWW", client="old")
    items = [i for i in serve_all() if i["tbl"] == "project"]
    macs.b.use()
    dual.apply_items(items, 0, dual.now_utc())
    db.run("UPDATE project SET client='mini edit' WHERE id=?", (pid,))             # local edit on the mini: newer, wslot 1
    mine = db.one("SELECT updated_at,wslot,client FROM project WHERE id=?", (pid,))
    assert mine["wslot"] == 1 and mine["client"] == "mini edit"
    older = dict(items[0]["row"]); older["client"] = "late arrival of an OLDER edit"
    cnt, _ = dual.apply_items([{"tbl": "project", "row": older}], 0, dual.now_utc())
    assert cnt["older"] == 1 and db.one("SELECT client FROM project WHERE id=?", (pid,))["client"] == "mini edit"
    newer = dict(older); newer["client"] = "macbook newest"; newer["updated_at"] = dual.stamp(mine["updated_at"]); newer["wslot"] = 0
    dual.apply_items([{"tbl": "project", "row": newer}], 0, dual.now_utc())
    assert db.one("SELECT client FROM project WHERE id=?", (pid,))["client"] == "macbook newest"
    hist = [json.loads(h["row"])["client"] for h in db.q("SELECT row FROM row_hist WHERE tbl='project'")]
    assert "mini edit" in hist and "old" in hist                                       # earlier values stay in history
    tie = dict(newer); tie["client"] = "tie from slot 1"; tie["wslot"] = 1
    dual.apply_items([{"tbl": "project", "row": tie}], 1, dual.now_utc())
    assert db.one("SELECT client FROM project WHERE id=?", (pid,))["client"] == "tie from slot 1"   # same stamp: higher slot wins on both Macs


def test_edit_right_after_seeing_a_newer_stamp_is_still_newer_even_if_the_clock_is_behind(macs):
    macs.b.use()
    pid = proj("2026-11-CLK")
    future = dual._fmt_ms(dual._to_ms(dual.now_utc()) + 120_000)                      # the peer's edit is stamped 2 min ahead of this clock
    row = dict(db.one("SELECT * FROM project WHERE id=?", (pid,))); row.update(client="from peer", updated_at=future, wslot=0)
    dual.apply_items([{"tbl": "project", "row": row}], 0, dual.now_utc())
    db.run("UPDATE project SET client='my edit right after' WHERE id=?", (pid,))
    r = db.one("SELECT updated_at,client FROM project WHERE id=?", (pid,))
    assert r["updated_at"] > future and r["client"] == "my edit right after"        # per-row bump: no hybrid clock needed


def test_a_row_stamped_in_the_peers_future_is_quarantined_then_applied_when_its_time_comes(macs):
    macs.b.use()
    peer_now = dual.now_utc()
    far = dual._fmt_ms(dual._to_ms(peer_now) + 3_600_000)
    row = dict(id=7, name="2026-11-FUTURE", client="", descr=None, created="x", updated_at=far, wslot=0, **NEW_ROW)
    cnt, _ = dual.apply_items([{"tbl": "project", "row": row}], 0, peer_now)
    assert cnt["quarantined"] == 1 and db.one("SELECT COUNT(*) n FROM project WHERE id=7")["n"] == 0     # held, not dropped
    assert db.one("SELECT COUNT(*) n FROM quarantine")["n"] == 1
    assert dual.release_quarantine(peer_now) == 0
    later = dual._fmt_ms(dual._to_ms(far) + 1000)
    assert dual.release_quarantine(later) == 1 and db.one("SELECT COUNT(*) n FROM project WHERE id=7")["n"] == 1
    assert db.one("SELECT COUNT(*) n FROM quarantine")["n"] == 0


def test_delete_stamps_delete_wins_old_restore_ignored_new_restore_wins(macs):
    macs.a.use()
    pid = proj("2026-11-DEL")
    base = [i for i in serve_all() if i["tbl"] == "project"]
    macs.b.use()
    dual.apply_items(base, 0, dual.now_utc())
    dual.delete_project(pid)                                                              # offline delete on the mini
    d = db.one("SELECT * FROM project WHERE id=?", (pid,))
    assert dual.is_deleted(d) and d["deleted_by"] == 1
    shipped = [i for i in serve_all() if i["tbl"] == "project" and i["row"]["id"] == pid]
    assert shipped, "a delete made here is authored here and must reach the other Mac"
    macs.a.use()
    db.run("UPDATE project SET client='edited later on the MacBook' WHERE id=?", (pid,))   # a LATER edit must not revive it
    dual.apply_items(shipped, 1, dual.now_utc())
    d = db.one("SELECT * FROM project WHERE id=?", (pid,))
    assert dual.is_deleted(d), "delete wins over the other Mac's copy"
    assert d["client"] == "edited later on the MacBook" or d["client"] == ""
    assert pid not in {p["id"] for p in db.q("SELECT id FROM project WHERE %s" % dual.LIVE)}
    old_restore = dict(d); old_restore["restored_at"] = "2000-01-01T00:00:00.000Z"
    dual.apply_items([{"tbl": "project", "row": old_restore}], 1, dual.now_utc())
    assert dual.is_deleted(db.one("SELECT * FROM project WHERE id=?", (pid,))), "a restore older than the delete is ignored"
    dual.restore_project(pid)
    assert not dual.is_deleted(db.one("SELECT * FROM project WHERE id=?", (pid,)))


def test_same_name_project_and_same_date_day_merge_to_one_canonical_row(macs):
    macs.a.use()
    pa = proj("2026-11-SAME")
    da = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pa, 1, "2026-11-07"))
    ja = db.run("INSERT INTO job(project_id,day_id,state,created) VALUES(?,?,?,?)", (pa, da, "done", db.now()))
    items_a = serve_all()
    macs.b.use()
    pb = proj("2026-11-same")                                                              # same name, created offline on the other Mac
    db_ = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pb, 1, "2026-11-07"))
    jb = db.run("INSERT INTO job(project_id,day_id,state,created) VALUES(?,?,?,?)", (pb, db_, "done", db.now()))
    dual.apply_items(items_a, 0, dual.now_utc())
    live = db.q("SELECT id FROM project WHERE %s AND id NOT IN (SELECT alias_id FROM alias WHERE tbl='project')" % dual.LIVE)
    assert [p["id"] for p in live] == [pa]                                                 # lowest id is canonical
    assert db.one("SELECT project_id,day_id FROM job WHERE id=?", (jb,)) == {"project_id": pa, "day_id": da}
    days = db.q("SELECT id,n FROM shoot_day WHERE id NOT IN (SELECT alias_id FROM alias WHERE tbl='shoot_day')")
    assert days == [{"id": da, "n": 1}]                                                    # one day, number derived from the date


def test_migration_drops_natural_key_uniques_widens_drive_role_and_takes_a_vacuum_backup(macs):
    root = macs.root
    data, state = os.path.join(root, "m-data"), os.path.join(root, "m-state")
    os.makedirs(data); os.makedirs(state)
    config.DATA, config.STATE_DIR = data, state
    node.reset_cache(); db._path = None; db._local = threading.local()
    db.init(os.path.join(data, "dit.db"))                                                  # a LEGACY (primary-mode) database: UNIQUEs present
    db.run("INSERT INTO project(name,created) VALUES('2026-11-L',?)", (db.now(),))
    with pytest.raises(sqlite3.IntegrityError):
        db.run("INSERT INTO project(name,created) VALUES('2026-11-L',?)", (db.now(),))
    node.seed(0, name="legacy", recovering=False)
    done = dual.migrate(backup_dir=os.path.join(data, "backups"))
    assert set(done["rebuilt"]) >= {"project", "shoot_day", "camera", "report"}
    assert done["backup"] and os.path.isfile(done["backup"])                                # VACUUM INTO, never a raw WAL copy
    bk = sqlite3.connect(done["backup"]); assert bk.execute("SELECT COUNT(*) FROM project").fetchone()[0] == 1; bk.close()
    db.run("INSERT INTO project(name,created) VALUES('2026-11-L',?)", (db.now(),))        # now allowed
    assert db.one("SELECT updated_at,wslot FROM project WHERE id=1") == {"updated_at": "0", "wslot": 0}   # legacy row: any real edit wins
    pid = db.one("SELECT id FROM project LIMIT 1")["id"]
    db.run("INSERT INTO drive(name,first_seen) VALUES('D',?)", (db.now(),))
    did = db.one("SELECT id FROM drive")["id"]
    db.run("INSERT INTO drive_assign(drive_id,project_id,role,created) VALUES(?,?,?,?)", (did, pid, "D", db.now()))
    assert dual.migrate()["rebuilt"] == []                                                  # idempotent


def test_report_delete_moves_the_file_to_deleted_and_restore_moves_it_back_nothing_is_unlinked(macs):
    macs.a.use()
    p = os.path.join(config.DATA, "reports", "P", "card"); os.makedirs(p)
    f = os.path.join(p, "job1_r1.html"); open(f, "w").write("x")
    rid = db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id,rslot) VALUES('card','job1',1,'html',?,?,?,1,0)", (f, "00", db.now()))
    dual.delete_report(rid)
    assert not os.path.exists(f)
    trashed = [os.path.join(r, x) for r, _, fs in os.walk(os.path.join(config.DATA, "reports", "_deleted")) for x in fs]
    assert len(trashed) == 1 and open(trashed[0]).read() == "x"
    assert dual.is_deleted(db.one("SELECT * FROM report WHERE id=?", (rid,)))
    dual.restore_report(rid)
    assert os.path.exists(f) and not os.path.exists(trashed[0])


def test_static_no_insert_path_can_bypass_the_allocator_or_replace_rows():
    root = os.path.join(os.path.dirname(__file__), "..", "dit")
    idt = r"(project|shoot_day|camera|card|drive|job|report|alert|event)"
    bad_replace = re.compile(r"INSERT\s+OR\s+REPLACE\s+INTO\s+" + idt + r"\b|REPLACE\s+INTO\s+" + idt + r"\b", re.I)
    bad_many = re.compile(r"(executemany|db\.many)\(\s*[\"']INSERT[^\"']*INTO\s+" + idt + r"\b", re.I)
    for fn in sorted(os.listdir(root)):
        if not fn.endswith(".py") or fn in ("repl.py", "dual.py"):        # repl.py is the legacy standby applier (not used in node mode)
            continue
        src = open(os.path.join(root, fn)).read()
        assert not bad_replace.search(src), (fn, "INSERT OR REPLACE into an id table")
        assert not bad_many.search(src), (fn, "executemany into an id table skips the allocator")
    src = re.sub(r'""".*?"""', "", open(os.path.join(root, "dual.py")).read(), flags=re.S)
    src = "\n".join(l.split("  #")[0] for l in src.splitlines() if not l.strip().startswith("#"))
    assert "INSERT OR REPLACE" not in src          # the applier is upsert on the primary key only


# ---- track names and multicam rows (sync-sound pass): replicated like av_sync, same-name project merge repoints them, a re-sent row is a no-op ----
def test_track_name_and_mc_rows_replicate_merge_with_the_project_and_a_resend_is_a_noop(macs):
    from dit import names, avsync, multicam
    macs.a.use()
    pa = proj("2026-11-NAMES")
    names.set_name(pa, "angle", names.cam_ref("A cam"), 0, "Wide", who="owner", via="page")
    avsync.put("mc", (1, "A.mov"), "grouped", {"gid": "m1", "members": [], "gen": 1}, [], "", "")
    items = serve_all()
    assert {i["tbl"] for i in items} >= {"track_name", "av_sync"}
    macs.b.use()
    pb = proj("2026-11-NAMES")                                         # the same project, created on this Mac too
    names.set_name(pb, "angle", names.cam_ref("B cam"), 0, "Close", who="owner", via="page")
    dual.apply_items(items, 0, dual.now_utc())
    snap = (db.q("SELECT * FROM track_name ORDER BY id"), db.q("SELECT * FROM av_sync ORDER BY id"))
    dual.apply_items(items, 0, dual.now_utc())                         # delivered twice: nothing changes, nothing aborts (the append-only guard stands aside for the applier)
    assert (db.q("SELECT * FROM track_name ORDER BY id"), db.q("SELECT * FROM av_sync ORDER BY id")) == snap
    assert len(snap[0]) == 2 and len(snap[1]) == 1
    canon = dual.canonical_project(pb) if hasattr(dual, "canonical_project") else None
    alias = db.one("SELECT canon_id FROM alias WHERE tbl='project'")
    assert alias is not None
    both = {r["name"] for r in db.q("SELECT name FROM track_name WHERE project_id=?", (alias["canon_id"],))}
    assert both == {"Wide", "Close"}                                    # both Macs' names live on the one canonical project
    assert multicam.effective()[(1, "A.mov")]["data"]["gid"] == "m1"
    with pytest.raises(sqlite3.DatabaseError):
        db.conn().execute("UPDATE track_name SET name='x'")           # still append-only for everyone else
    # an old Mac without the new kinds: its effective results ignore them
    assert (1, "A.mov") not in avsync.effective_all()
