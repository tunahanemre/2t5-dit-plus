"""Blackmagic RAW runtime: the unmodified framework shipped inside the app (Contents/Frameworks), the optional 'Use a newer Blackmagic RAW from...' choice (off by default),
the installer handing the app's copy to the service, and one real decode when this Mac has Blackmagic's SDK and its sample clip."""
import json, os, plistlib, shutil, subprocess, sys
import pytest
from dit import decoders, db, installer


def _fw(root, version):
    d = os.path.join(root, "BlackmagicRawAPI.framework", "Resources")
    os.makedirs(d)
    plistlib.dump({"CFBundleShortVersionString": version}, open(os.path.join(d, "Info.plist"), "wb"))
    return root


def test_the_bundled_copy_is_listed_first_with_its_version_and_is_the_default(tmp_path, monkeypatch):
    bundled = _fw(str(tmp_path / "App" / "Contents" / "Frameworks"), "4.3")
    monkeypatch.setenv("DIT_BRAW_LIB", bundled)
    monkeypatch.setattr(decoders, "_BRAW_NAMES", [("player", "Blackmagic RAW Player", _fw(str(tmp_path / "pl"), "4.6"))])
    monkeypatch.setattr(decoders, "braw_helper_major", lambda: 4)
    monkeypatch.setattr(decoders, "LIB_CANDIDATES", [str(tmp_path / "pl")])
    rts = decoders.braw_runtimes()
    assert [(r["id"], r["version"], r["compatible"]) for r in rts] == [("bundled", "4.3", True), ("player", "4.6", True)]
    assert decoders.braw_override() is None and decoders.braw_lib() == bundled        # off by default: the copy inside the app is used


def test_the_owners_choice_wins_only_while_it_is_a_detected_copy(tmp_path, monkeypatch):
    bundled = _fw(str(tmp_path / "A"), "4.3"); player = _fw(str(tmp_path / "P"), "4.6")
    monkeypatch.setattr(decoders, "braw_helper_major", lambda: 4)
    monkeypatch.setenv("DIT_BRAW_LIB", bundled)
    monkeypatch.setattr(decoders, "_BRAW_NAMES", [("player", "Blackmagic RAW Player", player)])
    monkeypatch.setattr(decoders, "LIB_CANDIDATES", [player])
    monkeypatch.setattr(db, "get_setting", lambda k, d=None: player if k == "braw_runtime_dir" else d)
    assert decoders.braw_lib() == player
    monkeypatch.setattr(db, "get_setting", lambda k, d=None: "/somewhere/else" if k == "braw_runtime_dir" else d)       # not one of the detected copies: ignored
    assert decoders.braw_override() is None and decoders.braw_lib() == bundled
    monkeypatch.setattr(db, "get_setting", lambda k, d=None: "" if k == "braw_runtime_dir" else d)
    assert decoders.braw_lib() == bundled


def test_a_framework_of_another_major_version_is_never_used(tmp_path, monkeypatch):
    """A 6.x framework crashes a helper built against the 4.x SDK (measured: exit 139): it is listed, marked unusable, refused as a choice and never picked."""
    bundled = _fw(str(tmp_path / "A"), "4.3"); newer = _fw(str(tmp_path / "N"), "6.0")
    monkeypatch.setenv("DIT_BRAW_LIB", bundled)
    monkeypatch.setattr(decoders, "braw_helper_major", lambda: 4)
    monkeypatch.setattr(decoders, "_BRAW_NAMES", [("player", "Blackmagic RAW Player", newer)])
    monkeypatch.setattr(decoders, "LIB_CANDIDATES", [newer])
    rts = {r["id"]: r for r in decoders.braw_runtimes()}
    assert rts["player"]["compatible"] is False and "newer" in rts["player"]["why"]
    monkeypatch.setattr(db, "get_setting", lambda k, d=None: newer if k == "braw_runtime_dir" else d)
    assert decoders.braw_override() is None and decoders.braw_lib() == bundled
    monkeypatch.delenv("DIT_BRAW_LIB")
    assert decoders.braw_lib() is None                                                   # no compatible copy at all: no BRAW, not a crash


def test_the_installer_hands_the_apps_framework_to_the_service(tmp_path):
    from test_installer_modules import _fake_bundle, Runner
    app = _fake_bundle(str(tmp_path / "dl")); home = str(tmp_path / "h")
    _fw(os.path.join(app, "Contents", "Frameworks"), "4.3")
    res = installer.install(app, consent=True, home=home, label="test.dit.braw", port=2598, runner=Runner())
    env = plistlib.load(open(res["plist"], "rb"))["EnvironmentVariables"]
    assert env["DIT_BRAW_LIB"] == os.path.join(app, "Contents", "Frameworks")
    app2 = _fake_bundle(str(tmp_path / "dl2")); home2 = str(tmp_path / "h2")                 # an app without a framework sets nothing
    res2 = installer.install(app2, consent=True, home=home2, label="test.dit.braw2", port=2597, runner=Runner())
    assert "DIT_BRAW_LIB" not in plistlib.load(open(res2["plist"], "rb"))["EnvironmentVariables"]


def test_the_build_ships_the_framework_unmodified_and_never_signs_inside_it():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sh = open(os.path.join(root, "scripts", "build-bundle.sh")).read()
    assert 'ditto "$BRAW_FW" "$APP/Contents/Frameworks/BlackmagicRawAPI.framework"' in sh
    assert 'grep -v "/Contents/Frameworks/BlackmagicRawAPI.framework/"' in sh and "TeamIdentifier=9ZGFBWLSYP" in sh      # the ad hoc signing loop skips it; the build checks Blackmagic's signature is still there
    assert "Blackmagic-RAW-SDK-License.rtf" in sh and "Blackmagic-RAW-Third-Party-Licenses.rtf" in sh
    assert "--deep" not in sh.split("codesign (ad hoc)", 1)[1].split("signature ok", 1)[0].replace("--verify --deep --strict", "")      # no signing with --deep (it would re-sign the framework)
    for hdr in ("BlackmagicRawAPI.h", "BlackmagicRawAPIDispatch.cpp"):                        # no SDK header or dispatch file in the repository tree
        assert not os.path.exists(os.path.join(root, "tools", hdr)) and not os.path.exists(os.path.join(root, hdr))


def test_with_helpers_built_for_sdk_6_the_6x_copies_are_choosable_and_a_4x_copy_is_not(tmp_path, monkeypatch):
    bundled = _fw(str(tmp_path / "A"), "6.0"); player = _fw(str(tmp_path / "P"), "6.1"); old = _fw(str(tmp_path / "O"), "4.3")
    monkeypatch.setenv("DIT_BRAW_LIB", bundled)
    monkeypatch.setattr(decoders, "braw_helper_major", lambda: 6)
    monkeypatch.setattr(decoders, "_BRAW_NAMES", [("player", "Blackmagic RAW Player", player), ("sdk", "Blackmagic RAW SDK", old)])
    monkeypatch.setattr(decoders, "LIB_CANDIDATES", [player, old])
    rts = {r["id"]: r["compatible"] for r in decoders.braw_runtimes()}
    assert rts == {"bundled": True, "player": True, "sdk": False}
    monkeypatch.setattr(db, "get_setting", lambda k, d=None: player if k == "braw_runtime_dir" else d)
    assert decoders.braw_lib() == player


@pytest.mark.skipif(not (os.environ.get("DIT_BRAW_SDK_TEST") and shutil.which("clang++")), reason="set DIT_BRAW_SDK_TEST to a Blackmagic RAW SDK 6 folder (Mac/Include, Mac/Libraries, Media/sample.braw)")
def test_the_helpers_built_for_sdk_6_read_and_decode_a_real_clip_with_the_6_framework(tmp_path):
    sdk = os.environ["DIT_BRAW_SDK_TEST"]
    inc, lib, clip = sdk + "/Mac/Include", sdk + "/Mac/Libraries", sdk + "/Media/sample.braw"
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert decoders._fw_version(lib) and decoders._major(decoders._fw_version(lib)) >= 6
    exe = str(tmp_path / "braw2raw"); frm = str(tmp_path / "dit-braw-frame")
    flags = ["clang++", "-std=c++17", "-O2", "-DDIT_BRAW6", "-I" + inc]
    assert subprocess.run(flags + [root + "/tools/braw2raw.cpp", inc + "/BlackmagicRawAPIDispatch.cpp", "-framework", "CoreFoundation", "-o", exe], capture_output=True).returncode == 0
    assert subprocess.run(flags + [root + "/tools/dit-braw-frame.cpp", inc + "/BlackmagicRawAPIDispatch.cpp", "-framework", "CoreFoundation", "-framework", "CoreServices", "-framework", "ImageIO", "-framework", "CoreGraphics", "-o", frm], capture_output=True).returncode == 0
    info = json.loads(subprocess.run([exe, "info", clip, lib], capture_output=True, timeout=60).stdout)
    assert info["width"] > 0 and info["frames"] >= 1, info
    assert len(subprocess.run([exe, "frames", clip, "0", "1", "eighth", lib], capture_output=True, timeout=120).stdout) > 1000
    assert len(subprocess.run([frm, lib, clip, "frames", "0"], capture_output=True, timeout=120).stdout) > 1000


SDK = "/Applications/Blackmagic RAW/Blackmagic RAW SDK"
SAMPLE = SDK + "/Media/sample.braw"


@pytest.mark.skipif(not (os.path.isfile(SAMPLE) and os.path.isfile(SDK + "/Mac/Include/BlackmagicRawAPIDispatch.cpp") and shutil.which("clang++")),
                    reason="needs Blackmagic's SDK, its sample clip and clang++ on this Mac")
def test_a_real_braw_clip_is_read_and_one_frame_is_decoded(tmp_path, monkeypatch):
    monkeypatch.setenv("DIT_BRAW_LIB", SDK + "/Mac/Libraries")
    monkeypatch.delenv("DIT_BRAW2RAW", raising=False)
    info = decoders.braw_info(SAMPLE)
    assert info and info["width"] > 0 and info["height"] > 0 and info["frames"] >= 1, info
    cmd = decoders.braw_pipe_cmd(SAMPLE, 0, 1, "eighth")
    r = subprocess.run(cmd, capture_output=True, timeout=120)
    assert r.returncode == 0 and len(r.stdout) > 1000, (r.returncode, r.stderr[:200])
