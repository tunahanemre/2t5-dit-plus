"""NLE export of synced clips: FCPXML (validated against Apple's DTD), FCP7 XML (parsed back), ALE with Sound TC (parsed back), EDL (parsed back), AAF (read back with pyaaf2)."""
import os, re
import xml.etree.ElementTree as ET
import numpy as np
import pytest
from helpers_lite import lite
import avsynth as S
from test_avsync import R, mic, sl, wav_card, cam_card
from dit import avsync, nle, slate, db, config

DTD = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/av-sync/dtd/FCPXMLv1_10.dtd"


@pytest.fixture
def scene(lite, monkeypatch):
    monkeypatch.setattr(config, "VOLUMES", "/nonexistent-volumes-root")          # the sandbox lives on STUDIO-SYS-01; real exports are refused there
    """One 90 s take: the boom recorder split (0-40 s, 44-90 s), a second recorder (lav) 0.52 s late, camera A and camera B. Circled, scene 5, take 3."""
    x = S.speech(100, R, 9)
    lav = mic(x, 31, 0.8)
    b1, br1 = wav_card(lite, "BOOM1", sl(x, 0, 40), "10:00:00:00", serial="BOOMSN")
    b2, br2 = wav_card(lite, "BOOM2", sl(x, 44, 46), "10:00:44:00", serial="BOOMSN")
    lv, lr = wav_card(lite, "LAV", sl(lav, 0.52, 90), "10:00:00:13", serial="LAVSN", ch=2)
    cams = [cam_card(lite, n, mic(sl(x, 0, 90), s), "10:00:00:00", creation="2026-11-07T10:00:00Z") for n, s in (("CAMA", 40), ("CAMB", 41))]
    avsync.sweep()
    for vj, vr in cams:
        slate.set_fields(vj, vr, {"scene": "5", "shot": "2B", "take": "3", "circled": True, "caption": "hero walk & talk"})
    lite.out = os.path.join(lite.root, "out"); os.makedirs(lite.out)
    lite.cams, lite.sound = cams, [(b1, br1), (b2, br2), (lv, lr)]
    return lite


def run(sc, target, **kw):
    pid = db.one("SELECT id FROM project")["id"]
    return nle.run({"target": target, "scope": {"kind": "project", "id": pid}, "folder": sc.out, **kw})


def test_fcpxml_is_valid_against_apples_dtd_and_holds_the_sync(scene):
    r = run(scene, "fcpx")
    p = r["files"][0]
    assert p.endswith(".fcpxml") and r["clips"] == 2
    from lxml import etree
    doc = etree.parse(p)
    if os.path.exists(DTD):
        dtd = etree.DTD(open(DTD))
        doc2 = etree.fromstring(re.sub(rb"<!DOCTYPE[^>]*>", b"", open(p, "rb").read()))
        assert dtd.validate(doc2), dtd.error_log.filter_from_errors()[:5]
    root = ET.parse(p).getroot()
    assert root.get("version") == "1.10"
    ev = root.find("library/event")
    assert ev.get("name").startswith("D01")
    spine = ev.find("project/sequence/spine")
    syncs = spine.findall("sync-clip")
    assert len(syncs) == 2
    sc0 = syncs[0]
    primary = sc0.find("asset-clip[@audioRole='dialogue.camera-scratch']")
    assert primary is not None and all(a.get("active") == "0" for a in primary.findall("audio-channel-source"))     # camera scratch kept, switched off
    lanes = sc0.findall("asset-clip[@srcEnable='audio']")
    assert len(lanes) == 3                                                                                       # boom part 1, boom part 2 (same lane), lav (own lane)
    assert sorted({l.get("lane") for l in lanes}) == ["-1", "-2"] or sorted({l.get("lane") for l in lanes}) == ["-1", "-2"][::-1]
    assert "Scene 5" in sc0.find("note").text and "Take 3" in sc0.find("note").text and "CIRCLED" in sc0.find("note").text
    assert any(md.get("key") == "com.apple.proapps.studio.scene" and md.get("value") == "5" for md in sc0.iter("md"))
    lav = [l for l in lanes if "LAV" in l.get("name")][0]
    # the lav file starts 0.52 s into the take: its source in-point is where the clip's first frame lands in the file (negative offset -> timeline offset 0.52 s later)
    assert abs(float(eval(lav.get("start").rstrip("s") or 0)) - 0.0) < 1e-6 and abs(float(eval(lav.get("offset").rstrip("s"))) - (float(eval(sc0.get("start").rstrip("s"))) + 0.52)) < 1e-3
    assert not r["warnings"] or all("confidence below" not in w for w in r["warnings"])


def test_premiere_and_resolve_xmeml_parse_back(scene):
    for target in ("premiere", "resolve"):
        r = run(scene, target)
        root = ET.parse(r["files"][0]).getroot()
        assert root.tag == "xmeml" and root.get("version") == "5"
        seq = root.find("project/children/sequence")
        assert seq.find("rate/timebase").text == "25" and seq.find("rate/ntsc").text == "FALSE"
        vtrack = seq.find("media/video/track")
        assert len(vtrack.findall("clipitem")) == 2
        atracks = seq.findall("media/audio/track")
        assert len(atracks) == 1 + 4 + 2                                                                         # camera scratch + boom (4 ch) + lav (2 ch)
        scratch = atracks[0].findall("clipitem")
        assert len(scratch) == 2 and all(c.find("enabled").text == "FALSE" for c in scratch)                    # disabled, not deleted
        boom_ch1 = atracks[1].findall("clipitem")
        assert len(boom_ch1) == 4                                                                                # 2 parts x 2 cameras, end to end on one track
        starts = sorted(int(c.find("start").text) for c in boom_ch1)
        assert starts[0] == 0 and starts[1] == 100 * 0 + 44 * 25 and starts[2] == 90 * 25 and starts[3] == 90 * 25 + 44 * 25
        lav1 = atracks[5].findall("clipitem")[0]
        assert int(lav1.find("start").text) == 13 and int(lav1.find("in").text) == 0                              # 0.52 s = 13 frames later, from the file's start
        li = seq.find("media/video/track/clipitem/logginginfo")
        assert li.find("scene").text == "5" and li.find("good").text == "TRUE"
        ids = {f.get("id") for f in root.iter("file") if f.find("pathurl") is not None}
        assert all(f.get("id") in ids for f in root.iter("file"))                                                 # every reference resolves


def test_avid_ale_has_sound_tc_and_the_edl_parses(scene):
    r = run(scene, "avid")
    ale_path = [f for f in r["files"] if f.endswith(".ale")][0]
    lines = open(ale_path).read().split("\n")
    cols = lines[lines.index("Column") + 1].split("\t")
    assert "Sound TC" in cols and "Sync Method" in cols and "Scene" in cols
    rows = [l.split("\t") for l in lines[lines.index("Data") + 1:] if l]
    cam = [row for row in rows if row[cols.index("Name")].startswith("CLIP")]
    assert len(cam) == 2
    # the boom file's TC at the clip's first frame is 10:00:00:00; the Sound TC column carries a timecode, not a number
    assert all(re.fullmatch(r"\d\d:\d\d:\d\d:\d\d", row[cols.index("Sound TC")]) for row in cam)
    assert all(row[cols.index("Scene")] == "5" and row[cols.index("Take")] == "3" for row in cam)
    sounds = [row for row in rows if row[cols.index("Name")].startswith("S")]
    assert len(sounds) == 3 and all(row[cols.index("Recorder")] for row in sounds)
    r2 = run(scene, "edl")
    ed = open(r2["files"][0]).read().splitlines()
    ev = [l for l in ed if re.match(r"^\d{3}  ", l)]
    assert sum(" V " in l for l in ev) == 2 and sum(" AA " in l for l in ev) == 6
    assert ed[0].startswith("TITLE:") and ed[1].startswith("FCM:")
    # record times are contiguous: the second clip begins where the first one ends
    v = [l.split() for l in ev if " V " in l]
    assert v[0][-1] == v[1][-2]


def test_aaf_when_pyaaf2_is_present_and_the_errors(scene):
    r = run(scene, "avid")
    try:
        import aaf2
    except ImportError:
        pytest.skip("pyaaf2 missing")
    aafs = [f for f in r["files"] if f.endswith(".aaf")]
    assert aafs, r["warnings"]
    with aaf2.open(aafs[0], "r") as f:
        comps = list(f.content.compositionmobs())
        assert len(comps) == 1 and len(list(comps[0].slots)) >= 1 + 2
    # no synced clips -> a plain refusal that says why; a clip scope with one unsynced clip lists it
    db.run("DELETE FROM av_sync")
    pid = db.one("SELECT id FROM project")["id"]
    with pytest.raises(ValueError, match="no synced clips"):
        nle.run({"target": "fcpx", "scope": {"kind": "project", "id": pid, "only_paired": True}, "folder": scene.out})
    for tg in ("fcpx", "premiere", "resolve", "avid"):                 # by default the clips without sound still go out, with their own camera audio
        r = run(scene, tg)
        assert r["clips"] >= 1 and any("own camera audio" in w for w in r["warnings"]), tg
    with pytest.raises(ValueError):
        nle.run({"target": "nope", "scope": {"kind": "project", "id": 1}, "folder": scene.out})
