"""UI round 2, backend: the drive index modes (refresh / new project with a read-only archive), archive listing, search and browse filters, and the media facts, icon and
where_now on file rows. A plain folder stands in for a drive; nothing outside the test folder is touched."""
import json, os, sqlite3, time, types
import pytest
from helpers_lite import lite
import pmedia as M
from dit import config, db, diskindex, mediafacts
import server


def mk(root, files):
    for rel, (data, mt) in files.items():
        p = os.path.join(root, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(data); os.utime(p, (mt, mt))


def drive_with(tmp, name="4TEX01", ix=None):
    d = ix or diskindex.DiskIndex(os.path.join(tmp, "idx", "index.db"))
    mnt = os.path.join(tmp, "mnt-" + name); os.makedirs(mnt, exist_ok=True)
    key = d.see({"name": name, "mount": mnt, "hw_serial": "S-" + name, "volume_uuid": "U-" + name, "capacity": 10 ** 9}, "drive")
    return d, key, mnt


@pytest.fixture
def ix(tmp_path):
    config.DATA = str(tmp_path / "data")
    os.makedirs(config.DATA + "/index")
    return drive_with(str(tmp_path))


def run(d, key, **kw):
    r = d.reindex(key, wait=True, **kw)
    assert r["ok"], r
    return r


OLD = {"A/one.mov": (b"1" * 1000, 1000), "A/two.mov": (b"2" * 2000, 2000), "B/three.mov": (b"3" * 3000, 3000)}


def test_refresh_keeps_the_project_and_makes_no_archive(ix):
    d, key, mnt = ix
    mk(mnt, OLD)
    assert run(d, key, project="Zeta Film")["mode"] == "refresh"
    mk(mnt, {"A/new.mov": (b"n" * 77, 7777)})
    run(d, key)
    assert d.archives(key) == [] and d.drives()[0]["project"] == "Zeta Film" and d.drives()[0]["project_guessed"] is False
    assert [r["path"] for r in d.search("new")] == ["A/new.mov"] and d.snapshots(key)[0]["added"] == 1


def test_a_bad_mode_or_a_missing_project_is_refused_before_anything_happens(ix):
    d, key, mnt = ix
    mk(mnt, OLD)
    run(d, key)
    assert d.reindex(key, mode="wipe")["ok"] is False
    r = d.reindex(key, mode="new_project")
    assert r["ok"] is False and "which project" in r["error"]                       # nothing to prefill from: it asks
    assert d.reindex(key, mode="new_project", project="x" * 200)["ok"] is False
    assert d.archives(key) == [] and d.drives()[0]["files"] == 3 and key not in d.running


def test_new_project_archives_the_old_list_read_only_and_starts_a_fresh_one(ix):
    d, key, mnt = ix
    mk(mnt, OLD)
    run(d, key, project="Alpha")
    os.rename(mnt + "/A/two.mov", mnt + "/A/two-moved.mov")                          # (a file that is gone by the time the new project is indexed)
    os.remove(mnt + "/A/one.mov")
    mk(mnt, {"C/fresh.mov": (b"f" * 500, 5000)})
    r = run(d, key, mode="new_project", project="Alpha")
    assert r["mode"] == "new_project" and r["project"] == "Alpha"
    arch = d.archives(key)
    assert len(arch) == 1 and arch[0]["project"] == "Alpha" and arch[0]["files"] == 3 and arch[0]["bytes"] == 6000
    assert arch[0]["label"].startswith("4TEX01, as it was for Alpha, last indexed ") and arch[0]["from"] and arch[0]["to"] and arch[0]["from"] <= arch[0]["to"]
    assert {"id", "label", "project", "from", "to", "files", "bytes"} <= set(arch[0])
    # the current list is the fresh scan only, with no project yet
    cur = d.browse(key, "")
    assert [f["name"] for f in cur["files"]] == [] and [x["name"] for x in cur["folders"]] == ["A", "B", "C"]
    dr = d.drives()[0]
    assert dr["files"] == 3 and dr["archives"] == 1 and dr["project_guessed"] is True
    # the archive browses exactly as it was
    old = d.browse(key, "A", archive=arch[0]["id"])
    assert sorted(f["name"] for f in old["files"]) == ["one.mov", "two.mov"] and old["archive"]["id"] == arch[0]["id"] and "Read-only" in old["note"] and all(f["archived"] for f in old["files"])
    assert [a["id"] for a in d.browse(key, "A", archive=arch[0]["id"], include_archives=True)["archives"]] == [arch[0]["id"]] and d.browse(key, "", include_archives=True)["archives"][0]["id"] == arch[0]["id"]
    with pytest.raises(LookupError):
        d.browse(key, "", archive=999)
    st = d.snapshots(key)[0]
    assert json.loads(st["note"])["archive_id"] == arch[0]["id"] and json.loads(st["note"])["mode"] == "new_project"


def test_search_skips_archives_by_default_includes_them_on_request_and_says_what_they_are(ix):
    d, key, mnt = ix
    mk(mnt, OLD)
    run(d, key, project="Alpha")
    os.remove(mnt + "/A/one.mov")
    mk(mnt, {"B/three.mov": (b"3" * 3000, 3000)})                                    # same path, same size as in the archive
    run(d, key, mode="new_project", project="Alpha")
    aid = d.archives(key)[0]["id"]
    assert d.search("one") == [] and [r["path"] for r in d.search("three")] == ["B/three.mov"]
    hits = {(r["path"], r["archived"]): r for t in ("one", "two", "three") for r in d.search(t, include_archives=True)}
    assert ("A/one.mov", True) in hits and ("B/three.mov", True) in hits and ("B/three.mov", False) in hits
    gone = hits[("A/one.mov", True)]
    assert gone["archive_id"] == aid and gone["archive_label"].startswith("4TEX01, as it was for Alpha") and gone["note"] == "archived, no longer on the drive" and gone["where_now"]["state"] == "missing"
    still = hits[("B/three.mov", True)]
    assert "still on the drive" in still["note"] and still["where_now"]["state"] == "unchanged"
    arch_hits = [r for t in ("one", "two", "three") for r in d.search(t, archive=aid)]
    assert {r["path"] for r in arch_hits} == {"A/one.mov", "A/two.mov", "B/three.mov"} and all(r["archived"] for r in arch_hits)
    assert d.search("one", archive=aid + 5) == []


def test_an_archive_can_never_be_changed_or_deleted(ix):
    d, key, mnt = ix
    mk(mnt, OLD)
    run(d, key)
    run(d, key, mode="new_project", project="Alpha")
    c = sqlite3.connect(d.path, isolation_level=None)
    for sql in ("UPDATE ix_acur SET size=1", "DELETE FROM ix_acur", "UPDATE ix_archive SET project='x'", "DELETE FROM ix_archive"):
        with pytest.raises(sqlite3.DatabaseError) as e:
            c.execute(sql)
        assert "read-only" in str(e.value)
    assert c.execute("SELECT COUNT(*) FROM ix_acur").fetchone()[0] == 3
    # a second new project makes a second archive; the first is untouched
    mk(mnt, {"Z/z.mov": (b"z", 1)})
    run(d, key, mode="new_project", project="Beta")
    a = d.archives(key)
    assert [x["project"] for x in a] == ["Beta", "Alpha"] and a[1]["files"] == 3 and a[0]["files"] == 3


def test_an_incomplete_scan_archives_nothing_and_keeps_the_old_list(ix, tmp_path):
    d, key, mnt = ix
    mk(mnt, OLD)
    run(d, key, project="Alpha")
    bad = []
    for i in range(60):                                                              # more than 50 unreadable folders = an incomplete scan
        p = os.path.join(mnt, "locked%02d" % i); os.makedirs(p); os.chmod(p, 0)
        bad.append(p)
    try:
        run(d, key, mode="new_project", project="Alpha")
        assert d.archives(key) == [] and d.drives()[0]["files"] == 3 and d.snapshots(key)[0]["state"] == "kept old index"
    finally:
        for p in bad:
            os.chmod(p, 0o755)


def test_the_project_is_prefilled_from_what_dit_offloaded_there(lite):
    d, key, mnt = drive_with(lite.root, "SHOOT-A")
    mk(mnt, OLD)
    db.run("UPDATE job_dest SET root=? WHERE job_id=? AND role='A'", ("/Volumes/SHOOT-A", 0))
    pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-ZETA", "T", db.now()))
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,algo) VALUES(?,?,?,?,?)", (pid, 0, "done", db.now(), "xxh64"))
    db.run("INSERT INTO job_dest(job_id,role,root,state) VALUES(?,?,?,?)", (jid, "A", "/Volumes/SHOOT-A", "complete"))
    dr = d.drives()[0]
    assert dr["project"] == "2026-11-ZETA" and dr["project_guessed"] is True
    run(d, key)
    run(d, key, mode="new_project")                                                  # no project given: the prefill is used
    assert d.archives(key)[0]["project"] == "2026-11-ZETA"


# ---------------------------------------------------------------------------------------------------------------- facts, icon, where_now on rows
def test_rows_carry_icon_facts_thumb_and_where_now(lite):
    from helpers_lite import seed, tech
    clips = [{"rel": "CLIPS/A001_C001.mov", "size": 10_000_000, "tech": tech(4.0, codec="prores", w=3840, h=2160, fps=24)}]
    jid = seed(lite, clips)
    d, key, mnt = drive_with(lite.root, "SHOOT-A")
    mk(mnt, {"Footage/A001_C001.mov": (b"x" * 10, 1)})
    p = os.path.join(mnt, "Footage/A001_C001.mov")
    with open(p, "wb") as f:
        f.truncate(10_000_000)                                                       # same name and size as the offloaded clip
    mk(mnt, {"Footage/notes.txt": (b"hello", 2)})
    run(d, key)
    rows = {f["name"]: f for f in d.browse(key, "Footage")["files"]}
    clip = rows["A001_C001.mov"]
    assert clip["icon"]["kind"] == "video" and clip["icon"]["ext"] == "mov"
    assert clip["facts"]["codec"] == "prores" and clip["facts"]["resolution"] == "3840x2160" and clip["facts"]["res_label"] == "4k uhd" and clip["facts"]["duration"] == 4.0 and clip["facts"]["source"] == "offload"
    assert clip["thumb"].startswith("/api/thumb/%d/" % jid)
    assert clip["where_now"]["state"] == "copy" and clip["where_now"]["text"].startswith("On SHOOT-A") and any(l["via"] == "offload" for l in clip["where_now"]["locations"])
    txt = rows["notes.txt"]
    assert txt["icon"]["kind"] == "doc" and txt["facts"] is None and txt["thumb"] is None and txt["where_now"]["state"] == "unchanged" and txt["where_now"]["text"] == "On SHOOT-A"
    d.gone(mnt)
    assert d.search("notes")[0]["where_now"]["text"] == "On SHOOT-A, not plugged in"        # "on <drive>, not plugged in"


def test_where_now_follows_a_file_that_moved_to_another_drive(lite):
    d, k1, m1 = drive_with(lite.root, "DRV-ONE")
    d, k2, m2 = drive_with(lite.root, "DRV-TWO", ix=d)
    mk(m1, {"p/clip.mov": (b"c" * 300, 1)})
    run(d, k1, project="Alpha")
    os.remove(m1 + "/p/clip.mov")
    mk(m2, {"other/clip.mov": (b"c" * 300, 1)})
    run(d, k2)
    run(d, k1, mode="new_project", project="Alpha")
    hit = [r for r in d.search("clip", include_archives=True) if r["archived"]][0]
    assert hit["where_now"]["state"] == "moved" and "Also on DRV-TWO" in hit["where_now"]["text"] and hit["note"] == "archived, no longer on the drive"


def test_icon_classes_and_no_appkit_fallback():
    f = mediafacts.icon_for
    assert [f(n)["kind"] for n in ("a.MOV", "a.wav", "a.jpg", "a.cr3", "a.zip", "a.pdf", "a.drp", "a.xyz")] == ["video", "audio", "image", "raw", "archive", "doc", "project", "other"]
    assert f("Footage", is_dir=True)["kind"] == "folder"
    if not mediafacts.appkit_ok():
        assert f("a.mov")["url"] is None and mediafacts.type_icon_png("mov") is None
    assert mediafacts.type_icon_png("../../etc") is None and mediafacts.type_icon_png("") is None
    assert server._ixicon("mov", {}, {}, None)[0] in (200, 404)


def test_file_detail_probes_one_file_only_on_a_plugged_in_drive(lite):
    d, key, mnt = drive_with(lite.root, "SHOOT-A")
    M.make_numbered(os.path.join(mnt, "Footage", "a.mp4"), fps=25, dur=2.0)
    run(d, key)
    r = d.file_detail(key, "Footage/a.mp4")
    assert r["facts"] is None and "probe" not in r                                 # listing never reads the file
    r = d.file_detail(key, "Footage/a.mp4", probe=True)
    assert r["probe"]["codec"] == "h264" and r["probe"]["resolution"] == "640x360" and r["probe"]["fps"] == "25" and abs(r["probe"]["duration"] - 2.0) < 0.2 and r["facts"] == r["probe"]
    d.gone(mnt)
    assert "not plugged in" in d.file_detail(key, "Footage/a.mp4", probe=True)["probe"]["error"]
    with pytest.raises(LookupError):
        d.file_detail(key, "Footage/none.mp4")
    with pytest.raises(diskindex.BadPath):
        d.file_detail(key, "../x")


def test_a_protected_drive_is_never_probed(lite):
    d, key, mnt = drive_with(lite.root, "STUDIO-SYS-02")                 # the locked Drive-copy volume (2026-11-10: a 2T5- name alone is no longer "protected")
    mk(mnt, {"a.txt": (b"x", 1)})
    run(d, key)
    r = d.file_detail(key, "a.txt", probe=True)
    assert "protected" in r["probe"]["error"]


def test_the_probe_refuses_cloud_paths_and_symlinks(lite):
    assert "Google Drive" in mediafacts.probe("/Users/x/Library/CloudStorage/GoogleDriveACCOUNT/My Drive/a.mov")["error"]
    real = os.path.join(lite.root, "r.mp4"); M.make_numbered(real, fps=25, dur=1.0)
    ln = os.path.join(lite.root, "l.mp4"); os.symlink(real, ln)
    assert mediafacts.probe(ln)["error"] and not mediafacts.probe(real).get("error")


# ---------------------------------------------------------------------------------------------------------------- routes
def test_routes_reindex_archives_browse_and_search_filters(lite, monkeypatch):
    d, key, mnt = drive_with(lite.root, "4TEX01")
    monkeypatch.setattr(server, "IDX", d)
    monkeypatch.setattr(server, "HUB", types.SimpleNamespace(running={}))
    mk(mnt, OLD)

    def go(drive, body):
        r = server._rx2(drive, {}, body, None)
        t0 = time.time()
        while d.running and time.time() - t0 < 30:
            time.sleep(0.02)
        return r
    assert go(key, {"mode": "refresh", "project": "Alpha"}) == {"ok": True, "mode": "refresh", "project": "Alpha"}
    assert server._rx2(key, {}, {"mode": "bogus"}, None)["ok"] is False
    assert server._ixar(key, {}, {}, None) == []
    os.remove(mnt + "/A/one.mov")
    assert go(key, {"mode": "new_project", "project": "Alpha"})["mode"] == "new_project"
    ar = server._ixar(key, {}, {}, None)
    assert len(ar) == 1 and ar[0]["project"] == "Alpha" and ar[0]["files"] == 3
    assert server._ixar(__import__("urllib.parse", fromlist=["x"]).quote(key, safe=""), {}, {}, None) == ar         # the drive key is URL-decoded
    aid = str(ar[0]["id"])
    assert [f["name"] for f in server._ixb({"archive": aid, "path": "A"}, {}, None)["files"]] == ["one.mov", "two.mov"]       # drive is optional with an archive
    assert [f["name"] for f in server._ixb({"drive": key, "path": "A"}, {}, None)["files"]] == ["two.mov"]
    assert server._ixb({"archive": "99"}, {}, None)[0] == 404
    with pytest.raises(ValueError):
        server._ixb({"archive": "x"}, {}, None)
    assert [r["path"] for r in server._ixs({"q": "one"}, {}, None)["results"]] == []
    assert [r["path"] for r in server._ixs({"q": "one", "include_archives": "1"}, {}, None)["results"]] == ["A/one.mov"]
    assert [r["archived"] for t in ("one", "two", "three") for r in server._ixs({"q": t, "archive": aid}, {}, None)["results"]] == [True, True, True]
    f = server._ixf({"drive": key, "path": "A/two.mov", "probe": "0"}, {}, None)
    assert f["name"] == "two.mov" and f["where_now"]["state"] == "unchanged"
    assert server._ixf({"drive": key, "path": "nope"}, {}, None)[0] == 404
    assert server._rx({}, {"drive": key}, None)["mode"] == "refresh"                  # the old route still works, mode defaults to refresh
    t0 = time.time()
    while d.running and time.time() - t0 < 30:
        time.sleep(0.02)
