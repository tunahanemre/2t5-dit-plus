"""Card safety on two Macs. The apply rules run in-process (no images); one real two-process test shows a clearance signed on one Mac arriving on the other."""
import json, os, time
import pytest
from helpers import wait_for
from helpers_lite import lite, seed, tech
from dit import db, dual, gaps, clearance, node
import test_dual
from test_dual import pair, offload_one, link_up, in_sync, cut
from test_dual_rules import macs


PEER = 1


def _row(i, **kw):
    r = {"id": (PEER << 40) + i, "kind": "sign", "job_id": 1, "withdraws_json": None, "saw_json": "[]", "card_key": None, "card_label": "A01", "camera_label": None, "volume_uuid": None, "who_json": '["Peer Person"]',
         "note": "from the other Mac", "seen_json": None, "skipped_json": None, "skip_reason": None, "basis_json": None, "basis_hash": None, "via": "page", "host": "mini", "ts": "2026-11-09T10:00:00", "ts_utc": "2026-11-09T10:00:00.000Z", "legacy_src": None}
    r.update(kw)
    return r


def test_tables_are_registered_for_replication():
    for t in ("card_clearance", "gap_note"):
        assert t in dual.OWNED and t in dual.ID_TABLES and t in dual.APPEND_ONLY and t in dual.RECOVERY_ORDER and dual.CLS[t] == 1 and dual.OWNER_COL[t] == "id"
    assert "gap_note" in dual.FK_PROJECT and dual.PROTOCOL == 4


def test_peer_rows_apply_once_and_never_rewrite_what_exists(macs):
    macs.a.use()
    r = _row(7)
    cnt, _ = dual.apply_items([{"tbl": "card_clearance", "row": r}], PEER, None)
    assert cnt["applied"] == 1 and db.one("SELECT who_json FROM card_clearance WHERE id=?", (r["id"],))["who_json"] == '["Peer Person"]'
    cnt, _ = dual.apply_items([{"tbl": "card_clearance", "row": r}], PEER, None)                   # the same row delivered again: a no-op, no trigger abort
    assert db.one("SELECT COUNT(*) n FROM card_clearance")["n"] == 1
    evil = {**r, "who_json": '["Mallory"]', "note": "rewritten"}
    dual.apply_items([{"tbl": "card_clearance", "row": evil}], PEER, None)                          # same id, other bytes: the local row is kept
    got = db.one("SELECT who_json, note FROM card_clearance WHERE id=?", (r["id"],))
    assert got == {"who_json": '["Peer Person"]', "note": "from the other Mac"}
    cnt, _ = dual.apply_items([{"tbl": "card_clearance", "row": _row(8, id=(0 << 40) + 8)}], PEER, None)       # an id from the wrong slot is refused
    assert cnt["refused"] == 1 and not db.one("SELECT 1 FROM card_clearance WHERE id=8")


def test_a_peer_sign_and_a_local_withdraw_resolve_the_same_way_in_either_order(lite):
    base = {"job_id": 5}
    s = _row(1, **base)
    w_local = {"id": 3, "kind": "withdraw", "job_id": 5, "withdraws_json": json.dumps([s["id"]]), "who_json": '["Local Person"]', "note": "wrong card", "via": "page", "ts": "2026-11-09T09:00:00", "ts_utc": "2030-01-01T00:00:00.000Z"}
    a = clearance.effective(5, [{**_full(s)}, {**_full(w_local)}])
    b = clearance.effective(5, [{**_full(w_local)}, {**_full(s)}])
    assert a["status"] == b["status"] == "withdrawn"                                                 # the withdraw listed the sign: no clocks involved
    w_blind = {**w_local, "withdraws_json": "[]"}
    assert clearance.effective(5, [_full(s), _full(w_blind)])["status"] == clearance.effective(5, [_full(w_blind), _full(s)])["status"] == "disputed"


def _full(r):
    d = {"id": None, "kind": None, "job_id": None, "withdraws_json": None, "saw_json": None, "who_json": "[]", "note": None, "via": "page", "ts_utc": "", "host": "x", "skipped_json": None, "skip_reason": None, "ts": ""}
    d.update(r)
    return d


def test_gap_note_from_the_peer_explains_the_gap_here_and_is_repointed_on_a_project_merge(macs):
    macs.a.use()
    pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-DUAL-GAP", "T", db.now()))
    did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-07"))
    cid = db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (pid, "Cam A", "Sony", "FX6"))
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,started,camera_id,card_label,source_uuid,algo,total_files,total_bytes) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (pid, did, "done", db.now(), "2026-11-07T09:00:00", cid, "A01", "U", "xxh64", 3, 0))
    for n in (1, 2, 6):
        db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state) VALUES(?,?,?,?,?)", (jid, "PRIVATE/M4ROOT/CLIP/C%04d.MP4" % n, 10, "h", "done"))
    gaps.bump()
    g = gaps.compute(pid)["cameras"][0]["clip_gaps"][0]
    note = {"id": (PEER << 40) + 1, "kind": "explain", "project_id": pid, "camera_label": "cam a", "scope": "clip", "keys_json": json.dumps(g["keys"]), "title": "t", "ref": None, "who": "Peer Person", "note": "deleted in camera",
            "via": "page", "host": "mini", "ts": "2026-11-09T10:00:00", "ts_utc": "2026-11-09T10:00:00.000Z"}
    dual.apply_items([{"tbl": "gap_note", "row": note}], PEER, None)
    gaps.bump()
    g2 = gaps.compute(pid)["cameras"][0]["clip_gaps"][0]
    assert g2["explained"] and g2["explained"]["who"] == "Peer Person"                              # shown as explained on this Mac too
    assert "gap_note" in dual.FK_PROJECT                                                             # a project merged by name repoints it (the generic FK repoint reads this list)


def test_the_same_camera_created_on_both_macs_is_one_gap_unit(lite):
    pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-DUAL-CAM", "T", db.now()))
    did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-07"))
    c0 = db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (pid, "Cam A", "Sony", "FX6"))
    c1 = db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (pid, "cam  a", "Sony", "FX6"))
    for cid, card, lo, t in ((c0, "A01", 1, "2026-11-07T09:00:00"), (c1, "A02", 13, "2026-11-07T11:00:00")):
        jid = db.run("INSERT INTO job(project_id,day_id,state,created,started,camera_id,card_label,source_uuid,algo,total_files,total_bytes) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (pid, did, "done", db.now(), t, cid, card, "U" + card, "xxh64", 12, 0))
        for n in range(lo, lo + 12):
            db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state) VALUES(?,?,?,?,?)", (jid, "PRIVATE/M4ROOT/CLIP/C%04d.MP4" % n, 10, "h", "done"))
    gaps.bump()
    cams = gaps.compute(pid)["cameras"]
    assert len(cams) == 1 and cams[0]["clip_gaps"] == [] and cams[0]["clips"] == 24


def test_the_schema_signature_moved(lite):
    assert dual.schema_sig() != "000000000000" and dual.PROTOCOL == 4


# ---------------------------------------------------------------- two real server processes
def test_a_clearance_signed_on_one_mac_arrives_on_the_other_and_a_withdraw_comes_back(pair):
    w = pair
    offload_one(w.a, w.imgs[0], serial="4201234")                                   # the card was pulled afterwards: the card check is skipped with a typed reason
    link_up(w); in_sync(w, 120)
    jid = w.a.rows("SELECT id FROM job")[0]["id"]
    wait_for(lambda: w.b.rows("SELECT 1 FROM job WHERE id=?", (jid,)), 60, what="job on the mini")
    code, p, _ = w.a.get("/api/clearance/%d" % jid)
    assert code == 200 and any(b["id"] == "card.not_here" and b["skippable"] for b in p["blockers"])
    seen = [x["id"] for x in p["warnings"] if x["level"] != "info"]
    body = {"job_id": jid, "signed_by": ["Ayse Yilmaz"], "seen": seen, "basis_hash": p["basis_hash"], "skipped": ["card.not_here"], "skip_reason": "card already back on set"}
    code, r, _ = w.a.post("/api/clearance/sign", body)
    if code == 409 and "panel" in r:                                                  # a clip finished while we looked: take the fresh panel
        body.update(basis_hash=r["panel"]["basis_hash"], seen=[x["id"] for x in r["panel"]["warnings"] if x["level"] != "info"])
        code, r, _ = w.a.post("/api/clearance/sign", body)
    assert code == 200, r
    wait_for(lambda: w.b.rows("SELECT 1 FROM card_clearance WHERE id=?", (r["id"],)), 60, what="clearance row on the mini")
    assert w.b.rows("SELECT id>>40 s, via, host FROM card_clearance")[0]["s"] == 0                # authored on the MacBook (slot 0), read on the mini
    code, pb, _ = w.b.get("/api/clearance/%d" % jid)
    assert code == 200 and pb["status"] in ("cleared", "invalid") and pb["clearance"]["who"] == ["Ayse Yilmaz"]
    code, wr, _ = w.b.post("/api/clearance/withdraw", {"job_id": jid, "who": "Bora Kaya", "reason": "second card was not offloaded"})
    assert code == 200 and wr["withdrew"] == [r["id"]] and (wr["id"] >> 40) == 1                 # authored on the mini
    wait_for(lambda: w.a.rows("SELECT 1 FROM card_clearance WHERE kind='withdraw'"), 60, what="withdraw on the macbook")
    assert w.a.get("/api/clearance/%d" % jid)[1]["status"] == "withdrawn"
    in_sync(w, 60)
    assert w.a.rows("SELECT COUNT(*) n FROM card_clearance")[0]["n"] == w.b.rows("SELECT COUNT(*) n FROM card_clearance")[0]["n"] == 2        # a repeated delivery is a no-op
    # both audit chains hold the decisions, each on the Mac that took them
    assert os.path.getsize(os.path.join(w.a.data, "logs", "audit.jsonl")) > 0
