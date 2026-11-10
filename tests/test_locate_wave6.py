"""Wave 6 hardening tests: setup pinning & .ready marker, path_disallowed guards, box/phrase sanitization, sync validation & purge_spec rejection,
HTTP security gates (/api/settings, /api/locate/doctor, /api/locate/settings RO redaction, /api/locate/changes forged X-DIT-Slot), purge PLAN tables,
report dedupe / basename disambiguation / <1% coverage / quick auto-refresh guard, and NLE multicam xmeml + wrapped ASCII EDL keywords."""
import hashlib
import io
import json
import os
import urllib.error
import urllib.request

import pytest

import server
from locate_fix import lw   # noqa: F401
from dit import clipsets, config, db, dual, guard, locate, locate_frames as F, locate_report as R, locate_setup as LS, locate_store as S, locate_sync as Y, locate_vocab as V, nle, node, purge, role


def _http(port, method, path, body=None, headers=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (port, path),
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers=h,
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def test_setup_pins_revision_checks_sha_and_requires_ready_marker(lw, monkeypatch):
    assert len(LS.MODEL_REV) == 40 and set(LS.PINNED_SHAS) == {"model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors"}
    assert "license" in LS.NEED_MODEL["line"] and "licence" not in LS.NEED_MODEL["line"]

    # Managed venv python requires .ready marker; external python requires executable file only
    venv_py = LS.app_dir("venv", "bin", "python")
    os.makedirs(os.path.dirname(venv_py), exist_ok=True)
    with open(venv_py, "w") as f:
        f.write("#!/bin/sh\nexit 0\n")
    os.chmod(venv_py, 0o755)
    assert LS.python_ready(venv_py) is False
    with open(LS.app_dir("venv", ".ready"), "w") as f:
        f.write("ok\n")
    assert LS.python_ready(venv_py) is True

    # Path traversal in model file list is rejected before any download
    monkeypatch.setitem(LS.HOOKS, "json", lambda url: {"siblings": [{"rfilename": "../escape.bin", "size": 10}]})
    dest, why = LS.download_model(lambda *a: None)
    assert dest is None and "unsafe path" in why

    # Missing pinned safetensors in real mode is rejected
    monkeypatch.setitem(LS.HOOKS, "json", lambda url: {"siblings": [{"rfilename": "config.json", "size": 4}]})
    monkeypatch.setitem(LS.HOOKS, "file", None)
    dest, why = LS.download_model(lambda *a: None)
    assert dest is None and "incomplete" in why

    # _download rejects SHA-256 mismatch and wipes the corrupt .part payload
    payload = b"good-bytes"
    wrong_sha = hashlib.sha256(b"other-bytes").hexdigest()

    class FakeResp(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.close()

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=60: FakeResp(payload))
    out_file = os.path.join(lw.root, "weights.safetensors")
    with pytest.raises(ValueError, match="checksum mismatch"):
        LS._download("https://example.invalid/weights", out_file, lambda n: None, expected_size=len(payload), expected_sha=wrong_sha)
    assert not os.path.exists(out_file) and os.path.getsize(out_file + ".part") == 0

    # Sanitized pip progress strips raw pip commands and [notice] lines
    seen_lines = []

    def fake_run(argv, on_line=None, timeout=3600):
        if "-m" in argv and "venv" in argv:
            return 0, ""
        if "pip" in argv:
            if on_line:
                on_line("[notice] To update, run: pip install --upgrade pip")
                on_line("Collecting einops")
            return 0, ""
        return 0, ""

    monkeypatch.setattr(LS, "find_system_python", lambda: venv_py)
    monkeypatch.setitem(LS.HOOKS, "run", fake_run)
    py_out, err = LS.build_python(seen_lines.append)
    assert err is None and py_out == venv_py and seen_lines == ["Collecting einops"]


def test_path_disallowed_blocks_cards_and_off_limits_volumes_but_allows_normal_copies(lw, monkeypatch):
    normal = os.path.join(lw.root, "normal_copy")
    os.makedirs(normal, exist_ok=True)
    assert F.path_disallowed(normal) is False

    card_dir = os.path.join(lw.root, "card_like")
    os.makedirs(card_dir, exist_ok=True)
    with open(os.path.join(card_dir, config.CARD_ID_FILE), "w") as f:
        f.write("{}")
    assert F.path_disallowed(card_dir) is True

    fake_vols = os.path.join(lw.root, "Volumes")
    off_vol = os.path.join(fake_vols, "OFF_LIMITS_DISK", "clip_folder")
    ok_vol = os.path.join(fake_vols, "BACKUP_DISK", "clip_folder")
    os.makedirs(off_vol, exist_ok=True)
    os.makedirs(ok_vol, exist_ok=True)
    monkeypatch.setattr(config, "VOLUMES", fake_vols)
    monkeypatch.setattr(guard, "excluded_name", lambda name, include_ignore=True: name == "OFF_LIMITS_DISK")
    assert F.path_disallowed(off_vol) is True
    assert F.path_disallowed(ok_vol) is False


def test_vocab_and_box_sanitization_and_same_error_ref_exclusion(lw):
    assert V.clean_phrase("red, car\x07\n") == "red car"
    # Non-strict clamps coords and drops OFF_LABELS; strict rejects malformed/out-of-range
    parsed = S.parse_boxes([["car", -5, 10, 1200, 500], ["gray card", 10, 10, 50, 50], ["slate", 1, 2, 3, 4]], strict=False)
    assert parsed == [["car", 0, 10, 1000, 500]]
    with pytest.raises(ValueError):
        S.parse_boxes([["car", -1, 10, 200, 300]], strict=True)
    assert S.parse_boxes([["gray card", 10, 10, 50, 50], ["person", 10, 20, 100, 200]], strict=True) == [["person", 10, 20, 100, 200]]

    # A 'same' frame pointing at a ref_ms whose only unit is an 'error' does not inflate coverage or of_frames
    j, r = lw.add_clip(dur=3.0)
    rid = S.start_run(j, r, {"labels": "basic", "every_s": 1.0, "dedupe": True}, "eng1", 3.0, 3)
    ts, _head = S.times_of(S.get_run(rid))
    S.put_unit(rid, j, r, ts[0], "B", "analyzed", boxes=[])
    S.put_unit(rid, j, r, ts[0], "A", "analyzed", boxes=[["person", 10, 10, 200, 200]])
    S.put_unit(rid, j, r, ts[1], "B", "error", err="timeout")
    S.put_unit(rid, j, r, ts[1], "A", "error", err="timeout")
    S.put_unit(rid, j, r, ts[2], "*", "same", ref_ms=ts[1])
    S.rebuild_tags(j, r)
    st = S.stats(S.get_run(rid))
    assert st["covered"] == 1 and st["skipped"] == 0 and st["pct"] < 100.0
    tags = db.q("SELECT label, frames, of_frames FROM locate_tag WHERE job_id=? AND rel=?", (j, r))
    assert tags == [{"label": "person", "frames": 1, "of_frames": 1}]


def test_sync_apply_items_rejects_purged_jobs_and_malformed_payloads(lw):
    db.set_setting("purge_spec", {"jobs": {"99": "2026-11-10T00:00:00"}})
    good_opts = json.dumps({"labels": "basic", "every_s": 2, "dedupe": True})
    items = [
        {"t": "run", "row": {"run_id": "r-purged", "job_id": 99, "rel": "B001/C1.mp4", "slot": 1, "engine": "e", "opts": good_opts, "quick": 0, "explicit": 0, "frames_total": 2, "dur_ms": 2000, "n_all": 2, "ts": "2026-11-10", "seq": 1}},
        {"t": "run", "row": {"run_id": "r-badopts", "job_id": 1, "rel": "B001/C1.mp4", "slot": 1, "engine": "e", "opts": json.dumps({"labels": "bogus"}), "quick": 0, "explicit": 0, "frames_total": 2, "dur_ms": 2000, "n_all": 2, "ts": "2026-11-10", "seq": 2}},
        {"t": "run", "row": {"run_id": "r-ok", "job_id": 1, "rel": "B001/C1.mp4", "slot": 1, "engine": "e", "opts": good_opts, "quick": 0, "explicit": 0, "frames_total": 2, "dur_ms": 2000, "n_all": 2, "ts": "2026-11-10", "seq": 3}},
        {"t": "frame", "row": {"run_id": "r-ok", "t_ms": 0, "grp": "A", "job_id": 1, "rel": "B001/C1.mp4", "slot": 1, "kind": "analyzed", "ref_ms": None, "boxes": json.dumps([["car", -50, 0, 100, 100]]), "tries": 1, "err": None, "seconds": 0.5, "seq": 4}},
        {"t": "frame", "row": {"run_id": "r-ok", "t_ms": 500, "grp": "A", "job_id": 1, "rel": "B001/C1.mp4", "slot": 1, "kind": "analyzed", "ref_ms": None, "boxes": json.dumps([["car", 10, 20, 300, 400]]), "tries": 1, "err": None, "seconds": 0.5, "seq": 5}},
    ]
    applied, refused, touched = Y.apply_items(items, expect_slot=1)
    assert applied == 2 and refused == 3 and touched == {(1, "B001/C1.mp4")}


def test_http_security_gates_settings_doctor_ro_redaction_and_changes_slot(lw, monkeypatch):
    class StubHub:
        running = {}
        vols = {}

    monkeypatch.setattr(server, "HUB", StubHub())
    monkeypatch.setattr(server, "READY", True)
    role.reset_cache()
    role.seed("primary")
    db.set_setting("locate_model_dir", lw.model)
    db.set_setting("locate_worker_python", "/usr/bin/python3")

    rw = server.serve("127.0.0.1", 0, server.Handler)
    ro = server.serve("127.0.0.1", 0, server.RO)
    try:
        p_rw, p_ro = rw.server_address[1], ro.server_address[1]
        # 1. Generic /api/settings refuses locate_* keys
        st, j = _http(p_rw, "POST", "/api/settings", {"locate_worker_cmd": ["/bin/echo"]})
        assert st == 400 and "/api/locate/settings" in j["error"]

        # 2. /api/locate/doctor refuses read-only listener and cross-site requests, allows same-origin loopback
        assert _http(p_ro, "GET", "/api/locate/doctor")[0] == 403
        assert _http(p_rw, "GET", "/api/locate/doctor", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
        st_doc, j_doc = _http(p_rw, "GET", "/api/locate/doctor", headers={"Sec-Fetch-Site": "same-origin"})
        assert st_doc == 200 and "model" in j_doc

        # 3. /api/locate/settings redacts host paths on the read-only listener
        st_s1, j_s1 = _http(p_rw, "GET", "/api/locate/settings")
        st_s2, j_s2 = _http(p_ro, "GET", "/api/locate/settings")
        assert st_s1 == 200 and j_s1["model"]["dir"] == lw.model
        assert st_s2 == 200 and j_s2["model"]["dir"] == "" and j_s2["model"]["python"] == ""

        # 4. /api/locate/changes in legacy bearer mode ignores forged X-DIT-Slot header
        node.seed(0, name="NodeZero", peer=None, recovering=False)
        dual.migrate()
        monkeypatch.setattr(role, "role", lambda: "node")
        monkeypatch.setattr(role, "token", lambda: "pair-secret-token")
        # Slot 0 holds a row authored by slot 2; peer in a 2-node bearer pair is slot 1, so forging X-DIT-Slot: 2 must be refused (403)
        db.run(
            "INSERT INTO locate_run(run_id,job_id,rel,slot,engine,opts,quick,explicit,frames_total,dur_ms,n_all,ts,seq) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("r-slot2", 1, "B001/C1.mp4", 2, "e", "{}", 0, 0, 1, 1000, 1, "2026-11-10", 1),
        )
        st_ch, _ = _http(p_rw, "GET", "/api/locate/changes?author=2", headers={"Authorization": "Bearer pair-secret-token", "X-DIT-Slot": "2"})
        assert st_ch == 403
    finally:
        rw.shutdown()
        ro.shutdown()


def test_purge_plan_cleans_all_locate_tables(lw):
    plan_tables = {t for t, _w in purge.PLAN}
    assert {"locate_fail", "locate_frame", "locate_run", "locate_tag", "locate_clip", "locate_queue", "locate_clip_fail", "locate_project_opt"} <= plan_tables
    node.seed(0, name="NodeZero", peer=None, recovering=False)
    dual.migrate()
    created = "2026-11-10T12:00:00"
    db.run("INSERT INTO project(id,name,client,created,status,deleted_at,deleted_by) VALUES(?,?,?,?,?,?,?)", (5, "2026-11-PURGE-TEST", "C", created, "deleted", created, "owner"))
    j, r = lw.add_clip(project_id=5, dur=2.0)
    db.run("INSERT INTO locate_project_opt(project_id,opts,ts) VALUES(?,?,?)", (5, "{}", created))
    rid = S.start_run(j, r, {"labels": "basic", "every_s": 1.0, "dedupe": True}, "eng1", 2.0, 2)
    S.put_unit(rid, j, r, 0, "A", "analyzed", boxes=[["car", 10, 10, 100, 100]])
    S.enqueue(j, r)
    out = purge.purge({5: created}, include_live=False)
    assert any(p["id"] == 5 for p in out["projects"])
    for tbl in ("locate_run", "locate_frame", "locate_tag", "locate_clip", "locate_queue", "locate_project_opt"):
        assert db.one("SELECT COUNT(*) n FROM %s" % tbl)["n"] == 0, tbl


def test_reports_dedupe_cards_disambiguate_basenames_gate_collections_and_wrap_edl(lw, monkeypatch):
    db.run("INSERT INTO project(id,name,client,created,status) VALUES(1,'2026-11-RPT-TEST','C',?,'active')", (db.now(),))
    db.run("INSERT INTO shoot_day(id,project_id,n,date,status) VALUES(1,1,1,'2026-11-10','open')")
    # Two jobs with identical source_uuid (re-offloaded card) + a third job with a different card but same clip basename C001.mp4
    j1, r1 = lw.add_clip(rel="B01/C001.mp4", dur=1000.0, job_id=10, project_id=1, files=False)
    j2, r2 = lw.add_clip(rel="B01/C001.mp4", dur=1000.0, job_id=11, project_id=1, files=False)
    j3, r3 = lw.add_clip(rel="B02/C001.mp4", dur=2.0, job_id=12, project_id=1, files=True)
    db.run("UPDATE job SET source_uuid='dup-card-uuid', card_label='B01' WHERE id IN (10, 11)")
    db.run("UPDATE job SET source_uuid='other-card-uuid', card_label='B02' WHERE id=12")

    # Job 11 (newest copy of dup-card-uuid): 1 frame analyzed out of 1000 -> 0.1% -> "<1%"
    rid11 = S.start_run(j2, r2, {"labels": "basic", "every_s": 1.0, "dedupe": False}, "e", 1000.0, 1000)
    t11 = S.times_of(S.get_run(rid11))[0][0]
    S.put_unit(rid11, j2, r2, t11, "B", "analyzed", boxes=[["color chart", 300, 300, 400, 400]])
    S.put_unit(rid11, j2, r2, t11, "A", "analyzed", boxes=[["car", 10, 10, 200, 200]])
    S.rebuild_tags(j2, r2)
    # Job 12: quick run with car -> should NOT trigger "full" auto-refresh
    rid12 = S.start_run(j3, r3, {"labels": "basic", "every_s": 1.0, "dedupe": False}, "e", 2.0, 3, quick=True)
    for t_ms in S.times_of(S.get_run(rid12))[1]:
        S.put_unit(rid12, j3, r3, t_ms, "B", "analyzed", boxes=[])
        S.put_unit(rid12, j3, r3, t_ms, "A", "analyzed", boxes=[["car", 10, 10, 200, 200]])
    S.rebuild_tags(j3, r3)

    cov = R.clip_info(j2, r2)["coverage_text"]
    assert "<1%" in cov

    idx = R.project_index(1)
    # Duplicate card (job 10 vs 11) is counted once, so video_clips is 2 (job 11 + job 12), not 3
    assert idx["video_clips"] == 2
    car_row = next(x for x in idx["counts"] if x["label"] == "car")
    assert car_row["clips"] == 2
    # Colliding basename C001.mp4 across two cards is disambiguated with card label
    assert len(set(car_row["clip_names"])) == 2 and all("C001.mp4" in n for n in car_row["clip_names"])

    # Quick run completion must not fire the 'full' report auto-refresh
    db.run("INSERT INTO report(level,ref,rev,fmt,path,created) VALUES('job',?,1,'html','/tmp/r12.html',?)", ("job%d" % j3, db.now()))
    monkeypatch.setattr(R, "_do_job_refresh", lambda jid: 1)
    ph1 = R.maybe_auto_refresh(j3)
    ph2 = R.maybe_auto_refresh(j3)
    assert ph1 != "full" and ph2 != "full"

    # Collections per object label gated color chart as (possible), and exclude gray card
    vals = clipsets.per_values("object", 1)
    assert "color chart" in vals and "gray card" not in vals
    made = clipsets.create_per("object", 1)
    assert any(c["name"] == "Object color chart (possible)" for c in made["created"])

    # NLE EDL wraps long keyword lines to <= 80 ASCII chars, and multicam xmeml carries mastercomment3 on video clipitems
    days, _sk, _inf = nle.collect({"kind": "project", "id": 1}, nle.clean_options({}))
    first_item = next(i for v in days.values() for i in v)
    first_item["keywords"] = ["person", "car", "steering wheel", "clapperboard", "possible color chart", "motorcycle", "bicycle", "building", "mountain"]
    edl_txt = nle.edl(days, title="TEST").decode("utf-8")
    kw_lines = [ln for ln in edl_txt.splitlines() if ln.startswith("* KEYWORDS:")]
    assert len(kw_lines) >= 2 and all(len(ln) <= 80 and ln.isascii() for ln in kw_lines)

    mc_xml = nle.xmeml(days, title="MC_TEST", groups=[{
        "gid": "g1", "name": "Group 1", "fps": first_item["fps"], "span_s": first_item["dur"], "span_frames": first_item["dur_frames"],
        "no_recorder": True, "sound": [],
        "angles": [{"angle": "A", "item": first_item, "start_samples": 0, "start_frames": 0, "dur_frames": first_item["dur_frames"], "key": first_item["key"]}],
    }]).decode("utf-8")
    assert "mcg1-v1" in mc_xml and "Objects (AI-estimated): person, car" in mc_xml
