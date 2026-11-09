"""The whole chain, for real: a sound card and a camera card are plugged in (either order), offloaded to two verified copies each by the Hub, and the sync happens by itself
in the Hub's background worker. Also: the recorder on the sound card is identified and mapped to its sound operator, like a camera."""
import os, json
import numpy as np
from conftest import new_project, drive, card, plug
from helpers import wait_for, SONY_XML
import avsynth as S
from test_avsync import R, mic, sl
from dit import db, projects, avsync, ident, bwf

CAMS = (("Cam A", "Sony", "FX6", "4201234", "Ayse"), ("Sound A", "Sound Devices", "833", "833-77", "Mia"))


def finished(w, n):
    return wait_for(lambda: (lambda js: js if len(js) >= n and all(j["state"] in ("done", "one_copy", "failed", "attention") for j in js) else None)(db.q("SELECT * FROM job ORDER BY id")), 180, what="%d jobs" % n)


def test_sound_card_then_camera_card_sync_by_themselves_and_the_recorder_maps_to_its_operator(w):
    new_project(w, cams=CAMS)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    x = S.speech(40, R, 31)
    w.imgs.make("SND_S01", 64, "ExFAT")
    w.imgs.prefill("SND_S01", lambda mp: S.write_wav(os.path.join(mp, "SOUND", "S01.WAV"), np.stack([x, x * .4], 1), R, 24, tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="Sound Devices 833",
                                                      originator_ref="USSDV1", ixml={"SCENE": "7", "TAKE": "2", "USER": {"SERIAL": "833-77"}, "TIMECODE_RATE": "25/1"}, tracks=["Boom", "Lav"], date="2026-11-07", time="10:00:00"))
    projects.add_card(w.pid, w.cams["Sound A"], "S01", "Mia", volume_name="SND_S01")
    plug(w, "SND_S01")
    js = finished(w, 1)
    assert js[0]["state"] == "done"
    assert js[0]["camera_id"] == w.cams["Sound A"] and js[0]["operator"] == "Mia"                         # the recorder is found by its serial and mapped to the sound operator
    sound_clip = db.one("SELECT meta_json, thumb FROM clip WHERE job_id=?", (js[0]["id"],))
    m = json.loads(sound_clip["meta_json"])
    assert m["sound"]["recorder"]["serial"] == "833-77" and m["sound"]["ixml"]["scene"] == "7" and sound_clip["thumb"].endswith(".png")
    d = {r["role"]: r for r in db.q("SELECT * FROM job_dest WHERE job_id=?", (js[0]["id"],))}
    assert d["A"]["state"] == d["B"]["state"] == "complete" and d["A"]["mhl_ok"] == 1                      # two verified copies: the generic path covers sound
    for root, role in ((a, "A"), (b, "B")):
        assert os.path.isfile(os.path.join(root, d[role]["rel_dir"], "SOUND/S01.WAV"))
    # now the camera card arrives; nothing is pressed
    w.imgs.make("CAMA_A001", 64, "ExFAT")
    def camera_card(mp):
        S.make_video(os.path.join(mp, "PRIVATE", "M4ROOT", "CLIP", "A001C0001.mov"), mic(sl(x, 12.0, 10)), R, 25, "10:00:12:00", "2026-11-07T10:00:12Z")
        # A card label alone is not proof of the camera (folders rule): the card's own files must name it, like a real Sony card's sidecar does (body serial of "Cam A").
        with open(os.path.join(mp, "PRIVATE", "M4ROOT", "CLIP", "A001C0001M01.XML"), "w") as f:
            f.write(SONY_XML % "4201234")
    w.imgs.prefill("CAMA_A001", camera_card)
    projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name="CAMA_A001")
    plug(w, "CAMA_A001")
    finished(w, 2)
    vj = [j for j in db.q("SELECT * FROM job ORDER BY id") if j["camera_id"] == w.cams["Cam A"]][0]["id"]
    e = wait_for(lambda: (lambda e: e if e and e["state"] == "matched" and e["links"][0]["method"] == "timecode+waveform" else None)(avsync.effective_all().get((vj, "PRIVATE/M4ROOT/CLIP/A001C0001.mov"))), 120, what="the sync worker (timecode at once, the waveform once no copy is running)")
    lk = e["links"][0]
    assert lk["method"] == "timecode+waveform" and abs(lk["a_at_v0"] - 12 * R) <= 1 and lk["aname"] == "S01.WAV"
