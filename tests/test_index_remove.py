""" take drives and cards off the Disks page (soft remove of INDEX rows only, Undo, audited, synced to the other Mac, refused while the
volume is busy, never an agent), plus the labels the page shows (the volume's role NOW; a 2T5-* / 4TE## name is never a 'card') and the two small backend-review fixes
(mark-card on a volume that is not attached, never_card on unclassified cards).
No disk image is attached and no real volume is read: a plain folder stands in for a drive, the server runs on a private data folder."""
import hashlib, json, os, re, threading, time, urllib.request, urllib.error
import pytest
from conftest import new_project
from dit import api, audit, choice, config, db, diskindex, dual
import server

MOUNT_ONLY = {"hw_serial": None, "capacity": 10 ** 9}


def tree_hash(root):
    h = hashlib.sha1()
    for dp, dn, fn in sorted(os.walk(root)):
        dn.sort()
        for f in sorted(fn):
            p = os.path.join(dp, f)
            st = os.stat(p)
            h.update(("%s|%d|%d\n" % (os.path.relpath(p, root), st.st_size, int(st.st_mtime))).encode())
    return h.hexdigest()


def mkdrive(tmp, name, files=3):
    d = tmp / name
    d.mkdir()
    for i in range(files):
        (d / ("clip%d.mov" % i)).write_bytes(b"x" * (1000 + i))
    return str(d)


@pytest.fixture
def ix(w, tmp_path):
    d = diskindex.DiskIndex(str(tmp_path / "idx" / "index.db"))
    return d


def see(ix, tmp_path, name, kind, uuid=None, mount=None, files=3, index=True):
    m = mount or mkdrive(tmp_path, name, files)
    key = ix.see({"name": name, "mount": m, "hw_serial": None, "volume_uuid": uuid or "U-" + name, "capacity": 10 ** 9}, kind)
    if index:
        assert ix.reindex(key, wait=True)["ok"]
    return key, m


def names(ix, **kw):
    return [d["name"] for d in ix.drives(**kw)]


# ---------------------------------------------------------------- remove / undo ------------------------------------------------------------------------
def test_remove_hides_the_drive_and_its_rows_and_touches_nothing_on_the_drive(ix, tmp_path):
    key, m = see(ix, tmp_path, "CARD-A", "card")
    key2, m2 = see(ix, tmp_path, "DRV-B", "drive")
    before = tree_hash(m)
    assert ix.search("clip1") and len(ix.drives()) == 2
    r = ix.forget([key])
    assert [x["key"] for x in r["removed"]] == [key] and r["removed"][0]["files"] == 3 and not r["refused"] and not r["missing"]
    assert names(ix) == ["DRV-B"] and names(ix, show="removed") == ["CARD-A"] and set(names(ix, show="all")) == {"CARD-A", "DRV-B"}
    assert {x["drive_key"] for x in ix.search("clip1")} == {key2}                        # searching never finds a removed drive
    assert not [h for h in ix.holders("clip1.mov", 1001) if h["drive"] == "CARD-A"]
    assert tree_hash(m) == before                                                          # nothing on the drive changed
    # soft: the file-index rows are still there, hidden, so Undo is instant
    with ix._c() as c:
        assert c.execute("SELECT COUNT(*) FROM ix_cur WHERE drive_key=?", (key,)).fetchone()[0] == 3
    ix.restore([key])
    assert set(names(ix)) == {"CARD-A", "DRV-B"} and {x["drive_key"] for x in ix.search("clip1")} == {key, key2}
    # removing twice / restoring a live one is a quiet no-op, an unknown key is reported
    assert ix.forget([key])["removed"] and not ix.forget([key])["removed"]
    assert ix.restore(["nope"])["missing"] == ["nope"] and ix.forget(["nope"])["missing"] == ["nope"]


def test_remove_is_audited_and_names_the_drive(ix, tmp_path):
    key, _ = see(ix, tmp_path, "AUD-CARD", "card")
    ix.forget([key], by="user")
    ix.restore([key])
    acts = [(x["a"], x.get("drive")) for x in audit.tail(20)]
    assert ("index_removed", "AUD-CARD") in acts and ("index_restored", "AUD-CARD") in acts
    assert audit.verify_chain()["ok"]


def test_a_removed_drive_cannot_be_reindexed_until_restored(ix, tmp_path):
    key, _ = see(ix, tmp_path, "RX", "drive")
    ix.forget([key])
    r = ix.reindex(key, wait=True)
    assert r["ok"] is False and "restore" in r["error"]
    ix.restore([key])
    assert ix.reindex(key, wait=True)["ok"]


def test_plugging_a_removed_drive_in_again_brings_it_back(ix, tmp_path):
    key, m = see(ix, tmp_path, "BACK", "card")
    ix.gone(m)
    ix.forget([key])
    assert names(ix) == []
    key2 = ix.see({"name": "BACK", "mount": m, "hw_serial": None, "volume_uuid": "U-BACK", "capacity": 10 ** 9}, "card")
    assert key2 == key and names(ix) == ["BACK"]
    assert any(x["a"] == "index_restored" and x.get("why") == "plugged in again" for x in audit.tail(10))


# ---------------------------------------------------------------- refusals -----------------------------------------------------------------------------
def test_refused_while_attached_and_indexing_or_copying_but_fine_when_not_attached(ix, tmp_path):
    key, m = see(ix, tmp_path, "BUSY", "card")
    ix.running[key] = {"files": 1}                                                          # an index walk is running
    r = ix.forget([key])
    assert not r["removed"] and "indexed" in r["refused"][0]["reason"] and names(ix) == ["BUSY"]
    del ix.running[key]
    r = ix.forget([key], busy=lambda mount: mount == m)                                      # a copy is running on the attached volume
    assert not r["removed"] and "copy" in r["refused"][0]["reason"] and names(ix) == ["BUSY"]
    ix.gone(m)                                                                               # unplugged: nothing is running on it, any busy flag is about another volume
    assert ix.forget([key], busy=lambda mount: True)["removed"] and names(ix) == []


def test_an_unfinished_swap_blocks_the_remove(ix, tmp_path):
    key, _ = see(ix, tmp_path, "SW", "drive")
    with ix._c() as c:
        c.execute("INSERT INTO ix_swap_pending(drive_key,ts) VALUES(?,?)", (key, "t")); c.commit()
    assert ix.forget([key])["refused"]


def test_a_batch_removes_what_it_can_and_names_what_it_refused(ix, tmp_path):
    k1, m1 = see(ix, tmp_path, "ONE", "card")
    k2, m2 = see(ix, tmp_path, "TWO", "card")
    r = ix.forget([k1, k2], busy=lambda mount: mount == m2)
    assert [x["key"] for x in r["removed"]] == [k1] and [x["key"] for x in r["refused"]] == [k2]


# ---------------------------------------------------------------- filters ------------------------------------------------------------------------------
def test_filters_by_kind_and_by_days_not_attached(ix, tmp_path):
    kc, mc = see(ix, tmp_path, "SDCARD", "card", index=False)
    kd, md = see(ix, tmp_path, "SSD-1", "drive", index=False)
    ko, mo = see(ix, tmp_path, "OLDCARD", "card", index=False)
    kw, mw = see(ix, tmp_path, "ZZZ-NEVER-SEEN", "card", index=False)
    ix.gone(mo); ix.gone(mw); ix.gone(md)
    long_ago = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 40 * 86400))
    with ix._c() as c:
        c.execute("UPDATE ix_drive SET last_seen=? WHERE key=?", (long_ago, ko))
        c.execute("UPDATE ix_drive SET last_seen=NULL WHERE key=?", (kw,))
        c.commit()
    assert names(ix, kind="card") == ["OLDCARD", "SDCARD", "ZZZ-NEVER-SEEN"] and names(ix, kind="backup drive") == ["SSD-1"]
    assert names(ix, away_days=30) == ["OLDCARD", "ZZZ-NEVER-SEEN"]                          # attached never counts; never seen counts as long ago; SSD-1 was seen just now
    assert names(ix, away_days=60) == ["ZZZ-NEVER-SEEN"] and names(ix, away_days=0, kind="card") == ["OLDCARD", "ZZZ-NEVER-SEEN"]
    assert {d["name"]: d["days_away"] for d in ix.drives()}["OLDCARD"] == 40 and {d["name"]: d["days_away"] for d in ix.drives()}["SDCARD"] is None
    with pytest.raises(ValueError):
        ix.drives(kind="disk")
    with pytest.raises(ValueError):
        ix.drives(show="x")


# ---------------------------------------------------------------- kind labels --------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["STUDIO-ARCHIVE-A", "STUDIO-VAULT-B", "STUDIO-SYS-04", "ARCH05", "4TEX12", "ARCH09 1"])
def test_a_2t5_or_4te_name_never_shows_card(ix, tmp_path, name):
    key, _ = see(ix, tmp_path, name, "card", index=False)                                    # stored as 'card' by last night's bug
    row = ix.drives()[0]
    assert row["kind"] == "card"                                                             # history is NOT rewritten
    assert row["kind_label"] == "unknown" and row["never_card"] is True
    choice.remember({"name": name, "volume_uuid": "U-" + name, "capacity": 10 ** 9}, "card")  # even a wrong remembered answer cannot make it a card
    assert ix.drives()[0]["kind_label"] != "card"
    choice.remember({"name": name, "volume_uuid": "U-" + name, "capacity": 10 ** 9}, "target")
    assert ix.drives()[0]["kind_label"] == "backup drive"
    choice.remember({"name": name, "volume_uuid": "U-" + name, "capacity": 10 ** 9}, "ignore")
    assert ix.drives()[0]["kind_label"] == "ignored"
    with ix._c() as c:                                                                       # read-side only: the stored kind is untouched
        assert c.execute("SELECT kind FROM ix_drive WHERE key=?", (key,)).fetchone()[0] == "card"


def test_a_remembered_backup_drive_reads_backup_drive_not_unknown(ix, tmp_path):
    row = {"name": "SPARE-DISK", "uuid": "U-SPARE", "serial": None, "capacity": 10 ** 9, "kind": "unclassified"}
    assert diskindex.kind_label(row) == "unknown"                                          # nothing remembered yet
    choice.remember({"name": "SPARE-DISK", "volume_uuid": "U-SPARE", "capacity": 10 ** 9}, "target")
    assert diskindex.kind_label(row) == "backup drive"                                     # no role passed in (a peer row): the remembered answer is still used
    assert diskindex.kind_label(row, "ignore") == "ignored"                                # an explicit role still wins


def test_the_label_is_the_current_role_not_the_role_at_index_time(ix, tmp_path):
    see(ix, tmp_path, "EAGLE", "card", index=False)
    assert ix.drives()[0]["kind_label"] == "card" and ix.drives()[0]["never_card"] is False
    v = {"name": "EAGLE", "volume_uuid": "U-EAGLE", "capacity": 10 ** 9}
    choice.remember(v, "target")
    assert ix.drives()[0]["kind_label"] == "backup drive"
    choice.remember(v, "ignore")
    assert ix.drives()[0]["kind_label"] == "ignored"
    choice.remember(v, "card")
    assert ix.drives()[0]["kind_label"] == "card"
    see(ix, tmp_path, "WEIRD", "unclassified", index=False)
    assert {d["name"]: d["kind_label"] for d in ix.drives()}["WEIRD"] == "unknown"
    see(ix, tmp_path, "PREPARED-X", "drive", index=False)
    assert {d["name"]: d["kind_label"] for d in ix.drives()}["PREPARED-X"] == "backup drive"
    assert diskindex.kind_label({"name": "STUDIO-ARCHIVE-A", "kind": "drive"}) == "backup drive"   # a prepared 2T5 drive is a backup drive
    assert diskindex.kind_label({"name": "ARCH05", "kind": "card"}) == "unknown"


# ---------------------------------------------------------------- sync to the other Mac ----------------------------------------------------------------
def test_the_remove_reaches_the_other_mac_by_its_stamps_and_so_does_the_undo(w, tmp_path, monkeypatch):
    a = diskindex.DiskIndex(str(tmp_path / "a" / "index.db"))
    b = diskindex.DiskIndex(str(tmp_path / "b" / "index.db"))
    ka, ma = see(a, tmp_path, "SYNC-CARD", "card")
    kb, mb = see(a, tmp_path, "SYNC-DRV", "drive")

    def fake_call(base, path, params=None, timeout=6, **kw):                                  # the other Mac's /api/node/diskindex, answered by index A
        assert path == "/api/node/diskindex"
        return 200, (a.serve_rows(params["drive"], params.get("after", 0), params.get("limit", 5000)) if params else {"drives": a.serve_summary()}), None
    monkeypatch.setattr(dual, "_call", fake_call)
    monkeypatch.setattr(dual, "INDEX", b)                                                    # this Mac is B: it pulls A's index
    ns = dual.NodeSync([])

    def pull_b():
        ns.sync_index("http://peer", 1, {"name": "MacBook"})
    pull_b()
    assert {d["name"] for d in b.peer_drives()} == {"SYNC-CARD", "SYNC-DRV"} and {r["drive"] for r in b.peer_search("clip1")} == {"SYNC-CARD", "SYNC-DRV"}
    a.forget([ka])
    pull_b()
    assert {d["name"] for d in b.peer_drives()} == {"SYNC-DRV"} and {r["drive"] for r in b.peer_search("clip1")} == {"SYNC-DRV"}
    assert {d["name"] for d in b.peer_drives(include_removed=True)} == {"SYNC-CARD", "SYNC-DRV"}      # hidden, nothing deleted on the receiving side either
    a.restore([ka])
    pull_b()
    assert {d["name"] for d in b.peer_drives()} == {"SYNC-CARD", "SYNC-DRV"} and {r["drive"] for r in b.peer_search("clip1")} == {"SYNC-CARD", "SYNC-DRV"}
    # an older peer that sends no stamps changes nothing; the stamps only ever move forward
    d = {"key": ka, "removed_at": None, "restored_at": None}
    assert b.peer_stamps(1, d) is False
    old = {"key": ka, "removed_at": "2000-01-01T00:00:00.000Z", "restored_at": None}
    assert b.peer_stamps(1, old) is False                                                   # an old remove cannot undo the newer restore
    # a removed drive's rows are not even served
    a.forget([ka])
    assert a.serve_rows(ka, 0, 100)["rows"] == []


# ---------------------------------------------------------------- the server ---------------------------------------------------------------------------
def req(port, method, path, body=None, headers=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None,
                               headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(r, timeout=10) as x:
            return x.status, json.loads(x.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture
def srv(w, ix):
    server.HUB = w.hub
    server.IDX = ix
    a = server.serve("127.0.0.1", 0, server.Handler)
    yield a.server_address[1]
    a.shutdown()


def test_http_remove_undo_filters_and_refusals(w, ix, srv, tmp_path):
    p = srv
    k1, m1 = see(ix, tmp_path, "HTTP-CARD", "card")
    k2, m2 = see(ix, tmp_path, "STUDIO-ARCHIVE-A", "card", index=False)
    k3, m3 = see(ix, tmp_path, "GONE-DRV", "drive", index=False)
    ix.gone(m3)
    code, j = req(p, "GET", "/api/index/drives")
    assert code == 200 and {d["name"]: d["kind_label"] for d in j["drives"]} == {"HTTP-CARD": "card", "STUDIO-ARCHIVE-A": "unknown", "GONE-DRV": "backup drive"}
    assert [d["name"] for d in req(p, "GET", "/api/index/drives?kind=backup%20drive")[1]["drives"]] == ["GONE-DRV"]
    assert req(p, "GET", "/api/index/drives?away_days=5")[1]["drives"] == []                  # unplugged just now is not "more than 5 days"
    with ix._c() as c:
        c.execute("UPDATE ix_drive SET last_seen=? WHERE key=?", (time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 10 * 86400)), k3)); c.commit()
    assert [d["name"] for d in req(p, "GET", "/api/index/drives?away_days=5")[1]["drives"]] == ["GONE-DRV"]
    assert req(p, "GET", "/api/index/drives?kind=bogus")[0] == 400 and req(p, "GET", "/api/index/drives?away_days=x")[0] == 400
    # an agent may read, never remove or restore
    for hdr in ({"X-DIT-Agent": "claude"}, {"Authorization": "Bearer abc"}):
        for path in ("/api/index/forget", "/api/index/restore"):
            code, j = req(p, "POST", path, {"drives": [k3]}, hdr)
            assert code == 400 and "keyboard" in j["error"], (path, hdr, code, j)
    assert [d["name"] for d in ix.drives()] == ["STUDIO-ARCHIVE-A", "GONE-DRV", "HTTP-CARD"]
    # bad bodies
    for body in ({}, {"drives": []}, {"drives": "k"}, {"drives": [1]}, {"drives": ["x"] * 501}):
        assert req(p, "POST", "/api/index/forget", body)[0] == 400
    # remove two (one attached and idle: fine), then Undo
    code, j = req(p, "POST", "/api/index/forget", {"drives": [k3, k2]})
    assert code == 200 and {x["name"] for x in j["removed"]} == {"GONE-DRV", "STUDIO-ARCHIVE-A"}
    assert [d["name"] for d in req(p, "GET", "/api/index/drives")[1]["drives"]] == ["HTTP-CARD"]
    assert {d["name"] for d in req(p, "GET", "/api/index/drives?show=removed")[1]["drives"]} == {"GONE-DRV", "STUDIO-ARCHIVE-A"}
    code, j = req(p, "POST", "/api/index/restore", {"drives": [k3]})
    assert code == 200 and [x["name"] for x in j["restored"]] == ["GONE-DRV"]
    assert {d["name"] for d in req(p, "GET", "/api/index/drives")[1]["drives"]} == {"HTTP-CARD", "GONE-DRV"}
    # refused while a copy runs on the attached volume: 409 with the reason; and while it is being indexed
    new_project(w)
    day = db.one("SELECT id FROM shoot_day LIMIT 1") or {"id": 1}
    db.run("INSERT INTO job(id,project_id,day_id,state,source_path,created) VALUES(999,1,?,'running',?,?)", (day["id"], m1, db.now()))
    w.hub.running[999] = {"progress": None}                                                  # the Hub thinks job 999 is copying from this card
    code, j = req(p, "POST", "/api/index/forget", {"drives": [k1]})
    assert code == 409 and "copy" in j["error"] and j["refused"][0]["key"] == k1
    w.hub.running.pop(999)
    ix.running[k1] = {"files": 0}
    code, j = req(p, "POST", "/api/index/forget", {"drives": [k1]})
    assert code == 409 and "indexed" in j["error"]
    ix.running.pop(k1)
    assert req(p, "POST", "/api/index/forget", {"drives": [k1]})[0] == 200
    assert any(x["a"] == "drive_click" and x["path"] == "/api/index/forget" for x in audit.tail(40))


def test_the_index_routes_do_not_widen_the_no_delete_guard():
    for m, rx, fn in server.ROUTES:
        if "/index/" in rx.pattern:
            assert not re.search(r"delete|remove|erase|format|wipe|clear", rx.pattern + fn.__name__, re.I), rx.pattern
    src = open(os.path.join(os.path.dirname(diskindex.__file__), "diskindex.py")).read()
    forget_src = src[src.index("def forget"):src.index("def restore")]
    assert not re.search(r"DELETE FROM|os\.remove|unlink|rmtree|os\.replace|shutil", forget_src)       # a stamp UPDATE and audit lines, nothing else


# ---------------------------------------------------------------- backend-review fixes -----------------------------------------------------------------
def test_mark_card_on_a_volume_that_is_not_attached_says_so(w, srv):
    with pytest.raises(ValueError) as e:
        w.hub.mark_card("/Volumes/NOT-THERE")
    assert "NOT-THERE" in str(e.value) and "not attached" in str(e.value)
    code, j = req(srv, "POST", "/api/volume/mark-card", {"mount": "/Volumes/NOT-THERE"})
    assert code == 400 and "not attached" in j["error"]


def test_unclassified_cards_carry_never_card(w, tmp_path):
    for nm, never in (("STUDIO-ARCHIVE-B", True), ("ARCH05", True), ("RANDOM-DISK", False), ("STUDIO-SYS-01", True)):
        m = tmp_path / nm
        m.mkdir()
        w.hub.vols[str(m)] = {"name": nm, "volume_name": nm, "mount": str(m), "kind": "unclassified", "why": "unknown drive", "volume_uuid": "U-" + nm}
    cards = {c["name"]: c for c in api.state(w.hub)["cards"] if c["type"] == "unclassified"}
    for nm, never in (("STUDIO-ARCHIVE-B", True), ("ARCH05", True), ("RANDOM-DISK", False)):
        assert cards[nm]["never_card"] is never, nm
        assert (cards[nm]["never_card_why"] is not None) == never
    m = tmp_path / "MARKED"
    m.mkdir(); (m / ".system-vault-id").write_text("x")                                        # a 2T5 marker file alone is enough
    w.hub.vols[str(m)] = {"name": "MARKED", "volume_name": "MARKED", "mount": str(m), "kind": "unclassified", "why": "x", "volume_uuid": "U-M"}
    assert {c["name"]: c for c in api.state(w.hub)["cards"]}["MARKED"]["never_card"] is True
