"""Where Sync puts a clip in time (the core): anchors keep their timecode; a clip with no trusted time (no timecode, or only a creation time) is placed from its BEST audio link to a
placed clip, chains included; recorders use their best link (never the first one found); hand locks and "Let Sync reorder" off are respected. Real server code on synthetic footage."""
import os
import numpy as np
import pytest
import avsynth as S
from sp_rig import sp, add, sweep, R, mic  # noqa: F401
from dit import syncplus, synclanes, avsync

DAY0 = 36000.0                                  # 10:00:00:00 in seconds of day: the recorder's timecode at the start of the speech


@pytest.fixture
def spf(sp, monkeypatch):
    monkeypatch.setenv("DIT_SYNC_TRACKS", "fixed")
    sp.session = syncplus.new_session("Place")["id"]
    return sp


def speech():
    return S.speech(70, R, 1)


def cut(x, a, b):
    return x[int(a * R):int(b * R)]


def recorder(sp_, x, name="S001.WAV", serial="SN100", tc="10:00:00:00"):
    S.write_wav(os.path.join(sp_.media, "SOUND", name), np.stack([x] + [mic(x, 10 + i, 0.3) for i in range(3)], axis=1), R, 24, tc_samples=S.tc_samples_of(tc, 25), originator="Sound Devices 833",
                originator_ref="USSDV" + serial, ixml={"SCENE": "5", "TAPE": "R1", "NOTE": "boom", "USER": {"SERIAL": serial}, "TIMECODE_RATE": "25/1"}, tracks=["Boom", "Lav1", "Lav2", "Mix"], date="2026-11-07", time="10:00:00")


def cam_a(sp_, x, a, n=1, card="CARD_A", dur=6):
    """Camera A: a good clock (timecode jammed to the recorder)."""
    h, m, s = 10, 0, int(a)
    S.make_video(os.path.join(sp_.media, card, "A001C00%d.mov" % n), mic(cut(x, a, a + dur), 5 + n), R, 25, "%02d:%02d:%02d:00" % (h, m + s // 60, s % 60), "2026-11-07T10:00:%02dZ" % (a % 60))


def dslr(sp_, x, a, n=1, hours_off=9, dur=6):
    """A DSLR with NO timecode and a clock hours off: only its audio says where it belongs. The clip is the speech from a to a+6 seconds."""
    S.make_video(os.path.join(sp_.media, "CARD_C", "C000%d.mov" % n), mic(cut(x, a, a + dur), 20 + n), R, 25, None, "2026-11-07T%02d:%02d:00Z" % (10 + hours_off, n))


def starts(sp_):
    out = {}
    for t in synclanes.lanes(sp_.session)["tracks"]["video"] + synclanes.lanes(sp_.session)["tracks"]["sound"]:
        for b in t["clips"]:
            out[b["name"]] = b
    return out


def files(sp_):
    return [os.path.join(dp, n) for dp, _d, fn in os.walk(sp_.media) for n in sorted(fn) if n.lower().endswith((".mov", ".wav"))]


def test_a_dslr_with_no_timecode_follows_the_recorder_to_the_right_moment(spf):
    x = speech()
    recorder(spf, x)
    cam_a(spf, x, 2)
    dslr(spf, x, 30, 1)                                          # its audio is NOT where camera A's is: only the recorder knows both
    dslr(spf, x, 14, 2)
    add(spf, files(spf))
    sweep(spf.session)
    b = starts(spf)
    assert b["C0001.mov"]["state"] in ("matched", "locked", "check_drift") and b["C0002.mov"]["state"] in ("matched", "locked", "check_drift"), {k: v["state"] for k, v in b.items()}
    assert abs(b["A001C001.mov"]["sync_start_s"] - (DAY0 + 2)) <= 0.04                                        # the anchor keeps its timecode
    assert abs(b["C0001.mov"]["sync_start_s"] - (DAY0 + 30)) <= 0.04, b["C0001.mov"]["sync_start_s"]          # 9 h off by its clock; within a frame of its real moment through the recorder
    assert abs(b["C0002.mov"]["sync_start_s"] - (DAY0 + 14)) <= 0.04
    assert abs(b["S001.WAV"]["sync_start_s"] - DAY0) <= 0.04


def test_a_dslr_with_no_timecode_follows_camera_a_when_there_is_no_recorder(spf):
    x = speech()
    cam_a(spf, x, 10, dur=16)
    dslr(spf, x, 11, dur=16)                                     # shot the same moments as camera A (overlapping audio), nobody recorded them
    add(spf, files(spf))
    sweep(spf.session)
    b = starts(spf)
    assert abs(b["A001C001.mov"]["sync_start_s"] - (DAY0 + 10)) <= 0.04
    assert abs(b["C0001.mov"]["sync_start_s"] - (DAY0 + 11)) <= 0.05, (b["C0001.mov"]["sync_start_s"], b["C0001.mov"]["state"])


def test_the_recorder_spot_does_not_depend_on_the_order_the_links_were_found_in(spf, monkeypatch):
    x = speech()
    recorder(spf, x)
    cam_a(spf, x, 2, 1)
    cam_a(spf, x, 22, 2)
    add(spf, files(spf))
    sweep(spf.session)
    first = starts(spf)["S001.WAV"]["sync_start_s"]
    real = avsync.link_index

    def shuffled(eff=None):                                     # the same links, found in the opposite order
        r = real(eff)
        for side in ("video", "sound"):
            for info in r[side].values():
                info["links"] = list(reversed(info["links"]))
        return r
    monkeypatch.setattr(avsync, "link_index", shuffled)
    assert starts(spf)["S001.WAV"]["sync_start_s"] == first
    monkeypatch.setattr(avsync, "link_index", real)
    assert [starts(spf)["S001.WAV"]["sync_start_s"] for _ in range(3)] == [first] * 3
    assert abs(first - DAY0) <= 0.04


def test_the_recorder_takes_its_best_link_not_the_first(spf, monkeypatch):
    x = speech()
    recorder(spf, x)
    cam_a(spf, x, 2, 1)
    cam_a(spf, x, 22, 2)
    add(spf, files(spf))
    sweep(spf.session)
    real = avsync.link_index

    def skewed(eff=None):                                       # the link to A001C001 is the weaker one and lies by 3 s: the best (A001C002) must win whatever the order
        r = real(eff)
        for info in r["sound"].values():
            for lk in info["links"]:
                if lk["other"]["name"] == "A001C001.mov":
                    lk["confidence"] = 0.51
                    lk["offset_samples"] = (lk["offset_samples"] or 0) + 3 * 48000
        return r
    monkeypatch.setattr(avsync, "link_index", skewed)
    assert abs(starts(spf)["S001.WAV"]["sync_start_s"] - DAY0) <= 0.04


def test_a_hand_lock_keeps_its_track_while_the_clip_still_lands_on_its_moment(spf):
    x = speech()
    recorder(spf, x)
    cam_a(spf, x, 2)
    dslr(spf, x, 30, 1)
    add(spf, files(spf))
    synclanes.track_action(spf.session, {"action": "add", "kind": "video", "name": "Tele"}, "sp")
    c = next(c for c in avsync.load_clips(spf.session) if c["name"] == "C0001.mov")
    synclanes.track_action(spf.session, {"action": "assign", "clips": [{"job_id": c["job_id"], "rel": c["rel"]}], "track": "video|Tele"}, "sp")
    sweep(spf.session)
    synclanes.track_action(spf.session, {"action": "sync"}, "sp")
    b = starts(spf)["C0001.mov"]
    assert b["track"] == "video|Tele" and b["placed_by_hand"]
    assert abs(b["sync_start_s"] - (DAY0 + 30)) <= 0.04


def test_with_reorder_off_the_clips_stay_put_and_only_their_state_updates(spf):
    x = speech()
    recorder(spf, x)
    cam_a(spf, x, 2)
    dslr(spf, x, 30, 1)
    add(spf, files(spf))
    before = starts(spf)["C0001.mov"]["start_s"]                                                           # where it sits before any sync (its own creation time)
    synclanes.track_action(spf.session, {"action": "sync_option", "option": "sync_reorders", "kind": "video", "value": False}, "sp")
    sweep(spf.session)
    synclanes.track_action(spf.session, {"action": "sync"}, "sp")
    b = starts(spf)["C0001.mov"]
    assert b["state"] in ("matched", "locked", "check_drift")
    assert b["start_s"] == before and abs(b["sync_start_s"] - (DAY0 + 30)) <= 0.04                          # shown where it was; the synced spot is still reported
    synclanes.track_action(spf.session, {"action": "sync_option", "option": "sync_reorders", "kind": "video", "value": True}, "sp")
    assert abs(starts(spf)["C0001.mov"]["start_s"] - (DAY0 + 30)) <= 0.04


def test_the_sync_message_counts_what_moved_since_the_pages_last_picture_even_if_the_worker_moved_it(spf):
    x = speech()
    recorder(spf, x)
    cam_a(spf, x, 2)
    dslr(spf, x, 30, 1)
    add(spf, files(spf))
    synclanes.lanes(spf.session)                                                                  # the page's picture: nothing is placed yet
    sweep(spf.session)                                                                            # the background worker places the clips BEFORE the press
    r = synclanes.track_action(spf.session, {"action": "sync"}, "sp")
    assert r["moves"] and "0 clips moved" not in r["message"] and r["message"].startswith("Synced. ") and "moved" in r["message"], r["message"]
    n = len(r["moves"])
    assert r["message"].startswith("Synced. %d clip%s moved" % (n, "" if n == 1 else "s"))
    assert any(mv["key"] and abs(mv["to_start_s"] - mv["from_start_s"]) > 1 for mv in r["moves"])   # the DSLR really travelled hours
    r2 = synclanes.track_action(spf.session, {"action": "sync"}, "sp")                            # nothing new this time
    assert r2["moves"] == [] and r2["message"].startswith("Synced. Everything was already in place"), r2["message"]
    assert "0 clips moved" not in r2["message"]


def test_if_the_page_already_saw_the_clips_in_place_the_press_says_so(spf):
    x = speech()
    recorder(spf, x)
    cam_a(spf, x, 2)
    dslr(spf, x, 30, 1)
    add(spf, files(spf))
    sweep(spf.session)
    synclanes.lanes(spf.session)                                                                  # the page polled after the worker placed them: it already shows the synced picture
    r = synclanes.track_action(spf.session, {"action": "sync"}, "sp")
    assert r["moves"] == [] and "Everything was already in place" in r["message"]


def test_a_unsynced_count_still_rides_on_the_message(spf):
    x = speech()
    recorder(spf, x)
    other = S.speech(10, R, 99)
    S.make_video(os.path.join(spf.media, "CARD_C", "C0009.mov"), mic(other[:R * 4], 33), R, 25, None, "2026-11-07T19:30:00Z")
    add(spf, files(spf))
    sweep(spf.session)
    synclanes.lanes(spf.session)
    r = synclanes.track_action(spf.session, {"action": "sync"}, "sp")
    assert "could not be synced" in r["message"] and r["message"].endswith(".")


def test_a_creation_time_only_clip_nobody_can_link_stays_where_it_is_and_is_red(spf):
    x = speech()
    recorder(spf, x)
    cam_a(spf, x, 2)
    other = S.speech(10, R, 99)                                  # speech nobody recorded
    S.make_video(os.path.join(spf.media, "CARD_C", "C0009.mov"), mic(other[:R * 4], 33), R, 25, None, "2026-11-07T19:30:00Z")
    add(spf, files(spf))
    sweep(spf.session)
    b = starts(spf)["C0009.mov"]
    assert b["unsynced"] and b["state"] in ("no_match", "candidates")
    assert b["sync_start_s"] == b["start_s"] and b["start_s"] > 12 * 3600                                    # its own creation time (hours from the recorder's morning): never a made-up position
