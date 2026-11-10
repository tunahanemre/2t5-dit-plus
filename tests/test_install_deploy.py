"""bin/install.sh as ONE safe command (2026-11-09). Every run uses a FAKE HOME, a fake installed plist and shims on PATH for
launchctl / killall / defaults / open / osascript. Nothing touches the real ~/Library/LaunchAgents, the real launchd job or the real Dock."""
import json
import os
import plistlib
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LABEL = "com.2t5.dit-server"
UUID = "3f2b8c1e-9a4d-4e6b-8f10-0a1b2c3d4e5f"


class _Health:
    """A tiny local /api/health that reports N running offloads."""
    def __init__(self, running):
        n = running

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"ok": True, "running": [{"id": i} for i in range(n)]}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

            def log_message(self, *a):
                pass
        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown(); self.srv.server_close()


def _free_port():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def _shim(path, name, body):
    p = os.path.join(path, name)
    with open(p, "w") as f:
        f.write("#!/bin/sh\n" + body + "\n")
    os.chmod(p, 0o755)


class Rig:
    def __init__(self, tmp_path, git=False, build=None):
        self.tmp = tmp_path
        self.home = str(tmp_path / "home")
        self.tree = str(tmp_path / "tree")
        self.shims = str(tmp_path / "shims")
        self.log = str(tmp_path / "calls.log")
        for d in (self.home + "/Library/LaunchAgents", self.shims, self.tree + "/bin", self.tree + "/launchd", self.tree + "/launcher"):
            os.makedirs(d, exist_ok=True)
        for n in ("install.sh", "install_env.py"):
            shutil.copy(os.path.join(REPO, "bin", n), self.tree + "/bin/" + n)
        os.chmod(self.tree + "/bin/install.sh", 0o755)
        for n in ("fetch-ffmpeg.sh", "fetch-decoders.sh"):                 # the real ones download / verify binaries: stubbed
            with open(self.tree + "/bin/" + n, "w") as f:
                f.write("#!/bin/sh\nexit 0\n")
            os.chmod(self.tree + "/bin/" + n, 0o755)
        shutil.copy(os.path.join(REPO, "launchd", LABEL + ".plist.template"), self.tree + "/launchd/")
        shutil.copytree(os.path.join(REPO, "launcher"), self.tree + "/launcher", dirs_exist_ok=True)
        open(self.tree + "/requirements.txt", "w").write("")
        open(self.tree + "/server.py", "w").write("# fake\n")
        # shims: record every call, do nothing
        for n in ("launchctl", "killall", "open", "osascript", "pkill"):
            _shim(self.shims, n, 'echo "%s $*" >> "%s"' % (n, self.log))
        _shim(self.shims, "defaults", 'echo "defaults $*" >> "%s"\n[ "$1" = "read" ] && exit 1\nexit 0' % self.log)
        # an already-built venv, so no pip / no network
        vb = self.home + "/.2t5-dit/venv/bin"
        os.makedirs(vb, exist_ok=True)
        for n in ("python", "pip"):
            _shim(vb, n, "exit 0")
        sec = self.home + "/Library/Application Support/2T5-DIT/secrets"          # the replication token where the code reads it by default
        os.makedirs(sec, exist_ok=True)
        open(sec + "/dit-repl.env", "w").write("DIT_REPL_TOKEN=x\n")
        if build:
            open(self.tree + "/BUILD", "w").write(build)
        if git:
            self.git("init", "-q", "-b", "dual-active")
            self.git("add", "-A")
            self.git("commit", "-q", "-m", "one")
            self.c1 = self.git("rev-parse", "HEAD").strip()
            open(self.tree + "/server.py", "a").write("# two\n")
            self.git("commit", "-qam", "two")
            self.c2 = self.git("rev-parse", "HEAD").strip()

    def git(self, *a):
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "user@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "user@example.com"}
        return subprocess.run(["git", "-C", self.tree] + list(a), capture_output=True, text=True, env=env, check=True).stdout

    @property
    def plist_path(self):
        return self.home + "/Library/LaunchAgents/" + LABEL + ".plist"

    def put_plist(self, env):
        with open(self.plist_path, "wb") as f:
            plistlib.dump({"Label": LABEL, "EnvironmentVariables": {"PATH": "/usr/bin", **env}}, f)

    def installed_env(self):
        with open(self.plist_path, "rb") as f:
            return plistlib.load(f)["EnvironmentVariables"]

    def calls(self):
        return open(self.log).read() if os.path.exists(self.log) else ""

    def run(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith("DIT_")}
        env.update({"HOME": self.home, "PATH": self.shims + ":" + os.environ["PATH"], "DIT_NO_DOCK": "1"})
        env.update({k: str(v) for k, v in extra.items() if v is not None})
        for k, v in extra.items():
            if v is None:
                env.pop(k, None)
        return subprocess.run([self.tree + "/bin/install.sh"], env=env, capture_output=True, text=True, timeout=120)


DUAL = "branch=dual-active commit=abcdef1\n"


def _mini_env(port):
    return {"DIT_PORT": str(port), "DIT_ROLE": "standby", "DIT_SLOT": "1", "DIT_PEER": "http://100.64.0.2:2560", "DIT_SELF_URL": "http://100.64.0.3:2561",
            "DIT_DATA": "/Volumes/X/data", "DIT_DATA_GUARD": "/Volumes/X", "DIT_NODE_RECOVERING": "0", "DIT_CLAUDE": "/Users/u/.2t5-dit/bin/claude-sub",
            "DIT_EXCLUDED_VOLUMES": "A,B", "DIT_NODE_KEY": UUID, "DIT_NEVER_CARD_NAME_RE": "^(ARC.*)$"}


def test_every_installed_dit_key_is_kept_and_secrets_are_never_printed(tmp_path):
    h = _Health(0)
    try:
        rig = Rig(tmp_path, build=DUAL)
        want = _mini_env(h.port)
        rig.put_plist(want)
        r = rig.run()                                     # nothing in the calling shell
        assert r.returncode == 0, r.stdout + r.stderr
        got = rig.installed_env()
        for k, v in want.items():
            assert got.get(k) == v, (k, got)              # DIT_CLAUDE included: the key the MacBook lost twice
        assert got["DIT_PORT"] == str(h.port)
        assert "kept" in r.stdout and "DIT_CLAUDE" in r.stdout
        assert UUID not in r.stdout + r.stderr and "(hidden)" in r.stdout
        assert any(".bak-" in n for n in os.listdir(rig.home + "/Library/LaunchAgents"))      # the old plist was backed up
    finally:
        h.close()


def test_a_shell_key_overrides_and_a_new_key_is_marked_new(tmp_path):
    h = _Health(0)
    try:
        rig = Rig(tmp_path, build=DUAL)
        rig.put_plist(_mini_env(h.port))
        r = rig.run(DIT_SLOT="7", DIT_NODE_NAME="mini")
        assert r.returncode == 0, r.stdout + r.stderr
        got = rig.installed_env()
        assert got["DIT_SLOT"] == "7" and got["DIT_NODE_NAME"] == "mini" and got["DIT_CLAUDE"].endswith("claude-sub")
        rows = {ln.split()[0]: ln.split()[1] for ln in r.stdout.splitlines() if ln.startswith("DIT_")}
        assert rows["DIT_SLOT"] == "overridden" and rows["DIT_NODE_NAME"] == "new" and rows["DIT_PEER"] == "kept"
    finally:
        h.close()


def test_the_busy_check_uses_the_port_of_the_installed_plist(tmp_path):
    h = _Health(2)                                        # the mini's service, busy, on a non-default port
    try:
        rig = Rig(tmp_path, build=DUAL)
        rig.put_plist(_mini_env(h.port))
        before = open(rig.plist_path).read()
        for shell_port in (None, "2560", "1"):            # the shell's DIT_PORT / the default must not hide the busy service
            r = rig.run(DIT_PORT=shell_port)
            assert r.returncode == 1 and "2 offload(s) are running" in r.stdout and str(h.port) in r.stdout, r.stdout + r.stderr
        assert open(rig.plist_path).read() == before and "bootstrap" not in rig.calls()
    finally:
        h.close()


def test_a_service_that_does_not_answer_is_refused_unless_told(tmp_path):
    rig = Rig(tmp_path, build=DUAL)
    rig.put_plist(_mini_env(_free_port()))                # nothing listens there
    r = rig.run()
    assert r.returncode == 1 and "did not answer" in r.stdout and "DIT_INSTALL_ASSUME_IDLE" in r.stdout
    assert rig.run(DIT_INSTALL_ROLLBACK="abcdef1").returncode == 1          # the rollback flag does not excuse it either
    r = rig.run(DIT_INSTALL_ASSUME_IDLE="1")
    assert r.returncode == 0, r.stdout + r.stderr


def test_a_first_install_has_no_service_to_check(tmp_path):
    rig = Rig(tmp_path, build=DUAL)
    r = rig.run(DIT_PORT="2599", DIT_ROLE="primary")
    assert r.returncode == 0 and "first install" in r.stdout, r.stdout + r.stderr
    assert rig.installed_env()["DIT_PORT"] == "2599" and rig.installed_env()["DIT_ROLE"] == "primary"


def test_the_dock_is_never_restarted_and_nothing_is_opened(tmp_path):
    for n in ("bin/install.sh", "launcher/install-launcher.sh"):
        src = open(os.path.join(REPO, n)).read()
        code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("#"))
        assert "killall" not in code and "pkill" not in code and "osascript" not in code and "open " not in code.replace("open(", ""), n
    h = _Health(0)
    try:
        rig = Rig(tmp_path, build=DUAL)
        rig.put_plist(_mini_env(h.port) | {"DIT_ROLE": "primary"})
        built = tmp_path / "built" / "2T5 DIT+.app" / "Contents"      # the native window app (2026-11-10): a stand-in built bundle
        built.mkdir(parents=True); (built / "Info.plist").write_text("x")
        r = rig.run(DIT_NO_DOCK=None, DIT_ROLE=None, DIT_APP_BUILT=str(built.parent), DIT_NO_LSREGISTER="1")     # primary: the launcher step RUNS (defaults is a shim)
        assert r.returncode == 0, r.stdout + r.stderr
        c = rig.calls()
        assert "defaults write com.apple.dock persistent-apps" in c and "next login or Dock restart" in r.stdout
        assert "killall" not in c and "osascript" not in c and "open " not in c.replace("defaults", "")
        assert os.path.isdir(rig.home + "/Applications/2T5 DIT+.app/Contents")
    finally:
        h.close()


def test_a_branch_other_than_dual_active_is_refused(tmp_path):
    h = _Health(0)
    try:
        rig = Rig(tmp_path, build="branch=feature/x commit=abcdef1\n")
        rig.put_plist(_mini_env(h.port))
        r = rig.run()
        assert r.returncode == 1 and "not the dual-active build" in r.stdout
        assert rig.run(DIT_INSTALL_ROLLBACK="abcdef1").returncode == 1       # a named branch is not a rollback
    finally:
        h.close()


def test_rollback_flag_allows_exactly_a_detached_head_of_that_commit(tmp_path):
    h = _Health(0)
    try:
        rig = Rig(tmp_path, git=True)
        rig.put_plist(_mini_env(h.port))
        rig.git("checkout", "-q", "--detach", rig.c1)
        assert rig.run().returncode == 1                                      # detached, no flag
        assert rig.run(DIT_INSTALL_ROLLBACK=rig.c2[:10]).returncode == 1      # wrong commit
        assert rig.run(DIT_INSTALL_ROLLBACK=rig.c1[:3]).returncode == 1       # too short to be a commit id
        r = rig.run(DIT_INSTALL_ROLLBACK=rig.c1[:10])
        assert r.returncode == 0 and "ROLLBACK install" in r.stdout, r.stdout + r.stderr
        assert "branch=HEAD" in open(rig.tree + "/BUILD").read()
    finally:
        h.close()


def test_rollback_flag_keeps_the_busy_dirty_and_protected_drive_refusals(tmp_path):
    busy = _Health(1)
    idle = _Health(0)
    try:
        rig = Rig(tmp_path, git=True)
        rig.git("checkout", "-q", "--detach", rig.c1)
        rb = {"DIT_INSTALL_ROLLBACK": rig.c1[:10]}
        # busy
        rig.put_plist(_mini_env(busy.port))
        r = rig.run(**rb)
        assert r.returncode == 1 and "offload(s) are running" in r.stdout and "bootstrap" not in rig.calls()
        # dirty
        rig.put_plist(_mini_env(idle.port))
        open(rig.tree + "/server.py", "a").write("# local edit\n")
        r = rig.run(**rb)
        assert r.returncode == 1 and "uncommitted changes" in r.stdout
        rig.git("checkout", "-q", "--", "server.py")
        # protected drives: an installed plist the helper cannot read still holds them -> would be dropped -> refused
        with open(rig.plist_path, "w") as f:
            f.write("<plist><key>DIT_EXCLUDED_VOLUMES</key><string>X</string></plist>")
        r = rig.run(**rb, DIT_INSTALL_ASSUME_IDLE="1")
        assert r.returncode == 1 and "would drop them" in r.stdout
        # FORCE is the only switch that overrides these (unchanged behaviour)
        assert rig.run(DIT_INSTALL_FORCE="1").returncode == 0
    finally:
        busy.close(); idle.close()


def test_a_copied_non_git_tree_is_read_from_build(tmp_path):
    h = _Health(0)
    try:
        rig = Rig(tmp_path, build="branch=HEAD commit=0123456789abcdef\n")
        rig.put_plist(_mini_env(h.port))
        assert rig.run().returncode == 1
        assert rig.run(DIT_INSTALL_ROLLBACK="0123456").returncode == 0
        rig2 = Rig(tmp_path / "b", build=DUAL)
        rig2.put_plist(_mini_env(h.port))
        r = rig2.run()
        assert r.returncode == 0 and "installing a copied source" in r.stdout
    finally:
        h.close()


def test_the_real_launch_agents_folder_and_launchd_are_never_touched(tmp_path):
    real = os.path.expanduser("~/Library/LaunchAgents/" + LABEL + ".plist")
    before = os.stat(real).st_mtime_ns if os.path.exists(real) else None
    h = _Health(0)
    try:
        rig = Rig(tmp_path, build=DUAL)
        rig.put_plist(_mini_env(h.port))
        assert rig.run().returncode == 0
        assert "bootstrap" in rig.calls() and rig.home in rig.calls()        # the shim saw the FAKE plist path
    finally:
        h.close()
    assert (os.stat(real).st_mtime_ns if os.path.exists(real) else None) == before
