"""Relink Media: detect a missing clip with the reason, relink by name + size confirmed by the checksum on record, renamed files by checksum, ambiguous matches ask,
Undo, a known drive back at another mount path (automatic), the old _DIT-OFFLOADS layout, 'Find moved files on this drive', the Media Offline thumbnail, the Player.
Folders in a temp dir stand for drives; nothing is ever moved or changed on disk by DIT+ (the tests assert it)."""
import json, os, shutil, time
import pytest
from helpers_lite import lite  # noqa: F401  (fixture)
from helpers import make_clip
from dit import db, engine, relink, avsync, api, player, proxy, filmstrip, standalone

UUID = "11111111-2222-3333-4444-555555555555"


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def blob(tag, n=4096):
    return (tag.encode() * (n // len(tag) + 1))[:n]


class Rig:
    """One job with N clips copied to a 'drive' folder (copy A)."""
    def __init__(self, l, files, drive="DRV-A", rel_dir="P/D01/A001", hashed=True, tech=None):
        self.l, self.name, self.rel_dir = l, drive, rel_dir
        self.root = os.path.join(l.root, "mnt", drive)
        pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-RL-" + drive, "T", db.now()))
        did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-11"))
        self.drive_id = db.run("INSERT INTO drive(name,volume_uuid,first_seen) VALUES(?,?,?)", (drive, UUID, db.now()))
        self.jid = db.run("INSERT INTO job(project_id,day_id,state,created,card_label,algo,total_files,total_bytes,source_verified) VALUES(?,?,?,?,?,?,?,?,?)",
                          (pid, did, "done", db.now(), "A001", "xxh64", len(files), sum(len(v) for v in files.values()), 1))
        db.run("INSERT INTO job_dest(job_id,role,drive_id,root,state,rel_dir,verified_files) VALUES(?,?,?,?,?,?,?)", (self.jid, "A", self.drive_id, self.root, "complete", rel_dir, len(files)))
        self.files = files
        for rel, data in files.items():
            p = _write(os.path.join(self.root, rel_dir, rel), data)
            h = engine.hash_file(p, "xxh64") if hashed else None
            db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state,mtime_ns) VALUES(?,?,?,?,?,?)", (self.jid, rel, len(data), h, "done", 1))
            m = {"schema": "2t5-dit-clip/1", "file": rel, "size": len(data), "technical": (tech or {}).get(rel, {}), "checksum": {"algo": "xxh64", "value": h}}
            db.run("INSERT INTO clip(job_id,rel,meta_json,thumb) VALUES(?,?,?,?)", (self.jid, rel, json.dumps(m), None))
        relink.clear_cache()

    def path(self, rel):
        return os.path.join(self.root, self.rel_dir, rel)


def run_search(folder, pairs):
    sid = relink.start_search(folder, pairs)
    for _ in range(400):
        v = relink.get(sid)
        if v["state"] in ("done", "error", "cancelled"):
            return sid, v
        time.sleep(0.05)
    raise AssertionError("search did not finish")


def tree(root):
    out = {}
    for d, _s, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f)
            out[os.path.relpath(p, root)] = (os.path.getsize(p), os.stat(p).st_mtime_ns)
    return out


def test_moved_file_is_found_by_name_size_and_checksum_and_applied_and_undone(lite):
    r = Rig(lite, {"A001C001.mov": blob("one"), "A001C002.mov": blob("two")})
    os.makedirs(os.path.join(r.root, "MOVED/deep"))
    shutil.move(r.path("A001C001.mov"), os.path.join(r.root, "MOVED/deep/A001C001.mov"))            # moved outside the app
    relink.clear_cache()
    i = relink.info(r.jid, "A001C001.mov")
    assert i["state"] == "offline" and i["kind"] == "file" and i["reason"] == "File not found at " + r.path("A001C001.mov")
    assert relink.info(r.jid, "A001C002.mov")["state"] == "online"
    assert [m["rel"] for m in relink.missing_clips()] == ["A001C001.mov"]
    before = tree(r.root)
    sid, v = run_search(r.root, [(r.jid, "A001C001.mov")])                                           # recursive search of the picked folder
    res = v["results"][0]
    assert res["status"] == "found" and res["quality"] == "name+size+checksum" and res["path"].endswith("MOVED/deep/A001C001.mov")
    assert v["hashed"] == 1                                                                           # only the one candidate was hashed
    assert avsync.media_path(r.jid, "A001C001.mov") is None                                           # a search alone changes nothing
    out = relink.apply_search(sid)
    assert len(out["done"]) == 1 and not out["refused"]
    assert avsync.media_path(r.jid, "A001C001.mov") == os.path.realpath(os.path.join(r.root, "MOVED/deep/A001C001.mov"))       # Player / Sync / Dailies resolve through this
    assert relink.info(r.jid, "A001C001.mov")["state"] == "online" and relink.missing_clips() == []
    assert tree(r.root) == {k: v for k, v in before.items()}                                          # nothing on disk was moved, renamed or changed
    assert db.one("SELECT root, rel_dir FROM job_dest WHERE job_id=?", (r.jid,))["rel_dir"] == "P/D01/A001"      # the recorded path stays what it was
    log = relink.history()
    assert log and log[0]["kind"] == "manual" and log[0]["undone"] == 0
    relink.undo(out["batch"])                                                                         # Undo
    assert avsync.media_path(r.jid, "A001C001.mov") is None and relink.info(r.jid, "A001C001.mov")["state"] == "offline"
    assert relink.history()[0]["undone"] == 1


def test_renamed_file_is_found_by_checksum(lite):
    r = Rig(lite, {"A001C001.mov": blob("alpha"), "A001C002.mov": blob("bravo")})
    os.rename(r.path("A001C001.mov"), r.path("renamed_take1.mov"))
    sid, v = run_search(r.root, [(r.jid, "A001C001.mov")])
    res = v["results"][0]
    assert res["status"] == "found" and res["quality"] == "checksum (renamed)" and res["path"].endswith("renamed_take1.mov")
    relink.apply_search(sid)
    assert avsync.media_path(r.jid, "A001C001.mov").endswith("renamed_take1.mov")


def test_same_name_and_size_but_other_content_is_never_linked(lite):
    r = Rig(lite, {"A001C001.mov": blob("real")})
    os.remove(r.path("A001C001.mov"))
    _write(os.path.join(r.root, "other/A001C001.mov"), blob("fake"))                                  # a different clip with the same name and size
    sid, v = run_search(r.root, [(r.jid, "A001C001.mov")])
    assert v["results"][0]["status"] == "notfound" and "different content" in v["results"][0]["note"]
    assert relink.apply_search(sid)["done"] == []
    assert avsync.media_path(r.jid, "A001C001.mov") is None


def test_two_matches_are_ambiguous_and_ask(lite):
    r = Rig(lite, {"A001C001.mov": blob("twin")})
    os.remove(r.path("A001C001.mov"))
    _write(os.path.join(r.root, "x/A001C001.mov"), blob("twin"))
    _write(os.path.join(r.root, "y/A001C001.mov"), blob("twin"))
    sid, v = run_search(r.root, [(r.jid, "A001C001.mov")])
    res = v["results"][0]
    assert res["status"] == "ambiguous" and len(res["choices"]) == 2
    assert relink.apply_search(sid)["done"] == []                                                     # nothing is guessed
    pick = res["choices"][1]["path"]
    assert relink.apply_search(sid, [{"job_id": r.jid, "rel": "A001C001.mov", "path": pick}])["done"][0]["path"] == os.path.realpath(pick)
    assert avsync.media_path(r.jid, "A001C001.mov") == os.path.realpath(pick)
    other = os.path.join(lite.root, "outside.mov")
    _write(other, blob("twin"))
    out = relink.apply_search(sid, [{"job_id": r.jid, "rel": "A001C001.mov", "path": other}])         # a path the search did not find is not accepted
    assert out["done"] == []


def test_no_checksum_on_record_needs_a_yes(lite):
    r = Rig(lite, {"A001C001.mov": blob("nohash")}, hashed=False)
    os.rename(r.path("A001C001.mov"), os.path.join(r.root, "A001C001.mov"))
    sid, v = run_search(r.root, [(r.jid, "A001C001.mov")])
    assert v["results"][0]["status"] == "unverified"
    assert relink.apply_search(sid)["done"] == []                                                     # an unverified match is never applied by itself
    assert len(relink.apply_search(sid, [{"job_id": r.jid, "rel": "A001C001.mov", "path": v["results"][0]["path"]}])["done"]) == 1


def test_apply_refuses_a_wrong_file_even_if_a_page_sends_it(lite):
    r = Rig(lite, {"A001C001.mov": blob("good")})
    os.remove(r.path("A001C001.mov"))
    bad = _write(os.path.join(r.root, "z/bad.mov"), blob("evil"))
    out = relink.apply([{"job_id": r.jid, "rel": "A001C001.mov", "path": bad}])
    assert out["done"] == [] and "checksum" in out["refused"][0]["why"]
    small = _write(os.path.join(r.root, "z/small.mov"), b"x")
    assert "size" in relink.apply([{"job_id": r.jid, "rel": "A001C001.mov", "path": small}])["refused"][0]["why"]


def test_unplugged_drive_says_so_and_never_crashes_a_view(lite):
    r = Rig(lite, {"A001C001.mov": blob("p")})
    shutil.rmtree(r.root)                                                                             # unplugged
    relink.clear_cache()
    i = relink.info(r.jid, "A001C001.mov")
    assert i["kind"] == "drive" and i["reason"] == "Drive DRV-A not plugged in"
    page = api.library_page()
    c = page["clips"][0]
    assert c["offline"]["kind"] == "drive" and c["offline"]["reason"] == "Drive DRV-A not plugged in" and c["offline"]["missing"] == ["A001C001.mov"]
    d = player.play_doc(proxy.clip_id(r.jid, "A001C001.mov"))
    assert d["status"] == "offline" and d["offline"]["reason"] == "Drive DRV-A not plugged in" and d["src"] is None
    assert player.media(proxy.clip_id(r.jid, "A001C001.mov"))[0] == 404
    f = filmstrip.status(proxy.clip_id(r.jid, "A001C001.mov"), 6)
    assert f["state"] == "ready" and f["offline"] and len(f["frames"]) == 6
    assert relink.drives_with_missing() == []                                                         # an unplugged drive cannot be searched
    os.makedirs(r.root)                                                                               # plugged in again, but empty: the other reason
    relink.clear_cache()
    assert relink.info(r.jid, "A001C001.mov")["kind"] == "file"


def test_media_offline_thumbnail_and_back_to_real(lite):
    import server
    r = Rig(lite, {"A001C001.mov": blob("thumbme")})
    tdir = os.path.join(lite.root, "th")
    real = os.path.join(tdir, "a.png")
    _write(real, b"\x89PNG\r\n\x1a\nREAL")
    db.run("UPDATE clip SET thumb=? WHERE job_id=?", (real, r.jid))

    class H:
        sent = None
        def _send(self, code, body, ctype="application/json", extra=(), cache="no-store"):
            H.sent = (code, bytes(body), ctype)
        def _validated(self, p, st, ct, cookie=False):
            H.sent = (200, open(p, "rb").read(), ct); return server.SENT
    h = H()
    server._thumb(str(r.jid), "A001C001.mov", {}, {}, h)
    assert H.sent[2] == "image/png"                                                                   # online: the real thumbnail
    os.rename(r.path("A001C001.mov"), os.path.join(lite.root, "gone.mov"))
    server._thumb(str(r.jid), "A001C001.mov", {}, {}, h)
    assert H.sent[2] == "image/svg+xml" and b"Media Offline" in H.sent[1] and b"#b3261e" in H.sent[1]        # Resolve-style red, not the cached frame
    sid, v = run_search(lite.root, [(r.jid, "A001C001.mov")])
    relink.apply_search(sid)
    server._thumb(str(r.jid), "A001C001.mov", {}, {}, h)
    assert H.sent[2] == "image/png"                                                                   # relinked: the real thumbnail is back by itself


def test_known_drive_back_at_another_mount_path_relinks_by_itself_and_undoes(lite):
    r = Rig(lite, {"A001C001.mov": blob("m1"), "A001C002.mov": blob("m2")})
    new = os.path.join(lite.root, "mnt2", "DRV-A 1")                                                  # the drive came back under another name / path
    os.makedirs(os.path.dirname(new))
    shutil.move(r.root, new)
    relink.clear_cache()
    assert relink.info(r.jid, "A001C001.mov")["kind"] == "drive"
    assert relink.auto(mounts=[{"mount": "/nowhere/other", "name": "OTHER", "uuid": "AAAAAAAA-0000-0000-0000-000000000000"}]) is None          # another drive: nothing happens
    res = relink.auto(mounts=[{"mount": new, "name": "DRV-A 1", "uuid": UUID}])
    assert res and res["copies"] == 1
    assert relink.info(r.jid, "A001C001.mov")["state"] == "online" and relink.missing_clips() == []
    assert avsync.media_path(r.jid, "A001C002.mov") == os.path.realpath(os.path.join(new, "P/D01/A001/A001C002.mov"))
    assert db.one("SELECT root FROM job_dest WHERE job_id=?", (r.jid,))["root"] == r.root           # the recorded path is untouched
    assert relink.auto(mounts=[{"mount": new, "name": "DRV-A 1", "uuid": UUID}]) is None            # idempotent
    relink.undo(res["batch"])
    assert relink.info(r.jid, "A001C001.mov")["state"] == "offline"


def test_old_offloads_layout_moved_to_the_project_folder_at_the_drive_root(lite):
    r = Rig(lite, {"A001C001.mov": blob("lay")}, rel_dir="_DIT-OFFLOADS/P/D01/A001")
    new = os.path.join(lite.root, "mnt3", "DRV-A")
    os.makedirs(os.path.join(new, "P/D01"))
    shutil.move(os.path.join(r.root, "_DIT-OFFLOADS/P/D01/A001"), os.path.join(new, "P/D01/A001"))     # the new layout: project folder at the drive root
    shutil.rmtree(r.root)
    relink.clear_cache()
    res = relink.auto(mounts=[{"mount": new, "name": "DRV-A", "uuid": UUID}])
    assert res and avsync.media_path(r.jid, "A001C001.mov") == os.path.realpath(os.path.join(new, "P/D01/A001/A001C001.mov"))
    row = db.one("SELECT rel_dir FROM dest_link WHERE job_id=?", (r.jid,))
    assert row["rel_dir"] == "P/D01/A001"


def test_layout_move_on_the_same_drive_is_found_by_find_moved(lite, monkeypatch):
    r = Rig(lite, {"A001C001.mov": blob("fm1"), "A001C002.mov": blob("fm2"), "A001C003.mov": blob("fm3")}, rel_dir="_DIT-OFFLOADS/P/A001")
    os.makedirs(os.path.join(r.root, "P/Day1"))
    shutil.move(r.path("A001C001.mov"), os.path.join(r.root, "P/Day1/A001C001.mov"))
    os.rename(r.path("A001C002.mov"), os.path.join(r.root, "P/Day1/take2_renamed.mov"))                # moved AND renamed
    monkeypatch.setattr(relink, "all_mounts", lambda: [{"mount": r.root, "name": r.name, "uuid": UUID}])
    relink.clear_cache()
    assert relink.drives_with_missing() == [{"mount": r.root, "name": "DRV-A", "missing": 2}]
    sid = relink.start_find_moved(r.root)
    for _ in range(200):
        v = relink.get(sid)
        if v["state"] == "done":
            break
        time.sleep(0.05)
    assert v["counts"] == {"found": 2}
    out = relink.apply_confirmed(sid)
    assert len(out["done"]) == 2 and relink.missing_clips() == []
    relink.undo(out["batch"])
    assert len(relink.missing_clips()) == 2


def test_standalone_player_opens_the_old_path_of_a_relinked_clip(lite):
    r = Rig(lite, {"A001C001.mov": blob("sa")})
    old = r.path("A001C001.mov")
    new = os.path.join(r.root, "elsewhere", "A001C001.mov")
    os.makedirs(os.path.dirname(new))
    shutil.move(old, new)
    assert relink.recover_path(old) is None                                                           # not relinked yet
    sid, _v = run_search(r.root, [(r.jid, "A001C001.mov")])
    relink.apply_search(sid)
    assert relink.recover_path(old) == os.path.realpath(new)
    assert standalone._recovered(old) == os.path.realpath(new)


def test_player_plays_a_relinked_clip(lite):
    ff = os.path.join(lite.root, "src.mp4")
    make_clip(ff, seconds=1)
    data = open(ff, "rb").read()
    from dit import meta
    r2 = Rig(lite, {"CLIP0001.mp4": data}, drive="DRV-B", tech={"CLIP0001.mp4": meta.probe(ff)})
    cid = proxy.clip_id(r2.jid, "CLIP0001.mp4")
    os.makedirs(os.path.join(r2.root, "moved"))
    shutil.move(r2.path("CLIP0001.mp4"), os.path.join(r2.root, "moved/CLIP0001.mp4"))
    relink.clear_cache()
    assert player.play_doc(cid, request_proxy=False)["status"] == "offline"
    sid, _v = run_search(r2.root, [(r2.jid, "CLIP0001.mp4")])
    relink.apply_search(sid)
    d = player.play_doc(cid, request_proxy=False)
    assert d["status"] != "offline" and d["location"] == "here"
    m = player.media(cid)
    assert hasattr(m, "path") and m.path.endswith("moved/CLIP0001.mp4") and os.path.getsize(m.path) == len(data)


def test_search_refuses_what_is_not_a_folder_and_a_view_without_missing_clips(lite):
    r = Rig(lite, {"A001C001.mov": blob("ok")})
    with pytest.raises(ValueError):
        relink.start_search(r.root, [(r.jid, "A001C001.mov")])                                        # nothing is missing: nothing to look for
    with pytest.raises(FileNotFoundError):
        relink.start_search(os.path.join(r.root, "nope"), [(r.jid, "x")])
