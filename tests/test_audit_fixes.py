"""Fix round after the technical critic's bug audit (2026-11-07). Each test failed before its fix. Sandbox only."""
import os, time
from conftest import new_project, drive, plug, card
from helpers import wait_for
from dit import db, projects


def test_c1_resumed_one_copy_job_with_new_clips_reaches_both_copies(w):
    new_project(w); a = drive(w, "DRV_A", "A")
    n = card(w, "CAMA_A001", clips=2, size_kb=300); projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name=n)
    plug(w, n)
    wait_for(lambda: (x := db.q("SELECT * FROM job")) and x[0]["state"] == "one_copy" and x[0], 90, what="one_copy")
    time.sleep(2); w.imgs.detach(n); time.sleep(1)
    def add(mp):
        open(os.path.join(mp, "PRIVATE", "M4ROOT", "CLIP", "C0099.MP4"), "wb").write(os.urandom(200000))
    w.imgs.prefill(n, add)                       # one more clip on the SAME card (same volume UUID, not formatted)
    b = drive(w, "DRV_B", "B")
    plug(w, n)
    # Plugging drive B and the card back are two events a few seconds apart. B arriving first lets the job finish copy B of the files it already knew (the card is not there to read);
    # the card arriving after that is a new job for the one new clip. Either order is safe, so this does not look at "the" job: it waits until nothing is open any more and then
    # asks where the new clip went (the old assertion read job 1 the moment it said done and raced the second job; it failed on 5a94aa6, before the perf work, too).
    clip = "PRIVATE/M4ROOT/CLIP/C0099.MP4"
    settled = ("done", "attention", "failed", "mhl_error", "one_copy")
    def clip_job():
        for r in db.q("SELECT job_id FROM job_file WHERE rel=?", (clip,)):
            return r["job_id"]
    wait_for(lambda: (js := db.q("SELECT * FROM job")) and all(x["state"] in settled for x in js) and clip_job(), 120, what="final")
    jid = clip_job()
    j = db.one("SELECT * FROM job WHERE id=?", (jid,))
    assert j["state"] == "done", (j["state"], j["reason"])
    for role, mp in (("A", a), ("B", b)):
        d = db.one("SELECT * FROM job_dest WHERE job_id=? AND role=?", (jid, role))
        assert d["state"] == "complete", (role, d["state"], d["reason"])
        assert os.path.exists(os.path.join(mp, d["rel_dir"], clip)), "copy %s lacks the new clip" % role
        assert os.path.getsize(os.path.join(mp, d["rel_dir"], clip)) == 200000, "copy %s holds a short or wrong new clip" % role
    assert all(x["state"] == "done" for x in db.q("SELECT state FROM job")), [(x["id"], x["state"], x["reason"]) for x in db.q("SELECT * FROM job")]



def _vol(w, name, sentinel=None):
    p = os.path.join(w.root, name); os.makedirs(os.path.join(p, "DCIM", "100GOPRO"), exist_ok=True)
    if sentinel: open(os.path.join(p, sentinel), "w").write("x")
    return p


def test_c2_ws01_is_refused_by_name_and_uuid_but_ws04_can_be_prepared_and_assigned(w, monkeypatch):
    from dit import volumes, guard, config
    import pytest
    new_project(w)
    monkeypatch.setattr(guard, "volume_uuid", lambda root: None)                    # the sandbox folders live ON STUDIO-SYS-01: only the explicit uuid case below uses the UUID
    monkeypatch.setattr(w.hub, "volumes_dir", w.root)                               # the fake volumes are plain folders directly under the test root = this hub's scan root ...
    monkeypatch.setattr(guard, "ismount", lambda p: os.path.dirname(os.path.realpath(p)) == os.path.realpath(w.root))       # ... and count as mounted roots
    for nm in ("STUDIO-SYS-01", "STUDIO-SYS-01 1", "STUDIO-SYS-01 2", "A001 1"):                  # a stale numbered mount of STUDIO-SYS-01 / A001: excluded with or without a sentinel
        m = _vol(w, nm, ".system-mount-sentinel")
        kind, why = volumes.classify({"mount": m, "name": nm, "internal": False, "disk_image": True})
        assert kind == "system", (nm, kind, why)
        assert guard.prove(m)
        with pytest.raises(ValueError):
            w.hub.prepare_drive(m)
        assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))
    m = _vol(w, "RENAMED", ".system-mount-sentinel")                                     # STUDIO-SYS-01 under another name: caught by its volume UUID
    kind, _ = volumes.classify({"mount": m, "name": "RENAMED", "volume_uuid": "00000000-0000-0000-0000-000000000001", "internal": False, "disk_image": True})
    assert kind == "system"
    did = db.run("INSERT INTO drive(name,first_seen,last_seen) VALUES('STUDIO-SYS-01 1',?,?)", (db.now(), db.now()))
    with pytest.raises(projects.Refused):
        projects.assign_drive(did, w.pid, "A")
    # STUDIO-SYS-04 (own mount sentinel, an empty file) is an ordinary drive since 2026-11-10 (no list decides a role: the popup asks): never a card, Prepare (his click) makes it a backup drive
    m = _vol(w, "STUDIO-SYS-04", ".system-mount-sentinel")
    assert volumes.classify({"mount": m, "name": "STUDIO-SYS-04", "internal": False, "disk_image": True})[0] == "unclassified"
    w.hub.prepare_drive(m)
    assert os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))
    # an ordinary drive: PREPARED, then a drive, and can be assigned
    m = _vol(w, "BACKUP-ORD")
    w.hub.prepare_drive(m)
    assert os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))
    assert volumes.classify({"mount": m, "name": "BACKUP-ORD", "internal": False, "disk_image": True})[0] == "drive"
    d4 = db.run("INSERT INTO drive(name,first_seen,last_seen) VALUES('BACKUP-ORD',?,?)", (db.now(), db.now()))
    projects.assign_drive(d4, w.pid, "A")
    # STUDIO-VAULT-A (vault id) the same
    b = os.path.join(w.root, "STUDIO-VAULT-A"); os.makedirs(b); open(os.path.join(b, ".system-vault-id"), "w").write("x")       # a real STUDIO-VAULT-A has no camera folders
    assert volumes.classify({"mount": b, "name": "STUDIO-VAULT-A", "internal": False, "disk_image": True})[0] == "unclassified"      # 2026-11-10: a vault drive is an ordinary drive the popup asks about (never a card)


def test_h2_all_destinations_lost_mid_file_never_stores_a_partial_source_hash(w, monkeypatch):
    import builtins, errno, xxhash
    from dit import engine

    class Bad:
        def __init__(self, f): self.f = f; self.n = 0
        def write(self, b):
            self.n += len(b)
            if self.n > 5_000_000: raise OSError(errno.ENOSPC, "No space left on device")
            return self.f.write(b)
        def __getattr__(self, k): return getattr(self.f, k)

    new_project(w); drive(w, "DRV_A", "A")
    n = card(w, "CAMA_A001", clips=1, size_kb=9000); projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name=n)
    # the engine opens a .partial with os.open(..., O_NOFOLLOW) + os.fdopen (a planted symlink is refused, never followed): the failing write is injected at those two calls
    real_os_open, real_fdopen, partial_fds = os.open, os.fdopen, set()
    def os_open(p, *a, **k):
        fd = real_os_open(p, *a, **k)
        if str(p).endswith(".partial"):
            partial_fds.add(fd)
        return fd
    def fdopen(fd, mode="r", *a, **k):
        f = real_fdopen(fd, mode, *a, **k)
        return Bad(f) if fd in partial_fds and "w" in mode else f
    monkeypatch.setattr(os, "open", os_open)
    monkeypatch.setattr(os, "fdopen", fdopen)
    plug(w, n)
    wait_for(lambda: (x := db.q("SELECT * FROM job")) and x[0]["state"] not in ("queued", "running") and x[0], 90, what="job ends")
    mp = [m for m, v in w.hub.vols.items() if v.get("kind") == "card"][0]
    assert partial_fds, "the failing write was never injected: the engine no longer opens a .partial through os.open"
    for r in db.q("SELECT rel,size,src_hash FROM job_file"):
        assert r["src_hash"] is None, "a partial read must not be stored as the source hash: %s" % r["rel"]


def test_h3_requests_with_a_foreign_host_name_are_refused(w, monkeypatch):
    import http.client, server
    # only THIS Mac's own names are served (server.own_names(), from its host name, Bonjour name and tailnet name), so the test pins its own names instead of reading the Mac it runs on
    monkeypatch.setattr(server, "own_names", lambda: {"studio-mac", "studio-mac.local", "studio-mac.tailnet-example.ts.net"})
    server.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    a = server.serve("127.0.0.1", 0, server.Handler)
    try:
        port = a.server_address[1]
        def call(host, method="GET", path="/api/state", body=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            h = {"Host": host, "Content-Type": "application/json"}
            if method == "POST": h["Origin"] = "http://" + host
            c.request(method, path, body=body, headers=h); r = c.getresponse(); r.read(); c.close(); return r.status
        assert call("127.0.0.1:%d" % port) == 200 and call("localhost:%d" % port) == 200 and call("[::1]:%d" % port) == 200
        assert call("evil.example:%d" % port) == 403                                   # GET: a rebound name cannot read reports or state
        assert call("evil.example:%d" % port, "POST", "/api/settings", "{}") == 403   # POST: Origin == Host no longer passes
        assert call("Studio-Mac:%d" % port) == 200 and call("studio-mac.tailnet-example.ts.net:%d" % port) == 200      # the Mac's own names, any case
        assert call("other-mac.tailnet-example.ts.net:%d" % port) == 403 and call("other-mac.local:%d" % port) == 403      # any OTHER tailnet or .local name is refused
    finally:
        a.shutdown()


def test_h4_a_different_card_on_the_same_mount_path_is_not_read_by_the_old_job(w):
    from dit import chain
    new_project(w)
    mp = os.path.join(w.root, "NO NAME"); os.makedirs(mp)
    w.hub.vols[mp] = {"mount": mp, "name": "NO NAME", "kind": "card", "volume_uuid": "UUID-CARD-2"}
    job = {"source_path": mp, "source_uuid": "UUID-CARD-1"}
    assert w.hub.source_is_job_card(job) is False and w.hub.source_is_job_card(job, need_known=False) is False
    assert w.hub.source_is_job_card({"source_path": mp, "source_uuid": "UUID-CARD-2"}) is True
    assert w.hub.source_is_job_card({"source_path": mp, "source_uuid": None}) is True


def test_m1_a_failing_drive_copy_report_does_not_fail_the_job(w, monkeypatch):
    new_project(w)
    def boom(job_id, dests): raise OSError("STUDIO-SYS-02 went away")
    monkeypatch.setattr(w.hub, "_d_report_once_inner", boom)
    w.hub._d_report_once(1, {"D": {"skip": False}})              # must not raise


def test_m2_home_copy_fingerprint_ignores_cursors_and_last_seen_but_sees_real_changes(w):
    from dit import homecopy, group, dual, node
    new_project(w)
    node.seed(0, name="T", recovering=False); dual.migrate()
    group.start_single(); group.make_group("A", "100.64.0.1:2560")
    base = homecopy._fp()
    db.run("UPDATE grp_member SET last_seen=? WHERE slot=0", ("2026-11-07T20:00:00",))      # what every polled signed request does
    dual.meta_set("cur:peer:1", 12345)                                                       # a sync cursor
    assert homecopy._fp() == base
    projects.create_project("2026-11-ZZZ-FP", "", "", 100)
    assert homecopy._fp() != base


def test_m3_handover_ale_takes_the_rate_from_the_clips(w):
    import json
    from dit import reports
    new_project(w)
    pid = w.pid
    did = projects.add_day(pid, "2026-11-07", "D1")
    jid = db.run("INSERT INTO job(project_id,day_id,state,source_name,algo,created) VALUES(?,?,?,?,?,?)", (pid, did, "done", "CARD", "xxh64", db.now()))
    db.run("INSERT INTO job_file(job_id,rel,size) VALUES(?,?,?)", (jid, "CLIP/A001C001.MOV", 1000))
    db.run("INSERT INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (jid, "CLIP/A001C001.MOV", json.dumps({"technical": {"fps": 23.976, "height": 2160, "timecode": "01:00:00:00", "tc_out": "01:00:05:00"}, "copy_paths": {"A": "/x/A001C001.MOV"}})))
    data = reports.ale_for_day(did).decode()
    assert "FPS\t23.976" in data and "FPS\t25" not in data


def test_m4_restore_stamp_is_newer_than_a_delete_stamped_by_a_fast_clock(w):
    from dit import dual
    from dit import node
    new_project(w); node.seed(0, name="T", recovering=False); dual.migrate()
    pid = projects.create_project("2026-11-ZZZ-M4", "", "", 100)
    future = dual._fmt_ms(int(time.time() * 1000) + 120_000)                         # the other Mac's clock is 2 minutes ahead (inside the 300 s tolerance)
    db.run("UPDATE project SET deleted_at=? WHERE id=?", (future, pid))
    dual.restore_project(pid)
    row = db.one("SELECT * FROM project WHERE id=?", (pid,))
    assert not dual.is_deleted(row), (row["deleted_at"], row["restored_at"])
    dual.delete_project(pid)
    assert dual.is_deleted(db.one("SELECT * FROM project WHERE id=?", (pid,)))


def _keeper_with_members(n=2):
    from dit import group
    group.start_single(); group.make_group("keeper", "100.64.0.1:2560")
    held = {}
    for i in range(1, n + 1):
        code = group.invite()["code"]
        r = group.join_request(code, "uuid-%d" % i, "M%d" % i, "100.64.0.%d:2560" % (i + 1))
        held[i] = {int(p): group.unwrap(b, code) for p, b in r["keys"].items()}      # exactly what member i holds after joining
    return group, held


def test_h1_a_revoked_member_cannot_forge_another_member_or_fetch_new_keys(w):
    import pytest
    group, held = _keeper_with_members(2)
    e1 = group.epoch()
    # slot 2 holds ONLY its own pairs: it cannot produce slot 1's key with the keeper
    assert set(held[2]) == {0, 1} and held[2][0] != group._derive(group._get("secret"), 1, 0)
    group.revoke(2)                                                     # revoke implies rotate
    assert group.epoch() == e1 + 1
    forged = group.sign(0, "POST", "/api/group/rekey", b"", as_slot=1, key_hex=held[2][0], epoch_no=e1)      # slot 2 pretends to be slot 1
    with pytest.raises(group.Refused, match="bad signature"):
        group.rekey_serve(forged, "POST", "/api/group/rekey", b"")
    own = group.sign(0, "POST", "/api/group/rekey", b"", as_slot=2, key_hex=held[2][0], epoch_no=e1)          # slot 2 as itself: revoked
    with pytest.raises(group.Refused, match="no longer"):
        group.rekey_serve(own, "POST", "/api/group/rekey", b"")
    # a member that is NOT revoked and was merely behind gets its new key, wrapped under its old one
    ok = group.sign(0, "POST", "/api/group/rekey", b"", as_slot=1, key_hex=held[1][0], epoch_no=e1)
    resp = group.rekey_serve(ok, "POST", "/api/group/rekey", b"")
    assert resp["epoch"] == e1 + 1 and group.unwrap(resp["key"], held[1][0]) == group._derive(group._get("secret"), 1, 0)
    with pytest.raises(ValueError):                                                                         # the revoked member's keys open nothing (the MAC refuses them)
        group.unwrap(resp["key"], held[2][0])


def test_h1_old_epoch_requests_are_refused_on_every_route_but_the_rekey(w):
    import pytest
    group, held = _keeper_with_members(1)
    e1 = group.epoch(); group.rotate()
    old = group.sign(0, "GET", "/api/node/status", b"", as_slot=1, key_hex=held[1][0], epoch_no=e1)
    with pytest.raises(group.Refused, match="older group key"):
        group.verify(old, "GET", "/api/node/status", b"")                  # no 30 day grace on the sync routes


def test_m5_one_time_code_is_redeemed_by_exactly_one_of_six_racing_joiners(w):
    import threading
    from dit import group
    group.start_single(); group.make_group("keeper")
    inv = group.invite(); ok = []
    def go(i):
        try: group.join_request(inv["code"], "u-%d" % i, "X%d" % i); ok.append(i)
        except Exception: pass
    ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]; [t.start() for t in ts]; [t.join() for t in ts]
    assert len(ok) == 1 and len(db.q("SELECT 1 FROM grp_member WHERE slot>0")) == 1
    assert len(inv["code"].replace("-", "")) >= 20


def test_m5_keeper_address_must_be_private_or_tailnet():
    import server
    for u in ("http://100.64.0.92:2560", "192.168.1.5:2560", "http://127.0.0.1:2560", "http://mini.tailnet-example.ts.net:2560", "10.0.0.2:1"):
        assert server._keeper_addr_ok(u), u
    for u in ("http://8.8.8.8:2560", "https://evil.example.com", "93.184.216.34:2560"):
        assert not server._keeper_addr_ok(u), u


def test_door_projects_hides_soft_deleted_projects(w):
    from dit import door, dual, node
    new_project(w)
    node.seed(0, name="T", recovering=False); dual.migrate()
    pid = projects.create_project("2026-11-ZZZ-DOOR", "", "", 100)
    names = lambda: [p["name"] for p in door.read(w.hub, "projects", {})["projects"]]
    assert "2026-11-ZZZ-DOOR" in names()
    dual.delete_project(pid)
    assert "2026-11-ZZZ-DOOR" not in names()


def test_l4_http_robustness(w):
    import http.client, server
    server.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    a = server.serve("127.0.0.1", 0, server.Handler)
    try:
        port = a.server_address[1]
        def post(body, cl=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            h = {"Content-Type": "application/json", "Origin": "http://127.0.0.1:%d" % port}
            if cl is not None: h["Content-Length"] = str(cl)
            c.putrequest("POST", "/api/settings"); [c.putheader(k, v) for k, v in h.items()]
            if cl is None: c.putheader("Content-Length", str(len(body)))
            c.endheaders(); c.send(body) if body else None
            r = c.getresponse(); r.read(); c.close(); return r.status
        assert post(b"[1,2]") == 400                                       # a JSON list is a 400, not a 500
        assert post(b"", cl=-5) == 400                                     # a negative length does not wait for EOF
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10); c.request("GET", "/api/live/stream?max_s=x"); r = c.getresponse(); r.read(); assert r.status == 400; c.close()
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10); c.request("GET", "/../ui-evil/x"); r = c.getresponse(); r.read(); assert r.status in (400, 404); c.close()
    finally:
        a.shutdown()


def test_l5_export_filename_template_cannot_reach_attributes_and_ale_strips_cr(w):
    from dit import export
    name = export.filename("report-scope-date", "card", "A", "P", "pdf", template="{report.__class__}-{scope}-{nothing}")
    assert "class" not in name and "A" in name
    from dit import ale
    assert '.replace("\\r"' in open(ale.__file__).read()


def test_m6_export_folder_refuses_ws01_a001_and_locked_ws02(w, monkeypatch):
    from dit import export, config
    vols = os.path.join(w.root, "vols"); os.makedirs(vols)
    monkeypatch.setattr(config, "VOLUMES", vols)
    from dit import guard
    monkeypatch.setattr(guard, "volume_uuid", lambda root: None)
    for nm in ("A001", "STUDIO-SYS-01 1", "STUDIO-SYS-02 1"):
        p = os.path.join(vols, nm); os.makedirs(p)
        assert export.folder_ok(p), nm                                       # an error text, not None
    for nm in ("GOODDRIVE", "STUDIO-SYS-04"):
        p = os.path.join(vols, nm); os.makedirs(p)
        assert export.folder_ok(p) is None, nm
    db.set_setting("drive_copy_enabled", True)
    assert export.folder_ok(os.path.join(vols, "STUDIO-SYS-02 1")) is None        # unlocked: allowed
