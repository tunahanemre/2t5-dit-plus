"""The maintainer's launch file (deploy/dit-maintainer.env in the sandbox, installed as ~/.private-config/dit-maintainer.env on both Macs) must protect the drives that hold data.
Neutral test: it sources the file in a clean shell, loads dit/driveformat.py with those variables and asks it. Skipped where the file is not present (a public checkout)."""
import json, os, subprocess, sys
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_FILE = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/deploy/dit-maintainer.env"

PROTECTED = ["STUDIO-SYS-01", "STUDIO-SYS-02", "STUDIO-SYS-04", "STUDIO-VAULT-A", "STUDIO-VAULT-B", "STUDIO-ARCHIVE-A", "STUDIO-ARCHIVE-B", "STUDIO-ARCHIVE-A", "STUDIO-VAULT-B", "ARCH05", "ARCH09", "4TEX01", "4TEX02", "A001", "STUDIO-anything"]
USABLE = ["SHOOT-BACKUP-1", "T7 Spare", "BACKUP-C", "4TEX03", "4TEX07", "4TEX12"]      # a name DIT+ itself suggests for a formatted drive (4TEX03...) is NOT protected: only the two existing data drives are, by name


def _ask(names):
    code = ("import sys, json; sys.path.insert(0, %r)\nfrom dit import driveformat as D\n"
            "print(json.dumps({'empty': D.protected_list_empty(), 'p': {n: bool(D.protected_name(n)) for n in %r}}))") % (ROOT, names)
    r = subprocess.run(["/bin/bash", "-c", 'set -a; . "$F"; set +a; exec "$PY" -c "$C"'], capture_output=True, text=True, timeout=60,
                       env={"F": ENV_FILE, "PY": sys.executable, "C": code, "HOME": os.path.expanduser("~"), "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@pytest.mark.skipif(not os.path.isfile(ENV_FILE), reason="no maintainer env file here")
def test_the_maintainer_env_protects_every_drive_that_holds_data_and_leaves_ordinary_backups_usable():
    got = _ask(PROTECTED + USABLE)
    assert got["empty"] is False
    assert [n for n in PROTECTED if not got["p"][n]] == [], "not protected"
    assert [n for n in USABLE if got["p"][n]] == [], "ordinary backup drives must stay formattable"
