"""The DIT+ distribution carries "2T5 SYNC+.app" next to "2T5 DIT+ Player.app": the bundle script embeds and signs both (inside-out), the installer places them side by side in the user's
Applications folder (old copies moved aside, never deleted; uninstall moves them to removed/). Scratch HOME, fake apps, no launchctl, no lsregister, nothing launched."""
import os
import pytest
from dit import installer
from test_installer_modules import _fake_bundle, Runner

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _fake_app(path, marker):
    os.makedirs(os.path.join(path, "Contents", "MacOS"), exist_ok=True)
    open(os.path.join(path, "Contents", "MacOS", "x"), "w").write(marker)


def _bundle(root, marker="v1"):
    app = _fake_bundle(str(root))
    for n in installer.COMPANIONS:
        _fake_app(os.path.join(app, "Contents", "Resources", n), marker + n)
    return app


def test_install_places_both_apps_side_by_side_and_moves_older_copies_aside(tmp_path):
    home = str(tmp_path / "h")
    app = _bundle(tmp_path / "dl", "v1")
    res = installer.install(app, consent=True, home=home, label="test.dit.sb", port=2598, runner=Runner())
    dest = os.path.join(home, "Applications")
    assert sorted(os.listdir(dest)) == ["2T5 DIT+ Player.app", "2T5 SYNC+.app"] and res["apps_error"] is None and len(res["apps"]) == 2
    assert open(os.path.join(dest, "2T5 SYNC+.app", "Contents", "MacOS", "x")).read() == "v12T5 SYNC+.app"
    app2 = _bundle(tmp_path / "again", "v2")
    installer.install(app2, consent=True, home=home, label="test.dit.sb", port=2598, runner=Runner())
    assert open(os.path.join(dest, "2T5 SYNC+.app", "Contents", "MacOS", "x")).read() == "v22T5 SYNC+.app"
    p = installer.paths(home, "test.dit.sb")
    aside = [n for n in os.listdir(p["removed"]) if n.startswith("2T5 SYNC+.app.")]
    assert len(aside) == 1 and open(os.path.join(p["removed"], aside[0], "Contents", "MacOS", "x")).read() == "v12T5 SYNC+.app"
    u = installer.uninstall(home=home, label="test.dit.sb", runner=Runner())
    assert len(u["apps_moved"]) == 2 and not os.path.exists(os.path.join(dest, "2T5 SYNC+.app"))        # moved, not deleted
    assert all(os.path.isdir(m) for m in u["apps_moved"])


def test_a_bundle_without_companions_installs_as_before(tmp_path):
    home = str(tmp_path / "h")
    res = installer.install(_fake_bundle(str(tmp_path / "dl")), consent=True, home=home, label="test.dit.sb2", port=2597, runner=Runner())
    assert res["apps"] == [] and res["apps_error"] is None and not os.path.exists(os.path.join(home, "Applications"))


def test_bundle_script_embeds_and_signs_both_inside_out():
    s = open(os.path.join(ROOT, "scripts", "build-bundle.sh")).read()
    assert "build-player.sh build-sync.sh" in s and '"2T5 SYNC+.app"' in s and '"2T5 DIT+ Player.app"' in s
    i_comp = s.index("companion apps")
    i_sign_c = s.index('codesign --force --timestamp=none -s - "$APP/Contents/Resources/$A"')
    i_sign_app = s.index('codesign --force --timestamp=none -s - "$APP" >/dev/null')
    assert i_comp < i_sign_c < i_sign_app                                      # built before the leak scan and signing; the companions are signed before the outer app
    assert s.index('say "leak scan"') > i_comp
