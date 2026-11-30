"""SYNC+ camera against camera, what the concert exam left open: (1) a dropped FILE LIST shows one track per camera, by the identity the matching uses, the way dropped folders do,
and the 'could not be told apart' warning only appears when the files really cannot tell the cameras apart; (2) the camera tags in the file header (make, model, serial or the camera's UUID,
the BRAW / Resolve-proxy / QuickTime / maker-comment keys) are read into that identity. Synthetic media only (tests/avsynth.py); the A001 drive is never touched."""
import os
import pytest
from sp_rig import sp, add, sweep, R  # noqa: F401
import avsynth as S
from dit import avsync, db, meta, multicam, syncplus, synclanes
from test_syncplus_cam2cam import _groups, _room

BRAW = {"camera_type": "Blackmagic Pocket Cinema Camera 6K Pro", "manufacturer": "Blackmagic Design", "camera_id": "83db3bd3-02e2-40f4-a1d5-5fb6b7c665ca"}            # what a .braw header carries
BRAW_PROXY = {"com.apple.proapps.manufacturer": "Blackmagic Design", "com.blackmagic-design.cameraType": "Blackmagic Pocket Cinema Camera 6K Pro",
              "com.blackmagic-design.cinemacamera.uuid": "83db3bd3-02e2-40f4-a1d5-5fb6b7c665ca"}                                                                    # the Resolve proxy of that file
IPHONE = {"com.apple.proapps.manufacturer": "Apple Inc.", "com.blackmagic-design.cameraType": "Apple iPhone 16 Pro Max 24mm"}                                      # a Blackmagic Cam clip: make and model, no serial
XT4 = {"comment": "FUJIFILM DIGITAL CAMERA X-T4"}


@pytest.fixture
def spf(sp, monkeypatch):
    """A NEW session of the default model (one camera track and one sound track): where a dropped file list used to land on one track."""
    monkeypatch.setenv("DIT_SYNC_TRACKS", "fixed")
    sp.session = syncplus.new_session("Fixed session")["id"]
    return sp


def _vid(sp, cam, name, x, t0, dur, seed, tags=None, tc="10:00:00:00", fmt="mov", **kw):
    seg = x[int(t0 * R):int((t0 + dur) * R)]
    return S.make_video(os.path.join(sp.media, cam, name), _room(seg, seed, **kw), R, 25, tc, "2026-11-07T10:00:00Z", tags=tags, fmt=fmt)


def _tracks(session):
    return {t["name"]: sorted(b["name"] for b in t["clips"]) for t in synclanes.lanes(session)["tracks"]["video"] if t["clips"]}


def _partition(session):
    return sorted(tuple(v) for v in _tracks(session).values())


def _clips(session):
    return {c["name"]: c for c in avsync.load_clips(session) if c["kind"] == "video"}


# ------------------------------------------------------------------------------------------------ the tags in the header
def test_the_camera_tags_in_the_header_are_read_into_the_body(sp):
    x = S.speech(20, R, 301)
    cases = {"braw.mov": (BRAW, ("Blackmagic Design", "Pocket Cinema Camera 6K Pro", "83db3bd3-02e2-40f4-a1d5-5fb6b7c665ca")),
             "proxy.mov": (BRAW_PROXY, ("Blackmagic Design", "Pocket Cinema Camera 6K Pro", "83db3bd3-02e2-40f4-a1d5-5fb6b7c665ca")),                  # the proxy names the same body
             "iphone.mov": (IPHONE, ("Apple", "iPhone 16 Pro Max", "")),                                                                             # the lens in use (24mm) is not the body
             "iphone48.mov": ({**IPHONE, "com.blackmagic-design.cameraType": "Apple iPhone 16 Pro Max 48mm"}, ("Apple", "iPhone 16 Pro Max", "")),
             "qt.mov": ({"com.apple.quicktime.make": "SONY", "com.apple.quicktime.model": "ILCE-7M4", "serial_number": "5001234"}, ("SONY", "ILCE-7M4", "5001234")),
             "xt4.mov": (XT4, ("FUJIFILM", "X-T4", "")),
             "none.mov": ({"encoder": "Ambarella AVC encoder"}, ("", "", ""))}                                                                      # a chip name is no camera
    for name, (tags, _want) in cases.items():
        _vid(sp, "T", name, x, 0, 3, 1, tags=tags)
    for name, (_tags, want) in cases.items():
        t = meta.probe(os.path.join(sp.media, "T", name))
        assert multicam.body_of(t) == want, (name, {k: v for k, v in t.items() if k.startswith("body") or k in ("make", "model")})


def test_the_tags_reach_the_stored_clip_and_nothing_extra_is_read(sp):
    x = S.speech(20, R, 302)
    _vid(sp, "BMC", "A003C001.mov", x, 0, 8, 1, tags=BRAW)
    add(sp, os.path.join(sp.media, "BMC"))
    t = _clips(sp.session)["A003C001.mov"]["m"]["technical"]
    assert (t["body_make"], t["body_model"], t["body_uuid"]) == ("Blackmagic Design", "Blackmagic Pocket Cinema Camera 6K Pro", "83db3bd3-02e2-40f4-a1d5-5fb6b7c665ca")
    assert not t.get("make") and not t.get("model")                                       # the older make / model fields (LUT and profile guesses) are untouched


# ------------------------------------------------------------------------------------------------ who is one camera
def _c(make="", model="", serial="", uuid="", card="CARD", rel="x.mov", root="/m/CARD"):
    t = {k: v for k, v in (("body_make", make), ("body_model", model), ("body_serial", serial), ("body_uuid", uuid)) if v}
    return {"kind": "video", "key": (1, card + rel), "rel": rel, "card": card, "root": root, "m": {"technical": t}}


def test_two_bodies_of_one_model_in_one_folder_are_two_cameras_and_one_body_is_one_camera(sp):
    a, b = _c("Sony", "ILCE-7M4", "111"), _c("Sony", "ILCE-7M4", "222")
    assert multicam._cam_id(a) != multicam._cam_id(b)                                         # one model, one folder, two serials
    assert multicam._cam_id(a) == multicam._cam_id(_c("SONY", "ILCE-7M4", "111", card="OTHER CARD", root="/m/OTHER CARD"))        # the same body in another folder
    u1, u2 = _c("Blackmagic Design", "Pocket 6K", uuid="uuid-1"), _c("Blackmagic Design", "Pocket 6K", uuid="uuid-2")
    assert multicam._cam_id(u1) != multicam._cam_id(u2) and multicam._cam_id(u1) == multicam._cam_id(_c("Blackmagic Design", "Pocket 6K", uuid="uuid-1", card="Z", root="/m/Z"))
    assert multicam._cam_id(_c("Sony", "ILCE-7M4", "111")) != multicam._cam_id(_c("Sony", "ILCE-7M3", "111"))                        # a model is never another model
    assert multicam._cam_id(_c("Sony", "A", "111")) != multicam._cam_id(_c("Canon", "A", "111"))                                    # nor a make another make
    assert multicam._cam_id(_c("Apple", "iPhone 16", card="F1", root="/m/F1")) != multicam._cam_id(_c("Apple", "iPhone 16", card="F2", root="/m/F2"))      # no serial: two folders, two phones
    assert multicam._cam_id(_c(card="F1", root="/m/F1")) == multicam._cam_id(_c(card="F1", root="/m/F1", rel="Proxies/y.mov"))      # no tags: the folder rule, Proxies are the camera's own
    assert multicam._cam_id(_c(card="F1", root="/m/F1")) != multicam._cam_id(_c(card="F2", root="/m/F2"))
    assert multicam._cam_id(_c(card="Proxies", root="/m/F1/Proxies")) == multicam._cam_id(_c(card="F1", root="/m/F1"))              # a file list dropped from the Proxies folder is the camera above it


def test_two_bodies_of_one_model_in_one_folder_overlapping_in_time_are_placed_not_refused(sp):
    x = S.speech(200, R, 311)
    _vid(sp, "CARD", "S1.mov", x, 0, 100, 1, tags={"com.apple.quicktime.make": "SONY", "com.apple.quicktime.model": "ILCE-7M4", "serial_number": "111"}, tc="")
    _vid(sp, "CARD", "S2.mov", x, 60, 100, 2, tags={"com.apple.quicktime.make": "SONY", "com.apple.quicktime.model": "ILCE-7M4", "serial_number": "222"}, tc="", gain=0.3)
    add(sp, sp.media)
    sweep(sp.session)
    g = _groups(sp)
    assert g["S1.mov"][0] and g["S1.mov"][0] == g["S2.mov"][0], g
    assert abs((g["S2.mov"][1] - g["S1.mov"][1]) - 60.0) <= 0.04 and "on top of each other" not in str(g)


# ------------------------------------------------------------------------------------------------ a file list shows one track per camera
def _five(sp):
    x = S.speech(260, R, 321)
    _vid(sp, "00-R-BMC6KPRO", "A003_C002.mov", x, 0, 100, 1, tags=BRAW)
    _vid(sp, "00-R-BMC6KPRO", "A003_C003.mov", x, 200, 40, 2, tags=BRAW)
    _vid(sp, "02-R-IP16PRO", "A001_C048.mov", x, 60, 100, 3, tags=IPHONE, gain=0.3)
    _vid(sp, "02-R-IP16PRO", "A001_C049.mov", x, 170, 50, 4, tags=IPHONE, gain=0.3)
    _vid(sp, "03-R-XT4", "DSCF7597.MOV", x, 30, 100, 5, tags=XT4, gain=0.4)
    _vid(sp, "04-R-NOTAGS", "VID_001.mov", x, 90, 100, 6, gain=0.5)                          # a camera whose files carry nothing: its folder
    return sorted(os.path.join(dp, f) for dp, _d, fs in os.walk(sp.media) for f in fs if f.lower().endswith(".mov"))


def test_a_dropped_file_list_gives_one_track_per_camera_and_folders_give_the_same_tracks(spf):
    files = _five(spf)
    s1 = spf.session
    add(spf, files)                                                                          # session 1: the files as one list
    lst = _tracks(s1)
    s2 = syncplus.new_session("folders")["id"]
    spf.session = s2
    add(spf, spf.media)                                                                      # session 2: the same footage as a dropped folder
    fol = _tracks(s2)
    assert sorted(lst.values()) == sorted(fol.values()) and len(lst) == 4, (lst, fol)
    assert lst == {"00-R-BMC6KPRO": ["A003_C002.mov", "A003_C003.mov"], "02-R-IP16PRO": ["A001_C048.mov", "A001_C049.mov"], "03-R-XT4": ["DSCF7597.MOV"], "04-R-NOTAGS": ["VID_001.mov"]}
    L = synclanes.lanes(s1)
    assert not [w for w in L["warnings"] if "told apart" in w], L["warnings"]                # five cameras, told apart: no warning
    assert not [t for t in L["tracks"]["video"] if t["name"] == "Camera 1"], [t["name"] for t in L["tracks"]["video"]]       # the empty starting track was taken over (named after the first camera's folder), no 'Camera 1' with everything on it


def test_the_add_message_carries_no_told_apart_warning_for_a_list_the_files_can_tell_apart(spf):
    files = _five(spf)
    d = add(spf, files)
    assert not [w for w in d.get("warnings", []) if "told apart" in w], d.get("warnings")


def test_the_same_list_gives_the_same_tracks_when_the_files_are_dropped_in_two_lists(spf):
    files = _five(spf)
    add(spf, files[:3])
    add(spf, files[3:])                                                                      # the second list: its cameras that already have a track go there, the others get one
    assert _tracks(spf.session) == {"00-R-BMC6KPRO": ["A003_C002.mov", "A003_C003.mov"], "02-R-IP16PRO": ["A001_C048.mov", "A001_C049.mov"], "03-R-XT4": ["DSCF7597.MOV"], "04-R-NOTAGS": ["VID_001.mov"]}


def test_a_clip_a_person_placed_by_hand_stays_where_they_put_it(spf):
    files = _five(spf)
    add(spf, files[:4])
    a2 = _clips(spf.session)["A001_C049.mov"]
    synclanes.track_action(spf.session, {"action": "assign", "clips": [{"job_id": a2["job_id"], "rel": a2["rel"]}], "track": "video|03-R-XT4"}, "sp")        # by hand, not soft
    add(spf, files[4:])
    t = _tracks(spf.session)
    assert "A001_C049.mov" in t["03-R-XT4"] and "A001_C048.mov" in t["02-R-IP16PRO"], t
    blk = {b["name"]: b for tr in synclanes.lanes(spf.session)["tracks"]["video"] for b in tr["clips"]}
    assert blk["A001_C049.mov"]["placed_by_hand"] and not blk["A001_C048.mov"]["placed_by_hand"]


def test_a_raw_file_with_tags_and_its_proxy_without_them_are_one_camera_on_one_track(spf):
    x = S.speech(200, R, 331)
    _vid(spf, "CAMX", "A003_C001.mp4", x, 0, 90, 1, tags=BRAW, fmt="mp4")                    # the RAW file (stands in for the .braw: same name, another extension)
    _vid(spf, "CAMX/Proxies", "A003_C001.mov", x, 0, 90, 1)                                  # its proxy: same name and length, it lost every tag
    _vid(spf, "CAMY", "B001_C001.mov", x, 40, 100, 2, tags=IPHONE, gain=0.3)
    files = sorted(os.path.join(dp, f) for dp, _d, fs in os.walk(spf.media) for f in fs if f.endswith((".mov", ".mp4")))
    d = add(spf, files)                                                                      # the proxy comes from the Proxies folder: its own job
    t = _tracks(spf.session)
    assert t == {"CAMX": ["A003_C001.mov", "A003_C001.mp4"], "CAMY": ["B001_C001.mov"]}, t
    assert not [w for w in synclanes.lanes(spf.session)["warnings"] if "told apart" in w]    # a RAW file and its proxy overlap by nature: that is no 'cameras not told apart'


def test_the_warning_appears_only_when_the_files_cannot_tell_the_cameras_apart(spf):
    x = S.speech(200, R, 341)
    _vid(spf, "CARD", "P1.mov", x, 0, 100, 1, tags={"com.apple.quicktime.make": "Apple", "com.apple.quicktime.model": "iPhone 16"})        # two phones of one model, no serial, one folder
    _vid(spf, "CARD", "P2.mov", x, 40, 100, 2, tags={"com.apple.quicktime.make": "Apple", "com.apple.quicktime.model": "iPhone 16"}, gain=0.3)
    files = sorted(os.path.join(dp, f) for dp, _d, fs in os.walk(spf.media) for f in fs if f.endswith(".mov"))
    d = add(spf, files)
    W = synclanes.lanes(spf.session)["warnings"]
    assert [w for w in W if "told apart" in w] == ["2 clips could not be told apart by camera and are on one track. Drop each camera's files on its own track."], W
    assert [w for w in d["warnings"] if "told apart" in w], d["warnings"]


def test_a_list_dropped_on_a_track_the_person_chose_goes_there(spf):
    files = _five(spf)
    add(spf, files, target={"track_id": "video|Camera 1"})
    t = _tracks(spf.session)
    assert list(t) == ["Camera 1"] and len(t["Camera 1"]) == 6, t                          # their track, their choice: nothing is split


# ------------------------------------------------------------------------------------------------ the same names whichever way the files came
def _lab_name(session):
    return sorted((t["label"], t["name"], tuple(sorted(b["name"] for b in t["clips"]))) for t in synclanes.lanes(session)["tracks"]["video"] if t["clips"])


def _proxy_camera_set(sp):
    x = S.speech(260, R, 351)
    _vid(sp, "00-R-BMC6KPRO/Proxies", "A003_C002.mov", x, 0, 80, 1, tags=BRAW_PROXY)           # only the proxies of the BMC camera: their folder is 'Proxies'
    _vid(sp, "00-R-BMC6KPRO/Proxies", "A003_C003.mov", x, 100, 40, 2, tags=BRAW_PROXY)
    _vid(sp, "02-R-IP16PRO-422", "A001_C048.mov", x, 60, 80, 3, tags=IPHONE, gain=0.3)
    _vid(sp, "03-R-XT4", "DSCF7597.MOV", x, 30, 80, 5, tags=XT4, gain=0.4)
    return sorted(os.path.join(dp, f) for dp, _d, fs in os.walk(sp.media) for f in fs if f.lower().endswith(".mov"))


def test_each_camera_track_has_the_same_label_and_name_as_a_list_and_as_folders(spf):
    files = _proxy_camera_set(spf)
    s1 = spf.session
    add(spf, files)
    s2 = syncplus.new_session("folders")["id"]
    spf.session = s2
    add(spf, [os.path.join(spf.media, d) for d in sorted(os.listdir(spf.media))])
    a, b = _lab_name(s1), _lab_name(s2)
    assert a == b, (a, b)
    assert [(l, n) for l, n, _c in a] == [("00-R-BMC6KPRO", "00-R-BMC6KPRO"), ("02-R-IP16PRO-422", "02-R-IP16PRO-422"), ("03-R-XT4", "03-R-XT4")], a       # the camera's folder (Proxies belongs to its camera), never 'Camera 1' for a camera
    assert not [t for t in synclanes.lanes(s1)["tracks"]["video"] if t["label"] == "Camera 1" or t["name"] == "Camera 1"]


def test_a_proxies_folder_dropped_alone_is_called_by_its_camera_folder(spf):
    _proxy_camera_set(spf)
    add(spf, [os.path.join(spf.media, "00-R-BMC6KPRO", "Proxies")])
    assert [(t["label"], t["name"]) for t in synclanes.lanes(spf.session)["tracks"]["video"] if t["clips"]] == [("00-R-BMC6KPRO", "00-R-BMC6KPRO")]


def test_clips_that_share_no_folder_are_called_by_the_camera_identity(spf):
    x = S.speech(200, R, 361)
    _vid(spf, "CARD_1", "S1.mov", x, 0, 60, 1, tags=BRAW)                                     # one body, two folders: no folder name can speak for it
    _vid(spf, "CARD_2", "S2.mov", x, 80, 60, 2, tags=BRAW)
    _vid(spf, "OTHER", "P1.mov", x, 30, 60, 3, tags=XT4, gain=0.4)
    files = sorted(os.path.join(dp, f) for dp, _d, fs in os.walk(spf.media) for f in fs if f.lower().endswith(".mov"))
    add(spf, files)
    got = {t["name"]: sorted(b["name"] for b in t["clips"]) for t in synclanes.lanes(spf.session)["tracks"]["video"] if t["clips"]}
    assert got == {"OTHER": ["P1.mov"], "Blackmagic Design Pocket Cinema": ["S1.mov", "S2.mov"]}, got              # the body's label, cut to the 31 characters a track name holds


def test_camera_n_only_when_nothing_is_known():
    c = lambda card, lab: {"m": {"camera": {"label": lab}, "technical": {}}, "card": card, "rel": "x.mov", "root": "/m/" + card}
    assert synclanes._camera_name([c("A", "Camera 1")], [[c("A", "Camera 1")]]) == "A"
    assert synclanes._camera_name([c("", "Blackmagic X 1234")], []) == "Blackmagic X 1234"
    assert synclanes._camera_name([c("", "Camera 3")], []) is None                              # no folder, no body: the track will be 'Camera N'
    two = [[c("CARD", "A cam")], [c("CARD", "B cam")]]
    assert [synclanes._camera_name(g, two) for g in two] == ["CARD A cam", "CARD B cam"]       # two cameras in one folder


def test_a_track_the_person_named_is_not_taken_over(spf):
    files = _proxy_camera_set(spf)
    synclanes.track_action(spf.session, {"action": "rename", "track": "video|Camera 1", "name": "Wide"}, "sp")
    add(spf, files)
    assert [t["name"] for t in synclanes.lanes(spf.session)["tracks"]["video"]] == ["Wide", "00-R-BMC6KPRO", "02-R-IP16PRO-422", "03-R-XT4"]
