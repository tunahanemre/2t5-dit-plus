"""UI round 2, backend, Clips additions: has_audio and pixel_aspect / squeeze on the clip payloads, and the manual sound-to-video pairing route (the existing /api/sync/pair)."""
import os, subprocess
import pytest
from helpers_lite import lite
from pfix import pj
import avsynth as S
from test_avsync import wav_card, cam_card, mic, sl, R
from dit import api, avsync, db, dual, meta, player, proxy
import server


def lib(jid_rel):
    return {(c["job_id"], c["rel"]): c for c in api.library()}[jid_rel]


def test_has_audio_is_true_only_when_the_video_file_has_an_audio_stream(lite):
    x = S.speech(20, R, 3)
    with_a = cam_card(lite, "CAMA", mic(sl(x, 1, 8)), "10:00:01:00")
    no_a = cam_card(lite, "CAMB", mic(sl(x, 1, 8)), "10:00:01:00", has_audio=False)
    assert lib(with_a)["has_audio"] is True
    assert lib(no_a)["has_audio"] is False


def test_pixel_aspect_and_squeeze_are_stored_from_ffprobe_and_in_both_payloads(pj):
    ff = meta.tool("ffmpeg")
    src = os.path.join(pj.root, "ana.mp4")
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=640x360:r=25:d=2", "-vf", "setsar=4/3", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "12", src], check=True, capture_output=True)
    jid = pj.add_files("CARDANA", {"CLIP/ANA.mp4": src})
    sq = pj.add("CARDSQ", {"CLIP/SQ.mp4": dict(fps=25, dur=1.0)})
    row = lib((jid, "CLIP/ANA.mp4"))
    assert row["pixel_aspect"] == 1.3333 and row["squeeze"] == 1.3333
    assert lib((sq, "CLIP/SQ.mp4"))["pixel_aspect"] == 1.0 and lib((sq, "CLIP/SQ.mp4"))["squeeze"] == 1.0
    d = player.play_doc(proxy.clip_id(jid, "CLIP/ANA.mp4"), request_proxy=False)
    assert d["pixel_aspect"] == 1.3333 and d["squeeze"] == 1.3333 and d["width"] == 640
    assert player.play_doc(proxy.clip_id(sq, "CLIP/SQ.mp4"), request_proxy=False)["squeeze"] == 1.0


def test_a_clip_probed_before_the_sar_was_stored_is_asked_once_from_the_file(pj):
    ff = meta.tool("ffmpeg")
    src = os.path.join(pj.root, "ana2.mp4")
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=640x360:r=25:d=2", "-vf", "setsar=2/1", "-c:v", "libx264", "-pix_fmt", "yuv420p", src], check=True, capture_output=True)
    jid = pj.add_files("CARDOLD", {"CLIP/OLD.mp4": src})
    db.update_meta(jid, "CLIP/OLD.mp4", lambda m: m["technical"].pop("sar", None) and None)       # as if offloaded by an older build
    assert lib((jid, "CLIP/OLD.mp4"))["pixel_aspect"] is None
    assert player.play_doc(proxy.clip_id(jid, "CLIP/OLD.mp4"), request_proxy=False)["squeeze"] == 2.0


def test_squeeze_helpers():
    assert meta.pixel_aspect("4:3") == 1.3333 and meta.pixel_aspect("1:1") == 1.0 and meta.pixel_aspect("0:1") is None and meta.pixel_aspect(None) is None and meta.pixel_aspect("x") is None
    assert meta.squeeze_fields({}) == {"pixel_aspect": None, "squeeze": None}


def test_manual_pairing_already_takes_any_sound_and_any_video_locks_and_undoes(lite):
    """/api/sync/pair is the drag-to-pair route: it does not need the sound to be a suggested candidate. /api/sync/unpair is its Undo."""
    x, y = S.speech(40, R, 5), S.speech(40, R, 99)
    wj, wr = wav_card(lite, "SND", x)
    vj, vr = cam_card(lite, "CAM", mic(sl(y, 3, 8)), "14:30:00:00")                       # other sound, other time of day: nothing matches it by itself
    avsync.sweep()
    assert avsync.effective_all()[(vj, vr)]["state"] == "unmatched"
    r = server._sync_pair({}, {"vjob": vj, "vrel": vr, "ajob": wj, "arel": wr}, None)
    assert r["ok"] and r["link"]["method"].startswith("manual")
    e = avsync.effective_all()[(vj, vr)]
    assert e["locked"] and e["state"] == "matched" and (e["links"][0]["ajob"], e["links"][0]["arel"]) == (wj, wr)
    for _ in range(2):
        avsync.sweep()
    assert avsync.effective_all()[(vj, vr)]["links"][0]["arel"] == wr                      # automatic runs leave it alone
    assert server._sync_unpair({}, {"vjob": vj, "vrel": vr}, None)["ok"]
    assert avsync.effective_all()[(vj, vr)]["links"] == []
    # human-only like the other edit routes, and the pairs travel to the other Mac as av_sync rows
    assert server._page_path("/api/sync/pair") and server._page_path("/api/sync/unpair") and "av_sync" in dual.OWNED
    assert server._sync_pair({}, {"vjob": vj, "vrel": vr, "ajob": vj, "arel": vr}, None)[0] == 400       # a video is not a sound
