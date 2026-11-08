"""Exports with names, on/off channels, mono families, multicam groups, drift pieces and the independent export check. Structure verified only: nothing here opens an editing program
(track-header names in Premiere / Resolve and Resolve's import of FCPXML multicam stay unverified until a real export from his machines)."""
import json, os, re
import xml.etree.ElementTree as ET
import numpy as np
import pytest
from helpers_lite import lite
import avsynth as S
from test_avsync import R, mic, sl, wav_card, cam_card
from test_nle import scene, run, DTD
from dit import avsync, nle, nle_check, names, db, multicam, ale, export

PID = lambda: db.one("SELECT id FROM project")["id"]


def boom_key(sc):
    return avsync.recorder_key(next(c for c in avsync.load_clips(PID()) if c["key"] == sc.sound[0]))


def test_unknown_option_values_are_a_plain_error(scene):
    for bad in ({"multicam": "yes"}, {"drift": "stretch"}, {"channels_on": "some"}, {"not_placed": "top"}):
        with pytest.raises(ValueError) as e:
            run(scene, "premiere", **bad)
        assert "Option" in str(e.value)


def test_renamed_channels_reach_every_file_and_the_rename_warning_appears_once(scene):
    b1 = scene.sound[0]
    names.set_name(PID(), "recorder", boom_key(scene), 1, "Host")
    names.set_name(PID(), "camaudio", names.cam_ref("CAMA"), 1, "Cam scratch")
    r = run(scene, "premiere")
    root = ET.parse(r["files"][0]).getroot()
    nm = [c.findtext("name") for c in root.iter("clipitem")]
    assert any(n.startswith("SBOOM") and n.endswith(" Host") for n in nm) and not any(n.startswith("SBOOM") and n.endswith(" Boom") for n in nm)
    assert sum(1 for w in r["warnings"] if w.startswith("Channel names are renamed here only")) == 1
    f = run(scene, "fcpx")
    x = open(f["files"][0], encoding="utf-8").read()
    assert 'role="dialogue.Host"' in x
    e = run(scene, "edl")
    assert "1 Host" in open(e["files"][0]).read()
    side = [p for p in r["files"] if p.endswith("names and angles.json")][0]
    js = json.load(open(side))
    assert any(c["name"] == "Host" for ch in js["channels"] for c in ch["channels"]) and "names_version" in js
    # names=False keeps the file's own names and drops the warning
    q = run(scene, "premiere", names=False)
    assert not any(w.startswith("Channel names are renamed") for w in q["warnings"])
    assert any(n.startswith("SBOOM") and n.endswith(" Boom") for n in [c.findtext("name") for c in ET.parse(q["files"][0]).getroot().iter("clipitem")])
    # a rename made AFTER an export is counted
    names.set_name(PID(), "recorder", boom_key(scene), 2, "Lav A")
    again = run(scene, "premiere")
    assert again["names_stale"]["count"] >= 1


def test_iso_channels_are_off_and_the_mix_is_on_by_default_in_all_exports_and_all_overrides(scene):
    r = run(scene, "premiere")
    root = ET.parse(r["files"][0]).getroot()
    en = {}
    for c in root.find("project/children/sequence").iter("clipitem"):
        n = c.findtext("name")
        if n.startswith("SBOOM"):
            en[n.split()[-1]] = c.findtext("enabled")
    assert en == {"Boom": "FALSE", "Lav1": "FALSE", "Lav2": "FALSE", "Mix": "TRUE"}
    lav = {c.findtext("name").split()[-1]: c.findtext("enabled") for c in root.find("project/children/sequence").iter("clipitem") if c.findtext("name").startswith("SLAV")}
    assert set(lav.values()) == {"TRUE"}                                            # a file with no mix track: everything on
    f = run(scene, "fcpx")
    x = ET.parse(f["files"][0]).getroot()
    ev = x.find("library/event")
    act = {a.get("role"): a.get("active") for ac in ev.iter("asset-clip") if ac.get("name", "").startswith("SBOOM1") for a in ac.findall("audio-channel-source")}
    assert act["dialogue.Boom"] == "0" and act["dialogue.Mix"] == "1"
    assert {a.get("active") for ac in ev.iter("asset-clip") if ac.get("name", "").startswith("SLAV") for a in ac.findall("audio-channel-source")} == {"1"}
    a = run(scene, "premiere", channels_on="all")
    assert all(c.findtext("enabled") == "TRUE" for c in ET.parse(a["files"][0]).getroot().find("project/children/sequence").iter("clipitem") if c.findtext("name").startswith("SBOOM"))
    # a person switches the Boom on
    names.set_name(PID(), "recorder", boom_key(scene), 1, "", on=True)
    r2 = run(scene, "premiere")
    on1 = [c.findtext("enabled") for c in ET.parse(r2["files"][0]).getroot().find("project/children/sequence").iter("clipitem") if c.findtext("name").startswith("SBOOM1.WAV Boom")]
    assert set(on1) == {"TRUE"}


def test_multicam_groups_in_fcpxml_xmeml_edl_ale_and_json(scene):
    avsync.sweep()
    multicam.sweep(audio_ok=True, force=True)
    p = multicam.groups_payload(PID())
    assert len(p["groups"]) == 1 and len(p["groups"][0]["angles"]) == 2
    names.set_name(PID(), "angle", names.cam_ref("CAMA"), 0, "A cam")
    names.set_name(PID(), "group", p["groups"][0]["gid"], 0, "Walk and talk")
    f = run(scene, "fcpx")
    path = f["files"][0]
    if os.path.exists(DTD):
        from lxml import etree
        dtd = etree.DTD(open(DTD))
        doc = etree.fromstring(re.sub(rb"<!DOCTYPE[^>]*>", b"", open(path, "rb").read()))
        assert dtd.validate(doc), dtd.error_log.filter_from_errors()[:6]
    root = ET.parse(path).getroot()
    mcs = list(root.iter("multicam"))
    assert len(mcs) == 1
    assert [a.get("name") for a in mcs[0].findall("mc-angle")][:2] == ["A cam", "CAMB"] and any(a.get("name", "").startswith("Sound") for a in mcs[0].findall("mc-angle"))
    assert len(list(root.iter("mc-clip"))) == 2 and f["groups"] == 1
    assert root.find("library/event/project/sequence/spine/mc-clip").get("name") == "Walk and talk"
    # the recorder file sits ONCE in the group (not once per camera)
    assert sum(1 for a in mcs[0].iter("asset-clip") if a.get("name", "").startswith("SBOOM1")) == 1
    x = run(scene, "premiere")
    xr = ET.parse(x["files"][0]).getroot()
    seqs = [s.findtext("name") for s in xr.findall("project/children/sequence")]
    assert "Walk and talk (multicam)" in seqs
    gs = [s for s in xr.findall("project/children/sequence") if s.findtext("name") == "Walk and talk (multicam)"][0]
    assert len(gs.findall("media/video/track")) == 2
    vnames = [c.findtext("name") for c in gs.findall("media/video/track/clipitem")]
    assert vnames[0].startswith("A cam | ") and vnames[1].startswith("CAMB | ")
    d = run(scene, "edl")
    assert "* MULTICAM GROUP Walk and talk ANGLE A cam" in open(d["files"][0]).read()
    side = json.load(open([p_ for p_ in x["files"] if p_.endswith(".json")][0]))
    assert side["groups"][0]["name"] == "Walk and talk" and [a["angle"] for a in side["groups"][0]["angles"]] == ["A cam", "CAMB"]
    off = run(scene, "premiere", multicam="off")
    assert "(multicam)" not in " ".join(s.findtext("name") for s in ET.parse(off["files"][0]).getroot().findall("project/children/sequence"))
    jobs = export.scope_jobs({"kind": "project", "id": PID()})[0]
    data, _w = ale.build(jobs, {"groups": ["general", "sync"], "match": "source_file"})
    lines = data.decode().splitlines()
    cols = lines[lines.index("Column") + 1].split("\t")
    rows = [l.split("\t") for l in lines[lines.index("Data") + 1:] if l]
    mc = [(r[cols.index("Angle")], r[cols.index("Multicam Group")]) for r in rows if r[cols.index("Angle")]]
    assert ("A cam", "Walk and talk") in mc and len(mc) == 2


def test_the_independent_check_passes_and_fails_when_an_offset_is_corrupted(scene):
    r = run(scene, "premiere")
    assert r["checks"]["ok"] and r["checks"]["items"] and all(abs(i["want_frames"] - i["got_frames"]) <= 1 for i in r["checks"]["items"])
    assert {i["source"] for i in r["checks"]["items"]} >= {"timecode"}
    f = run(scene, "fcpx")
    assert f["checks"]["ok"]
    # corrupt a_at_v0 by 3 frames in the stored row (a copy of the row, the way a bad write would)
    row = db.one("SELECT id, links_json FROM av_sync WHERE kind='auto' AND vjob=? AND vrel=? ORDER BY id DESC LIMIT 1", scene.cams[0])
    lks = json.loads(row["links_json"])
    lks[0]["a_at_v0"] += 3 * R // 25
    db.run("UPDATE av_sync SET links_json=? WHERE id=?", (json.dumps(lks), row["id"]))
    bad = run(scene, "premiere")
    assert not bad["checks"]["ok"] and any("frames from where its timecode puts it" in w for w in bad["warnings"]), (bad["checks"], bad["warnings"])
    badx = run(scene, "fcpx")
    assert not badx["checks"]["ok"]


def test_a_take_with_sound_that_slips_is_exported_as_pieces_and_drift_off_writes_one(lite, monkeypatch):
    monkeypatch.setattr(__import__("dit.config", fromlist=["x"]), "VOLUMES", "/nonexistent-volumes-root")
    dur = 150
    x = S.speech(dur + 10, R, 6)
    wj, wr = wav_card(lite, "SND", x)
    cam = mic(sl(x, 5.0, dur))
    cut = 75 * R
    cam = np.concatenate([cam[:cut], cam[cut + int(0.16 * R):]])                      # the camera lost 4 frames of sound half way
    cam_card(lite, "CAM", cam, "10:00:05:00", creation="2026-11-07T10:00:05Z")
    avsync.sweep()
    out = os.path.join(lite.root, "out")
    os.makedirs(out)
    pid = PID()
    r = nle.run({"target": "premiere", "scope": {"kind": "project", "id": pid}, "folder": out})
    root = ET.parse(r["files"][0]).getroot()
    lane = [c for c in root.find("project/children/sequence").iter("clipitem") if c.findtext("name").startswith("SSND.WAV Boom")]
    assert len(lane) >= 3 and any("pieces of sound" in w for w in r["warnings"])
    ends = sorted((int(c.findtext("start")), int(c.findtext("end"))) for c in lane)
    vend = int(root.find("project/children/sequence").find("media/video/track/clipitem/end").text)
    assert ends[0][0] == 0 and all(ends[i][1] == ends[i + 1][0] for i in range(len(ends) - 1)) and ends[-1][1] == vend           # butted end to end over the whole picture: no gap, no overlap
    srcs = [int(c.findtext("in")) - int(c.findtext("start")) for c in sorted(lane, key=lambda c: int(c.findtext("start")))]
    assert srcs == sorted(srcs) and srcs[-1] - srcs[0] >= 3                         # the offset steps by whole frames as the slip grows
    o = nle.run({"target": "premiere", "scope": {"kind": "project", "id": pid}, "folder": out, "drift": "off"})
    one = [c for c in ET.parse(o["files"][0]).getroot().find("project/children/sequence").iter("clipitem") if c.findtext("name").startswith("SSND.WAV Boom")]
    assert len(one) == 1 and any("drift over 1 frame" in w for w in o["warnings"])


def test_drift_pieces_follow_the_linear_slip_within_half_a_frame_and_tile_the_take():
    fps, rate = 25.0, 48000
    lk = {"seg": [0.0, 720.0], "a_at_v0": 0, "rate": rate, "drift_flag": True, "drift_samples": 3 * rate // 25, "drift_t_s": 700.0, "window_start_s": 0.0, "fps": fps, "name": "X"}
    pieces = nle.drift_pieces({"fps": fps}, lk, None, None)
    assert len(pieces) == 4                                                           # 3 frames over 700 s is 3.09 frames over the take
    assert pieces[0]["seg"][0] == 0 and pieces[-1]["seg"][1] == 720 and all(abs(pieces[i]["seg"][1] - pieces[i + 1]["seg"][0]) < 1e-6 for i in range(3))
    per_s = lk["drift_samples"] / 700.0
    for p in pieces:
        for t in (p["seg"][0], (p["seg"][0] + p["seg"][1]) / 2, p["seg"][1]):
            truth = per_s * t
            assert abs(p["a_at_v0"] - truth) / rate * fps <= 0.55                      # half a frame (plus rounding to a sample)
    assert nle.drift_pieces({"fps": fps}, {**lk, "drift_flag": False}, None, None) == [{**lk, "drift_flag": False}]


def test_two_mono_files_of_one_take_are_two_tracks_in_the_xmeml_and_two_lanes_in_the_fcpxml(lite, monkeypatch):
    monkeypatch.setattr(__import__("dit.config", fromlist=["x"]), "VOLUMES", "/nonexistent-volumes-root")
    from test_syncstatus import _mono_pair
    sj, x = _mono_pair(lite, "MONO")
    cam_card(lite, "CAM", mic(sl(x, 5, 20), 3), "10:00:05:00")
    avsync.sweep()
    out = os.path.join(lite.root, "out"); os.makedirs(out)
    spec = {"scope": {"kind": "project", "id": PID()}, "folder": out}
    r = nle.run({**spec, "target": "premiere"})
    seq = ET.parse(r["files"][0]).getroot().find("project/children/sequence")
    tr = seq.findall("media/audio/track")
    assert len(tr) == 1 + 2                                                           # the scratch + one track per mono file
    nm = sorted(c.findtext("name") for t in tr[1:] for c in t.findall("clipitem"))
    assert nm == ["BOOM.WAV Boom", "LAV.WAV Lav"]
    f = nle.run({**spec, "target": "fcpx"})
    lanes = {a.get("lane") for a in ET.parse(f["files"][0]).getroot().iter("asset-clip") if a.get("srcEnable") == "audio"}
    assert lanes == {"-1", "-2"}


def test_different_frame_rates_land_where_they_should_in_a_group(lite):
    z = np.zeros(R * 8, np.float32)
    cam_card(lite, "CAMA", z, "10:00:00:00", fps=25)
    cam_card(lite, "CAMB", z, "10:00:02:00", fps=24)
    avsync.sweep()
    multicam.sweep(audio_ok=True, force=True)
    g = multicam.groups_payload(PID())["groups"][0]
    assert g["fps"] == 25.0 and g["angles"][1]["start_samples"] == 2 * R and g["angles"][1]["start_frames"] == 50
    assert g["angles"][1]["dur_s"] == 8.0


def test_card_report_and_shoot_day_document_carry_the_sync_and_multicam_blocks(scene):
    from dit import reports, reports3
    avsync.sweep()
    multicam.sweep(audio_ok=True, force=True)
    g = multicam.groups_payload(PID())["groups"][0]
    names.set_name(PID(), "group", g["gid"], 0, "Walk and talk")
    doc = reports.card_doc(scene.cams[0][0])
    sync = [s for s in doc["sections"] if s.get("h", "").startswith("Sound sync")]
    assert sync and any(k == "Picture" for k, _v in sync[0]["kv"]) and "never holds up" in sync[0]["paras"][0]
    day_id = db.one("SELECT day_id FROM job WHERE id=?", (scene.cams[0][0],))["day_id"]
    d = reports3.shootday_doc(day_id)
    mc = [s for s in d["sections"] if s.get("h") == "Multicam"]
    assert mc and mc[0]["table"]["rows"][0][0] == "Walk and talk" and "CAMA" in mc[0]["table"]["rows"][0][1]
