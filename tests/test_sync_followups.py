"""Sync follow-ups (2026-11-09): (1) "Separate sound recorder" per project and the day-level "No sound card offloaded" alert, (2) apostrophe / comma / dot allowed in names and escaped at
every sink. Synthetic media only (tests/helpers_lite + avsynth); no disk images."""
import csv, io, json, os, re, subprocess, time
import xml.etree.ElementTree as ET
import pytest
from helpers_lite import lite
import avsynth as S
from test_avsync import R, mic, sl, wav_card, cam_card
from test_nle import scene, run
from dit import avsync, syncstatus, notify, names, db, expect, clearance, export, nle, dailies, meta, config

NAMES = ["Sam's Lav", "Boom 1,2", "Mr. Smith"]


def pid():
    return db.one("SELECT id FROM project")["id"]


# ===================================================================================================================== 1. separate sound recorder
def sound_on(lite, tag, day_date, tc="03:00:00:00"):
    """A sound card on a chosen shooting day (wav_card always uses the default day)."""
    import numpy as np
    d = os.path.join(lite.root, tag)
    x = S.speech(20, R, 77)
    S.write_wav(os.path.join(d, "SOUND", "S%s.WAV" % tag), np.stack([x, x * .3], axis=1), R, 24, tc_samples=S.tc_samples_of(tc, 25), originator="Sound Devices 833", originator_ref="USSDVSN1",
                ixml={"SCENE": "1", "TAKE": "1", "TAPE": "R1", "USER": {"SERIAL": "SN1"}, "TIMECODE_RATE": "25/1"}, tracks=["Boom", "Mix"], date=day_date, time="03:00:00")
    return S.make_job(d, tag, ["SOUND/S%s.WAV" % tag], day_date=day_date)


def mos_picture(lite, tag, day_date="2026-11-07"):
    """A cinema-camera clip with NO camera audio."""
    d = os.path.join(lite.root, tag)
    S.make_video(os.path.join(d, "CLIP.mov"), None, R, 25, "10:00:00:00", day_date + "T10:00:00Z", dur=4.0)
    return S.make_job(d, tag, ["CLIP.mov"], day_date=day_date), "CLIP.mov"


def finished_ago(job_id, seconds):
    db.run("UPDATE job SET finished=? WHERE id=?", (time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - seconds)), job_id))


def active(kind):
    return db.q("SELECT * FROM alert WHERE kind=? AND active=1", (kind,))


def test_not_set_and_no_sound_anywhere_means_no_sound_expected(lite):
    vj, vr = mos_picture(lite, "ARRI1")
    avsync.sweep()
    st = syncstatus.card(vj)
    assert st["video"]["explained"]["nosound"] == 1 and st["video"]["waiting_sound_card"] == 0
    assert syncstatus.raise_sound_card_alerts(force=True) == {"raised": 0, "resolved": 0}


def test_not_set_with_a_sound_roll_on_another_day_waits_for_the_sound_card_and_alerts_after_the_grace(lite):
    sound_on(lite, "SNDD2", "2026-11-08")
    vj, vr = mos_picture(lite, "ARRI1", "2026-11-07")
    avsync.sweep()
    st = syncstatus.card(vj)
    assert st["video"]["waiting_sound_card"] == 1 and st["video"]["explained"]["nosound"] == 0
    assert st["items"][0]["state"] == "waiting_sound_card" and st["items"][0]["reason"].startswith("waiting for the sound card")
    un = syncstatus.annotate_unmatched()["video"]
    assert un and un[0]["waiting_sound_card"] and un[0]["explained"] is None and "no sound card offloaded for this day" in un[0]["reason"]
    assert not active("sync_unmatched_picture")                       # it is not an "unmatched picture": the day alert speaks for it
    finished_ago(vj, 60)
    assert syncstatus.raise_sound_card_alerts(force=True) == {"raised": 0, "resolved": 0}      # inside the grace time
    finished_ago(vj, 3600)
    assert syncstatus.raise_sound_card_alerts(force=True) == {"raised": 1, "resolved": 0}
    a = active("sync_sound_card")
    assert len(a) == 1 and a[0]["text"].startswith("No sound card offloaded for D02 (2026-11-07)") and a[0]["level"] == "info" and a[0]["tg_state"] == "off"
    assert syncstatus.raise_sound_card_alerts(force=True) == {"raised": 0, "resolved": 0}      # deduped
    # the panel line says it
    assert "no sound card offloaded for this day" in clearance._sync_summary(st)
    # the sound card of that day arrives: the alert resolves by itself
    sound_on(lite, "SNDD1", "2026-11-07", tc="02:00:00:00")
    avsync.sweep()
    assert syncstatus.card(vj)["video"]["waiting_sound_card"] == 0
    assert syncstatus.raise_sound_card_alerts(force=True)["resolved"] == 1 and not active("sync_sound_card")


def test_yes_waits_even_when_no_sound_exists_at_all_and_no_says_no_sound_expected(lite):
    vj, vr = mos_picture(lite, "ARRI1")
    avsync.sweep()
    p = pid()
    expect.set_("project", p, {"sound_recorder": "yes"})
    assert syncstatus.card(vj)["video"]["waiting_sound_card"] == 1
    finished_ago(vj, 3600)
    assert syncstatus.raise_sound_card_alerts(force=True)["raised"] == 1
    expect.set_("project", p, {"sound_recorder": "no"})
    st = syncstatus.card(vj)
    assert st["video"]["waiting_sound_card"] == 0 and st["video"]["explained"]["nosound"] == 1
    assert "no sound expected" in syncstatus.annotate_unmatched()["video"][0]["reason"]
    assert "no sound expected" in clearance._sync_summary(st)
    assert syncstatus.raise_sound_card_alerts(force=True)["resolved"] == 1          # saying No clears the day alert
    expect.set_("project", p, {})
    assert syncstatus.card(vj)["video"]["explained"]["nosound"] == 1                 # not set again, no sound anywhere: as before


def test_a_shooting_day_can_override_the_project_answer(lite):
    sound_on(lite, "SNDD2", "2026-11-08")
    vj, vr = mos_picture(lite, "ARRI1", "2026-11-07")
    avsync.sweep()
    day = db.one("SELECT id FROM shoot_day WHERE date='2026-11-07'")["id"]
    expect.set_("project", pid(), {"sound_recorder": "yes"})
    expect.set_("day", day, {"sound_recorder": "no"})
    st = syncstatus.card(vj)
    assert st["video"]["waiting_sound_card"] == 0 and st["video"]["explained"]["nosound"] == 1


def test_sound_recorder_setting_is_validated_and_survives_the_merge(lite):
    sound_on(lite, "SNDD2", "2026-11-08")
    p = pid()
    with pytest.raises(ValueError):
        expect.set_("project", p, {"sound_recorder": "maybe"})
    assert expect.set_("project", p, {"sound_recorder": "YES"}) == {"sound_recorder": "yes"}
    expect.merge_("project", p, {"fps": "25"})
    assert expect.get("project", p) == {"sound_recorder": "yes", "fps": 25.0}
    expect.merge_("project", p, {"sound_recorder": ""})
    assert "sound_recorder" not in expect.get("project", p)


def test_the_editor_row_and_the_alert_kind_are_wired_in_the_ui():
    ui = os.path.join(os.path.dirname(__file__), "..", "ui")
    ed = open(os.path.join(ui, "editors.js")).read()
    assert 'id="ex-sound_recorder"' in ed and "Separate sound recorder" in ed and "s.sound_recorder" in ed and "mine.sound_recorder" in ed
    assert "sync_sound_card" in open(os.path.join(ui, "alerts.js")).read() and "sync_sound_card" in open(os.path.join(ui, "app.js")).read()


# ===================================================================================================================== 2. apostrophe, comma, dot in names
def test_the_name_check_allows_the_three_and_still_refuses_what_breaks_paths(lite):
    for ok in NAMES + ["A.B", "O'Neil, Jr."]:
        assert names.validate(ok) == ok and names.clean(ok) == ok
    for bad in ("a/b", "a\\b", "a:b", "a\x07b", "a;b", 'a"b', "a%b"):
        with pytest.raises(names.NameError_):
            names.validate(bad)
    for dots in (".", "..", " . "):
        with pytest.raises(names.NameError_):
            names.validate(dots)
    assert names.clean("..") == "" and names.clean("../etc") == ".. etc" and names.clean("a/../b") == "a .. b"        # no path survives as a path, only as text


@pytest.fixture
def named(scene):
    sc = scene
    p = pid()
    (b1, br1) = sc.sound[0]
    for ch, n in zip((1, 2, 3), NAMES):
        names.set_name(p, "roll", str(b1), ch, n)
        names.set_name(p, "roll", str(b1), ch, "", on=True)
    for lab, n in (("CAMA", "Mr. Smith"), ("CAMB", "Boom 1,2")):
        names.set_name(p, "angle", names.cam_ref(lab), 0, n)
    names.set_name(p, "camaudio", names.cam_ref("CAMA"), 1, "Sam's Lav")
    return sc


def strings_of(path):
    root = ET.parse(path).getroot()
    out = []
    for e in root.iter():
        out.append(e.text or "")
        out += list(e.attrib.values())
    return out


def has_all(strings):
    blob = "\n".join(strings)
    return [n for n in NAMES if n not in blob]


def test_names_in_fcpxml_premiere_and_resolve_xml(named):
    for target in ("fcpx", "premiere", "resolve"):
        r = run(named, target, options={"channels_on": "all"})
        assert has_all(strings_of(r["files"][0])) == [], target                 # well-formed (parsed back) and the three names arrive unchanged
        raw = open(r["files"][0], encoding="utf-8").read()
        assert "<" not in re.sub(r"<[^>]*>", "", raw).replace("&lt;", "")       # no stray markup from a name


def test_names_in_ale_and_edl(named):
    r = run(named, "avid", options={"channels_on": "all"})
    ale_path = [f for f in r["files"] if f.endswith(".ale")][0]
    lines = open(ale_path, encoding="utf-8").read().split("\n")
    cols = lines[lines.index("Column") + 1].split("\t")
    rows = [l.split("\t") for l in lines[lines.index("Data") + 1:] if l]
    assert rows and all(len(x) == len(cols) for x in rows)                     # a name never adds a tab: the table stays rectangular
    assert "Mr. Smith" in "\n".join(lines) or "Boom 1,2" in "\n".join(lines)
    edl_path = run(named, "edl", options={"channels_on": "all"})["files"][0]
    ed = open(edl_path, encoding="utf-8").read()
    assert all(not l.startswith(("*", "TITLE", "FCM")) or l == l.strip() for l in ed.splitlines())
    ev = [l for l in ed.splitlines() if re.match(r"^\d{3}  ", l)]
    assert ev and all(len(l.split()) >= 7 for l in ev)                         # events are untouched by a name
    trk = [l for l in ed.splitlines() if l.startswith("* TRACKS:")]
    assert trk and any("Sam's Lav" in l and "Boom 1,2" in l and "Mr. Smith" in l for l in trk)
    assert all("Boom 1,2;" in l or l.count(";") + 1 >= 1 for l in trk) and "1 Sam's Lav; 2 Boom 1,2; 3 Mr. Smith" in "\n".join(trk)        # ';' separates tracks, so a comma inside a name is unambiguous


def test_names_in_the_sound_report_csv_html_and_json(named):
    rep = syncstatus.report(job_id=named.sound[0][0])
    roll = rep["rolls"][0]
    assert [t["name"] for t in roll["tracks"][:3]] == NAMES
    c = syncstatus.render(rep, "csv")[0].decode()
    rows = list(csv.reader(io.StringIO(c)))
    tr = [r for r in rows if len(r) == 3 and r[2] in ("yes", "no")]
    assert [r[1] for r in tr[:3]] == NAMES                                     # comma inside a name: quoted, one cell
    h = syncstatus.render(rep, "html")[0].decode()
    assert "Sam&#x27;s Lav" in h and "Boom 1,2" in h and "Mr. Smith" in h and "Sam's" not in h
    assert json.loads(syncstatus.render(rep, "json")[0])["rolls"][0]["tracks"][0]["name"] == "Sam's Lav"


def test_names_in_the_clip_csv_html_and_pdf_reports(named):
    out = os.path.join(named.root, "rep")
    os.makedirs(out)
    scope = {"kind": "project", "id": pid()}
    r = export.run({"report": "clips", "format": "csv", "layout": "Sound Log", "scope": scope, "opts": {"only_sound": True}, "folder": out})
    txt = open(r["files"][0], encoding="utf-8").read()
    rows = list(csv.reader(io.StringIO(txt), delimiter=";" if txt.split("\n")[0].count(";") > 3 else ","))
    h = rows[0]
    assert all(len(x) == len(h) for x in rows if x)
    tracks = [dict(zip(h, x))["Tracks"] for x in rows[1:] if x]
    assert any("Sam's Lav" in t and "Boom 1,2" in t and "Mr. Smith" in t for t in tracks), tracks
    r2 = export.run({"report": "clips", "format": "html", "layout": "Sound Log", "scope": scope, "opts": {"only_sound": True}, "folder": out})
    page = open(r2["files"][0], encoding="utf-8").read()
    assert "Sam&#x27;s Lav" in page and "Sam's Lav" not in page.replace("&#x27;", "")
    r3 = export.run({"report": "clips", "format": "pdf", "layout": "Sound Log", "scope": scope, "opts": {"only_sound": True}, "folder": out})
    assert open(r3["files"][0], "rb").read(5) == b"%PDF-"


def test_names_in_the_ffmpeg_filter_graph_and_stream_titles(named, tmp_path):
    ff = meta.tool("ffmpeg")
    assert ff
    for n in NAMES:
        it = dailies.norm_item({"field": "custom_text", "text": n})
        parts = dailies.item_filter(it, 320, 180, ("text", n))
        vf = ",".join(["color=c=black:s=320x180:d=0.2,format=yuv420p"] + parts)
        p = subprocess.run([ff, "-v", "error", "-f", "lavfi", "-i", vf, "-frames:v", "1", "-f", "null", "-"], capture_output=True, text=True, timeout=60)
        if "No such filter: 'drawtext'" in p.stderr:
            pytest.skip("this ffmpeg has no drawtext")
        assert p.returncode == 0 and p.stderr.strip() == "", (n, p.stderr)
    # the audio stream titles of a proxy are argv, never the filter graph: the three names survive
    vj, vr = named.cams[0]
    links = dailies.sound_links(vj, vr)
    assert links
    ins, fc, maps, md, detail = dailies.synced_audio(links, 1, False, None, 0)
    titles = [md[i + 1].split("=", 1)[1] for i, x in enumerate(md[:-1]) if x.startswith("-metadata:s:a:") and md[i + 1].startswith("title=")]
    assert {"Sam's Lav", "Boom 1,2", "Mr. Smith"} <= set(titles), titles
    assert not any(n in "".join(fc) for n in ("Lav", "Smith"))                       # the names are not in the filter graph at all
