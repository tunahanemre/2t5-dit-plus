"""Release-review security fixes (fix/rr-security): fs browse on the tailnet, off-limits volumes in fsbrowse, ffprobe route on the tailnet, cross-site filmstrip build.
Real loopback + tailnet-class listeners on private data; no drive, no live server."""
import json, os, urllib.request, urllib.error
import pytest
from dit import config, filmstrip, fsbrowse, guard
import server


def req(port, method, path, headers=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(r, timeout=10) as x:
            return x.status, x.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


@pytest.fixture
def srv(w):
    server.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    a = server.serve("127.0.0.1", 0, server.Handler)
    b = server.serve("127.0.0.1", 0, server.RO)
    yield a.server_address[1], b.server_address[1]
    a.shutdown(); b.shutdown()


def test_fs_browse_is_refused_on_the_tailnet_listener(w, srv, tmp_path, monkeypatch):
    pa, pb = srv
    monkeypatch.setenv("DIT_FS_HOME", str(tmp_path))
    (tmp_path / "ClientX").mkdir()
    code, body = req(pa, "GET", "/api/fs/browse?path=" + str(tmp_path))
    assert code == 200 and b"ClientX" in body
    for q in ("", "?path=" + str(tmp_path), "?path=/Volumes"):
        code, body = req(pb, "GET", "/api/fs/browse" + q)
        assert code == 403 and b"ClientX" not in body


def test_fsbrowse_off_limits_volume_is_never_listed_stat_ed_or_browsed(tmp_path, monkeypatch):
    vd = tmp_path / "Volumes"
    for n in ("Offdrive", "OKdrive"):
        (vd / n / "Secret Folder").mkdir(parents=True)
    monkeypatch.setenv("DIT_FS_VOLUMES_DIR", str(vd)); monkeypatch.setenv("DIT_FS_HOME", str(tmp_path))
    monkeypatch.setattr(config, "OFF_LIMITS_VOLUMES", ("offdrive",))        # named ONLY here, not in the excluded / system lists
    monkeypatch.setattr(config, "EXCLUDED_VOLUMES", (), raising=False)
    touched = []
    monkeypatch.setattr(guard, "ismount", lambda p: touched.append(os.path.basename(p)) or True)
    names = [v["name"] for v in fsbrowse.volumes()]
    assert names == ["OKdrive"] and "Offdrive" not in touched              # not even checked
    assert "Offdrive" not in json.dumps(fsbrowse.browse(str(vd)))
    for p in (str(vd / "Offdrive"), str(vd / "Offdrive" / "Secret Folder")):
        with pytest.raises(fsbrowse.Protected):
            fsbrowse.browse(p)
    assert fsbrowse.browse(str(vd / "OKdrive"))["dirs"][0]["name"] == "Secret Folder"


def test_index_file_probe_is_gated_on_the_tailnet(w, srv, monkeypatch):
    pa, pb = srv
    calls = []
    monkeypatch.setattr(server.IDX, "file_detail", lambda k, p, archive=None, probe=False: calls.append(probe) or {"ok": True, "probe": probe})
    code, _ = req(pb, "GET", "/api/index/file?drive=d&path=a.mov&probe=1")
    assert code == 403 and calls == []                                    # tailnet_media is off: no ffprobe
    code, body = req(pb, "GET", "/api/index/file?drive=d&path=a.mov")     # the plain facts stay available
    assert code == 200 and calls == [False]
    code, body = req(pa, "GET", "/api/index/file?drive=d&path=a.mov&probe=1")
    assert code == 200 and calls == [False, True]


def test_filmstrip_get_does_not_start_a_build_from_a_cross_site_request(w, srv, monkeypatch):
    pa, pb = srv
    started = []
    monkeypatch.setattr(filmstrip, "status", lambda cid, n=24: started.append(cid) or {"state": "building", "why": None, "frames": []})
    for site in ("cross-site", "same-site"):
        code, _ = req(pa, "GET", "/api/clip/3~A001C001.mov/filmstrip", {"Sec-Fetch-Site": site})
        assert code == 403
    assert started == []
    for hdr in ({"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}, {}):          # the window, a typed address, a script / door without the header
        code, _ = req(pa, "GET", "/api/clip/3~A001C001.mov/filmstrip", hdr)
        assert code == 200
    assert len(started) == 3
