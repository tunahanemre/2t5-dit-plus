"""BC-6: install.sh does not silently drop the maintainer's protections when ~/.private-config/dit-maintainer.env is missing. Runs in a sandbox HOME; nothing is installed."""
import os, subprocess


def _run(tmp_path, plist_text, force=False):
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "install.sh")
    root = str(tmp_path / "tree"); os.makedirs(root + "/bin", exist_ok=True)
    open(root + "/bin/install.sh", "w").write(open(src).read()); os.chmod(root + "/bin/install.sh", 0o755)
    home = str(tmp_path / "home"); os.makedirs(home + "/Library/LaunchAgents", exist_ok=True)
    if plist_text:
        open(home + "/Library/LaunchAgents/com.2t5.dit-server.plist", "w").write(plist_text)
    env = {**os.environ, "HOME": home, "DIT_PORT": "1"}
    env.pop("DIT_INSTALL_FORCE", None)
    if force:
        env["DIT_INSTALL_FORCE"] = "1"
    return subprocess.run([root + "/bin/install.sh"], env=env, capture_output=True, text=True, timeout=60)


def test_install_refuses_to_drop_protected_drives_when_the_env_file_is_missing(tmp_path):
    r = _run(tmp_path, "<plist><key>DIT_EXCLUDED_VOLUMES</key><string>X</string></plist>")
    assert r.returncode == 1 and "WARNING: no ~/.private-config/dit-maintainer.env" in r.stdout and "would drop them" in r.stdout, r.stdout + r.stderr


def test_install_on_a_fresh_mac_only_warns(tmp_path):
    r = _run(tmp_path, "")
    assert "WARNING: no ~/.private-config/dit-maintainer.env" in r.stdout and "would drop them" not in r.stdout, r.stdout + r.stderr
