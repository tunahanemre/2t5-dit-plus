"""Review fixes for feature/safety-sound (2026-11-09): one test per confirmed finding that is not a screen. Synthetic data only (no disk images, no footage)."""
import json, os, random, threading, time
import pytest
from helpers_lite import lite, tech
from test_gaps import Proj, sony, rep
from test_clearance_unit import make, body, wait_check, req, srv, POSTS
from dit import db, clearance, clipmeta, gaps, expect, audit, role, dual, door, multicam, syncstatus, thumbs, power, engine, dailies, safetyutil
import server


@pytest.fixture(autouse=True)
def _clean():
    clearance._RECHECK.clear()
    yield
    clearance._RECHECK.clear()


def _fail(jid, rel):
    db.update_meta(jid, rel, lambda cur: cur.update(decode={"v": 1, "state": "failed", "first": {"state": "failed", "msg": "x"}}))


def _ok(jid, rel):
    db.update_meta(jid, rel, lambda cur: cur.update(decode={"v": 1, "state": "ok"}))


# ---------------------------------------------------------------- correctness-data-01 / dit-sound-practice-10: which clips failed, not how many
def test_a_signed_clearance_goes_invalid_when_a_different_clip_fails(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch, n=3)
    _fail(jid, "CLIPS/C0001.MP4")
    clipmeta.store_counts(jid)
    wait_check(jid, hub)
    p = clearance.panel(hub, jid)
    clearance.sign(hub, body(jid, p))
    assert clearance.status_of(jid)["status"] == "cleared"
    _ok(jid, "CLIPS/C0001.MP4")                                   # the ticked clip decodes fine now ...
    _fail(jid, "CLIPS/C0003.MP4")                                 # ... and another one begins to fail: same count, other clip
    clipmeta.store_counts(jid)
    st = clearance.status_of(jid)
    assert st["status"] == "invalid" and "C0003.MP4" in st["reason"]
    _ok(jid, "CLIPS/C0003.MP4"); _fail(jid, "CLIPS/C0001.MP4")    # back to the clip that was ticked: valid again
    clipmeta.store_counts(jid)
    assert clearance.status_of(jid)["status"] == "cleared"


def test_when_the_signed_list_was_cut_only_the_count_can_be_compared(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch, n=3)
    _fail(jid, "CLIPS/C0001.MP4")
    clipmeta.store_counts(jid)
    job = db.one("SELECT * FROM job WHERE id=?", (jid,))
    # a sign whose basis lost the list (a basis over 64 KB): only the count can be compared. The rows are append-only, so the effective state is built by hand.
    sign = {"id": 1, "via": "page", "ts_utc": "2026-11-09T10:00:00.000Z", "basis_json": json.dumps({"v": 1, "failed_count": 1, "failed_rels": []})}
    _ok(jid, "CLIPS/C0001.MP4"); _fail(jid, "CLIPS/C0003.MP4")
    clipmeta.store_counts(jid)
    assert clearance._valid(job, {"active": [sign]}) == (True, None)          # no list to compare: the old count rule stands (and never fires a false alarm)
    _fail(jid, "CLIPS/C0002.MP4")
    clipmeta.store_counts(jid)
    ok, why = clearance._valid(job, {"active": [sign]})
    assert not ok and "1 clip failed" in why
    full = {**sign, "basis_json": json.dumps({"v": 1, "failed_count": 1, "failed_rels": ["CLIPS/C0003.MP4"]})}
    assert clearance._valid(job, {"active": [full]})[0] is False


# ---------------------------------------------------------------- correctness-data-02 / performance-tests-03: when the gap report is dropped
def test_counter_setting_and_camera_choice_drop_the_cached_gap_report(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(1, 2, 3))
    pr.job("Cam A", "A02", sony(7, 8, 9))
    c = rep(pr)
    assert len(c["clip_gaps"]) == 1 and c["counter"]["mode"] == "continuous"
    expect.merge_("camera", pr.cam("Cam A"), {"counter": "per_card"})          # what the Setup dropdown posts; NO manual bump
    c = next(x for x in gaps.compute(pr.pid)["cameras"] if x["label"] == "Cam A")
    assert c["counter"]["mode"] == "per_card" and c["clip_gaps"] == []


def test_the_other_macs_batches_drop_the_report_only_when_they_can_change_it(lite):
    pr = Proj(lite)
    running = pr.job("Cam A", "A01", sony(1, 2, 3), state="copying")
    done = pr.job("Cam A", "A02", sony(7, 8, 9))
    f = lambda t, **row: {"tbl": t, "row": row}
    # files of a card that is still being copied there: nothing the report reads
    assert not dual._changes_gap_report([f("job_file", job_id=running, rel="x")], set())
    assert dual._changes_gap_report([f("job_file", job_id=done, rel="x")], set())                    # files of a job that is already final
    assert not dual._changes_gap_report([f("job", id=running, state="copying")], set())
    assert dual._changes_gap_report([f("job", id=running, state="done")], set())                      # reaches a final state
    assert dual._changes_gap_report([f("job", id=done, state="copying")], {done})                    # leaves one
    for t in ("gap_note", "camera", "shoot_day", "project", "clip"):
        assert dual._changes_gap_report([f(t, id=1)], set()), t


# ---------------------------------------------------------------- correctness-data-03: a day where nothing has arrived still names its missing cards
def test_closing_names_the_missing_cards_when_no_card_has_finished(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(1, 2, 3), state="failed")
    expect.merge_("day", pr.did, {"card_labels": ["A01", "A02"]})
    gaps.bump()
    res = gaps.compute(pr.pid, day_id=pr.did)
    assert res["cameras"] == [] and res["totals"]["open"] == 2 and res["expected_all"][0]["missing"] == ["A01", "A02"]
    c = clearance.closing(pr.did)
    assert c["gaps_open"] == 2 and c["gaps_unexplained_cards"] == ["A01", "A02"]


# ---------------------------------------------------------------- correctness-data-04 / dit-sound-practice-07: Sony proxies are not file names nobody understands
def test_sony_proxy_files_are_not_unparsed(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(1, 2, 3) + ["PRIVATE/M4ROOT/SUB/C%04dS03.MP4" % n for n in (1, 2, 3)])
    c = rep(pr)
    assert c["unparsed"]["count"] == 0 and c["clips"] == 3 and c["clip_gaps"] == []
    assert gaps.parse("sony", "C0001S03")["clip"] == 1                                 # a proxy outside a SUB folder collapses into its clip too


# ---------------------------------------------------------------- correctness-data-05: an ambiguous name is not guessed
def test_phone_and_canon_photo_names_without_a_brand_switch_the_check_off(lite):
    stems = ["IMG_0001", "IMG_0002", "IMG_0010"]
    row = gaps.detect_family(stems, "")
    assert row["ambiguous"] and not row["gap_default"] and "brand" in row["why_off"]
    assert gaps.detect_family(stems, "Apple iPhone 15")["id"] == "iphone"
    assert gaps.detect_family(stems, "Canon R5")["id"] == "canon_eos"
    pr = Proj(lite, brand="", model="")
    pr.job("Cam P", "P01", ["DCIM/100APPLE/IMG_0001.MOV", "DCIM/100APPLE/IMG_0002.MOV"])
    pr.job("Cam P", "P02", ["DCIM/100APPLE/IMG_0010.MOV"])
    c = rep(pr, "Cam P")
    assert c["clip_gaps"] == [] and "no gap is reported" in c["summary"]


# ---------------------------------------------------------------- dit-sound-practice-02: ARRIRAW frame folders, and "no gaps" must not hide a check that did not run
def test_arriraw_frame_folders_are_one_clip_each_and_a_missing_clip_is_found(lite):
    pr = Proj(lite, brand="ARRI", model="Alexa Mini")
    names = []
    for n in (1, 2, 4, 5):
        d = "A001C%03d_220101_R1AB" % n
        names += ["%s/%s_%06d.ari" % (d, d, fr) for fr in range(3)]
    jid = pr.job("Cam A", "A001", names)
    c = rep(pr)
    assert c["family"] == "arri" and c["clips"] == 4 and [g["from"] for g in c["clip_gaps"]] == ["A001C003"]
    assert gaps.card_gaps(jid)["not_checked"] == []


def test_the_panel_says_when_the_gap_check_did_not_run(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)                                   # CLIPS/C0001.MP4 ... but the camera is a phone: gap check is off for that family
    db.run("UPDATE camera SET brand='Apple', model='iPhone 15' WHERE id=(SELECT camera_id FROM job WHERE id=?)", (jid,))
    db.run("UPDATE job_file SET rel=REPLACE(rel,'CLIPS/C','CLIPS/IMG_') WHERE job_id=?", (jid,))
    gaps.reset()
    cg = gaps.card_gaps(jid)
    assert cg["not_checked"] and "phone counters" in cg["not_checked"][0]["reason"]
    s = clearance.panel(hub, jid)["gaps"]["summary"]
    assert s.startswith("The gap check did not run for this card") and "No clip or reel gaps" not in s


# ---------------------------------------------------------------- performance-tests-02: the tile chip never goes back to "checking"
def test_the_gap_chip_keeps_the_last_report_while_a_new_one_is_built(lite):
    pr = Proj(lite)
    j = pr.job("Cam A", "A01", sony(1, 2, 4))
    assert gaps.card_gaps(j, warm_only=True) is None                           # cold and no last report: "checking" - and a background build starts
    for _ in range(100):
        g = gaps.card_gaps(j, warm_only=True)
        if g is not None:
            break
        time.sleep(0.05)
    assert g is not None and g["count"] == 1
    gaps.bump()                                                                # a job settled somewhere: the cache is dropped ...
    g2 = gaps.card_gaps(j, warm_only=True)
    assert g2 is not None and g2["count"] == 1                                 # ... and the chip still shows the last answer, not "checking"
    for _ in range(100):                                                       # the rebuild finishes by itself
        with gaps._LOCK:
            if pr.pid in gaps._CACHE:
                break
        time.sleep(0.05)
    assert pr.pid in gaps._CACHE


# ---------------------------------------------------------------- security-01: no card-safety record on a standby Mac
def test_standby_and_unconfigured_macs_refuse_sign_withdraw_explain_reopen(srv, monkeypatch):
    jid, hub, pa, pb = srv
    for r in ("standby", "unconfigured"):
        monkeypatch.setattr(role, "role", lambda r=r: r)
        for path, b in (POSTS(jid)[0], POSTS(jid)[1], POSTS(jid)[3], POSTS(jid)[4], POSTS(jid)[5]):
            code, res = req(pa, "POST", path, b)
            assert code == 409 and "not the primary" in res["error"], (r, path, code, res)
        with pytest.raises(clearance.Conflict):
            clearance.sign(hub, {"job_id": jid, "signed_by": ["Ayse Yilmaz"]})
        with pytest.raises(clearance.Conflict):
            gaps.explain(1, "", "clip", ["k"], "t", "Ayse Yilmaz", "abc")
    monkeypatch.setattr(role, "role", lambda: "node")                           # a dual-active node may write
    assert req(pa, "POST", "/api/clearance/sign", {"job_id": jid, "signed_by": ["Ayse Yilmaz"]})[0] == 409   # (409: "checking the card" - past the role gate)
    assert "not the primary" not in req(pa, "POST", "/api/clearance/sign", {"job_id": jid, "signed_by": ["Ayse Yilmaz"]})[1]["error"]


# ---------------------------------------------------------------- security-02: the compensating audit line
def test_a_failed_row_insert_leaves_a_compensating_audit_line_and_the_chain_holds(lite, monkeypatch):
    def boom(row):
        raise RuntimeError("disk full")
    monkeypatch.setattr(clearance, "_insert", boom)
    with pytest.raises(RuntimeError):
        clearance._write({"kind": "sign", "job_id": 7}, "card_cleared", job=7, card="A01")
    lines = audit.tail(10)
    assert [l for l in lines if l.get("a") == "card_cleared"] and any(l.get("a") == "card_clearance_failed" and l.get("for_action") == "card_cleared" and l.get("job") == 7 for l in lines)
    vc = audit.verify_chain()
    assert (vc[0] if isinstance(vc, tuple) else vc)


# ---------------------------------------------------------------- security-03: settings
def test_card_safety_settings_are_checked_and_owner_only(srv):
    jid, hub, pa, pb = srv
    bad = [("clearance_verify_max_hours", "abc"), ("clearance_verify_max_hours", 1e12), ("gap_alert_after_min", "x"), ("gap_alert_after_min", -1), ("decode_budget_min", -5),
           ("decode_budget_min", True), ("day_close_requires_clearance", "no")]
    for k, v in bad:
        code, r = req(pa, "POST", "/api/settings", {k: v})
        assert code == 400, (k, v, code, r)
    for k, v in (("clearance_verify_max_hours", 12), ("gap_alert_after_min", 30), ("decode_budget_min", 0), ("day_close_requires_clearance", True)):
        assert req(pa, "POST", "/api/settings", {k: v})[0] == 200, k
    db.set_setting("remote_actions", True)
    for k, v in (("clearance_verify_max_hours", 12), ("day_close_requires_clearance", False), ("decode_budget_min", 5), ("gap_alert_after_min", 5), ("timecode_mode", "none"), ("sync_multicam", False)):
        code, r = req(pb, "POST", "/api/settings", {k: v})
        assert code == 403 and "this machine itself" in r["error"], (k, code, r)


def test_a_stored_setting_that_is_not_a_number_falls_back_to_the_default(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch)
    for k in ("clearance_verify_max_hours", "gap_alert_after_min", "decode_budget_min"):
        db.set_setting(k, "abc")
    assert db.num_setting("clearance_verify_max_hours", 24) == 24.0
    clearance.compute(hub, jid)                                                # did not raise ValueError
    gaps.raise_alerts()


# ---------------------------------------------------------------- security-04: CSV
def test_sound_report_csv_neutralizes_every_cell_that_came_from_a_file():
    rep_ = {"rolls": [{"roll": "R1", "header": {"recorder": "=cmd|x", "date": "d", "mixer": "=HYPERLINK(\"http://e\")", "production": "p"}, "plot_changes": False, "header_warnings": ["@x"],
                       "tracks": [{"ch": 1, "name": "+Boom", "on_in_exports": True}],
                       "files": [{"name": "\tx.wav", "scene": "@SUM(1)", "take": "+1", "tc_in": "-1", "tc_out": "\r1", "state": "matched", "linked": ["=a"], "flags": [], "reason": None, "circled": True, "note": "=1+1"}]}]}
    out = syncstatus.render(rep_, "csv")[0].decode()
    cells = [c.strip('"') for line in out.splitlines() for c in line.split(",")]
    for bad in ("=cmd|x", "=HYPERLINK", "@SUM(1)", "+1", "-1", "=a", "=1+1", "+Boom", "@x"):
        assert not any(c.startswith(bad) for c in cells), bad
    assert "'=cmd|x" in out and "'@SUM(1)" in out and "'\tx.wav" in out


# ---------------------------------------------------------------- security-05 (the part that is not the screen): agent names
def test_agent_names_are_plain(lite):
    for bad in ("<img src=x onerror=alert(1)>", "a b", "", "x" * 41, "é"):
        with pytest.raises(ValueError):
            door.issue(bad, "full")
    assert door.issue("dit-agent_2.0", "full")


# ---------------------------------------------------------------- security-06: wrong-shape values are a plain 400, never a 500
def test_wrong_shaped_values_are_a_plain_400(srv):
    jid, hub, pa, pb = srv
    code, r = req(pa, "POST", "/api/names", {"project_id": [1], "scope": "angle", "ref": "x", "ch": 0, "name": "a"})
    assert code == 400 and "wrong shape" in r["error"], (code, r)
    code, r = req(pa, "POST", "/api/mc/regroup", {"members": 5, "name": "x"})
    assert code == 400, (code, r)


# ---------------------------------------------------------------- dit-sound-practice-01 / performance-tests-01: multicam
def _vid(i, cam, day, sec, dur, date=None, scene=None, audio=True):
    t = {"timecode": "%02d:%02d:%02d:00" % (sec // 3600, sec // 60 % 60, sec % 60), "fps": 25, "duration": dur, "audio": audio}
    if date:
        t["date"] = date
    m = {"technical": t, "camera": {"label": cam}}
    if scene:
        m["slate_read"] = {"scene": scene, "take": "1"}
    return {"key": (i, "c%d.mov" % i), "job_id": i, "rel": "c%d.mov" % i, "project_id": 1, "day_id": day, "card": cam, "m": m, "kind": "video"}


def _brute(vids, dates, trust=True):
    out = {}
    for a in vids:
        fa, sc = multicam._facts(a), []
        for b in vids:
            if a is b or multicam._cam_id(a) == multicam._cam_id(b) or not multicam._same_window(a, b, dates):
                continue
            c = multicam._cheap_f(fa, multicam._facts(b), trust)
            if c:
                sc.append((c, b))
        sc.sort(key=lambda t: (-t[0], t[1]["job_id"], t[1]["rel"]))
        sc = sc[:multicam.MAX_PER_CLIP]
        if a["m"]["technical"].get("audio"):
            # camera against camera works on SOUND (Sync+ camera against camera, 2026-11): every clip of every OTHER camera that has audio is a candidate with score 1,
            # whatever its date, timecode or shoot day, after the clips that already have cheap evidence
            have = {b["key"] for _s, b in sc}
            sc += sorted(((1, b) for b in vids if b is not a and multicam._cam_id(b) != multicam._cam_id(a) and b["m"]["technical"].get("audio") and b["key"] not in have),
                         key=lambda t: (t[1]["job_id"], t[1]["rel"]))
        out[a["key"]] = sc
    return out


def test_candidates_find_exactly_what_the_pair_by_pair_search_finds(lite):
    rnd = random.Random(7)
    dates = {1: "2026-11-07", 2: "2026-11-08", 3: "2026-11-12"}
    vids = []
    for i in range(160):
        day = rnd.choice((1, 1, 2, 3))
        base = rnd.choice((36000, 36000, 40000, 86000))            # 86000 s: timecode that wraps past midnight
        sec = (base + rnd.randint(0, 900)) % 86400
        d = rnd.choice((8, 20, 60, 130))
        date = rnd.choice((None, "2026-11-07T10:%02d:%02d" % (rnd.randint(0, 20), rnd.randint(0, 59)), "2026-11-07T14:00:00"))
        vids.append(_vid(i, rnd.choice(("A cam", "B cam", "C cam")), day, sec, d, date, rnd.choice((None, None, "5", "6")), audio=rnd.random() > .2))
    for trust in (True, False):
        got = multicam.candidates(vids, dates) if trust else None
        if trust:
            want = _brute(vids, dates, True)
            assert {k: [(s, b["key"]) for s, b in v] for k, v in got.items()} == {k: [(s, b["key"]) for s, b in v] for k, v in want.items()}


def test_candidates_scale(lite):
    vids = [_vid(i, ("A cam", "B cam", "C cam")[i % 3], i % 5 + 1, (36000 + (i // 15) * 120 + i % 7) % 86400, 60, "2026-11-0%dT10:00:00" % (i % 5 + 1)) for i in range(1500)]
    dates = {d: "2026-11-0%d" % d for d in range(1, 6)}
    t0 = time.time()
    out = multicam.candidates(vids, dates)
    assert len(out) == 1500 and time.time() - t0 < 3.0                       # the pair-by-pair search needed about 4.5 s here, and 33 s at 4,000 clips


def test_timecode_alone_does_not_group_two_cameras_whose_sound_disagrees():
    a, b = _vid(1, "CAMA", 1, 0, 30, "2026-11-07T10:00:00"), _vid(2, "CAMB", 1, 0, 30, "2026-11-07T15:30:00")        # both record-run timecode 00:00:00:00, shot 5.5 h apart
    a["m"]["checksum"], b["m"]["checksum"] = {"value": "aa1"}, {"value": "bb1"}
    # the waveform ran, had sound to compare, and found no match
    orig = (multicam.cam_align, multicam.avsync.media_path, multicam.avsync.HAVE_NP)
    multicam.cam_align = lambda *x, **k: {"b_at_a0": 0, "conf": 0.1, "z": 1.0, "rate": 48000}
    multicam.avsync.media_path = lambda *k: "/x"
    multicam.avsync.HAVE_NP = True
    try:
        e = multicam.edge(a, b, [], [], True, None)
    finally:
        multicam.cam_align, multicam.avsync.media_path, multicam.avsync.HAVE_NP = orig
        multicam._pair_cache.clear()
    assert e["method"] == "timecode" and e["conf"] < multicam.avsync.MATCH_MIN and any("did not match" in n for n in e["notes"])
    groups, _left = multicam.build_groups([a, b], {(a["key"], b["key"]): e}, {})
    assert groups == []


def test_record_run_production_never_trusts_timecode_overlap(lite):
    db.set_setting("timecode_mode", "record-run")
    a, b = _vid(3, "CAMA", 1, 0, 30), _vid(4, "CAMB", 1, 0, 30)
    a["m"]["checksum"], b["m"]["checksum"] = {"value": "aa2"}, {"value": "bb2"}
    e = multicam.edge(a, b, [], [], False, None)                                # no waveform (deferred): timecode is all there is
    multicam._pair_cache.clear()
    assert e["conf"] < multicam.avsync.MATCH_MIN and any("restarts on every clip" in n for n in e["notes"])
    out = multicam.candidates([a, b], {1: "2026-11-07"})
    assert out[a["key"]][0][0] == 1                                             # a hint only (score 1), the sound decides


# ---------------------------------------------------------------- dit-sound-practice-04: the angle name reaches the day sequence
from test_nle_sync import scene, run, PID, ET        # noqa: E402  fixtures and helpers of the export tests
from dit import names                                # noqa: E402


def test_renamed_angle_is_in_premiere_resolve_and_final_cut_without_multicam(scene):
    names.set_name(PID(), "angle", names.cam_ref("CAMA"), 0, "Wide")
    p = run(scene, "premiere", multicam="off")
    root = ET.parse(p["files"][0]).getroot()
    vnames = [c.findtext("name") for s in root.findall("project/children/sequence") for c in s.iter("clipitem") if "|" in (c.findtext("name") or "")]
    assert any(n.startswith("Wide | ") for n in vnames)
    assert "Wide" in open(p["files"][0], encoding="utf-8").read()
    f = run(scene, "fcpx", multicam="off")
    x = open(f["files"][0], encoding="utf-8").read()
    assert "Wide | " in x and "Angle Wide" in x
    d = run(scene, "premiere", multicam="off", names=False)                      # names off: the plain camera label, as before
    assert "Wide | " not in open(d["files"][0], encoding="utf-8").read()


# ---------------------------------------------------------------- dit-sound-practice-05: the dailies stream map follows "on in exports"
def test_dailies_streams_put_the_mix_first_and_switch_off_isolated_channels():
    lk = {"path": "/x/a.wav", "offset": 0, "rate": 48000, "name": "a.wav", "lane": 1, "seq": 1, "fam_idx": 0, "seg": [0.0, 10.0], "channels": 4,
          "ch_names": ["Boom", "Lav1", "Lav2", "Mix"], "ch_on": [False, False, False, True], "mix": [4]}
    inputs, fc, maps, md, _d = dailies.synced_audio([lk], 1, False, None, 0)
    assert maps[1] == "[o0]" and "[n1_4]anull[o0]" in fc                                # the first output stream is channel 4, the mix
    disp = {md[i]: md[i + 1] for i in range(len(md) - 1) if md[i].startswith("-disposition")}
    assert disp == {"-disposition:a:0": "default", "-disposition:a:1": "0", "-disposition:a:2": "0", "-disposition:a:3": "0"}
    titles = [md[i + 1] for i in range(len(md) - 1) if md[i].startswith("-metadata:s:a") and md[i + 1].startswith("title=")]
    assert titles == ["title=Mix", "title=Boom", "title=Lav1", "title=Lav2"]
    on = {**lk, "ch_on": [True, False, False, True]}                                   # a person switched Boom on: it is live, but only one stream is the default
    md2 = dailies.synced_audio([on], 1, False, None, 0)[3]
    disp2 = {md2[i]: md2[i + 1] for i in range(len(md2) - 1) if md2[i].startswith("-disposition")}
    assert list(disp2.values()).count("default") == 1 and disp2["-disposition:a:0"] == "default"


# ---------------------------------------------------------------- dit-sound-practice-06: holes in a frame sequence
def test_missing_frames_inside_a_sequence_are_named():
    media = [{"rel": "A001C003_220101_R1AB/A001C003_220101_R1AB_%06d.ari" % n} for n in (0, 1, 2, 5, 6, 9)] + [{"rel": "CLIPS/C0001.MP4"}]
    h = clipmeta.sequence_holes(media)
    assert list(h) == ["A001C003_220101_R1AB/A001C003_220101_R1AB_000000.ari"]
    assert h["A001C003_220101_R1AB/A001C003_220101_R1AB_000000.ari"] == "clip A001C003_220101_R1AB: frames 3-4, 7-8 missing (4 in all)"
    assert clipmeta.sequence_holes([{"rel": "S/f_%06d.dpx" % n} for n in range(5)]) == {}               # complete: nothing
    assert clipmeta.sequence_holes([{"rel": "S/f_%06d.exr" % n} for n in (1, 3)])["S/f_000001.exr"] == "clip S: frame 2 missing (1 in all)"
    st = clipmeta.clip_state({"file": "x", "decode": {"v": 1, "state": "ok", "seq_holes": "clip S: frame 2 missing (1 in all)"}})
    assert st == ("warn", "clip S: frame 2 missing (1 in all)")


# ---------------------------------------------------------------- dit-sound-practice-08: the sound report
def test_sound_report_has_circled_takes_notes_and_per_file_tracks():
    # the report() builder needs a whole project; the render step is what changed shape, so it is checked on the report structure
    rep_ = {"rolls": [{"roll": "R1", "header": {"recorder": "Zoom F8", "date": "d", "mixer": "M", "production": "p", "sample_rate": 48000, "timecode_rate": 25, "timecode_rate_source": "file", "timecode_mode": "jammed"}, "plot_changes": True, "header_warnings": ["The files of this roll do not share one sample rate (48000, 96000); the header shows the first file's."],
                       "tracks": [{"ch": 1, "name": "Boom", "on_in_exports": True}],
                       "files": [{"name": "a.wav", "scene": "1", "take": "2", "tc_in": "1", "tc_out": "2", "state": "matched", "linked": [], "flags": [], "reason": None, "circled": True, "note": "good one",
                                  "tracks": [{"ch": 1, "name": "Boom", "on_in_exports": True}]},
                                 {"name": "b.wav", "scene": "1", "take": "3", "tc_in": "1", "tc_out": "2", "state": "matched", "linked": [], "flags": [], "reason": "r", "circled": False, "note": "",
                                  "tracks": [{"ch": 1, "name": "Lav", "on_in_exports": False}]}]}]}
    csv_ = syncstatus.render(rep_, "csv")[0].decode()
    assert "Circled" in csv_ and "Note from the mixer" in csv_ and "Sync reason" in csv_ and "good one" in csv_ and "Tracks: 1 Lav (off)" in csv_ and "sample rate" in csv_
    html_ = syncstatus.render(rep_, "html")[0].decode()
    assert "<th>Circled</th>" in html_ and "good one" in html_ and "1 Lav (off)" in html_ and "sample rate" in html_


# ---------------------------------------------------------------- performance-tests-04: one walk of the card
def test_a_settled_job_walks_the_card_once_and_sees_a_changed_file(lite, monkeypatch):
    jid, card, hub = make(lite, monkeypatch, n=2)
    from dit import chain
    walks = []
    real = engine.list_source
    monkeypatch.setattr(engine, "list_source", lambda *a, **k: walks.append(1) or real(*a, **k))

    class H:
        def source_is_job_card(self, job, need_known=True):
            return True
    job = db.one("SELECT * FROM job WHERE id=?", (jid,))
    assert chain.Hub.card_unseen(H(), job) == []
    assert len(walks) == 1                                                       # was two
    with open(os.path.join(card, "CLIPS", "C0002.MP4"), "wb") as f:               # same name, another size: a card shot again
        f.write(b"y" * 250)
    with open(os.path.join(card, "CLIPS", "C0009.MP4"), "wb") as f:
        f.write(b"z")
    walks.clear()
    out = chain.Hub.card_unseen(H(), job)
    assert sorted(out) == ["CLIPS/C0002.MP4", "CLIPS/C0009.MP4"] and len(walks) == 1
    monkeypatch.setattr(engine, "card_changes", lambda *a, **k: (_ for _ in ()).throw(engine.ListUnfinished("too big")))
    assert chain.Hub.card_unseen(H(), job) == ["CLIPS/C0009.MP4"]                # too big to compare sizes: names only, as before


# ---------------------------------------------------------------- performance-tests-06 / 09: the idle decode worker
def test_the_idle_worker_sleeps_and_stops_on_demand():
    w = clipmeta.DecodeWorker()
    w.submit(0, [], True)
    time.sleep(0.2)
    assert w.t.is_alive()
    w.stop()
    w.t.join(5)
    assert not w.t.is_alive()                                                     # a sentinel ends it at once, no 1 s polling to notice


def test_raw_clip_waits_for_the_charger_and_then_runs(lite, monkeypatch):
    ran = []
    monkeypatch.setattr(clipmeta, "run_recheck", lambda job_id, rels=None, override=False, **k: ran.append(job_id) or 1)
    monkeypatch.setattr(clipmeta, "_busy", lambda: False)
    power.set_settings(on=True)
    power.FAKE = {"pct": 20, "ac": False, "charging": False}
    w = clipmeta.DecodeWorker()
    try:
        w.submit(42, None, False)
        for _ in range(100):
            if w.waiting:
                break
            time.sleep(0.05)
        assert w.waiting and "20" in w.waiting and ran == []                      # on battery below the floor: waits, runs nothing
        power.FAKE = {"pct": 20, "ac": True, "charging": True}
        w.wake.set()                                                              # the charger event
        assert w.idle(10) and ran == [42]
    finally:
        power.FAKE = None
        w.stop()


def test_budget_zero_leaves_every_clip_to_the_idle_worker_and_kick_pending_submits(lite, monkeypatch):
    f = {"rel": "A.mp4", "src_hash": "h", "size": 10, "mtime_ns": 5}
    monkeypatch.setattr(thumbs, "check", lambda *a, **k: ([], {"v": 1, "state": "ok"}))
    r = clipmeta._decode_one(f, "/x/A.mp4", {}, "/t", "k", "fpl", {}, True, False, {"start": time.time(), "budget": 0.0, "from": "A"})
    assert r["rec"]["state"] == "pending" and r["rec"]["queued"] is True and "idle" in r["rec"]["why"]
    jid, card, hub = make(lite, monkeypatch)
    db.update_meta(jid, "CLIPS/C0001.MP4", lambda cur: cur.update(decode={"v": 1, "state": "pending", "queued": True, "why": "queued"}))
    clipmeta.store_counts(jid)
    sub = []
    monkeypatch.setattr(clipmeta.WORKER, "submit", lambda *a, **k: sub.append(a))
    clipmeta.kick_pending(jid)
    assert sub == [(jid, None, False)]
    _ok(jid, "CLIPS/C0001.MP4"); clipmeta.store_counts(jid); sub.clear()
    clipmeta.kick_pending(jid)
    assert sub == []                                                              # nothing pending: nothing queued


@pytest.mark.parametrize("mode,calls", [("fpl", 3), ("p105090", 5)])
def test_decode_cost_per_clip_by_thumbnail_mode(tmp_path, monkeypatch, mode, calls):
    seen = []

    def fake(ff, path, tech_, frame, dst, still, size=440, timeout=60):
        seen.append(frame)
        if dst:
            open(dst, "wb").write(b"\xff\xd8x\xff\xd9")
        return {"state": "ok", "msg": None, "ms": 1}
    monkeypatch.setattr(thumbs, "_decode_ffmpeg", fake)
    p = str(tmp_path / "A.mp4"); open(p, "wb").write(b"x" * 100)
    th, rep_ = thumbs.check(p, tech(4.0), str(tmp_path / "th"), "k", mode)
    assert rep_["state"] == "ok" and len(seen) == calls, (mode, seen)
