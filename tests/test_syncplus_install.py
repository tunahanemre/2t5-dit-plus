"""The installer step that places "2T5 SYNC+.app" next to the Player app: no Dock restart, nothing launched, no Dock tile, old copy moved aside. A scratch HOME; a fake .app folder."""
import os, re, subprocess
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "launcher", "install-sync-plus.sh")


def fake_app(path, marker="v1"):
    os.makedirs(os.path.join(path, "Contents", "MacOS"), exist_ok=True)
    open(os.path.join(path, "Contents", "MacOS", "2T5SyncPlus"), "w").write(marker)
    open(os.path.join(path, "Contents", "Info.plist"), "w").write("<plist/>")


def run(home, built, player=None, **env):
    e = {"PATH": "/usr/bin:/bin", "HOME": home, "DIT_SYNC_APP": built, "DIT_NO_LSREGISTER": "1", **env}
    if player:
        e["DIT_PLAYER_APP"] = player
    return subprocess.run(["/bin/bash", SCRIPT], env=e, capture_output=True, text=True, timeout=60)


def test_placed_next_to_the_player_old_copy_moved_aside_and_nothing_launched(tmp_path):
    home = str(tmp_path / "home")
    apps = tmp_path / "Apps"
    player = str(apps / "2T5 DIT+ Player.app")
    fake_app(player)
    built = str(tmp_path / "build" / "2T5 SYNC+.app")
    fake_app(built, "v1")
    r = run(home, built, player)
    assert r.returncode == 0, r.stderr
    dst = str(apps / "2T5 SYNC+.app")
    assert open(os.path.join(dst, "Contents", "MacOS", "2T5SyncPlus")).read() == "v1" and "not launched, no Dock change" in r.stdout
    assert not os.path.exists(os.path.join(home, "Applications", "2T5 SYNC+.app"))
    # idempotent: a second run with the same build changes nothing
    assert "already current" in run(home, built, player).stdout
    # a new build replaces it IN PLACE; the previous copy is moved aside (never deleted)
    fake_app(built, "v2")
    r = run(home, built, player)
    assert r.returncode == 0 and open(os.path.join(dst, "Contents", "MacOS", "2T5SyncPlus")).read() == "v2"
    kept = os.listdir(os.path.join(home, ".2t5-dit", "removed"))
    assert len(kept) == 1 and kept[0].startswith("2T5 SYNC+.app.")
    assert open(os.path.join(home, ".2t5-dit", "removed", kept[0], "Contents", "MacOS", "2T5SyncPlus")).read() == "v1"


def test_no_player_means_the_users_applications_folder_and_no_build_means_skipped(tmp_path):
    home = str(tmp_path / "home")
    built = str(tmp_path / "b" / "2T5 SYNC+.app")
    fake_app(built)
    r = run(home, built, player=str(tmp_path / "nowhere" / "2T5 DIT+ Player.app"), HOME=home)
    assert r.returncode == 0 and os.path.isdir(os.path.join(home, "Applications", "2T5 SYNC+.app"))
    r = run(home, str(tmp_path / "missing" / "2T5 SYNC+.app"))
    assert r.returncode == 3 and "skipped" in r.stdout and "WARNING" in r.stdout      # 3 = not placed for lack of an app: bin/install.sh reports it in its summary


def test_the_script_never_restarts_the_dock_or_opens_anything_and_install_sh_calls_it():
    src = open(SCRIPT).read()
    code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
    for bad in ("killall", "pkill", "osascript", "open ", "defaults write", "launchctl", "com.apple.dock"):
        assert bad not in code, bad
    ins = open(os.path.join(ROOT, "bin", "install.sh")).read()
    assert "launcher/install-sync-plus.sh" in ins and "DIT_NO_SYNC_APP" in ins
    assert os.access(SCRIPT, os.X_OK)
