"""R1 repair batch: backend leftovers found by the re-audit (alert queue, clip meta re-probe, reel names, camera profile, hand-off, calculator)."""
import json, os

import pytest
from conftest import new_project
from helpers_lite import lite  # noqa: F401  (fixture)
from dit import calc, config, db, notify


# ---- item 6: the Notification Center path -----------------------------------------------------------------------------------------------
def test_only_alerts_macos_was_asked_to_show_are_marked_page_only(w, monkeypatch):
    new_project(w)
    os.remove(config.SECRETS)
    monkeypatch.delenv("DIT_NO_MACOS_NOTIFY", raising=False)
    from dit import macnotify
    shown = []
    monkeypatch.setattr(macnotify, "notify", lambda *a, **k: shown.append(a) or False)       # macOS refuses everything it is asked to show
    for i in range(30):                                                         # straight into the table: notify.alert() would wake the background flush loop
        db.run("INSERT INTO alert(dedupe,kind,level,text,created,tg_state) VALUES(?,?,?,?,?,?)", ("m%d" % i, "copy_error", "warn", "alert %02d" % i, db.now(), "pending"))
    notify._flush_mac()
    states = [r["tg_state"] for r in db.q("SELECT tg_state FROM alert ORDER BY id")]
    assert states[:20] == ["page_only"] * 20                                  # these were handed to macOS and refused
    assert states[20:] == ["pending"] * 10                                     # never shown, never given up: the next pass shows them
    shown.clear()
    monkeypatch.setattr(macnotify, "notify", lambda *a, **k: shown.append(a) or True)
    notify._flush_mac()
    assert [r["tg_state"] for r in db.q("SELECT tg_state FROM alert ORDER BY id")][20:] == ["mac_sent"] * 10      # one digest covers the ten left


# ---- item 7: a re-probe never drops what was saved while it ran ----------------------------------------------------------------------------
def test_reprobe_keeps_edits_saved_while_the_probe_ran(w, monkeypatch, tmp_path):
    from dit import clipmeta, meta, thumbs
    new_project(w)
    day = db.one("SELECT id FROM shoot_day WHERE project_id=?", (w.pid,))
    day_id = day["id"] if day else db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (w.pid, 1, "2026-11-08"))
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,source_name,card_label,roll,algo,total_files,total_bytes,source_verified,source_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (w.pid, day_id, "done", db.now(), "CARDR", "CARDR", "A001", "xxh64", 1, 0, 1, "/x"))
    root = tmp_path / "copy"; (root / "A").mkdir(parents=True)
    (root / "A" / "C001.mov").write_bytes(b"x" * 64)
    db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state,mtime_ns) VALUES(?,?,?,?,?,?)", (jid, "A/C001.mov", 64, "abc", "done", 1))
    db.run("INSERT INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (jid, "A/C001.mov", json.dumps({"user": {"scene": "OLD"}, "mark_in": 3})))
    def slow_probe(path):
        db.update_meta(jid, "A/C001.mov", lambda m: m.update({"user": {"scene": "TYPED-DURING-PROBE"}, "proxy": {"state": "done"}, "slate_read": {"scene": "12"}}))      # saved while the probe runs
        return {"duration": 2.0, "readable": True}
    monkeypatch.setattr(meta, "probe", slow_probe)
    monkeypatch.setattr(meta, "is_media", lambda rel: True)
    monkeypatch.setattr(thumbs, "make", lambda *a, **k: [])
    clipmeta.build(jid, str(root))
    m = json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (jid, "A/C001.mov"))["meta_json"])
    assert m["user"] == {"scene": "TYPED-DURING-PROBE"} and m["proxy"] == {"state": "done"} and m["slate_read"] == {"scene": "12"}
    assert m["technical"]["duration"] == 2.0 and m["mark_in"] == 3                  # the probe's own facts are in, the earlier typed mark survives


def test_merge_probe_keeps_keys_the_probe_did_not_make():
    from dit import clipmeta
    out = clipmeta.merge_probe({"user": {"a": 1}, "proxy": {"s": 1}, "technical": {"fps": 24}}, {"technical": {"fps": 25}, "name": "n"})
    assert out == {"user": {"a": 1}, "proxy": {"s": 1}, "technical": {"fps": 25}, "name": "n"}


# ---- item 8: reel names stay unique when the camera is not known ---------------------------------------------------------------------------
def _job_with_roll(pid, roll, camera_id=None):
    day = db.one("SELECT id FROM shoot_day WHERE project_id=?", (pid,))
    day_id = day["id"] if day else db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-08"))
    return db.run("INSERT INTO job(project_id,day_id,state,created,roll,algo,camera_id) VALUES(?,?,?,?,?,?,?)", (pid, day_id, "done", db.now(), roll, "xxh64", camera_id))


def test_two_cards_of_an_unassigned_camera_never_share_a_reel_name(w):
    pid = new_project(w)
    a = w.hub.next_roll(pid, None, None, None)
    assert a == "R001"
    _job_with_roll(pid, a)
    b = w.hub.next_roll(pid, None, None, None)
    assert b == "R002"
    _job_with_roll(pid, b)
    assert w.hub.next_roll(pid, None, None, None) == "R003"
    other = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-OTHER", "T", db.now()))
    assert w.hub.next_roll(other, None, None, None) == "R001"                    # per project


# ---- item 9: an iPhone needs an Apple marker, not just an IMG_ name ------------------------------------------------------------------------
def test_img_name_alone_is_not_an_iphone():
    from dit import camprofile
    def f(rel, **tech):
        return {"rel": rel, "size": 1000, "tech": tech}
    assert camprofile.detect([f("DCIM/101ABCDE/IMG_0001.MOV")])["id"] != "iphone"
    assert camprofile.detect([f("DCIM/101ABCDE/IMG_0001.MOV", make="Canon")])["id"] != "iphone"
    assert camprofile.detect([f("DCIM/101ABCDE/IMG_0001.MOV", make="Apple", model="iPhone 15 Pro")])["id"] == "iphone"      # metadata make / model
    assert camprofile.detect([f("DCIM/100APPLE/IMG_0001.MOV")])["id"] == "iphone"                                           # the Apple folder pattern


# ---- item 12: the hand-off folder carries the thumbnail report and the clip report ----------------------------------------------------------
def test_handover_has_the_thumbnail_report_and_the_clip_report(lite, monkeypatch):
    from helpers_lite import seed, tech
    from dit import guard, reports
    jid = seed(lite, [{"rel": "CLIPS/A001_C001.mov", "size": 10_000_000, "tech": tech(4.0)}, {"rel": "CLIPS/A001_C002.mov", "size": 8_000_000, "tech": tech(2.0)}])
    out = os.path.join(lite.root, "drive-A")
    os.makedirs(out)
    monkeypatch.setattr(reports, "_roots_for_project", lambda pid: [(out, None)])
    monkeypatch.setattr(guard, "prove", lambda root, uuid_check=True: None)
    monkeypatch.setattr(guard, "safe_mkdirs", lambda root, rel: os.makedirs(os.path.join(root, rel), exist_ok=True) or os.path.join(root, rel))
    folders = reports.handover(lite.did)
    assert len(folders) == 1
    names = sorted(os.path.relpath(os.path.join(dp, f), folders[0]) for dp, _, fs in os.walk(folders[0]) for f in fs)
    assert any(n.startswith("thumbnail_reports/") and n.endswith(".pdf") for n in names), names
    assert any(n.startswith("thumbnail_reports/") and n.endswith(".html") for n in names)
    assert any(n.startswith("clip_reports/") and n.endswith(".pdf") for n in names)
    assert any(n.startswith("clip_reports/") and n.endswith(".html") for n in names)
    assert "day_report.pdf" in names and "report_notes.txt" not in names                 # nothing failed
    html = open(os.path.join(folders[0], [n for n in names if n.startswith("clip_reports/") and n.endswith(".html")][0])).read()
    assert "A001_C001.mov" in html


# ---- item 13: FX6 and C70 have library rows ------------------------------------------------------------------------------------------------
def test_fx6_and_c70_have_sourced_rows():
    fx6 = calc.formats("FX6")
    assert len(fx6) >= 5 and all(r["source"].startswith("https://") and r["mbps"] for r in fx6)
    assert {r["fps"] for r in fx6} >= {24, 25, 29.97, 50, 59.94} and all(r["verified"] is False for r in fx6)       # nothing claimed as maker-verified
    c70 = calc.formats("C70")
    assert c70 and c70[0]["mbps"] == 410.0 and c70[0]["source"].startswith("https://")
    assert calc.rate("Sony FX6", fps=25)["mbps"] > 0


# ---- END ----
