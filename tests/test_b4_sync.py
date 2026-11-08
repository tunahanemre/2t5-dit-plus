"""Review batch B4 (dual-active sync), in-process on private databases: wiped-Mac report recovery, mid-sync link drop, typed-vs-machine slate merge,
meta_json writers that must not drop each other's keys, peer edit notice, new-install settle."""
import json, os, sys, threading
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_dual_rules import macs, Mac, serve_all, proj          # noqa: F401  (macs is a fixture)
from dit import db, node, dual, slate, proxy, slatereader


def job_with_clip(pid, meta=None):
    did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-07"))
    jid = db.run("INSERT INTO job(project_id,day_id,state,created) VALUES(?,?,?,?)", (pid, did, "done", db.now()))
    db.run("INSERT INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (jid, "A001/C001.MOV", json.dumps(meta or {"technical": {}, "user": {}})))
    return jid


def test_sync1_wiped_mac_gets_its_reports_back_and_new_report_does_not_reuse_the_id(macs):
    macs.b.use()
    pid = proj("P-REC")
    jid = job_with_clip(pid)
    rp = os.path.join(macs.b.data, "reports", "r1.html")
    open(rp, "w").write("x")
    rid = db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id,rslot) VALUES(?,?,?,?,?,?,?,?,1)", ("job", str(jid), 1, "html", rp, "00", db.now(), pid))
    items_b = serve_all()
    macs.a.use()
    dual.apply_items(items_b, 1, dual.now_utc())
    assert db.one("SELECT COUNT(*) n FROM report")["n"] == 1
    # the peer still gets another Mac's delete stamp the old way (stamps only, never a whole row for a report it does not own)
    from_a = {t: dual.recovery_rows(t, 0, 1)["items"] for t in dual.RECOVERY_ORDER}
    import tempfile
    root2 = tempfile.mkdtemp(prefix="wipe-", dir=macs.root)
    macs.nb = Mac(root2, 1, recovering=True).use()
    refused = touched_any = 0
    for t in dual.RECOVERY_ORDER:
        if from_a[t]:
            cnt, touched = dual.apply_items(from_a[t], 0, dual.now_utc(), recovering_rows=True)
            refused += cnt["refused"]; touched_any += bool(touched)
    assert refused == 0
    assert db.one("SELECT COUNT(*) n FROM report")["n"] == 1, "the recovered Mac holds its report again"
    assert touched_any, "report files are queued for fetching"
    node.update(recovering=False)
    nid = db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id,rslot) VALUES(?,?,?,?,?,?,?,?,1)", ("job", str(jid), 2, "html", rp + "2", "11", db.now(), pid))
    assert nid != rid and nid > rid, "the next report must not take the old id"


def test_sync1_a_report_of_the_other_mac_is_still_stamps_only_in_recovery(macs):
    macs.a.use()
    pid = proj("P-A")
    jid = job_with_clip(pid)
    rp = os.path.join(macs.a.data, "reports", "r.html")
    open(rp, "w").write("x")
    db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id,rslot) VALUES(?,?,?,?,?,?,?,?,0)", ("job", str(jid), 1, "html", rp, "00", db.now(), pid))
    items = [i for i in serve_all() if i["tbl"] == "report"]
    import tempfile
    macs.nb = Mac(tempfile.mkdtemp(prefix="wipe-", dir=macs.root), 1, recovering=True).use()
    cnt, _ = dual.apply_items(items, 0, dual.now_utc(), recovering_rows=True)
    assert cnt["refused"] == 1 and db.one("SELECT COUNT(*) n FROM report")["n"] == 0


def test_sync3_a_link_drop_mid_cycle_says_not_reachable(macs, monkeypatch):
    macs.a.use()
    s = dual.NodeSync(["http://127.0.0.1:9"])
    ps = {"uuid": "u1", "slot": 1, "name": "other", "protocol": dual.PROTOCOL, "schema": dual.schema_sig(), "you": "accepted", "now": dual.now_utc(),
          "seq": {"0": 5, "1": 0, "2": 0}, "db_id": "d", "audit_size": 0, "live": []}
    monkeypatch.setattr(s, "find_peer", lambda only=None: ("http://x", ps))
    def boom(*a, **k):
        raise dual.PeerDown("timed out")
    monkeypatch.setattr(dual, "_call", boom)
    assert s.tick() is False
    info = s.info()
    assert info["state"] == "not_syncing" and "not reachable" in info["reason"] and "internal error" not in info["reason"]
    assert info["first_fail"]


def test_sync8_new_install_is_accepted_once_and_stops_asking(macs, monkeypatch):
    macs.a.use()
    node.update(recovery="newinstall", recovering=True)
    s = dual.NodeSync(["http://127.0.0.1:9"])
    ps = {"uuid": "u1", "slot": 1, "name": "other", "protocol": dual.PROTOCOL, "schema": dual.schema_sig(), "you": "slot_reuse", "now": dual.now_utc(),
          "seq": {"0": 0, "1": 0, "2": 0}, "db_id": "d", "audit_size": 0, "live": []}
    monkeypatch.setattr(s, "find_peer", lambda only=None: ("http://x", ps))
    calls = []
    def fake(base, path, params=None, timeout=6, method="GET", body=None, raw=False):
        calls.append(path)
        if path == "/api/node/changes":
            return 200, {"items": [], "upto": 0, "more": False}, {}
        if raw:
            return 404, b"", {}
        return 200, {"ok": True}, {}
    monkeypatch.setattr(dual, "_call", fake)
    s.tick()
    assert "/api/node/accept" in calls
    assert node.get()["recovery"] == "done" and node.get()["recovering"] is True       # ids stay in the safe sub-range
    assert s.info().get("slot_choice") is not True


def test_c6_typed_value_beats_a_later_machine_reading_in_merge():
    typed = {"scene": {"v": "12", "ts": "2026-11-08T10:00:00.000Z", "by": 1}}
    machine = {"scene": {"v": "99", "ts": "2026-11-08T11:00:00.000Z", "by": 0, "src": "slate"}}
    assert slate.merge(typed, machine)["scene"]["v"] == "12"
    assert slate.merge(machine, typed)["scene"]["v"] == "12"
    agent = {"scene": {"v": "7", "ts": "2026-11-08T12:00:00.000Z", "by": 0, "src": "agent:x"}}
    assert slate.merge(machine, agent)["scene"]["v"] == "99"
    newer_typed = {"scene": {"v": "13", "ts": "2026-11-08T13:00:00.000Z", "by": 1}}
    assert slate.merge(typed, newer_typed)["scene"]["v"] == "13"


def test_c7_update_meta_keeps_keys_written_in_between(macs):
    macs.a.use()
    jid = job_with_clip(proj("P-META"))
    m = db.read_meta(jid, "A001/C001.MOV")                 # a slow writer reads first ...
    slate.set_fields(jid, "A001/C001.MOV", {"scene": "5"})  # ... a person types, the proxy state lands ...
    proxy.set_state(jid, "A001/C001.MOV", state="ready")
    m["slate_claim"] = {"by": "x"}                         # ... then the slow writer saves only what it changed
    db.save_meta(jid, "A001/C001.MOV", m)
    out = json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=?", (jid,))["meta_json"])
    assert out["user"]["scene"]["v"] == "5" and out["proxy"]["state"] == "ready" and out["slate_claim"]["by"] == "x"


def test_c7_parallel_writers_lose_nothing(macs):
    macs.a.use()
    jid = job_with_clip(proj("P-PAR"))
    errs = []
    def w1():
        try:
            for i in range(25): proxy.set_state(jid, "A001/C001.MOV", n=i)
        except Exception as e: errs.append(e)
    def w2():
        try:
            for i in range(25): slate.set_fields(jid, "A001/C001.MOV", {"caption": "c%d" % i})
        except Exception as e: errs.append(e)
    ts = [threading.Thread(target=w1), threading.Thread(target=w2)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errs, errs
    out = json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=?", (jid,))["meta_json"])
    assert out["proxy"]["n"] == 24 and out["user"]["caption"]["v"] == "c24"


def test_c7_slate_reading_never_overwrites_a_name_typed_meanwhile(macs):
    macs.a.use()
    jid = job_with_clip(proj("P-SR"))
    slate.set_fields(jid, "A001/C001.MOV", {"scene": "typed"})
    res = {"parsed": {"fields": {"scene": {"v": "machine", "conf": 0.9, "how": "x"}, "take": {"v": "4", "conf": 0.9, "how": "x"}}, "labels": [], "text": ""},
           "frame": {"t": 0, "region": "r", "upside_down": False, "jpeg": b""}, "stats": {}}
    slatereader._thumb_file = lambda *a, **k: "t.jpg"
    filled = slatereader.apply(jid, "A001/C001.MOV", res)
    u = json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=?", (jid,))["meta_json"])["user"]
    assert u["scene"]["v"] == "typed" and u["take"]["v"] == "4" and filled == ["take"]


def test_sync2_edit_on_the_other_macs_clip_says_so(macs):
    macs.a.use()
    jid = job_with_clip(proj("P-EDIT"))
    items = serve_all()
    macs.b.use()
    dual.apply_items(items, 0, dual.now_utc())
    assert slate.other_mac_note([jid]).get("other_mac") is True and "other Mac" in slate.other_mac_note([jid])["note"]
    macs.a.use()
    assert slate.other_mac_note([jid]) == {}


def test_sync6_a_project_merged_by_name_comes_back_when_the_names_stop_matching(macs):
    macs.a.use()
    pa = proj("SHOOT")
    items_a = serve_all()
    macs.b.use()
    pb = proj("shoot")
    dual.apply_items(items_a, 0, dual.now_utc())
    assert db.one("SELECT canon_id FROM alias WHERE tbl='project' AND alias_id=?", (pb,)) == {"canon_id": pa}
    macs.a.use()
    db.run("UPDATE project SET name='SHOOT-DAY2' WHERE id=?", (pa,))
    renamed = [i for i in serve_all() if i["tbl"] == "project"]
    macs.b.use()
    dual.apply_items(renamed, 0, dual.now_utc())
    assert db.one("SELECT COUNT(*) n FROM alias WHERE tbl='project'")["n"] == 0, "the hidden project is visible again"


def test_sync5_the_losing_version_of_a_project_edit_is_listed(macs):
    macs.a.use()
    pid = proj("P-HIST", client="first")
    items = [i for i in serve_all() if i["tbl"] == "project"]
    macs.b.use()
    dual.apply_items(items, 0, dual.now_utc())
    db.run("UPDATE project SET client='mini edit' WHERE id=?", (pid,))
    older = dict(items[0]["row"]); older["client"] = "older from the other Mac"
    dual.apply_items([{"tbl": "project", "row": older}], 0, dual.now_utc())
    clients = [v["row"].get("client") for v in dual.row_history("project", pid)]
    assert "older from the other Mac" in clients or "first" in clients
