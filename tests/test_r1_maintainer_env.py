"""R1 item 5: the maintainer's own values live in a private env file, not in the code. Loading that file gives exactly what the code defaulted to at commit 6cde50d,
install.sh carries every variable in it into the launchd plist, and the source names none of his machines."""
import json, os, re, subprocess, sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_FILE = os.environ.get("DIT_MAINTAINER_ENV") or __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/deploy/dit-maintainer.env"

pytestmark = pytest.mark.skipif(not os.path.isfile(ENV_FILE), reason="the maintainer env file is not on this machine")

# what the code returned at 6cde50d with no environment set
OLD = {
    "EXCLUDED_UUIDS": ["00000000-0000-0000-0000-000000000001"],
    "EXCLUDED_VOLUMES": ["STUDIO-SYS-01", "A001"],
    "DRIVE_COPY_VOLUME": "STUDIO-SYS-02",
    "SYSTEM_VOLUMES": ["STUDIO-SYS-02", "STUDIO-SYS-03", "STUDIO-SYS-04", "STUDIO-VAULT-A", "STUDIO-ARCHIVE-A", "STUDIO-ARCHIVE-B", "STUDIO-VAULT-B", "ARCH05", "ARCH09"],
    "assets_url": "https://mini.tailnet-example.ts.net:8450",
    "company": "2T5 Film",
    "fps": 25.0,
    "extra": [["ModelLibrary (GDrive)", os.path.expanduser("~/Library/CloudStorage/user@example.com/My Drive/ModelLibrary")]],
}


def _sourced_env():
    r = subprocess.run(["/bin/bash", "-c", 'set -a; . "$F"; set +a; env -0'], capture_output=True, text=True, env={"F": ENV_FILE, "PATH": "/usr/bin:/bin"}, timeout=30)
    assert r.returncode == 0, r.stderr
    env = dict(kv.split("=", 1) for kv in r.stdout.split("\0") if "=" in kv)
    return {k: v for k, v in env.items() if k.startswith("DIT_")}


def test_loading_the_env_file_gives_exactly_the_old_defaults():
    dit_env = _sourced_env()
    assert dit_env, "the file sets nothing"
    code = ("import sys, json; sys.path.insert(0, %r)\n"
            "from dit import config, reports2, drive_detect, guard\n"
            "print(json.dumps({'EXCLUDED_UUIDS': config.EXCLUDED_UUIDS, 'EXCLUDED_VOLUMES': config.EXCLUDED_VOLUMES, 'DRIVE_COPY_VOLUME': config.DRIVE_COPY_VOLUME,"
            " 'SYSTEM_VOLUMES': config.SYSTEM_VOLUMES, 'assets_url': config.DEFAULTS['assets_url'], 'legacy': config.LEGACY_ASSETS_URL,"
            " 'company': reports2.HEADER_DEFAULT['company'], 'fps': config.flag_fps(), 'extra': drive_detect.DEFAULT_EXTRA_PATHS,"
            " 'a001': guard.excluded_name('A001')}))" % ROOT)
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT, env={**dit_env, "HOME": os.path.expanduser("~"), "PATH": "/usr/bin:/bin"}, timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    for k, v in OLD.items():
        if k == "assets_url":
            assert got["assets_url"] == v and got["legacy"] == v
        else:
            assert got[k] == v, k
    assert got["a001"] is True


def test_install_sh_carries_every_variable_of_the_file_into_the_plist():
    sh = open(os.path.join(ROOT, "bin", "install.sh")).read()
    carried = set(re.search(r"^for k in (.*?); do$", sh, re.M).group(1).split())
    assert set(_sourced_env()) <= carried, sorted(set(_sourced_env()) - carried)
    assert 'dit-maintainer.env' in sh and 'set -a' in sh                       # the file is sourced with export on


def test_the_source_no_longer_names_his_machines():
    for rel in ("dit/config.py", "dit/drive_detect.py"):
        txt = open(os.path.join(ROOT, rel)).read()
        assert "tailnet-example" not in txt and "The maintaineremre" not in txt and "studio-mac" not in txt, rel
