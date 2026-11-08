"""Card safety B: the decode check. Synthetic ffmpeg clips only (no disk images, no footage)."""
import json, os, subprocess
import pytest
from helpers_lite import lite, seed, tech
from dit import db, meta, thumbs, clipmeta, decoders, power, notify


def _mp4(path, dur=2, fast=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.run([meta.tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=d=%s:s=320x180:r=25" % dur, "-c:v", "libx264", "-pix_fmt", "yuv420p"]
                   + (["-movflags", "+faststart"] if fast else []) + [path], check=True)
    return path


def _rec(state, **kw):
    return {"file": "A.mp4", "decode": {"v": 1, "state": state, **kw}}


# ---------------------------------------------------------------- the state machine (fake decoder)
def _fake(monkeypatch, plan):
    """plan: {frame: (state, msg)}; frames not listed are ok."""
    def fake(ff, path, tech_, frame, dst, still, size=440, timeout=60):
        st, msg = plan.get(frame, ("ok", None))
        if st in ("ok", "warn") and dst:
            open(dst, "wb").write(b"\xff\xd8x\xff\xd9")
        return {"state": st, "msg": msg, "ms": 1}
    monkeypatch.setattr(thumbs, "_decode_ffmpeg", fake)


def _check(tmp_path, tech_=None, **kw):
    p = str(tmp_path / "A.mp4")
    open(p, "wb").write(b"x" * 100)
    return thumbs.check(p, tech_ or tech(4.0), str(tmp_path / "th"), "k", **kw)


def test_f1_first_frame_fails_while_poster_works(tmp_path, monkeypatch):
    _fake(monkeypatch, {0: ("failed", "Invalid data found when processing input")})
    th, rep = _check(tmp_path)
    assert rep["state"] == "failed" and rep["first"]["state"] == "failed" and rep["last"]["state"] == "ok"
    assert {t["kind"] for t in th} == {"poster", "last"}            # the old code said decode_ok = True here: some thumbnail was cut


def test_last_frame_fails_is_failed_and_retry_n2_makes_ok(tmp_path, monkeypatch):
    t = tech(4.0)                                                      # 100 frames: last = 99
    _fake(monkeypatch, {99: ("failed", "no picture")})
    th, rep = _check(tmp_path, t)
    assert rep["state"] == "ok" and rep["last"]["frame"] == 98 and rep["last"]["tried"] == [99, 98]
    _fake(monkeypatch, {99: ("failed", "x"), 98: ("failed", "x"), 97: ("failed", "x")})
    th, rep = _check(tmp_path, t)
    assert rep["state"] == "failed" and rep["last"]["tried"] == [99, 98, 97]


def test_messages_make_warn_and_timeout_is_pending_never_failed(tmp_path, monkeypatch):
    _fake(monkeypatch, {0: ("warn", "error while decoding MB 3 4")})
    assert _check(tmp_path)[1]["state"] == "warn"
    _fake(monkeypatch, {0: ("slow", "no answer within 60 s")})
    rep = _check(tmp_path)[1]
    assert rep["state"] == "pending" and rep["why"].startswith("slow")


def test_above_the_thumbnail_cap_the_check_still_runs(tmp_path, monkeypatch):
    _fake(monkeypatch, {0: ("failed", "bad")})
    th, rep = _check(tmp_path, save=False)
    assert th == [] and rep["state"] == "failed"


def test_no_decoder_is_not_checked_with_the_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(decoders, "can_decode", lambda fam: False)
    p = str(tmp_path / "A001_C003_0818AB.R3D"); open(p, "wb").write(b"x" * 10)
    th, rep = thumbs.check(p, {"readable": True}, str(tmp_path / "th"), "k")
    assert rep["state"] == "not_checked" and "REDline" in rep["why"]
    p2 = str(tmp_path / "IMG_0001.DNG"); open(p2, "wb").write(b"x")
    assert thumbs.check(p2, {}, str(tmp_path / "th"), "k2")[1]["still"] is True


def test_raw_clip_waits_for_the_worker_or_the_battery(lite, tmp_path, monkeypatch):
    monkeypatch.setattr(decoders, "can_decode", lambda fam: True)
    p = str(tmp_path / "A001_C003_0818AB.R3D"); open(p, "wb").write(b"x" * 10)
    rep = thumbs.check(p, {"readable": True}, str(tmp_path / "th"), "k", inline_raw=False)[1]
    assert rep["state"] == "pending"
    power.set_settings(on=True)
    power.FAKE = {"pct": 20, "ac": False, "charging": False}
    try:
        ok, why = power.gate(light=False)
        assert not ok and "20" in why
        r = clipmeta._decode_one({"rel": "x.R3D", "src_hash": "h", "size": 10, "mtime_ns": 1}, p, {"readable": True}, str(tmp_path / "th"), "k", "fpl", {}, True, False,
                                 {"start": __import__("time").time(), "budget": 600, "from": "A"})
        assert r["rec"]["state"] == "pending" and "waiting" in r["rec"]["why"]
    finally:
        power.FAKE = None


def test_f3_unreadable_video_and_empty_file_are_failed(tmp_path):
    p = str(tmp_path / "A.mp4"); open(p, "wb").write(b"\x00" * 500)
    th, rep = thumbs.check(p, {"readable": False, "probe_error": "/Volumes/X/y/A.mp4: moov atom not found"}, str(tmp_path / "th"), "k")
    assert rep["state"] == "failed" and "moov atom" in rep["first"]["msg"] and "/Volumes" not in rep["first"]["msg"]
    e = str(tmp_path / "E.mp4"); open(e, "wb").close()
    assert thumbs.check(e, {"readable": True}, str(tmp_path / "th"), "k")[1]["first"]["msg"] == "the file is empty"


def test_message_hygiene():
    m = thumbs.clean_msg("/Volumes/DRV/PRIV/CLIP/C0001.MP4: Invalid data found\x07 " + "x" * 400, "/Volumes/DRV/PRIV/CLIP/C0001.MP4")
    assert "/Volumes" not in m and "\x07" not in m and len(m) <= 200


def test_real_ffmpeg_good_clip_and_garbled_clip(tmp_path):
    good = _mp4(str(tmp_path / "good.mp4"))
    th, rep = thumbs.check(good, meta.probe(good), str(tmp_path / "th"), "good")
    assert rep["state"] == "ok" and rep["first"]["state"] == "ok" and rep["last"]["state"] == "ok" and len(th) == 3
    bad = _mp4(str(tmp_path / "bad.mp4"))
    data = bytearray(open(bad, "rb").read())
    i = data.find(b"mdat")
    for k in range(i + 8, min(len(data), i + 8 + 4000)):          # garble the first picture's data, leave the header and the rest
        data[k] = 0xAB
    open(bad, "wb").write(bytes(data))
    th, rep = thumbs.check(bad, meta.probe(bad), str(tmp_path / "th"), "bad")
    assert rep["state"] in ("warn", "failed")                       # never "ok": the first picture is damaged


# ---------------------------------------------------------------- summary, counts, alerts
def test_summary_lines_exact():
    c = clipmeta.counts_of([_rec("ok")] * 212 + [_rec("failed", first={"state": "failed", "msg": "m"})] * 2)
    assert clipmeta.summary_line(c) == "Decode check: 212 of 214 clips OK, 2 failed, 0 not checked"
    c = clipmeta.counts_of([_rec("ok")] * 210 + [_rec("warn")] * 2 + [_rec("failed")] * 2)
    assert clipmeta.summary_line(c) == "Decode check: 210 of 214 clips OK, 2 decoded with warnings, 2 failed, 0 not checked"
    c = clipmeta.counts_of([_rec("ok")] * 3 + [_rec("pending", why="queued")] * 40)
    assert clipmeta.summary_line(c).endswith(", 40 waiting") and clipmeta.chip_text(c) == "Decode: checking 3 of 43"
    assert clipmeta.chip_text(clipmeta.counts_of([_rec("ok")])) == "Decode: all OK"
    assert clipmeta.chip_text(clipmeta.counts_of([_rec("failed")] * 2)) == "Decode: 2 failed"
    assert clipmeta.chip_text(clipmeta.counts_of([{"file": "x"}])) == "Decode: not checked"


def test_old_clip_without_decode_is_not_checked_never_ok():
    st, why = clipmeta.clip_state({"file": "A.mp4"})
    assert st == "not_checked" and "before the decode check existed" in why


def test_sound_chips_stray_bytes_is_warn_truncated_is_failed_and_sound_only_summary():
    snd = lambda *ids: {"file": "S.wav", "sound": {"ok": True, "chips": [{"id": i, "level": "bad", "text": "t " + i} for i in ids]}}
    assert clipmeta.clip_state(snd("stray_bytes"))[0] == "warn"
    assert clipmeta.clip_state(snd("truncated"))[0] == "failed" and clipmeta.clip_state(snd("unfinalized"))[0] == "failed"
    assert clipmeta.clip_state(snd())[0] == "ok"
    c = clipmeta.counts_of([snd()] * 9 + [snd("truncated")])
    s = clipmeta.summary_line(c)
    assert s == "Sound files: 9 of 10 OK, 1 truncated." and "0 of 0" not in s


def test_soundqc_splits_the_chip_ids():
    from dit import soundqc
    ch = soundqc.chips({"ok": True, "problems": ["the audio ends in the middle of a sample frame (3 stray bytes)", "truncated: the header promises 9.0 s but only 4.0 s is in the file",
                                                 "the recording was never finalized (x)"], "tc_source": "bext"}, None)
    assert [c["id"] for c in ch if c["id"] != "tc"] == ["stray_bytes", "truncated", "unfinalized"] and ch[0]["level"] == "warn"


def test_sequences_count_first_and_last_only():
    media = [{"rel": "SEQ/A/f%06d.ari" % i} for i in range(1000)] + [{"rel": "OTHER/C.mov"}]
    mid = clipmeta._sequence_middles(media)
    assert len(mid) == 998 and "SEQ/A/f000000.ari" not in mid and "SEQ/A/f000999.ari" not in mid
    c = clipmeta.counts_of([{"file": r, "decode": {"state": "seq"}} for r in mid])
    assert c["sequences"] == {"clips": 1, "frames_not_decoded": 998} and c["total"] == 0


def test_build_records_decode_counts_and_alerts_once(lite):
    root = os.path.join(lite.root, "volA", "P", "D01", "A001")
    good = _mp4(os.path.join(root, "CLIPS", "G.mp4"))
    zero = os.path.join(root, "CLIPS", "Z.mp4"); open(zero, "wb").close()
    jid = seed(lite, [{"rel": "CLIPS/G.mp4", "size": os.path.getsize(good), "tech": tech()}, {"rel": "CLIPS/Z.mp4", "size": 0, "tech": tech()}])
    db.run("UPDATE job_file SET src_hash='abc' WHERE job_id=?", (jid,))
    recs = {r["file"]: r for r in clipmeta.build(jid, root)}
    assert recs["CLIPS/G.mp4"]["decode"]["state"] == "ok" and recs["CLIPS/G.mp4"]["decode_ok"] is True
    assert recs["CLIPS/Z.mp4"]["decode"]["state"] == "failed" and recs["CLIPS/Z.mp4"]["decode_ok"] is False
    c = clipmeta.job_counts(jid)
    assert c["failed"] == 1 and c["ok"] == 1 and c["summary"] == "Decode check: 1 of 2 clips OK, 1 failed, 0 not checked"
    clipmeta.decode_alerts(jid); clipmeta.decode_alerts(jid)
    al = db.q("SELECT * FROM alert WHERE kind='decode_failed' AND active=1")
    assert len(al) == 1 and "Z.mp4" in al[0]["text"] and "another reader" in al[0]["text"]
    s = clipmeta.decode_summary(jid)
    assert s["counts"]["failed"] == 1 and s["clips"][0]["state"] == "failed" and s["can_recheck_here"] is True


def test_timeout_retried_once_then_not_checked_and_never_alerts(lite, monkeypatch):
    root = os.path.join(lite.root, "volA", "P", "D01", "A001")
    good = _mp4(os.path.join(root, "CLIPS", "G.mp4"))
    jid = seed(lite, [{"rel": "CLIPS/G.mp4", "size": os.path.getsize(good), "tech": tech(), "meta": {"decode": {"v": 1, "state": "pending", "why": "slow: will retry when idle"}}}])
    monkeypatch.setattr(clipmeta.guard, "prove", lambda root, **k: None)
    _fake(monkeypatch, {0: ("slow", "no answer")})
    assert clipmeta.run_recheck(jid) == 1
    rec = json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=?", (jid,))["meta_json"])
    assert rec["decode"]["state"] == "not_checked" and "twice" in rec["decode"]["why"]
    assert not db.q("SELECT 1 FROM alert WHERE kind='decode_failed'")
    _fake(monkeypatch, {})                                            # a recheck that now decodes cleanly resolves everything
    assert clipmeta.run_recheck(jid) == 1
    assert json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=?", (jid,))["meta_json"])["decode"]["state"] == "ok"


def test_recheck_refuses_a_job_this_mac_did_not_author(lite, monkeypatch):
    jid = seed(lite, [{"rel": "CLIPS/G.mp4", "size": 10, "tech": tech()}])
    monkeypatch.setattr(clipmeta, "authored_here", lambda j: False)
    with pytest.raises(PermissionError):
        clipmeta.recheck_decode(jid)


def test_failed_alert_resolves_when_a_recheck_is_clean(lite):
    jid = seed(lite, [{"rel": "CLIPS/G.mp4", "size": 10, "tech": tech(), "meta": {"decode": {"v": 1, "state": "failed", "first": {"state": "failed", "msg": "bad"}}}}])
    clipmeta.decode_alerts(jid)
    assert db.q("SELECT 1 FROM alert WHERE kind='decode_failed' AND active=1")
    db.update_meta(jid, "CLIPS/G.mp4", lambda cur: cur.update(decode={"v": 1, "state": "ok"}))
    clipmeta.decode_alerts(jid)
    assert not db.q("SELECT 1 FROM alert WHERE kind='decode_failed' AND active=1")
