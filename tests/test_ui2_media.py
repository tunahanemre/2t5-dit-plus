"""UI round 2, backend: filmstrip frames, NLE app icons, folder browse and the native chooser (mocked)."""
import json, os, plistlib, subprocess, types
import pytest
from helpers_lite import lite
from pfix import pj
import pmedia as M
from dit import config, filmstrip, fsbrowse, guard, nleicons, power, proxy, db
import server


class H:
    """A stand-in for the request handler: only what the routes call."""
    read_only = False
    headers = {}

    def __init__(self):
        self.sent = None

    def _validated(self, p, st, ct, cookie=False):
        self.sent = (p, ct)
        return 200, open(p, "rb").read(), ct


_LOCAL = H()


# ---------------------------------------------------------------------------------------------------------------- filmstrip
def cid(jid, rel):
    return proxy.clip_id(jid, rel)


def test_filmstrip_builds_once_in_the_background_and_every_slot_shows_the_right_part_of_the_clip(pj):
    jid = pj.add("CARD1", {"CLIP/A001.mp4": dict(fps=25, dur=3.0, tc="10:00:00:00")})          # frame k shows the number k
    c = cid(jid, "CLIP/A001.mp4")
    first = filmstrip.status(c, 12)
    assert first["state"] in ("building", "ready") and (first["state"] == "ready" or first["frames"] == [])
    assert filmstrip.wait_idle(120)
    st = filmstrip.status(c, 12)
    assert st["state"] == "ready" and [f["i"] for f in st["frames"]] == list(range(12))
    assert all(st["frames"][i]["t"] < st["frames"][i + 1]["t"] for i in range(11)) and 0 < st["frames"][0]["t"] < 3.0 / 12
    h = H()
    nums = []
    for f in st["frames"]:
        assert f["url"].startswith("/api/clip/%s/filmstrip/" % c) and f["url"].endswith(".jpg")
        idx = int(f["url"].rsplit("/", 1)[1][:-4])
        code, body, ct = server._filmstrip_frame(c, str(idx), {}, {}, h)
        assert code == 200 and ct == "image/jpeg"
        nums.append(M.number_of(body))
    assert nums == sorted(nums) and nums[0] < 10 and nums[-1] > 60                          # the strip runs from the start to the end of the take
    # a different slot count is answered from the same cached set: nothing is cut again
    made = os.path.getmtime(os.path.join(filmstrip.cache_dir(jid, "CLIP/A001.mp4"), "meta.json"))
    st2 = filmstrip.status(c, 40)
    assert st2["state"] == "ready" and len(st2["frames"]) == 40 and os.path.getmtime(os.path.join(filmstrip.cache_dir(jid, "CLIP/A001.mp4"), "meta.json")) == made
    assert server._filmstrip_frame(c, "9999", {}, {}, h)[0] == 404


def test_filmstrip_is_off_in_power_saver_and_builds_nothing(pj, monkeypatch):
    jid = pj.add("CARD1", {"CLIP/A001.mp4": dict(fps=25, dur=2.0)})
    c = cid(jid, "CLIP/A001.mp4")
    power.set_settings(on=True)
    st = filmstrip.status(c, 10)
    assert st["state"] == "off" and st["why"] == "power_saver" and st["frames"] == []
    assert filmstrip.wait_idle(5) and not os.path.isdir(filmstrip.cache_dir(jid, "CLIP/A001.mp4"))      # nothing was cut
    power.set_settings(on=False)
    assert filmstrip.status(c, 10)["state"] in ("building", "ready")
    assert filmstrip.wait_idle(120)


def test_filmstrip_never_reads_a_source_card_and_says_so_when_no_copy_is_connected(pj):
    jid = pj.add("CARD1", {"CLIP/A001.mp4": dict(fps=25, dur=2.0)})
    db.run("UPDATE job_dest SET root=? WHERE job_id=?", (os.path.join(pj.root, "nowhere"), jid))       # the verified copies are gone; the job's source_path is still a card path
    db.run("UPDATE job SET source_path=? WHERE id=?", (os.path.join(pj.root, "CARD1"), jid))
    st = filmstrip.status(cid(jid, "CLIP/A001.mp4"), 10)
    assert st["state"] == "ready" and st.get("offline") is True and st["why"] == "offline" and all("off=1" in f["url"] for f in st["frames"])      # Media Offline (relink): the offline picture is shown, never the card
    assert filmstrip.wait_idle(5) and not os.path.isdir(filmstrip.cache_dir(jid, "CLIP/A001.mp4"))                                              # nothing was cut from the source card


def test_filmstrip_uses_the_player_proxy_when_there_is_one(pj):
    jid = pj.add("CARD1", {"CLIP/A001.mov": dict(fps=25, dur=2.0, vcodec="prores", audio="pcm")})
    c = cid(jid, "CLIP/A001.mov")
    seen = []
    from dit import player
    real = player.frame
    monkey = pytest.MonkeyPatch()
    monkey.setattr(player, "frame", lambda *a, **k: (seen.append(proxy.proxy_file(jid, "CLIP/A001.mov")), real(*a, **k))[1])
    try:
        droot = db.one("SELECT root FROM job_dest WHERE job_id=? AND state='complete' ORDER BY role", (jid,))["root"]
        pf = os.path.join(droot, "_DIT-PROXIES", "A001.mp4")
        M.make_numbered(pf, fps=25, dur=2.0)
        rel = os.path.relpath(pf, droot)
        proxy.set_state(jid, "CLIP/A001.mov", state="ready", rel=rel, role="A", fps=25, w=640, h=360)
        assert filmstrip.status(c, 6)["state"] in ("building", "ready")
        assert filmstrip.wait_idle(120)
        assert seen and all(p == pf for p in seen)                                                    # every frame was cut from the proxy
        assert filmstrip.status(c, 6)["state"] == "ready"
    finally:
        monkey.undo()


def test_filmstrip_bad_input(pj):
    jid = pj.add("CARD1", {"CLIP/A001.mp4": dict(fps=25, dur=2.0)})
    with pytest.raises(ValueError):
        filmstrip.status(cid(jid, "CLIP/A001.mp4"), "many")
    with pytest.raises(KeyError):
        filmstrip.status(cid(jid, "CLIP/NOPE.mp4"), 10)
    assert server._filmstrip(cid(jid, "CLIP/NOPE.mp4"), {}, {}, H())[0] == 404


# ---------------------------------------------------------------------------------------------------------------- NLE icons
def fake_app(root, rel, icon="AppIcon", plist_icon=True):
    app = os.path.join(root, rel)
    res = os.path.join(app, "Contents", "Resources")
    os.makedirs(res)
    png = os.path.join(root, icon + ".png")
    subprocess.run([M.ff(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=128x128:d=0.04", "-frames:v", "1", png], check=True, capture_output=True)
    subprocess.run(["/usr/bin/sips", "-s", "format", "icns", png, "--out", os.path.join(res, icon + ".icns")], check=True, capture_output=True)
    with open(os.path.join(app, "Contents", "Info.plist"), "wb") as f:
        plistlib.dump({"CFBundleName": "x", **({"CFBundleIconFile": icon} if plist_icon else {})}, f)
    return app


@pytest.mark.skipif(not os.access("/usr/bin/sips", os.X_OK), reason="needs macOS sips")
def test_nle_icons_come_from_the_installed_bundles_and_a_missing_app_is_null(lite, monkeypatch):
    root = os.path.join(lite.root, "Applications")
    os.makedirs(root)
    fake_app(root, "DaVinci Resolve/DaVinci Resolve.app", "resolve")
    fake_app(root, "Adobe Premiere Pro 2026/Adobe Premiere Pro 2026.app", "PPro", plist_icon=False)       # no icon named in the plist: the first .icns is taken
    fake_app(root, "Adobe Premiere Pro 2025/Adobe Premiere Pro 2025.app", "old")
    monkeypatch.setenv("DIT_NLE_APP_DIRS", root)
    nleicons.reset()
    assert nleicons.find_app("premiere").endswith("2026.app")                                              # the newest version
    got = server._nle_icons({}, {}, _LOCAL)
    assert set(got) == {"resolve", "premiere", "avid", "fcp"}
    assert got["resolve"] == "/api/nle/icons/resolve.png" and got["premiere"] == "/api/nle/icons/premiere.png" and got["avid"] is None and got["fcp"] is None
    h = H()
    code, body, ct = server._nle_icon_file("resolve", {}, {}, h)
    assert code == 200 and ct == "image/png" and body[:8] == b"\x89PNG\r\n\x1a\n"
    assert server._nle_icon_file("avid", {}, {}, h)[0] == 404
    assert h.sent[0].startswith(config.path("nle-icons"))                                                   # cached under the app data, nothing written into the bundle
    assert not [f for r, _, fs in os.walk(os.path.join(root, "DaVinci Resolve")) for f in fs if f.endswith(".png")]


def test_nle_icons_with_no_app_installed_are_all_null(lite, monkeypatch):
    monkeypatch.setenv("DIT_NLE_APP_DIRS", os.path.join(lite.root, "empty"))
    nleicons.reset()
    assert server._nle_icons({}, {}, _LOCAL) == {"resolve": None, "premiere": None, "avid": None, "fcp": None}


def test_nle_icon_reading_never_launches_anything():
    src = open(nleicons.__file__).read()
    assert "Popen" not in src and "open -a" not in src and "launchctl" not in src and "NSWorkspace" not in src
    assert [c for c in nleicons.SIPS.split() if c] == ["/usr/bin/sips"]


# ---------------------------------------------------------------------------------------------------------------- folder browse + chooser
@pytest.fixture
def fs(lite, monkeypatch):
    vols = os.path.join(lite.root, "Volumes")
    home = os.path.join(lite.root, "home")
    for d in ("SHOOT-DRIVE", "STUDIO-SYS-04", "STUDIO-SYS-02", "A001", "NotMounted", ".hidden-vol"):
        os.makedirs(os.path.join(vols, d, "Projects", "Deep"))
    os.makedirs(os.path.join(home, "Documents", "Exports"))
    os.makedirs(os.path.join(home, ".ssh"))
    open(os.path.join(home, "secret.txt"), "w").write("x")
    os.symlink(home, os.path.join(vols, "Macintosh HD"))
    monkeypatch.setenv("DIT_FS_VOLUMES_DIR", vols)
    monkeypatch.setenv("DIT_FS_HOME", home)
    real = guard.ismount
    monkeypatch.setattr(guard, "ismount", lambda p: os.path.basename(p) != "NotMounted" and os.path.dirname(p) == vols or real(p))
    lite.vols, lite.home = vols, home
    return lite


def test_browse_lists_folders_only_and_the_mounted_ordinary_volumes_only(fs):
    r = server._fs_browse({}, {}, _LOCAL)                                       # no path = Home
    assert r["path"] == os.path.realpath(fs.home) and r["parent"] == os.path.dirname(os.path.realpath(fs.home))
    assert [d["name"] for d in r["dirs"]] == ["Documents"]                    # no files, no dot folders
    assert [v["name"] for v in r["volumes"]] == ["Home", "STUDIO-SYS-04", "SHOOT-DRIVE"]       # system volumes like STUDIO-SYS-04 show like any other drive; the drive copy (STUDIO-SYS-02), excluded (A001), unmounted, hidden and the boot-disk link are not offered
    d = server._fs_browse({"path": os.path.join(fs.home, "Documents")}, {}, _LOCAL)
    assert [x["name"] for x in d["dirs"]] == ["Exports"] and d["dirs"][0]["path"].endswith("Documents/Exports") and d["parent"] == os.path.realpath(fs.home)
    v = server._fs_browse({"path": fs.vols}, {}, _LOCAL)                          # the Volumes folder itself lists only the allowed volumes
    assert [x["name"] for x in v["dirs"]] == ["STUDIO-SYS-04", "SHOOT-DRIVE"]
    sub = server._fs_browse({"path": os.path.join(fs.vols, "SHOOT-DRIVE", "Projects")}, {}, _LOCAL)
    assert [x["name"] for x in sub["dirs"]] == ["Deep"]


def test_a_protected_drive_cannot_be_browsed_even_by_typing_its_path(fs):
    for name in ("STUDIO-SYS-02", "A001"):                                                    # the drive copy and the off-limits drive stay refused, even by typing the path
        for sub in ("", "Projects", "Projects/Deep"):
            code, body = server._fs_browse({"path": os.path.join(fs.vols, name, sub)}, {}, _LOCAL)
            assert code == 403 and "protected" in body["error"] and "Deep" not in json.dumps(body)
    ws4 = server._fs_browse({"path": os.path.join(fs.vols, "STUDIO-SYS-04", "Projects")}, {}, _LOCAL)      # a system volume like STUDIO-SYS-04 browses like any other drive (his decision 2026-11-22)
    assert isinstance(ws4, dict) and [x["name"] for x in ws4["dirs"]] == ["Deep"]
    assert server._fs_browse({"path": os.path.join(fs.home, "nope")}, {}, _LOCAL)[0] == 404
    with pytest.raises(ValueError):
        fsbrowse.browse("bad\0path")
    r = server._fs_browse({"path": os.path.join(fs.vols, "SHOOT-DRIVE", "Projects", "..", "..", "STUDIO-SYS-02")}, {}, _LOCAL)       # .. tricks are resolved first, then refused
    assert r[0] == 403


def test_browse_is_read_only(fs):
    before = sorted(os.path.join(r, n) for r, ds, fs_ in os.walk(fs.root) for n in ds + fs_)
    server._fs_browse({}, {}, _LOCAL); server._fs_browse({"path": fs.vols}, {}, _LOCAL)
    assert sorted(os.path.join(r, n) for r, ds, fs_ in os.walk(fs.root) for n in ds + fs_) == before


def test_the_native_chooser_is_a_mock_under_no_gui_open_and_unavailable_in_a_plain_browser(monkeypatch):
    monkeypatch.setenv("DIT_NO_GUI_OPEN", "1")
    monkeypatch.delenv("DIT_FS_CHOOSE_MOCK", raising=False)
    r = server._fs_choose({}, {"start": "/Users/x"}, None)
    assert r[0] == 200 and r[1]["path"].endswith("dit-chosen-folder") and r[1]["mock"] is True
    monkeypatch.setenv("DIT_FS_CHOOSE_MOCK", "/tmp/picked")
    assert server._fs_choose({}, {}, _LOCAL)[1] == {"path": "/tmp/picked", "mock": True}
    monkeypatch.setenv("DIT_FS_CHOOSE_MOCK", "cancel")
    assert server._fs_choose({}, {}, _LOCAL)[1] == {"cancelled": True, "mock": True}
    monkeypatch.delenv("DIT_NO_GUI_OPEN")
    code, body = server._fs_choose({}, {}, _LOCAL)                                # a plain browser reaches the server: no dialog from here, the page opens its own folder list
    assert code == 501 and body["unavailable"] is True
    assert server._page_path("/api/fs/choose")
