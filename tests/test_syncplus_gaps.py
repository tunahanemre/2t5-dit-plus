"""Backend gaps found by the UI: settings keys (media_mode, sync_multicam, theme; unknown keys are a 400), thumbnails only when one exists, rename refs (file / roll / recorder), clip preview.
Sandbox media only."""
import http.client, json, os
import numpy as np
import pytest
import avsynth as S
from sp_rig import sp, add, make_set, sweep, tree, R, mic  # noqa: F401
from test_syncplus_service import svc, call  # noqa: F401
from dit import config, db, names, syncplus, synclanes, avsync


class H:
    read_only = False


# ------------------------------------------------------------------------------------------------------------ 1. settings keys
def test_dit_plus_settings_accept_media_mode_and_sync_multicam_and_reject_unknown_keys(sp, monkeypatch):
    import server
    monkeypatch.setattr(config, "SYNC_ONLY", False)
    assert server._set(q={}, body={"media_mode": "dailies", "sync_multicam": False}, h=H()) == {"ok": True}
    assert db.get_setting("media_mode") == "dailies" and db.get_setting("sync_multicam") is False
    assert server._set(q={}, body={"media_mode": "raw", "sync_multicam": True}, h=H()) == {"ok": True} and db.get_setting("media_mode") == "raw"
    for bad in ({"media_mode": "proxy"}, {"media_mode": True}, {"sync_multicam": "auto"}, {"no_such_key": 1}, {"media_mode": "raw", "theme": "dark"}):
        with pytest.raises(ValueError):
            server._set(q={}, body=bad, h=H())
    assert db.get_setting("media_mode") == "raw"                             # a refused body changes nothing
    ro = type("RO", (), {"read_only": True})()
    code, body = server._set(q={}, body={"media_mode": "dailies"}, h=ro)[0:2]  # a deliverable-changing setting: this Mac's own window only
    assert code == 403 and db.get_setting("media_mode") == "raw"
    assert config.DEFAULTS["media_mode"] == "raw"


def test_sync_plus_settings_keys_and_theme_persist_in_the_service(sp):
    assert syncplus.settings_get()["theme"] == "system" and syncplus.settings_get()["media_mode"] == "raw"
    assert syncplus.settings_set({"theme": "dark", "media_mode": "dailies", "multicam": "off"})["theme"] == "dark"
    again = syncplus.settings_get()                                           # read back from the database, not from a page
    assert again["theme"] == "dark" and again["media_mode"] == "dailies" and again["multicam"] == "off" and db.get_setting("media_mode") == "dailies"
    for bad in ({"theme": "pink"}, {"colour": "x"}, {"media_mode": "x"}, {"multicam": "x"}):
        with pytest.raises(ValueError):
            syncplus.settings_set(bad)
    assert syncplus.settings_get()["theme"] == "dark"


def test_theme_over_http(svc, sp):
    assert call(svc.port, "POST", "/api/sp/settings", {"theme": "light"}, svc.token)[1]["theme"] == "light"
    assert call(svc.port, "GET", "/api/sp/settings", None, svc.token)[1]["theme"] == "light"
    code, b = call(svc.port, "POST", "/api/sp/settings", {"themes": "x"}, svc.token)
    assert code == 400 and "no such setting" in b["error"]


# ------------------------------------------------------------------------------------------------------------ 2. thumbnails
def test_thumb_urls_only_when_a_thumbnail_exists(sp, monkeypatch):
    make_set(sp)
    add(sp, sp.media)
    sweep(sp.session)
    rows = db.q("SELECT c.job_id, c.rel, c.thumb FROM clip c")
    withthumb = [r for r in rows if r["thumb"] and os.path.isfile(r["thumb"])]
    assert withthumb, "the build makes thumbnails"
    lan = synclanes.lanes(sp.session)
    blocks = [b for t in lan["tracks"]["video"] + lan["tracks"]["sound"] for b in t["clips"]]
    for b in blocks:
        has = any(r["job_id"] == b["job_id"] and r["rel"] == b["rel"] for r in withthumb)
        assert (b["thumb"] is not None) == has and (not has or b["thumb"].startswith("/api/sp/clip/"))
    # a file that went missing, and a row with no thumbnail at all: null, not a URL that 404s
    gone = withthumb[0]
    os.rename(gone["thumb"], gone["thumb"] + ".moved")
    db.run("UPDATE clip SET thumb=NULL WHERE job_id=? AND rel=?", (withthumb[-1]["job_id"], withthumb[-1]["rel"]))
    monkeypatch.setattr(config, "SYNC_ONLY", False)                           # the DIT+ browser rows
    rows2 = synclanes.browse(sp.session, {})["rows"]
    by = {(r["job_id"], r["rel"]): r["thumb"] for r in rows2}
    assert by[(gone["job_id"], gone["rel"])] is None and by[(withthumb[-1]["job_id"], withthumb[-1]["rel"])] is None
    ok = [r for r in withthumb[1:-1]]
    for r in ok:
        assert by[(r["job_id"], r["rel"])].startswith("/api/thumb/%d/" % r["job_id"])


# ------------------------------------------------------------------------------------------------------------ 3. rename refs
def test_rename_refs_file_roll_and_recorder_scopes_work_from_the_block(sp):
    make_set(sp)                                                              # SN100: a recorder with a serial
    x = S.speech(8, R, 7)
    S.write_wav(os.path.join(sp.media, "NOSERIAL", "N001.WAV"), np.stack([x, x * 0.5], 1), R, 24, tc_samples=S.tc_samples_of("14:00:00:00", 25), originator="ZOOM", originator_ref="",
                ixml={"SCENE": "9", "TAPE": "R9", "TIMECODE_RATE": "25/1"}, tracks=["A", "B"], date="2026-11-06", time="14:00:00")       # another recording day: its own offload / roll
    add(sp, sp.media)
    blocks = {b["name"]: b for t in synclanes.lanes(sp.session)["tracks"]["sound"] for b in t["clips"]}
    s1, n1 = blocks["S001.WAV"], blocks["N001.WAV"]
    assert set(s1["name_refs"]) == {"file", "roll", "recorder", "recorder_label"} and s1["name_refs"]["recorder"] and s1["name_refs"]["roll"] == str(s1["job_id"])
    assert n1["name_refs"]["recorder"] is None                                # no serial: a recorder-wide rename is not offered
    def chan(name, ch):
        t = next(b for t in synclanes.lanes(sp.session)["tracks"]["sound"] for b in t["clips"] if b["name"] == name)
        return next(c["name"] for c in t["channels"] if c["ch"] == ch)
    pid = sp.session
    names.set_name(pid, "file", s1["name_refs"]["file"], 1, "FileName")
    names.set_name(pid, "roll", s1["name_refs"]["roll"], 2, "RollName")
    names.set_name(pid, "recorder", s1["name_refs"]["recorder"], 3, "RecName")
    assert [chan("S001.WAV", c) for c in (1, 2, 3)] == ["FileName", "RollName", "RecName"]
    with pytest.raises(names.NameError_):
        names.set_name(pid, "recorder", "job" + str(n1["job_id"]), 1, "X")      # the unit-less key is refused with a plain sentence
    # the track's own name (recorder_label) and a camera angle
    r = synclanes.track_action(pid, {"action": "rename", "track": "sound|%s" % s1["name_refs"]["recorder_label"], "name": "Rig 1"}, "sp")
    assert r["ok"]
    v = next(b for t in synclanes.lanes(pid)["tracks"]["video"] for b in t["clips"])
    names.set_name(pid, "angle", v["name_refs"]["angle"], 0, "Wide")
    assert next(t for t in synclanes.lanes(pid)["tracks"]["video"] if t["label"] == v["track"].split("|", 1)[1])["name"] == "Wide"


# ------------------------------------------------------------------------------------------------------------ 6. clip preview
def _get(port, token, path, rng=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    h = {"X-DIT-Standalone": token} if token else {}
    if rng:
        h["Range"] = rng
    c.request("GET", path, headers=h)
    r = c.getresponse()
    return r.status, r.read(), dict(r.getheaders())


def test_clip_play_gives_a_playable_original_read_only_and_a_still_when_it_cannot_play(svc, sp):
    x = S.speech(6, R, 5)
    S.make_video(os.path.join(sp.media, "CARD", "A001C001.mp4"), mic(x), R, 25, "10:00:00:00", "2026-11-07T10:00:00Z", audio_codec="aac", fmt="mp4")
    S.make_video(os.path.join(sp.media, "CARD", "A001C002.mov"), mic(x), R, 25, "10:01:00:00", "2026-11-07T10:01:00Z")             # PCM sound in a .mov: not played as it is
    S.write_wav(os.path.join(sp.media, "SND", "S1.WAV"), np.stack([x, x], 1), R, 24, tc_samples=S.tc_samples_of("10:00:00:00", 25), originator="ZOOM", originator_ref="Z1",
                ixml={"TIMECODE_RATE": "25/1"}, tracks=["A", "B"], date="2026-11-07", time="10:00:00")
    add(sp, sp.media)
    before = tree(sp.media)
    clips = {c["name"]: c for c in avsync.load_clips(sp.session)}
    import urllib.parse
    key = lambda n: urllib.parse.quote("%d|%s" % (clips[n]["job_id"], clips[n]["rel"]), safe="")
    code, body, _h = _get(svc.port, svc.token, "/api/sp/clip/%s/play" % key("A001C001.mp4"))
    doc = json.loads(body)
    assert code == 200 and doc["playable"] is True and doc["read_only"] is True and doc["url"].endswith("/media") and doc["poster"] and doc["mode"] == "raw"
    path = avsync.media_path(clips["A001C001.mp4"]["job_id"], clips["A001C001.mp4"]["rel"])
    size = os.path.getsize(path)
    code, part, h = _get(svc.port, svc.token, doc["url"], "bytes=0-99")
    assert code == 206 and part == open(path, "rb").read(100) and h["Content-Range"] == "bytes 0-99/%d" % size              # the original itself, byte ranges, read-only
    code, tail, _h = _get(svc.port, svc.token, doc["url"], "bytes=-50")
    assert code == 206 and tail == open(path, "rb").read()[-50:]
    assert _get(svc.port, svc.token, doc["url"].replace("/media", "/media"))[0] == 200
    code, body, _h = _get(svc.port, svc.token, "/api/sp/clip/%s/play" % key("A001C002.mov"))
    doc2 = json.loads(body)
    assert code == 200 and doc2["playable"] is False and doc2["url"] is None and doc2["poster"] and "still frame" in doc2["message"]
    code, still, _h = _get(svc.port, svc.token, doc2["poster"])
    assert code == 200 and still[:2] == b"\xff\xd8"                            # a JPEG frame decoded from the original
    code, body, _h = _get(svc.port, svc.token, "/api/sp/clip/%s/play" % key("S1.WAV"))
    assert json.loads(body)["kind"] == "sound" and json.loads(body)["audio"].endswith("/audio")
    assert _get(svc.port, svc.token, "/api/sp/clip/%s/play" % urllib.parse.quote("999|nope", safe=""))[0] == 404
    assert _get(svc.port, None, "/api/sp/clip/%s/play" % key("A001C001.mp4"))[0] == 401
    assert tree(sp.media) == before                                            # nothing was written beside the source
