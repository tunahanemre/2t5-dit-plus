"""GoPro naming, grouping, identity and display (dit/gopro.py). A fixture tree of a real HERO8 Black card (GH, THM, WAV, GL, GOPR stills, MISC/version.txt), a HEVC (GX) card,
the older GOPR / GP01 scheme and a burst. Naming rules are the ones in the module docstring (GoPro's own naming article + the sample card)."""
import os
from helpers_lite import lite
import pytest
from dit import gopro, ident, takes


def F(*names):
    return [{"rel": n, "size": 1000, "tech": {}} for n in names]


HERO8 = ["DCIM/100GOPRO/GH018953.MP4", "DCIM/100GOPRO/GH028953.MP4", "DCIM/100GOPRO/GH038953.MP4", "DCIM/100GOPRO/GH018953.THM", "DCIM/100GOPRO/GH028953.THM", "DCIM/100GOPRO/GH038953.THM",
         "DCIM/100GOPRO/GH018953.WAV", "DCIM/100GOPRO/GH028953.WAV", "DCIM/100GOPRO/GH038953.WAV", "DCIM/100GOPRO/GL018953.LRV", "DCIM/100GOPRO/GL028953.LRV", "DCIM/100GOPRO/GL038953.LRV",
         "DCIM/100GOPRO/GH018954.MP4", "DCIM/100GOPRO/GH018954.THM", "DCIM/100GOPRO/GL018954.LRV", "DCIM/100GOPRO/GOPR8951.JPG", "DCIM/leinfo.sav", "MISC/version.txt"]


@pytest.mark.parametrize("name,kind,enc,chap,num", [
    ("GH018953.MP4", "video", "AVC", 1, "8953"), ("GX023456.MP4", "video", "HEVC", 2, "3456"), ("GL018953.LRV", "proxy", None, 1, "8953"), ("GH018953.THM", "thumb", "AVC", 1, "8953"),
    ("GH028953.WAV", "audio", "AVC", 2, "8953"), ("GOPR1234.MP4", "video", None, 0, "1234"), ("GP011234.MP4", "video", None, 1, "1234"), ("GOPR1234.JPG", "photo", None, 0, "1234"),
])
def test_parse_documented_names(name, kind, enc, chap, num):
    p = gopro.parse(name)
    assert p and (p["kind"], p["encoding"], p["chapter"], p["number"]) == (kind, enc, chap, num)


def test_parse_series_and_other_scheme_names():
    assert gopro.parse("G0231111.JPG")["kind"] == "series" and gopro.parse("G0231111.JPG")["series"] == "023"      # burst / time-lapse: group 023, file 1111
    assert gopro.parse("GPAA7112.JPG")["kind"] == "photo" and gopro.parse("GS_3456.JPG")["kind"] == "photo" and gopro.parse("GS012345.360")["kind"] == "video360"
    for bad in ("IMG_0001.JPG", "C0001.MP4", "GL018953.MP4", "GH01895.MP4", "notes.txt", "DJI_0001.MP4"):
        assert gopro.parse(bad) is None, bad


def test_groups_chapters_with_audio_proxies_and_thumbnails_as_one_take():
    tk = {t["number"]: t for t in gopro.group(F(*HERO8))}
    t = tk["8953"]
    assert t["chapters"] == 3 and t["encoding"] == "AVC" and t["scheme"] == "hero" and t["missing"] == []
    assert [os.path.basename(m) for m in t["members"]] == ["GH018953.MP4", "GH028953.MP4", "GH038953.MP4"]
    assert len(t["audio"]) == 3 and len(t["proxies"]) == 3 and len(t["thumbs"]) == 3
    assert t["label"] == "GoPro 8953" and gopro.label(t, 658.7) == "GoPro 8953 · 3 chapters · 10:59"
    assert t["line"] == "GH018953–GH038953 · RAW audio (WAV)" and t["note"] == "with low-res proxies and thumbnails"
    assert "LRV" not in t["line"] + t["note"] and "THM" not in t["line"] + t["note"]                           # the display never names the proxy / thumbnail files
    assert tk["8954"]["chapters"] == 1 and tk["8954"]["audio"] == []


def test_missing_chapter_is_reported():
    t = gopro.group(F("A/GH018953.MP4", "A/GH038953.MP4"))[0]
    assert t["missing"] == [2]


def test_hevc_card_and_old_scheme_and_burst():
    gx = gopro.group(F("DCIM/100GOPRO/GX010001.MP4", "DCIM/100GOPRO/GX020001.MP4", "DCIM/100GOPRO/GL010001.LRV"))
    assert gx[0]["encoding"] == "HEVC" and gx[0]["chapters"] == 2
    old = gopro.group(F("DCIM/100GOPRO/GOPR1234.MP4", "DCIM/100GOPRO/GP011234.MP4", "DCIM/100GOPRO/GP021234.MP4", "DCIM/100GOPRO/GOPR1234.THM", "DCIM/100GOPRO/GOPR1234.LRV"))
    assert old[0]["scheme"] == "legacy" and old[0]["chapters"] == 3 and old[0]["missing"] == [] and old[0]["number"] == "1234"
    burst = gopro.group(F(*["DCIM/100GOPRO/G023%04d.JPG" % n for n in range(1111, 1121)]))
    assert len(burst) == 1 and burst[0]["kind"] == "series" and len(burst[0]["members"]) == 10 and "10 photos" in gopro.label(burst[0])


def test_raw_audio_wav_belongs_to_its_video_take_not_a_recorder():
    assert gopro.is_camera_audio("DCIM/100GOPRO/GH018953.WAV") and gopro.is_camera_audio("GOPR1234.WAV")
    assert not gopro.is_camera_audio("ZOOM0001.WAV") and not gopro.is_camera_audio("A001_C001.wav")


def test_takes_group_uses_the_gopro_module_and_keeps_every_file_in_a_take():
    tks = takes.group(F(*HERO8))
    g = [t for t in tks if t.get("gopro")]
    assert {t["gopro"]["number"] for t in g} == {"8953", "8954"}
    seen = [r for t in tks for r in t["members"] + t["sidecars"]]
    assert sorted(seen) == sorted(HERO8)                                                                 # every file in exactly one take


EVIDENCE = [  # what the card's own files said (the order the reader found them in): the generic guesses come first and are wrong
    {"kind": "folder/naming", "field": "format", "value": "Canon EOS R5 (stills body, DCIM movies)", "source": "GH018953.MP4"},
    {"kind": "folder/naming", "field": "format", "value": "GoPro (HERO6 Black to HERO13 Black, MAX, MAX2, HERO, LIT HERO)", "source": "DCIM"},
    {"kind": "folder/naming", "field": "format", "value": "Sound recorder (Sound Devices, Zoom, Tascam, Zaxcom, Nagra ...)", "source": "GH018953.WAV"},
    {"kind": "sidecar", "field": "model", "value": "HERO8 Black", "source": "MISC/version.txt"},
    {"kind": "clip-meta", "field": "camera", "value": "GoPro AVC encoder", "source": "DCIM/100GOPRO/GH018953.MP4"},
]


def test_identity_resolves_to_the_gopro_model_and_never_a_canon_guess():
    g = gopro.identity(EVIDENCE)
    assert g["label"] == "GoPro HERO8 Black" and g["maker"] == "GoPro" and g["model"] == "HERO8 Black"
    assert any("version.txt" in b for b in g["basis"]) and any("GoPro AVC encoder" in b for b in g["basis"])
    assert any("Canon EOS R5" in o for o in g["overruled"])
    assert ident.detect(EVIDENCE)["label"] == "GoPro HERO8 Black"


def test_decide_names_the_detected_camera_instead_of_saying_nothing_is_clear():
    d = ident.decide({"items": EVIDENCE, "formats": ["gopro"], "model": "HERO8 Black", "serial": None, "letters": [], "reels": [], "sidecars": []}, [], None)
    assert d["action"] == "ask" and d["level"] == "detected" and d["detected"]["label"] == "GoPro HERO8 Black"
    assert "GoPro HERO8 Black" in d["reason"] and "no registered card" not in d["reason"] and d["reason"].rstrip().endswith(".")


def test_read_evidence_on_a_gopro_tree_has_no_canon_dcim_guess(tmp_path):
    for rel in HERO8:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * 16)
    (tmp_path / "MISC" / "version.txt").write_text('{"camera type":"HERO8 Black","firmware version":"HD8.01.02.51.00"}')
    ev = ident.read_evidence(str(tmp_path))
    vals = " | ".join(i["value"] for i in ev["items"])
    assert "Canon" not in vals and "Sound recorder" not in vals and "GoPro" in vals and "HERO8 Black" in vals
    assert ident.detect(ev["items"])["label"] == "GoPro HERO8 Black"


def test_one_prefilled_step_offers_to_add_the_detected_camera(lite):
    """A card whose own files name the camera, in a project with no camera: ONE offer 'Add GoPro HERO8 Black as Cam A and file this card under it'."""
    import json
    from helpers_lite import seed
    from dit import db, projects, chain
    jid = seed(lite, [{"rel": "DCIM/100GOPRO/GH018953.MP4", "size": 10, "tech": {}}])
    db.run("UPDATE job SET camera_id=NULL, identity='unresolved', guess_json=? WHERE id=?", (json.dumps({"evidence": {"items": EVIDENCE}}), jid))
    db.run("DELETE FROM camera WHERE project_id=(SELECT project_id FROM job WHERE id=?)", (jid,))
    job = db.one("SELECT * FROM job WHERE id=?", (jid,))
    offer = chain.Hub.detected_offer(None, job)
    assert offer == {"label": "GoPro HERO8 Black", "camera_label": "Cam A", "maker": "GoPro", "model": "HERO8 Black"}
    cid = projects.add_camera(job["project_id"], offer["camera_label"], offer["maker"], offer["model"])
    assert projects.next_camera_label(job["project_id"]) == "Cam B" and db.one("SELECT model FROM camera WHERE id=?", (cid,))["model"] == "HERO8 Black"
    db.run("UPDATE job SET identity='resolved' WHERE id=?", (jid,))
    assert chain.Hub.detected_offer(None, db.one("SELECT * FROM job WHERE id=?", (jid,))) is None       # nothing to offer once it is filed


def test_a_gopro_encoder_name_is_not_a_camera_mismatch():
    """Live was raised for the very camera the card names. The encoder string names no model."""
    from dit import chain
    cam = {"brand": "GoPro", "model": "HERO8 Black"}
    assert chain.Hub.model_agrees(cam, {"GoPro AVC encoder"}) and chain.Hub.model_agrees(cam, {"GoPro HEVC encoder", "HERO8 Black"})
    assert not chain.Hub.model_agrees({"brand": "Sony", "model": "ILME-FX6"}, {"GoPro AVC encoder"})                 # a Sony card whose clips say GoPro is still a mismatch
    assert not chain.Hub.model_agrees(cam, {"Canon EOS R5"}) and chain.Hub.model_agrees(cam, {"Lavf59"})

