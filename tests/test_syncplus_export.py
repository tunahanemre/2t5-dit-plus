"""SYNC+ E1 (exports), R1 (Dailies / RAW), N1 (names). Structure only: no editing app is opened; the files are parsed back."""
import hashlib, json, os, re, shutil, time
import xml.etree.ElementTree as ET
import numpy as np
import pytest
import avsynth as S
from sp_rig import sp, add, make_set, sweep, tree, wait_batch, R, mic  # noqa: F401
from dit import db, syncplus, synclanes, syncexport, avsync, nle, nle_check, names, guard, syncroutes


@pytest.fixture
def loaded(sp):
    m = make_set(sp)
    add(sp, sp.media)
    sweep(sp.session)
    return sp, m


def run_export(sp_, target="resolve", **kw):
    r = syncexport.start(sp_.session, {"target": target, "folder": sp_.out, **kw})
    for _ in range(600):
        st = syncexport.status(r["export"])
        if st["state"] != "running":
            return st
        time.sleep(0.2)
    raise AssertionError("export did not finish")


def xml_of(st, suffix=".xml"):
    p = next(f["path"] for f in st["files"] if f["path"].endswith(suffix))
    return ET.parse(p).getroot(), p


def md5s(path):
    out = {}
    for dp, dn, fn in os.walk(path):
        for n in fn:
            out[os.path.join(dp, n)] = hashlib.md5(open(os.path.join(dp, n), "rb").read()).hexdigest()
    return out


def test_resolve_export_files_track_names_start_tc_and_markers(loaded):
    sp, m = loaded
    before = md5s(sp.media)
    st = run_export(sp, "resolve")
    assert st["state"] == "done", st
    names_ = sorted(f["name"] for f in st["files"])
    stem = "Test session"
    assert names_ == ["%s - Resolve.xml" % stem], names_                     # plain export: the timeline file only
    root, p = xml_of(st)
    seqs = root.findall(".//sequence")
    assert len(seqs) == 1                                                  # one stacked sequence for the session, no multicam group sequences
    sq = seqs[0]
    assert "(multicam)" not in (sq.findtext("name") or "") and not str(sq.get("id") or "").startswith("seq-mc-")
    assert sq.findtext("./timecode/string") == "01:00:00:00" and sq.findtext("./timecode/frame") == str(25 * 3600)
    # a track name on EVERY track, video AND audio; one video track per camera
    vt = sq.findall("./media/video/track")
    at = sq.findall("./media/audio/track")
    assert vt and at and all(t.get("MZ.TrackName") for t in vt + at), [t.attrib for t in vt + at]
    assert sorted(t.get("MZ.TrackName") for t in vt) == ["A cam", "B cam"]
    assert {t.get("MZ.TrackName") for t in at} >= {"Boom", "Lav1", "Lav2", "Mix"}
    # the originals are untouched and nothing else was made beside them
    assert md5s(sp.media) == before
    # the track names stay inside the XML (MZ.TrackName); no script file is written
    assert {"A cam", "Boom"} <= {t.get("MZ.TrackName") for t in root.iter("track")}
    # an existing name is never overwritten
    st2 = run_export(sp, "resolve")
    assert all(re.search(r" - \d\.|-2", f["name"]) or f["name"].endswith("-2.xml") or "-2" in f["name"] for f in st2["files"]), [f["name"] for f in st2["files"]]
    assert md5s(sp.media) == before


def test_premiere_edl_avid_fcpxml_file_names_and_start_tc(loaded):
    sp, m = loaded
    out = {}
    for t in ("premiere", "edl", "avid", "fcpx"):
        st = run_export(sp, t)
        assert st["state"] == "done", (t, st)
        out[t] = sorted(f["name"] for f in st["files"])
    s = "Test session"
    assert out["premiere"] == ["%s - Premiere.xml" % s]
    assert any(n.endswith(".edl") for n in out["edl"]) and any(n.endswith(".ale") for n in out["avid"]) and any(n.endswith("Final Cut Pro.fcpxml") for n in out["fcpx"])
    # the EDL record side starts at 01:00:00:00
    edl = open(os.path.join(sp.out, next(n for n in out["edl"] if n.endswith(".edl")))).read()
    assert re.search(r"V\s+C\s+\d\d:\d\d:\d\d:\d\d \d\d:\d\d:\d\d:\d\d 01:00:00:00 ", edl)
    fx = ET.parse(os.path.join(sp.out, next(n for n in out["fcpx"] if n.endswith(".fcpxml")))).getroot()
    assert fx.find(".//sequence").get("tcStart") in ("3600s",)


def test_nle_check_passes_and_fails_on_a_corrupted_offset(loaded):
    sp, m = loaded
    st = run_export(sp, "premiere")
    assert st["recheck"] == "Sound offsets re-checked to the frame: all match."
    days, _s, _i = nle.collect({"kind": "project", "id": sp.session}, nle.clean_options({}))
    root, p = xml_of(st)
    good = nle_check.run("premiere", [p], days)
    assert good["ok"], good
    bad = p.replace(".xml", "-corrupt.xml")
    txt = open(p).read()
    # shift every audio clip start by 7 frames in a COPY
    txt2 = re.sub(r"(<audio>.*?</audio>)", lambda mm: re.sub(r"<start>(\d+)</start>", lambda s: "<start>%d</start>" % (int(s.group(1)) + 7), mm.group(1), flags=re.S), txt, flags=re.S)
    assert txt2 != txt
    open(bad, "w").write(txt2)
    chk = nle_check.run("premiere", [bad], days)
    assert not chk["ok"] and chk["problems"]


def test_mixed_frame_rates_warn_default_to_most_common_and_split_per_rate(sp):
    x = S.speech(8, R, 2)
    for nm_, fps, tc in (("A001C001.mov", 25, "10:00:00:00"), ("A001C002.mov", 25, "10:01:00:00"), ("A001C003.mov", 24, "10:02:00:00")):
        S.make_video(os.path.join(sp.media, "CARD_A", nm_), mic(x), R, fps, tc, "2026-11-07T10:00:00Z")
    add(sp, sp.media)
    pv = syncexport.preview(sp.session, {"target": "resolve"})
    assert pv["sequence_fps"] == 25 and pv["can_split_by_rate"] and any(w["id"] == "mixed_rates" for w in pv["warnings"])
    assert sorted((r["fps"], r["n"]) for r in pv["rates"]) == [(24.0, 1), (25.0, 2)]
    st = run_export(sp, "resolve", multicam="off")
    root, p = xml_of(st)
    day = [s for s in root.findall(".//sequence")][0]
    assert day.findtext("./rate/timebase") == "25"                          # the most common rate, not the first clip's (24 would sort first by name only if it came first)
    assert any("different frame rates" in w and "One sequence per frame rate" in w for w in st["warnings"])
    st2 = run_export(sp, "resolve", multicam="off", one_per_rate=True)
    root2, _p = xml_of(st2)
    seqs = root2.findall(".//sequence")
    assert sorted(s.findtext("./rate/timebase") for s in seqs) == ["24", "25"] and len(seqs) == 2


def test_path_prefix_and_edl_reels_map(sp):
    x = S.speech(8, R, 2)
    # two cards with the SAME reel name on two cameras: the EDL reel is made unique and the JSON carries the map
    for card in ("CARD_X", "CARD_Y"):
        S.make_video(os.path.join(sp.media, card, "A001C001.mov"), mic(x), R, 25, "10:00:00:00", "2026-11-07T10:00:00Z")
    add(sp, sp.media)
    st = run_export(sp, "edl")
    edl_txt = open(next(f["path"] for f in st["files"] if f["path"].endswith(".edl"))).read()
    reels = {ln.split()[1] for ln in edl_txt.splitlines() if re.match(r"^\d{3}\s", ln) and "V" in ln.split()[2:3]}
    assert len(reels) == 2                                                   # the reel names were made unique in the EDL itself
    st = run_export(sp, "resolve", multicam="off", path_prefix={"from": os.path.realpath(sp.media), "to": "/Volumes/Shared/media"})
    txt = open(next(f["path"] for f in st["files"] if f["path"].endswith(".xml"))).read()
    assert "/Volumes/Shared/media/" in txt and os.path.realpath(sp.media) not in txt


def test_export_folder_guard(loaded, monkeypatch):
    sp, m = loaded
    src = os.path.realpath(os.path.join(sp.media, "CARD_A"))
    inside = os.path.join(src, "out")
    os.makedirs(inside)
    for bad in (src, inside, os.path.realpath(sp.media), os.path.dirname(os.path.realpath(sp.media))):
        with pytest.raises(ValueError) as e:
            syncexport.start(sp.session, {"target": "resolve", "folder": bad})
        assert str(e.value) == "Choose a folder that is not one of your media folders.", bad
    # SYNC+'s own data folder, iCloud, Drive mirror
    assert "data folder" in syncexport.folder_check(sp.session, os.path.join(sp.data, "x"))
    assert "iCloud" in syncexport.folder_check(sp.session, "/Users/x/Library/Mobile Documents/com~apple~CloudDocs/x")
    assert "Google Drive" in syncexport.folder_check(sp.session, "/Users/x/Library/CloudStorage/GoogleDriveACCOUNT/My Drive/y")
    # excluded / system / drive-copy volumes, whether or not they are mounted
    monkeypatch.setattr(syncexport.config, "VOLUMES", "/Volumes")      # test mode points the volumes folder at a private empty one; an excluded NAME is refused from the text of the path, no drive is touched
    monkeypatch.setitem(guard._REG["names"], guard._norm("STUDIO-SYS-01"), ("off_limits", False))      # a drive is excluded because its role is Off limits / Ignore (the role registry, no longer a built-in name list)
    for v in ("STUDIO-SYS-02", "STUDIO-SYS-01", "STUDIO-VAULT-A", "ARCH05"):
        assert "excluded" in (syncexport.folder_check(sp.session, "/Volumes/%s/out" % v) or ""), v
    # a camera card
    card = os.path.join(sp.root, "vols", "CARD1")
    os.makedirs(os.path.join(card, "DCIM"))
    monkeypatch.setattr(syncexport.config, "VOLUMES", os.path.join(sp.root, "vols"))
    assert "camera card" in syncexport.folder_check(sp.session, os.path.join(card, "out"))
    # low free space
    monkeypatch.setattr(guard, "free_bytes", lambda p: 1000)
    with pytest.raises(ValueError):
        syncexport.start(sp.session, {"target": "resolve", "folder": sp.out})
    monkeypatch.undo()


def test_default_export_folder_is_marked_and_skipped_when_its_parent_is_dropped(loaded, monkeypatch):
    sp, m = loaded
    root = os.path.join(sp.out, "Exports")                                 # internal disk: STUDIO-SYS-01 is an excluded volume, never an export target
    monkeypatch.setenv("DIT_SYNC_EXPORT_ROOT", root)
    r = syncexport.start(sp.session, {"target": "resolve"})
    for _ in range(300):
        if syncexport.status(r["export"])["state"] != "running":
            break
        time.sleep(0.2)
    assert syncexport.status(r["export"])["state"] == "done"
    folder = syncexport.default_folder(sp.session)
    assert os.path.exists(os.path.join(folder, ".2t5-sync-plus-output"))
    os.makedirs(os.path.join(root, "x"), exist_ok=True)
    real = os.path.realpath(root)
    fl, sk, _n = syncplus.walk_root(real, os.stat(real).st_dev, time.time() + 30, 100)
    assert not [f for f in fl if "Test session" in f[0]]                   # its own output folder is skipped as a source


def test_preview_warnings_changed_offline_and_unverified_names(loaded):
    sp, m = loaded
    pv = syncexport.preview(sp.session, {"target": "resolve"})
    ids = {w["id"] for w in pv["warnings"]}
    assert "track_names_unverified" in ids and pv["track_names"].startswith("Track names are in the file.")
    f = db.one("SELECT d.root, f.rel FROM job_file f JOIN job_dest d ON d.job_id=f.job_id AND d.role='A' WHERE f.rel LIKE '%B001C001.mov'")
    p = os.path.join(f["root"], f["rel"])
    os.utime(p, (time.time() + 5, time.time() + 5))
    assert "changed" in {w["id"] for w in syncexport.preview(sp.session, {"target": "resolve"})["warnings"]}
    os.rename(p, p + ".gone")
    try:
        assert "offline" in {w["id"] for w in syncexport.preview(sp.session, {"target": "resolve"})["warnings"]}
    finally:
        os.rename(p + ".gone", p)


def test_names_reach_xml_ale_json_and_the_originals_stay_untouched(loaded):
    sp, m = loaded
    before = md5s(sp.media)
    synclanes.track_action(sp.session, {"action": "rename", "track": "video|A cam", "name": "Wide"}, "sp")
    snd_track = synclanes.lanes(sp.session)["tracks"]["sound"][0]["id"]
    synclanes.track_action(sp.session, {"action": "rename", "track": snd_track, "name": "Rig"}, "sp")
    j = next(c for c in avsync.load_clips(sp.session) if c["kind"] == "sound")
    names.set_name(sp.session, "file", names.file_ref(j["job_id"], j["rel"]), 1, "Dialog")
    st = run_export(sp, "resolve")
    root, p = xml_of(st)
    got = {t.get("MZ.TrackName") for t in root.iter("track")}
    assert {"Wide", "Dialog"} <= got and "A cam" not in got
    ale = run_export(sp, "avid")
    txt = open(next(f["path"] for f in ale["files"] if f["path"].endswith(".ale"))).read()
    assert "Dialog" in txt
    assert md5s(sp.media) == before and not [n for dp, dn, fn in os.walk(sp.media) for n in fn if "Dialog" in n or "Wide" in n]


# ------------------------------------------------------------------------------------------------------------ R1: Dailies / RAW
def test_dailies_are_recognized_attached_and_export_falls_back_on_a_timecode_difference(loaded):
    sp, m = loaded
    dd = os.path.join(sp.root, "dailies")
    x = m["x"]
    # same stem, same timecode, same length as A001C001.mov -> its dailies
    S.make_video(os.path.join(dd, "A001C001_proxy.mov"), mic(x[:R * 6], 5), R, 25, "10:00:12:00", "2026-11-07T10:00:12Z")
    # same stem but a DIFFERENT timecode -> not used
    S.make_video(os.path.join(dd, "B001C001_proxy.mov"), mic(x[R * 3:R * 9], 6), R, 25, "10:00:16:00", "2026-11-07T10:00:15Z")
    d = add(sp, dd)
    assert any(w == "Matched 1 file as dailies of existing clips." for w in d["warnings"]), d["warnings"]
    assert any(w.startswith("Not used as dailies of B001C001: its timecode is 10:00:16:00, the original's is 10:00:15:00.") for w in d["warnings"]), d["warnings"]
    assert db.one("SELECT COUNT(*) n FROM sp_dailies")["n"] == 1
    lan = synclanes.lanes(sp.session)
    assert lan["media_mode"] == "raw" and lan["media"]["dailies_available"] and lan["media"]["dailies_label"] == "Dailies"
    # default is RAW
    st = run_export(sp, "resolve", multicam="off")
    assert st["state"] == "done"
    assert "A001C001_proxy" not in open(next(f["path"] for f in st["files"] if f["path"].endswith(".xml"))).read()          # RAW: the dailies file is not linked
    # Dailies mode: A links the dailies (RAW reel / name / timecode kept, dailies audio disabled), B has none and falls back
    st = run_export(sp, "resolve", multicam="off", media="dailies")
    assert st["state"] == "done", st
    root, p = xml_of(st)
    fa = next(f for f in root.iter("file") if f.findtext("name") == "A001C001.mov" and f.find("pathurl") is not None)
    assert "A001C001_proxy.mov" in fa.findtext("pathurl")                    # the link is the dailies file
    assert fa.findtext("./timecode/string") == "10:00:12:00"                  # the RAW's timecode
    assert fa.findtext("./timecode/reel/name") == "A001"                      # the RAW's reel
    scratch = [ci for ci in root.iter("clipitem") if "(camera scratch)" in (ci.findtext("name") or "") and "A001C001" in ci.findtext("name")]
    assert scratch and all(ci.findtext("enabled") == "FALSE" for ci in scratch)
    assert any("no dailies" in w for w in st["warnings"])
    pv = syncexport.preview(sp.session, {"target": "resolve", "media": "dailies"})
    assert any(w["id"] == "no_dailies" and w["text"] == "2 clips have no dailies: playing RAW." for w in pv["warnings"])


def test_dailies_with_a_wrong_timecode_at_export_time_fall_back(loaded):
    sp, m = loaded
    va = next(c for c in avsync.load_clips(sp.session) if c["name"] == "A001C001.mov")
    bad = S.make_video(os.path.join(sp.root, "dail", "A001C001_proxy.mov"), mic(m["x"][:R * 6], 5), R, 25, "10:00:20:00", "2026-11-07T10:00:12Z")
    db.run("INSERT OR REPLACE INTO sp_dailies(project_id,job_id,rel,path,size,state) VALUES(?,?,?,?,?,'attached')", (sp.session, va["job_id"], va["rel"], bad, os.path.getsize(bad)))
    st = run_export(sp, "resolve", multicam="off", media="dailies")
    assert "A001C001_proxy.mov" not in open(next(f["path"] for f in st["files"] if f["path"].endswith(".xml"))).read()
    assert any("timecode or length differed" in w for w in st["warnings"])


def test_dailies_none_yet_and_there_is_no_dailies_maker(loaded):
    sp, m = loaded
    lan = synclanes.lanes(sp.session)
    assert lan["media"] == {"mode": "raw", "dailies_available": False, "dailies_label": "Dailies (none yet)"}
    syncplus.settings_set({"media_mode": "dailies"})
    assert synclanes.lanes(sp.session)["media_mode"] == "raw"             # no dailies at all: the choice is disabled and RAW plays
    paths = [rx.pattern for _m, rx, _f in syncroutes.ROUTES]
    assert not [p for p in paths if "dailies" in p and "treat" not in p]  # the only dailies route attaches a file; nothing makes one
    import inspect
    assert "make_dailies" not in inspect.getsource(syncroutes) and "proxy.request" not in inspect.getsource(syncroutes)


def test_three_cameras_over_one_song_export_one_stacked_sequence_and_no_multicam(sp, monkeypatch):
    """3 cameras over one shared song export as 1 sequence with 3 stacked camera video tracks aligned vertically to the song, each clip's sound linked under it,
    and zero multicam elements in FCP7 XML, FCPXML, Avid ALE/AAF, and EDL."""
    from fractions import Fraction
    from test_nle import DTD
    monkeypatch.setenv("DIT_SYNC_TRACKS", "fixed")
    sp.session = syncplus.new_session("Test session")["id"]
    song = S.speech(26, R, 301)
    S.write_wav(os.path.join(sp.media, "SOUND", "SONG.WAV"), np.stack([song, song * 0.9], axis=1), R, 24,
                tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Sound Devices", originator_ref="USSDVDSN301",
                ixml={"SCENE": "1", "TAPE": "S01", "USER": {"SERIAL": "SN301"}, "TIMECODE_RATE": "25/1"}, tracks=["MixL", "MixR"], date="2026-11-07", time="10:00:00")
    # 3 cameras starting at 2s, 5s, 7s into SONG.WAV (even with bogus/different camera dates and unjammed timecodes)
    S.make_video(os.path.join(sp.media, "CAM_A", "CAMA.mov"), mic(song[2 * R:18 * R], 11), R, 25, "01:10:00:00", "2020-01-02T01:10:00Z")
    S.make_video(os.path.join(sp.media, "CAM_B", "CAMB.mov"), mic(song[5 * R:20 * R], 12), R, 25, "05:22:00:00", "2024-06-10T05:22:00Z")
    S.make_video(os.path.join(sp.media, "CAM_C", "CAMC.mov"), mic(song[7 * R:21 * R], 13), R, 25, "09:45:00:00", "2026-11-07T09:45:00Z")
    add(sp, [os.path.join(sp.media, d) for d in ("SOUND", "CAM_A", "CAM_B", "CAM_C")])
    sweep(sp.session)

    # 1. Resolve FCP7 XML
    st_xml = run_export(sp, "resolve")
    assert st_xml["state"] == "done" and st_xml["recheck"] == "Sound offsets re-checked to the frame: all match.", st_xml
    xroot, xp = xml_of(st_xml, ".xml")
    xtxt = open(xp, encoding="utf-8").read()
    assert "seq-mc-" not in xtxt and "(multicam)" not in xtxt
    seqs = xroot.findall("./project/children/sequence")
    assert len(seqs) == 1
    seq = seqs[0]
    vtracks = seq.findall("./media/video/track")
    assert len(vtracks) == 3, [t.attrib for t in vtracks]
    by_tname = {t.get("MZ.TrackName"): t.findall("clipitem") for t in vtracks}
    assert set(by_tname) == {"CAM_A", "CAM_B", "CAM_C"}
    assert all(len(cis) == 1 for cis in by_tname.values())
    st_a = int(by_tname["CAM_A"][0].findtext("start"))
    st_b = int(by_tname["CAM_B"][0].findtext("start"))
    st_c = int(by_tname["CAM_C"][0].findtext("start"))
    assert st_a == 0 and abs((st_b - st_a) - 75) <= 1 and abs((st_c - st_a) - 125) <= 1, (st_a, st_b, st_c)

    # 2. Final Cut Pro FCPXML 1.10
    st_fcpx = run_export(sp, "fcpx")
    assert st_fcpx["state"] == "done" and st_fcpx["recheck"] == "Sound offsets re-checked to the frame: all match.", st_fcpx
    froot, fp = xml_of(st_fcpx, ".fcpxml")
    ftxt = open(fp, encoding="utf-8").read()
    for forbidden in ("<multicam", "<mc-angle", "<mc-clip"):
        assert forbidden not in ftxt, forbidden
    if os.path.exists(DTD):
        from lxml import etree
        dtd = etree.DTD(open(DTD))
        doc = etree.fromstring(re.sub(rb"<!DOCTYPE[^>]*>", b"", open(fp, "rb").read()))
        assert dtd.validate(doc), dtd.error_log.filter_from_errors()[:5]
    projs = froot.findall("./library/event/project")
    assert len(projs) == 1
    tl_scs = projs[0].findall("./sequence/spine//sync-clip")
    assert len(tl_scs) == 3
    lanes = {sc.get("lane"): sc for sc in tl_scs}
    assert set(lanes) == {"1", "2", "3"}, [sc.attrib for sc in tl_scs]
    tsec = lambda s: Fraction(0) if s in (None, "", "0s") else (Fraction(s[:-1]) if "/" in s else Fraction(int(s[:-1])))
    offs = sorted(float(tsec(sc.get("offset"))) for sc in tl_scs)
    assert abs(offs[0] - 0.0) < 0.05 and abs(offs[1] - 3.0) <= 0.05 and abs(offs[2] - 5.0) <= 0.05, offs

    # 3. Avid ALE + AAF
    st_avid = run_export(sp, "avid")
    assert st_avid["state"] == "done", st_avid
    ale_p = next(f["path"] for f in st_avid["files"] if f["path"].endswith(".ale"))
    ale_lines = open(ale_p, encoding="utf-8").read().splitlines()
    ale_cols = ale_lines[ale_lines.index("Column") + 1].split("\t")
    for forbidden_col in ("Angle", "Multicam Group", "Angle Offset"):
        assert forbidden_col not in ale_cols, ale_cols
    aaf_files = [f["path"] for f in st_avid["files"] if f["path"].endswith(".aaf")]
    if aaf_files:
        import aaf2
        with aaf2.open(aaf_files[0], "r") as af:
            comps = list(af.content.compositionmobs())
            assert len(comps) == 1
            pslots = [sl for sl in comps[0].slots if str(sl.media_kind).lower() == "picture"]
            assert len(pslots) == 3, [(sl.name, sl.media_kind) for sl in comps[0].slots]

    # 4. EDL + UI wording check
    st_edl = run_export(sp, "edl")
    assert st_edl["state"] == "done", st_edl
    edl_p = next(f["path"] for f in st_edl["files"] if f["path"].endswith(".edl"))
    assert "MULTICAM" not in open(edl_p, encoding="utf-8").read()
    pv = syncexport.preview(sp.session, {"target": "resolve"})
    assert "multicam" not in pv and not any("multicam" in (w.get("text") or "").lower() for w in pv["warnings"]), pv
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sp_js = open(os.path.join(root_dir, "ui", "sync-plus.js"), encoding="utf-8").read()
    assert "multicam" not in sp_js.lower()


def test_same_camera_overlapping_clips_never_collide_on_one_track(sp):
    """Overlapping clips assigned to the same camera track spill onto an extra video track for that camera so no track ever holds colliding clips."""
    song = S.speech(24, R, 302)
    S.write_wav(os.path.join(sp.media, "SOUND", "SONG.WAV"), np.stack([song, song], axis=1), R, 24,
                tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Sound Devices", originator_ref="USSDVDSN302",
                ixml={"SCENE": "1", "TAPE": "S02", "USER": {"SERIAL": "SN302"}, "TIMECODE_RATE": "25/1"}, tracks=["MixL", "MixR"], date="2026-11-07", time="10:00:00")
    S.make_video(os.path.join(sp.media, "CAM_A", "CAMA1.mov"), mic(song[2 * R:14 * R], 21), R, 25, "10:00:02:00", "2026-11-07T10:00:02Z")
    S.make_video(os.path.join(sp.media, "CAM_A", "CAMA2.mov"), mic(song[8 * R:20 * R], 22), R, 25, "10:00:08:00", "2026-11-07T10:00:08Z")
    S.make_video(os.path.join(sp.media, "CAM_B", "CAMB1.mov"), mic(song[4 * R:18 * R], 23), R, 25, "10:00:04:00", "2026-11-07T10:00:04Z")
    add(sp, sp.media)
    # Force both CAMA1 and CAMA2 onto the same camera track 'video|CAM_A' even though their synced spans [2..14s] and [8..20s] overlap
    va = [c for c in avsync.load_clips(sp.session) if c["name"] in ("CAMA1.mov", "CAMA2.mov")]
    synclanes.track_action(sp.session, {"action": "assign", "clips": [{"job_id": c["job_id"], "rel": c["rel"]} for c in va], "track": "video|CAM_A"}, "sp")
    sweep(sp.session)

    st = run_export(sp, "resolve")
    assert st["state"] == "done" and st["recheck"] == "Sound offsets re-checked to the frame: all match.", st
    xroot, _ = xml_of(st, ".xml")
    seq = xroot.find("./project/children/sequence")
    vtracks = seq.findall("./media/video/track")
    assert len(vtracks) == 3, [t.get("MZ.TrackName") for t in vtracks]
    for tr in vtracks + seq.findall("./media/audio/track"):
        cis = sorted(tr.findall("clipitem"), key=lambda c: int(c.findtext("start")))
        for a, b in zip(cis, cis[1:]):
            assert int(b.findtext("start")) >= int(a.findtext("end")), (tr.get("MZ.TrackName"), a.findtext("name"), b.findtext("name"))
