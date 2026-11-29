"""SYNC+ camera against camera, WHICH camera a clip came from (concert exam run 4): a reel letter on its own never makes two cameras one; the same body (make + model + serial) does; a RAW file and
its proxy are one recording; a dropped file list and dropped folders give the same cameras and the same placement. Synthetic media only."""
import os
import pytest
from sp_rig import sp, add, sweep, R  # noqa: F401
import avsynth as S
from dit import db, multicam, syncplus
from test_syncplus_cam2cam import _clip, _groups


def _two_cameras_with_the_same_reel_letter(sp):
    x = S.speech(260, R, 111)
    _clip(sp, "00-R-CAMX", "A001C001.mov", x, 0, 100, 1, 1)                      # camera X, reel A001
    _clip(sp, "00-R-CAMX", "A001C002.mov", x, 200, 50, 4, 1)
    _clip(sp, "02-R-CAMY", "A003C001.mov", x, 60, 100, 2, 3, gain=0.3)           # camera Y, another folder, reel letter A too: it overlaps camera X's first clip for 40 s
    return x


def test_two_cameras_that_share_a_reel_letter_in_different_folders_are_two_cameras(sp):
    _two_cameras_with_the_same_reel_letter(sp)
    add(sp, sp.media)
    sweep(sp.session)
    g = _groups(sp)
    assert g["A001C001.mov"][0] and g["A001C001.mov"][0] == g["A003C001.mov"][0], g       # not refused as 'one camera on top of itself'
    assert abs((g["A003C001.mov"][1] - g["A001C001.mov"][1]) - 60.0) <= 0.04
    assert "on top of each other" not in str(g)
    ids = {multicam._cam_id(c) for c in __import__("dit.avsync", fromlist=["x"]).load_clips(sp.session) if c["kind"] == "video"}
    assert len(ids) == 2, ids


def test_a_file_list_and_folders_give_the_same_cameras_and_the_same_placement(sp):
    _two_cameras_with_the_same_reel_letter(sp)
    files = sorted(os.path.join(dp, f) for dp, _d, fs in os.walk(sp.media) for f in fs if f.endswith(".mov"))
    add(sp, sp.media)                                                                # session 1: the folders
    sweep(sp.session)
    s1 = sp.session
    g1 = _groups(sp)
    s2 = syncplus.new_session("list")["id"]
    sp.session = s2
    add(sp, files)                                                                   # session 2: the same files as a list
    sweep(s2)
    g2 = _groups(sp)
    sp.session = s1
    key = lambda g: sorted((k, round(v[1] - g["A001C001.mov"][1], 3)) for k, v in g.items() if v[0])
    assert key(g1) == key(g2) and len(key(g1)) == 2, (g1, g2)     # the third clip overlaps nothing: in neither
    from dit import avsync
    ids1 = sorted({multicam._cam_id(c) for c in avsync.load_clips(s1) if c["kind"] == "video"})
    ids2 = sorted({multicam._cam_id(c) for c in avsync.load_clips(s2) if c["kind"] == "video"})
    assert len(ids1) == len(ids2) == 2


def test_the_same_body_is_one_camera_whatever_the_folder_or_reel(sp):
    def clip(make, model, serial, card, reel):
        return {"kind": "video", "key": (1, card), "rel": "x.mov", "card": card, "m": {"technical": {"make": make, "model": model, "body_serial": serial, "reel": reel}}}
    a, b = clip("Apple", "iPhone 16 Pro", "SN1", "01-A", "A001"), clip("Apple", "iPhone 16 Pro", "SN1", "09-Z", "A777")
    c, d = clip("Blackmagic", "Pocket 6K", "123", "00-R-BMC", "A003"), clip("", "", "", "00-R-BMC", "A003")
    e = clip("", "", "", "02-R-OTHER", "A003")
    assert multicam._cam_id(a) == multicam._cam_id(b)                                  # the same body (serial), whatever folder or reel
    assert multicam._cam_id(clip("Apple", "iPhone 16 Pro", "", "01-A", "A001")) != multicam._cam_id(clip("Apple", "iPhone 16 Pro", "", "09-Z", "A001"))      # make + model, no serial: two folders are two phones
    assert multicam._cam_id(c) != multicam._cam_id(a)
    assert multicam._cam_id(d) != multicam._cam_id(e)                                  # no body: same reel letter, different folders = different cameras
    assert multicam._cam_id(d) == multicam._cam_id({**d, "rel": "Proxies/y.mov"})      # the same folder: the same camera


def test_a_raw_file_and_its_proxy_are_one_recording_placed_together(sp):
    x = S.speech(200, R, 121)
    _clip(sp, "CAMX", "A003C001.braw", x, 0, 90, 1, 1)
    _clip(sp, "CAMX/Proxies", "A003C001.mov", x, 0, 90, 1, 1)                          # the proxy of the same take
    _clip(sp, "CAMY", "B001C001.mov", x, 40, 100, 2, 3, gain=0.3)
    add(sp, sp.media)
    sweep(sp.session)
    g = _groups(sp)
    assert g["A003C001.braw"][0] and g["A003C001.braw"][0] == g["A003C001.mov"][0] == g["B001C001.mov"][0], g
    assert g["A003C001.braw"][1] == g["A003C001.mov"][1]
    assert abs((g["B001C001.mov"][1] - g["A003C001.braw"][1]) - 40.0) <= 0.04
