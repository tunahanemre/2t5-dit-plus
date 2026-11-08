"""The Player app's standalone routes (feature/finder-open): token + loopback, nothing outside the opened files is readable, no card flow, read-only toward the source,
playlist / takes, sound finding, export (range, strict checks, destination refusals), settings / presets, the Finder default switch (fake LaunchServices) and the Info.plist."""
import json, os, plistlib, time, urllib.parse, urllib.request, urllib.error, shutil
import pytest
from helpers_lite import lite
import pmedia as M
import avsynth as S
from dit import db, power, standalone, filetypes, decoders, config
import server

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def sa(lite, monkeypatch, tmp_path):
    monkeypatch.setenv("DIT_STANDALONE_DIR", str(tmp_path / "appsupport"))
    (tmp_path / "home" / "Movies").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))                    # the default export folder (~/Movies/2T5 DIT+) must never be made in a real home by a test
    monkeypatch.setattr(power, "FAKE", {"pct": 90, "ac": True, "charging": False, "has_battery": True})
    power._cache["v"] = None
    tok = standalone.start()
    srv = server.serve("127.0.0.1", 0, server.Handler)
    ro = server.serve("127.0.0.1", 0, server.RO)                       # stands in for the tailnet (read-only) listener
    port, roport = srv.server_address[1], ro.server_address[1]

    class C:
        pass
    c = C()
    c.token, c.tmp, c.port = tok, tmp_path, port

    def call(method, path, body=None, token=True, port_=None, headers=None):
        h = {"Content-Type": "application/json", **(headers or {})}
        if token is True:
            h[standalone.HEADER] = c.token
        elif token:
            h[standalone.HEADER] = token
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (port_ or port, path), method=method, data=json.dumps(body or {}).encode() if method == "POST" else None, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=60) as x:
                raw = x.read()
                return x.status, (json.loads(raw) if x.headers.get("Content-Type", "").startswith("application/json") else raw), dict(x.headers)
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw), dict(e.headers)
            except ValueError:
                return e.code, raw, dict(e.headers)
    c.get = lambda p, **k: call("GET", p, **k)
    c.post = lambda p, b=None, **k: call("POST", p, b, **k)
    c.ro = lambda p, **k: call("GET", p, port_=roport, **k)
    c.ro_post = lambda p, b=None, **k: call("POST", p, b, port_=roport, **k)
    yield c
    srv.shutdown(); ro.shutdown()


def mp4(tmp, rel, **kw):
    p = str(tmp / "media" / rel)
    M.make_numbered(p, **kw)
    return p


def listing(d):
    return sorted((os.path.join(dp, n), os.path.getsize(os.path.join(dp, n)), int(os.path.getmtime(os.path.join(dp, n)))) for dp, dn, fn in os.walk(d) for n in fn)


# ------------------------------------------------------------------------------------------------------------ security
def test_every_route_needs_the_token_and_the_tailnet_listener_refuses(sa):
    p = mp4(sa.tmp, "A/clip.mp4", dur=1.0)
    st, d, _ = sa.post("/api/standalone/open", {"paths": [p]})
    assert st == 200 and d["added"]
    sid = d["added"][0]["id"]
    for path in ("/api/standalone/playlist", "/api/standalone/%s/play" % sid, "/api/standalone/%s/media" % sid, "/api/standalone/%s/frame?f=0&w=64" % sid, "/api/standalone/settings", "/api/standalone/info"):
        assert sa.get(path, token=False)[0] == 401, path
        assert sa.get(path, token="0" * 64)[0] == 401, path
        assert sa.get(path)[0] == 200 or path.endswith("media"), path
        assert sa.ro(path)[0] == 403, path                                  # the tailnet listener never serves it, token or not
    for path in ("/api/standalone/open", "/api/standalone/%s/export" % sid, "/api/standalone/settings", "/api/standalone/playlist/clear"):
        assert sa.post(path, {}, token=False)[0] == 401, path
    assert sa.ro_post("/api/standalone/open", {"paths": [p]})[0] == 403


def test_a_client_that_is_not_loopback_is_refused_even_with_the_token(sa):
    class H:
        read_only = False
        client_address = ("192.168.1.20", 5555)
        headers = {standalone.HEADER: sa.token}
    assert standalone.gate(H)[0] == 403

    class H2(H):
        client_address = ("100.64.0.1", 5555)
    assert standalone.gate(H2)[0] == 403

    class H3(H):
        client_address = ("127.0.0.1", 5555)
    assert standalone.gate(H3) is None


def test_token_is_fresh_per_launch_private_and_never_in_a_response(sa):
    tp = standalone.appdir("standalone.token")
    assert open(tp).read() == sa.token and (os.stat(tp).st_mode & 0o777) == 0o600
    assert (os.stat(standalone.appdir()).st_mode & 0o777) == 0o700
    t2 = standalone.start()
    assert t2 != sa.token
    p = mp4(sa.tmp, "A/c.mp4", dur=1.0)
    standalone.TOKEN = sa.token
    for path in ("/api/standalone/info", "/api/standalone/settings", "/api/standalone/playlist"):
        st, d, h = sa.get(path)
        assert sa.token not in json.dumps(d, default=str) and sa.token not in json.dumps(h)


def test_only_opened_files_and_take_siblings_are_readable_no_traversal(sa):
    secret = sa.tmp / "secret" / "passwords.mp4"
    M.make_numbered(str(secret), dur=1.0)
    a = mp4(sa.tmp, "A/a.mp4", dur=1.0)
    sid = sa.post("/api/standalone/open", {"paths": [a]})[1]["added"][0]["id"]
    # media routes take an id, never a path: nothing to traverse, and an id that was not issued reads nothing
    for bad in ("../../secret/passwords.mp4", "%2e%2e%2f%2e%2e%2fsecret%2fpasswords.mp4", "0" * 16, "f" * 16, urllib.parse.quote(str(secret), safe="")):
        for sub in ("play", "media", "frame?f=0&w=64", "thumb", "sound", "audio/0000000000"):
            st, _, _ = sa.get("/api/standalone/%s/%s" % (bad, sub))
            assert st == 404, (bad, sub)
    assert sa.post("/api/standalone/open", {"paths": [str(sa.tmp / "nope.mp4")]})[1]["skipped"][0]["reason"] == "not found"
    txt = sa.tmp / "media" / "A" / "notes.txt"
    txt.write_text("x")
    assert sa.post("/api/standalone/open", {"paths": [str(txt)]})[1]["skipped"]
    # a sound route reads only audio files
    assert sa.post("/api/standalone/%s/sound" % sid, {"path": str(secret)})[0] == 400
    # an export cannot be aimed at the clip's own folder
    st, d, _ = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(sa.tmp / "media" / "A")})
    assert st == 400 and "own folder" in d["error"]


def test_r3d_segments_are_one_take_and_only_those_siblings(sa):
    d = sa.tmp / "RED" / "A001_C002.RDC"
    d.mkdir(parents=True)
    for n in ("A001_C002_0101AB_001.R3D", "A001_C002_0101AB_002.R3D", "A001_C003_0101AB_001.R3D"):
        (d / n).write_bytes(b"RED2" + b"\0" * 64)
    st, r, _ = sa.post("/api/standalone/open", {"paths": [str(d / "A001_C002_0101AB_002.R3D")]})
    it = r["added"][0]
    assert [f["name"] for f in it["files"]] == ["A001_C002_0101AB_001.R3D", "A001_C002_0101AB_002.R3D"]       # the take opens, the other clip does not come along
    st, r2, _ = sa.post("/api/standalone/open", {"paths": [str(d / "A001_C002_0101AB_001.R3D")]})
    assert r2["existing"] == [it["id"]] and not r2["added"]
    assert sa.get("/api/standalone/%s/thumb" % it["id"])[0] in (404, 501)               # an unreadable R3D has no thumbnail: never a 500


# ------------------------------------------------------------------------------------------------------------ no card flow, read-only
def test_opening_starts_no_card_flow_writes_nothing_next_to_the_file(sa, monkeypatch):
    p = mp4(sa.tmp, "CARD/CLIP/A001.mp4", dur=2.0)
    before = listing(sa.tmp / "media")
    jobs0 = db.q("SELECT count(*) AS n FROM job")[0]["n"]
    clips0 = db.q("SELECT count(*) AS n FROM clip")[0]["n"]
    called = []
    monkeypatch.setattr(server, "HUB", type("H", (), {"__getattr__": lambda s, k: called.append(k)})(), raising=False)
    st, r, _ = sa.post("/api/standalone/open", {"paths": [p], "play": True})
    sid = r["added"][0]["id"]
    for sub in ("play", "frame?f=3&w=160", "thumb", "sound", "luts"):
        assert sa.get("/api/standalone/%s/%s" % (sid, sub))[0] == 200, sub
    assert listing(sa.tmp / "media") == before                              # not a byte written beside the clip
    assert db.q("SELECT count(*) AS n FROM job")[0]["n"] == jobs0 and db.q("SELECT count(*) AS n FROM clip")[0]["n"] == clips0
    assert set(called) <= {"live"}                                          # (the generic POST gate reads `live`) the hub (watcher, ask-once, remount) was never asked anything
    assert os.path.isdir(standalone.appdir("standalone")) and os.listdir(standalone.appdir("standalone"))      # the cache lives in the app support folder


def test_static_no_write_calls_toward_the_source():
    src = open(os.path.join(REPO, "dit", "standalone.py")).read()
    for bad in ("os.remove(", "shutil.rmtree", "os.unlink(", "os.rmdir(", "rmtree", "os.truncate"):
        assert bad not in src, bad
    ft = open(os.path.join(REPO, "dit", "filetypes.py")).read()
    assert "rmtree" not in ft and "os.remove" not in ft


# ------------------------------------------------------------------------------------------------------------ playing
def test_native_clip_plays_with_range_and_exact_frames(sa):
    p = mp4(sa.tmp, "n/n.mp4", fps=25, dur=2.0, tc="10:00:00:00")
    sid = sa.post("/api/standalone/open", {"paths": [p]})[1]["added"][0]["id"]
    st, d, _ = sa.get("/api/standalone/%s/play" % sid)
    assert d["status"] == "ready" and d["kind"] == "native" and d["standalone"] and d["src"].startswith("/api/standalone/%s/media" % sid)
    assert d["fps"] == 25 and d["tc_start"] == "10:00:00:00" and d["duration_frames"] == 50 and d["probe"]["codec"] == "h264"
    size = os.path.getsize(p)
    st, full, h = sa.get(d["src"])
    assert st == 200 and len(full) == size and h["Accept-Ranges"] == "bytes"
    st, part, h = sa.get(d["src"], headers={"Range": "bytes=10-19"})
    assert st == 206 and part == full[10:20]
    for f in (0, 7, 31, 49):
        st, jpg, _ = sa.get("/api/standalone/%s/frame?f=%d&w=640" % (sid, f))
        assert st == 200 and M.number_of(jpg) == f
    assert sa.get("/api/standalone/%s/frame?f=50&w=64" % sid)[0] == 416


def test_a_prores_file_gets_its_proxy_in_the_cache_not_next_to_it(sa):
    p = mp4(sa.tmp, "pr/pr.mov", fps=25, dur=1.0, vcodec="prores", audio="pcm")
    before = listing(sa.tmp / "media")
    sid = sa.post("/api/standalone/open", {"paths": [p]})[1]["added"][0]["id"]
    db.set_setting("make_proxies", True)
    d = sa.get("/api/standalone/%s/play" % sid)[1]
    assert d["status"] in ("building", "ready")
    t0 = time.time()
    while d["status"] != "ready" and time.time() - t0 < 90:
        time.sleep(1)
        d = sa.get("/api/standalone/%s/play" % sid)[1]
    assert d["status"] == "ready" and d["kind"] == "proxy"
    st, jpg, _ = sa.get("/api/standalone/%s/frame?f=12&w=640" % sid)
    assert st == 200 and M.number_of(jpg) == 12
    assert listing(sa.tmp / "media") == before
    assert os.path.isfile(os.path.join(standalone.appdir("standalone", "proxy"), os.listdir(standalone.appdir("standalone", "proxy"))[0], "player.mp4"))


def test_a_raw_file_without_its_decoder_says_needs_x_install(sa, monkeypatch):
    r = sa.tmp / "raw" / "A.braw"
    r.parent.mkdir()
    r.write_bytes(b"braw" + b"\0" * 100)
    monkeypatch.setattr(decoders, "can_decode", lambda fam: False if fam in ("braw", "r3d", "arri") else True)
    sid = sa.post("/api/standalone/open", {"paths": [str(r)]})[1]["added"][0]["id"]
    d = sa.get("/api/standalone/%s/play" % sid)[1]
    assert d["status"] == "needs_decoder" and d["family"] == "braw" and d["needs"]["dep"] == "braw" and d["needs"]["error"] == "needs_decoder"
    assert sa.get("/api/standalone/%s/frame?f=0&w=64" % sid)[0] in (501, 416)
    g = sa.get("/api/standalone/decoders")[1]
    assert g["gates"]["r3d"]["dep"] == "redline" and g["gates"]["arri"]["dep"] == "art_cmd"


# ------------------------------------------------------------------------------------------------------------ playlist
def test_folder_open_groups_chapters_and_the_playlist_persists(sa):
    for n in ("GX010123.MP4", "GX020123.MP4", "GX010124.MP4"):
        mp4(sa.tmp, "gp/" + n, dur=1.0)
    (sa.tmp / "media" / "gp" / "._GX010123.MP4").write_bytes(b"x")
    st, r, _ = sa.post("/api/standalone/open", {"paths": [str(sa.tmp / "media" / "gp")]})
    names = sorted([f["name"] for f in i["files"]] for i in r["added"])
    assert names == [["GX010123.MP4", "GX020123.MP4"], ["GX010124.MP4"]]
    pl = sa.get("/api/standalone/playlist")[1]
    assert len(pl["items"]) == 2 and pl["current"] == r["current"]
    t0 = time.time()
    while any(i["probing"] for i in pl["items"]) and time.time() - t0 < 30:
        time.sleep(0.5); pl = sa.get("/api/standalone/playlist")[1]
    assert all(i["fps"] == 25 and i["frames"] for i in pl["items"])
    assert sa.get("/api/standalone/%s/thumb" % pl["items"][0]["id"])[0] == 200
    ids = [i["id"] for i in pl["items"]]
    assert sa.post("/api/standalone/playlist", {"order": ids[::-1], "current": ids[1]})[1]["items"][0]["id"] == ids[1]
    saved = json.load(open(standalone.appdir("player-playlist.json")))
    assert len(saved["items"]) == 2
    standalone.start()                                                      # a new session: the old list is "last", nothing is opened by itself
    assert sa.get("/api/standalone/playlist")[0] == 401                       # the old token died with the old launch
    sa.token = standalone.TOKEN
    assert sa.get("/api/standalone/playlist")[1]["items"] == []
    last = sa.get("/api/standalone/playlist/last")[1]["items"]
    assert len(last) == 2 and all(x["exists"] for x in last)
    assert len(sa.post("/api/standalone/playlist/restore", {})[1]["added"]) == 2
    n_media = len(listing(sa.tmp / "media"))
    sa.post("/api/standalone/playlist/remove", {"ids": [i["id"] for i in sa.get("/api/standalone/playlist")[1]["items"]]})
    assert sa.get("/api/standalone/playlist")[1]["items"] == [] and len(listing(sa.tmp / "media")) == n_media     # removing from the list deletes nothing


# ------------------------------------------------------------------------------------------------------------ sound
def test_sound_next_to_the_clip_is_found_and_dropped_wavs_are_attached(sa):
    rate = 48000
    v = str(sa.tmp / "s" / "A001.mov")
    aud = S.speech(4.0, rate)
    S.write_wav(str(sa.tmp / "s" / "A001.wav"), aud, rate=rate, tc_samples=S.tc_samples_of("10:00:00:00", 25, rate))
    S.write_wav(str(sa.tmp / "s" / "REC0007.wav"), aud, rate=rate, tc_samples=S.tc_samples_of("10:00:01:00", 25, rate))
    S.write_wav(str(sa.tmp / "s" / "OTHER.wav"), aud, rate=rate, tc_samples=S.tc_samples_of("14:00:00:00", 25, rate))
    S.make_video(v, aud, rate=rate, fps=25, tc="10:00:00:00", dur=3.0)
    before = listing(sa.tmp / "s")
    sid = sa.post("/api/standalone/open", {"paths": [v]})[1]["added"][0]["id"]
    d = sa.get("/api/standalone/%s/play" % sid)[1]
    kinds = {a["label"]: a for a in d["audio"]}
    assert "A001.wav" in kinds and kinds["A001.wav"]["kind"] == "camera_wav" and kinds["A001.wav"]["offset_samples"] == 0       # same name: attached by itself
    s = sa.get("/api/standalone/%s/sound" % sid)[1]
    cands = {c["name"]: c for c in s["candidates"]}
    assert "REC0007.wav" in cands and cands["REC0007.wav"]["method"] == "tc" and cands["REC0007.wav"]["offset_samples"] == -rate     # starts one second after the picture
    assert "OTHER.wav" not in cands                                                                                                # no timecode overlap
    r = sa.post("/api/standalone/%s/sound" % sid, {"aid": cands["REC0007.wav"]["aid"]})[1]
    assert r["ok"] and r["method"] == "tc"
    d = sa.get("/api/standalone/%s/play" % sid)[1]
    rec = next(a for a in d["audio"] if a["label"] == "REC0007.wav")
    st, mp3, h = sa.get(rec["src"])
    assert st == 200 and h["Content-Type"] == "audio/mpeg" and len(mp3) > 1000
    dropped = sa.tmp / "drop.wav"
    S.write_wav(str(dropped), aud, rate=rate)                               # no timecode at all
    r = sa.post("/api/standalone/%s/sound" % sid, {"path": str(dropped)})[1]
    assert r["method"] == "manual" and r["offset_samples"] == 0
    assert sa.post("/api/standalone/%s/sound/offset" % sid, {"aid": r["aid"], "offset_samples": 480})[0] == 200
    assert listing(sa.tmp / "s") == before                                  # read-only: nothing written beside the files
    sa.post("/api/standalone/%s/sound/detach" % sid, {"aid": r["aid"]})
    assert not any(a["label"] == "drop.wav" for a in sa.get("/api/standalone/%s/play" % sid)[1]["audio"])


# ------------------------------------------------------------------------------------------------------------ export
def wait_job(sa, jid, secs=120):
    t0 = time.time()
    while time.time() - t0 < secs:
        j = next(x for x in sa.get("/api/standalone/exports")[1]["jobs"] if x["id"] == jid)
        if j["state"] in ("done", "failed", "stopped"):
            return j
        time.sleep(0.5)
    raise AssertionError("export did not finish")


def test_export_whole_clip_keeps_the_strict_checks_and_never_overwrites(sa):
    p = mp4(sa.tmp, "e/E001.mp4", fps=25, dur=2.0, tc="10:00:00:00")
    sid = sa.post("/api/standalone/open", {"paths": [p]})[1]["added"][0]["id"]
    out = sa.tmp / "exports"
    out.mkdir()
    st, r, _ = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(out)})
    assert st == 200
    j = wait_job(sa, r["job"]["id"])
    assert j["state"] == "done", j
    chk = j["verify"]["checks"]
    assert all(c["ok"] for c in chk.values()) and chk["frames"]["got"] == 50 and chk["tc"]["got"] == "10:00:00:00" and chk["name"]["got"] == "E001"
    assert os.path.basename(j["out"][0]) == "E001.mov"
    r2 = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(out)})[1]
    j2 = wait_job(sa, r2["job"]["id"])
    assert os.path.basename(j2["out"][0]) == "E001-2.mov" and os.path.exists(j["out"][0])        # nothing overwritten
    assert [x for x in os.listdir(out) if x.startswith("dit-px-")] == []                          # our work folder is gone
    r3 = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit"})[1]                       # no out_dir: the default folder, made (one level) in the home
    j3 = wait_job(sa, r3["job"]["id"])
    assert j3["state"] == "done" and j3["out"][0] == str(sa.tmp / "home" / "Movies" / "2T5 DIT+" / "E001.mov")
    assert sa.post("/api/standalone/exports/%s/reveal" % j["id"], {})[0] in (200,)               # `open -R` (Finder) is started


def test_export_in_out_range_starts_timecode_at_the_in_point(sa):
    p = mp4(sa.tmp, "e/R001.mp4", fps=25, dur=3.0, tc="10:00:00:00")
    sid = sa.post("/api/standalone/open", {"paths": [p]})[1]["added"][0]["id"]
    out = sa.tmp / "exports2"
    out.mkdir()
    r = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(out), "in_frame": 25, "out_frame": 49, "name": "R001-cut"})[1]
    j = wait_job(sa, r["job"]["id"])
    assert j["state"] == "done", j
    assert j["verify"]["checks"]["frames"]["got"] == 25 and j["verify"]["checks"]["tc"]["got"] == "10:00:01:00"
    assert os.path.basename(j["out"][0]) == "R001-cut.mov"
    pr = M.probe(j["out"][0])
    assert pr
    assert sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(out), "in_frame": 40, "out_frame": 999})[0] == 400


def test_export_destinations_are_refused(sa, monkeypatch):
    p = mp4(sa.tmp, "x/X1.mp4", dur=1.0)
    sid = sa.post("/api/standalone/open", {"paths": [p]})[1]["added"][0]["id"]
    for bad, word in ((str(sa.tmp / "media" / "x"), "own folder"), (str(sa.tmp / "media" / "x" / "sub"), "own folder"), ("/Volumes/STUDIO-SYS-02/exports", "protected"), ("/System/Library", "system"),
                      (str(sa.tmp / "missing" / "deeper"), "parent")):
        st, d, _ = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": bad})
        assert st == 400 and word in d["error"], (bad, d)
    # a volume with camera-card folders at its root
    card = sa.tmp / "CARDVOL"
    (card / "DCIM").mkdir(parents=True)
    (card / ".2t5-card-id").write_text("2T5-TEST-CARD")           # B1: a lone DCIM folder on a roomy volume is no longer proof of a camera card; our own card id file (or PRIVATE/M4ROOT ...) is
    (card / "out").mkdir()
    from dit import guard
    monkeypatch.setattr(guard, "is_mount_root", lambda q: os.path.realpath(q) == os.path.realpath(str(card)))
    st, d, _ = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(card / "out")})
    assert st == 400 and "camera card" in d["error"]


def test_export_waits_when_power_saver_says_so(sa, monkeypatch):
    p = mp4(sa.tmp, "w/W1.mp4", dur=1.0)
    sid = sa.post("/api/standalone/open", {"paths": [p]})[1]["added"][0]["id"]
    out = sa.tmp / "exports3"
    out.mkdir()
    monkeypatch.setattr(power, "gate", lambda light=False, override=False: (False, "Waiting: battery 28%, floor 30%"))
    r = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(out)})[1]
    time.sleep(1.5)
    j = next(x for x in sa.get("/api/standalone/exports")[1]["jobs"] if x["id"] == r["job"]["id"])
    assert j["state"] == "waiting" and "battery 28%" in j["waiting"]
    assert sa.post("/api/standalone/exports/%s/stop" % j["id"], {})[0] == 200
    assert next(x for x in sa.get("/api/standalone/exports")[1]["jobs"] if x["id"] == j["id"])["state"] == "stopped"
    monkeypatch.setattr(power, "gate", lambda light=False, override=False: (True, None))


def test_peek_gives_a_picture_of_a_media_file_only_and_adds_nothing_to_the_playlist(sa):
    p = mp4(sa.tmp, "q/Q1.mp4", fps=25, dur=2.0)
    secret = sa.tmp / "media" / "q" / "notes.txt"
    secret.write_text("private")
    url = "/api/standalone/peek?path=%s&w=320" % urllib.parse.quote(p)
    assert sa.get(url, token=False)[0] == 401 and sa.ro(url)[0] == 403
    st, jpg, h = sa.get(url)
    assert st == 200 and h["Content-Type"] == "image/jpeg" and jpg[:2] == b"\xff\xd8"
    assert M.number_of(sa.get(url + "&f=17")[1]) == 17
    for bad in (str(secret), "/etc/passwd", str(sa.tmp / "nope.mp4"), ""):
        assert sa.get("/api/standalone/peek?path=%s" % urllib.parse.quote(bad))[0] in (400, 404), bad
    assert sa.get("/api/standalone/playlist")[1]["items"] == []                       # a thumbnail is not an open
    assert os.listdir(standalone.appdir("standalone", "peek"))


def test_a_running_offload_holds_the_export_queue(sa, monkeypatch):
    p = mp4(sa.tmp, "c/C1.mp4", dur=1.0)
    sid = sa.post("/api/standalone/open", {"paths": [p]})[1]["added"][0]["id"]
    out = sa.tmp / "exports4"
    out.mkdir()
    state = {"copying": True}
    monkeypatch.setattr(standalone, "COPYING", lambda: state["copying"])
    r = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(out)})[1]
    time.sleep(1.5)
    j = next(x for x in sa.get("/api/standalone/exports")[1]["jobs"] if x["id"] == r["job"]["id"])
    assert j["state"] == "waiting" and "card is copying" in j["waiting"]
    state["copying"] = False
    assert wait_job(sa, j["id"])["state"] == "done"


# ------------------------------------------------------------------------------------------------------------ settings, presets, Finder default
def test_settings_and_named_presets(sa):
    s = sa.get("/api/standalone/settings")[1]
    assert s["export_dir"].endswith("Movies/2T5 DIT+") and s["sibling_sound"] is True and s["theme"] == "system" and s["open_raw_by_default"] is False and "power_saver" in s
    s = sa.post("/api/standalone/settings", {"theme": "dark", "zebra": {"hi_pct": 90, "lo_pct": 3}, "overlays": ["tc", "fps"], "sibling_sound": False, "export_dir": str(sa.tmp / "mine")})[1]
    assert s["theme"] == "dark" and s["zebra"]["hi_pct"] == 90 and s["sibling_sound"] is False and s["export_dir"] == str(sa.tmp / "mine")
    for bad in ({"nonsense": 1}, {"theme": "pink"}, {"zebra": {"hi_pct": 20, "lo_pct": 3}}, {"default_preset": "nope"}, {"lut_library_dir": "/no/such/dir"}):
        assert sa.post("/api/standalone/settings", bad)[0] == 400, bad
    assert sa.post("/api/standalone/settings", {"power_saver": {"on": True, "floor_pct": 40}})[1]["power_saver"]["floor_pct"] == 40
    pr = sa.get("/api/standalone/presets")[1]
    assert {x["id"] for x in pr["builtin"]} >= {"edit", "avid", "dailies"} and pr["custom"] == [] and pr["last_used"] is None
    st, r, _ = sa.post("/api/standalone/presets", {"name": "Client H264", "preset": {"codec": "h264", "res": {"mode": "width", "value": 1280}, "audio": "camera"}})
    assert st == 200 and r["preset"]["id"] == "u-client-h264"
    assert sa.post("/api/standalone/presets", {"name": "client h264", "preset": {"codec": "h264"}})[0] in (200, 400)
    assert sa.post("/api/standalone/presets/last", {"id": "u-client-h264"})[0] == 200
    pr = sa.get("/api/standalone/presets")[1]
    assert [x["id"] for x in pr["custom"]] == ["u-client-h264"] and pr["last_used"] == "u-client-h264"
    assert sa.post("/api/standalone/presets/delete", {"id": "edit"})[0] == 400                      # built-ins stay
    assert sa.post("/api/standalone/presets/delete", {"id": "u-client-h264"})[0] == 200
    assert sa.get("/api/standalone/presets")[1]["custom"] == []
    assert sa.post("/api/standalone/settings", {"default_preset": "avid"})[1]["default_preset"] == "avid"
    assert not os.path.exists(os.path.join(config.DATA, "x"))


class FakeLS:
    def __init__(self, init):
        self.h = dict(init)
        self.calls = []

    def get(self, uti):
        return self.h.get(uti)

    def set(self, uti, b):
        self.calls.append((uti, b))
        self.h[uti] = b
        return 0


def test_finder_default_switch_is_off_by_default_sets_only_raw_types_and_restores(sa, tmp_path, monkeypatch):
    fake = FakeLS({"com.blackmagic-design.braw": "com.blackmagic.rawplayer", "com.red.r3d": None, "com.arri.ari": "com.arri.viewer"})
    monkeypatch.setattr(filetypes, "BACKEND", fake)
    s = sa.get("/api/standalone/finder-open")[1]
    assert s["enabled"] is False and s["player_installed"] is False and fake.calls == []
    st, d, _ = sa.post("/api/standalone/finder-open", {"enabled": True})
    assert st == 400 and "not installed" in d["error"] and fake.calls == []                          # never silently, never without the Player
    app = tmp_path / "2T5 DIT+ Player.app" / "Contents"
    app.mkdir(parents=True)
    plistlib.dump({"CFBundleIdentifier": "com.2t5.dit-plus-player"}, open(app / "Info.plist", "wb"))
    monkeypatch.setenv("DIT_PLAYER_APP", str(tmp_path / "2T5 DIT+ Player.app"))
    s = sa.post("/api/standalone/finder-open", {"enabled": True})[1]
    assert s["enabled"] is True and {u for u, _b in fake.calls} == {t["uti"] for t in filetypes.TYPES}
    assert not any(u in ("org.smpte.mxf", "com.apple.quicktime-movie", "public.mpeg-4") for u, _b in fake.calls)       # video types are never touched
    prev = {r["uti"]: r["previous"] for r in s["types"]}
    assert prev["com.blackmagic-design.braw"] == "com.blackmagic.rawplayer" and prev["com.red.r3d"] is None
    s = sa.post("/api/standalone/finder-open", {"enabled": False})[1]
    assert s["enabled"] is False
    assert fake.h["com.blackmagic-design.braw"] == "com.blackmagic.rawplayer" and fake.h["com.arri.ari"] == "com.arri.viewer"      # the earlier handlers are back
    assert fake.h["com.red.r3d"] == "com.2t5.dit-plus-player" and "no earlier app" in (s["note"] or "")                               # nothing known to go back to: said plainly
    assert sa.get("/api/standalone/settings")[1]["open_raw_by_default"] is False


# ------------------------------------------------------------------------------------------------------------ Info.plist
def test_player_info_plist_declares_the_raw_types_as_viewer_and_imported():
    p = os.path.join(REPO, "packaging", "finder-open", "Info.plist.template")
    pl = plistlib.loads(open(p, "rb").read())
    assert pl["CFBundleIdentifier"] == "com.2t5.dit-plus-player" and pl["CFBundleName"] == "2T5 DIT+ Player" and pl["CFBundleExecutable"] == "2T5DITPlayer"
    assert pl.get("UTExportedTypeDeclarations") is None                                   # vendor types are imported, never exported
    imp = {d["UTTypeIdentifier"]: d for d in pl["UTImportedTypeDeclarations"]}
    assert set(imp) == {"com.blackmagic-design.braw", "com.red.r3d", "com.arri.ari", "com.arri.arx"}
    assert {k: imp[k]["UTTypeTagSpecification"]["public.filename-extension"] for k in imp} == {"com.blackmagic-design.braw": ["braw"], "com.red.r3d": ["r3d"], "com.arri.ari": ["ari"], "com.arri.arx": ["arx"]}
    assert [t["uti"] for t in filetypes.TYPES] == list(imp) or set(t["uti"] for t in filetypes.TYPES) == set(imp)
    docs = pl["CFBundleDocumentTypes"]
    assert all(d["CFBundleTypeRole"] == "Viewer" for d in docs)
    by = {u: d for d in docs for u in d["LSItemContentTypes"]}
    for u in imp:
        assert by[u]["LSHandlerRank"] == "Default"
    for u in ("com.apple.quicktime-movie", "public.mpeg-4", "org.smpte.mxf"):
        assert by[u]["LSHandlerRank"] == "Alternate"                                      # Open With only, never the default
    assert pl["LSApplicationCategoryType"] and pl["LSMinimumSystemVersion"] and pl["CFBundleDocumentTypes"]
    assert "LSUIElement" not in pl or pl["LSUIElement"] is False
