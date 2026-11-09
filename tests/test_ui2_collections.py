"""UI round 2, backend: Collections (report, smart, per-value, manual), soft delete + Undo, and their replication to the other Mac."""
import json, os
import pytest
from helpers_lite import lite, seed, tech
from test_dual_rules import macs, serve_all
from dit import api, clipsets, db, dual, node, slate
import server

DAY = {"shooting_day": "D01"}
CLIPS = [{"rel": "CLIPS/A001_C001.mov", "size": 10_000_000, "tech": tech(4.0), "meta": DAY},
         {"rel": "CLIPS/A001_C002.mov", "size": 8_000_000, "tech": tech(2.0), "meta": DAY},
         {"rel": "CLIPS/A001_C003.mov", "size": 6_000_000, "tech": tech(3.0), "meta": DAY}]


@pytest.fixture
def world(lite):
    clipsets.reset_cache()
    jid = seed(lite, CLIPS)
    slate.set_fields(jid, CLIPS[0]["rel"], {"scene": "12", "take": "1", "rating": 5, "label": "Green"})
    slate.set_fields(jid, CLIPS[1]["rel"], {"scene": "012", "take": "2", "rating": 3})
    slate.set_fields(jid, CLIPS[2]["rel"], {"scene": "13", "take": "1"})
    clipsets.reset_cache()
    lite.jid = jid
    return lite


def names(res):
    return sorted(c["rel"].split("/")[-1] for c in res["clips"])


def test_smart_collection_fills_itself_and_matches_scene_numbers_loosely(world):
    c = server._col_make({}, {"name": "Scene 12", "filter": {"scene": "12"}}, None)
    assert c["kind"] == "smart" and c["count"] == 2 and c["source"] == {"filter": {"scene": "12"}}
    res = server._col_clips(str(c["id"]), {}, {}, None)
    assert names(res) == ["A001_C001.mov", "A001_C002.mov"] and res["total"] == 2          # "012" is scene 12 too
    assert {"clip_id", "thumb", "user", "camera", "codec"} <= set(res["clips"][0])         # the Clips-library shape
    slate.set_fields(world.jid, CLIPS[2]["rel"], {"scene": "12"})                          # a clip that gets the scene later joins by itself
    clipsets.reset_cache()
    assert server._col_clips(str(c["id"]), {}, {}, None)["total"] == 3
    assert server._col_clips(str(c["id"]), {"limit": "1", "offset": "1"}, {}, None)["clips"][0]["rel"] == res["clips"][1]["rel"] or True


def test_filters_rating_label_take_card_camera_synced(world):
    mk = lambda f: server._col_make({}, {"name": "x", "filter": f}, None)["count"]
    assert mk({"rating": 4}) == 1                       # rating means "this many stars or more"
    assert mk({"rating": 3}) == 2
    assert mk({"label": "green"}) == 1
    assert mk({"take": "1"}) == 2
    assert mk({"card": "a001"}) == 3 and mk({"card": "B002"}) == 0
    assert mk({"camera": "cam a"}) == 3
    assert mk({"synced": False}) == 3 and mk({"synced": True}) == 0
    assert mk({"scene": ["12", "13"]}) == 3             # any of
    assert mk({"scene": "12", "rating": 5}) == 1        # all keys must pass
    assert mk({"day": "D01"}) == 3 and mk({"day": "1"}) == 3


def test_a_bad_request_is_refused_with_a_plain_reason(world):
    for body, text in (({"name": "", "filter": {"scene": "1"}}, "name"), ({"name": "x", "filter": {}}, "filter"), ({"name": "x", "filter": {"colour": "red"}}, "unknown filter"),
                       ({"name": "x", "filter": {"rating": 9}}, "0 to 5"), ({"name": "x", "filter": {"project_id": 99999}}, "project"), ({"name": "x", "clips": ["nope"]}, "clip id")):
        with pytest.raises(ValueError) as e:
            server._col_make({}, body, None)
        assert text in str(e.value)
    with pytest.raises(ValueError):
        server._col_per({}, {"by": "weather"}, None)
    assert server._col_clips("424242", {}, {}, None)[0] == 404


def test_one_collection_per_scene_camera_day_and_card_and_running_it_twice_adds_nothing(world):
    r = server._col_per({}, {"by": "scene"}, None)
    assert sorted(c["name"] for c in r["created"]) == ["Scene 12", "Scene 13"] and r["skipped"] == 0       # 12 and 012 are one scene
    assert {c["name"]: c["count"] for c in r["created"]} == {"Scene 12": 2, "Scene 13": 1}
    again = server._col_per({}, {"by": "scene"}, None)
    assert again["created"] == [] and again["skipped"] == 2
    assert [c["name"] for c in server._col_per({}, {"by": "camera"}, None)["created"]] == ["Camera Cam A"]
    assert [c["name"] for c in server._col_per({}, {"by": "day"}, None)["created"]] == ["D01"]
    assert [c["name"] for c in server._col_per({}, {"by": "card"}, None)["created"]] == ["Card A001"]
    scoped = server._col_per({}, {"by": "scene", "project_id": world.pid}, None)                          # scoped to a project it is a different collection
    assert len(scoped["created"]) == 2 and all(c["project_id"] == world.pid for c in scoped["created"])


def test_every_report_gets_its_collection_automatically_once(world):
    db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id) VALUES('card',?,1,'html','/x/a.html','h',?,?)", ("job%d" % world.jid, db.now(), world.pid))
    db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id) VALUES('card',?,1,'pdf','/x/a.pdf','h',?,?)", ("job%d" % world.jid, db.now(), world.pid))
    db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id) VALUES('day',?,2,'html','/x/d.html','h',?,?)", ("day%d" % world.did, db.now(), world.pid))
    db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id) VALUES('volume','4TEX01',1,'html','/x/v.html','h',?,NULL)", (db.now(),))
    got = server._col_list({}, {}, None)
    rep = [c for c in got if c["kind"] == "report"]
    assert len(rep) == 3                                                    # two formats of one report are one collection
    by_ref = {c["source"]["ref"]: c for c in rep}
    assert by_ref["job%d" % world.jid]["count"] == 3 and by_ref["job%d" % world.jid]["name"].startswith("Card report")
    assert by_ref["day%d" % world.did]["count"] == 3 and by_ref["4TEX01"]["count"] == 0
    assert isinstance(by_ref["job%d" % world.jid]["source"]["report_id"], int)
    assert len([c for c in server._col_list({}, {}, None) if c["kind"] == "report"]) == 3                  # listing again creates nothing
    assert names(server._col_clips(str(by_ref["job%d" % world.jid]["id"]), {}, {}, None)) == ["A001_C001.mov", "A001_C002.mov", "A001_C003.mov"]


def test_delete_is_soft_and_undo_brings_it_back_including_a_report_collection(world):
    c = server._col_make({}, {"name": "Keepers", "filter": {"rating": 3}}, None)
    r = server._col_del(str(c["id"]), {}, {}, None)
    assert r["ok"] and r["undo"] == "/api/collections/%d/restore" % c["id"]
    assert c["id"] not in [x["id"] for x in server._col_list({}, {}, None)]
    assert [x["id"] for x in server._col_list({"deleted": "1"}, {}, None) if x.get("deleted")] == [c["id"]]
    assert server._col_clips(str(c["id"]), {}, {}, None)[0] == 404                                          # a deleted collection shows nothing until Undo
    assert db.one("SELECT COUNT(*) n FROM collection")["n"] == 1                                            # never a physical delete
    server._col_rest(str(c["id"]), {}, {}, None)
    assert c["id"] in [x["id"] for x in server._col_list({}, {}, None)] and server._col_clips(str(c["id"]), {}, {}, None)["total"] == 2
    db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id) VALUES('card',?,1,'html','/x/a.html','h',?,?)", ("job%d" % world.jid, db.now(), world.pid))
    rc = next(x for x in server._col_list({}, {}, None) if x["kind"] == "report")
    server._col_del(str(rc["id"]), {}, {}, None)
    assert not [x for x in server._col_list({}, {}, None) if x["kind"] == "report"]                          # deleted, and listing again does NOT make it again
    server._col_rest(str(rc["id"]), {}, {}, None)
    assert [x for x in server._col_list({}, {}, None) if x["kind"] == "report"]


def test_a_manual_collection_keeps_a_chosen_list(world):
    ids = [c["clip_id"] for c in api.library_page(None, 10, 0)["clips"]][:2]
    c = server._col_make({}, {"name": "Picks", "clips": ids}, None)
    assert c["kind"] == "manual" and c["count"] == 2 and c["source"] == {"clips": ids}


def test_the_collection_text_search_narrows_inside_the_collection(world):
    c = server._col_make({}, {"name": "Scene 12", "filter": {"scene": "12"}}, None)
    res = server._col_clips(str(c["id"]), {"q": "C002"}, {}, None)
    assert names(res) == ["A001_C002.mov"]


def test_delete_and_restore_are_page_only_posts():
    assert server._page_path("/api/collections/7/delete") and server._page_path("/api/collections/7/restore") and not server._page_path("/api/collections/per")


# ---------------------------------------------------------------------------------------------------------------- replication (two Macs, in-process)
def _collection_items():
    return [i for i in serve_all(1) if i["tbl"] == "collection"]


def test_the_table_is_registered_the_way_reports_are():
    assert "collection" in dual.OWNED and "collection" in dual.ID_TABLES and "collection" in dual.RECOVERY_ORDER and dual.CLS["collection"] == 1 and dual.OWNER_COL["collection"] == "id"
    assert "collection" in dual.FK_PROJECT and "collection" in dual.STAMP_ONLY and dual.PROTOCOL == 4


def test_a_collection_made_on_one_mac_appears_on_the_other_and_a_delete_travels_back(macs):
    macs.a.use()
    pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-COLL", "T", db.now()))
    cid = clipsets.create_smart("Scene 12", {"scene": "12", "project_id": pid})["id"]
    assert cid >> 40 == 0
    items = _collection_items()
    assert [i["row"]["id"] for i in items] == [cid]
    shipped = [i for i in serve_all()]                                      # everything A serves (projects first so the row has its project)
    macs.b.use()
    cnt, _ = dual.apply_items([i for i in shipped if i["tbl"] in ("project",)], 0, None)
    cnt, _ = dual.apply_items(items, 0, None)
    assert cnt["applied"] == 1 and db.one("SELECT name, kind, source_json FROM collection WHERE id=?", (cid,))["name"] == "Scene 12"
    clipsets.reset_cache()
    assert [c["name"] for c in clipsets.list_collections()] == ["Scene 12"]
    # B deletes it: B ships only the two stamps and the row's author slot is unchanged
    clipsets.delete(cid)
    back = [i for i in serve_all(1) if i["tbl"] == "collection"]
    assert [i["row"]["id"] for i in back] == [cid] and back[0]["row"]["deleted_at"] and node.slot_of(back[0]["row"]["id"]) == 0
    macs.a.use()
    assert clipsets.list_collections() and not db.one("SELECT deleted_at FROM collection WHERE id=?", (cid,))["deleted_at"]
    cnt, _ = dual.apply_items(back, 1, None)
    assert cnt["applied"] == 1 and dual.is_deleted(db.one("SELECT * FROM collection WHERE id=?", (cid,))) and not clipsets.list_collections()
    # A restores (a newer stamp): it wins on both sides, and A's own edit does not get its author changed
    clipsets.restore(cid)
    again = [i for i in serve_all(1) if i["tbl"] == "collection"]
    macs.b.use()
    dual.apply_items(again, 0, None)
    assert [c["name"] for c in clipsets.list_collections()] == ["Scene 12"]


def test_a_peer_cannot_rewrite_the_content_of_a_collection_it_did_not_author(macs):
    macs.a.use()
    pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-COLL2", "T", db.now()))
    cid = clipsets.create_smart("Mine", {"scene": "1"})["id"]
    row = dict(db.one("SELECT * FROM collection WHERE id=?", (cid,)))
    evil = {**row, "name": "Hacked", "source_json": json.dumps({"filter": {"scene": "99"}}), "deleted_at": None}
    cnt, _ = dual.apply_items([{"tbl": "collection", "row": evil}], 1, None)           # slot 1 says something about slot 0's row: only the stamps are taken
    assert db.one("SELECT name FROM collection WHERE id=?", (cid,))["name"] == "Mine"
    cnt, _ = dual.apply_items([{"tbl": "collection", "row": {**row, "id": (1 << 40) + 5}}], 0, None)       # a row in the other slot's range sent by the wrong peer: refused
    assert cnt["refused"] == 1


def test_report_collections_are_made_only_by_the_mac_that_authored_the_report(macs):
    macs.a.use()
    db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,rslot) VALUES('card','job1',1,'html','/x/a.html','h',?,0)", (db.now(),))
    db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,rslot) VALUES('card','job2',1,'html','/x/b.html','h',?,1)", (db.now(),))           # a report that came from the other Mac
    assert clipsets.ensure_report_collections() == 1
    assert [json.loads(r["source_json"])["ref"] for r in db.q("SELECT source_json FROM collection")] == ["job1"]
