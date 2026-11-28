"""SYNC+: a folder dropped into an EMPTY session makes its own track(s), named after the folder, and places the clips (the PluralEyes way: a track per folder). The page sends target
"auto" for a folder with nothing to land on (it used to send "none" and nothing happened). Real service, sandbox media only."""
import os
import shutil

import avsynth as S  # noqa: F401
from sp_rig import sp, add, make_set  # noqa: F401
from dit import synclanes, avsync, syncplus


def tracks(sp_):
    lanes = synclanes.lanes(sp_.session)
    return {k: [t["name"] for t in lanes["tracks"][k]] for k in ("video", "sound")}, lanes


def n_clips(sp_):
    return len(avsync.load_clips(sp_.session))


def test_one_folder_into_an_empty_session(sp, monkeypatch):
    monkeypatch.delenv("DIT_SYNC_TRACKS", raising=False)                     # the rig forces the old model; a new SYNC+ session is the fixed one: ONE camera and ONE sound track
    sp.session = syncplus.new_session("Fixed session")["id"]
    m = make_set(sp)
    assert n_clips(sp) == 0
    add(sp, os.path.join(sp.media, "CARD_A"), "auto")                       # what the page now sends for a folder dropped into an empty session
    t, _ = tracks(sp)
    assert "CARD_A" in t["video"] and n_clips(sp) >= 1, t


def test_a_folder_of_mixed_video_and_sound(sp, monkeypatch):
    monkeypatch.delenv("DIT_SYNC_TRACKS", raising=False)                     # the rig forces the old model; a new SYNC+ session is the fixed one: ONE camera and ONE sound track
    sp.session = syncplus.new_session("Fixed session")["id"]
    make_set(sp)
    mix = os.path.join(sp.media, "MIX")
    os.makedirs(mix)
    shutil.copy(os.path.join(sp.media, "CARD_A", "A001C001.mov"), mix)
    shutil.copy(os.path.join(sp.media, "SOUND", "S001.WAV"), mix)
    add(sp, mix, "auto")
    t, lanes = tracks(sp)
    assert any("MIX" in x for x in t["video"]) and any("MIX" in x for x in t["sound"]), t        # one camera track and one sound track, both named after the folder
    assert n_clips(sp) == 2


def test_two_folders_at_once(sp, monkeypatch):
    monkeypatch.delenv("DIT_SYNC_TRACKS", raising=False)                     # the rig forces the old model; a new SYNC+ session is the fixed one: ONE camera and ONE sound track
    sp.session = syncplus.new_session("Fixed session")["id"]
    make_set(sp)
    add(sp, [os.path.join(sp.media, "CARD_A"), os.path.join(sp.media, "CARD_B")], "auto")
    t, _ = tracks(sp)
    assert "CARD_A" in t["video"] and "CARD_B" in t["video"], t                             # one track per folder
    assert n_clips(sp) >= 2
