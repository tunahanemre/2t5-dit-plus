"""'Stored here' (spec 17 item 4): the live database on the Mac's INTERNAL disk, a batched home copy on the guarded data volume, the other Mac's
disk index pulled over the node link, the 3-state link text. Sandbox only (STUDIO-SYS-01 sandbox acts as the guarded data volume)."""
import json, os, shutil, sqlite3, tempfile, threading, time
import pytest
from helpers import SANDBOX, wait_for
from dit import config, db, homecopy
from test_dual import NodeProc, free_port, DEAD, pair, link_up, in_sync, cut      # noqa: F401  (pair is a fixture)

GUARD = "/Volumes/STUDIO-SYS-01"


def _fresh(w, name):
    db._path = None
    db._local = threading.local()
    db.init(os.path.join(w.root, name))


def test_database_moves_to_the_internal_disk_once_and_the_old_file_is_kept(w, monkeypatch):
    db.run("INSERT INTO project(name,created) VALUES('P-MOVE',?)", (db.now(),))
    db.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
    old = config.path("dit.db")
    assert os.path.exists(old)
    monkeypatch.setattr(config, "DATA_GUARD", GUARD)
    monkeypatch.setattr(config, "DB_INTERNAL", True)
    assert config.db_path() == os.path.join(config.STATE_DIR, "dit.db")
    r = homecopy.migrate_to_internal()
    assert r["moved"] and os.path.exists(config.db_path()) and not os.path.exists(old)
    assert any(f.startswith("dit.db.moved-") for f in os.listdir(config.DATA))                   # renamed, never deleted
    c = sqlite3.connect(config.db_path())
    assert c.execute("SELECT COUNT(*) FROM project WHERE name='P-MOVE'").fetchone()[0] == 1
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    c.close()
    assert homecopy.migrate_to_internal()["moved"] is False                                       # idempotent


def test_home_copy_is_batched_changed_only_and_keeps_one_previous(w):
    w.hub.stop(); w.hub.watcher.join(6); w.hub.house.join(1)
    _fresh(w, "live.db")
    home = os.path.join(w.root, "home")
    hc = homecopy.HomeCopy(home, every=0, tick=1)
    db.run("INSERT INTO project(name,created) VALUES('P1',?)", (db.now(),))
    assert hc.once() is True
    assert hc.once() is False                                                                      # nothing changed: no write
    m1 = os.stat(os.path.join(home, homecopy.NAME)).st_ino
    db.run("INSERT INTO project(name,created) VALUES('P2',?)", (db.now(),))
    assert hc.once() is True
    assert sorted(os.listdir(home)) == sorted([homecopy.NAME, homecopy.PREV, homecopy.INFO])
    c = sqlite3.connect(os.path.join(home, homecopy.NAME)); assert c.execute("SELECT COUNT(*) FROM project").fetchone()[0] == 2; c.close()
    c = sqlite3.connect(os.path.join(home, homecopy.PREV)); assert c.execute("SELECT COUNT(*) FROM project").fetchone()[0] == 1; c.close()
    info = json.load(open(os.path.join(home, homecopy.INFO)))
    import hashlib
    assert info["sha256"] == hashlib.sha256(open(os.path.join(home, homecopy.NAME), "rb").read()).hexdigest()
    assert os.stat(os.path.join(home, homecopy.NAME)).st_ino != m1
    long = homecopy.HomeCopy(home, every=600, tick=1)                                              # interval not reached: no copy even with a change
    long.last_at = time.time()
    db.run("INSERT INTO project(name,created) VALUES('P3',?)", (db.now(),))
    assert long.once() is False


def test_a_node_on_a_guarded_volume_keeps_its_database_internal_and_the_home_copy_quiet(tmp_path):
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="stored-", dir=SANDBOX)
    vols = tempfile.mkdtemp(prefix="novols-")
    port = free_port()
    n = NodeProc(root, "mini", 1, port, vols)
    try:
        n.start()                                                                                  # first boot WITHOUT a guard: database in data/
        pid = n.post("/api/project", {"name": "2026-11-MOVE-TEST", "client": "T"})[1]["id"]
        n.kill(__import__("signal").SIGTERM)
        n.extra = {"DIT_DATA_GUARD": GUARD, "DIT_HOME_COPY_EVERY": "1", "DIT_HOME_COPY_TICK": "0.5"}
        n.start()
        assert os.path.exists(os.path.join(n.statedir, "dit.db")) and not os.path.exists(os.path.join(n.data, "dit.db"))
        assert any(f.startswith("dit.db.moved-") for f in os.listdir(n.data))
        assert [p["name"] for p in n.get("/api/projects")[1]["projects"]] == ["2026-11-MOVE-TEST"]
        hdb = os.path.join(n.data, "home", homecopy.NAME)
        wait_for(lambda: os.path.exists(hdb), 20, what="first home copy")
        c = sqlite3.connect(hdb); assert c.execute("SELECT COUNT(*) FROM project").fetchone()[0] == 1; c.close()
        time.sleep(3)
        m = os.stat(hdb).st_mtime_ns
        time.sleep(4)
        quiet = os.stat(hdb).st_mtime_ns == m
        n.post("/api/project", {"name": "2026-11-MOVE-TEST2", "client": "T"})
        wait_for(lambda: os.stat(hdb).st_mtime_ns != m, 20, what="copy after a change")
        assert quiet, "the home copy was rewritten with nothing changed"
        assert n.link().get("home", {}).get("copies", 0) >= 1
    finally:
        n.kill()


def test_peer_disk_index_is_pulled_and_searchable(monkeypatch, pair):
    w = pair
    for n in (w.a, w.b):
        n.kill()
    ixa = os.path.join(w.a.data, "index", "index.db")
    from dit import diskindex
    ix = diskindex.DiskIndex(ixa)
    c = ix._c()
    c.execute("INSERT INTO ix_drive(key,name,serial,uuid,capacity,kind,last_seen,attached,mount) VALUES('K1','SHOOT-SSD-7','S1','U1',1000000,'drive','2026-11-07T10:00:00',0,NULL)")
    c.execute("INSERT INTO ix_snap(drive_key,started,finished,state,files,bytes,complete) VALUES('K1','2026-11-07T10:00:00','2026-11-07T10:01:00','ok',2,30,1)")
    for i, (pth, sz) in enumerate((("DAY01/A001C003.mov", 10), ("DAY01/A001C004.mov", 20))):
        c.execute("INSERT INTO ix_cur(drive_key,path,name,size,mtime) VALUES('K1',?,?,?,1)", (pth, pth.split("/")[-1], sz))
    c.commit(); c.close()
    w.a.extra = {"DIT_INDEX_PULL_EVERY": "1"}; w.b.extra = {"DIT_INDEX_PULL_EVERY": "1"}
    link_up(w)
    d = wait_for(lambda: w.b.get("/api/index/peer-drives")[1]["drives"], 60, what="peer drive list")
    assert d[0]["name"] == "SHOOT-SSD-7" and d[0]["files"] == 2 and d[0]["attached"] == 0
    r = wait_for(lambda: w.b.get("/api/index/peer-search?q=C004")[1]["results"], 30, what="peer search")
    assert r[0]["path"] == "DAY01/A001C004.mov" and r[0]["drive"] == "SHOOT-SSD-7"
    assert w.b.get("/api/index/peer-search?q=ZZZNOPE")[1]["results"] == []


def test_link_text_has_three_states_and_a_tone(pair):
    w = pair
    assert w.a.link()["tone"] == "bad"                                                             # nothing reachable yet
    link_up(w)
    in_sync(w)
    assert w.a.link()["tone"] == "ok" and w.a.link()["text"].startswith("Synced")
    cut(w)
    wait_for(lambda: w.a.link().get("state") == "not_syncing", 30, what="not syncing")
    assert w.a.link()["tone"] == "bad" and w.a.link()["text"].startswith("Not syncing")
