"""Installer and public-release fixes (review batch B9). No disk images, no launchd, no network, no real Dock. Neutral names only (this file ships in the public tree)."""
import http.server, os, plistlib, re, subprocess, sys, threading
import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from dit import config, door, mhl


def _read(rel):
    p = os.path.join(HERE, rel)
    if rel.startswith("packaging/public-overlay/") and not os.path.exists(p):      # in the public repository the overlay files sit at the root
        p = os.path.join(HERE, rel[len("packaging/public-overlay/"):])
    with open(p, encoding="utf-8") as f:
        return f.read()


def test_official_mhl_check_runs_without_a_console_script(tmp_path, monkeypatch):
    """The app bundle has no bin/ascmhl script: the check must go through the library with this interpreter."""
    import shutil
    monkeypatch.setattr(shutil, "which", lambda *_a, **_k: None)
    root = tmp_path / "card"; root.mkdir()
    (root / "a.bin").write_bytes(b"hello")
    mhl.write_generation(str(root), {}, algo="xxh64")
    ok, text = mhl.official_check(str(root))
    assert ok is True, text
    (root / "extra.bin").write_bytes(b"not in the history")
    ok, _ = mhl.official_check(str(root))
    assert ok is False                                   # a file the history does not list is reported, not "not run"


def _fake_health(body):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body.encode())
        def log_message(self, *a): pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_install_refuses_while_an_offload_is_running(tmp_path):
    from helpers import free_port  # noqa: F401  (shared helper exists)
    srv = _fake_health('{"ok": true, "running": [{"id": 7}]}')
    home = tmp_path / "home"; home.mkdir()
    (home / "Library" / "LaunchAgents").mkdir(parents=True)      # the busy check asks the port the INSTALLED service listens on (read from its plist, 2026-11-09)
    with open(home / "Library" / "LaunchAgents" / "com.2t5.dit-server.plist", "wb") as f:
        plistlib.dump({"Label": "com.2t5.dit-server", "EnvironmentVariables": {"PATH": "/usr/bin", "DIT_PORT": str(srv.server_address[1])}}, f)
    env = {**os.environ, "HOME": str(home), "DIT_INSTALL_FORCE": ""}
    env.pop("DIT_INSTALL_FORCE")
    try:
        r = subprocess.run(["/bin/bash", os.path.join(HERE, "bin", "install.sh")], env=env, capture_output=True, text=True, timeout=60)
    finally:
        srv.shutdown()
    assert r.returncode == 1 and "offload(s) are running" in r.stdout, r.stdout + r.stderr
    assert not (home / ".2t5-dit").exists()      # it stopped before touching anything


def test_scripts_have_valid_syntax_and_no_offline_go_trap():
    for rel in ("bin/install.sh", "scripts/build-bundle.sh", "scripts/build-app.sh", "launcher/install-launcher.sh"):
        assert subprocess.run(["/bin/bash", "-n", os.path.join(HERE, rel)], capture_output=True).returncode == 0, rel
    b = _read("scripts/build-bundle.sh")
    assert "GOPROXY=off" not in b                                # a clean machine must be able to fetch the Go modules
    assert 'die "the leak scan found' in b and "DIT_ALLOW_LEAKS" in b          # a leak hit stops the build before any dmg exists
    assert b.index('die "the leak scan found') < b.index("hdiutil create")


def test_leak_scan_exit_code_is_nonzero_on_a_hit(tmp_path):
    (tmp_path / "x.txt").write_text("/Volumes/STUDIO-SOMETHING")
    tools = os.path.join(HERE, "packaging", "bundle_tools.py")
    assert subprocess.run([sys.executable, tools, "leakscan", str(tmp_path), "/Volumes/STUDIO"], capture_output=True).returncode == 1
    assert subprocess.run([sys.executable, tools, "leakscan", str(tmp_path), "nothing-like-this"], capture_output=True).returncode == 0


def test_no_backup_copies_or_personal_interpreter_are_tracked():
    tracked = subprocess.run(["git", "-C", HERE, "ls-files"], capture_output=True, text=True).stdout.split("\n")
    assert not [f for f in tracked if ".bak" in f]
    assert _read("bin/verify-arri").splitlines()[0] == "#!/usr/bin/env python3"


def test_donate_link_is_hidden_until_sponsors_live_is_true():
    assert config.DEFAULTS["sponsors_live"] is False
    js = _read("ui/brand.js")
    assert "sponsors_live" in js and "hidden" in js and ">Sponsor" not in js
    assert "a[hidden]{display:none}" in _read("ui/brand.css")


def test_public_texts_say_donate_and_tell_the_truth():
    ov = "packaging/public-overlay/"
    readme, sec, agents = _read(ov + "README.md"), _read(ov + "SECURITY.md"), _read(ov + "AGENTS.md")
    assert "Sponsor on GitHub" not in readme and "Donate" in readme
    assert "Never deletes anything" not in readme and "Nothing is ever deleted" not in readme and "_deleted" in readme and "_deleted" in sec
    assert "Once a day the app asks" in readme and "update_check" in readme and "update_check" in sec          # the update check is wired: the texts say exactly what it sends and how to switch it off
    assert "app's menu" not in readme and "launchctl" not in readme                       # uninstall is the app's own Uninstall: no Terminal step
    assert "unverified" in readme                                                        # which cameras are tested is said plainly
    assert "slate reader is off by default" not in agents.lower()


def test_agents_md_lists_every_public_door_verb():
    agents = _read("packaging/public-overlay/AGENTS.md")
    for v in sorted(door.READ_VERBS | {v for v in door.WRITE_VERBS if not v.startswith("studio_sys_02.")}):
        assert re.search(r"(?<![\w.])%s(?![\w.])" % re.escape(v), agents), "AGENTS.md does not list %s" % v
    assert "studio_sys_02" not in agents.lower()


MAINTAINER_ENV = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/deploy/dit-maintainer.env"


def test_drive_copy_verbs_exist_and_the_old_names_still_work(monkeypatch):
    """The old verb names come from the launch file only (DIT_DOOR_VERB_ALIASES, public build): take the value from the maintainer env and check every old name resolves to a verb that exists."""
    if not os.path.isfile(MAINTAINER_ENV):
        pytest.skip("no maintainer env file on this machine")
    val = next((re.sub(r'^"|"$', "", l.split("=", 1)[1].strip()) for l in open(MAINTAINER_ENV) if l.startswith("DIT_DOOR_VERB_ALIASES=")), "")
    monkeypatch.setenv("DIT_DOOR_VERB_ALIASES", val)
    aliases = dict(p.split("=", 1) for p in (x.strip() for x in val.split(",")) if "=" in p)
    assert aliases, "the maintainer env carries no DIT_DOOR_VERB_ALIASES"
    monkeypatch.setattr(door, "ALIASES", aliases)
    for v in ("drive_copy.unlock", "drive_copy.lock"):
        assert door.WRITE_VERBS[v] == 1
    for old, new in aliases.items():
        assert door.WRITE_VERBS[new] == 1 and door.ALIASES[old] == new


def test_updates_are_not_promised_anywhere_unless_wired():
    wired = any("updates" in _read(f) for f in ("server.py",))
    if not wired:
        assert "once a day" not in _read("packaging/public-overlay/README.md")


def test_dock_tile_is_renamed_in_place(tmp_path):
    """install-launcher.sh: an old '2T5 DIT' tile becomes '2T5 DIT+', same place; the old app is moved aside, not deleted."""
    home = tmp_path / "home"; (home / "Applications" / "2T5 DIT.app").mkdir(parents=True)
    dom = str(tmp_path / "scratch-dock")
    old = str(home / "Applications" / "2T5 DIT.app") + "/"
    def tile(path, label):
        return {"tile-data": {"file-data": {"_CFURLString": path, "_CFURLStringType": 0}, "file-label": label}, "tile-type": "file-tile"}
    with open(dom + ".plist", "wb") as f:
        plistlib.dump({"persistent-apps": [tile("/Applications/Other.app/", "Other"), tile(old, "2T5 DIT"), tile("/Applications/Last.app/", "Last")]}, f)
    env = {**os.environ, "HOME": str(home), "DIT_DOCK_DOMAIN": dom}
    r = subprocess.run(["/bin/bash", os.path.join(HERE, "launcher", "install-launcher.sh")], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    apps = plistlib.load(open(dom + ".plist", "rb"))["persistent-apps"]
    assert [a["tile-data"]["file-label"] for a in apps] == ["Other", "2T5 DIT+", "Last"]
    assert apps[1]["tile-data"]["file-data"]["_CFURLString"] == str(home / "Applications" / "2T5 DIT+.app") + "/"
    # since 2026-11-10 the launcher no longer copies a shell-script app: the 2T5 DIT+ bundle comes from the native build (install-dit-app.sh), which this bare tree does not have.
    # Here the old app is moved aside, the tile is pointed at the new path, and the script says plainly that the app is not built yet.
    assert not (home / "Applications" / "2T5 DIT.app").exists()
    assert "WARNING: no 2T5 DIT+ app" in r.stdout or (home / "Applications" / "2T5 DIT+.app").is_dir()
    assert os.listdir(home / ".2t5-dit" / "removed")                                    # moved aside, never deleted


def test_pytest_ini_registers_the_markers():
    ini = _read("pytest.ini")
    for m in ("needs_images", "slow", "flaky"):
        assert m + ":" in ini
