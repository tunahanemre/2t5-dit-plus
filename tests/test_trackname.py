"""Track names: append-only rows, scopes, the mixer's own iXML name, supersedes instead of clocks, name check, swap, undo, hostile replicated rows, merge, guarded triggers.
All media is synthetic (WAV files written here with bext/iXML)."""
import json, os, sqlite3
import numpy as np
import pytest
from helpers_lite import lite
import avsynth as S
from test_avsync import R, wav_card
from dit import db, names, dual, avsync


def pid():
    return db.one("SELECT id FROM project")["id"]


def sound(lite, name="SND", **kw):
    wj, wr = wav_card(lite, name, S.speech(6, R, 3), **kw)
    return wj, wr, {"job_id": wj, "rel": wr}


def chan(wj, wr, ch):
    a = next(c for c in avsync.load_clips(pid()) if c["key"] == (wj, wr))
    return names.channel(names.Book(pid()), a, ch)


def test_default_is_the_mixers_own_name_and_a_recorder_rename_is_a_row(lite):
    wj, wr, _ = sound(lite)
    assert chan(wj, wr, 1)["name"] == "Boom" and chan(wj, wr, 1)["scope"] == "ixml"
    key = avsync.recorder_key(next(c for c in avsync.load_clips(pid()) if c["key"] == (wj, wr)))
    r = names.set_name(pid(), "recorder", key, 1, "Boom 1")
    assert r["ok"] and r["previous"] == "Boom" and r["effective"]["name"] == "Boom 1" and r["effective"]["scope"] == "recorder"
    assert db.one("SELECT COUNT(*) n FROM track_name")["n"] == 1
    # the file on disk is untouched: its iXML still says Boom
    assert chan(wj, wr, 1)["ixml"] == "Boom"


def test_scope_order_file_beats_roll_beats_recorder_beats_ixml(lite):
    wj, wr, _ = sound(lite)
    a = next(c for c in avsync.load_clips(pid()) if c["key"] == (wj, wr))
    key = avsync.recorder_key(a)
    names.set_name(pid(), "recorder", key, 2, "Actor A")
    assert chan(wj, wr, 2)["scope"] == "recorder"
    names.set_name(pid(), "roll", str(wj), 2, "Actor B")
    assert chan(wj, wr, 2)["name"] == "Actor B" and chan(wj, wr, 2)["scope"] == "roll"
    names.set_name(pid(), "file", names.file_ref(wj, wr), 2, "Actor C")
    assert chan(wj, wr, 2)["name"] == "Actor C" and chan(wj, wr, 2)["scope"] == "file"
    # a recorder rename saved now says where it does not show
    r = names.set_name(pid(), "recorder", key, 2, "Actor D")
    assert r["overridden_by"]["scope"] == "file"


def test_a_mixers_different_ixml_name_survives_a_recorder_rename(lite):
    wj, wr, _ = sound(lite, "A")
    # a second take where the mixer re-plotted channel 1 and wrote "Lav 3" there
    x = S.speech(6, R, 4)
    d = os.path.join(lite.root, "B")
    S.write_wav(os.path.join(d, "SOUND", "SB.WAV"), np.stack([x, x * .3], 1), R, 24, tc_samples=S.tc_samples_of("10:05:00:00", 25), originator="Sound Devices 833", originator_ref="USSDV100",
                ixml={"SCENE": "6", "TAKE": "1", "TIMECODE_RATE": "25/1", "USER": {"SERIAL": "SN100"}}, tracks=["Lav 3", "Mix"], date="2026-11-07", time="10:05:00")
    bj = S.make_job(d, "B", ["SOUND/SB.WAV"])
    a = next(c for c in avsync.load_clips(pid()) if c["key"] == (wj, wr))
    r = names.set_name(pid(), "recorder", avsync.recorder_key(a), 1, "Boom 1")           # from_name is worked out: "Boom"
    row = db.one("SELECT from_name FROM track_name")
    assert row["from_name"] == "Boom"
    assert chan(wj, wr, 1)["name"] == "Boom 1"
    b = chan(bj, "SOUND/SB.WAV", 1)
    assert b["name"] == "Lav 3" and b["mixer_wrote"] == "Lav 3"
    assert r["overridden_by"]["scope"] == "ixml"
    # an explicit file-level rename always wins
    names.set_name(pid(), "file", names.file_ref(bj, "SOUND/SB.WAV"), 1, "Boom 1")
    assert chan(bj, "SOUND/SB.WAV", 1)["name"] == "Boom 1"


def test_name_check_plain_sentences(lite):
    wj, wr, _ = sound(lite)
    ref = names.file_ref(wj, wr)
    for bad, word in (("a/b", "/"), ("x" * 33, "32"), ("a‮b", "hidden"), ("a​b", "hidden"), ("A.B", "dot"), ("a'b", "'"), ("a;b", ";"), ("a\x07b", "hidden")):
        with pytest.raises(names.NameError_) as e:
            names.set_name(pid(), "file", ref, 1, bad)
        assert word in str(e.value)
    assert db.one("SELECT COUNT(*) n FROM track_name")["n"] == 0
    with pytest.raises(names.NameError_):
        names.set_name(pid(), "file", ref, 65, "Ok")
    with pytest.raises(names.NameError_):
        names.set_name(pid(), "nonsense", ref, 1, "Ok")
    assert names.validate("  Café  ") == "Café"


def test_duplicate_inside_one_file_is_refused_and_swap_works_in_one_step(lite):
    wj, wr, _ = sound(lite)
    ref = names.file_ref(wj, wr)
    with pytest.raises(names.Conflict) as e:
        names.set_name(pid(), "file", ref, 2, "boom")                       # case-insensitive: channel 1 is "Boom"
    assert "Boom" in str(e.value) or "boom" in str(e.value)
    r = names.set_name(pid(), "file", ref, 2, "boom", swap_with=1)
    assert chan(wj, wr, 2)["name"] == "boom"
    assert chan(wj, wr, 1)["name"] == "Lav1"                                 # channel 1 took channel 2's old name
    assert len(r["ids"]) == 2


def test_clear_is_the_undo_even_when_this_macs_clock_is_behind(lite, monkeypatch):
    wj, wr, _ = sound(lite)
    ref = names.file_ref(wj, wr)
    monkeypatch.setattr(names, "_now", lambda: "2026-11-08T12:00:00.000Z")
    names.set_name(pid(), "file", ref, 1, "Host")
    monkeypatch.setattr(names, "_now", lambda: "2026-11-08T11:00:00.000Z")   # the clock went back an hour
    r = names.set_name(pid(), "file", ref, 1, "")                           # Undo
    assert chan(wj, wr, 1)["name"] == "Boom" and r["previous"] == "Host"
    rows = db.q("SELECT id, supersedes FROM track_name ORDER BY id")
    assert rows[1]["supersedes"] == rows[0]["id"]
    monkeypatch.undo()


def test_two_macs_editing_the_same_channel_offline_is_a_visible_conflict_until_picked(lite):
    wj, wr, _ = sound(lite)
    ref = names.file_ref(wj, wr)
    # the two Macs both wrote a first row (no supersedes): ids differ only by slot
    a = names._write(pid(), "file", ref, 1, "name", "Host A", None, None, "o", "page")
    b = names._write(pid(), "file", ref, 1, "name", "Host B", None, None, "o", "page")
    c = chan(wj, wr, 1)
    assert c["conflict"] and c["name"] == "Host B"                            # the larger id, deterministic
    book = names.Book(pid())
    assert len(book.conflicts()) == 1 and {r["name"] for r in book.conflicts()[0]["rows"]} == {"Host A", "Host B"}
    names.set_name(pid(), "file", ref, 1, "Host A")                         # a person picks
    c = chan(wj, wr, 1)
    assert not c["conflict"] and c["name"] == "Host A" and not names.Book(pid()).conflicts()


def test_serial_less_recorder_offers_roll_and_file_only(lite):
    d = os.path.join(lite.root, "NOSER")
    S.write_wav(os.path.join(d, "S.WAV"), S.speech(3, R, 1), R, 24, tc_samples=0)
    wj = S.make_job(d, "NOSER", ["S.WAV"])
    a = next(c for c in avsync.load_clips(pid()) if c["key"] == (wj, "S.WAV"))
    key = avsync.recorder_key(a)
    assert not avsync._unit_known(key)
    with pytest.raises(names.NameError_) as e:
        names.set_name(pid(), "recorder", key, 1, "Boom")
    assert "roll" in str(e.value) and "file" in str(e.value)
    names.set_name(pid(), "roll", str(wj), 1, "Boom")
    assert chan(wj, "S.WAV", 1)["name"] == "Boom"
    listing = names.listing(pid())
    assert listing["recorders"][0]["known_unit"] is False


def test_hostile_replicated_name_is_made_harmless_at_the_point_of_use(lite):
    wj, wr, _ = sound(lite)
    ref = names.file_ref(wj, wr)
    names._write(pid(), "file", ref, 1, "name", "Evil‮/../<x>;\x07" + "z" * 80, None, None, "peer", "peer")
    n = chan(wj, wr, 1)["name"]
    assert len(n) <= 32 and all(ch not in n for ch in "/<>;\x07‮")


def test_rows_are_append_only_and_a_duplicate_delivery_is_a_noop(lite):
    wj, wr, _ = sound(lite)
    rid = names._write(pid(), "file", names.file_ref(wj, wr), 1, "name", "Host", None, None, "o", "page")
    c = db.conn()
    with pytest.raises(sqlite3.DatabaseError):
        c.execute("UPDATE track_name SET name='x' WHERE id=?", (rid,))
    with pytest.raises(sqlite3.DatabaseError):
        c.execute("DELETE FROM track_name WHERE id=?", (rid,))
    row = db.one("SELECT * FROM track_name WHERE id=?", (rid,))
    with dual.applying():                                                    # the same row sent again by the peer: ON CONFLICT DO UPDATE must not abort the batch
        with db._wlock:
            dual._upsert(c, "track_name", row, list(row))
    assert db.one("SELECT COUNT(*) n FROM track_name")["n"] == 1 and db.one("SELECT name FROM track_name")["name"] == "Host"


def test_on_in_exports_defaults_mix_on_isos_off_and_is_editable(lite):
    wj, wr, _ = sound(lite)
    a = next(c for c in avsync.load_clips(pid()) if c["key"] == (wj, wr))
    book = names.Book(pid())
    assert [names.channel_on(book, a, c) for c in (1, 2, 3, 4)] == [False, False, False, True]
    names.set_name(pid(), "file", names.file_ref(wj, wr), 1, "", on=True)
    assert names.channel_on(names.Book(pid()), a, 1) is True
    # a file with no mix track: every channel on
    d = os.path.join(lite.root, "ISO")
    S.write_wav(os.path.join(d, "S.WAV"), np.stack([S.speech(3, R, 1), S.speech(3, R, 2)], 1), R, 24, tc_samples=0, originator="Zoom F6", ixml={"USER": {"SERIAL": "Z1"}}, tracks=["Boom", "Lav"])
    ij = S.make_job(d, "ISO", ["S.WAV"])
    b = next(c for c in avsync.load_clips(pid()) if c["key"] == (ij, "S.WAV"))
    assert [names.channel_on(names.Book(pid()), b, c) for c in (1, 2)] == [True, True]


def test_angle_group_and_camera_audio_names_key_on_the_label_not_the_id(lite):
    p = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-X", "T", db.now()))
    ref = names.cam_ref("A cam")
    names.set_name(p, "angle", ref, 0, "Wide")
    book = names.Book(p)
    assert names.angle(book, p, "A cam") == "Wide" and names.angle(book, p, "a  CAM") == "Wide" and names.angle(book, p, "B cam") == "B cam"
    names.set_name(p, "camaudio", ref, 2, "Scratch R")
    assert names.camaudio(names.Book(p), "A cam", 2) == "Scratch R" and names.camaudio(names.Book(p), "A cam", 1) == "Int 1"
    names.set_name(p, "group", "mabc12345", 0, "Sc 5 Tk 3")
    assert names.group_name(names.Book(p), "mabc12345", "G1") == "Sc 5 Tk 3"
