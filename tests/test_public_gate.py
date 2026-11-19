"""scripts/public-gate.py: clean repository passes; each planted kind of leak (file text, commit message, second identity) fails it. Fake values only."""
import os, subprocess, sys, tempfile

GATE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "public-gate.py")
ID = {"GIT_AUTHOR_NAME": "2T5 Film", "GIT_AUTHOR_EMAIL": "1+x" + "@users.noreply.github.com", "GIT_COMMITTER_NAME": "2T5 Film", "GIT_COMMITTER_EMAIL": "1+x" + "@users.noreply.github.com"}


def _git(d, *a, env=None):
    subprocess.run(["git", "-C", d] + list(a), check=True, capture_output=True, env=dict(os.environ, **(env or ID)))


def _repo(text="hello\n", msg="first", env=None):
    d = tempfile.mkdtemp(prefix="pg-")
    _git(d, "init", "-q")
    with open(os.path.join(d, "a.txt"), "w") as f:
        f.write(text)
    _git(d, "add", "-A")
    _git(d, "commit", "-q", "-m", msg, env=env)
    return d


def _run(d):
    r = subprocess.run([sys.executable, "-I", GATE, "--repo", d], capture_output=True, text=True)
    return r.returncode, r.stdout


def test_clean_repo_passes():
    assert _run(_repo())[0] == 0


def test_planted_leaks_fail():
    cases = {
        "mail": "write to " + "someone" + "@" + "gmail.com\n",
        "home": "/Users/" + "alice" + "/x\n",
        "drive": "/Volumes/" + "2T5" + "-STUDIO-SYS-01/x\n",
        "token": "123456789:" + "AA" + "b" * 35 + "\n",
        "session": "https://claude.ai/code/" + "session_abc\n",
        "ticket": "see " + "ASK" + "-0123\n",
        "temp": "/private/var/folders/" + "h0" + "/" + "abcdefghij1234567890" + "/T/x\n",
    }
    for name, text in cases.items():
        code, out = _run(_repo(text))
        assert code == 1, (name, out)


def test_trailers_and_second_identity_fail():
    assert _run(_repo(msg="x\n\nCo-Authored" + "-By: Someone\n"))[0] == 1
    assert _run(_repo(msg="x\n\nClaude" + "-Session: abc\n"))[0] == 1
    other = dict(ID, GIT_AUTHOR_NAME="Other", GIT_COMMITTER_NAME="Other")
    d = _repo()
    with open(os.path.join(d, "b.txt"), "w") as f:
        f.write("b\n")
    _git(d, "add", "-A")
    _git(d, "commit", "-q", "-m", "second", env=other)
    assert _run(d)[0] == 1
