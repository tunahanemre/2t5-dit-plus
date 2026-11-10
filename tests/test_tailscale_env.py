"""Tailscale CLI under launchd's bare environment (hotfix fix/tailscale-cli-env).
Without TAILSCALE_BE_CLI=1 (or a TERM) the Tailscale.app binary tries to start its GUI and fails, so the Mac popup said "Tailscale did not answer".
Every call to the CLI must pass TAILSCALE_BE_CLI=1."""
import os, subprocess, sys
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dit import tsinfo, firstrun
import server

APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


def test_cli_env_has_the_flag_and_keeps_the_rest(monkeypatch):
    monkeypatch.setenv("DIT_PROBE_KEEP", "1")
    e = tsinfo.cli_env()
    assert e["TAILSCALE_BE_CLI"] == "1" and e["DIT_PROBE_KEEP"] == "1"


def test_tsinfo_run_passes_the_flag(monkeypatch):
    seen = []

    def fake(argv, *a, **kw):
        seen.append(kw.get("env"))
        return subprocess.CompletedProcess(argv, 0, stdout=b'{"BackendState":"Running"}', stderr=b"")
    monkeypatch.setattr(tsinfo, "TEST_CLI", None)
    monkeypatch.setattr(tsinfo, "CANDS", (sys.executable,))
    monkeypatch.setattr(tsinfo, "argv", lambda p: [p, "status", "--json"])
    monkeypatch.setattr(tsinfo.subprocess, "run", fake)
    tsinfo._run()
    assert seen and seen[0] and seen[0].get("TAILSCALE_BE_CLI") == "1"


def test_firstrun_cmd_passes_the_flag_only_to_tailscale(monkeypatch):
    seen = []

    def fake(argv, *a, **kw):
        seen.append((argv[0], kw.get("env")))
        return subprocess.CompletedProcess(argv, 0, stdout=b"{}", stderr=b"")
    monkeypatch.setattr(firstrun.subprocess, "run", fake)
    firstrun._cmd([APP, "status", "--json"], 4)
    firstrun._cmd(["/usr/bin/true"], 4)
    assert seen[0][1] and seen[0][1].get("TAILSCALE_BE_CLI") == "1"
    assert seen[1][1] is None


def test_server_tailnet_ip_passes_the_flag(monkeypatch):
    seen = []

    def fake(argv, *a, **kw):
        if argv[0] == "/sbin/ifconfig":
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        seen.append(kw.get("env"))
        return subprocess.CompletedProcess(argv, 0, stdout="100.64.0.9\n", stderr="")
    monkeypatch.setattr(server.subprocess, "run", fake)
    monkeypatch.setattr(server.os.path, "exists", lambda p: p == APP)
    assert server.tailnet_ip() == "100.64.0.9"
    assert seen and seen[0].get("TAILSCALE_BE_CLI") == "1"


@pytest.mark.skipif(not os.access(APP, os.X_OK), reason="Tailscale.app is not installed")
def test_real_cli_answers_under_a_bare_environment(monkeypatch):
    """The launchd shape: no TERM, nothing but HOME and PATH."""
    monkeypatch.setattr(os, "environ", {"HOME": os.path.expanduser("~"), "PATH": "/usr/bin:/bin"})
    monkeypatch.setattr(tsinfo, "TEST_CLI", None)
    monkeypatch.setitem(tsinfo._cache, "v", None)
    out = tsinfo._run()
    assert out["state"] != "unreachable", out
