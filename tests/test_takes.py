"""Takes: split and chaptered files shown as one take; relay / 6-hour clips stay separate; cards (not names) decide what is a duplicate.
All names and sizes are built from the makers' documented patterns (no real card has been seen)."""
import json
from conftest import new_project
from dit import takes, db, reports, api

GB = 1e9
def F(rel, size=1000, tc_in=None, tc_out=None, dur=None, fps=25):
    return {"rel": rel, "size": int(size), "tech": {"timecode": tc_in, "tc_out": tc_out, "duration": dur, "fps": fps}}
def ids(ts): return [(t["members"], t["sidecars"], t["kind"]) for t in ts]


def test_gopro_chapters_with_lrv_and_thm_are_one_take_and_other_numbers_are_other_takes():
    ts = takes.group([F("DCIM/100GOPRO/" + n) for n in ("GH010007.MP4", "GH020007.MP4", "GH030007.MP4", "GL010007.LRV", "GH010007.THM", "GH010008.MP4", "GL010008.LRV")])
    d = {t["id"]: t for t in ts}
    t7 = d["DCIM/100GOPRO/GH010007.MP4"]
    assert [m.split("/")[-1] for m in t7["members"]] == ["GH010007.MP4", "GH020007.MP4", "GH030007.MP4"] and len(t7["sidecars"]) == 2 and t7["kind"] == "chapters"
    assert d["DCIM/100GOPRO/GH010008.MP4"]["members"] == ["DCIM/100GOPRO/GH010008.MP4"] and len(d["DCIM/100GOPRO/GH010008.MP4"]["sidecars"]) == 1
    assert len(ts) == 2 and sum(t["n"] for t in ts) == 7                         # every file in exactly one take
    # a missing chapter is said, not hidden
    t = takes.group([F("GH010009.MP4"), F("GH030009.MP4")])[0]
    assert "02 missing" in t["note"]


def test_gopro_older_naming_and_hevc_x():
    t = takes.group([F("GOPR0001.MP4"), F("GP010001.MP4"), F("GP020001.MP4")])
    assert len(t) == 1 and len(t[0]["members"]) == 3
    t = takes.group([F("GX010002.MP4"), F("GX020002.MP4")])
    assert len(t) == 1


def test_insta360_lens_files_and_lrv_are_one_take():
    n = "VID_20261101_120000_%s_001.insv"
    ts = takes.group([F(n % "00"), F(n % "10"), F("LRV_20261101_120000_01_001.lrv"), F("VID_20261101_120500_00_002.insv"), F("VID_20261101_120500_10_002.insv")])
    assert len(ts) == 2 and all(t["kind"] == "lens files" for t in ts) and len(ts[0]["sidecars"]) == 1 and len(ts[0]["members"]) == 2


def test_sony_fat32_split_joined_by_timecode_and_a_new_clip_is_not():
    a = F("PRIVATE/M4ROOT/CLIP/C0001.MP4", 4.2e9, "10:00:00:00", "10:05:20:00", 320)
    b = F("PRIVATE/M4ROOT/CLIP/C0002.MP4", 4.2e9, "10:05:20:00", "10:10:40:00", 320)
    c = F("PRIVATE/M4ROOT/CLIP/C0003.MP4", 2.0e9, "10:10:40:01", "10:14:00:00", 200)
    d = F("PRIVATE/M4ROOT/CLIP/C0004.MP4", 4.2e9, "15:00:00:00", "15:05:20:00", 320)       # big, consecutive, but a different time of day: a new clip
    e = F("PRIVATE/M4ROOT/CLIP/C0005.MP4", 1e9, "15:05:30:00", "15:07:00:00", 100)
    ts = takes.group([a, b, c, d, e])
    assert [len(t["members"]) for t in ts] == [3, 2] or [len(t["members"]) for t in ts] == [3, 1, 1]
    assert len(ts[0]["members"]) == 3 and "timecode" in ts[0]["basis"]
    assert [len(t["members"]) for t in ts][1:] == [1, 1]                                    # C0004 / C0005 are not joined: the timecode jumps


def test_without_timecode_only_a_piece_at_the_4gb_limit_is_joined_and_it_says_so():
    ts = takes.group([F("CLIP/C0001.MP4", 4.2e9), F("CLIP/C0002.MP4", 3.0e9), F("CLIP/C0003.MP4", 1e9)])
    assert len(ts) == 2 and len(ts[0]["members"]) == 2 and "only" in ts[0]["basis"] and "check" in ts[0]["note"]
    assert len(takes.group([F("CLIP/C0001.MP4", 3.2e9), F("CLIP/C0002.MP4", 1e9)])) == 2      # 3.2 GB without timecode proof: separate


def FJ(rel, size, dur, date):
    return {"rel": rel, "size": int(size), "tech": {"timecode": None, "tc_out": None, "duration": dur, "fps": 25, "date": date}}


def test_fujifilm_xt20_4gb_split_is_one_take_by_the_file_end_time():
    """BREK finding 4 (synthetic, the numbers of the real X-T20 files): creation_time is stamped when a file CLOSES, so 0623 closes its own 70 s after 0622 closed."""
    a = FJ("DCIM/100_FUJI/DSCF0621.MOV", 3.61e9, 300.0, "2017-03-02T19:20:00.000000Z")                        # under the limit: never a split piece
    b = FJ("DCIM/100_FUJI/DSCF0622.MOV", 4131249984, 320.0, "2017-03-02T19:29:22.000000Z")
    c = FJ("DCIM/100_FUJI/DSCF0623.MOV", 905403584, 70.0, "2017-03-02T19:30:32.000000Z")
    ts = takes.group([a, b, c])
    assert [t["members"] for t in ts] == [["DCIM/100_FUJI/DSCF0621.MOV"], ["DCIM/100_FUJI/DSCF0622.MOV", "DCIM/100_FUJI/DSCF0623.MOV"]]
    assert ts[1]["kind"] == "split" and "creation time" in ts[1]["basis"] and ts[1]["note"] == ""
    far = FJ("DCIM/100_FUJI/DSCF0623.MOV", 905403584, 70.0, "2017-03-02T21:00:00.000000Z")                    # same number, hours later: a new clip
    assert len(takes.group([b, far])) == 2
    assert len(takes.group([b, dict(c, rel="DCIM/101_FUJI/DSCF0623.MOV")])) == 2                              # another folder: not joined
    assert len(takes.group([FJ("DCIM/100_FUJI/DSCF0622.MOV", 2.0e9, 320.0, "2017-03-02T19:29:22.000000Z"), c])) == 2   # previous file far below the limit
    nodate = lambda f: dict(f, tech=dict(f["tech"], date=None))
    ts = takes.group([nodate(b), nodate(c)])                                                                    # no time at all: size and number only, and it says so
    assert len(ts) == 1 and "only" in ts[0]["basis"] and "check" in ts[0]["note"]


def test_canon_6_hour_limit_and_exfat_big_files_stay_separate_clips():
    six = F("CONTENTS/CLIPS001/A001C001_261101AB_CANON.MXF", 40e9, "10:00:00:00", "15:59:59:24", 6 * 3600 - 1)         # over 4 GiB: cannot be a FAT32 piece
    nxt = F("CONTENTS/CLIPS001/A001C002_261101AC_CANON.MXF", 40e9, "16:00:00:00", "21:59:59:24", 6 * 3600 - 1)
    assert len(takes.group([six, nxt])) == 2
    # even a 3.99 GB-sized file whose clip ran ~6 h (variable bitrate) is a limit clip, not a split piece
    lim = F("CLIP/C0001.MP4", 3.99e9, "10:00:00:00", "15:59:00:00", 5.99 * 3600)
    assert len(takes.group([lim, F("CLIP/C0002.MP4", 1e9, "15:59:00:01", "16:10:00:00", 600)])) == 2
    # Canon FAT32 piece, same reel, consecutive clip, timecode continues: one take
    a = F("CONTENTS/CLIPS001/A001C001_261101AB_CANON.MXF", 4.1e9, "10:00:00:00", "10:08:00:00", 480)
    b = F("CONTENTS/CLIPS001/A001C002_261101AB_CANON.MXF", 1e9, "10:08:00:00", "10:10:00:00", 120)
    assert len(takes.group([a, b])) == 1
    # another reel letter is another clip
    assert len(takes.group([a, F("CONTENTS/CLIPS001/B001C002_261101AB_CANON.MXF", 1e9, "10:08:00:00", "10:10:00:00", 120)])) == 2


def test_relay_clips_on_two_cards_and_same_names_on_two_cards_are_never_merged_or_deduped():
    # relay: clip n on card 1 ends, clip n+1 starts on card 2 with contiguous timecode. Different cards = different jobs = never grouped.
    c1, c2 = [F("CLIP/C0001.MP4", 4.1e9, "10:00:00:00", "10:08:00:00", 480)], [F("CLIP/C0002.MP4", 1e9, "10:08:00:00", "10:10:00:00", 120)]
    assert len(takes.group(c1)) == 1 and len(takes.group(c2)) == 1
    rows = [{"card_key": "UUID-1", "rel": "CLIP/C0001.MP4", "checksum": "aa", "job_id": 1}, {"card_key": "UUID-2", "rel": "CLIP/C0001.MP4", "checksum": "bb", "job_id": 2},
            {"card_key": "UUID-1", "rel": "CLIP/C0001.MP4", "checksum": "aa", "job_id": 3}]            # card 1 offloaded twice
    kept = takes.dedupe_by_card(rows)
    assert sorted((r["card_key"], r["job_id"]) for r in kept) == [("UUID-1", 3), ("UUID-2", 2)]
    # same card, same name, DIFFERENT bytes (card reformatted and reused): both kept
    assert len(takes.dedupe_by_card([{"card_key": "U", "rel": "C0001.MP4", "checksum": "x", "job_id": 1}, {"card_key": "U", "rel": "C0001.MP4", "checksum": "y", "job_id": 2}])) == 2
    assert takes.card_key({"source_uuid": "U1", "card_label": "A01"}) == "U1" and takes.card_key({"source_uuid": None, "card_label": "A01"}) == "A01"


def _job_with(w, pid, state_tag, files, uuid):
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,camera_id,identity,source_name,source_uuid,card_label,total_files,total_bytes,algo,source_verified) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, 1, "done", db.now(), None, "resolved", state_tag, uuid, state_tag, len(files), sum(f["size"] for f in files), "xxh64", 1))
    for r in ("A", "B"):
        db.run("INSERT INTO job_dest(job_id,role,state) VALUES(?,?,?)", (jid, r, "complete"))
    for i, f in enumerate(files):
        db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state) VALUES(?,?,?,?,?)", (jid, f["rel"], f["size"], "h%s%d" % (state_tag, i), "done"))
        for r in ("A", "B"):
            db.run("INSERT INTO job_file_dest(job_id,rel,role,state,hash) VALUES(?,?,?,?,?)", (jid, f["rel"], r, "verified", "h%s%d" % (state_tag, i)))
        m = {"name": f["rel"].split("/")[-1], "size": f["size"], "technical": f["tech"], "checksum": {"algo": "xxh64", "value": "h%s%d" % (state_tag, i)}, "camera": {"label": "Cam A"}, "shooting_day": "D01"}
        db.run("INSERT INTO clip(job_id,rel,meta_json) VALUES(?,?,?)", (jid, f["rel"], json.dumps(m)))
    return jid


def test_report_and_library_show_a_take_once_with_every_file_listed(w):
    pid = new_project(w)
    day = db.one("SELECT id FROM shoot_day") or {"id": db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-01"))}
    files = [F("DCIM/100GOPRO/GH010007.MP4", 4e9, "01:00:00:00", "01:05:00:00", 300), F("DCIM/100GOPRO/GH020007.MP4", 1e9, "01:05:00:00", "01:07:00:00", 120), F("DCIM/100GOPRO/GL010007.LRV", 5e8),
             F("DCIM/100GOPRO/GH010008.MP4", 1e9, "02:00:00:00", "02:01:00:00", 60)]
    j1 = _job_with(w, pid, "G01", files, "UUID-G1")
    j1b = _job_with(w, pid, "G01", files, "UUID-G1")                      # the same card offloaded again
    j2 = _job_with(w, pid, "G02", [F("DCIM/100GOPRO/GH010008.MP4", 1e9, "03:00:00:00", "03:01:00:00", 60)], "UUID-G2")   # other card, same file name
    doc = reports.card_doc(j1)
    sec = next(s for s in doc["sections"] if s.get("clips") is not None)
    assert len(sec["clips"]) == 2                                          # 4 files -> 2 takes
    t = sec["clips"][0]
    assert "2 chapters" in t["name"] and t["name_disp"] == "GoPro 0007" and "with low-res proxies and thumbnails" in t["sub"] and t["size"] == 5.5e9 and t["duration"] and len(t["files_list"]) == 3 and t["v_A"] == "verified"
    assert any(k == "Takes" and "2 (4 files" in str(v) for k, v in next(s for s in doc["sections"] if s["h"] == "Offload")["kv"])
    csv = reports.render_csv(doc).decode()
    assert "GH020007.MP4" in csv and "Files in this take" in csv
    assert b"GH020007.MP4" in reports.render_json(doc) and b"GH020007.MP4" in reports.render_html(doc)
    lib = api.library()
    names = [(c["job_id"], c["name"]) for c in lib]
    assert not any(j == j1 for j, _ in names)                              # offloaded twice: the older job's rows are not listed again
    assert sum(1 for j, n in names if j == j1b) == 2 and sum(1 for j, n in names if j == j2) == 1       # the other card keeps its GH010008.MP4
    assert any("2 chapters" in n for j, n in names)
