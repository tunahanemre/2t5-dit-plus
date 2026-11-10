"""The installer step that refreshes "2T5 DIT+ Player.app" (2026-11-10): the mini's Player was still the 2026-11-08 build and showed {"error": "unauthorized"} because install.sh never refreshed it.
The same path as before (the Dock tile stays), nothing launched, no kill, the old copy moved aside, idempotent, and bin/install.sh calls it on every install next to SYNC+.
A scratch HOME; a fake .app bundle."""
import os, subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "launcher", "install-player.sh")


def fake_app(path, marker="v1"):
    os.makedirs(os.path.join(path, "Contents", "MacOS"), exist_ok=True)
    open(os.path.join(path, "Contents", "MacOS", "2T5DITPlayer"), "w").write(marker)
    open(os.path.join(path, "Contents", "Info.plist"), "w").write("<plist/>")


def run(home, built=None, player=None, **env):
    e = {"PATH": "/usr/bin:/bin", "HOME": home, "DIT_NO_LSREGISTER": "1", **env}
    if built:
        e["DIT_PLAYER_BUILT"] = built
    if player:
        e["DIT_PLAYER_APP"] = player
    return subprocess.run(["/bin/bash", SCRIPT], env=e, capture_output=True, text=True, timeout=60)


def test_a_stale_player_is_replaced_in_place_old_copy_moved_aside_and_nothing_launched(tmp_path):
    home = str(tmp_path / "home")
    dst = os.path.join(home, "Applications", "2T5 DIT+ Player.app")
    fake_app(dst, "STALE-2026-11-08")                                         # what both Macs had
    built = str(tmp_path / "build" / "2T5 DIT+ Player.app")
    fake_app(built, "CURRENT")
    r = run(home, built)
    assert r.returncode == 0, r.stderr
    assert open(os.path.join(dst, "Contents", "MacOS", "2T5DITPlayer")).read() == "CURRENT"        # SAME path: the Dock tile and the Finder registration keep working
    assert "not launched, no Dock change" in r.stdout and "keeps running the old build" in r.stdout
    kept = os.listdir(os.path.join(home, ".2t5-dit", "removed"))
    assert len(kept) == 1 and kept[0].startswith("2T5 DIT+ Player.app.")
    assert open(os.path.join(home, ".2t5-dit", "removed", kept[0], "Contents", "MacOS", "2T5DITPlayer")).read() == "STALE-2026-11-08"      # never deleted
    assert "already current" in run(home, built).stdout                       # idempotent
    fake_app(built, "NEWER")
    assert run(home, built).returncode == 0 and open(os.path.join(dst, "Contents", "MacOS", "2T5DITPlayer")).read() == "NEWER"


def test_it_goes_where_the_player_already_is_and_a_fresh_mac_gets_the_users_applications_folder(tmp_path):
    home = str(tmp_path / "home")
    built = str(tmp_path / "b" / "2T5 DIT+ Player.app")
    fake_app(built)
    elsewhere = str(tmp_path / "Apps" / "2T5 DIT+ Player.app")
    fake_app(elsewhere, "old")
    r = run(home, built, player=elsewhere)
    assert r.returncode == 0 and open(os.path.join(elsewhere, "Contents", "MacOS", "2T5DITPlayer")).read() == "v1"
    fresh = str(tmp_path / "home2")
    assert run(fresh, built, player=str(tmp_path / "nowhere" / "2T5 DIT+ Player.app")).returncode == 0
    assert os.path.isdir(os.path.join(fresh, "Applications", "2T5 DIT+ Player.app"))


def test_no_built_app_is_exit_3_not_a_silent_success(tmp_path):
    r = run(str(tmp_path / "home"), str(tmp_path / "missing" / "2T5 DIT+ Player.app"))
    assert r.returncode == 3 and "skipped" in r.stdout


def test_install_sh_refreshes_both_companion_apps_on_every_install_and_never_kills_or_touches_the_dock():
    sh = open(os.path.join(ROOT, "bin", "install.sh")).read()
    assert "launcher/install-player.sh" in sh and "launcher/install-sync-plus.sh" in sh
    assert sh.index("install-player.sh") < sh.index("install-sync-plus.sh")
    assert "DIT_NO_PLAYER_APP" in sh and "PLAYER_NOTE" in sh and sh.count("PLAYER_NOTE") >= 4          # a missing build is said at the end of the install
    body = open(SCRIPT).read()
    code = "\n".join(l for l in body.splitlines() if not l.lstrip().startswith(("#", "echo")))
    for bad in ("pkill", "killall", "kill ", "open ", "defaults ", "killall Dock"):
        assert bad not in code, bad
