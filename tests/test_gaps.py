"""Card safety C: the gap engine on seeded jobs and files (no disk images, no media)."""
import json
import pytest
from helpers_lite import lite
from dit import db, gaps, expect, projects


class Proj:
    def __init__(self, l, brand="Sony", model="FX6"):
        self.pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-GAPS-%d" % (db.one("SELECT COUNT(*) n FROM project")["n"] + 1), "T", db.now()))
        self.did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (self.pid, 1, "2026-11-07"))
        self.cams = {}
        self.brand, self.model, self.t = brand, model, 0

    def cam(self, label):
        if label not in self.cams:
            self.cams[label] = db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (self.pid, label, self.brand, self.model))
        return self.cams[label]

    def job(self, cam, card, names, state="done", uuid=None, size=100, day=None, started=None):
        self.t += 1
        jid = db.run("INSERT INTO job(project_id,day_id,state,created,started,camera_id,card_label,source_uuid,algo,total_files,total_bytes) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     (self.pid, day or self.did, state, db.now(), started or "2026-11-07T%02d:00:00" % (8 + self.t), self.cam(cam) if cam else None, card, uuid or "U-" + card, "xxh64", len(names), 0))
        for n in names:
            nm, sz = (n if isinstance(n, tuple) else (n, size))
            db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state) VALUES(?,?,?,?,?)", (jid, nm, sz, "h", "done"))
        return jid


def sony(*nums):
    return ["PRIVATE/M4ROOT/CLIP/C%04d.MP4" % n for n in nums]


def rep(pr, cam="Cam A"):
    gaps.bump()
    return next(c for c in gaps.compute(pr.pid)["cameras"] if c["label"] == cam)


def test_continuous_gap_across_two_cards_names_both_ends(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(*range(1, 13)))
    pr.job("Cam A", "A03", sony(*range(25, 30)))
    c = rep(pr)
    assert c["counter"]["mode"] == "continuous" and len(c["clip_gaps"]) == 1
    g = c["clip_gaps"][0]
    assert (g["from"], g["to"], g["count"]) == ("C0013", "C0024", 12) and set(g["touches_cards"]) == {"A01", "A03"}
    assert "Check whether a card is missing" in g["text"] and "unverified" in g["text"]


def test_per_card_restart_is_not_a_gap_and_gap_inside_a_card_is(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(1, 2, 3, 4))
    pr.job("Cam A", "A02", sony(1, 2, 4, 5))
    c = rep(pr)
    assert c["counter"]["mode"] == "per_card" and [g["from"] for g in c["clip_gaps"]] == ["C0003"] and c["clip_gaps"][0]["touches_cards"] == ["A02"]


def test_wrap_is_not_a_gap_and_restart_is_a_note(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(9990, 9991, 9992, 9998, 9999))
    pr.job("Cam A", "A02", sony(1, 2, 3))
    expect.merge_("camera", pr.cams["Cam A"], {"counter": "continuous"})            # the data alone reads a wrap as a restart (per card); the camera setting keeps one counter
    c = rep(pr)
    assert [g["from"] for g in c["clip_gaps"]] == ["C9993"] and any("wrapped" in r["text"] for r in c["restarts"])        # 9993-9997 is a real gap; 9999 -> 0001 is not
    pr.job("Cam A", "A03", sony(1, 2, 3, 5))
    c = rep(pr)
    assert any("restarted at C0001 on A03" in r["text"] for r in c["restarts"]) and "C0004" in [g["from"] for g in c["clip_gaps"]]


def test_reel_gap_and_reel_restart(lite):
    pr = Proj(lite, "RED", "Komodo")
    pr.job("Cam A", "A002", ["A002_C001_0818AB.R3D", "A002_C002_0818AB.R3D"])
    pr.job("Cam A", "A003", ["A003_C001_0818AB_001.R3D", "A003_C001_0818AB_002.R3D"])             # segments: one clip
    pr.job("Cam A", "A005", ["A005_C001_0818AB.R3D", "A005_C003_0818AB.R3D"])
    c = rep(pr)
    assert c["family"] == "red"
    # the card titles A002, A003, A005 name the same missing reel, so the camera sequence warning (which needs a typed reason) reports it once and replaces the reel gap read from the clip names
    assert c["reel_gaps"] == [] and [g["from"] for g in c["title_gaps"]] == ["A004"] and "card A004 is missing between A003 and A005" in c["title_gaps"][0]["text"]
    assert [g["from"] for g in c["clip_gaps"]] == ["A005_C002"]                     # the clip number, not the reel number
    pr2 = Proj(lite, "RED", "Komodo")                                               # cards titled by hand ("Untitled"): no title sequence, so the reel gap from the clip names stays
    pr2.job("Cam A", "Untitled", ["A002_C001_0818AB.R3D"], uuid="X1")
    pr2.job("Cam A", "Untitled", ["A005_C001_0818AB.R3D"], uuid="X2")
    c2 = rep(pr2)
    assert c2["title_gaps"] == [] and [g["from"] for g in c2["reel_gaps"]] == ["A003"]


def test_bmd_reads_clip_not_reel(lite):
    pr = Proj(lite, "Blackmagic", "Pocket 6K")
    pr.job("Cam A", "A001", ["A001_08151234_C001.braw", "A001_08151240_C002.braw", "A001_08151250_C004.braw"])
    c = rep(pr)
    assert c["family"] == "bmd" and [g["from"] for g in c["clip_gaps"]] == ["A001_C003"] and c["reel_gaps"] == []


def test_same_card_offloaded_twice_counts_once_and_same_name_on_two_cards_is_two_clips(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(1, 2, 3), uuid="U1")
    pr.job("Cam A", "A01", sony(1, 2, 3), uuid="U1")
    c = rep(pr)
    assert c["clips"] == 3 and c["clip_gaps"] == []
    pr.job("Cam A", "A02", sony(1, 2, 3), uuid="U2")
    assert rep(pr)["clips"] == 6


def test_failed_cancelled_and_queued_jobs_do_not_count(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(1, 2, 3))
    pr.job("Cam A", "A02", sony(4, 5, 6), state="failed")
    pr.job("Cam A", "A03", sony(7, 8, 9), state="cancelled")
    c = rep(pr)
    assert c["clips"] == 3 and c["clip_gaps"] == []


def test_same_camera_on_both_macs_is_one_unit_no_false_gap(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(*range(1, 13)))
    other = db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (pr.pid, "cam a ", "Sony", "FX6"))     # created offline on the other Mac: another row, the same camera
    j2 = pr.job("Cam A", "A02", sony(*range(13, 25)))
    db.run("UPDATE job SET camera_id=? WHERE id=?", (other, j2))
    c = rep(pr)
    assert c["clip_gaps"] == [] and c["clips"] == 24


def test_time_order_uses_started_not_job_id(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A02", sony(13, 14, 15), started="2026-11-07T14:00:00")           # the higher id arrives first by time on the other Mac: ids must not decide
    pr.job("Cam A", "A01", sony(1, 2, 3), started="2026-11-07T09:00:00")
    pr.job("Cam A", "A03", sony(16, 17, 18), started="2026-11-07T16:00:00")
    c = rep(pr)
    assert [g["from"] for g in c["clip_gaps"]] == ["C0004"] and c["order_guessed"] is True


def test_split_hint_never_suppresses(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", [("PRIVATE/M4ROOT/CLIP/C0003.MP4", 3_900_000_000), ("PRIVATE/M4ROOT/CLIP/C0005.MP4", 100), ("PRIVATE/M4ROOT/CLIP/C0001.MP4", 10)])
    g = rep(pr)["clip_gaps"]
    assert any(x["from"] == "C0004" and x["hint"] and "second part" in x["hint"] for x in g)


def test_gopro_chapters_and_stills_and_off_families(lite):
    pr = Proj(lite, "GoPro", "HERO12")
    pr.job("Cam A", "A01", ["DCIM/100GOPRO/GX010001.MP4", "DCIM/100GOPRO/GX020001.MP4", "DCIM/100GOPRO/GX010003.MP4", "DCIM/100GOPRO/GOPR0002.JPG", "DCIM/100GOPRO/GX010001.LRV"])
    c = rep(pr)
    assert c["family"] == "gopro" and c["clip_gaps"] == [] and c["clips"] == 3         # chapter 02 is no new clip; the JPG fills clip 2 (same counter); the LRV is a sidecar
    pr2 = Proj(lite, "Apple", "iPhone 15")
    pr2.job("Phone", "P1", ["DCIM/IMG_0001.MOV", "DCIM/IMG_0009.MOV"])
    c2 = rep(pr2, "Phone")
    assert c2["family"] == "iphone" and c2["off"] and c2["clip_gaps"] == [] and "no gap is reported" in c2["summary"]


def test_unparsed_names_are_counted_not_dropped(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(1, 2) + ["PRIVATE/M4ROOT/CLIP/weird.mp4", "PRIVATE/M4ROOT/CLIP/C0001M01.XML"])
    c = rep(pr)
    assert c["unparsed"]["count"] == 1 and c["unparsed"]["examples"] == ["weird.mp4"]                 # the XML sidecar is skipped by extension, not counted


def test_explain_reopen_and_growing_gap(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(1, 2, 3, 9))
    c = rep(pr)
    g = c["clip_gaps"][0]
    assert g["count"] == 5 and g["open_keys"]
    r = gaps.explain(pr.pid, "Cam A", "clip", g["keys"][:2], "C0004 to C0005", "Ayse Yilmaz", "false starts, deleted in camera")
    g = rep(pr)["clip_gaps"][0]
    assert len(g["open_keys"]) == 3 and g["explained"] is None                      # a range explanation covers only its keys
    gaps.explain(pr.pid, "Cam A", "clip", g["keys"][2:], "rest", "Ayse Yilmaz", "second take cut")
    g = rep(pr)["clip_gaps"][0]
    assert g["explained"] and g["explained"]["who"] == "Ayse Yilmaz" and not g["open_keys"]
    gaps.reopen(r["id"], "Bora Kaya", "it was not a false start")
    assert len(rep(pr)["clip_gaps"][0]["open_keys"]) == 2
    with pytest.raises(ValueError):
        gaps.explain(pr.pid, "Cam A", "clip", ['["clip","cam a","","x",77]'], "x", "Ayse Yilmaz", "a note")     # a key the engine does not report
    with pytest.raises(ValueError):
        gaps.explain(pr.pid, "Cam A", "clip", g["keys"][:1], "x", "A", "a note")                      # name too short
    with pytest.raises(ValueError):
        gaps.explain(pr.pid, "Cam A", "clip", g["keys"][:1], "x", "Ayse Yilmaz", "no")                # note too short


def test_explanation_of_one_run_does_not_silence_the_same_number_after_a_restart(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(1, 2, 3, 9, 10))
    c = rep(pr)
    gaps.explain(pr.pid, "Cam A", "clip", [k for k in c["clip_gaps"][0]["keys"]], "gap", "Ayse Yilmaz", "deleted in camera")
    pr.job("Cam A", "A02", sony(1, 2, 3, 9, 10))                                   # a reset: the same numbers again, a new run
    c = rep(pr)
    gs = c["clip_gaps"]
    assert len(gs) == 2 and sorted(bool(g["explained"]) for g in gs) == [False, True]


def test_append_only_triggers_and_replication_guard(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(1, 3))
    c = rep(pr)
    r = gaps.explain(pr.pid, "Cam A", "clip", c["clip_gaps"][0]["keys"], "t", "Ayse Yilmaz", "deleted in camera")
    for sql in ("UPDATE gap_note SET note='x'", "DELETE FROM gap_note"):
        with pytest.raises(Exception):
            db.run(sql)
    from dit import dual
    with dual.applying():                                 # the replication path may rewrite: it is insert-or-ignore, so it never does
        db.run("UPDATE gap_note SET note='peer' WHERE id=?", (r["id"],))


def test_expected_cards_fix_f7_f8(lite):
    pr = Proj(lite)
    expect.set_("day", pr.did, {"cards": "512, 512"})                                 # old card SIZES saved by the old form: ignored
    pr.job("Cam A", "A01", sony(1, 2))
    assert gaps.expected_cards(pr.pid, pr.did) is None
    expect.set_("day", pr.did, {"card_labels": "a01, A02, a03, a01"})
    assert expect.get("day", pr.did) == {"card_labels": ["A01", "A02", "A03"]}
    pr.job("Cam A", "a02", sony(3, 4), state="one_copy")
    pr.job("Cam A", "A03", sony(5, 6), state="failed")
    x = gaps.expected_cards(pr.pid, pr.did)
    assert x["arrived"] == ["A01"] and x["one_copy"] == ["A02"] and x["missing"] == ["A03"]       # failed does not arrive; a01 = A01
    expect.merge_("day", pr.did, {"fps": 25})
    assert expect.get("day", pr.did) == {"card_labels": ["A01", "A02", "A03"], "fps": 25.0}      # merge keeps the other keys
    expect.merge_("day", pr.did, {"card_labels": ["A01"]})
    assert expect.get("day", pr.did)["fps"] == 25.0
    with pytest.raises(ValueError):
        expect.merge_("day", pr.did, {"card_labels": ["x" * 41]})


def test_shim_and_card_gaps(lite):
    pr = Proj(lite)
    jid = pr.job("Cam A", "A01", sony(1, 2, 5))
    assert any("No clips C0003 to C0004" in s for s in expect.gaps(jid))
    cg = gaps.card_gaps(jid)
    assert cg["count"] == 1 and cg["clip"][0]["camera"] == "Cam A"


def test_camera_setting_beats_the_data(lite):
    pr = Proj(lite)
    pr.job("Cam A", "A01", sony(1, 2, 3))
    pr.job("Cam A", "A02", sony(7, 8, 9))
    assert [g["from"] for g in rep(pr)["clip_gaps"]] == ["C0004"]                    # default continuous: a gap
    expect.merge_("camera", pr.cams["Cam A"], {"counter": "per_card"})
    c = rep(pr)
    assert c["clip_gaps"] == [] and c["counter"]["mode"] == "per_card" and "camera setting" in c["counter"]["basis"]
