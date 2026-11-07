"""Round 5: what the new page screens need from the server (library carries the slate fields, bulk set, clip-scope export, wildcard preview, live 'needs' list)."""
import json, os
import pytest
from helpers_lite import lite, seed, tech
from dit import api, db, export, live, slate
import server

CLIPS = [{"rel": "CLIPS/A001_C001.mov", "size": 10_000_000, "tech": tech(4.0, fps=25, reel="A001")},
         {"rel": "CLIPS/A001_C002.mov", "size": 8_000_000, "tech": tech(2.0, fps=24)},
         {"rel": "CLIPS/A001_C003.mov", "size": 6_000_000, "tech": tech(3.0, fps=25)}]


def test_library_carries_slate_fields_and_member_rels(lite):
    jid = seed(lite, CLIPS)
    slate.set_fields(jid, "CLIPS/A001_C001.mov", {"scene": "12", "rating": 4})
    lib = {c["rel"]: c for c in api.library()}
    c = lib["CLIPS/A001_C001.mov"]
    assert c["user"]["scene"]["v"] == "12" and c["user"]["rating"]["v"] == 4 and "by" in c["user"]["scene"] and c["user"]["scene"]["ts"]
    assert c["rels"] == ["CLIPS/A001_C001.mov"] and c["card"] == "A001" and c["project_id"] == lite.pid
    assert lib["CLIPS/A001_C002.mov"]["user"] == {}


def test_bulk_set_is_all_or_nothing(lite):
    jid = seed(lite, CLIPS)
    body = {"clips": [{"job_id": jid, "rel": c["rel"]} for c in CLIPS], "fields": {"scene": "7", "label": "Green", "flag": True}}
    r = server._clip_fields_bulk({}, body, None)
    assert r["n"] == 3 and all(u["scene"]["v"] == "7" for u in r["users"])
    bad = server._clip_fields_bulk({}, {"clips": [{"job_id": jid, "rel": CLIPS[0]["rel"]}, {"job_id": jid, "rel": "nope.mov"}], "fields": {"scene": "9"}}, None)
    assert bad[0] == 400
    assert slate.get(json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (jid, CLIPS[0]["rel"]))["meta_json"]), "scene") == "7"      # untouched
    with pytest.raises(ValueError):
        server._clip_fields_bulk({}, {"clips": [{"job_id": jid, "rel": CLIPS[0]["rel"]}], "fields": {"rating": 9}}, None)


def test_export_of_chosen_clips_only(lite, tmp_path):
    jid = seed(lite, CLIPS)
    r = export.run({"report": "clips", "format": "csv", "scope": {"kind": "clip", "clips": [{"job_id": jid, "rel": CLIPS[0]["rel"]}, {"job_id": jid, "rel": CLIPS[2]["rel"]}]}, "folder": str(tmp_path)})
    txt = open(r["files"][0]).read()
    assert "A001_C001" in txt and "A001_C003" in txt and "A001_C002" not in txt
    r2 = export.run({"report": "ale", "format": "ale", "scope": {"kind": "clip", "clips": [{"job_id": jid, "rel": CLIPS[0]["rel"]}, {"job_id": jid, "rel": CLIPS[2]["rel"]}]}, "folder": str(tmp_path)})
    assert "FPS\t25" in open(r2["files"][0]).read()                       # the 24 fps clip is not in the choice, so the rates are not mixed
    with pytest.raises(ValueError):
        export.run({"report": "ale", "format": "ale", "scope": {"kind": "job", "id": jid}, "folder": str(tmp_path)})       # 25 + 24 fps: refused until a project rate is chosen
    ok = export.run({"report": "ale", "format": "ale", "scope": {"kind": "job", "id": jid}, "folder": str(tmp_path), "ale": {"project_fps": 25}})
    assert ok["warnings"]
    with pytest.raises(ValueError):
        export.run({"report": "clips", "format": "csv", "scope": {"kind": "clip", "clips": []}, "folder": str(tmp_path)})


def test_wildcard_preview_uses_a_real_job_and_says_what_is_missing(lite):
    jid = seed(lite, CLIPS)
    slate.set_fields(jid, CLIPS[0]["rel"], {"scene": "12"})
    p = server._wc_preview({"template": "{project}/{day}_{date}/{scene}/{bin}"}, None, None)
    assert p["job"] == jid and p["path"].startswith("2026-11-TEST-R4/D01_2026-11-07/no-scene/") and p["missing"] and "1 of 3" in p["missing"][0]
    tok = {t["token"]: t for t in p["tokens"]}
    assert tok["scene"]["have"] == 1 and tok["scene"]["of"] == 3 and tok["project"]["example"] == "2026-11-TEST-R4"
    assert server._wc_preview({"template": "{nonsense}"}, None, None)["problems"]
    assert server._wc_preview({"template": ""}, None, None)["path"] is None


def test_live_snapshot_lists_mhl_errors_until_retried(lite):
    jid = seed(lite, CLIPS, job_state="mhl_error")
    live._needs_cache[0] = 0
    assert [n["id"] for n in live.needs()] == [jid]
    db.run("UPDATE job SET state='done' WHERE id=?", (jid,)); live._needs_cache[0] = 0
    assert live.needs() == []
